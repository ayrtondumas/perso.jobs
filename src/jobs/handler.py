from jobs.crypto import secrets_equal
from jobs.http import headers_of, json_response, method_and_path
from jobs.mcp import handle_mcp
from jobs.secrets import ops_token
from jobs.web import handle_web


def handler(event, context):
    method, path = method_and_path(event)
    if (method, path) == ("GET", "/health"):
        return json_response(200, {"status": "ok"})
    if path == "/mcp":
        if not _ops_authorized(event):
            return json_response(401, {"error": "unauthorized"})
        return handle_mcp(event, method)
    return handle_web(event, method, path)


def _ops_authorized(event) -> bool:
    header = headers_of(event).get("authorization", "")
    if not header.lower().startswith("bearer "):
        return False
    token = header[7:].strip()
    try:
        expected = ops_token()
    except Exception:
        return False
    return secrets_equal(token, expected)
