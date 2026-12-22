from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from jobs import clock
from jobs.crypto import dummy_verify_password, hash_password, new_token, sha256_hex, verify_password
from jobs.keys import (
    AUTH_SK,
    PROFILE_SK,
    TOKEN_SK,
    email_auth_pk,
    tenant_pk,
    token_lookup_pk,
    user_token_prefix,
    user_token_sk,
)
from jobs.store import ConflictError, get_store

MAX_TOKEN_LABEL = 80
MAX_ACTIVE_TOKENS = 20
TOKEN_PREFIX_LEN = 10
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128
EMAIL_MAX_LENGTH = 254
NAME_MAX_LENGTH = 80
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60
GENERIC_LOGIN_ERROR = "Invalid email or password"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class TokenError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class AuthError(Exception):
    def __init__(
        self,
        message: str,
        status: int = 400,
        field_errors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.field_errors = field_errors or {}


def upsert_profile(*, user_id: str, email: str, name: str, auth_provider: str | None = None) -> dict[str, Any]:
    store = get_store()
    now = clock.isoformat()
    existing = store.get_item(tenant_pk(user_id), PROFILE_SK) or {}
    item = {
        "pk": tenant_pk(user_id),
        "sk": PROFILE_SK,
        "user_id": user_id,
        "email": email,
        "name": name,
        "created_at": existing.get("created_at") or now,
        "updated_at": now,
    }
    provider = auth_provider or existing.get("auth_provider")
    if provider:
        item["auth_provider"] = provider
    store.put_item(item)
    return item


def normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def signup_password_user(*, email: str, password: str, confirm: str, name: str = "") -> dict[str, Any]:
    normalized = normalize_email(email)
    display_name = (name or "").strip()
    field_errors: dict[str, str] = {}
    email_error = _email_error(normalized)
    if email_error:
        field_errors["email"] = email_error
    if display_name and len(display_name) > NAME_MAX_LENGTH:
        field_errors["name"] = f"Name must be at most {NAME_MAX_LENGTH} characters"
    password_error = _password_error(password)
    if password_error:
        field_errors["password"] = password_error
    if password != confirm:
        field_errors["confirm"] = "Passwords do not match"
    elif not confirm:
        field_errors["confirm"] = "Confirm your password"
    if field_errors:
        raise AuthError("Please fix the highlighted fields.", field_errors=field_errors)
    if not display_name:
        display_name = normalized.split("@", 1)[0]
    user_id = f"local_{uuid.uuid4()}"
    now = clock.isoformat()
    hashed = hash_password(password)
    auth_item = {
        "pk": email_auth_pk(normalized),
        "sk": AUTH_SK,
        "user_id": user_id,
        "email": normalized,
        "password_hash": hashed["password_hash"],
        "salt": hashed["salt"],
        "scrypt_n": hashed["scrypt_n"],
        "scrypt_r": hashed["scrypt_r"],
        "scrypt_p": hashed["scrypt_p"],
        "created_at": now,
        "failed_attempts": 0,
        "locked_until": "",
    }
    profile = {
        "pk": tenant_pk(user_id),
        "sk": PROFILE_SK,
        "user_id": user_id,
        "email": normalized,
        "name": display_name,
        "auth_provider": "password",
        "created_at": now,
        "updated_at": now,
    }
    try:
        get_store().transact_write(
            [
                {"put": auth_item, "if_absent": True},
                {"put": profile, "if_absent": True},
            ]
        )
    except ConflictError as exc:
        raise AuthError(
            "An account with this email already exists.",
            status=409,
            field_errors={"email": "An account with this email already exists."},
        ) from exc
    return {"user_id": user_id, "email": normalized, "name": display_name}


def login_password_user(*, email: str, password: str) -> dict[str, Any]:
    normalized = normalize_email(email)
    secret = password if isinstance(password, str) else ""
    if len(secret) > PASSWORD_MAX_LENGTH:
        dummy_verify_password("x" * PASSWORD_MIN_LENGTH)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    if not normalized or not secret:
        dummy_verify_password(secret or "x" * PASSWORD_MIN_LENGTH)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    store = get_store()
    record = store.get_item(email_auth_pk(normalized), AUTH_SK)
    if not record:
        dummy_verify_password(secret)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    locked_until = _parse_iso(str(record.get("locked_until") or ""))
    now = clock.utcnow()
    if locked_until and now < locked_until:
        verify_password(secret, record)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    if locked_until and now >= locked_until:
        record = dict(record)
        record["failed_attempts"] = 0
        record["locked_until"] = ""
    if not verify_password(secret, record):
        _record_failed_login(record)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    user_id = record.get("user_id")
    if not isinstance(user_id, str) or not user_id.startswith("local_"):
        dummy_verify_password(secret)
        raise AuthError(GENERIC_LOGIN_ERROR, status=401)
    record = dict(record)
    record["failed_attempts"] = 0
    record["locked_until"] = ""
    store.put_item(record)
    profile = store.get_item(tenant_pk(user_id), PROFILE_SK) or {}
    return {
        "user_id": user_id,
        "email": str(profile.get("email") or record.get("email") or normalized),
        "name": str(profile.get("name") or normalized.split("@", 1)[0]),
    }


def _email_error(email: str) -> str:
    if not email:
        return "Email is required"
    if len(email) > EMAIL_MAX_LENGTH:
        return "Email is too long"
    if not EMAIL_RE.match(email):
        return "Enter a valid email address"
    return ""


def _password_error(password: str) -> str:
    if not password:
        return "Password is required"
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters"
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Password must be at most {PASSWORD_MAX_LENGTH} characters"
    return ""


def _record_failed_login(record: dict[str, Any]) -> None:
    updated = dict(record)
    attempts = int(updated.get("failed_attempts") or 0) + 1
    updated["failed_attempts"] = attempts
    if attempts >= MAX_FAILED_LOGINS:
        locked = clock.utcnow() + timedelta(seconds=LOCKOUT_SECONDS)
        updated["locked_until"] = clock.isoformat(locked)
    get_store().put_item(updated)


def _parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def create_mcp_token(user_id: str, label: str) -> dict[str, Any]:
    text = (label or "").strip()
    if not text:
        raise TokenError("label is required")
    if len(text) > MAX_TOKEN_LABEL:
        raise TokenError("label is too long")
    active = [item for item in list_mcp_tokens(user_id) if not item.get("revoked_at")]
    if len(active) >= MAX_ACTIVE_TOKENS:
        raise TokenError("too many active tokens")
    raw = f"jt_{new_token(32)}"
    token_id = uuid.uuid4().hex
    token_hash = sha256_hex(raw)
    now = clock.isoformat()
    prefix = raw[:TOKEN_PREFIX_LEN]
    lookup = {
        "pk": token_lookup_pk(token_hash),
        "sk": TOKEN_SK,
        "user_id": user_id,
        "token_id": token_id,
        "label": text,
        "prefix": prefix,
        "created_at": now,
        "revoked_at": "",
    }
    listing = {
        "pk": tenant_pk(user_id),
        "sk": user_token_sk(token_id),
        "user_id": user_id,
        "token_id": token_id,
        "token_hash": token_hash,
        "label": text,
        "prefix": prefix,
        "created_at": now,
        "revoked_at": "",
    }
    get_store().transact_write([{"put": lookup, "if_absent": True}, {"put": listing, "if_absent": True}])
    result = _public_token(listing)
    result["token"] = raw
    return result


def list_mcp_tokens(user_id: str) -> list[dict[str, Any]]:
    items = get_store().query_all(tenant_pk(user_id), sk_begins=user_token_prefix())
    tokens = [_public_token(item) for item in items]
    tokens.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return tokens


def revoke_mcp_token(user_id: str, token_id: str) -> dict[str, Any]:
    store = get_store()
    item = store.get_item(tenant_pk(user_id), user_token_sk(token_id))
    if not item:
        raise TokenError("token not found", 404)
    now = clock.isoformat()
    if not item.get("revoked_at"):
        item = dict(item)
        item["revoked_at"] = now
        store.put_item(item)
        token_hash = item.get("token_hash")
        if token_hash:
            lookup = store.get_item(token_lookup_pk(str(token_hash)), TOKEN_SK)
            if lookup:
                lookup = dict(lookup)
                lookup["revoked_at"] = now
                store.put_item(lookup)
    return _public_token(item)


def resolve_mcp_user(raw_token: str | None) -> str | None:
    if not raw_token:
        return None
    lookup = get_store().get_item(token_lookup_pk(sha256_hex(raw_token)), TOKEN_SK)
    if not lookup:
        return None
    if lookup.get("revoked_at"):
        return None
    user_id = lookup.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        return None
    return user_id


def _public_token(item: dict[str, Any]) -> dict[str, Any]:
    revoked_at = item.get("revoked_at") or ""
    return {
        "token_id": item.get("token_id", ""),
        "label": item.get("label", ""),
        "prefix": item.get("prefix", ""),
        "created_at": item.get("created_at", ""),
        "revoked_at": revoked_at,
        "status": "revoked" if revoked_at else "active",
    }
