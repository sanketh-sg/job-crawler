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


def test_fetch_schwarz_digits_filters_by_location():
    page_data = {
        "jobs": [
            {"id": "1", "title": "Berlin Job", "url": "u1", "location": "Berlin"},
            {"id": "2", "title": "Sofia Job", "url": "u2", "location": "Sofia"},
        ],
        "pagination": {"resultsPerPage": 2, "totalCount": 2},
    }
    mock_resp = Mock()
    mock_resp.raise_for_status = lambda: None
    mock_resp.json = lambda: page_data
    with patch("job_crawler.requests.post", return_value=mock_resp):
        jobs = fetch_schwarz_digits("https://example.com/api", locations=["Berlin"])
    assert jobs == [("1", "Berlin Job", "u1")]


if __name__ == "__main__":
    test_diff_new_jobs()
    test_fetch_custom_parses_links()
    test_fetch_schwarz_digits_filters_by_location()
    print("All tests passed.")
