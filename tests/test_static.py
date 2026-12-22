import hashlib

from jobs.handler import handler
from jobs.static_assets import ASSETS, STATIC_ROOT

BULMA_SHA256 = "67fa26df1ca9e95d8f2adc7c04fa1b15fa3d24257470ebc10cc68b9aab914bee"


def test_vendored_bulma_css_matches_pinned_hash():
    digest = hashlib.sha256((STATIC_ROOT / "bulma.min.css").read_bytes()).hexdigest()
    assert digest == BULMA_SHA256
    css = (STATIC_ROOT / "bulma.min.css").read_text(encoding="utf-8")
    assert "bulma.io v1.0.4" in css
    assert ".button" in css
    assert "cdn.jsdelivr.net" not in css
    license_text = (STATIC_ROOT / "bulma.LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Jeremy Thomas" in license_text
    assert not (STATIC_ROOT / "perfectui.css").exists()


def test_static_css_is_public_with_cache_and_content_type(make_event):
    for name, content_type in ASSETS.items():
        response = handler(make_event("GET", f"/static/{name}"), None)
        assert response["statusCode"] == 200
        assert response["headers"]["content-type"] == content_type
        assert response["headers"]["cache-control"] == "public, max-age=86400"
        assert response["headers"]["x-content-type-options"] == "nosniff"
        assert response["body"]
        assert "cdn.jsdelivr.net" not in response["body"]
    bulma = handler(make_event("GET", "/static/bulma.min.css"), None)
    app = handler(make_event("GET", "/static/app.css"), None)
    assert bulma["headers"]["content-type"] == "text/css; charset=utf-8"
    assert app["headers"]["content-type"] == "text/css; charset=utf-8"
    assert "bulma.io v1.0.4" in bulma["body"]
    assert "--tap: 44px" in app["body"]


def test_unknown_static_asset_is_not_found(make_event):
    missing = handler(make_event("GET", "/static/missing.css"), None)
    old = handler(make_event("GET", "/static/perfectui.css"), None)
    bare = handler(make_event("GET", "/static"), None)
    posted = handler(make_event("POST", "/static/app.css"), None)
    assert missing["statusCode"] == 404
    assert old["statusCode"] == 404
    assert bare["statusCode"] == 404
    assert posted["statusCode"] == 404
    assert missing["headers"]["cache-control"] == "no-store"
    assert old["headers"]["cache-control"] == "no-store"


def test_static_rejects_path_traversal(make_event):
    attempts = (
        "/static/../web.py",
        "/static/../../handler.py",
        "/static/bulma.min.css/../../web.py",
        "/static/..%2fweb.py",
        "/static/%2e%2e/handler.py",
        "/static/app.css/../../../etc/passwd",
        "/static/bulma.LICENSE",
        "/static/perfectui.css",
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
    assert "/static/bulma.min.css" in page["body"]
    assert "/static/app.css" in page["body"]
    assert "data-theme='light'" in page["body"]
    assert "perfectui" not in page["body"]
    assert "https://" not in page["body"]
    assert "<style>" not in page["body"]
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
