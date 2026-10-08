# Job Crawler — Design

## Purpose
Daily check of a list of company career pages for newly posted jobs, logged
locally for the user to review. Personal-scale tool: a handful of companies,
run once a day via Windows Task Scheduler.

## Config: `sites.yaml`
One entry per tracked company:

```yaml
- name: Stripe
  type: greenhouse
  board: stripe          # Greenhouse board token

- name: Vercel
  type: lever
  board: vercel           # Lever company slug

- name: SomeCo
  type: custom
  url: https://someco.com/careers
  selector: a.job-link    # CSS selector matching each job link
```

## Fetchers
- `greenhouse`: GET `https://boards-api.greenhouse.io/v1/boards/{board}/jobs`
  → JSON list of `{id, title, absolute_url}`.
- `lever`: GET `https://api.lever.co/v0/postings/{board}?mode=json`
  → JSON list of `{id, text, hostedUrl}`.
- `custom`: GET the page, parse with BeautifulSoup, select `selector`,
  each match's `.text` = title, `href` (resolved to absolute) = link.

Each fetcher normalizes to a list of `(job_id, title, link)`. `job_id` is the
link for custom/greenhouse/lever (stable, unique per posting).

## State & diffing
- `seen_jobs.json`: `{site_name: [job_id, ...]}`, written after each run.
- On each run, for each site: fetch current jobs, diff against stored
  `job_id`s, anything new → write to `new_jobs.log` as
  `TIMESTAMP | SITE | TITLE | LINK`, and update the stored set.
- First run for a site logs nothing as "new" (would dump every existing
  job) — it just seeds `seen_jobs.json`. A `--log-first-run` flag defeats
  this if the user wants to see the current full list once.

## Error handling
- A single site failing (network error, selector matches nothing, bad
  JSON) is logged as a warning and skipped — doesn't stop the whole run.

## Scheduling
- `schtasks /create` registers daily execution of
  `python job_crawler.py` from the project directory.

## Out of scope (v1)
- Workday / JS-rendered career pages (needs headless browser).
- Email/Slack notifications (local log file is sufficient per user).
- Retry/backoff beyond a single attempt per site per run.

## Files
- `job_crawler.py` — main script (fetchers, diff, logging, CLI entry).
- `sites.yaml` — user-edited site config.
- `requirements.txt` — `requests`, `beautifulsoup4`, `pyyaml`.
- `seen_jobs.json` — generated state (gitignored).
- `new_jobs.log` — generated output (gitignored).
