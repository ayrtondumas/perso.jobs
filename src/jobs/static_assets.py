import base64
from pathlib import Path
from typing import Any

STATIC_ROOT = Path(__file__).resolve().parent / "static"

# Exact filenames only. Anything else, including path traversal, is a 404.
TEXT_ASSETS = {
    "bulma.min.css": "text/css; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "copy.js": "text/javascript; charset=utf-8",
}
BINARY_ASSETS = {
    "mingzat-latin-400.woff2": "font/woff2",
    "mingzat-latin-ext-400.woff2": "font/woff2",
}
ASSETS = {**TEXT_ASSETS, **BINARY_ASSETS}

CACHE_CONTROL = "public, max-age=86400"


def handle_static(method: str, path: str) -> dict[str, Any]:
    if method != "GET" or not path.startswith("/static/"):
        return _not_found()
    name = path[len("/static/") :]
    if name not in ASSETS or "/" in name or "\\" in name or ".." in name:
        return _not_found()
    file_path = (STATIC_ROOT / name).resolve()
    try:
        file_path.relative_to(STATIC_ROOT.resolve())
    except ValueError:
        return _not_found()
    if not file_path.is_file():
        return _not_found()
    headers = {
        "content-type": ASSETS[name],
        "cache-control": CACHE_CONTROL,
        "x-content-type-options": "nosniff",
    }
    if name in BINARY_ASSETS:
        body = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return {
            "statusCode": 200,
            "headers": headers,
            "body": body,
            "isBase64Encoded": True,
        }
    return {
        "statusCode": 200,
        "headers": headers,
        "body": file_path.read_text(encoding="utf-8"),
    }


def _not_found() -> dict[str, Any]:
    return {
        "statusCode": 404,
        "headers": {
            "content-type": "text/plain; charset=utf-8",
            "cache-control": "no-store",
            "x-content-type-options": "nosniff",
        },
        "body": "Not found",
    }
