import base64
import json
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode


JSON_HEADERS = {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
}

HTML_HEADERS = {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}


def method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    http = (event.get("requestContext") or {}).get("http") or {}
    method = (http.get("method") or event.get("httpMethod") or "GET").upper()
    path = http.get("path") or event.get("rawPath") or event.get("path") or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/") or "/"
    return method, path


def headers_of(event: dict[str, Any]) -> dict[str, str]:
    raw = event.get("headers") or {}
    return {str(key).lower(): "" if value is None else str(value) for key, value in raw.items()}


def cookies_of(event: dict[str, Any]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for item in event.get("cookies") or []:
        if "=" in item:
            name, value = item.split("=", 1)
            cookies[name.strip()] = value.strip()
    header = headers_of(event).get("cookie", "")
    if header:
        for part in header.split(";"):
            if "=" in part:
                name, value = part.split("=", 1)
                cookies.setdefault(name.strip(), value.strip())
    return cookies


def query_of(event: dict[str, Any]) -> dict[str, str]:
    params = event.get("queryStringParameters")
    if isinstance(params, dict) and params:
        return {str(key): "" if value is None else str(value) for key, value in params.items()}
    raw = event.get("rawQueryString") or ""
    return {key: value for key, value in parse_qsl(raw, keep_blank_values=True)}


def body_of(event: dict[str, Any]) -> str:
    body = event.get("body")
    if body is None:
        return ""
    if event.get("isBase64Encoded"):
        return base64.b64decode(body).decode("utf-8")
    if isinstance(body, bytes):
        return body.decode("utf-8")
    return str(body)


def form_of(event: dict[str, Any]) -> dict[str, str]:
    parsed = parse_qs(body_of(event), keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def json_response(status: int, body: Any, extra_headers: dict[str, str] | None = None) -> dict[str, Any]:
    headers = dict(JSON_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    return {
        "statusCode": status,
        "headers": headers,
        "body": json.dumps(body),
    }


def html_response(
    status: int,
    body: str,
    extra_headers: dict[str, str] | None = None,
    cookies: list[str] | None = None,
) -> dict[str, Any]:
    headers = dict(HTML_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    response: dict[str, Any] = {
        "statusCode": status,
        "headers": headers,
        "body": body,
    }
    if cookies:
        response["cookies"] = cookies
        if len(cookies) == 1:
            headers["set-cookie"] = cookies[0]
    return response


def redirect(location: str, cookies: list[str] | None = None) -> dict[str, Any]:
    return html_response(302, "", extra_headers={"location": location}, cookies=cookies)


def empty_response(status: int, extra_headers: dict[str, str] | None = None) -> dict[str, Any]:
    headers = {"cache-control": "no-store"}
    if extra_headers:
        headers.update(extra_headers)
    return {"statusCode": status, "headers": headers, "body": ""}


def encode_cursor(payload: dict[str, Any] | None) -> str | None:
    if not payload:
        return None
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, Any] | None:
    if not cursor:
        return None
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError("invalid cursor") from exc
    if not isinstance(payload, dict):
        raise ValueError("invalid cursor")
    return payload


def with_query(path: str, params: dict[str, str]) -> str:
    if not params:
        return path
    return f"{path}?{urlencode(params)}"
