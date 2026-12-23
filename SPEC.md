# S&P 500 Filings: specification

Status: live at **https://cghyzel.github.io/sp500-filings/** in top-10 mode. Source: https://github.com/cghyzel/sp500-filings.
Last updated 2026-12-11.

## 1. Purpose

A public website that follows the SEC filings of S&P 500 companies (currently the 10 largest) and turns them into something a reader can
follow week by week:

- a **weekly digest** of the major developments;
- a **one-paragraph summary** of every 10-K and 10-Q, written by an AI that has read the whole document, and a
  summary of every earnings release;
- a list of **notable events** (leadership changes, deals, large ownership stakes, late filings, proxies), each linked to EDGAR;
- a **link to EDGAR** for everything else, instead of copying or summarizing it;
- a **filing guide** explaining what each form type is;
- a **live stock quote** next to each company and each major report.

It runs as a "software factory": a scheduled weekly job fetches, summarizes, checks and publishes without manual
steps. It is made by Chris Ghyzel and linked from https://cghyzel.github.io/.

### Non-goals

- Not a full mirror of EDGAR: routine filings (Forms 3/4/5, 144, prospectus supplements, most S-3/S-8, etc.) are
  counted but not stored, summarized or given pages.
- No search. Company pages and the weekly pages are the way in.
- Not investment advice; no recommendations, ratings or price targets.

## 2. Scope

| Setting | Value |
|---|---|
| Companies | `config/universe.yml` `mode: top10` (current): NVDA, AAPL, MSFT, AMZN, GOOGL (one company with GOOG), AVGO, META, TSLA, BRK.B, JPM. `mode: sp500`: every constituent (see §11). |
| History | Backfilled from 14 Sep 2026 (ISO week 2026-W38) to 11 Dec 2026; extends forward weekly. |
| Period unit | ISO week, Monday–Friday, e.g. `2026-W50` = 7–11 Dec 2026. The current week is marked "(so far)". |

## 3. Data sources

All free, public SEC EDGAR endpoints:

| Source | Use |
|---|---|
| Daily index `Archives/edgar/daily-index/YYYY/QTRn/form.YYYYMMDD.idx` | Every filing of the day, to count filings by form and company. It lags about a week; a missing day (HTTP 403/404) is treated as "not published yet". |
| Submissions API `data.sec.gov/submissions/CIK##########.json` | Each company's recent filings with 8-K items, period of report and primary document; also its exchange, former names, SIC and fiscal year end. |
| Filing index pages | Document lists, for major reports and filings whose primary document is unknown. |
| XBRL `data.sec.gov/api/xbrl/companyfacts` | Key numbers for 10-K/10-Q: revenue, operating income, net income, diluted EPS, operating cash flow, with the year-earlier value and change. |
| `company_tickers.json` | Ticker → CIK. |

**SEC fair access (required):** every request sends a User-Agent containing a contact, read only from the
`SEC_USER_AGENT` environment variable; requests are throttled to 8 per second, with retries. The contact value is
never written to the repository, the site, logs or this spec.

Stock quotes come from TradingView's embeddable widgets, loaded in the reader's browser (§7.3).

## 4. Filing tiers

Each filing of a tracked company falls into one tier (`pipeline/fetch.py`, `pipeline/forms.py`, `pipeline/digest.py`):

| Tier | Which filings | Stored | Page | Summary |
|---|---|---|---|---|
| **Major** | 10-K, 10-Q, 20-F, 40-F, and earnings 8-Ks (Item 2.02) | Yes | Yes | Yes (§5) |
| **Notable** | Digest score ≥ 5 (below), e.g. 8-K items 1.01, 1.03, 2.01, 4.02, 5.02; SC 13D; S-4; tender offers; NT 10-K/10-Q; DEF 14A | Yes | No: listed with a link to EDGAR | Headline only |
| **Everything else** | All other forms | No: counted per day in `data/counts/` | No | No: reached through the company's EDGAR links |

**Score** (`digest.score`): the form's weight, raised to the highest 8-K item weight present (+0.5 per item), +1.5 ×
the summary's importance rating when there is one; −1 for amendments and for 8-Ks with only items 7.01/9.01/5.07.
Weights (highest first): bankruptcy 1.03 = 10, non-reliance 4.02 = 9, cyber incident 1.05 = 8, tender offer SC TO-T = 8,
acquisition 2.01 / change in control 5.01 / SC 13D / S-4 / DEFM14A / NT 10-K = 7, … DEF 14A / 1.01 / 2.02 / 5.02 = 5.

## 5. Summaries

### 5.1 Requirements

- **10-K / 10-Q** (and 20-F, 40-F): **one paragraph of about 150–250 words**, written by **Claude Sonnet**
  (`claude-sonnet-5-5`), **after reading the whole document**. Covers results and their drivers using the XBRL key
  numbers, then outlook, risk changes, capital allocation and anything new or red-flag (restatements, material
  weaknesses, investigations, deals). Plus a headline, tags and an importance rating.
- **Earnings release** (8-K Item 2.02 with its EX-99 press release): 1–2 paragraphs from the release.
- Facts only from the document and the key numbers; no outside knowledge, no advice.
- Each summary page states the model, that it read the full report, its length in characters, and the cover-page
  facts it was checked against, and links to the original.

### 5.2 Proof of reading (read check)

A 10-K/10-Q summary is saved only if it passes these checks (earnings releases: 4 and 5); otherwise the report stays "Summary pending" with the
reason logged.

1. **Right document** (`extract.report_document`): the text is at least 20,000 characters and its cover page says
   `FORM <type>`. Reports over 1,000,000 characters fall back to the cover plus the main sections and are marked truncated.
2. **Cover-page match** (`summarize.read_check_problem`): the model returns the company name, form, period end and
   the sections it read; the company and form must match, the period must be within 7 days of EDGAR's period of report, and at
   least 3 sections must be named.
3. **Read to the end** (both paths, `summarize.with_codes`): three verification codes are inserted into the
   text at one third, two thirds and the very end. The answer must return all three. On the agent path only their SHA-256
   hashes are stored for checking. Good evidence of a full read, not proof, and it says nothing about accuracy.
4. **Figures** (both paths, and earnings releases too; `figures.py`): every amount, percentage and count in the headline
   and summary must be in the filing's text or key numbers, allowing for units and rounding. A change between two nearby
   amounts, or a sum of two written together, also counts. On the agent path `summaries apply --figures-ok` saves a
   summary anyway, after whoever runs it (a person or the agent) has looked the figure up in the filing; the
   figures not found are recorded on the record as `figures_override`. `summaries figures` rechecks every saved
   summary and digest.
   *Limits:* it shows a number is in the filing, not that it's used correctly. In a test on the 21 summaries of
   2026-12-22 (660 figures, all found), it caught about 70% of figures altered at random by 3–30%: about 80% of
   counts, 70% of amounts and 64% of percentages, since long filings contain many numbers.
   Small round amounts match by chance most easily, and figures stated in words ("tripled") aren't checked.
5. **Shape:** one paragraph of 130–280 words (earnings releases 100–360).

### 5.3 Two ways to run the summaries

| | Agent path (current) | API path |
|---|---|---|
| Used when | No API credentials: the scheduled skill writes summaries within the Claude plan's usage | `ANTHROPIC_API_KEY` or an `ant auth login` profile is present |
| How | `python -m pipeline.summaries export` writes `.cache/summary-jobs/<accession>/` (`job.md`, `document.txt` wrapped at 400 characters per line with the codes inserted, `meta.json`). One Sonnet subagent per report, up to 4 at a time, reads every line and writes `answer.json`. `summaries apply` checks and saves it; a rejected answer is retried once with a fresh subagent. | `pipeline.run` sends the full document in one request with a JSON schema (`summarize.REPORT_SCHEMA`), with server-side refusal fallback. |
| Digest | Written in the main session from `summaries digest-input <week>`, saved with `apply-digest` | Sonnet, from the week's records |

Finished summaries are never redone unless asked (`--resummarize`), so reruns cost nothing.

## 6. Weekly digest

One per ISO week (`data/digests/<week>.json`, `pipeline/digest.py`):

- a headline and 2–4 paragraphs on the week's major developments, written only from that week's records, with
  references that link to the filing page (major) or to EDGAR (notable);
- the top filings of the week (score > 1, up to 12);
- filing counts by day, by form and by company, from `data/counts/`.

A written digest is saved only if its figures are in the headlines, summaries and key numbers of the top filings
(the same check, `digest.figure_check`); `apply-digest --figures-ok` overrides it and records `figures_override`.
An existing written digest is kept when the week's set of filings hasn't changed.

## 7. Website

Static HTML built by `python -m pipeline.run --site-only` (`pipeline/build_site.py`, Jinja2 `templates/`) into `site/`.

### 7.1 Pages

| Page | Content |
|---|---|
| This week (`index.html`) | Latest week with filings: digest headline and text, "Top filings this week". No company list, no "recent major reports". |
| Weekly digests (`weekly/index.html`, `weekly/<week>.html`) | Every week; per week: digest, major reports, notable events, counts by day/form/company. |
| Companies (`companies.html`, `companies/<ticker>.html`) | Company list; per company: ticker, CIK, sector, former names, EDGAR links (all filings, 10-K, 10-Q, 8-K, proxy, insider), live stock widget, Major reports, Notable events. |
| Filing pages (`filings/<accession>.html`) | Major reports only: headline, form badge, links to the original and filing index, 8-K items, summary with read-check note, stock widget, key numbers, related filings, documents. |
| Filing guide (`filing-guide.html`) | What each form type is and which ones the site tracks as notable. |
| About (`about.html`) | What the site is, how it runs (every week), data sources, TradingView credit, disclaimer, and a "Made by" card: Chris Ghyzel with Homepage, Source on GitHub and LinkedIn links. |
| `404.html` | Not found; kept out of search engines. |
| `sitemap.xml` | Every page but the 404, at the same canonical URL the page names. Listed in the homepage repo's sitemap index. |

### 7.2 Links between filings

`pipeline/links.py`, both directions, within one company: amendment ↔ original (same base form and period) and
earnings 8-K ↔ the 10-Q/10-K filed within 60 days after it. Every summary links to the original on EDGAR.

### 7.3 Stock widgets

- TradingView "mini symbol overview" widget (`assets/quotes.js`, `macros.quote`), symbol `<exchange>:<ticker>` with the
  exchange from the SEC submissions data (`universe.listing_exchange`, e.g. NASDAQ:NVDA, NYSE:BRK.B).
- Company pages: live quote and 1-year chart. Major report pages: "*Ticker* stock" section with a 3-month chart around
  the filing date.
- Loaded only when scrolled into view; before that, or if third-party scripts are blocked, a plain link to the stock
  on TradingView shows. Reloaded when the reader's light/dark mode changes. Hidden when printing.
- Prices may be delayed; the About page credits TradingView. No API key; TradingView handles data licensing.

### 7.4 Look

- Matches https://cghyzel.github.io/: its `style.css` vendored as `assets/base.css` (paper/ink/seal palette, light and
  dark mode, sidebar layout), plus `assets/filings.css` using the same variables.
- Sidebar: site icon and name, nav (This week · Weekly digests · Companies · Filing guide · About).
- Site icon `assets/icon.svg`: a filing page with a rising trend line on the seal red. The CG mark is used only on the
  footer link to the homepage.
- Footer: links to the homepage, LinkedIn, GitHub and the source; "© 2026 Chris Ghyzel"; disclaimer on every page:
  AI-generated summaries may contain errors, the EDGAR original is authoritative, not investment advice, not
  affiliated with S&P Dow Jones Indices or the SEC.

## 8. Data layout

| Path | Contents | In git |
|---|---|---|
| `data/universe.json` | Tracked companies: ticker(s), CIK, name, sector, SEC name, former names, SIC, fiscal year end, exchange | Yes |
| `data/filings/YYYY/MM/DD/<accession>.json` | One record per major or notable filing: the source of truth | Yes |
| `data/counts/YYYY-MM-DD.json` | Filing counts per day: total, by form, by ticker | Yes |
| `data/digests/<week>.json` | Weekly digest | Yes |
| `.cache/` | Downloaded documents and summary jobs | No |
| `site/` | Built site | No: built by GitHub Actions |

Records are idempotent: one file per accession number, and existing data is reused.

## 9. Operations

### 9.1 Weekly job

- **Where:** a scheduled task in the Claude desktop app on the owner's Windows PC ("S&P 500 Filings: weekly
  update"), Saturdays at about 9:08 AM America/Los_Angeles. The PC and the app must be running; a missed run starts
  when the app is next open.
- **What:** the `/weekly-filings` skill (`.claude/skills/weekly-filings/SKILL.md`):
  1. Preflight: `SEC_USER_AGENT` is set (value never printed), credentials check, clean `git status`, `git pull --rebase`.
  2. `python -m pipeline.run --backfill 8` (the past week plus a day of overlap for late filings).
  3. Without API credentials, the agent summary path (§5.3) and the weekly digest, then `--site-only`.
  4. Checks: `pytest` passes; the digest matches the top filings; spot-check up to 2 summaries against the original;
     report anything still pending and why.
  5. Commit `data/` only and push.
  6. Report: weeks processed, counts, digest headline, top 3 developments with links, pending items, push result.

### 9.2 Deployment

`.github/workflows/pages.yml`: on a push to `main` touching `data/`, `templates/`, `assets/`, `pipeline/` or the
workflow, run the tests, build with `--site-only` and deploy to GitHub Pages. No secrets are needed in GitHub.

### 9.3 Commands

```powershell
.venv\Scripts\python -m pipeline.run                    # latest business day
.venv\Scripts\python -m pipeline.run --backfill 8       # the past week
.venv\Scripts\python -m pipeline.run --no-ai            # fetch only, no API summaries
.venv\Scripts\python -m pipeline.run --site-only        # rebuild site/ from data/
.venv\Scripts\python -m pipeline.summaries status       # pending summaries and digests
.venv\Scripts\python -m pytest -q
```

The repository is MIT licensed (`LICENSE`).

## 10. Security and privacy

- `SEC_USER_AGENT` and any Claude API key live only in the user's environment (read from the process or the Windows
  user environment). They are never printed, logged, written to files or committed, and never put in this spec.
- Git commits use the GitHub noreply address set in the repository's local config, not a personal email.
- Nothing personal beyond the published name and public profile links appears on the site.
- The site loads one third party: TradingView, only on pages with a widget and only when the widget scrolls into view.

## 11. Cost and scaling

### 11.1 Top 10 (current)

About 20 major reports a quarter, mostly in 3–4 earnings weeks. Estimated plan usage per weekly run (subagents
re-read earlier context as they read, mostly from cache):

| Week | Tokens |
|---|---|
| No major reports | 100–200k |
| 1–2 reports | 300–500k |
| Peak earnings week (~6 reports) | ~1M |

### 11.2 All S&P 500

About 4,000 major reports a year (per company: 3 10-Qs, 1 10-K, ~4 earnings releases).

- The agent path doesn't scale: about 200M tokens a quarter, ~70M in one earnings week, beyond a subscription plan.
- Use the **API path** with Sonnet 5.5 ($2 / $10 per million input/output tokens):

  | Item | Per year |
  |---|---|
  | 10-K/10-Q (~2,000 × ~70k in, ~3k out, ~$0.17) | ~$340 |
  | Earnings releases (~2,000 × ~12k in, ~2k out, ~$0.05) | ~$90 |
  | Weekly digests (52) | ~$7 |
  | **Total** | **~$450** (≈$110 a quarter; $40–60 in a peak week) |

  The Batch API halves this to about $225 a year. Haiku 5.5 would be about $25 a year with weaker summaries.
- GitHub Pages and Actions are free for a public repository; EDGAR is free.
- Estimates from last quarter's documents and list prices as of 2026-12-11; leave margin (bank 10-Qs are ~3× average).

Before switching `mode: sp500`: confirm the license of the constituents dataset (`constituents_url`), set API
credentials, and expect the first backfill to take hours under the SEC's 8 requests per second.

## 12. Open items

- **Cloud schedule** (deferred by the owner): a cloud scheduled task would run with the PC off. It needs
  `SEC_USER_AGENT` in the cloud environment and push access to the repo; the local task is paused once it works.
- **Full S&P 500 mode** (§11.2).
- **Homepage listing**: add this project to cghyzel.github.io's Projects (a separate repository; needs approval).
- Confirm TradingView's current widget terms for long-term use.

## 13. Acceptance checks

- `pytest` passes (42 tests: parsing, tiers, weekly pages, read check, agent summary path, digest links, quote widgets,
  exchange lookup, no search page).
- Every 10-K/10-Q on the site has a summary with a passing read check, or shows "Summary pending" with a logged reason.
- Every major report page links to its EDGAR original; every notable event links to EDGAR.
- The latest week's page shows "Top filings this week" and its digest.
- Stock widgets load on company and major report pages and stay readable in light and dark mode.
- No secret or contact value appears anywhere in the repository or the built site.
