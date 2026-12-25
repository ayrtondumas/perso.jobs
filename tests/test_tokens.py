from urllib.parse import urlencode

from jobs.crypto import COOKIE_NAME
from jobs.handler import handler
from conftest import MCP_TOKEN, login, mcp_call


def _csrf(body: str) -> str:
    marker = 'name="csrf" value="'
    start = body.index(marker) + len(marker)
    end = body.index('"', start)
    return body[start:end]


def test_user_can_create_list_and_revoke_mcp_tokens(make_event):
    session = login(make_event)[1]
    page = handler(make_event("GET", "/tokens", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf(page["body"])
    created = handler(
        make_event(
            "POST",
            "/tokens",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "label": "laptop bot"}),
        ),
        None,
    )
    raw = None
    for line in created["body"].splitlines():
        if "<code>jt_" in line:
            raw = line.split("<code>", 1)[1].split("</code>", 1)[0]
            break
    ping = mcp_call(make_event, "ping", token=raw)
    listed = handler(make_event("GET", "/tokens", cookies=[f"{COOKIE_NAME}={session}"]), None)
    token_id = None
    marker = "/tokens/"
    for part in listed["body"].split("action='")[1:]:
        action = part.split("'", 1)[0]
        if action.startswith("/tokens/") and action.endswith("/revoke") and "laptop" not in action:
            token_id = action.split("/")[2]
    # Prefer the newly created token row by matching the label nearby.
    if "laptop bot" in listed["body"]:
        after = listed["body"].split("laptop bot", 1)[1]
        token_id = after.split("/tokens/", 1)[1].split("/revoke", 1)[0]
    revoked = handler(
        make_event(
            "POST",
            f"/tokens/{token_id}/revoke",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    after_revoke = mcp_call(make_event, "ping", token=raw)
    website = handler(make_event("GET", "/", headers={"authorization": f"Bearer {raw}"}), None)
    default_still_works = mcp_call(make_event, "ping", token=MCP_TOKEN)
    assert page["statusCode"] == 200
    assert "MCP Tokens" in page["body"]
    assert "Ready-to-copy bot prompts" in page["body"]
    assert "Search for jobs" in page["body"]
    assert "Load accepted jobs and apply" in page["body"]
    assert "data-copy-target='prompt-search-jobs'" in page["body"]
    assert "<script src='/static/copy.js' defer></script>" in page["body"]
    assert created["statusCode"] == 200
    assert raw and raw.startswith("jt_")
    assert "https://jobs.tonton.company/mcp" in created["body"]
    assert "shown only once" in created["body"]
    assert ping["statusCode"] == 200
    assert "laptop bot" in listed["body"]
    assert raw not in listed["body"]
    assert revoked["statusCode"] == 302
    assert after_revoke["statusCode"] == 401
    assert website["statusCode"] == 302
    assert default_still_works["statusCode"] == 200


def test_tokens_page_requires_login_and_csrf(make_event):
    missing = handler(make_event("GET", "/tokens"), None)
    session = login(make_event)[1]
    bad = handler(
        make_event(
            "POST",
            "/tokens",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": "nope", "label": "x"}),
        ),
        None,
    )
    assert missing["statusCode"] == 302
    assert missing["headers"]["location"] == "/login"
    assert bad["statusCode"] == 403
