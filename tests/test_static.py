import base64
import hashlib

from jobs.handler import handler
from jobs.static_assets import ASSETS, BINARY_ASSETS, STATIC_ROOT, TEXT_ASSETS

BULMA_SHA256 = "67fa26df1ca9e95d8f2adc7c04fa1b15fa3d24257470ebc10cc68b9aab914bee"
MINGZAT_LATIN_SHA256 = "52cf1b775e3ac5de52a0d2bd6e9cde285619ac69960b273590a023f07b1e358a"
MINGZAT_LATIN_EXT_SHA256 = "955198a4cc00ec337693eea2a28f7d95e3fad91a68a35390419bfabd367f2040"

HTML_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'none'; "
    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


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


def test_vendored_mingzat_fonts_and_license():
    latin = (STATIC_ROOT / "mingzat-latin-400.woff2").read_bytes()
    latin_ext = (STATIC_ROOT / "mingzat-latin-ext-400.woff2").read_bytes()
    assert latin[:4] == b"wOF2"
    assert latin_ext[:4] == b"wOF2"
    assert hashlib.sha256(latin).hexdigest() == MINGZAT_LATIN_SHA256
    assert hashlib.sha256(latin_ext).hexdigest() == MINGZAT_LATIN_EXT_SHA256
    license_text = (STATIC_ROOT / "mingzat.OFL.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text
    assert "Mingzat" in license_text
    css = (STATIC_ROOT / "app.css").read_text(encoding="utf-8")
    assert '@font-face' in css
    assert 'font-family: "Mingzat"' in css
    assert 'url("/static/mingzat-latin-400.woff2")' in css
    assert 'url("/static/mingzat-latin-ext-400.woff2")' in css
    assert "fonts.googleapis.com" not in css
    assert "fonts.gstatic.com" not in css
    assert "--bulma-family-primary: \"Mingzat\", sans-serif;" in css
    assert "--bulma-body-family: \"Mingzat\", sans-serif;" in css
    assert "font-family: \"Mingzat\", sans-serif;" in css
    assert "html {\n  font-size: 100%;" in css
    assert "h1 { font-size: 4.210rem;" in css
    assert "h2 { font-size: 3.158rem;" in css
    assert "h3 { font-size: 2.369rem;" in css
    assert "h4 { font-size: 1.777rem;" in css
    assert "h5 { font-size: 1.333rem;" in css
    assert "small { font-size: 0.750rem;" in css
    assert "--text: #130b19;" in css
    assert "--background: #fdfcfd;" in css
    assert "--primary: #8c58b6;" in css
    assert "--secondary: #d7a3d6;" in css
    assert "--accent: #c275b7;" in css
    assert "--bulma-primary-h: 273deg;" in css
    assert "--bulma-primary-s: 39%;" in css
    assert "--bulma-primary-l: 53%;" in css
    assert ".title.is-4" in css
    assert ".kanban-column h2" in css
    assert ".job-card .title" in css


def test_static_css_is_public_with_cache_and_content_type(make_event):
    for name, content_type in TEXT_ASSETS.items():
        response = handler(make_event("GET", f"/static/{name}"), None)
        assert response["statusCode"] == 200
        assert response["headers"]["content-type"] == content_type
        assert response["headers"]["cache-control"] == "public, max-age=86400"
        assert response["headers"]["x-content-type-options"] == "nosniff"
        assert response["body"]
        assert "cdn.jsdelivr.net" not in response["body"]
        assert not response.get("isBase64Encoded")
    bulma = handler(make_event("GET", "/static/bulma.min.css"), None)
    app = handler(make_event("GET", "/static/app.css"), None)
    assert bulma["headers"]["content-type"] == "text/css; charset=utf-8"
    assert app["headers"]["content-type"] == "text/css; charset=utf-8"
    assert "bulma.io v1.0.4" in bulma["body"]
    assert "--tap: 44px" in app["body"]
    assert "Mingzat" in app["body"]
    copy_js = handler(make_event("GET", "/static/copy.js"), None)
    assert copy_js["statusCode"] == 200
    assert copy_js["headers"]["content-type"] == "text/javascript; charset=utf-8"
    assert "navigator.clipboard" in copy_js["body"]
    assert "data-copy-target" in copy_js["body"]
    assert "eval(" not in copy_js["body"]
    assert "innerHTML" not in copy_js["body"]
    assert "document.write" not in copy_js["body"]


def test_static_fonts_are_public_binary_woff2(make_event):
    for name, content_type in BINARY_ASSETS.items():
        response = handler(make_event("GET", f"/static/{name}"), None)
        assert response["statusCode"] == 200
        assert response["headers"]["content-type"] == content_type
        assert response["headers"]["cache-control"] == "public, max-age=86400"
        assert response["headers"]["x-content-type-options"] == "nosniff"
        assert response["isBase64Encoded"] is True
        raw = base64.b64decode(response["body"])
        assert raw[:4] == b"wOF2"
        assert raw == (STATIC_ROOT / name).read_bytes()
        assert name in ASSETS


def test_unknown_static_asset_is_not_found(make_event):
    missing = handler(make_event("GET", "/static/missing.css"), None)
    old = handler(make_event("GET", "/static/perfectui.css"), None)
    license_file = handler(make_event("GET", "/static/mingzat.OFL.txt"), None)
    bare = handler(make_event("GET", "/static"), None)
    posted = handler(make_event("POST", "/static/app.css"), None)
    posted_font = handler(make_event("POST", "/static/mingzat-latin-400.woff2"), None)
    assert missing["statusCode"] == 404
    assert old["statusCode"] == 404
    assert license_file["statusCode"] == 404
    assert bare["statusCode"] == 404
    assert posted["statusCode"] == 404
    assert posted_font["statusCode"] == 404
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
        "/static/mingzat.OFL.txt",
        "/static/../static/mingzat-latin-400.woff2",
    )
    for path in attempts:
        response = handler(make_event("GET", path), None)
        assert response["statusCode"] == 404, path
        assert "def handle_web" not in (response.get("body") or "")
        assert "Jobs" not in (response.get("body") or "")


def test_html_csp_allows_self_stylesheets_and_fonts_only(make_event):
    page = handler(make_event("GET", "/login"), None)
    csp = page["headers"]["content-security-policy"]
    assert page["statusCode"] == 200
    assert csp == HTML_CSP
    assert "font-src 'self'" in csp
    assert "fonts.googleapis.com" not in csp
    assert "fonts.gstatic.com" not in csp
    assert page["headers"]["referrer-policy"] == "no-referrer"
    assert "/static/bulma.min.css" in page["body"]
    assert "/static/app.css" in page["body"]
    assert "data-theme='light'" in page["body"]
    assert "perfectui" not in page["body"]
    assert "https://" not in page["body"]
    assert "fonts.googleapis.com" not in page["body"]
    assert "<style>" not in page["body"]
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
