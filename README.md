# Job Crawler

A personal-scale crawler that checks career pages once a day and shows you the jobs that are **new**. It runs as one Python file, a YAML list of companies, and a JSON state file.

It was built with an AI pair programmer ([Claude Code](https://claude.com/claude-code)): the design spec, the reverse-engineering of each careers site's hidden API, the tests and the performance work. The [Built with AI](#built-with-ai) section below covers how that went.

```
NEW | Reonic | Senior Backend Engineer | https://jobs.ashbyhq.com/reonic/...
2 days old | Scalable Capital | Platform Engineer | https://jobs.smartrecruiters.com/...
6 days old | Airbus Software Engineering (Germany) | Software Developer | https://ag.wd3.myworkdayjobs.com/...
98 live jobs first seen since 2026-12-06
```

## Features

- **12 job-board integrations**: Greenhouse, Lever, Workday, SmartRecruiters, Personio, Ashby, HiBob, Pinpoint, d.vinci, WordPress REST, a dedicated Schwarz Digits fetcher, and a **headless-browser fallback** (Playwright) for any page you can target with a CSS selector.
- **API-first, not scraping**: most career sites are single-page apps backed by a public JSON/XML endpoint. The crawler calls that endpoint directly, so it runs fast and doesn't break when the page HTML changes.
- **Per-site filters** (country, city, office, category, Workday facets) so only relevant roles show up.
- **"First seen" tracking**: each job is stamped with the date it first appeared. Jobs that have been taken down drop out of the list automatically.
- **Concurrent fetching** with a thread pool: a full crawl of 17 sites takes about **6 s**, down from about 17 s when the sites were fetched one after another.
- **Fault-tolerant**: if one site fails, you get a warning and the rest of the run carries on.

## Quick start

```bash
pip install -r requirements.txt
playwright install chromium        # only needed for `type: custom` sites
python job_crawler.py              # live jobs first seen in the last 7 days
python job_crawler.py --days 1     # just today's
python job_crawler.py --log-first-run   # also log a new site's existing backlog to CSV
```

Outputs (both gitignored):
- `seen_jobs.json`: state, `{site: {job_id: first_seen_date}}`
- `new_jobs.csv`: an append-only log of every new posting (`Timestamp, Site, Title, Link`)

Schedule it daily on Windows:

```bash
schtasks /create /sc daily /tn JobCrawler /tr "python D:\path\to\job_crawler.py" /st 09:00
```

## Adding a company

Add an entry to `sites.yaml`. The comment at the top of that file explains where to find each field. Examples:

```yaml
- name: Reonic
  type: ashby
  board: reonic
  locations: [Augsburg]

- name: exmox
  type: personio
  url: "https://exmox-gmbh.jobs.personio.com/xml?language=de"
  offices: [Hamburg]

- name: Damovo
  type: custom                      # Playwright fallback
  url: "https://damovo.softgarden.io/en/vacancies"
  selector: ".matchValue.title a[href*=\"job/\"]"
```

## How it works

```
sites.yaml ──► FETCHERS[type](site) ──► [(job_id, title, link), ...]   (8 sites in parallel)
                                              │
seen_jobs.json ◄── diff against known ids ◄───┘
      │
      └──► print jobs first seen within --days, append new ones to new_jobs.csv
```

Every fetcher returns the same `(job_id, title, link)` tuples, so a new job board is one small function plus one line in `FETCHERS`.

## Tests

```bash
python -m pytest -q    # 15 tests, no network: HTTP calls are mocked
```

## Responsible use

This project is for **personal, non-commercial use only**: one person keeping track of jobs they might apply for.

**Not permitted:**
- Any commercial use. That includes selling, reselling or licensing the code, the data it collects, or a service built on it.
- Building job aggregators, lead lists, recruiter or market-intelligence products, or datasets from the crawled postings.
- Republishing or redistributing job postings collected with this tool.
- Running it at a scale or frequency that puts load on the sites it reads. It is designed to run **once a day**, on a handful of companies.

**If you use it personally:**
- Respect each site's Terms of Service and `robots.txt`. If a site forbids automated access, remove it from `sites.yaml`.
- Keep request rates low and do not remove the timeouts or the one-run-per-day design.
- Apply through the employer's official page. This tool only tells you a posting exists.

Job postings stay the property of the companies that publish them. This software comes as is, with no warranty, and you are responsible for how you use it.

### License

Licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Personal, research, educational and other non-commercial use is allowed. Commercial use is not.

---

## Built with AI

The project was developed together with Claude Code. In every step a human made the decisions, and the AI did most of the investigation and typing.

### 1. Spec before code
The first commit is a design document, not code: [`docs/superpowers/specs/2026-10-08-job-crawler-design.md`](docs/superpowers/specs/2026-10-08-job-crawler-design.md). It came out of a structured brainstorming session with the AI (using the *superpowers* brainstorming skill), which pinned down scope, the state format, first-run behaviour and what was out of scope (Workday, JS-rendered pages, notifications) before any code was written.

### 2. The AI as API detective
Most of the work went into finding out how each careers site actually loads its jobs. For each new company, the AI:
- opened the page in a headless browser (Playwright), watched the network requests and found the JSON or XML feed behind the UI;
- worked out the filtering parameters, for example:
  - Workday facet IDs for "Germany" and "Software Engineering";
  - HiBob's `companyIdentifier` header;
  - Personio's `/xml` feed;
  - WordPress's `/wp-json/wp/v2/<type>` endpoint, including the fact that it returns 403 without a browser `User-Agent`;
- checked the endpoint live, then wrote the smallest fetcher that works and a mocked test for it.

That's how the scope listed as out of scope in v1 (Workday, JS-rendered pages) ended up supported: the AI either found an API or fell back to Playwright.

### 3. Small, test-backed increments
The git history is a series of small commits, mostly one company or one board type each. Every change comes with a test in `test_job_crawler.py`, and the suite runs in under a second because no test hits the network.

### 4. Kept deliberately minimal
The AI ran under a "do the simplest thing that works" rule (the *ponytail* skill): standard library before new dependencies, one file instead of a package, no plugin framework. Known shortcuts are marked in the code with `ponytail:` comments that name the limit and how to upgrade. For example, Schwarz Digits is filtered by a hardcoded city list because their API has no country field.

### 5. Measured performance work
When the crawl got slow, the AI timed each site first instead of guessing. It found that one slow Playwright site was costing about 8 s; that site was dropped. Fetching then moved to a `ThreadPoolExecutor`. Each site still gets exactly the same requests, and results keep the config order. Full crawl: **25 s → 6 s**.

### 6. Memory across sessions
Sessions used persistent memory (claude-mem), so findings carried over from one session to the next: which location ID filters a board correctly, why a site was removed, what the timing baselines were. Adding a new company is usually a single short session.

### What the human did
- Chose which companies to track and what counts as relevant (German offices, software roles).
- Reviewed each change and steered the trade-offs (for example, dropping a slow site rather than adding caching).
- Owns the commits.
