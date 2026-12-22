from jobs.accounts import resolve_mcp_user
from jobs.http import headers_of, json_response, method_and_path
from jobs.mcp import handle_mcp
from jobs.tenant import reset_user_id, set_user_id
from jobs.web import handle_web


def handler(event, context):
    method, path = method_and_path(event)
    if (method, path) == ("GET", "/health"):
        return json_response(200, {"status": "ok"})
    if path == "/mcp":
        user_id = _mcp_user_id(event)
        if not user_id:
            return json_response(401, {"error": "unauthorized"})
        token = set_user_id(user_id)
        try:
            return handle_mcp(event, method)
        finally:
            reset_user_id(token)
    return handle_web(event, method, path)


def _mcp_user_id(event) -> str | None:
    header = headers_of(event).get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    raw = header[7:].strip()
    if not raw:
        return None
    try:
        return resolve_mcp_user(raw)
    except Exception:
        return None
