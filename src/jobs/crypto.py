import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any


SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
OAUTH_TTL_SECONDS = 10 * 60
LOGIN_CSRF_TTL_SECONDS = 60 * 60
COOKIE_NAME = "jobs_session"
OAUTH_COOKIE = "jobs_oauth"
LOGIN_CSRF_COOKIE = "jobs_login_csrf"

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
PASSWORD_SALT_BYTES = 16


def secrets_equal(provided: str | None, expected: str | None) -> bool:
    if provided is None or expected is None:
        return False
    left = provided.encode("utf-8")
    right = expected.encode("utf-8")
    if len(left) != len(right):
        hmac.compare_digest(hashlib.sha256(right).digest(), hashlib.sha256(right).digest())
        return False
    return hmac.compare_digest(left, right)


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def sign_payload(secret: str, payload: dict[str, Any]) -> str:
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def read_payload(secret: str, token: str | None, now: int | None = None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    body, signature = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not secrets_equal(signature, expected):
        return None
    try:
        payload = json.loads(_b64decode(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int):
        return None
    current = int(now if now is not None else time.time())
    if current >= exp:
        return None
    return payload


def sign_session(
    secret: str,
    *,
    user_id: str,
    email: str,
    name: str,
    csrf: str,
    now: int | None = None,
) -> str:
    issued = int(now if now is not None else time.time())
    payload = {
        "exp": issued + SESSION_TTL_SECONDS,
        "csrf": csrf,
        "user_id": user_id,
        "email": email,
        "name": name,
        "n": new_token(16),
    }
    return sign_payload(secret, payload)


def read_session(secret: str, token: str | None, now: int | None = None) -> dict[str, Any] | None:
    payload = read_payload(secret, token, now=now)
    if payload is None:
        return None
    csrf = payload.get("csrf")
    user_id = payload.get("user_id")
    email = payload.get("email")
    name = payload.get("name")
    if not isinstance(csrf, str) or not csrf:
        return None
    if not isinstance(user_id, str) or not user_id:
        return None
    if not isinstance(email, str) or not email:
        return None
    if not isinstance(name, str):
        return None
    return payload


def sign_oauth_state(
    secret: str,
    *,
    state: str,
    nonce: str,
    code_verifier: str,
    now: int | None = None,
) -> str:
    issued = int(now if now is not None else time.time())
    payload = {
        "exp": issued + OAUTH_TTL_SECONDS,
        "state": state,
        "nonce": nonce,
        "code_verifier": code_verifier,
    }
    return sign_payload(secret, payload)


def read_oauth_state(secret: str, token: str | None, now: int | None = None) -> dict[str, Any] | None:
    payload = read_payload(secret, token, now=now)
    if payload is None:
        return None
    for key in ("state", "nonce", "code_verifier"):
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            return None
    return payload


def sign_login_csrf(secret: str, csrf: str, now: int | None = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = {
        "exp": issued + LOGIN_CSRF_TTL_SECONDS,
        "csrf": csrf,
        "purpose": "login",
    }
    return sign_payload(secret, payload)


def read_login_csrf(secret: str, token: str | None, now: int | None = None) -> str | None:
    payload = read_payload(secret, token, now=now)
    if payload is None:
        return None
    if payload.get("purpose") != "login":
        return None
    csrf = payload.get("csrf")
    if not isinstance(csrf, str) or not csrf:
        return None
    return csrf


def hash_password(password: str, salt: bytes | None = None) -> dict[str, Any]:
    raw_salt = salt if salt is not None else secrets.token_bytes(PASSWORD_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=raw_salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )
    return {
        "password_hash": base64.b64encode(derived).decode("ascii"),
        "salt": base64.b64encode(raw_salt).decode("ascii"),
        "scrypt_n": SCRYPT_N,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
    }


def verify_password(password: str, record: dict[str, Any]) -> bool:
    try:
        salt = base64.b64decode(str(record.get("salt") or ""), validate=True)
        expected = base64.b64decode(str(record.get("password_hash") or ""), validate=True)
        n = int(record.get("scrypt_n") or SCRYPT_N)
        r = int(record.get("scrypt_r") or SCRYPT_R)
        p = int(record.get("scrypt_p") or SCRYPT_P)
    except (TypeError, ValueError):
        dummy_verify_password(password)
        return False
    if not salt or not expected or n <= 1 or r <= 0 or p <= 0:
        dummy_verify_password(password)
        return False
    try:
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=SCRYPT_MAXMEM,
            dklen=len(expected) or SCRYPT_DKLEN,
        )
    except (ValueError, MemoryError):
        dummy_verify_password(password)
        return False
    if len(derived) != len(expected):
        hmac.compare_digest(derived, derived)
        return False
    return hmac.compare_digest(derived, expected)


_DUMMY_SALT = b"jobs-dummy-salt!"
_DUMMY_HASH: bytes | None = None


def dummy_verify_password(password: str) -> None:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hashlib.scrypt(
            b"dummy-password-for-timing",
            salt=_DUMMY_SALT,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            maxmem=SCRYPT_MAXMEM,
            dklen=SCRYPT_DKLEN,
        )
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=_DUMMY_SALT,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )
    hmac.compare_digest(derived, _DUMMY_HASH)


def cookie_header(name: str, value: str, max_age: int | None = None) -> str:
    parts = [
        f"{name}={value}",
        "Path=/",
        "Secure",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if max_age is not None:
        parts.append(f"Max-Age={max_age}")
    return "; ".join(parts)


def clear_cookie_header(name: str) -> str:
    return cookie_header(name, "", max_age=0)
