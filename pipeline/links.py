"""Cross-links between related filings, in both directions."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from . import forms


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _add(src: dict, dst: dict, rel: str, back: str) -> None:
    src.setdefault("links", [])
    dst.setdefault("referenced_by", [])
    if not any(l["acc"] == dst["acc"] for l in src["links"]):
        src["links"].append({"acc": dst["acc"], "rel": rel, "form": dst["form"], "date": dst["date"]})
    if not any(l["acc"] == src["acc"] for l in dst["referenced_by"]):
        dst["referenced_by"].append({"acc": src["acc"], "rel": back, "form": src["form"], "date": src["date"]})


def link_all(recs: list[dict]) -> None:
    for r in recs:
        r["links"], r["referenced_by"] = [], []
    by_cik = defaultdict(list)
    for r in recs:
        by_cik[r["cik"]].append(r)
    for rs in by_cik.values():
        rs.sort(key=lambda r: (r["date"], r["acc"]))
        for r in rs:
            form = r["form"]
            # Amendment -> original (same base form; same period of report when both have one).
            if forms.is_amendment(form):
                base = forms.base_form(form)
                cands = [o for o in rs if o["form"] == base and o["date"] <= r["date"] and o is not r
                         and (not r.get("period") or not o.get("period") or o["period"] == r["period"])]
                if base in forms.OWNERSHIP:  # a stake report amends the original about the same company
                    subj = (forms.stake_parties(r)[1] or {}).get("cik")
                    cands = [o for o in cands if (forms.stake_parties(o)[1] or {}).get("cik") == subj]
                if cands:
                    _add(r, cands[-1], "Amends", "Amended by")
            # Earnings 8-K -> the 10-Q/10-K for the same period, filed within 60 days after.
            if forms.base_form(form) == "8-K" and "2.02" in (r.get("items") or []):
                cands = [o for o in rs if forms.base_form(o["form"]) in ("10-Q", "10-K")
                         and 0 <= (_d(o["date"]) - _d(r["date"])).days <= 60]
                if cands:
                    _add(r, cands[0], "Full report", "Earnings release")
