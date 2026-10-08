"""Minimal self-check for the diff logic and custom-page parsing. Run directly: python test_job_crawler.py"""
from unittest.mock import Mock, patch

from job_crawler import diff_new_jobs, fetch_custom, fetch_schwarz_digits


def test_diff_new_jobs():
    jobs = [("1", "A", "u1"), ("2", "B", "u2")]
    assert diff_new_jobs(jobs, {"1"}) == [("2", "B", "u2")]
    assert diff_new_jobs(jobs, set()) == jobs
    assert diff_new_jobs(jobs, {"1", "2"}) == []


def test_fetch_custom_parses_links():
    html = '<html><body><a class="job-link" href="/jobs/42">Engineer</a></body></html>'
    mock_resp = Mock(text=html)
    mock_resp.raise_for_status = lambda: None
    with patch("job_crawler.requests.get", return_value=mock_resp):
        jobs = fetch_custom("https://someco.com/careers", "a.job-link")
    assert jobs == [
        ("https://someco.com/jobs/42", "Engineer", "https://someco.com/jobs/42")
    ]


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


if __name__ == "__main__":
    test_diff_new_jobs()
    test_fetch_custom_parses_links()
    test_fetch_schwarz_digits_filters_and_dedupes_across_locales()
    print("All tests passed.")
