import pytest

from jobs.urls import InvalidURL, is_http_url, normalize_url


def test_normalize_url_strips_tracking_fragment_slash_and_case():
    url = "HTTPS://Jobs.Example.COM/roles/eng/?utm_source=li&b=2&a=1&fbclid=xyz#apply"
    assert normalize_url(url) == "https://jobs.example.com/roles/eng?a=1&b=2"


def test_normalize_url_rejects_non_http():
    with pytest.raises(InvalidURL):
        normalize_url("javascript:alert(1)")
    with pytest.raises(InvalidURL):
        normalize_url("ftp://example.com/job")


def test_is_http_url_allows_only_http_and_https():
    assert is_http_url("https://example.com/a")
    assert is_http_url("http://example.com/a")
    assert not is_http_url("javascript:alert(1)")
    assert not is_http_url("data:text/html,hi")
