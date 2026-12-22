"""What each SEC form is, and how the pipeline treats it.

Tiers:
  major    - 1-2 paragraph summary from the "major" model (10-K, 10-Q, earnings 8-K)
  standard - listed as a notable event when its score is high enough (no AI summary)
  rollup   - no AI; grouped into one line per company per day (insider forms, bulk note supplements)
  index    - listed with its description only
"""
from __future__ import annotations

import re

CATEGORIES = {
    "periodic": "Periodic reports",
    "current": "Current reports (8-K)",
    "proxy": "Proxy and shareholder votes",
    "insider": "Insider trading and ownership",
    "offering": "Securities offerings",
    "deal": "Mergers, tender offers and spinoffs",
    "other": "Other filings",
}

# form -> (category, tier, short description). Amendments ("/A") inherit from the base form.
FORMS: dict[str, tuple[str, str, str]] = {
    "10-K": ("periodic", "major", "Annual report: business, risk factors, MD&A and audited financial statements."),
    "10-Q": ("periodic", "major", "Quarterly report: unaudited financials, MD&A and updates for Q1-Q3."),
    "NT 10-K": ("periodic", "standard", "Notice of late annual report; often a warning sign."),
    "NT 10-Q": ("periodic", "standard", "Notice of late quarterly report; often a warning sign."),
    "11-K": ("periodic", "index", "Annual report of an employee stock or 401(k) plan."),
    "SD": ("periodic", "standard", "Specialized disclosure: conflict minerals or resource-extraction payments."),
    "ARS": ("periodic", "index", "Glossy annual report sent to shareholders."),
    "20-F": ("periodic", "major", "Annual report of a foreign private issuer."),
    "40-F": ("periodic", "major", "Annual report of a Canadian issuer."),
    "6-K": ("current", "standard", "Current report of a foreign private issuer."),
    "8-K": ("current", "standard", "Current report on a material event, identified by numbered Items."),
    "DEF 14A": ("proxy", "standard", "Definitive proxy statement: executive pay, director elections, shareholder proposals."),
    "PRE 14A": ("proxy", "standard", "Preliminary proxy statement for an unusual vote."),
    "DEFA14A": ("proxy", "standard", "Additional proxy materials (letters, presentations, rebuttals)."),
    "DEFM14A": ("proxy", "standard", "Merger proxy for a shareholder vote on a deal."),
    "PX14A6G": ("proxy", "index", "Exempt solicitation: an investor urging a vote."),
    "3": ("insider", "rollup", "Initial statement of an insider's ownership."),
    "4": ("insider", "rollup", "Change in insider ownership (buy, sell, grant, exercise), due in 2 business days."),
    "5": ("insider", "rollup", "Annual catch-up of insider transactions."),
    "144": ("insider", "rollup", "Notice of an insider's proposed sale of restricted or control stock."),
    "SC 13D": ("insider", "standard", "Stake above 5% whose holder may seek influence, or doesn't qualify for the shorter Schedule 13G."),
    "SCHEDULE 13D": ("insider", "standard", "Stake above 5% whose holder may seek influence, or doesn't qualify for the shorter Schedule 13G."),
    "SC 13G": ("insider", "rollup", "Passive stake above 5% (index funds, large asset managers)."),
    "SCHEDULE 13G": ("insider", "rollup", "Passive stake above 5% (index funds, large asset managers)."),
    "13F-HR": ("insider", "index", "Quarterly holdings report of an institutional investment manager."),
    "S-1": ("offering", "standard", "Full registration statement (IPOs, spinoffs)."),
    "S-3": ("offering", "standard", "Shelf registration for quick future sales of stock or debt."),
    "S-3ASR": ("offering", "standard", "Automatic shelf registration for well-known seasoned issuers."),
    "S-4": ("deal", "standard", "Registers stock issued in a merger or exchange offer."),
    "S-8": ("offering", "index", "Registers stock for employee benefit plans."),
    "424B1": ("offering", "standard", "Prospectus with final offering terms."),
    "424B2": ("offering", "standard", "Prospectus supplement: priced notes or debt off a shelf."),
    "424B3": ("offering", "standard", "Prospectus supplement with updated information."),
    "424B4": ("offering", "standard", "Prospectus with final offering terms."),
    "424B5": ("offering", "standard", "Prospectus supplement: a stock or bond sale off a shelf has priced."),
    "424B7": ("offering", "standard", "Prospectus supplement for resales by holders."),
    "FWP": ("offering", "standard", "Free writing prospectus: term sheets and offering marketing."),
    "POS AM": ("offering", "index", "Post-effective amendment to a registration statement."),
    "POSASR": ("offering", "index", "Post-effective amendment to an automatic shelf."),
    "425": ("deal", "standard", "Communications about a pending business combination."),
    "SC TO-T": ("deal", "standard", "Third-party tender offer."),
    "SC TO-I": ("deal", "standard", "Issuer tender offer (often a buyback)."),
    "SC TO-C": ("deal", "standard", "Pre-commencement tender offer communication."),
    "SC 14D9": ("deal", "standard", "Target's recommendation on a tender offer."),
    "SC 13E3": ("deal", "standard", "Going-private transaction by affiliates."),
    "10-12B": ("deal", "standard", "Registers the stock of a spinoff company."),
    "8-A12B": ("other", "index", "Registers a class of securities on an exchange."),
    "25-NSE": ("other", "index", "Exchange notice removing a security from listing."),
    "25": ("other", "index", "Removal of a security from listing."),
    "15-12B": ("other", "index", "Termination of SEC registration."),
    "CORRESP": ("other", "index", "Company letter to SEC staff during a filing review."),
    "UPLOAD": ("other", "index", "SEC staff comment letter."),
    "IRANNOTICE": ("other", "index", "Notice of Iran-related activities disclosed in a periodic report."),
}

ITEMS_8K = {
    "1.01": "Entry into a material agreement",
    "1.02": "Termination of a material agreement",
    "1.03": "Bankruptcy or receivership",
    "1.04": "Mine safety",
    "1.05": "Material cybersecurity incident",
    "2.01": "Acquisition or disposition completed",
    "2.02": "Results of operations (earnings)",
    "2.03": "New direct financial obligation",
    "2.04": "Triggering events (debt acceleration)",
    "2.05": "Exit or disposal costs (restructuring)",
    "2.06": "Material impairment",
    "3.01": "Delisting notice",
    "3.02": "Unregistered sale of equity",
    "3.03": "Changes to security holders' rights",
    "4.01": "Change of auditor",
    "4.02": "Non-reliance on prior financials (restatement)",
    "5.01": "Change in control",
    "5.02": "Director or officer changes",
    "5.03": "Bylaw, charter or fiscal-year change",
    "5.04": "Suspension of employee plan trading",
    "5.05": "Code of ethics change or waiver",
    "5.07": "Shareholder vote results",
    "5.08": "Shareholder director nominations",
    "7.01": "Regulation FD disclosure",
    "8.01": "Other events",
    "9.01": "Financial statements and exhibits",
}

# Importance weights used to rank the daily digest.
ITEM_WEIGHT = {
    "1.03": 10, "4.02": 9, "1.05": 8, "2.01": 7, "5.01": 7, "2.06": 6, "2.05": 6, "1.01": 5,
    "2.02": 5, "5.02": 5, "4.01": 5, "2.04": 6, "3.01": 6, "1.02": 4, "2.03": 3, "8.01": 2,
    "7.01": 1, "5.07": 1, "5.03": 1,
}
FORM_WEIGHT = {
    "10-K": 6, "10-Q": 4, "SC 13D": 7, "SCHEDULE 13D": 7, "S-4": 7, "DEFM14A": 7, "SC TO-T": 8,
    "SC 14D9": 7, "SC TO-I": 5, "10-12B": 6, "NT 10-K": 7, "NT 10-Q": 6, "425": 4, "S-1": 4,
    "DEF 14A": 5, "424B5": 3, "S-3ASR": 2, "S-3": 2,
}


def base_form(form: str) -> str:
    return form[:-2] if form.endswith("/A") else form


def form_info(form: str) -> tuple[str, str, str]:
    base = base_form(form)
    if base in FORMS:
        return FORMS[base]
    if base.startswith("424B"):
        return ("offering", "standard", "Prospectus supplement.")
    return ("other", "index", "Other SEC filing.")


def tier(form: str, items: list[str] | None = None) -> str:
    t = form_info(form)[1]
    if base_form(form) == "8-K" and items and "2.02" in items:
        return "major"
    return t


def is_amendment(form: str) -> bool:
    return form.endswith("/A")


def notable_forms() -> set[str]:
    """Forms listed as notable events (8-Ks qualify by their items)."""
    return {f for f, w in FORM_WEIGHT.items() if w >= 5 and FORMS.get(f, ("", ""))[1] != "major"} | {"8-K"}


OWNERSHIP = ("SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G")


def _clean_name(name: str) -> str:
    name = re.sub(r"\s*/[A-Z]{2,}/?\s*$", "", name or "").strip()
    return name.title() if name.isupper() else name


def stake_parties(rec: dict) -> tuple[dict | None, dict | None]:
    """(filed_by, subject) filers of a Schedule 13D/13G."""
    fb = next((f for f in rec.get("filers", []) if f.get("role", "").lower() == "filed by"), None)
    sj = next((f for f in rec.get("filers", []) if f.get("role", "").lower() == "subject"), None)
    return fb, sj


def auto_headline(rec: dict) -> str:
    """A factual headline from metadata alone, used until (or instead of) an AI summary."""
    form, base = rec["form"], base_form(rec["form"])
    amend = " (amended)" if is_amendment(form) else ""
    if base in OWNERSHIP:
        fb, sj = stake_parties(rec)
        kind = "stake" if "13D" in base else "passive stake"
        note = (" (Schedule 13D, amended)" if amend else " (Schedule 13D)") if "13D" in base else amend
        if sj and sj.get("cik") != rec["cik"]:
            return f"{rec['company']} reports a {kind} in {_clean_name(sj['name'])}{note}"
        if fb:
            return f"{_clean_name(fb['name'])} reports a {kind} in {rec['company']}{note}"
    if base == "8-K" and rec.get("items"):
        names = [ITEMS_8K.get(i, f"Item {i}") for i in rec["items"] if i != "9.01"] or ["Exhibits"]
        return "; ".join(names) + amend
    return form_info(form)[2].rstrip(".") + amend


def prepare(rec: dict) -> dict:
    """Derived fields for display; safe to call repeatedly."""
    rec["form_desc"] = form_info(rec["form"])[2]  # current wording, not the wording saved with the record
    if base_form(rec["form"]) in OWNERSHIP:
        fb, sj = stake_parties(rec)
        if sj and sj.get("cik") != rec["cik"]:
            rec["about"] = _clean_name(sj["name"])
    if not rec.get("headline") or rec.get("auto_headline"):
        rec["headline"], rec["auto_headline"] = auto_headline(rec), True
    return rec


def slug(form: str) -> str:
    """Form type -> safe file name, e.g. 'SC 13D/A' -> 'sc-13d-a'."""
    return re.sub(r"[^a-z0-9]+", "-", form.lower()).strip("-")
