"""Daily check of configured career pages for newly posted jobs.

Run manually or on a schedule: `python job_crawler.py`.
Prints jobs still listed that were first seen in the last 7 days (--days N).
New postings are appended to new_jobs.csv; first-seen dates live in seen_jobs.json.
"""
import argparse
import csv
import html
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit
from xml.etree import ElementTree

import requests
import yaml
from playwright.sync_api import sync_playwright

STATE_FILE = Path("seen_jobs.json")
CSV_FILE = Path("new_jobs.csv")
CSV_HEADER = ["Timestamp", "Site", "Title", "Link"]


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


def fetch_smartrecruiters(company, countries=None):
    url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    jobs = []
    offset = 0
    limit = 100
    while True:
        r = requests.get(url, params={"offset": offset, "limit": limit}, timeout=15)
        r.raise_for_status()
        data = r.json()
        postings = data["content"]
        for j in postings:
            if countries and j["location"]["country"].upper() not in countries:
                continue
            link = f"https://jobs.smartrecruiters.com/{company}/{j['id']}"
            jobs.append((j["id"], j["name"], link))
        offset += len(postings)
        if not postings or offset >= data["totalFound"]:
            break
    return jobs


def fetch_dvinci(url, categories=None, countries=None):
    # "d.vinci" is a shared HR/recruiting widget used by multiple companies
    # (e.g. VEDA, Encavis) under different hostnames; same JSON shape each time.
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    jobs = []
    for j in r.json():
        job_opening = j.get("jobOpening") or {}
        cats = [c["internalName"] for c in job_opening.get("categories", [])]
        if categories and not any(c in categories for c in cats):
            continue
        if countries:
            job_countries = {
                loc["country"]["isoA2"]
                for loc in job_opening.get("locations", [])
                if loc.get("country")
            }
            if not job_countries & set(countries):
                continue
        jobs.append((str(j["id"]), j["position"], j["jobPublicationURL"]))
    return jobs


def fetch_workday(host, tenant, site, facets=None):
    # Workday's CXS search API is the same shape for every company that uses
    # Workday for careers - only host/tenant/site/facet ids differ.
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    jobs = []
    offset = 0
    limit = 20
    while True:
        r = requests.post(
            url,
            json={"appliedFacets": facets or {}, "limit": limit, "offset": offset, "searchText": ""},
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        postings = data["jobPostings"]
        for j in postings:
            job_id = j["bulletFields"][0] if j.get("bulletFields") else j["externalPath"]
            link = f"https://{host}/en-US/{site}{j['externalPath']}"
            jobs.append((job_id, j["title"], link))
        offset += len(postings)
        if not postings or offset >= data["total"]:
            break
    return jobs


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


def fetch_wordpress(url):
    # WordPress sites with a "jobs" post type expose every posting at
    # /wp-json/wp/v2/jobs - no scraping needed. url is that endpoint.
    jobs = []
    page = 1
    while True:
        r = requests.get(url, params={"per_page": 100, "page": page},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=15)  # bare requests UA gets 403
        r.raise_for_status()
        for j in r.json():
            jobs.append((j["link"], html.unescape(j["title"]["rendered"]), j["link"]))
        if page >= int(r.headers.get("X-WP-TotalPages", 1)):
            return jobs
        page += 1


def fetch_pinpoint(url, cities=None):
    # Pinpoint HQ boards serve every posting at <board>/postings.json.
    # No country field, so filter by location city.
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    return [
        (j["id"], j["title"], j["url"])
        for j in r.json()["data"]
        if not cities or (j.get("location") or {}).get("city") in cities
    ]


def fetch_hibob(company, countries=None):
    # HiBob career sites (<company>.careers.hibob.com) are SPAs backed by one
    # JSON endpoint returning every ad; the company slug goes in a header.
    base = f"https://{company}.careers.hibob.com"
    r = requests.get(f"{base}/api/job-ad", headers={"companyIdentifier": company}, timeout=15)
    r.raise_for_status()
    return [
        (j["id"], j["title"], f"{base}/jobs/{j['id']}")
        for j in r.json()["jobAdDetails"]
        if not countries or j.get("country") in countries
    ]


def fetch_personio(url, offices=None):
    # Personio career sites publish every posting as XML at <careers site>/xml.
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return [
        (j.findtext("id"), j.findtext("name"), urljoin(url, f"/job/{j.findtext('id')}"))
        for j in ElementTree.fromstring(r.content).iter("position")
        if not offices or j.findtext("office") in offices
    ]


def fetch_ashby(board, locations=None):
    # Ashby's public posting API; a job matches if its primary or any
    # secondary location name is in `locations`.
    r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}", timeout=15)
    r.raise_for_status()
    return [
        (j["id"], j["title"], j["jobUrl"])
        for j in r.json()["jobs"]
        if not locations
        or {j["location"], *(s["location"] for s in j.get("secondaryLocations", []))} & set(locations)
    ]


def with_query_param(url, key, value):
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key]
    return parts._replace(query=urlencode(query + [(key, value)])).geturl()


def fetch_custom(url, selector, page_param=None, max_pages=50):
    # Headless browser so JS-rendered career pages (SPAs) work the same as
    # static ones - the tradeoff is a per-site CSS selector is still required.
    # With page_param, walks ?<page_param>=1,2,... until a page adds no new
    # links (some sites repeat the last page instead of returning empty).
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        jobs, seen = [], set()
        for n in range(1, max_pages + 1 if page_param else 2):
            page_url = with_query_param(url, page_param, n) if page_param else url
            page.goto(page_url, wait_until="networkidle", timeout=30000)
            added = 0
            for el in page.query_selector_all(selector):
                href = el.get_attribute("href")
                if not href:
                    continue
                link = urljoin(url, href)
                if link in seen:
                    continue
                seen.add(link)
                jobs.append((link, (el.inner_text() or "").strip(), link))
                added += 1
            if not added:
                break
        browser.close()
    return jobs


FETCHERS = {
    "greenhouse": lambda s: fetch_greenhouse(s["board"]),
    "lever": lambda s: fetch_lever(s["board"]),
    "schwarz_digits": lambda s: fetch_schwarz_digits(s.get("locations")),
    "dvinci": lambda s: fetch_dvinci(s["url"], s.get("categories"), s.get("countries")),
    "workday": lambda s: fetch_workday(s["host"], s["tenant"], s["site"], s.get("facets")),
    "smartrecruiters": lambda s: fetch_smartrecruiters(s["company"], s.get("countries")),
    "wordpress": lambda s: fetch_wordpress(s["url"]),
    "pinpoint": lambda s: fetch_pinpoint(s["url"], s.get("cities")),
    "hibob": lambda s: fetch_hibob(s["company"], s.get("countries")),
    "personio": lambda s: fetch_personio(s["url"], s.get("offices")),
    "ashby": lambda s: fetch_ashby(s["board"], s.get("locations")),
    "custom": lambda s: fetch_custom(s["url"], s["selector"], s.get("page_param")),
}


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


def diff_new_jobs(jobs, seen_ids):
    return [(jid, title, link) for jid, title, link in jobs if jid not in seen_ids]


# Date given to jobs seen before date tracking existed: old enough never to
# show up as recent.
BASELINE = "2000-01-01"


def append_to_csv(rows):
    is_new_file = not CSV_FILE.exists()
    with CSV_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if is_new_file:
            writer.writerow(CSV_HEADER)
        writer.writerows(rows)


def age_label(first_seen, is_new):
    """'NEW' if found this run, else how many days ago it was first seen."""
    if is_new:
        return "NEW"
    age = (date.today() - date.fromisoformat(first_seen)).days
    return "today" if age == 0 else f"{age} day{'s' if age > 1 else ''} old"


def fetch_site(site):
    """The site's jobs, or None (with a warning) if it can't be fetched."""
    fetcher = FETCHERS.get(site["type"])
    if fetcher is None:
        logging.warning("Unknown site type %r for %s, skipping", site["type"], site["name"])
        return None
    try:
        return fetcher(site)
    except Exception as e:
        logging.warning("Failed to fetch %s: %s", site["name"], e)
        return None


def run(sites, log_first_run=False, days=7):
    """State is {site: {job_id: first_seen_date}}. Prints jobs still listed whose
    first-seen date is within `days`; jobs no longer listed are dropped."""
    state = load_state()
    ts = datetime.now().isoformat(timespec="seconds")
    today = date.today().isoformat()
    cutoff = (date.today() - timedelta(days=days)).isoformat()  # ISO dates compare as strings
    csv_rows, recent = [], []
    # Sites are independent hosts, so fetch them concurrently; each site still
    # gets exactly its usual requests. map() returns results in sites order.
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch_site, sites))
    for site, jobs in zip(sites, results):
        if jobs is None:
            continue
        name = site["name"]
        is_first_run = name not in state
        known = state.get(name, {})
        if isinstance(known, list):  # pre-date-tracking format
            known = dict.fromkeys(known, BASELINE)
        new_jobs = diff_new_jobs(jobs, known)
        # A new site's jobs are dated today (so they show), but only go to the
        # CSV with --log-first-run to keep the log free of its whole backlog.
        if not is_first_run or log_first_run:
            csv_rows.extend([ts, name, title, link] for _, title, link in new_jobs)
        # Rebuilding from this fetch drops jobs no longer listed.
        state[name] = {jid: known.get(jid, today) for jid, _, _ in jobs}
        new_ids = {jid for jid, _, _ in new_jobs}
        recent.extend(
            (state[name][jid], jid in new_ids, name, title, link)
            for jid, title, link in jobs
            if state[name][jid] >= cutoff
        )
    for seen, is_new, name, title, link in sorted(recent, reverse=True):
        print(f"{age_label(seen, is_new)} | {name} | {title} | {link}")
    print(f"{len(recent)} live jobs first seen since {cutoff}")
    if csv_rows:
        append_to_csv(csv_rows)
    save_state(state)


def main():
    parser = argparse.ArgumentParser(description="Check career pages for new job postings.")
    parser.add_argument("--config", default="sites.yaml")
    parser.add_argument(
        "--log-first-run",
        action="store_true",
        help="Log all jobs found on a site's first run instead of just seeding state.",
    )
    parser.add_argument("--days", type=int, default=7, help="Show live jobs first seen within N days.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    sites = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or []
    run(sites, log_first_run=args.log_first_run, days=args.days)


if __name__ == "__main__":
    main()
