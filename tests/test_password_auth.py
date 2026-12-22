from urllib.parse import urlencode

from jobs.accounts import LOCKOUT_SECONDS, MAX_FAILED_LOGINS, signup_password_user
from jobs.crypto import COOKIE_NAME, LOGIN_CSRF_COOKIE, read_session
from jobs.handler import handler
from jobs.keys import AUTH_SK, email_auth_pk, tenant_pk
from jobs.store import get_store
from conftest import (
    SESSION_SECRET,
    TEST_EMAIL,
    TEST_USER_ID,
    cookie_value,
    login,
    mcp_call,
    mcp_tool,
)

PASSWORD = "correct-horse"
OTHER_PASSWORD = "battery-staple"


def _csrf_from_html(body: str) -> str:
    marker = 'name="csrf" value="'
    start = body.index(marker) + len(marker)
    end = body.index('"', start)
    return body[start:end]


def _preauth(make_event, path="/login"):
    page = handler(make_event("GET", path), None)
    return page, _csrf_from_html(page["body"]), cookie_value(page, LOGIN_CSRF_COOKIE)


def _post_auth(make_event, path, csrf, cookie, fields):
    payload = {"csrf": csrf, **fields}
    cookies = [f"{LOGIN_CSRF_COOKIE}={cookie}"] if cookie else []
    return handler(
        make_event("POST", path, cookies=cookies, body=urlencode(payload)),
        None,
    )


def signup(make_event, *, email, password=PASSWORD, confirm=None, name="Pat"):
    _, csrf, cookie = _preauth(make_event, "/signup")
    return _post_auth(
        make_event,
        "/signup",
        csrf,
        cookie,
        {
            "email": email,
            "name": name,
            "password": password,
            "confirm": password if confirm is None else confirm,
        },
    )


def password_login(make_event, *, email, password=PASSWORD):
    _, csrf, cookie = _preauth(make_event, "/login")
    return _post_auth(
        make_event,
        "/login",
        csrf,
        cookie,
        {"email": email, "password": password},
    )


def _session_cookie_header(response):
    return next(item for item in response["cookies"] if item.startswith(f"{COOKIE_NAME}="))


def test_login_and_signup_pages_include_password_forms(make_event):
    login_page, login_csrf, login_cookie = _preauth(make_event, "/login")
    signup_page, signup_csrf, signup_cookie = _preauth(make_event, "/signup")
    login_set_cookie = next(item for item in login_page["cookies"] if item.startswith(f"{LOGIN_CSRF_COOKIE}="))
    assert login_page["statusCode"] == 200
    assert "Sign in with Google" in login_page["body"]
    assert "Sign in with email" in login_page["body"]
    assert "Create an account" in login_page["body"]
    assert login_csrf
    assert login_cookie
    assert "Secure" in login_set_cookie
    assert "HttpOnly" in login_set_cookie
    assert "SameSite=Lax" in login_set_cookie
    assert signup_page["statusCode"] == 200
    assert "Confirm password" in signup_page["body"]
    assert signup_csrf
    assert signup_cookie
    assert "https://" not in login_page["body"]
    assert "https://" not in signup_page["body"]
    assert "<style>" not in signup_page["body"]


def test_signup_success_creates_isolated_password_tenant(make_event):
    response = signup(make_event, email="  Pat.User@Example.COM ", name="Pat User")
    session = cookie_value(response, COOKIE_NAME)
    cookie = _session_cookie_header(response)
    payload = read_session(SESSION_SECRET, session)
    store = get_store()
    auth = store.get_item(email_auth_pk("pat.user@example.com"), AUTH_SK)
    profile = store.get_item(tenant_pk(payload["user_id"]), "PROFILE")
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    google_profile = store.get_item(tenant_pk(TEST_USER_ID), "PROFILE")
    assert response["statusCode"] == 302
    assert response["headers"]["location"] == "/"
    assert session
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert payload["user_id"].startswith("local_")
    assert payload["email"] == "pat.user@example.com"
    assert payload["name"] == "Pat User"
    assert auth["user_id"] == payload["user_id"]
    assert auth["email"] == "pat.user@example.com"
    assert auth["password_hash"]
    assert auth["salt"]
    assert auth["scrypt_n"] == 16384
    assert auth["scrypt_r"] == 8
    assert auth["scrypt_p"] == 1
    assert PASSWORD not in str(auth)
    assert profile["auth_provider"] == "password"
    assert profile["email"] == "pat.user@example.com"
    assert board["statusCode"] == 200
    assert "Pat User" in board["body"]
    assert google_profile is None


def test_signup_rejects_duplicate_weak_mismatch_and_invalid_email(make_event):
    first = signup(make_event, email="dup@example.com")
    duplicate = signup(make_event, email="DUP@example.com")
    weak = signup(make_event, email="weak@example.com", password="short", confirm="short")
    mismatch = signup(make_event, email="mismatch@example.com", confirm="different-password")
    invalid = signup(make_event, email="not-an-email")
    too_long = signup(make_event, email="long@example.com", password="x" * 129, confirm="x" * 129)
    assert first["statusCode"] == 302
    assert duplicate["statusCode"] == 409
    assert "already exists" in duplicate["body"]
    assert cookie_value(duplicate, COOKIE_NAME) in {None, ""}
    assert weak["statusCode"] == 400
    assert "at least 10 characters" in weak["body"]
    assert mismatch["statusCode"] == 400
    assert "Passwords do not match" in mismatch["body"]
    assert invalid["statusCode"] == 400
    assert "valid email" in invalid["body"]
    assert too_long["statusCode"] == 400
    assert "at most 128 characters" in too_long["body"]
    assert get_store().get_item(email_auth_pk("weak@example.com"), AUTH_SK) is None


def test_password_signup_does_not_link_to_google_tenant_with_same_email(make_event):
    google_session = login(make_event, email=TEST_EMAIL)[1]
    password_response = signup(make_event, email=TEST_EMAIL, name="Password Twin")
    password_session = cookie_value(password_response, COOKIE_NAME)
    google_payload = read_session(SESSION_SECRET, google_session)
    password_payload = read_session(SESSION_SECRET, password_session)
    google_board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={google_session}"]), None)
    password_board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={password_session}"]), None)
    assert google_payload["user_id"] == TEST_USER_ID
    assert password_payload["user_id"].startswith("local_")
    assert password_payload["user_id"] != TEST_USER_ID
    assert "Password Twin" in password_board["body"]
    assert "Password Twin" not in google_board["body"]


def test_login_success_wrong_password_and_unknown_email(make_event):
    signup(make_event, email="login@example.com", name="Login User")
    success = password_login(make_event, email="Login@Example.com")
    session = cookie_value(success, COOKIE_NAME)
    cookie = _session_cookie_header(success)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    wrong = password_login(make_event, email="login@example.com", password="wrong-password")
    missing = password_login(make_event, email="nobody@example.com", password=PASSWORD)
    assert success["statusCode"] == 302
    assert session
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert board["statusCode"] == 200
    assert "Login User" in board["body"]
    assert wrong["statusCode"] == 401
    assert "Invalid email or password" in wrong["body"]
    assert cookie_value(wrong, COOKIE_NAME) in {None, ""}
    assert missing["statusCode"] == 401
    assert "Invalid email or password" in missing["body"]
    assert "nobody@example.com" not in missing["body"] or "Invalid email or password" in missing["body"]
    assert cookie_value(missing, COOKIE_NAME) in {None, ""}


def test_unknown_email_runs_dummy_scrypt(make_event, monkeypatch):
    calls = {"count": 0}
    original = __import__("jobs.accounts", fromlist=["dummy_verify_password"]).dummy_verify_password

    def wrapped(password):
        calls["count"] += 1
        return original(password)

    monkeypatch.setattr("jobs.accounts.dummy_verify_password", wrapped)
    missing = password_login(make_event, email="missing@example.com", password=PASSWORD)
    assert missing["statusCode"] == 401
    assert calls["count"] >= 1


def test_failed_login_lockout_and_reset_on_success(make_event):
    signup(make_event, email="lock@example.com")
    for _ in range(MAX_FAILED_LOGINS):
        failed = password_login(make_event, email="lock@example.com", password="wrong-password")
        assert failed["statusCode"] == 401
        assert "Invalid email or password" in failed["body"]
    locked = password_login(make_event, email="lock@example.com", password=PASSWORD)
    record = get_store().get_item(email_auth_pk("lock@example.com"), AUTH_SK)
    assert locked["statusCode"] == 401
    assert "Invalid email or password" in locked["body"]
    assert cookie_value(locked, COOKIE_NAME) in {None, ""}
    assert int(record["failed_attempts"]) >= MAX_FAILED_LOGINS
    assert record["locked_until"]
    record = dict(record)
    record["locked_until"] = "2000-01-01T00:00:00Z"
    get_store().put_item(record)
    unlocked = password_login(make_event, email="lock@example.com", password=PASSWORD)
    reset = get_store().get_item(email_auth_pk("lock@example.com"), AUTH_SK)
    assert unlocked["statusCode"] == 302
    assert cookie_value(unlocked, COOKIE_NAME)
    assert int(reset["failed_attempts"]) == 0
    assert reset["locked_until"] == ""
    assert LOCKOUT_SECONDS > 0


def test_csrf_required_on_login_and_signup(make_event):
    _, login_csrf, login_cookie = _preauth(make_event, "/login")
    _, signup_csrf, signup_cookie = _preauth(make_event, "/signup")
    login_missing = handler(
        make_event("POST", "/login", body=urlencode({"email": "a@example.com", "password": PASSWORD})),
        None,
    )
    login_mismatch = _post_auth(
        make_event,
        "/login",
        "wrong-csrf",
        login_cookie,
        {"email": "a@example.com", "password": PASSWORD},
    )
    signup_missing = handler(
        make_event(
            "POST",
            "/signup",
            body=urlencode({"email": "a@example.com", "password": PASSWORD, "confirm": PASSWORD}),
        ),
        None,
    )
    signup_mismatch = _post_auth(
        make_event,
        "/signup",
        signup_csrf,
        "tampered-cookie",
        {"email": "a@example.com", "password": PASSWORD, "confirm": PASSWORD, "name": "A"},
    )
    assert login_csrf
    assert login_missing["statusCode"] == 403
    assert login_mismatch["statusCode"] == 403
    assert signup_missing["statusCode"] == 403
    assert signup_mismatch["statusCode"] == 403
    assert cookie_value(login_missing, COOKIE_NAME) in {None, ""}
    assert cookie_value(signup_mismatch, COOKIE_NAME) in {None, ""}


def _create_token(make_event, session, label):
    page = handler(make_event("GET", "/tokens", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    created = handler(
        make_event(
            "POST",
            "/tokens",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "label": label}),
        ),
        None,
    )
    raw = None
    for line in created["body"].splitlines():
        if "<code>jt_" in line:
            raw = line.split("<code>", 1)[1].split("</code>", 1)[0]
            break
    return created, raw


def test_password_users_are_isolated_from_google_and_each_other(make_event):
    google_session = login(make_event, user_id="google-sub-iso", email="google-iso@example.com", name="Google Iso")[1]
    first = signup(make_event, email="one@example.com", name="Password One")
    second = signup(make_event, email="two@example.com", name="Password Two")
    session_one = cookie_value(first, COOKIE_NAME)
    session_two = cookie_value(second, COOKIE_NAME)
    _, token_one = _create_token(make_event, session_one, "one bot")
    _, token_two = _create_token(make_event, session_two, "two bot")
    _, token_google = _create_token(make_event, google_session, "google bot")
    job_one = mcp_tool(
        make_event,
        "post_job",
        {"title": "One Role", "company": "One Co", "url": "https://jobs.example.com/shared-iso"},
        token=token_one,
    )[2]
    job_two = mcp_tool(
        make_event,
        "post_job",
        {"title": "Two Role", "company": "Two Co", "url": "https://jobs.example.com/shared-iso"},
        token=token_two,
    )[2]
    job_google = mcp_tool(
        make_event,
        "post_job",
        {"title": "Google Role", "company": "Google Co", "url": "https://jobs.example.com/shared-iso"},
        token=token_google,
    )[2]
    suggested_one = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session_one}"]), None)
    accept = handler(
        make_event(
            "POST",
            f"/jobs/{job_one['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session_one}"],
            body=urlencode({"csrf": _csrf_from_html(suggested_one["body"])}),
        ),
        None,
    )
    meeting = mcp_tool(
        make_event,
        "add_meeting",
        {
            "job_id": job_one["id"],
            "start": "2099-05-01T09:00:00Z",
            "end": "2099-05-01T10:00:00Z",
            "timezone": "UTC",
            "title": "One interview",
        },
        token=token_one,
    )
    listed_one = mcp_tool(make_event, "list_jobs", token=token_one)[2]
    listed_two = mcp_tool(make_event, "list_jobs", token=token_two)[2]
    listed_google = mcp_tool(make_event, "list_jobs", token=token_google)[2]
    meetings_two = mcp_tool(make_event, "list_meetings", token=token_two)[2]
    missing = mcp_tool(make_event, "get_job", {"job_id": job_one["id"]}, token=token_two)
    board_one = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session_one}"]), None)
    suggested_two = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session_two}"]), None)
    calendar_one = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session_one}"], query={"month": "2099-05"}),
        None,
    )
    calendar_two = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session_two}"], query={"month": "2099-05"}),
        None,
    )
    tokens_one = handler(make_event("GET", "/tokens", cookies=[f"{COOKIE_NAME}={session_one}"]), None)
    tokens_two = handler(make_event("GET", "/tokens", cookies=[f"{COOKIE_NAME}={session_two}"]), None)
    cross = handler(make_event("GET", f"/jobs/{job_one['id']}", cookies=[f"{COOKIE_NAME}={session_two}"]), None)
    google_cross = handler(make_event("GET", f"/jobs/{job_one['id']}", cookies=[f"{COOKIE_NAME}={google_session}"]), None)
    ping_one = mcp_call(make_event, "ping", token=token_one)
    website_bearer = handler(make_event("GET", "/", headers={"authorization": f"Bearer {token_one}"}), None)
    assert len({job_one["id"], job_two["id"], job_google["id"]}) == 3
    assert [job["id"] for job in listed_one["jobs"]] == [job_one["id"]]
    assert [job["id"] for job in listed_two["jobs"]] == [job_two["id"]]
    assert [job["id"] for job in listed_google["jobs"]] == [job_google["id"]]
    assert meetings_two["meetings"] == []
    assert missing[1]["isError"] is True
    assert accept["statusCode"] == 302
    assert meeting[1].get("isError") is not True
    assert "One Role" in board_one["body"]
    assert "Two Role" not in board_one["body"]
    assert "Google Role" not in board_one["body"]
    assert "Two Role" in suggested_two["body"]
    assert "One Role" not in suggested_two["body"]
    assert "One interview" in calendar_one["body"]
    assert "One interview" not in calendar_two["body"]
    assert "one bot" in tokens_one["body"]
    assert "two bot" not in tokens_one["body"]
    assert "two bot" in tokens_two["body"]
    assert "one bot" not in tokens_two["body"]
    assert cross["statusCode"] == 404
    assert google_cross["statusCode"] == 404
    assert ping_one["statusCode"] == 200
    assert website_bearer["statusCode"] == 302
    assert OTHER_PASSWORD


def test_signup_password_user_helper_rejects_duplicate_email():
    signup_password_user(email="helper@example.com", password=PASSWORD, confirm=PASSWORD, name="Helper")
    try:
        signup_password_user(email="helper@example.com", password=PASSWORD, confirm=PASSWORD, name="Helper")
        raised = False
    except Exception as exc:
        raised = "already exists" in str(exc)
    assert raised is True
