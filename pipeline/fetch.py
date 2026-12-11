"""Find every filing by a tracked company on a given day and record its metadata.

Backbone: EDGAR's daily form index (one file per business day listing every filing).
Per filing: the "-index.htm" page gives the period of report, 8-K items, filers and documents.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

from . import config, forms
from .edgar import Edgar, document_url, filing_index_url

INDEX_LINE = re.compile(r"^(?P<form>\S.*?)\s{2,}(?P<company>\S.*?)\s{2,}(?P<cik>\d+)\s+(?P<date>\d{8})\s+(?P<file>edgar/\S+)\s*$")


def quarter(d: dt.date) -> int:
    return (d.month - 1) // 3 + 1


def daily_index_url(d: dt.date) -> str:
    return f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{quarter(d)}/form.{d:%Y%m%d}.idx"


def parse_daily_index(text: str) -> list[dict]:
    rows, started = [], False
    for line in text.splitlines():
        if not started:
            started = line.startswith("-----")
            continue
        m = INDEX_LINE.match(line)
        if not m:
            continue
        acc = Path(m["file"]).stem
        rows.append({
            "form": m["form"].strip(),
            "company": m["company"].strip(),
            "cik": int(m["cik"]),
            "date": f"{m['date'][:4]}-{m['date'][4:6]}-{m['date'][6:]}",
            "acc": acc,
        })
    return rows


def _info(soup: BeautifulSoup, head: str) -> str | None:
    for h in soup.select("div.infoHead"):
        if h.get_text(strip=True).lower() == head.lower():
            nxt = h.find_next_sibling("div", class_="info")
            if nxt:
                return nxt.get_text("\n", strip=True)
    return None


def parse_index_page(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    meta: dict = {}
    meta["period"] = _info(soup, "Period of Report")
    meta["accepted"] = _info(soup, "Accepted")
    items_txt = _info(soup, "Items") or ""
    meta["items"] = re.findall(r"Item\s+(\d\.\d\d)", items_txt)
    docs = []
    for table in soup.select("table.tableFile"):
        kind = table.get("summary", "")
        for tr in table.select("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 4:
                continue
            a = tds[2].find("a")
            if not a:
                continue
            href = a.get("href", "")
            name = href.split("/", 6)[-1] if "/Archives/edgar/data/" in href else a.get_text(strip=True)
            # strip "/Archives/edgar/data/<cik>/<acc>/" prefix, keep sub-paths like xslF345X05/x.xml
            m = re.search(r"/Archives/edgar/data/\d+/\d+/(.+)$", href)
            if m:
                name = m.group(1)
            if name.startswith("ix?doc="):
                name = name.split("/")[-1]
            docs.append({
                "seq": tds[0].get_text(strip=True),
                "desc": tds[1].get_text(" ", strip=True),
                "name": name,
                "type": tds[3].get_text(strip=True),
                "table": "data" if "Data" in kind else "doc",
            })
    meta["documents"] = docs
    filers = []
    for div in soup.select("div#filerDiv, div.companyInfo"):
        span = div.select_one("span.companyName")
        if not span:
            continue
        txt = span.get_text(" ", strip=True)
        m = re.match(r"(?P<name>.+?)\s*\((?P<role>[^)]+)\)\s*CIK", txt)
        cikm = re.search(r"CIK\s*:?\s*(\d+)", txt)
        ident = div.select_one("p.identInfo") or div.select_one(".identInfo")
        file_no = None
        if ident:
            fm = re.search(r"File No\.?:\s*([\d-]+)", ident.get_text(" ", strip=True))
            file_no = fm.group(1) if fm else None
        filers.append({
            "name": (m["name"] if m else txt.split("(")[0]).strip(),
            "role": (m["role"] if m else "").strip(),
            "cik": int(cikm.group(1)) if cikm else None,
            "file_no": file_no,
        })
    meta["filers"] = filers
    return meta


def primary_document(form: str, docs: list[dict]) -> str | None:
    """The main document: for XML insider forms the raw .xml, otherwise the first doc of the form's type."""
    base = forms.base_form(form)
    if base in ("3", "4", "5", "144", "SC 13G", "SCHEDULE 13G", "SCHEDULE 13D"):
        for d in docs:
            if d["name"].endswith(".xml") and "/" not in d["name"]:
                return d["name"]
    for d in docs:
        if d["type"].upper() == form.upper() and d["table"] == "doc":
            return d["name"]
    for d in docs:
        if d["table"] == "doc" and d["name"].lower().endswith((".htm", ".html", ".txt")):
            return d["name"]
    return docs[0]["name"] if docs else None


def record_path(rec: dict) -> Path:
    y, m, d = rec["date"].split("-")
    return config.FILINGS / y / m / d / f"{rec['acc']}.json"


def save(rec: dict) -> None:
    p = record_path(rec)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")


def load_existing(date: str, acc: str) -> dict | None:
    y, m, d = date.split("-")
    p = config.FILINGS / y / m / d / f"{acc}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


_SUBMISSIONS: dict[int, dict] = {}


def submissions(edgar: Edgar, cik: int) -> dict:
    """The company's recent filings list (near real time), fetched once per run."""
    if cik not in _SUBMISSIONS:
        _SUBMISSIONS[cik] = edgar.get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
                                           cache=False, allow_404=True) or {}
    return _SUBMISSIONS[cik]


def submission_rows(edgar: Edgar, day: dt.date, universe: list[dict]) -> list[dict]:
    """Filings on `day` from each company's recent-filings list, with 8-K items, period and primary document."""
    rows = []
    for co in universe:
        rec = submissions(edgar, co["cik"]).get("filings", {}).get("recent", {})
        for i, d in enumerate(rec.get("filingDate", [])):
            if d == day.isoformat():
                rows.append({"form": rec["form"][i], "company": co["name"], "cik": co["cik"], "date": d,
                             "acc": rec["accessionNumber"][i],
                             "items": [x.strip() for x in (rec["items"][i] or "").split(",") if x.strip()],
                             "period": rec["reportDate"][i] or None, "primary": rec["primaryDocument"][i] or None})
    return rows


# Forms that can be a major report or a notable event; every other filing is only counted.
CANDIDATE_FORMS = {"10-K", "10-Q", "20-F", "40-F", "8-K", "NT 10-K", "NT 10-Q", "SC 13D", "SCHEDULE 13D",
                   "S-4", "SC TO-T", "SC TO-I", "SC 14D9", "SC 13E3", "10-12B", "DEFM14A", "DEF 14A"}
NOTABLE_SCORE = 5


def is_kept(rec: dict) -> bool:
    from .digest import score
    return rec["tier"] == "major" or score(rec) >= NOTABLE_SCORE


def fetch_day(edgar: Edgar, day: dt.date, universe: list[dict], log=print) -> tuple[list[dict], dict]:
    """Major reports and notable events by tracked companies on one day, plus counts of all filings.

    Sources: EDGAR's daily index (complete, but published with a lag) and each company's recent-filings
    list (near real time). Only major reports and notable events are stored; everything else is linked
    on EDGAR and only counted here."""
    by_cik = {c["cik"]: c for c in universe}
    text = edgar.get_text(daily_index_url(day), allow_404=True, cache=day < dt.date.today() - dt.timedelta(days=1))
    rows: dict[tuple, dict] = {}
    for r in ([r for r in parse_daily_index(text) if r["cik"] in by_cik] if text else []):
        rows.setdefault((r["acc"], r["cik"]), r)
    for r in submission_rows(edgar, day, universe):
        rows[(r["acc"], r["cik"])] = {**rows.get((r["acc"], r["cik"]), {}), **r}
    if text is None:
        log(f"{day}: daily index not published yet; using company filing lists")
    counts = {"total": len(rows), "by_form": {}, "by_ticker": {}}
    for r in rows.values():
        counts["by_form"][r["form"]] = counts["by_form"].get(r["form"], 0) + 1
        t = by_cik[r["cik"]]["ticker"]
        counts["by_ticker"][t] = counts["by_ticker"].get(t, 0) + 1
    out = []
    for r in rows.values():
        if forms.base_form(r["form"]) not in CANDIDATE_FORMS:
            continue
        co = by_cik[r["cik"]]
        rec = load_existing(r["date"], r["acc"])
        if not (rec and rec.get("cik") == co["cik"]):
            rec = build_record(edgar, r, co)
            if not is_kept(rec):
                continue
            save(rec)
        out.append(rec)
    log(f"{day}: {counts['total']} filings by tracked companies; {len(out)} major or notable")
    return out, counts


def build_record(edgar: Edgar, row: dict, co: dict) -> dict:
    form = row["form"]
    cat, _, desc = forms.form_info(form)
    rec = {"acc": row["acc"], "cik": co["cik"], "ticker": co["ticker"], "company": co["name"], "form": form,
           "date": row["date"], "category": cat, "form_desc": desc,
           "url_index": filing_index_url(co["cik"], row["acc"]),
           "items": row.get("items") or [], "period": row.get("period"), "primary": row.get("primary"),
           "filers": [], "documents": []}
    base = forms.base_form(form)
    rec["tier"] = forms.tier(form, rec["items"])
    # The filing's index page is needed for major reports (exhibits), ownership filings (subject company)
    # and 8-Ks the company list didn't cover (items).
    need_page = (rec["tier"] == "major" or base in forms.OWNERSHIP
                 or (base == "8-K" and not rec["items"]) or not rec["primary"])
    if need_page:
        html = edgar.get_text(rec["url_index"], allow_404=True)
        if html:
            meta = parse_index_page(html)
            rec["items"] = rec["items"] or meta["items"]
            rec["period"] = rec["period"] or meta["period"]
            rec["filers"] = meta["filers"]
            rec["documents"] = [d for d in meta["documents"] if d["table"] == "doc"]
            rec["primary"] = rec["primary"] or primary_document(form, meta["documents"])
            rec["tier"] = forms.tier(form, rec["items"])
    rec["url_primary"] = document_url(co["cik"], row["acc"], rec["primary"]) if rec["primary"] else rec["url_index"]
    return rec
