from jobs.accounts import revoke_mcp_token
from jobs.crypto import COOKIE_NAME
from jobs.domain import decide_job, post_job
from jobs.handler import handler
from jobs.tenant import reset_user_id, set_user_id
from conftest import DEFAULT_TOKEN_ID, TEST_USER_ID, login

NEW_USER_ID = "google-sub-onboarding-user"
NEW_EMAIL = "onboard@example.com"
NEW_NAME = "Onboard User"


def _login_new_user(make_event):
    response, session = login(
        make_event,
        user_id=NEW_USER_ID,
        email=NEW_EMAIL,
        name=NEW_NAME,
    )
    assert response["statusCode"] == 302
    assert session
    return session


def _get(make_event, path, session=None, query=None):
    cookies = [f"{COOKIE_NAME}={session}"] if session else None
    return handler(make_event("GET", path, cookies=cookies, query=query), None)


def test_new_user_with_no_jobs_or_tokens_sees_onboarding(make_event):
    session = _login_new_user(make_event)
    page = _get(make_event, "/", session)
    body = page["body"]
    assert page["statusCode"] == 200
    assert "text/html" in page["headers"]["content-type"]
    csp = page["headers"]["content-security-policy"]
    assert "style-src 'self'" in csp
    assert "font-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "onboarding-page" in body
    assert "Welcome to Jobs Tracker" in body
    assert "Create your MCP token" in body
    assert "Create MCP token" in body
    assert "href='/tokens'" in body or 'href="/tokens"' in body
    assert "button is-primary" in body
    assert "https://jobs.tonton.company/mcp" in body
    assert "Authorization: Bearer" in body
    assert "Connect your MCP client" in body
    assert "Review your first suggested job" in body
    assert "href='/?board=1'" in body or 'href="/?board=1"' in body
    assert "data-step='1'" in body
    assert "onboarding-step is-current" in body
    assert "Done" not in body
    assert "class=\"board\"" not in body
    assert "data-status='accepted'" not in body
    assert "<style>" not in body
    assert "cdn" not in body.lower()
    assert NEW_NAME in body


def test_user_with_active_token_sees_step_one_done_and_step_two_focused(make_event):
    session = login(make_event)[1]
    page = _get(make_event, "/", session)
    body = page["body"]
    step1 = body.split("data-step='1'", 1)[1].split("data-step='2'", 1)[0]
    step2 = body.split("data-step='2'", 1)[1].split("data-step='3'", 1)[0]
    assert page["statusCode"] == 200
    assert "onboarding-page" in body
    assert "onboarding-step is-done' data-step='1'" in body
    assert "Done" in step1
    assert "Create MCP token" not in body
    assert "onboarding-step is-current' data-step='2'" in body
    assert "Connect your MCP client" in step2
    assert "https://jobs.tonton.company/mcp" in step2
    assert "class=\"board\"" not in body


def test_revoked_token_does_not_complete_step_one(make_event):
    session = login(make_event)[1]
    tenant = set_user_id(TEST_USER_ID)
    try:
        revoke_mcp_token(TEST_USER_ID, DEFAULT_TOKEN_ID)
    finally:
        reset_user_id(tenant)
    page = _get(make_event, "/", session)
    body = page["body"]
    assert page["statusCode"] == 200
    assert "onboarding-page" in body
    assert "Create MCP token" in body
    assert "Done" not in body.split("data-step='1'", 1)[1].split("data-step='2'", 1)[0]


def test_empty_board_preview_skips_onboarding(make_event):
    session = _login_new_user(make_event)
    page = _get(make_event, "/", session, query={"board": "1"})
    body = page["body"]
    assert page["statusCode"] == 200
    assert "onboarding-page" not in body
    assert "Welcome to Jobs Tracker" not in body
    assert "class=\"board\"" in body
    assert "data-status='accepted'" in body
    assert "0 active jobs" in body
    assert "<details class=\"rejected\"" in body


def test_user_with_proposed_job_sees_kanban_board(make_event):
    session = login(make_event)[1]
    job = post_job({"title": "Suggested Role", "company": "Inbox Co", "url": "https://jobs.example.com/onboard-proposed"})
    page = _get(make_event, "/", session)
    body = page["body"]
    assert page["statusCode"] == 200
    assert job["status"] == "proposed"
    assert "onboarding-page" not in body
    assert "Welcome to Jobs Tracker" not in body
    assert "class=\"board\"" in body
    assert "Open the Suggested inbox" in body
    assert "Suggested Role" not in body


def test_user_with_accepted_job_sees_kanban_board(make_event):
    session = login(make_event)[1]
    job = post_job({"title": "Accepted Role", "company": "Board Co", "url": "https://jobs.example.com/onboard-accepted"})
    decide_job(job["id"], "accepted", actor="user")
    page = _get(make_event, "/", session)
    body = page["body"]
    assert page["statusCode"] == 200
    assert "onboarding-page" not in body
    assert "class=\"board\"" in body
    assert "Accepted Role" in body
    assert "Board Co" in body


def test_unauthenticated_home_and_board_preview_redirect_to_login(make_event):
    home = handler(make_event("GET", "/"), None)
    preview = handler(make_event("GET", "/", query={"board": "1"}), None)
    bad = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}=not-a-session"]), None)
    assert home["statusCode"] == 302
    assert home["headers"]["location"] == "/login"
    assert preview["statusCode"] == 302
    assert preview["headers"]["location"] == "/login"
    assert bad["statusCode"] == 302
    assert bad["headers"]["location"] == "/login"


def test_onboarding_page_keeps_viewport_and_self_hosted_styles(make_event):
    session = _login_new_user(make_event)
    page = _get(make_event, "/", session)
    css = handler(make_event("GET", "/static/app.css"), None)
    body = page["body"]
    assert "name='viewport'" in body
    assert "width=device-width, initial-scale=1" in body
    assert "href='/static/bulma.min.css'" in body
    assert "href='/static/app.css'" in body
    assert "<script" not in body.lower()
    assert ".onboarding-page" in css["body"]
    assert ".onboarding-step.is-current" in css["body"]
