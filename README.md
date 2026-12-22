# S&P 500 Filings

Public SEC filings by the 10 largest S&P 500 companies, explained and summarized weekly, published at
**https://cghyzel.github.io/sp500-filings/** in the same style as [cghyzel.github.io](https://cghyzel.github.io/).

<img src="docs/demo.gif" width="320" alt="The site on a phone: this week's major developments, a Broadcom earnings summary, then the filing's own page with links to EDGAR.">

- **Weekly digest** of major developments, ranked from 8-K items, form types and summary importance.
- **One-paragraph summaries** of 10-K and 10-Q reports, written by Claude Sonnet after reading the whole document
  (checked against the cover page, and every figure looked up in the filing, before saving), and of earnings releases;
  notable events (leadership changes, deals, large ownership stakes, late filings) listed with a link to EDGAR;
  every other filing is linked on EDGAR from each company page, not stored.
- **Links both ways** between related filings: amendment ↔ original and earnings 8-K ↔ 10-Q/10-K;
  every summary links to the original on EDGAR.
- **Filing guide** explaining every form type.
- Full specification: [SPEC.md](SPEC.md).

## How it runs

```
SEC EDGAR ──► pipeline.run ──► data/ (JSON, committed) ──► git push ──► GitHub Actions (pages.yml) ──► GitHub Pages
                 │                                                        builds site/ with --site-only
                 └─ Claude (summaries, digest): Claude Code agents, or the API with a key
```

The weekly update is the Claude Code skill **`/weekly-filings`** (`.claude/skills/weekly-filings/SKILL.md`):
it runs the pipeline, checks the output, commits `data/` and pushes. The API key and SEC contact stay on
your machine; GitHub only builds and serves the static site.

## Setup

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Environment variables (set them yourself; never commit them):

| Variable | Purpose |
|---|---|
| `SEC_USER_AGENT` | Required by the SEC's fair-access policy: a name and contact email, e.g. `sp500-filings Your Name you@example.com` |
| `ANTHROPIC_API_KEY` | Claude API key for summaries (or sign in with `ant auth login`). Without it, filings are indexed and summaries show as pending. |

## Commands

```powershell
.venv\Scripts\python -m pipeline.run                    # today
.venv\Scripts\python -m pipeline.run --backfill 30      # the last month
.venv\Scripts\python -m pipeline.run --dry-run          # counts only, no AI, no site
.venv\Scripts\python -m pipeline.run --site-only        # rebuild site/ from data/
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m http.server -d site 8000        # preview at http://localhost:8000
```

`config/universe.yml` sets `mode: top10` (design trial) or `mode: sp500`, and the models used.

## Layout

| Path | What |
|---|---|
| `pipeline/fetch.py` | EDGAR daily index + company filing lists → major reports and notable events, plus counts of all filings |
| `pipeline/extract.py` | Full 10-K/10-Q text, EX-99 press releases and XBRL key numbers |
| `pipeline/summarize.py` | Claude summaries of major reports and the weekly digest |
| `pipeline/links.py` | Cross-links between related filings |
| `pipeline/digest.py` | Weekly ranking and "major developments" |
| `pipeline/build_site.py`, `templates/`, `assets/` | Static site (base.css is the homepage's stylesheet) |
| `data/filings/YYYY/MM/DD/<accession>.json` | One record per filing: the source of truth |

Summaries are AI-generated and may contain errors; the original filing on EDGAR is authoritative. Not investment advice.
"S&P 500" is a trademark of S&P Dow Jones Indices; this project is not affiliated with it or with the SEC.

## License

[MIT](LICENSE). SEC filings are public records; the original documents on EDGAR remain authoritative.
