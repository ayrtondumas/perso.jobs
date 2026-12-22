from __future__ import annotations

import uuid
from typing import Any

from jobs import clock
from jobs.crypto import new_token, sha256_hex
from jobs.keys import (
    PROFILE_SK,
    TOKEN_SK,
    tenant_pk,
    token_lookup_pk,
    user_token_prefix,
    user_token_sk,
)
from jobs.store import get_store

MAX_TOKEN_LABEL = 80
MAX_ACTIVE_TOKENS = 20
TOKEN_PREFIX_LEN = 10


class TokenError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def upsert_profile(*, user_id: str, email: str, name: str) -> dict[str, Any]:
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
    store.put_item(item)
    return item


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
