"""Summaries written by a Claude Code agent instead of the Claude API (uses the Claude plan's usage).

The agent never edits data/ directly. This module prepares one job per pending major report, and
checks each answer before saving it:

    python -m pipeline.summaries export                  # write jobs for every pending major report
    python -m pipeline.summaries apply <acc>             # validate the job's answer.json and save it
    python -m pipeline.summaries figures                 # recheck the figures in every saved summary
    python -m pipeline.summaries digest-input <week>     # the week's ranked filings, for the digest
    python -m pipeline.summaries apply-digest <week>     # validate the week's digest answer and save it
    python -m pipeline.summaries status                  # pending reports and weeks

Each job folder (.cache/summary-jobs/<acc>/) holds document.txt (the full filing text), job.md (the
instructions for the reading agent) and, once written, answer.json. For 10-K/10-Q/20-F/40-F reports,
document.txt carries three verification codes (a third of the way in, two thirds, and at the end);
the answer must quote all three, which shows the agent read to the end, and the cover-page facts it
reports must match EDGAR's record (see summarize.read_check_problem). Every figure in any summary must
be in its filing (see figures.py), and every figure in a digest must be in the summaries it was written
from. --figures-ok saves one anyway, after looking the figures up, and records them as figures_override.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys

from . import config, digest, extract, fetch, figures, forms
from .build_site import load_records
from .edgar import Edgar
from .summarize import MAJOR_INSTRUCTIONS, REPORT_INSTRUCTIONS, SYSTEM, Summarizer, clean_codes, figure_check, read_check_problem, with_codes

JOBS = config.CACHE / "summary-jobs"
LINE_WIDTH = 400          # the Read tool truncates very long lines, so wrap them
REPORT_WORDS = (130, 280)  # one paragraph of about 150-250 words
RELEASE_WORDS = (100, 360)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _wrap(text: str) -> list[str]:
    lines = []
    for line in text.splitlines():
        while len(line) > LINE_WIDTH:
            cut = line.rfind(" ", 0, LINE_WIDTH)
            cut = cut if cut > LINE_WIDTH // 2 else LINE_WIDTH
            lines.append(line[:cut])
            line = line[cut:].lstrip()
        lines.append(line)
    return lines


def pending(recs: list[dict]) -> list[dict]:
    todo = [r for r in recs if r["tier"] == "major" and not r.get("summary")]
    return sorted(todo, key=lambda r: -digest.score(r))


def _answer_spec(report: bool) -> str:
    fields = {
        "headline": "one line, under 15 words, stating what happened",
        "summary": "plain text" + ("; ONE paragraph" if report else "; paragraphs separated by a blank line"),
        "importance": "integer 1 (routine) to 5 (market-moving) for this company",
        "tags": "up to 5 short topic tags",
    }
    if report:
        fields = {
            "document_check": {"company_name": "registrant name exactly as on the cover page",
                               "form": "form type as on the cover page, e.g. 10-Q",
                               "period_end": "period end date on the cover page, YYYY-MM-DD",
                               "sections_read": ["the Part/Item headings you read, in order"]},
            "verification_codes": ["code A", "code B", "code C, exactly as written in the document"],
            **fields,
        }
    return json.dumps(fields, indent=2)


def export(edgar: Edgar, accs: list[str] | None = None, log=print) -> list[dict]:
    recs = load_records()
    todo = [r for r in pending(recs) if not accs or r["acc"] in accs]
    facts_cache: dict[int, dict] = {}
    jobs = []
    for r in todo:
        folder = JOBS / r["acc"]
        if (folder / "answer.json").exists():
            jobs.append({"acc": r["acc"], "folder": str(folder), "status": "answered"})
            continue
        numbers = r.get("key_numbers") or []
        if forms.base_form(r["form"]) in ("10-K", "10-Q") and not numbers:
            if r["cik"] not in facts_cache:
                facts_cache[r["cik"]] = edgar.get_json(
                    f"https://data.sec.gov/api/xbrl/companyfacts/CIK{r['cik']:010d}.json",
                    cache=False, allow_404=True) or {}
            numbers = extract.key_numbers(facts_cache[r["cik"]], r["acc"], r["form"])
            r["key_numbers"] = numbers
            fetch.save(r)
        report = extract.is_periodic_report(r)
        codes: list[str] = []
        if report:
            doc = extract.report_document(edgar, r)
            if doc["problem"]:
                log(f"skip {r['ticker']} {r['form']} {r['date']}: {doc['problem']}")
                continue
            lines, codes = with_codes(_wrap(doc["text"]))
            chars, truncated = doc["chars"], doc["truncated"]
            instructions = REPORT_INSTRUCTIONS.format(form=r["form"])
        else:
            text = extract.filing_text(edgar, r)
            if len(text) < 1000:
                log(f"skip {r['ticker']} {r['form']} {r['date']}: filing text is only {len(text)} characters")
                continue
            lines, chars, truncated = _wrap(text), len(text), False
            instructions = MAJOR_INSTRUCTIONS
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        (folder / "document.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        header = Summarizer._header(r, numbers)
        reading = (
            f"document.txt has {len(lines):,} lines. Read ALL of it with the Read tool in consecutive "
            "chunks (offset/limit, about 1,500 lines at a time) from line 1 to the last line. Do not skip "
            "ahead and do not search the file for shortcuts; the summary must reflect the whole report. "
            "The document contains three verification codes (A, B, C) at different points; copy each one "
            "into 'verification_codes' when you reach it.\n" if report else
            f"document.txt has {len(lines):,} lines. Read ALL of it with the Read tool before writing.\n")
        (folder / "job.md").write_text(
            f"# Summarize {r['company']} {r['form']} filed {r['date']}\n\n"
            f"{SYSTEM}\n\n## Filing\n\n{header}\n"
            + ("Note: the report was too long to send whole, so it holds the cover page, risk factors "
               "and MD&A.\n" if truncated else "")
            + f"\n## How to read it\n\n{reading}\n## What to write\n\n{instructions}\n\n"
            f"## Answer\n\nWrite answer.json in this folder: a JSON object with exactly these fields.\n\n"
            f"```json\n{_answer_spec(report)}\n```\n", encoding="utf-8")
        (folder / "meta.json").write_text(json.dumps({
            "acc": r["acc"], "date": r["date"], "report": report, "chars": chars, "truncated": truncated,
            "lines": len(lines), "code_hashes": [_hash(c) for c in codes]}, indent=1), encoding="utf-8")
        jobs.append({"acc": r["acc"], "folder": str(folder), "status": "ready", "ticker": r["ticker"],
                     "form": r["form"], "date": r["date"], "lines": len(lines), "chars": chars})
    return jobs


def _words(s: str) -> int:
    return len(re.findall(r"\b\w[\w'.%$-]*", s))


def check_answer(rec: dict, meta: dict, ans: dict) -> str | None:
    """Why an agent's answer can't be saved, or None if it can."""
    for k, typ in (("headline", str), ("summary", str), ("importance", int), ("tags", list)):
        if not isinstance(ans.get(k), typ):
            return f"missing or invalid '{k}'"
    if not 1 <= ans["importance"] <= 5:
        return "importance must be 1-5"
    words = _words(ans["summary"])
    lo, hi = REPORT_WORDS if meta["report"] else RELEASE_WORDS
    if not lo <= words <= hi:
        return f"summary is {words} words; expected {lo}-{hi}"
    if meta["report"]:
        if "\n\n" in ans["summary"].strip():
            return "summary must be one paragraph"
        if [_hash(c) for c in clean_codes(ans)] != meta["code_hashes"]:
            return "verification codes don't match: the document wasn't read to the end"
        problem = read_check_problem(rec, ans.get("document_check") or {})
        if problem:
            return f"read check failed ({problem})"
    return None


def _document(acc: str) -> str:
    """The job's filing text, without the verification codes."""
    text = (JOBS / acc / "document.txt").read_text(encoding="utf-8")
    return re.sub(r"\[\[verification code [ABC]: \S+\]\]\n?", "", text)


def check_saved_figures() -> list[str]:
    """Recheck saved summaries against the filing texts still in the job cache."""
    out = []
    for r in load_records():
        if not r.get("summary"):
            continue
        name = f"{r['acc']} {r['ticker']} {r['form']} {r['date']}"
        if not (JOBS / r["acc"] / "document.txt").exists():
            out.append(f"{name}: not checked, no filing text in the cache")
            continue
        res = figures.check(f"{r['headline']}\n{r['summary']}", figures.Source(_document(r["acc"]), r.get("key_numbers")))
        out.append(f"{name}: {figures.problem(res) or 'ok'} ({res['figures']} figures, {res['computed']} computed)")
    records = load_records()
    for week in sorted({digest.week_id(r["date"]) for r in records}):
        d = digest.load(week)
        if d and d.get("ai"):
            top = digest.top_filings([r for r in records if digest.week_id(r["date"]) == week])
            res = digest.figure_check(d, top)
            out.append(f"digest {week}: {figures.problem(res) or 'ok'} ({res['figures']} figures)")
    return out


def apply(acc: str, model: str = "claude-sonnet-5-5", figures_ok: bool = False) -> str:
    folder = JOBS / acc
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    rec = fetch.load_existing(meta["date"], acc)
    if rec is None:
        return f"{acc}: no such record"
    try:
        ans = json.loads((folder / "answer.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return f"{acc}: no answer.json yet"
    except json.JSONDecodeError as e:
        return f"{acc}: answer.json is not valid JSON ({e})"
    problem = check_answer(rec, meta, ans)
    unfound = []
    if not problem:
        checked = figure_check(ans, _document(acc), rec.get("key_numbers") or [])
        unfound = checked["missing"]
        problem = None if figures_ok else figures.problem(checked)
    if problem:
        return f"{acc}: REJECTED: {problem}"
    rec.update(headline=ans["headline"].strip(), summary=ans["summary"].strip(), importance=ans["importance"],
               tags=[str(t) for t in ans["tags"][:5]], model=model, auto_headline=False)
    if meta["report"]:
        rec["read_check"] = {**ans["document_check"], "chars": meta["chars"], "truncated": meta["truncated"]}
    rec.pop("figures_override", None)
    if unfound:
        rec["figures_override"] = unfound
    fetch.save(rec)
    return f"{acc}: saved {rec['ticker']} {rec['form']}: {rec['headline']}"


def digest_input(week: str) -> dict:
    recs = [r for r in load_records() if digest.week_id(r["date"]) == week]
    top = digest.top_filings(recs)
    return {
        "week": week, "label": digest.week_label(week),
        "instructions": (
            "Write the week's 'major developments' digest as JSON with 'headline' (under 15 words) and "
            "'summary': one short paragraph per development (most important first, at most 10), each "
            "starting with the company name and ending with its reference like [3]; paragraphs separated "
            "by a blank line. Where several filings tell one story (an earnings release and its 10-Q), "
            "cover them in one paragraph. Use only the facts below; no investment advice."),
        "filings": [{"ref": i, "company": r["company"], "ticker": r["ticker"], "form": r["form"],
                     "date": r["date"], "headline": r.get("headline") or r["form_desc"],
                     "summary": r.get("summary") or ""} for i, r in enumerate(top)],
    }


def apply_digest(week: str, answer_path: str, model: str = "claude-sonnet-5-5", figures_ok: bool = False) -> str:
    ans = json.loads(open(answer_path, encoding="utf-8").read())
    if not isinstance(ans.get("headline"), str) or not isinstance(ans.get("summary"), str):
        return f"{week}: REJECTED: needs 'headline' and 'summary' strings"
    n = len(digest_input(week)["filings"])
    refs = {int(x) for x in re.findall(r"\[(\d+)\]", ans["summary"])}
    if not refs or max(refs) >= n:
        return f"{week}: REJECTED: references must be [0]-[{n - 1}]"
    recs = [r for r in load_records() if digest.week_id(r["date"]) == week]
    checked = digest.figure_check(ans, digest.top_filings(recs))
    if checked["missing"] and not figures_ok:
        return f"{week}: REJECTED: {figures.problem(checked)}"
    d = digest.build(week, recs, digest.week_counts(week), None, force=True)
    if checked["missing"]:
        d["figures_override"] = checked["missing"]
    d.update(headline=ans["headline"].strip(), summary=ans["summary"].strip(), ai=True, model=model)
    digest.digest_path(week).write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return f"{week}: saved digest: {d['headline']}"


def status() -> dict:
    recs = load_records()
    weeks = sorted({digest.week_id(r["date"]) for r in recs})
    return {"pending_reports": [f"{r['acc']} {r['ticker']} {r['form']} {r['date']}" for r in pending(recs)],
            "weeks_without_ai_digest": [w for w in weeks
                                        if digest_input(w)["filings"] and not (digest.load(w) or {}).get("ai")]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("accs", nargs="*")
    a = sub.add_parser("apply")
    a.add_argument("accs", nargs="+")
    a.add_argument("--model", default="claude-sonnet-5-5")
    a.add_argument("--figures-ok", action="store_true", help="save even if a figure isn't found; look it up first")
    sub.add_parser("figures")
    di = sub.add_parser("digest-input")
    di.add_argument("week")
    ad = sub.add_parser("apply-digest")
    ad.add_argument("week")
    ad.add_argument("answer")
    ad.add_argument("--model", default="claude-sonnet-5-5")
    ad.add_argument("--figures-ok", action="store_true", help="save even if a figure isn't found; look it up first")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    if args.cmd == "export":
        print(json.dumps(export(Edgar(), args.accs or None), indent=1))
    elif args.cmd == "apply":
        results = [apply(acc, args.model, args.figures_ok) for acc in args.accs]
        print("\n".join(results))
        return 0 if all(": saved " in r for r in results) else 1
    elif args.cmd == "figures":
        results = check_saved_figures()
        print("\n".join(results))
        return 1 if any("not found" in r for r in results) else 0
    elif args.cmd == "digest-input":
        print(json.dumps(digest_input(args.week), indent=1, ensure_ascii=False))
    elif args.cmd == "apply-digest":
        r = apply_digest(args.week, args.answer, args.model, args.figures_ok)
        print(r)
        return 1 if "REJECTED" in r else 0
    else:
        print(json.dumps(status(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
