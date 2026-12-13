"""Minimal self-check for the diff logic and custom-page parsing. Run directly: python test_job_crawler.py"""
import csv
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import job_crawler
from job_crawler import (
    diff_new_jobs,
    fetch_custom,
    fetch_schwarz_digits,
    fetch_dvinci,
    fetch_workday,
    fetch_smartrecruiters,
    fetch_wordpress,
    fetch_pinpoint,
    append_to_csv,
)


def test_diff_new_jobs():
    jobs = [("1", "A", "u1"), ("2", "B", "u2")]
    assert diff_new_jobs(jobs, {"1"}) == [("2", "B", "u2")]
    assert diff_new_jobs(jobs, set()) == jobs
    assert diff_new_jobs(jobs, {"1", "2"}) == []


def test_fetch_custom_parses_links():
    fake_element = Mock()
    fake_element.get_attribute.return_value = "/jobs/42"
    fake_element.inner_text.return_value = "Engineer"

    fake_page = Mock()
    fake_page.query_selector_all.return_value = [fake_element]

    fake_browser = Mock()
    fake_browser.new_page.return_value = fake_page

    fake_playwright = Mock()
    fake_playwright.chromium.launch.return_value = fake_browser

    fake_context_manager = Mock()
    fake_context_manager.__enter__ = Mock(return_value=fake_playwright)
    fake_context_manager.__exit__ = Mock(return_value=False)

    with patch("job_crawler.sync_playwright", return_value=fake_context_manager):
        jobs = fetch_custom("https://someco.com/careers", "a.job-link")
    assert jobs == [
        ("https://someco.com/jobs/42", "Engineer", "https://someco.com/jobs/42")
    ]


def test_fetch_custom_paginates_until_no_new_links():
    def el(href):
        e = Mock()
        e.get_attribute.return_value = href
        e.inner_text.return_value = href
        return e

    # page 3 repeats page 2, like sites that clamp out-of-range pages
    pages = {"1": [el("/j/1"), el("/j/2")], "2": [el("/j/3")], "3": [el("/j/3")]}
    visited = []
    fake_page = Mock()
    fake_page.goto.side_effect = lambda u, **kw: visited.append(u)
    fake_page.query_selector_all.side_effect = lambda sel: pages[visited[-1][-1]]

    fake_browser = Mock()
    fake_browser.new_page.return_value = fake_page
    fake_playwright = Mock()
    fake_playwright.chromium.launch.return_value = fake_browser
    cm = Mock()
    cm.__enter__ = Mock(return_value=fake_playwright)
    cm.__exit__ = Mock(return_value=False)

    with patch("job_crawler.sync_playwright", return_value=cm):
        jobs = fetch_custom("https://x.com/jobs?q=&page=9", "a", page_param="page")
    assert [j[0] for j in jobs] == [f"https://x.com/j/{i}" for i in (1, 2, 3)]
    assert visited == [f"https://x.com/jobs?q=&page={i}" for i in (1, 2, 3)]


def test_fetch_schwarz_digits_filters_and_dedupes_across_locales():
    de_page = {
        "jobs": [
            {"id": "1", "title": "Berlin Job (DE)", "url": "u1", "location": "Berlin "},
            {"id": "2", "title": "Sofia Job (DE)", "url": "u2", "location": "Sofia"},
        ],
        "pagination": {"resultsPerPage": 2, "totalCount": 2},
    }
    en_page = {
        "jobs": [
            {"id": "1", "title": "Berlin Job (EN)", "url": "u1", "location": "Berlin"},
            {"id": "3", "title": "Heilbronn Job (EN)", "url": "u3", "location": "Heilbronn"},
        ],
        "pagination": {"resultsPerPage": 2, "totalCount": 2},
    }
    responses = [de_page, en_page]

    def fake_post(*args, **kwargs):
        resp = Mock()
        resp.raise_for_status = lambda: None
        resp.json = lambda: responses.pop(0)
        return resp

    with patch("job_crawler.requests.post", side_effect=fake_post):
        jobs = fetch_schwarz_digits(locations=["Berlin", "Heilbronn"])
    assert jobs == [("1", "Berlin Job (DE)", "u1"), ("3", "Heilbronn Job (EN)", "u3")]


def test_fetch_dvinci_filters_by_category():
    api_jobs = [
        {
            "id": 1,
            "position": "Java Dev",
            "jobPublicationURL": "u1",
            "jobOpening": {"categories": [{"internalName": "SOFTWAREENTWICKLUNG"}]},
        },
        {
            "id": 2,
            "position": "Payroll Specialist",
            "jobPublicationURL": "u2",
            "jobOpening": {"categories": [{"internalName": "ENTGELT"}]},
        },
    ]
    mock_resp = Mock()
    mock_resp.raise_for_status = lambda: None
    mock_resp.json = lambda: api_jobs
    with patch("job_crawler.requests.get", return_value=mock_resp):
        jobs = fetch_dvinci("https://example.com/list.json", categories=["SOFTWAREENTWICKLUNG"])
    assert jobs == [("1", "Java Dev", "u1")]


def test_fetch_dvinci_filters_by_country():
    api_jobs = [
        {
            "id": 1,
            "position": "Hamburg Job",
            "jobPublicationURL": "u1",
            "jobOpening": {"locations": [{"country": {"isoA2": "DE"}}]},
        },
        {
            "id": 2,
            "position": "Milan Job",
            "jobPublicationURL": "u2",
            "jobOpening": {"locations": [{"country": {"isoA2": "IT"}}]},
        },
    ]
    mock_resp = Mock()
    mock_resp.raise_for_status = lambda: None
    mock_resp.json = lambda: api_jobs
    with patch("job_crawler.requests.get", return_value=mock_resp):
        jobs = fetch_dvinci("https://example.com/list.json", countries=["DE"])
    assert jobs == [("1", "Hamburg Job", "u1")]


def test_fetch_workday_paginates_and_builds_links():
    page1 = {
        "total": 3,
        "jobPostings": [
            {"title": "Job A", "externalPath": "/job/A_JR1", "bulletFields": ["JR1"]},
            {"title": "Job B", "externalPath": "/job/B_JR2", "bulletFields": ["JR2"]},
        ],
    }
    page2 = {
        "total": 3,
        "jobPostings": [
            {"title": "Job C", "externalPath": "/job/C_JR3", "bulletFields": ["JR3"]},
        ],
    }
    responses = [page1, page2]

    def fake_post(*args, **kwargs):
        resp = Mock()
        resp.raise_for_status = lambda: None
        resp.json = lambda: responses.pop(0)
        return resp

    with patch("job_crawler.requests.post", side_effect=fake_post):
        jobs = fetch_workday("example.wd3.myworkdayjobs.com", "ex", "Example")
    assert jobs == [
        ("JR1", "Job A", "https://example.wd3.myworkdayjobs.com/en-US/Example/job/A_JR1"),
        ("JR2", "Job B", "https://example.wd3.myworkdayjobs.com/en-US/Example/job/B_JR2"),
        ("JR3", "Job C", "https://example.wd3.myworkdayjobs.com/en-US/Example/job/C_JR3"),
    ]


def test_fetch_smartrecruiters_paginates_and_filters_by_country():
    page1 = {
        "totalFound": 2,
        "content": [
            {"id": "1", "name": "Berlin Job", "location": {"country": "de"}},
        ],
    }
    page2 = {
        "totalFound": 2,
        "content": [
            {"id": "2", "name": "Paris Job", "location": {"country": "fr"}},
        ],
    }
    responses = [page1, page2]

    def fake_get(*args, **kwargs):
        resp = Mock()
        resp.raise_for_status = lambda: None
        resp.json = lambda: responses.pop(0)
        return resp

    with patch("job_crawler.requests.get", side_effect=fake_get):
        jobs = fetch_smartrecruiters("ExampleCo", countries=["DE"])
    assert jobs == [("1", "Berlin Job", "https://jobs.smartrecruiters.com/ExampleCo/1")]


def test_fetch_wordpress_paginates_and_unescapes_titles():
    pages = [
        [{"link": "u1", "title": {"rendered": "R&amp;D Engineer"}}],
        [{"link": "u2", "title": {"rendered": "Admin"}}],
    ]

    def fake_get(*args, **kwargs):
        resp = Mock()
        resp.raise_for_status = lambda: None
        resp.headers = {"X-WP-TotalPages": "2"}
        resp.json = lambda: pages.pop(0)
        return resp

    with patch("job_crawler.requests.get", side_effect=fake_get):
        jobs = fetch_wordpress("https://example.com/wp-json/wp/v2/jobs")
    assert jobs == [("u1", "R&D Engineer", "u1"), ("u2", "Admin", "u2")]


def test_append_to_csv_creates_and_appends():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "new_jobs.csv"
        with patch.object(job_crawler, "CSV_FILE", csv_path):
            append_to_csv([["t1", "SiteA", "Job 1", "u1"]])
            append_to_csv([["t2", "SiteB", "Job 2", "u2"]])
        with csv_path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
    assert rows == [
        ["Timestamp", "Site", "Title", "Link"],
        ["t1", "SiteA", "Job 1", "u1"],
        ["t2", "SiteB", "Job 2", "u2"],
    ]


def test_fetch_pinpoint_filters_by_city():
    resp = Mock()
    resp.raise_for_status = lambda: None
    resp.json = lambda: {"data": [
        {"id": "1", "title": "Dev", "url": "u1", "location": {"city": "Mannheim"}},
        {"id": "2", "title": "Sales", "url": "u2", "location": {"city": "Madrid"}},
        {"id": "3", "title": "Remote", "url": "u3", "location": None},
    ]}
    with patch("job_crawler.requests.get", return_value=resp):
        assert fetch_pinpoint("x", ["Mannheim"]) == [("1", "Dev", "u1")]
        assert len(fetch_pinpoint("x")) == 3


def test_run_dates_jobs_drops_removed_and_shows_last_7_days():
    today = date.today()
    recent = (today - timedelta(days=3)).isoformat()
    old = (today - timedelta(days=10)).isoformat()
    state = {"S": {"recent": recent, "old": old, "gone": recent}, "Legacy": ["a"]}
    listings = {
        "S": [("recent", "Recent", "u1"), ("old", "Old", "u2"), ("new", "New", "u3")],
        "Legacy": [("a", "A", "ua"), ("b", "B", "ub")],
        "Fresh": [("f", "F", "uf")],  # never crawled before: dated today, shown
    }
    fake_fetchers = {"fake": lambda s: listings[s["name"]]}
    with tempfile.TemporaryDirectory() as tmp:
        state_file = Path(tmp) / "seen.json"
        state_file.write_text(json.dumps(state))
        with patch.object(job_crawler, "STATE_FILE", state_file), \
             patch.object(job_crawler, "CSV_FILE", Path(tmp) / "jobs.csv"), \
             patch.dict(job_crawler.FETCHERS, fake_fetchers), \
             patch("builtins.print") as fake_print:
            job_crawler.run([{"name": n, "type": "fake"} for n in listings])
            saved = json.loads(state_file.read_text())
    t, base = today.isoformat(), job_crawler.BASELINE
    assert saved == {
        "S": {"recent": recent, "old": old, "new": t},  # "gone" dropped, dates kept
        "Legacy": {"a": base, "b": t},
        "Fresh": {"f": t},
    }
    printed = [str(c.args[0]) for c in fake_print.call_args_list]
    assert printed[:4] == ["NEW | S | New | u3", "NEW | Legacy | B | ub",
                           "NEW | Fresh | F | uf", "3 days old | S | Recent | u1"]
    yesterday = (today - timedelta(days=1)).isoformat()
    assert job_crawler.age_label(yesterday, False) == "1 day old"
    assert job_crawler.age_label(t, False) == "today"  # seen in an earlier run today


def test_fetch_personio_parses_feed():
    xml = b"""<workzag-jobs><position><id>1</id><name>Dev &amp; Ops</name><jobDescriptions>
    <jobDescription><name>Profil</name></jobDescription></jobDescriptions></position></workzag-jobs>"""
    with patch("job_crawler.requests.get") as get:
        get.return_value.content = xml
        jobs = job_crawler.fetch_personio("https://x.jobs.personio.com/xml?language=de")
    assert jobs == [("1", "Dev & Ops", "https://x.jobs.personio.com/job/1")]


def test_fetch_personio_filters_by_office():
    xml = b"""<workzag-jobs><position><id>1</id><name>A</name><office>Hamburg</office></position>
    <position><id>2</id><name>B</name><office>Beijing, China</office></position></workzag-jobs>"""
    with patch("job_crawler.requests.get") as get:
        get.return_value.content = xml
        jobs = job_crawler.fetch_personio("https://x.jobs.personio.com/xml", ["Hamburg"])
    assert [j[0] for j in jobs] == ["1"]


def test_fetch_ashby_filters_by_primary_or_secondary_location():
    jobs = [
        {"id": "a", "title": "A", "jobUrl": "u/a", "location": "Augsburg", "secondaryLocations": []},
        {"id": "b", "title": "B", "jobUrl": "u/b", "location": "Berlin",
         "secondaryLocations": [{"location": "Augsburg"}]},
        {"id": "c", "title": "C", "jobUrl": "u/c", "location": "Berlin", "secondaryLocations": []},
    ]
    with patch("job_crawler.requests.get") as get:
        get.return_value.json.return_value = {"jobs": jobs}
        result = job_crawler.fetch_ashby("x", ["Augsburg"])
    assert result == [("a", "A", "u/a"), ("b", "B", "u/b")]


if __name__ == "__main__":
    test_fetch_ashby_filters_by_primary_or_secondary_location()
    test_fetch_personio_parses_feed()
    test_fetch_personio_filters_by_office()
    test_run_dates_jobs_drops_removed_and_shows_last_7_days()
    test_fetch_pinpoint_filters_by_city()
    test_diff_new_jobs()
    test_fetch_custom_parses_links()
    test_fetch_schwarz_digits_filters_and_dedupes_across_locales()
    test_fetch_dvinci_filters_by_category()
    test_fetch_dvinci_filters_by_country()
    test_fetch_workday_paginates_and_builds_links()
    test_fetch_smartrecruiters_paginates_and_filters_by_country()
    test_append_to_csv_creates_and_appends()
    print("All tests passed.")
