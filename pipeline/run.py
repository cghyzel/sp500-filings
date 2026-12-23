"""Command line: fetch, summarize, link, digest and build the site.

  python -m pipeline.run                     # today (or the latest business day with an index)
  python -m pipeline.run --date 2026-12-10
  python -m pipeline.run --backfill 30       # the last 30 calendar days up to --date
  python -m pipeline.run --tickers AAPL MSFT # override config/universe.yml
  python -m pipeline.run --dry-run           # fetch metadata and print counts; no AI, no site
  python -m pipeline.run --site-only         # rebuild site/ from data/ only (no network)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter, defaultdict

from . import build_site, config, digest, extract, fetch, forms, links, universe
from .edgar import Edgar
from .summarize import Summarizer

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252


def log(msg: str) -> None:
    print(msg, flush=True)


def summarize_records(edgar: Edgar, summ: Summarizer, recs: list[dict], force: bool = False) -> int:
    facts_cache: dict[int, dict] = {}
    done = 0
    # Only major reports are summarized; notable events get a factual headline from their metadata.
    todo = [r for r in recs if r["tier"] == "major" and (force or not r.get("summary"))]
    todo.sort(key=lambda r: -digest.score(r))  # most important first, in case the budget runs out
    for r in todo:
        if not summ.enabled:
            break
        numbers = []
        if r["tier"] == "major" and forms.base_form(r["form"]) in ("10-K", "10-Q"):
            if r["cik"] not in facts_cache:
                facts_cache[r["cik"]] = edgar.get_json(
                    f"https://data.sec.gov/api/xbrl/companyfacts/CIK{r['cik']:010d}.json", cache=False, allow_404=True) or {}
            numbers = extract.key_numbers(facts_cache[r["cik"]], r["acc"], r["form"])
            r["key_numbers"] = numbers
        if extract.is_periodic_report(r):
            # 10-K/10-Q/20-F/40-F: the model reads the whole report; nothing is saved unless the
            # document was fetched intact and the model's read check matches EDGAR's record.
            doc = extract.report_document(edgar, r)
            if doc["problem"]:
                log(f"  {r['ticker']} {r['form']} {r['date']}: not summarized: {doc['problem']}")
                continue
            res = summ.summarize_report(r, doc, numbers)
        else:
            res = summ.summarize(r, extract.filing_text(edgar, r), numbers)
        if res:
            r.update(headline=res["headline"], summary=res["summary"], importance=res["importance"],
                     tags=res["tags"][:5], model=res.get("model"), auto_headline=False)
            r.pop("figures_override", None)  # this summary passed the figure check
            if "read_check" in res:
                r["read_check"] = res["read_check"]
            done += 1
            log(f"  summarized {r['ticker']} {r['form']} {r['date']}: {r['headline']}")
        fetch.save(r)
    return done


def latest_business_day(d: dt.date) -> dt.date:
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--backfill", type=int, default=0, help="also process this many days before --date")
    ap.add_argument("--tickers", nargs="+")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-ai", action="store_true", help="skip Claude summaries")
    ap.add_argument("--resummarize", action="store_true", help="redo existing summaries")
    ap.add_argument("--site-only", action="store_true")
    args = ap.parse_args(argv)

    cfg = config.load()
    if args.site_only:
        stats = build_site.Site().build(universe.load())
        log(f"site: {stats}")
        return 0

    edgar = Edgar()
    univ = universe.build(edgar, cfg, args.tickers)
    log(f"tracking {len(univ)} companies ({cfg.get('mode')} mode): {', '.join(c['ticker'] for c in univ)}")

    end = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    days = [end - dt.timedelta(days=i) for i in range(args.backfill, -1, -1)]
    days = [d for d in days if d.weekday() < 5]

    new_recs, day_counts = [], {}
    for d in days:
        recs, counts = fetch.fetch_day(edgar, d, univ, log=log)
        new_recs += recs
        if counts["total"]:
            day_counts[d.isoformat()] = counts

    if args.dry_run:
        t = Counter(r["tier"] for r in new_recs)
        log(json.dumps({"kept": len(new_recs), "by_tier": t, "kept_forms": Counter(r["form"] for r in new_recs),
                        "all_filings": sum(c["total"] for c in day_counts.values())}, indent=1))
        log(f"SEC requests made: {edgar.requests_made}")
        return 0

    summ = Summarizer(cfg["models"], cfg.get("daily_token_budget", 3_000_000), log=log)
    if args.no_ai:
        summ.client = None
    if not summ.enabled:
        log(f"summaries skipped: {summ.disabled_reason or 'disabled'}")
    n = summarize_records(edgar, summ, new_recs, force=args.resummarize)
    log(f"summarized {n} filings; ~{summ.used:,} input tokens")

    # Links and digests are recomputed over everything we have, so older pages pick up new back-links.
    all_recs = build_site.load_records()
    tracked = {c["cik"] for c in univ}
    all_recs = [r for r in all_recs if r["cik"] in tracked]
    links.link_all(all_recs)
    for r in all_recs:
        fetch.save(r)
    for d, counts in day_counts.items():
        digest.save_counts(d, counts)
    by_week = defaultdict(list)
    for r in all_recs:
        by_week[digest.week_id(r["date"])].append(r)
    for w in sorted({digest.week_id(d) for d in day_counts}):
        dg = digest.build(w, by_week[w], digest.week_counts(w), summ)
        log(f"digest {w}: {dg.get('headline')}")

    stats = build_site.Site().build(univ)
    log(f"site: {stats}; SEC requests: {edgar.requests_made}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
