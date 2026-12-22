"""Render data/ into the static site under site/, styled like cghyzel.github.io."""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import config, digest as digest_mod, forms
from .extract import fmt_number
from urllib.parse import quote



def load_records() -> list[dict]:
    recs = []
    for p in sorted(config.FILINGS.glob("*/*/*/*.json")):
        recs.append(forms.prepare(json.loads(p.read_text(encoding="utf-8"))))
    return recs


def has_page(rec: dict) -> bool:
    """Only major reports get a page of their own; notable events link straight to EDGAR."""
    return rec["tier"] == "major"


def edgar_company_url(cik: int, form: str = "") -> str:
    return (f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={int(cik)}"
            f"&type={quote(form)}&dateb=&owner=include&count=40")


def paragraphs(text: str | None, refs: list[dict] | None = None, root: str = "") -> Markup:
    if not text:
        return Markup("")
    out = []
    for para in re.split(r"\n\s*\n", text.strip()):
        esc = html.escape(para.strip()).replace("\n", "<br>")
        if refs:
            def sub(m):
                i = int(m.group(1))
                if 0 <= i < len(refs):
                    r = refs[i]
                    href = f'{root}filings/{r["acc"]}.html' if has_page(r) else r["url_index"]
                    return f'<a class="ref" href="{href}" title="{html.escape(r["company"])} {html.escape(r["form"])}">[{i + 1}]</a>'
                return m.group(0)
            esc = re.sub(r"\[(\d+)\]", sub, esc)
        out.append(f"<p>{esc}</p>")
    return Markup("\n".join(out))


def nice_date(s: str) -> str:
    d = dt.date.fromisoformat(s)
    return f"{d:%a} {d.day} {d:%b %Y}"


def page_url(path: str) -> str:
    """The page's one public address: index pages are known by their folder."""
    return config.SITE_URL + re.sub(r"(^|/)index\.html$", r"\1", path)


def coverage(universe: list[dict]) -> str:
    """Which companies the site covers, in words. "Largest" only for the configured top-10 list."""
    tickers = {c["ticker"].replace("-", ".") for c in universe}
    if tickers == {t.replace("-", ".") for t in config.load()["top10"]}:
        return f"the {len(tickers)} largest S&P 500 companies"
    return "S&P 500 companies" if len(tickers) > 100 else f"{len(tickers)} S&P 500 companies"


class Site:
    def __init__(self, out: Path = config.SITE):
        self.out = out
        self.env = Environment(loader=FileSystemLoader(config.TEMPLATES),
                               autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
        self.env.filters.update(paragraphs=paragraphs, page_url=page_url, nice_date=nice_date, money=fmt_number,
                                form_slug=forms.slug, item_name=lambda i: forms.ITEMS_8K.get(i, ""))
        self.env.globals.update(site_url=config.SITE_URL, repo_url=config.REPO_URL,
                                homepage=config.HOMEPAGE_URL, year=dt.date.today().year,
                                categories=forms.CATEGORIES, has_page=has_page,
                                edgar_company=edgar_company_url)

    def render(self, template: str, path: str, **ctx) -> None:
        depth = path.count("/")
        ctx.setdefault("root", "../" * depth)
        ctx.setdefault("page_path", path)
        dest = self.out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(self.env.get_template(template).render(**ctx), encoding="utf-8")

    def write_sitemap(self) -> None:
        """List every page except the 404, for search engines."""
        paths = sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*.html") if p.name != "404.html")
        urls = "".join(f"  <url><loc>{html.escape(page_url(p))}</loc></url>\n" for p in paths)
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n', encoding="utf-8")

    def build(self, universe: list[dict]) -> dict:
        recs = load_records()
        tracked = {c["cik"] for c in universe}
        recs = [r for r in recs if r["cik"] in tracked]
        by_acc = {r["acc"]: r for r in recs}
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        shutil.copy(config.ASSETS / "base.css", self.out / "base.css")
        (self.out / "assets").mkdir()
        for f in config.ASSETS.iterdir():
            if f.name != "base.css":
                shutil.copy(f, self.out / "assets" / f.name)
        (self.out / ".nojekyll").write_text("")

        week_ids = {p.stem for p in config.DIGESTS.glob("*-W*.json")} if config.DIGESTS.exists() else set()
        weeks = sorted(week_ids | {digest_mod.week_id(r["date"]) for r in recs}, reverse=True)
        by_week = defaultdict(list)
        for r in recs:
            r["week"] = digest_mod.week_id(r["date"])
            by_week[r["week"]].append(r)
        this_week = digest_mod.week_id(dt.date.today())
        digests = {}
        for w in weeks:
            dg = digest_mod.load(w) or {"week": w, "accs": [r["acc"] for r in digest_mod.top_filings(by_week[w])],
                                         "headline": None, "summary": None, "ai": False, "count": 0}
            dg.update(week=w, label=digest_mod.week_label(w), partial=(w == this_week))
            dg["refs"] = [by_acc[a] for a in dg.get("accs", []) if a in by_acc]
            digests[w] = dg

        companies = []
        for c in universe:
            crecs = sorted([r for r in recs if r["cik"] == c["cik"]], key=lambda r: (r["date"], r["acc"]), reverse=True)
            companies.append({**c, "major": [r for r in crecs if r["tier"] == "major"],
                              "notable": [r for r in crecs if r["tier"] != "major"],
                              "slug": c["ticker"].replace(".", "-")})
        co_by_cik = {c["cik"]: c for c in companies}
        for r in recs:
            r["co_slug"] = co_by_cik[r["cik"]]["slug"]

        common = dict(scope=coverage(universe), weeks=weeks, companies=companies, by_acc=by_acc,
                      n_major=sum(1 for r in recs if r["tier"] == "major"),
                      n_filings=sum(dg.get("count", 0) for dg in digests.values()))
        # The home page leads with the most recent week that had major developments.
        latest = next((w for w in weeks if digests[w]["refs"]), weeks[0] if weeks else None)
        self.render("index.html", "index.html", nav="home", digest=digests.get(latest),
                    week_recs=digests[latest]["refs"] if latest else [],
                    recent_weeks=[digests[w] for w in weeks[:6] if w != latest], **common)
        self.render("weekly_index.html", "weekly/index.html", nav="weekly", digests=[digests[w] for w in weeks], **common)
        for i, w in enumerate(weeks):
            rs = sorted(by_week[w], key=lambda r: (-digest_mod.score(r), r["ticker"]))
            dg = digests[w]
            self.render("weekly.html", f"weekly/{w}.html", nav="weekly", week=w, digest=dg,
                        major=[r for r in rs if r["tier"] == "major"], notable=[r for r in rs if r["tier"] != "major"],
                        newer=weeks[i - 1] if i > 0 else None, older=weeks[i + 1] if i + 1 < len(weeks) else None,
                        form_counts=sorted(dg.get("by_form", {}).items(), key=lambda kv: -kv[1]),
                        ticker_counts=sorted(dg.get("by_ticker", {}).items(), key=lambda kv: -kv[1]),
                        day_counts=[(d, dg.get("by_day", {}).get(d, 0)) for d in digest_mod.week_days(w)],
                        **common)
        self.render("companies.html", "companies/index.html", nav="companies", **common)
        for c in companies:
            self.render("company.html", f"companies/{c['slug']}.html", nav="companies", co=c, **common)
        for r in recs:
            if has_page(r):
                self.render("filing.html", f"filings/{r['acc']}.html", nav="", r=r,
                            co=co_by_cik[r["cik"]], **common)
        self.render("guide.html", "filing-guide.html", nav="guide", forms_table=forms.FORMS,
                    items_8k=forms.ITEMS_8K, notable_forms=forms.notable_forms(), **common)
        self.render("about.html", "about.html", nav="about", **common)
        self.render("404.html", "404.html", nav="", root=config.SITE_URL, **common)
        self.write_sitemap()
        return {"pages": sum(1 for _ in self.out.rglob("*.html")), "major": common["n_major"],
                "notable": len(recs) - common["n_major"], "weeks": len(weeks)}
