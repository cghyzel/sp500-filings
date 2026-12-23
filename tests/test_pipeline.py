"""Offline tests. Fixtures are small synthetic samples in EDGAR's formats (not real filings)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from pipeline import build_site, config, digest, extract, fetch, figures, forms, links

DAILY_INDEX = """Description:           Daily Index of EDGAR Dissemination Feed by Form Type
Last Data Received:    December 10, 2026
Comments:              webmaster@sec.gov
Anonymous FTP:         ftp://ftp.sec.gov/edgar/

Form Type   Company Name                                                  CIK         Date Filed  File Name
---------------------------------------------------------------------------------------------------------------------------------------------
10-Q        EXAMPLE CORP                                                  1234567     20261210    edgar/data/1234567/0001234567-26-000010.txt
4           EXAMPLE CORP                                                  1234567     20261210    edgar/data/1234567/0001127602-26-000111.txt
4           Doe Jane                                                      7654321     20261210    edgar/data/7654321/0001127602-26-000111.txt
SC 13G/A    OTHER CO INC                                                  999         20261210    edgar/data/999/0000999999-26-000001.txt
8-K         EXAMPLE CORP                                                  1234567     20261210    edgar/data/1234567/0001234567-26-000009.txt
"""

INDEX_PAGE = """<html><body>
<div id="formName"><strong>Form 8-K</strong> - Current report:</div>
<div class="formGrouping"><div class="infoHead">Filing Date</div><div class="info">2026-12-10</div>
<div class="infoHead">Accepted</div><div class="info">2026-12-10 16:05:01</div></div>
<div class="formGrouping"><div class="infoHead">Period of Report</div><div class="info">2026-12-10</div>
<div class="infoHead">Items</div><div class="info">Item 2.02: Results of Operations and Financial Condition<br>Item 9.01: Financial Statements and Exhibits</div></div>
<table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>8-K</td><td><a href="/ix?doc=/Archives/edgar/data/1234567/000123456726000009/ex-20261210.htm">ex-20261210.htm</a></td><td>8-K</td><td>40000</td></tr>
<tr><td>2</td><td>PRESS RELEASE</td><td><a href="/Archives/edgar/data/1234567/000123456726000009/ex991.htm">ex991.htm</a></td><td>EX-99.1</td><td>90000</td></tr>
</table>
<div id="filerDiv"><div class="companyInfo"><span class="companyName">EXAMPLE CORP (Filer) <acronym title="Central Index Key">CIK</acronym>: <a href="#">0001234567 (see all company filings)</a></span>
<p class="identInfo">IRS No.: 123 | State of Incorp.: DE | File No.: <a href="#"><strong>001-11111</strong></a></p></div></div>
</body></html>"""

def test_parse_daily_index():
    rows = fetch.parse_daily_index(DAILY_INDEX)
    assert len(rows) == 5
    assert rows[0] == {"form": "10-Q", "company": "EXAMPLE CORP", "cik": 1234567, "date": "2026-12-10",
                       "acc": "0001234567-26-000010"}
    assert rows[3]["form"] == "SC 13G/A"


def test_parse_index_page_items_docs_filers():
    meta = fetch.parse_index_page(INDEX_PAGE)
    assert meta["items"] == ["2.02", "9.01"]
    assert meta["period"] == "2026-12-10"
    assert [d["name"] for d in meta["documents"]] == ["ex-20261210.htm", "ex991.htm"]
    assert meta["filers"][0]["name"] == "EXAMPLE CORP" and meta["filers"][0]["file_no"] == "001-11111"
    assert fetch.primary_document("8-K", meta["documents"]) == "ex-20261210.htm"
    assert forms.tier("8-K", meta["items"]) == "major"
    assert forms.tier("8-K", ["5.02"]) != "major"


def test_key_numbers_quarter_and_prior_year():
    acc = "0001234567-26-000010"
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"start": "2026-07-01", "end": "2026-09-30", "val": 120e9, "accn": acc},
        {"start": "2025-07-01", "end": "2025-09-30", "val": 100e9, "accn": acc},
        {"start": "2026-01-01", "end": "2026-09-30", "val": 330e9, "accn": acc},
        {"start": "2026-04-01", "end": "2026-06-30", "val": 110e9, "accn": "other"},
    ]}}}}}
    nums = extract.key_numbers(facts, acc, "10-Q")
    assert nums[0]["value"] == 120e9 and nums[0]["prior"] == 100e9 and nums[0]["change_pct"] == 20.0
    assert extract.fmt_number(120e9, "USD") == "$120.00B"


def test_major_report_sections_skip_toc():
    body = ("Table of contents\nItem 2. Management's Discussion and Analysis 25\nItem 3. Quantitative 40\n"
            + "filler\n" * 5 + "\nItem 2. Management's Discussion and Analysis\n" + "Revenue grew strongly. " * 200
            + "\nItem 3. Quantitative and Qualitative Disclosures\n")
    text = extract.major_report_text(body, "10-Q")
    assert "Revenue grew strongly" in text and text.startswith("=== MD&A ===")


def _rec(acc, form, date, **kw):
    cat, _, desc = forms.form_info(form)
    r = {"acc": acc, "cik": 1234567, "ticker": "EXM", "company": "Example Corp", "form": form, "date": date,
         "category": cat, "form_desc": desc, "url_index": f"https://www.sec.gov/x/{acc}-index.htm",
         "url_primary": f"https://www.sec.gov/x/{acc}.htm", "items": [], "filers": [], "documents": [],
         "period": None}
    r.update(kw)
    r["tier"] = kw.get("tier") or forms.tier(form, r["items"])
    return r


def sample_records():
    return [
        _rec("0001-26-000001", "8-K", "2026-11-02", items=["2.02", "9.01"], headline="Example Corp reports Q3 results",
             summary="Revenue rose 20%.\n\nOutlook raised.", importance=4),
        _rec("0001-26-000002", "10-Q", "2026-11-05", period="2026-09-30", headline="Q3 10-Q",
             summary="Para one.\n\nPara two.", key_numbers=[{"label": "Revenue", "unit": "USD", "value": 120e9,
             "prior": 100e9, "change_pct": 20.0, "period_end": "2026-09-30", "days": 91}]),
        _rec("0001-26-000003", "10-Q/A", "2026-11-20", period="2026-09-30", headline="Amended 10-Q", summary="Fixes a typo."),
        _rec("0001-26-000004", "8-K", "2026-11-05", items=["5.02"]),
    ]


def test_links_both_directions():
    recs = sample_records()
    links.link_all(recs)
    by = {r["acc"]: r for r in recs}
    assert by["0001-26-000001"]["links"][0]["acc"] == "0001-26-000002"          # earnings -> 10-Q
    assert by["0001-26-000003"]["links"][0]["acc"] == "0001-26-000002"          # amendment -> original
    back = {l["acc"] for l in by["0001-26-000002"]["referenced_by"]}
    assert back == {"0001-26-000001", "0001-26-000003"}


def test_digest_ranks_earnings_first():
    recs = sample_records()
    top = digest.top_filings(recs)
    assert top[0]["acc"] == "0001-26-000001"


@pytest.fixture
def built_site(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FILINGS", tmp_path / "data" / "filings")
    monkeypatch.setattr(config, "DIGESTS", tmp_path / "data" / "digests")
    monkeypatch.setattr(build_site.config, "DIGESTS", tmp_path / "data" / "digests")
    recs = sample_records()
    links.link_all(recs)
    for r in recs:
        fetch.save(r)
    monkeypatch.setattr(config, "COUNTS", tmp_path / "data" / "counts")
    digest.save_counts("2026-11-05", {"total": 40, "by_form": {"4": 30, "8-K": 2}, "by_ticker": {"EXM": 40}})
    digest.save_counts("2026-11-06", {"total": 2, "by_form": {"4": 2}, "by_ticker": {"EXM": 2}})
    week = digest.week_id("2026-11-05")
    dg = digest.build(week, [r for r in recs if digest.week_id(r["date"]) == week], digest.week_counts(week), None)
    dg.update(summary="Results rose [0].\n\nA leadership change [1].", ai=True)  # cites a notable event too
    digest.digest_path(week).write_text(json.dumps(dg), encoding="utf-8")
    univ = [{"ticker": "EXM", "tickers": ["EXM"], "cik": 1234567, "name": "Example Corp", "sector": "Technology", "exchange": "NASDAQ",
             "industry": "Software", "former_names": ["Old Example Inc"]}]
    out = tmp_path / "site"
    stats = build_site.Site(out).build(univ)
    return out, stats


def test_site_builds_and_internal_links_resolve(built_site):
    out, stats = built_site
    assert stats["major"] == 3 and stats["notable"] == 1
    assert not (out / "filings" / "0001-26-000004.html").exists()  # notable events link to EDGAR instead
    assert not (out / "search.html").exists() and not (out / "search-index.json").exists()
    for name in ["index.html", "about.html", "filing-guide.html", "companies/EXM.html",
                 "weekly/2026-W45.html", "weekly/index.html", "filings/0001-26-000002.html", "base.css"]:
        assert (out / name).exists(), name
    broken = []
    for page in out.rglob("*.html"):
        if page.name == "404.html":
            continue
        for href in re.findall(r'href="([^"#?]+)', page.read_text(encoding="utf-8")):
            if href.startswith(("http", "mailto")):
                continue
            if not (page.parent / href).resolve().exists():
                broken.append(f"{page.relative_to(out)} -> {href}")
    assert not broken, broken[:10]


def test_sitemap_matches_canonical_urls(built_site):
    out, _ = built_site
    listed = re.findall(r"<loc>([^<]+)</loc>", (out / "sitemap.xml").read_text(encoding="utf-8"))
    canonical = []
    for page in out.rglob("*.html"):
        found = re.findall(r'<link rel="canonical" href="([^"]+)"', page.read_text(encoding="utf-8"))
        assert len(found) == (0 if page.name == "404.html" else 1), page.name
        canonical += found
    assert sorted(listed) == sorted(canonical)
    assert config.SITE_URL in listed and config.SITE_URL + "weekly/" in listed
    assert 'content="noindex"' in (out / "404.html").read_text(encoding="utf-8")


def test_coverage_says_largest_only_for_the_top10():
    def univ(*tickers):
        return [{"ticker": t} for t in tickers]
    top = config.load()["top10"]
    assert build_site.coverage(univ(*top)) == f"the {len(top)} largest S&P 500 companies"
    assert build_site.coverage(univ("AAPL", "MSFT")) == "2 S&P 500 companies"
    assert build_site.coverage(univ(*(f"T{i}" for i in range(500)))) == "S&P 500 companies"


def test_about_links_homepage(built_site):
    out, _ = built_site
    about = (out / "about.html").read_text(encoding="utf-8")
    assert 'href="https://cghyzel.github.io/"' in about
    company = (out / "companies" / "EXM.html").read_text(encoding="utf-8")
    assert "browse-edgar?action=getcompany&amp;CIK=1234567" in company and "Director or officer changes" in company
    page = (out / "filings" / "0001-26-000002.html").read_text(encoding="utf-8")
    assert "Referenced by" in page and "+20.0%" in page


def test_auto_headlines_and_stake_subject():
    stake = _rec("0001-26-000010", "SCHEDULE 13G/A", "2026-11-16", filers=[
        {"name": "DELTA AIR LINES, INC.", "role": "Subject", "cik": 27904},
        {"name": "EXAMPLE CORP", "role": "Filed by", "cik": 1234567}])
    forms.prepare(stake)
    assert stake["headline"] == "Example Corp reports a passive stake in Delta Air Lines, Inc. (amended)"
    assert stake["about"] == "Delta Air Lines, Inc."
    # A 13D says who holds the stake, not that they're an activist.
    d13 = forms.prepare({**stake, "form": "SCHEDULE 13D", "headline": None})
    assert d13["headline"] == "Example Corp reports a stake in Delta Air Lines, Inc. (Schedule 13D)"
    k8 = forms.prepare(_rec("0001-26-000011", "8-K", "2026-11-16", items=["5.02", "9.01"]))
    assert k8["headline"] == "Director or officer changes"
    # An AI headline is kept.
    assert forms.prepare(_rec("0001-26-000012", "8-K", "2026-11-16", headline="CFO resigns"))["headline"] == "CFO resigns"


def test_stake_amendment_links_same_subject_only():
    def stake(acc, form, subj):
        return _rec(acc, form, "2026-11-16", filers=[{"name": subj, "role": "Subject", "cik": hash(subj) % 1000},
                                                    {"name": "EXAMPLE CORP", "role": "Filed by", "cik": 1234567}])
    a, b = stake("0001-26-000020", "SCHEDULE 13G", "KROGER CO"), stake("0001-26-000021", "SCHEDULE 13G", "DELTA")
    amend = stake("0001-26-000022", "SCHEDULE 13G/A", "KROGER CO")
    links.link_all([a, b, amend])
    assert [l["acc"] for l in amend["links"]] == ["0001-26-000020"]


def test_notable_filter():
    assert fetch.is_kept(forms.prepare(_rec("a", "8-K", "2026-11-05", items=["5.02"])))
    assert not fetch.is_kept(forms.prepare(_rec("b", "8-K", "2026-11-05", items=["8.01", "9.01"])))
    assert fetch.is_kept(_rec("c", "10-Q", "2026-11-05"))
    assert fetch.is_kept(_rec("d", "SCHEDULE 13D", "2026-11-05"))
    assert not fetch.is_kept(_rec("e", "SCHEDULE 13G", "2026-11-05"))


def test_weekly_page_counts_all_filings(built_site):
    out, _ = built_site
    page = (out / "weekly" / "2026-W45.html").read_text(encoding="utf-8")
    assert "42 filings by tracked companies" in page and "4 × 32" in page and "2–6 Nov 2026" in page


def test_week_helpers():
    assert digest.week_id("2026-12-11") == "2026-W50"
    assert digest.week_days("2026-W50") == ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    assert digest.week_label("2026-W49") == "30 Nov – 4 Dec 2026"


class FakeEdgar:
    def __init__(self, html):
        self.html = html

    def get_text(self, url, allow_404=False, cache=True):
        return self.html

    def get_json(self, url, allow_404=False, cache=True):
        return {}


REPORT_HTML = ("<html><body><p>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</p><p>FORM 10-Q</p>"
               "<p>For the quarterly period ended September 30, 2026</p><p>Example Corp</p>"
               + "<p>Item 2. Management's Discussion and Analysis. Revenue grew.</p>" * 600 + "</body></html>")


def test_report_document_requires_the_real_report():
    rec = _rec("0001-26-000002", "10-Q", "2026-11-05", period="2026-09-30", primary="exm-10q.htm")
    doc = extract.report_document(FakeEdgar(REPORT_HTML), rec)
    assert doc["problem"] is None and doc["chars"] > 20_000 and not doc["truncated"]
    assert "FORM 10-Q" in doc["text"] and doc["text"].count("Revenue grew") == 600  # whole document, not an excerpt
    assert extract.report_document(FakeEdgar("<html>Exhibit index</html>"), rec)["problem"]
    wrong = REPORT_HTML.replace("FORM 10-Q", "FORM 8-K")
    assert "cover page" in extract.report_document(FakeEdgar(wrong), rec)["problem"]


def test_read_check():
    from pipeline.summarize import read_check_problem
    rec = _rec("0001-26-000002", "10-Q", "2026-11-05", period="2026-09-30")
    ok = {"company_name": "Example Corp", "form": "10-Q", "period_end": "2026-09-30",
          "sections_read": ["Item 1. Financial Statements", "Item 2. MD&A", "Item 1A. Risk Factors"]}
    assert read_check_problem(rec, ok) is None
    assert read_check_problem(rec, {**ok, "period_end": "2025-09-30"})
    assert read_check_problem(rec, {**ok, "form": "10-K"})
    assert read_check_problem(rec, {**ok, "company_name": "Other Corp"})
    assert read_check_problem(rec, {**ok, "company_name": ""})
    amazon = {**rec, "company": "Amazon", "filers": [{"name": "AMAZON COM INC"}]}
    assert read_check_problem(amazon, {**ok, "company_name": "AMAZON.COM, INC."}) is None
    assert read_check_problem(rec, {**ok, "sections_read": ["Cover"]})


def test_summarize_report_discards_unverified_summary():
    from pipeline.summarize import Summarizer
    s = Summarizer({"major": "claude-sonnet-5-5", "routine": "x", "digest": "x"}, 10**9, log=lambda m: None)
    rec = _rec("0001-26-000002", "10-Q", "2026-11-05", period="2026-09-30", primary="exm-10q.htm")
    doc = extract.report_document(FakeEdgar(REPORT_HTML), rec)
    answer = {"document_check": {"company_name": "Example Corp", "form": "10-Q", "period_end": "2026-09-30",
                                 "sections_read": ["Item 1", "Item 2", "Item 1A"]},
              "headline": "h", "summary": "One paragraph.", "importance": 3, "tags": []}
    sent, wrong_codes = {}, []

    def fake_call(model, prompt, max_tokens, effort, schema=None):
        sent.update(model=model, prompt=prompt, effort=effort)
        found = re.findall(r"\[\[verification code [ABC]: (\S+)\]\]", prompt)
        return {**json.loads(json.dumps(answer)), "verification_codes": wrong_codes or found}
    s.client, s._call = object(), fake_call
    res = s.summarize_report(rec, doc, [])
    assert res["read_check"]["period_end"] == "2026-09-30" and res["read_check"]["chars"] == doc["chars"]
    assert sent["model"] == "claude-sonnet-5-5" and "verification_codes" not in res
    text = sent["prompt"].split("<filing_text>\n")[1].split("\n</filing_text>")[0]
    assert len(re.findall(r"\[\[verification code", text)) == 3 and text.endswith("]]")
    kept = [line for line in text.splitlines() if not line.startswith("[[verification code")]
    assert kept == doc["text"].splitlines()  # nothing else changed
    wrong_codes[:] = ["0000-0000"] * 3
    assert s.summarize_report(rec, doc, []) is None
    wrong_codes.clear()
    answer["summary"] = "Revenue was $9.9 billion."  # not in the filing
    assert s.summarize_report(rec, doc, []) is None
    xbrl = {"label": "Revenue", "unit": "USD", "value": 9.9e9, "period_end": "2026-09-30", "days": 91}
    assert s.summarize_report(rec, doc, [xbrl]) is not None  # but fine if the key numbers have it
    answer["summary"] = "One paragraph."
    answer["document_check"]["period_end"] = "2026-06-30"
    assert s.summarize_report(rec, doc, []) is None


def test_agent_summary_path(tmp_path, monkeypatch):
    from pipeline import summaries
    monkeypatch.setattr(config, "FILINGS", tmp_path / "filings")
    monkeypatch.setattr(summaries, "JOBS", tmp_path / "jobs")
    rec = _rec("0001-26-000002", "10-Q", "2026-11-05", period="2026-09-30", primary="exm-10q.htm",
               key_numbers=[])
    fetch.save(rec)
    jobs = summaries.export(FakeEdgar(REPORT_HTML), log=lambda m: None)
    assert [j["status"] for j in jobs] == ["ready"]
    folder = tmp_path / "jobs" / rec["acc"]
    doc = (folder / "document.txt").read_text(encoding="utf-8")
    codes = re.findall(r"\[\[verification code [ABC]: (\S+)\]\]", doc)
    assert len(codes) == 3 and doc.rstrip().endswith("]]") and "FORM 10-Q" in doc
    assert "verification codes" in (folder / "job.md").read_text(encoding="utf-8")
    answer = {"document_check": {"company_name": "Example Corp", "form": "10-Q", "period_end": "2026-09-30",
                                 "sections_read": ["Item 1", "Item 2", "Item 1A"]},
              "verification_codes": codes, "headline": "Example Corp grows revenue",
              "summary": " ".join(["word"] * 180), "importance": 3, "tags": ["earnings"]}

    def attempt(**changes):
        (folder / "answer.json").write_text(json.dumps({**answer, **changes}), encoding="utf-8")
        return summaries.apply(rec["acc"])
    assert "verification codes" in attempt(verification_codes=codes[:2] + ["0000-0000"])
    assert "read check" in attempt(document_check={**answer["document_check"], "period_end": "2026-06-30"})
    assert "words" in attempt(summary="Too short.")
    assert "one paragraph" in attempt(summary=" ".join(["word"] * 90) + "\n\n" + " ".join(["word"] * 90))
    invented = " ".join(["word"] * 180) + " Margin was 41.7%."
    assert "41.7%" in attempt(summary=invented)
    assert fetch.load_existing(rec["date"], rec["acc"]).get("summary") is None
    assert ": saved " in summaries.apply(rec["acc"], figures_ok=True)  # looked up by whoever ran it
    assert fetch.load_existing(rec["date"], rec["acc"])["figures_override"] == ["41.7%"]
    assert ": saved " in attempt()
    assert "figures_override" not in fetch.load_existing(rec["date"], rec["acc"])
    saved = fetch.load_existing(rec["date"], rec["acc"])
    assert saved["read_check"]["period_end"] == "2026-09-30" and saved["headline"] == "Example Corp grows revenue"
    assert summaries.pending([forms.prepare(saved)]) == []


FIGURES_TEXT = """Condensed statements (in millions, except per share data)
Revenue
$
64,601
51,242
Costs 51,613 30,707 68 %
Units delivered 486,532 -2%
Diluted EPS $ 3.83 $ 1.05
We expect revenue of $73-76 billion and a tax rate of 15-17%. Foreign exchange cost 400 basis points, or 4%.
We issued $45.0 billion of dollar notes and $35.8 billion of euro notes.
"""


@pytest.mark.parametrize("claim", [
    "Revenue was $64.60 billion.", "Revenue was $64.6B.", "Revenue was $64,601 million.", "Costs rose 68 percent.",
    "Revenue rose 26% to $64.6 billion.",              # computed from the two amounts
    "It delivered 486,532 units, down 2%.", "EPS was $3.83.", "It guided to $73-76 billion and a 15% to 17% tax rate.",
    "Currency cost 400 basis points.", "It issued $80.8 billion of notes.",  # a sum
    "On October 21, 2026 it filed a 10-Q for Q3 under Item 2.02 with Exhibit 99.1.",  # names, not figures
])
def test_figures_found(claim):
    assert figures.check(claim, figures.Source(FIGURES_TEXT))["missing"] == []


@pytest.mark.parametrize("claim, missing", [
    ("Revenue was $46.60 billion.", "$46.60 billion"), ("Revenue was $64.61 billion.", "$64.61 billion"),
    ("Revenue was $64.6 million.", "$64.6 million"),   # right digits, wrong unit
    ("Revenue was $2026 million.", "$2026 million"),   # not a year
    ("In June 45% of sales were direct.", "45%"),      # not a date
    ("Revenue rose 29% to $64.6 billion.", "29%"), ("Costs rose 86%.", "86%"),
    ("It delivered 468,532 units.", "468,532"), ("It guided to $73-79 billion.", "$73-79 billion"),
])
def test_figures_missing(claim, missing):
    res = figures.check(claim, figures.Source(FIGURES_TEXT))
    assert res["missing"] == [missing] and missing in figures.problem(res)


def test_digest_figures():
    top = [{"headline": "Revenue rises to $64.6 billion", "summary": "Net income was $12 billion, up 26%."}]
    ok = {"headline": "A $64.6 billion quarter", "summary": "Acme: net income of $12 billion, up 26% [0]."}
    assert digest.figure_check(ok, top)["missing"] == []
    assert digest.figure_check({**ok, "summary": "Acme: net income of $21 billion [0]."}, top)["missing"] == ["$21 billion"]


def test_quote_widgets(built_site):
    out, _ = built_site
    company = (out / "companies" / "EXM.html").read_text(encoding="utf-8")
    report = (out / "filings" / "0001-26-000002.html").read_text(encoding="utf-8")
    assert 'data-symbol="NASDAQ:EXM" data-range="12M"' in company
    assert 'data-symbol="NASDAQ:EXM" data-range="3M"' in report and "assets/quotes.js" in report


def test_listing_exchange():
    from pipeline.universe import listing_exchange
    sub = {"tickers": ["BRK-B", "BRK-A"], "exchanges": ["NYSE", "NYSE"]}
    assert listing_exchange("BRK.B", sub) == "NYSE"
    assert listing_exchange("NVDA", {"tickers": ["NVDA"], "exchanges": ["Nasdaq"]}) == "NASDAQ"
