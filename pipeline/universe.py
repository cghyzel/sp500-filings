"""The set of companies we track: S&P 500 constituents (or the top 10 for the design trial), keyed by CIK."""
from __future__ import annotations

import csv
import io
import json

import requests

from . import config
from .edgar import Edgar

UNIVERSE_FILE = config.DATA / "universe.json"


def _norm(t: str) -> str:
    return t.upper().replace(".", "-").strip()


def load_constituents(url: str) -> list[dict]:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(r.text)))
    out = []
    for row in rows:
        out.append({
            "ticker": row.get("Symbol", "").strip(),
            "name": row.get("Security", "").strip(),
            "sector": row.get("GICS Sector", "").strip(),
            "industry": row.get("GICS Sub-Industry", "").strip(),
            "cik": int(row["CIK"]) if row.get("CIK", "").strip().isdigit() else None,
        })
    return out


def build(edgar: Edgar, cfg: dict | None = None, tickers: list[str] | None = None) -> list[dict]:
    """Resolve the configured tickers to CIKs and SEC company details. Writes data/universe.json."""
    cfg = cfg or config.load()
    sec = edgar.get_json("https://www.sec.gov/files/company_tickers.json", cache=False)
    by_ticker = {_norm(v["ticker"]): v for v in sec.values()}
    try:
        cons = load_constituents(cfg["constituents_url"])
    except Exception:
        cons = []
    cons_by_ticker = {_norm(c["ticker"]): c for c in cons}

    if tickers:
        wanted = tickers
    elif cfg.get("mode") == "sp500":
        if not cons:
            raise RuntimeError("could not load S&P 500 constituents")
        wanted = [c["ticker"] for c in cons]
    else:
        wanted = cfg["top10"]

    companies: dict[int, dict] = {}
    for t in wanted:
        nt = _norm(t)
        c = cons_by_ticker.get(nt, {})
        cik = c.get("cik") or (by_ticker.get(nt) or {}).get("cik_str")
        if not cik:
            print(f"warning: no CIK for {t}")
            continue
        cik = int(cik)
        if cik in companies:
            companies[cik]["tickers"].append(t)
            continue
        companies[cik] = {
            "ticker": t,
            "tickers": [t],
            "cik": cik,
            "name": c.get("name") or (by_ticker.get(nt) or {}).get("title", t),
            "sector": c.get("sector", ""),
            "industry": c.get("industry", ""),
        }

    # Other share classes of the same company (e.g. GOOG for GOOGL) from the SEC ticker list.
    for v in sec.values():
        co = companies.get(int(v["cik_str"]))
        tk = v["ticker"].replace("-", ".")
        if co and _norm(tk) not in [_norm(x) for x in co["tickers"]] and _norm(tk) in cons_by_ticker:
            co["tickers"].append(tk)

    # Former names and SEC details from the submissions API (one request per company).
    for co in companies.values():
        sub = edgar.get_json(f"https://data.sec.gov/submissions/CIK{co['cik']:010d}.json", cache=False)
        if sub:
            co["sec_name"] = sub.get("name", "")
            co["former_names"] = [f["name"] for f in sub.get("formerNames", [])]
            co["sic"] = sub.get("sicDescription", "")
            co["fiscal_year_end"] = sub.get("fiscalYearEnd", "")
            co["exchange"] = listing_exchange(co["ticker"], sub)
            if not co["sector"]:
                co["sector"] = sub.get("sicDescription", "")

    result = sorted(companies.values(), key=lambda c: wanted.index(c["ticker"]) if c["ticker"] in wanted else 999)
    UNIVERSE_FILE.parent.mkdir(parents=True, exist_ok=True)
    UNIVERSE_FILE.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def load() -> list[dict]:
    return json.loads(UNIVERSE_FILE.read_text(encoding="utf-8"))


EXCHANGE_CODES = {"Nasdaq": "NASDAQ", "NYSE": "NYSE", "CBOE": "CBOE", "NYSE American": "AMEX", "NYSE Arca": "AMEX"}


def listing_exchange(ticker: str, sub: dict) -> str:
    """The exchange the company's main ticker trades on, as a market-data code (e.g. NASDAQ, NYSE)."""
    tickers = [t.replace("-", ".").upper() for t in sub.get("tickers", [])]
    exchanges = sub.get("exchanges", [])
    i = tickers.index(ticker.upper()) if ticker.upper() in tickers else 0
    name = exchanges[i] if i < len(exchanges) else ""
    return EXCHANGE_CODES.get(name, (name or "").upper())
