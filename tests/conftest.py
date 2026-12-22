import json
from urllib.parse import urlencode

import pytest

from jobs.crypto import COOKIE_NAME, LOGIN_CSRF_COOKIE
from jobs.handler import handler
from jobs.secrets import OPS_TOKEN_PARAM, USER_SECRET_PARAM, clear_cache
from jobs.store import reset_store

OPS_TOKEN = "ops-test-token-value-32bytes-ok"
USER_SECRET = "user-test-secret-value-32bytes"


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    reset_store()
    clear_cache()
    secrets = {
        OPS_TOKEN_PARAM: OPS_TOKEN,
        USER_SECRET_PARAM: USER_SECRET,
    }
    monkeypatch.setattr("jobs.secrets._fetch", lambda name: secrets[name])
    yield
    clear_cache()
    reset_store()


@pytest.fixture
def make_event():
    def _make(method, path, *, headers=None, cookies=None, body=None, query=None):
        event = {
            "requestContext": {"http": {"method": method, "path": path}},
            "rawPath": path,
            "headers": {str(key).lower(): value for key, value in (headers or {}).items()},
            "cookies": list(cookies or []),
        }
        if body is not None:
            event["body"] = body if isinstance(body, str) else json.dumps(body)
        if query:
            event["queryStringParameters"] = query
            event["rawQueryString"] = urlencode(query)
        return event

    return _make


def cookie_value(response, name):
    for item in response.get("cookies") or []:
        if item.startswith(f"{name}="):
            return item.split(";", 1)[0].split("=", 1)[1]
    header = (response.get("headers") or {}).get("set-cookie", "")
    if header.startswith(f"{name}="):
        return header.split(";", 1)[0].split("=", 1)[1]
    return None


def login(make_event, secret=USER_SECRET):
    page = handler(make_event("GET", "/login"), None)
    csrf = cookie_value(page, LOGIN_CSRF_COOKIE)
    response = handler(
        make_event(
            "POST",
            "/login",
            cookies=[f"{LOGIN_CSRF_COOKIE}={csrf}"],
            body=urlencode({"csrf": csrf, "secret": secret}),
            headers={"content-type": "application/x-www-form-urlencoded"},
        ),
        None,
    )
    session = cookie_value(response, COOKIE_NAME)
    return response, session


def mcp_call(make_event, method, params=None, token=OPS_TOKEN, rpc_id=1):
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return handler(
        make_event(
            "POST",
            "/mcp",
            headers=headers,
            body={"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}},
        ),
        None,
    )


def mcp_tool(make_event, name, arguments=None, token=OPS_TOKEN):
    response = mcp_call(make_event, "tools/call", {"name": name, "arguments": arguments or {}}, token=token)
    payload = json.loads(response["body"])
    result = payload["result"]
    text = result["content"][0]["text"]
    parsed = None
    if not result.get("isError"):
        parsed = json.loads(text)
    return response, result, parsed, text
