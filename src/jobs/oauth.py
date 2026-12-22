from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from jobs.crypto import new_token, secrets_equal
from jobs.http import headers_of
from jobs.secrets import google_client_id, google_client_secret

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")

_jwks_cache: dict[str, Any] | None = None


class OAuthError(Exception):
    def __init__(self, message: str, code: str = "signin_failed") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def clear_jwks_cache() -> None:
    global _jwks_cache
    _jwks_cache = None


def public_base_url(event: dict[str, Any]) -> str:
    headers = headers_of(event)
    host = headers.get("x-forwarded-host") or headers.get("host") or "jobs.tonton.company"
    host = host.split(",")[0].strip()
    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if proto not in {"http", "https"}:
        proto = "http" if host.startswith("127.0.0.1") or host.startswith("localhost") else "https"
    return f"{proto}://{host}"


def redirect_uri(event: dict[str, Any]) -> str:
    return f"{public_base_url(event)}/auth/google/callback"


def pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def new_pkce_verifier() -> str:
    return new_token(32)


def authorization_url(*, event: dict[str, Any], state: str, nonce: str, code_verifier: str) -> str:
    params = {
        "client_id": google_client_id(),
        "redirect_uri": redirect_uri(event),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": pkce_challenge(code_verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_code(*, event: dict[str, Any], code: str, code_verifier: str) -> dict[str, Any]:
    body = urlencode(
        {
            "code": code,
            "client_id": google_client_id(),
            "client_secret": google_client_secret(),
            "redirect_uri": redirect_uri(event),
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        }
    ).encode("ascii")
    payload = _http_json(
        GOOGLE_TOKEN_URL,
        data=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    if not isinstance(payload, dict) or not payload.get("id_token"):
        raise OAuthError("Google did not return an ID token")
    return payload


def identity_from_tokens(tokens: dict[str, Any], nonce: str) -> dict[str, Any]:
    claims = verify_id_token(str(tokens["id_token"]), nonce=nonce)
    email = claims.get("email")
    verified = claims.get("email_verified")
    name = claims.get("name") or ""
    sub = claims.get("sub")
    access_token = tokens.get("access_token")
    if (not email or verified is None or not sub) and access_token:
        info = fetch_userinfo(str(access_token))
        email = email or info.get("email")
        if verified is None:
            verified = info.get("email_verified")
        name = name or info.get("name") or ""
        sub = sub or info.get("sub")
    if not isinstance(sub, str) or not sub:
        raise OAuthError("Google account is missing a subject identifier")
    if not isinstance(email, str) or not email:
        raise OAuthError("Google account is missing an email address")
    if not _email_verified(verified):
        raise OAuthError("Google email is not verified", code="unverified_email")
    if not isinstance(name, str):
        name = ""
    return {"user_id": sub, "email": email, "name": name}


def fetch_userinfo(access_token: str) -> dict[str, Any]:
    payload = _http_json(
        GOOGLE_USERINFO_URL,
        headers={"authorization": f"Bearer {access_token}"},
    )
    if not isinstance(payload, dict):
        raise OAuthError("Google userinfo response was invalid")
    return payload


def verify_id_token(id_token: str, *, nonce: str, now: int | None = None) -> dict[str, Any]:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise OAuthError("ID token is malformed")
    header = _json_b64(parts[0])
    claims = _json_b64(parts[1])
    if header.get("alg") != "RS256":
        raise OAuthError("ID token algorithm is not supported")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise OAuthError("ID token is missing a key id")
    jwk = _jwk_for(kid)
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    signature = _b64decode(parts[2])
    if not _rsa_sha256_verify(signing_input, signature, jwk):
        raise OAuthError("ID token signature is invalid")
    issuer = claims.get("iss")
    if issuer not in GOOGLE_ISSUERS:
        raise OAuthError("ID token issuer is invalid")
    audience = claims.get("aud")
    client_id = google_client_id()
    if isinstance(audience, list):
        if client_id not in audience:
            raise OAuthError("ID token audience is invalid")
    elif audience != client_id:
        raise OAuthError("ID token audience is invalid")
    current = int(now if now is not None else time.time())
    exp = claims.get("exp")
    if not isinstance(exp, int) or current >= exp:
        raise OAuthError("ID token has expired")
    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not secrets_equal(token_nonce, nonce):
        raise OAuthError("ID token nonce is invalid")
    return claims


def _email_verified(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, str) and value.strip().lower() == "true":
        return True
    return False


def _jwk_for(kid: str) -> dict[str, Any]:
    keys = _jwks().get("keys") or []
    for key in keys:
        if isinstance(key, dict) and key.get("kid") == kid:
            return key
    clear_jwks_cache()
    keys = _jwks().get("keys") or []
    for key in keys:
        if isinstance(key, dict) and key.get("kid") == kid:
            return key
    raise OAuthError("Google signing key was not found")


def _jwks() -> dict[str, Any]:
    global _jwks_cache
    if _jwks_cache is None:
        payload = _http_json(GOOGLE_JWKS_URL)
        if not isinstance(payload, dict):
            raise OAuthError("Google JWKS response was invalid")
        _jwks_cache = payload
    return _jwks_cache


def _rsa_sha256_verify(message: bytes, signature: bytes, jwk: dict[str, Any]) -> bool:
    try:
        n = int.from_bytes(_b64decode(str(jwk["n"])), "big")
        e = int.from_bytes(_b64decode(str(jwk["e"])), "big")
    except (KeyError, ValueError):
        return False
    if n <= 0 or e <= 0:
        return False
    size = (n.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    decrypted = pow(int.from_bytes(signature, "big"), e, n).to_bytes(size, "big")
    digest = hashlib.sha256(message).digest()
    expected_tail = SHA256_DIGESTINFO + digest
    if len(decrypted) < len(expected_tail) + 11:
        return False
    if decrypted[0] != 0x00 or decrypted[1] != 0x01:
        return False
    padding = decrypted[2 : len(decrypted) - len(expected_tail) - 1]
    separator = decrypted[len(decrypted) - len(expected_tail) - 1]
    if separator != 0x00 or not padding or any(byte != 0xFF for byte in padding):
        return False
    return decrypted[-len(expected_tail) :] == expected_tail


def _http_json(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    request = Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=8) as response:
            raw = response.read()
    except HTTPError as exc:
        raise OAuthError("Google authentication request failed") from exc
    except URLError as exc:
        raise OAuthError("Google authentication request failed") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OAuthError("Google authentication response was invalid") from exc


def _json_b64(value: str) -> dict[str, Any]:
    try:
        payload = json.loads(_b64decode(value))
    except (ValueError, json.JSONDecodeError) as exc:
        raise OAuthError("ID token is malformed") from exc
    if not isinstance(payload, dict):
        raise OAuthError("ID token is malformed")
    return payload


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)
