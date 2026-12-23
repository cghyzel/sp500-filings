---
name: weekly-filings
description: Weekly update of the S&P 500 Filings site. Fetches the week's SEC filings for tracked companies, summarizes the major reports, writes the weekly digest, checks the result, then commits and pushes data/ so GitHub Pages republishes. Use when asked to update the filings site, run the weekly filings job, or backfill days.
---

# Weekly filings update

Run from the project root (the folder containing `pipeline/` and `config/universe.yml`).
Python: `.venv/Scripts/python` on Windows, `.venv/bin/python` elsewhere. If `.venv` is missing,
create it with Python 3.12 and `pip install -r requirements.txt`.

Arguments (optional): a date `YYYY-MM-DD` to process instead of today, or `backfill N` for N days.

## 1. Preflight

- SEC contact: run `python -c "from pipeline.edgar import sec_user_agent; print('set' if sec_user_agent() else 'unset')"`.
  If unset, stop and ask the user to set the `SEC_USER_AGENT` environment variable themselves
  (a name and contact email; the SEC requires it). Never print, write or commit its value.
- Summaries: with Claude API credentials (`ANTHROPIC_API_KEY` set, or an `ant auth login` profile) the
  pipeline writes them through the API. Without them (the usual case), run the pipeline with `--no-ai`
  and write the summaries yourself in step 2b, which uses the Claude plan's usage instead of an API bill.
- `git status`: if the folder is not a git repository yet, carry on and skip step 4 (say so in the report).
  If there are uncommitted changes outside `data/`, stop and ask. If a remote exists, `git pull --rebase`.

## 2. Run the pipeline

Default: `python -m pipeline.run --backfill 8` (covers the past week plus a day of overlap, so a late
filing is caught; finished filings and summaries are reused, so reruns are cheap). With a date argument, add
`--date YYYY-MM-DD`; with `backfill N`, use `--backfill N`. Let it finish; it prints one line per
summary and a final `site:` line.

Weekends and SEC holidays have no filings; that is normal. The current week's page is marked "so far"
until its Friday has been processed.

## 2b. Summaries without an API key

Skip this step if the pipeline already wrote the summaries through the API.

1. `python -m pipeline.summaries export` prepares one job per pending major report and prints the list.
   Each job folder `.cache/summary-jobs/<acc>/` holds `job.md` (instructions), `document.txt` (the
   whole filing) and `meta.json` (for the checker; don't open it). Reports the script skips (a failed
   download, a cover page that isn't the report) stay pending: list them in the report.
2. For each job with status "ready", start one subagent (Agent tool, `general-purpose`, model `sonnet`),
   up to 4 at a time, with this prompt (fill in the folder):

   > Read `<folder>/job.md` and follow it exactly. Read every line of `<folder>/document.txt` in
   > order with the Read tool, about 1,500 lines per call, from the first line to the last; don't skip
   > ahead or search the file for shortcuts. Then write `<folder>/answer.json` as job.md specifies, using
   > only facts from the document and the key numbers. Don't read meta.json and don't edit anything
   > else. Reply with the headline only.

   One subagent per report: a 10-Q is about 60k tokens and a 10-K up to 200k, so never read several
   reports in one context, and don't read document.txt in the main session.
3. `python -m pipeline.summaries apply <acc> [<acc> ...]` checks and saves each answer. It rejects an
   answer whose verification codes don't match (the document wasn't read to the end), whose cover-page
   facts don't match EDGAR, that states a figure the filing doesn't contain, or whose summary isn't one paragraph of about 150-250 words (earnings
   releases: 1-2 paragraphs). For a rejection, delete that `answer.json`, start a fresh subagent with the
   rejection reason added to its prompt, and apply again. After a second rejection leave it pending.
   If a "figures not found" figure is really supported by the filing in another form (look it up in
   document.txt), save it with `apply <acc> --figures-ok` and name the figure in the report. Never use the
   flag without checking.
4. Weekly digests: `python -m pipeline.summaries status` lists weeks without a written digest. For each
   (this one is small; do it yourself), run `python -m pipeline.summaries digest-input <week>`, follow its
   instructions using only the facts it gives, write the JSON to `.cache/summary-jobs/digest-<week>.json`,
   and run `python -m pipeline.summaries apply-digest <week> .cache/summary-jobs/digest-<week>.json`.
   It rejects figures that aren't in the top filings' summaries: fix the text. Use `--figures-ok` only after
   looking the figure up, and name it in the report.
5. `python -m pipeline.run --site-only` rebuilds the site with the new summaries.

## 3. Check the result

- `python -m pytest -q` must pass.
- Read `data/digests/<latest week>.json` (e.g. `2026-W50.json`): does the headline match the top filings?
  Is anything obviously wrong (a business day with 0 filings in `by_day`, an error message in a summary, an empty digest with filings present)?
- Spot-check up to 2 new 10-K/10-Q/earnings summaries: open the record in `data/filings/...`,
  compare its key numbers and claims with the original via its `url_primary` (or the cached text).
  If a summary states something the filing doesn't support, rerun that date with `--date YYYY-MM-DD --resummarize`,
  or delete the record's `summary` and `headline` fields and rerun.
- Count records still marked "Summary pending" (major reports without `summary`) and report them, with the
  reason the run logged ("not summarized: ..." or "read check failed"). A 10-K/10-Q summary is only saved
  after the whole document was read (API path: its cover-page facts matched EDGAR; agent path: also all
  three verification codes) — `read_check` in the record.

## 4. Publish

- `git add data/ && git commit -m "Filings update week <YYYY-Www>"` (only `data/`; `site/` is built by GitHub Actions).
- `git push` if a remote is configured. The `pages` workflow rebuilds the site and deploys it.
- If there is no remote yet, say so and stop after the commit.

## 5. Report

Reply with: the week(s) processed, the number of filings and summaries, the digest headline,
the top 3 developments with their site links (`https://cghyzel.github.io/sp500-filings/filings/<acc>.html`),
anything pending or suspicious, and whether the push happened.
