import base64
import json
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

from jobs.crypto import COOKIE_NAME, OAUTH_COOKIE, read_oauth_state, sha256_hex
from jobs.handler import handler
from jobs.keys import TOKEN_SK, tenant_pk, token_lookup_pk, user_token_sk
from jobs.oauth import clear_jwks_cache
from jobs.secrets import (
    GOOGLE_CLIENT_ID_PARAM,
    GOOGLE_CLIENT_SECRET_PARAM,
    OWNER_EMAIL_PARAM,
    SESSION_SECRET_PARAM,
    USER_SECRET_PARAM,
    SecretNotFound,
    clear_cache,
)
from jobs.store import get_store, reset_store
from jobs.tenant import reset_user_id, set_user_id

SESSION_SECRET = "session-test-secret-value-32bytes"
USER_SECRET = "user-test-secret-value-32bytes"
GOOGLE_CLIENT_ID = "google-client-id.apps.example"
GOOGLE_CLIENT_SECRET = "google-client-secret-value"
OWNER_EMAIL = "owner@example.com"
TEST_USER_ID = "google-sub-user-1"
TEST_EMAIL = "user@example.com"
TEST_NAME = "Test User"
MCP_TOKEN = "jt_test-user-mcp-token-32bytes-ok"
OPS_TOKEN = MCP_TOKEN
LEGACY_OPS_TOKEN = "ops-test-token-value-32bytes-ok"
KID = "test-google-key"
DEFAULT_TOKEN_ID = "tokenidtestuser0001"

_KEY_DIR = Path("/tmp/jobs-oauth-test-key")
_PRIVATE_KEY = _KEY_DIR / "test.key"
GOOGLE_MOCK = {"nonce": None, "claims_overrides": {}, "token_error": False}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _ensure_rsa_key() -> None:
    _KEY_DIR.mkdir(parents=True, exist_ok=True)
    if not _PRIVATE_KEY.exists():
        subprocess.run(
            ["openssl", "genrsa", "-out", str(_PRIVATE_KEY), "2048"],
            check=True,
            capture_output=True,
        )


def _modulus_and_exponent() -> tuple[str, str]:
    _ensure_rsa_key()
    text = subprocess.run(
        ["openssl", "rsa", "-in", str(_PRIVATE_KEY), "-noout", "-modulus"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    modulus_hex = text.split("=", 1)[1]
    if modulus_hex.startswith("00"):
        modulus_hex = modulus_hex[2:]
    n = _b64url(bytes.fromhex(modulus_hex))
    e = _b64url((65537).to_bytes(3, "big"))
    return n, e


def sign_id_token(claims: dict) -> str:
    _ensure_rsa_key()
    header = {"alg": "RS256", "kid": KID, "typ": "JWT"}
    signing_input = (
        f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
        f"{_b64url(json.dumps(claims, separators=(',', ':')).encode())}"
    )
    signature = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(_PRIVATE_KEY)],
        input=signing_input.encode("ascii"),
        check=True,
        capture_output=True,
    ).stdout
    return f"{signing_input}.{_b64url(signature)}"


def google_id_claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": GOOGLE_CLIENT_ID,
        "sub": TEST_USER_ID,
        "email": TEST_EMAIL,
        "email_verified": True,
        "name": TEST_NAME,
        "nonce": "placeholder",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return claims


def seed_mcp_token(user_id: str, raw_token: str, token_id: str, label: str = "test token") -> None:
    token_hash = sha256_hex(raw_token)
    now = "2026-01-01T00:00:00Z"
    prefix = raw_token[:10]
    store = get_store()
    store.put_item(
        {
            "pk": token_lookup_pk(token_hash),
            "sk": TOKEN_SK,
            "user_id": user_id,
            "token_id": token_id,
            "label": label,
            "prefix": prefix,
            "created_at": now,
            "revoked_at": "",
        }
    )
    store.put_item(
        {
            "pk": tenant_pk(user_id),
            "sk": user_token_sk(token_id),
            "user_id": user_id,
            "token_id": token_id,
            "token_hash": token_hash,
            "label": label,
            "prefix": prefix,
            "created_at": now,
            "revoked_at": "",
        }
    )


def install_google_mock(monkeypatch):
    n, e = _modulus_and_exponent()

    def fake_http(url, data=None, headers=None):
        if url.endswith("/certs"):
            return {"keys": [{"kid": KID, "kty": "RSA", "alg": "RS256", "n": n, "e": e}]}
        if url.endswith("/token"):
            if GOOGLE_MOCK["token_error"]:
                from jobs.oauth import OAuthError

                raise OAuthError("Google authentication request failed")
            claims = google_id_claims(nonce=GOOGLE_MOCK["nonce"], **GOOGLE_MOCK["claims_overrides"])
            return {
                "access_token": "google-access-token",
                "id_token": sign_id_token(claims),
                "token_type": "Bearer",
            }
        if "userinfo" in url:
            claims = google_id_claims(nonce=GOOGLE_MOCK["nonce"], **GOOGLE_MOCK["claims_overrides"])
            return {
                "sub": claims["sub"],
                "email": claims["email"],
                "email_verified": claims["email_verified"],
                "name": claims.get("name") or "",
            }
        raise AssertionError(f"unexpected google url {url}")

    monkeypatch.setattr("jobs.oauth._http_json", fake_http)


@pytest.fixture(scope="session", autouse=True)
def rsa_key():
    _ensure_rsa_key()
    yield


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    reset_store()
    clear_cache()
    clear_jwks_cache()
    GOOGLE_MOCK["nonce"] = None
    GOOGLE_MOCK["claims_overrides"] = {}
    GOOGLE_MOCK["token_error"] = False
    secrets = {
        SESSION_SECRET_PARAM: SESSION_SECRET,
        USER_SECRET_PARAM: USER_SECRET,
        GOOGLE_CLIENT_ID_PARAM: GOOGLE_CLIENT_ID,
        GOOGLE_CLIENT_SECRET_PARAM: GOOGLE_CLIENT_SECRET,
        OWNER_EMAIL_PARAM: OWNER_EMAIL,
    }

    def fetch(name):
        if name not in secrets:
            raise SecretNotFound(name)
        return secrets[name]

    monkeypatch.setattr("jobs.secrets._fetch", fetch)
    install_google_mock(monkeypatch)
    seed_mcp_token(TEST_USER_ID, MCP_TOKEN, DEFAULT_TOKEN_ID)
    tenant = set_user_id(TEST_USER_ID)
    yield secrets
    reset_user_id(tenant)
    clear_cache()
    clear_jwks_cache()
    reset_store()


@pytest.fixture
def make_event():
    def _make(method, path, *, headers=None, cookies=None, body=None, query=None):
        merged = {"host": "jobs.tonton.company", "x-forwarded-proto": "https"}
        merged.update({str(key).lower(): value for key, value in (headers or {}).items()})
        event = {
            "requestContext": {"http": {"method": method, "path": path}},
            "rawPath": path,
            "headers": merged,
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


def login(make_event, *, user_id=TEST_USER_ID, email=TEST_EMAIL, name=TEST_NAME, email_verified=True):
    GOOGLE_MOCK["claims_overrides"] = {
        "sub": user_id,
        "email": email,
        "name": name,
        "email_verified": email_verified,
    }
    start = handler(make_event("GET", "/auth/google/start"), None)
    oauth_cookie = cookie_value(start, OAUTH_COOKIE)
    stored = read_oauth_state(SESSION_SECRET, oauth_cookie)
    GOOGLE_MOCK["nonce"] = stored["nonce"]
    location = start["headers"]["location"]
    query = parse_qs(urlparse(location).query)
    callback = handler(
        make_event(
            "GET",
            "/auth/google/callback",
            cookies=[f"{OAUTH_COOKIE}={oauth_cookie}"],
            query={"code": "google-auth-code", "state": query["state"][0]},
        ),
        None,
    )
    session = cookie_value(callback, COOKIE_NAME)
    GOOGLE_MOCK["claims_overrides"] = {}
    return callback, session


def mcp_call(make_event, method, params=None, token=MCP_TOKEN, rpc_id=1):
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


def mcp_tool(make_event, name, arguments=None, token=MCP_TOKEN):
    response = mcp_call(make_event, "tools/call", {"name": name, "arguments": arguments or {}}, token=token)
    payload = json.loads(response["body"])
    result = payload["result"]
    text = result["content"][0]["text"]
    parsed = None
    if not result.get("isError"):
        parsed = json.loads(text)
    return response, result, parsed, text
