"""Daily check of configured career pages for newly posted jobs.

Run manually or on a schedule: `python job_crawler.py`.
New postings are appended to new_jobs.log; seen state lives in seen_jobs.json.
"""
import argparse
import json
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
import yaml
from playwright.sync_api import sync_playwright

STATE_FILE = Path("seen_jobs.json")
LOG_FILE = Path("new_jobs.log")


def fetch_greenhouse(board):
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return [(str(j["id"]), j["title"], j["absolute_url"]) for j in r.json()["jobs"]]


def fetch_lever(board):
    url = f"https://api.lever.co/v0/postings/{board}?mode=json"
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return [(j["id"], j["text"], j["hostedUrl"]) for j in r.json()]


SCHWARZ_DIGITS_LOCALE_URLS = [
    "https://schwarz-digits.de/api/v1/job/search",  # German-language postings
    "https://schwarz-digits.de/en/api/v1/job/search",  # English-language postings
]


def fetch_schwarz_digits(locations=None, urls=None):
    # ponytail: API exposes no country facet, only location_city. Filtering by
    # a hardcoded city list breaks silently if a new German office city opens;
    # upgrade by re-checking the site's city list if "Germany" jobs look wrong.
    # The two locales list overlapping postings under the same job id, so dedupe.
    seen_ids = set()
    jobs = []
    for base_url in urls or SCHWARZ_DIGITS_LOCALE_URLS:
        page = 1
        while True:
            r = requests.post(
                base_url,
                json={"page": page, "perPage": 100, "filters": []},
                headers={"Accept": "application/json"},
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
            for j in data["jobs"]:
                location = j["location"].strip()
                if locations and location not in locations:
                    continue
                if j["id"] in seen_ids:
                    continue
                seen_ids.add(j["id"])
                jobs.append((j["id"], j["title"], j["url"]))
            pagination = data["pagination"]
            if page * pagination["resultsPerPage"] >= pagination["totalCount"]:
                break
            page += 1
    return jobs


def fetch_custom(url, selector):
    # Headless browser so JS-rendered career pages (SPAs) work the same as
    # static ones - the tradeoff is a per-site CSS selector is still required.
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(url, wait_until="networkidle", timeout=30000)
        jobs = []
        for el in page.query_selector_all(selector):
            href = el.get_attribute("href")
            if not href:
                continue
            link = urljoin(url, href)
            title = (el.inner_text() or "").strip()
            jobs.append((link, title, link))
        browser.close()
    return jobs


FETCHERS = {
    "greenhouse": lambda s: fetch_greenhouse(s["board"]),
    "lever": lambda s: fetch_lever(s["board"]),
    "schwarz_digits": lambda s: fetch_schwarz_digits(s.get("locations")),
    "custom": lambda s: fetch_custom(s["url"], s["selector"]),
}


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


def diff_new_jobs(jobs, seen_ids):
    return [(jid, title, link) for jid, title, link in jobs if jid not in seen_ids]


def log_new_jobs(site_name, new_jobs):
    ts = datetime.now().isoformat(timespec="seconds")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        for _, title, link in new_jobs:
            line = f"{ts} | {site_name} | {title} | {link}"
            print(line)
            f.write(line + "\n")


def run(sites, log_first_run=False):
    state = load_state()
    for site in sites:
        name = site["name"]
        fetcher = FETCHERS.get(site["type"])
        if fetcher is None:
            logging.warning("Unknown site type %r for %s, skipping", site["type"], name)
            continue
        try:
            jobs = fetcher(site)
        except Exception as e:
            logging.warning("Failed to fetch %s: %s", name, e)
            continue

        is_first_run = name not in state
        new_jobs = diff_new_jobs(jobs, set(state.get(name, [])))
        if new_jobs and (log_first_run or not is_first_run):
            log_new_jobs(name, new_jobs)
        state[name] = [jid for jid, _, _ in jobs]
    save_state(state)


def main():
    parser = argparse.ArgumentParser(description="Check career pages for new job postings.")
    parser.add_argument("--config", default="sites.yaml")
    parser.add_argument(
        "--log-first-run",
        action="store_true",
        help="Log all jobs found on a site's first run instead of just seeding state.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    sites = yaml.safe_load(Path(args.config).read_text()) or []
    run(sites, log_first_run=args.log_first_run)


if __name__ == "__main__":
    main()
