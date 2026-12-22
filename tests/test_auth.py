from urllib.parse import parse_qs, urlparse

from jobs.crypto import COOKIE_NAME, OAUTH_COOKIE, read_oauth_state
from jobs.handler import handler
from jobs.oauth import pkce_challenge
from jobs.secrets import (
    GOOGLE_CLIENT_ID_PARAM,
    GOOGLE_CLIENT_SECRET_PARAM,
    SESSION_SECRET_PARAM,
    clear_cache,
    session_secret,
)
from jobs.store import get_store
from conftest import (
    GOOGLE_MOCK,
    SESSION_SECRET,
    TEST_EMAIL,
    TEST_NAME,
    TEST_USER_ID,
    cookie_value,
    login,
)


def test_google_oauth_ssm_parameter_paths():
    assert GOOGLE_CLIENT_ID_PARAM == "/jobs/auth/google/client"
    assert GOOGLE_CLIENT_SECRET_PARAM == "/jobs/auth/google/secret"
    assert SESSION_SECRET_PARAM == "/jobs/session-secret"


def test_google_start_sets_pkce_state_and_nonce(make_event):
    start = handler(make_event("GET", "/auth/google/start"), None)
    cookie = cookie_value(start, OAUTH_COOKIE)
    stored = read_oauth_state(SESSION_SECRET, cookie)
    location = start["headers"]["location"]
    query = parse_qs(urlparse(location).query)
    set_cookie = next(item for item in start["cookies"] if item.startswith(f"{OAUTH_COOKIE}="))
    assert start["statusCode"] == 302
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["openid email profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://jobs.tonton.company/auth/google/callback"]
    assert stored
    assert query["state"] == [stored["state"]]
    assert query["nonce"] == [stored["nonce"]]
    assert query["code_challenge"] == [pkce_challenge(stored["code_verifier"])]
    assert "Secure" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=Lax" in set_cookie


def test_google_callback_rejects_bad_state_and_unverified_email(make_event):
    start = handler(make_event("GET", "/auth/google/start"), None)
    cookie = cookie_value(start, OAUTH_COOKIE)
    stored = read_oauth_state(SESSION_SECRET, cookie)
    GOOGLE_MOCK["nonce"] = stored["nonce"]
    bad_state = handler(
        make_event(
            "GET",
            "/auth/google/callback",
            cookies=[f"{OAUTH_COOKIE}={cookie}"],
            query={"code": "google-auth-code", "state": "wrong-state"},
        ),
        None,
    )
    GOOGLE_MOCK["claims_overrides"] = {"email_verified": False}
    unverified = handler(
        make_event(
            "GET",
            "/auth/google/callback",
            cookies=[f"{OAUTH_COOKIE}={cookie}"],
            query={"code": "google-auth-code", "state": stored["state"]},
        ),
        None,
    )
    cancelled = handler(
        make_event("GET", "/auth/google/callback", query={"error": "access_denied", "state": stored["state"]}),
        None,
    )
    assert bad_state["statusCode"] == 302
    assert bad_state["headers"]["location"] == "/login?error=invalid_state"
    assert cookie_value(bad_state, COOKIE_NAME) in {None, ""}
    assert unverified["headers"]["location"] == "/login?error=unverified_email"
    assert cookie_value(unverified, COOKIE_NAME) in {None, ""}
    assert cancelled["headers"]["location"] == "/login?error=cancelled"


def test_google_callback_signs_in_verified_user(make_event):
    response, session = login(make_event)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    profile = get_store().get_item(f"USER#{TEST_USER_ID}", "PROFILE")
    cookie = next(item for item in response["cookies"] if item.startswith(f"{COOKIE_NAME}="))
    assert response["statusCode"] == 302
    assert response["headers"]["location"] == "/"
    assert session
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert board["statusCode"] == 200
    assert TEST_NAME in board["body"]
    assert "MCP Tokens" in board["body"]
    assert "Sign out" in board["body"]
    assert profile["email"] == TEST_EMAIL
    assert profile["user_id"] == TEST_USER_ID


def test_session_secret_reads_session_secret_parameter(make_event, runtime):
    clear_cache()
    start = handler(make_event("GET", "/auth/google/start"), None)
    cookie = cookie_value(start, OAUTH_COOKIE)
    stored = read_oauth_state(SESSION_SECRET, cookie)
    assert session_secret() == SESSION_SECRET
    assert start["statusCode"] == 302
    assert stored
    assert stored["state"]

    runtime.pop(SESSION_SECRET_PARAM)
    clear_cache()
    missing = handler(make_event("GET", "/auth/google/start"), None)
    assert missing["statusCode"] == 302
    assert missing["headers"]["location"] == "/login?error=signin_failed"
