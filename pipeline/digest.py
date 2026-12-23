"""Rank a week's filings and produce the weekly "major developments" digest."""
from __future__ import annotations

import datetime as dt
import json
import re

from . import config, figures, forms


def score(rec: dict) -> float:
    s = forms.FORM_WEIGHT.get(forms.base_form(rec["form"]), 0)
    for i in rec.get("items") or []:
        s = max(s, forms.ITEM_WEIGHT.get(i, 0)) + 0.5
    if rec.get("importance"):
        s += rec["importance"] * 1.5
    if forms.is_amendment(rec["form"]):
        s -= 1
    if forms.base_form(rec["form"]) == "8-K" and set(rec.get("items") or []) <= {"7.01", "9.01", "5.07"}:
        s -= 1
    return s


def top_filings(recs: list[dict], n: int = 12) -> list[dict]:
    cands = list(recs)
    cands.sort(key=lambda r: (-score(r), r["ticker"]))
    return [r for r in cands if score(r) > 1][:n]


def week_id(day: str | dt.date) -> str:
    """ISO week of a date, e.g. '2026-W50'."""
    d = dt.date.fromisoformat(day) if isinstance(day, str) else day
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_days(week: str) -> list[str]:
    """Monday to Friday of an ISO week."""
    y, w = week.split("-W")
    mon = dt.date.fromisocalendar(int(y), int(w), 1)
    return [(mon + dt.timedelta(days=i)).isoformat() for i in range(5)]


def week_label(week: str) -> str:
    days = [dt.date.fromisoformat(d) for d in week_days(week)]
    a, b = days[0], days[-1]
    return (f"{a.day}–{b.day} {b:%b %Y}" if a.month == b.month
            else f"{a.day} {a:%b} – {b.day} {b:%b %Y}")


def save_counts(day: str, counts: dict) -> None:
    config.COUNTS.mkdir(parents=True, exist_ok=True)
    (config.COUNTS / f"{day}.json").write_text(json.dumps(counts, indent=1), encoding="utf-8")


def week_counts(week: str) -> dict:
    """Every filing by tracked companies that week, summed from the per-day counts."""
    out = {"total": 0, "by_form": {}, "by_ticker": {}, "by_day": {}}
    for d in week_days(week):
        p = config.COUNTS / f"{d}.json"
        if not p.exists():
            continue
        c = json.loads(p.read_text(encoding="utf-8"))
        out["total"] += c.get("total", 0)
        out["by_day"][d] = c.get("total", 0)
        for key in ("by_form", "by_ticker"):
            for k, n in c.get(key, {}).items():
                out[key][k] = out[key].get(k, 0) + n
    return out


def digest_path(week: str):
    return config.DIGESTS / f"{week}.json"


def load(week: str) -> dict | None:
    p = digest_path(week)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def figure_check(answer: dict, top: list[dict]) -> dict:
    """figures.check of a written digest against what it was written from: the top filings' headlines,
    summaries and key numbers. References like [3] aren't figures."""
    text = "\n".join(f"{r.get('headline') or r.get('form_desc', '')}\n{r.get('summary') or ''}" for r in top)
    source = figures.Source(text, [n for r in top for n in r.get("key_numbers") or []])
    return figures.check(re.sub(r"\[\d+\]", "", f"{answer['headline']}\n{answer['summary']}"), source)


def build(week: str, recs: list[dict], counts: dict, summarizer, force: bool = False) -> dict:
    """`recs` are the week's major reports and notable events; `counts` covers every filing that week."""
    top = top_filings(recs)
    existing = load(week)
    accs = [r["acc"] for r in top]
    if existing and existing.get("accs") == accs and existing.get("ai") and not force:
        existing.update(count=counts.get("total", 0), by_form=counts.get("by_form", {}),
                        by_ticker=counts.get("by_ticker", {}), by_day=counts.get("by_day", {}))
        digest_path(week).write_text(json.dumps(existing, indent=1, ensure_ascii=False), encoding="utf-8")
        return existing
    d = {"week": week, "label": week_label(week), "days": week_days(week), "accs": accs,
         "count": counts.get("total", len(recs)), "by_form": counts.get("by_form", {}),
         "by_ticker": counts.get("by_ticker", {}), "by_day": counts.get("by_day", {}),
         "ai": False, "headline": None, "summary": None}
    res = summarizer.digest(week_label(week), top) if summarizer and summarizer.enabled else None
    problem = res and figures.problem(figure_check(res, top))
    if problem:
        print(f"  digest {week}: {problem}; left unwritten")
        res = None
    if res:
        d.update(headline=res["headline"], summary=res["summary"], ai=True, model=res.get("model"))
    elif top:
        d["headline"] = f"{top[0]['company']} · {top[0].get('headline') or top[0]['form_desc']}"
    config.DIGESTS.mkdir(parents=True, exist_ok=True)
    digest_path(week).write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return d
