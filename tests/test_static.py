import hashlib

from jobs.handler import handler
from jobs.static_assets import ASSETS, STATIC_ROOT

PERFECTUI_SHA256 = "ad43ec726bc5b9fa12c477743498b5467d37dc6b120fe760e1ab05c26f5bd687"


def test_vendored_perfectui_css_matches_pinned_hash():
    digest = hashlib.sha256((STATIC_ROOT / "perfectui.css").read_bytes()).hexdigest()
    assert digest == PERFECTUI_SHA256
    assert "pui-btn" in (STATIC_ROOT / "perfectui.css").read_text(encoding="utf-8")
    license_text = (STATIC_ROOT / "perfectui.LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Christopher Gonçalves" in license_text


def test_static_css_is_public_with_cache_and_content_type(make_event):
    for name, content_type in ASSETS.items():
        response = handler(make_event("GET", f"/static/{name}"), None)
        assert response["statusCode"] == 200
        assert response["headers"]["content-type"] == content_type
        assert response["headers"]["cache-control"] == "public, max-age=86400"
        assert response["headers"]["x-content-type-options"] == "nosniff"
        assert response["body"]
        assert "cdn.jsdelivr.net" not in response["body"]


def test_unknown_static_asset_is_not_found(make_event):
    missing = handler(make_event("GET", "/static/missing.css"), None)
    bare = handler(make_event("GET", "/static"), None)
    posted = handler(make_event("POST", "/static/app.css"), None)
    assert missing["statusCode"] == 404
    assert bare["statusCode"] == 404
    assert posted["statusCode"] == 404
    assert missing["headers"]["cache-control"] == "no-store"


def test_static_rejects_path_traversal(make_event):
    attempts = (
        "/static/../web.py",
        "/static/../../handler.py",
        "/static/perfectui.css/../../web.py",
        "/static/..%2fweb.py",
        "/static/%2e%2e/handler.py",
        "/static/app.css/../../../etc/passwd",
        "/static/perfectui.LICENSE",
    )
    for path in attempts:
        response = handler(make_event("GET", path), None)
        assert response["statusCode"] == 404, path
        assert "def handle_web" not in (response.get("body") or "")
        assert "Jobs" not in (response.get("body") or "")


def test_html_csp_allows_self_stylesheets_only(make_event):
    page = handler(make_event("GET", "/login"), None)
    csp = page["headers"]["content-security-policy"]
    assert page["statusCode"] == 200
    assert csp == (
        "default-src 'none'; style-src 'self'; img-src 'none'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    assert page["headers"]["referrer-policy"] == "no-referrer"
    assert "/static/perfectui.css" in page["body"]
    assert "https://" not in page["body"]
