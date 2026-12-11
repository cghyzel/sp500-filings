"""Turn filing documents into text the summarizer can use, and pull headline numbers from XBRL."""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from . import forms
from .edgar import Edgar, document_url

MAX_CHARS_MAJOR = 120_000   # about 30k tokens (earnings releases)
# 10-K/10-Q/20-F/40-F reports are sent whole up to this size (about 250k tokens); a typical 10-Q is
# 200k characters and a 10-K 400-800k. Larger ones send the cover, risk factors and MD&A in full.
MAX_CHARS_FULL_REPORT = 1_000_000
MIN_CHARS_REPORT = 20_000    # anything shorter is an exhibit index or a failed download, not a report
ANNUAL_REPORTS = ("10-K", "20-F", "40-F")
PERIODIC_REPORTS = ANNUAL_REPORTS + ("10-Q",)
MAX_CHARS_STANDARD = 24_000


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    for tag in soup.find_all(re.compile(r"^ix:header$", re.I)):
        tag.decompose()
    for tag in soup.find_all(style=re.compile(r"display:\s*none", re.I)):
        tag.decompose()
    text = soup.get_text("\n")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _longest_section(text: str, start_pat: str, end_pat: str) -> str:
    """Section text between a heading and the next heading; the longest match skips the table of contents."""
    best = ""
    for m in re.finditer(start_pat, text, re.I):
        end = re.compile(end_pat, re.I).search(text, m.end())
        chunk = text[m.start(): end.start() if end else m.start() + 200_000]
        if len(chunk) > len(best):
            best = chunk
    return best


SECTIONS = {
    "10-K": [
        ("Business", r"\n\s*Item\s*1\.?\s*Business\b", r"\n\s*Item\s*1A\.?"),
        ("Risk factors", r"\n\s*Item\s*1A\.?\s*Risk\s+Factors", r"\n\s*Item\s*1B\.?|\n\s*Item\s*1C\.?|\n\s*Item\s*2\.?"),
        ("MD&A", r"\n\s*Item\s*7\.?\s*Management.s\s+Discussion", r"\n\s*Item\s*7A\.?|\n\s*Item\s*8\.?"),
    ],
    "10-Q": [
        ("MD&A", r"\n\s*Item\s*2\.?\s*Management.s\s+Discussion", r"\n\s*Item\s*3\.?|\n\s*Item\s*4\.?"),
        ("Risk factors", r"\n\s*Item\s*1A\.?\s*Risk\s+Factors", r"\n\s*Item\s*2\.?|\n\s*Item\s*5\.?|\n\s*Item\s*6\.?"),
        ("Legal proceedings", r"\n\s*Item\s*1\.?\s*Legal\s+Proceedings", r"\n\s*Item\s*1A\.?"),
    ],
}
# Share of the character budget for each section, in order.
SECTION_SHARE = {"Business": 0.15, "Risk factors": 0.25, "MD&A": 0.6, "Legal proceedings": 0.15}


def major_report_text(text: str, form: str, budget_total: int = MAX_CHARS_MAJOR) -> str:
    base = "10-K" if form.startswith(("10-K", "20-F", "40-F")) else "10-Q"
    parts = []
    for name, start, end in SECTIONS[base]:
        sec = _longest_section(text, start, end)
        if sec:
            budget = int(budget_total * SECTION_SHARE[name])
            parts.append(f"=== {name} ===\n{sec[:budget]}")
    if not parts:
        return text[:budget_total]
    return "\n\n".join(parts)


def is_periodic_report(rec: dict) -> bool:
    return forms.base_form(rec["form"]) in PERIODIC_REPORTS


def report_document(edgar: Edgar, rec: dict) -> dict:
    """The full text of a 10-K/10-Q/20-F/40-F, checked to be the report itself.

    Returns {"text", "chars", "truncated", "problem"}; `problem` is set when the document couldn't be
    fetched or doesn't look like the report, in which case nothing should be summarized."""
    out = {"text": "", "chars": 0, "truncated": False, "problem": None}
    if not rec.get("primary"):
        out["problem"] = "no primary document listed"
        return out
    raw = edgar.get_text(rec["url_primary"], allow_404=True) or ""
    text = html_to_text(raw) if "<" in raw[:2000] else raw
    out["chars"] = len(text)
    base = forms.base_form(rec["form"])
    cover = " ".join(text[:8000].split()).upper()
    if len(text) < MIN_CHARS_REPORT:
        out["problem"] = f"document is only {len(text):,} characters"
    elif f"FORM {base}" not in cover and f"FORM {base.replace('-', '')}" not in cover:
        out["problem"] = f"cover page doesn't say FORM {base}"
    if out["problem"]:
        return out
    if len(text) > MAX_CHARS_FULL_REPORT:
        out["truncated"] = True
        text = (text[:30_000] + "\n\n[... later cover and front matter omitted ...]\n\n"
                + major_report_text(text, rec["form"], MAX_CHARS_FULL_REPORT - 30_000))
    out["text"] = text
    return out


def exhibit_docs(rec: dict, prefix: str = "EX-99") -> list[dict]:
    return [d for d in rec.get("documents", []) if d["type"].upper().startswith(prefix)]


def filing_text(edgar: Edgar, rec: dict) -> str:
    """The text to summarize for one filing, sized for its tier."""
    if not rec.get("primary"):
        return ""
    raw = edgar.get_text(rec["url_primary"], allow_404=True) or ""
    text = html_to_text(raw) if "<" in raw[:2000] else raw
    form = rec["form"]
    if rec["tier"] == "major" and form.startswith(("10-K", "10-Q", "20-F", "40-F")):
        return major_report_text(text, form)
    if form.startswith("8-K") or form.startswith("6-K"):
        # The 8-K body is short; the substance (press release, presentation) is in EX-99 exhibits.
        budget = MAX_CHARS_MAJOR if rec["tier"] == "major" else MAX_CHARS_STANDARD
        parts = [text[: budget // 4]]
        for d in exhibit_docs(rec)[:2]:
            ex = edgar.get_text(document_url(rec["cik"], rec["acc"], d["name"]), allow_404=True) or ""
            parts.append(f"=== Exhibit {d['type']} ({d['desc']}) ===\n" + html_to_text(ex)[: budget // 2])
        return "\n\n".join(parts)[:budget]
    return text[:MAX_CHARS_STANDARD]


# Headline XBRL concepts, with alternates companies use.
CONCEPTS = [
    ("Revenue", ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                 "RevenuesNetOfInterestExpense"], "USD"),
    ("Operating income", ["OperatingIncomeLoss"], "USD"),
    ("Net income", ["NetIncomeLoss", "ProfitLoss"], "USD"),
    ("Diluted EPS", ["EarningsPerShareDiluted"], "USD/shares"),
    ("Operating cash flow", ["NetCashProvidedByUsedInOperatingActivities"], "USD"),
]


def _days(a: str, b: str) -> int:
    import datetime as dt
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def key_numbers(companyfacts: dict, acc: str, form: str) -> list[dict]:
    """Current-period value and prior-year comparison for headline concepts reported in this filing."""
    gaap = (companyfacts or {}).get("facts", {}).get("us-gaap", {})
    annual = form.startswith(("10-K", "20-F", "40-F"))
    out = []
    for label, names, unit in CONCEPTS:
        for name in names:
            facts = gaap.get(name, {}).get("units", {}).get(unit, [])
            mine = [f for f in facts if f.get("accn") == acc and f.get("start") and f.get("end")]
            if not mine:
                continue
            want = (330, 380) if annual else (80, 100)
            dur = [f for f in mine if want[0] <= _days(f["start"], f["end"]) <= want[1]]
            if not dur and not annual:
                # Cash flow in a 10-Q is year-to-date; use the longest period instead.
                longest = max(_days(f["start"], f["end"]) for f in mine)
                dur = [f for f in mine if _days(f["start"], f["end"]) == longest]
            if not dur:
                continue
            cur = max(dur, key=lambda f: f["end"])
            span = _days(cur["start"], cur["end"])
            prior = [f for f in dur if 350 <= _days(f["end"], cur["end"]) <= 380
                     and abs(_days(f["start"], f["end"]) - span) <= 10]
            row = {"label": label, "concept": name, "unit": unit, "value": cur["val"],
                   "period_end": cur["end"], "days": span}
            if prior:
                p = max(prior, key=lambda f: f["end"])
                row["prior"] = p["val"]
                if p["val"]:
                    row["change_pct"] = round((cur["val"] - p["val"]) / abs(p["val"]) * 100, 1)
            out.append(row)
            break
    return out


def fmt_number(v: float, unit: str) -> str:
    if unit == "USD/shares":
        return f"${v:,.2f}"
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e9:
        return f"{sign}${a / 1e9:,.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:,.1f}M"
    return f"{sign}${a:,.0f}"
