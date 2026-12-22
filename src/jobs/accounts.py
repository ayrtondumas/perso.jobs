from __future__ import annotations

import uuid
from typing import Any

from jobs import clock
from jobs.crypto import new_token, sha256_hex
from jobs.keys import (
    MIGRATION_PK,
    MIGRATION_SK,
    PROFILE_SK,
    TOKEN_SK,
    tenant_pk,
    token_lookup_pk,
    user_token_prefix,
    user_token_sk,
)
from jobs.secrets import owner_email
from jobs.store import get_store

MAX_TOKEN_LABEL = 80
MAX_ACTIVE_TOKENS = 20
TOKEN_PREFIX_LEN = 10
LEGACY_STATUSES = (
    "proposed",
    "accepted",
    "rejected",
    "applied",
    "waiting_confirmation",
    "waiting_hr",
    "waiting_interview",
    "waiting_decision",
    "offer",
    "declined",
    "closed",
)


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


def maybe_migrate_owner(*, user_id: str, email: str, email_verified: bool) -> bool:
    if not email_verified:
        return False
    configured = owner_email()
    if not configured or email.lower() != configured.lower():
        return False
    return migrate_legacy_data(user_id)


def migrate_legacy_data(user_id: str) -> bool:
    store = get_store()
    sentinel = store.get_item(MIGRATION_PK, MIGRATION_SK)
    if sentinel and sentinel.get("status") == "done":
        return False
    if sentinel and sentinel.get("user_id") not in (None, "", user_id):
        return False
    if not sentinel:
        claimed = store.put_if_absent(
            {
                "pk": MIGRATION_PK,
                "sk": MIGRATION_SK,
                "status": "in_progress",
                "user_id": user_id,
                "started_at": clock.isoformat(),
            }
        )
        if not claimed:
            sentinel = store.get_item(MIGRATION_PK, MIGRATION_SK)
            if sentinel and sentinel.get("status") == "done":
                return False
            if sentinel and sentinel.get("user_id") not in (None, "", user_id):
                return False
    _copy_legacy_items(user_id)
    _delete_legacy_items()
    store.put_item(
        {
            "pk": MIGRATION_PK,
            "sk": MIGRATION_SK,
            "status": "done",
            "user_id": user_id,
            "migrated_at": clock.isoformat(),
        }
    )
    return True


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


def _copy_legacy_items(user_id: str) -> None:
    store = get_store()
    dest_pk = tenant_pk(user_id)
    jobs = store.query_all("JOBS")
    job_ids: list[str] = []
    for item in jobs:
        job_id = item.get("id")
        if isinstance(job_id, str) and job_id:
            job_ids.append(job_id)
            _copy_item(item, dest_pk, f"JOBS#{item['sk']}")
    for status in LEGACY_STATUSES:
        for item in store.query_all(f"STATUS#{status}"):
            _copy_item(item, dest_pk, f"STATUS#{status}#{item['sk']}")
    for item in store.query_all("MEETINGS"):
        _copy_item(item, dest_pk, f"MEETINGS#{item['sk']}")
    for item in store.query_all("EVENTS"):
        _copy_item(item, dest_pk, f"EVENTS#{item['sk']}")
    seen: set[str] = set()
    for job_id in job_ids:
        if job_id in seen:
            continue
        seen.add(job_id)
        for item in store.query_all(f"JOB#{job_id}"):
            sk = item.get("sk") or ""
            if sk == "META":
                dest_sk = f"JOB#{job_id}"
                normalized = item.get("normalized_url")
                if isinstance(normalized, str) and normalized:
                    lock = store.get_item(f"URL#{normalized}", "LOCK")
                    if lock:
                        existing = store.get_item(dest_pk, f"URL#{normalized}")
                        if not existing or existing.get("job_id") == job_id:
                            _copy_item(lock, dest_pk, f"URL#{normalized}")
            elif sk.startswith("HIST#"):
                dest_sk = f"JOB#{job_id}#{sk}"
            elif sk.startswith("MEET#"):
                dest_sk = f"JOB#{job_id}#{sk}"
            else:
                dest_sk = f"JOB#{job_id}#{sk}"
            existing_job = store.get_item(dest_pk, f"JOB#{job_id}")
            if sk == "META" and existing_job and existing_job.get("id") not in (None, job_id):
                continue
            _copy_item(item, dest_pk, dest_sk)


def _delete_legacy_items() -> None:
    store = get_store()
    jobs = store.query_all("JOBS")
    job_ids = [item["id"] for item in jobs if item.get("id")]
    for item in jobs:
        store.delete_item(item["pk"], item["sk"])
        normalized = item.get("normalized_url")
        if isinstance(normalized, str) and normalized:
            store.delete_item(f"URL#{normalized}", "LOCK")
    for status in LEGACY_STATUSES:
        for item in store.query_all(f"STATUS#{status}"):
            store.delete_item(item["pk"], item["sk"])
    for item in store.query_all("MEETINGS"):
        store.delete_item(item["pk"], item["sk"])
    for item in store.query_all("EVENTS"):
        store.delete_item(item["pk"], item["sk"])
    for job_id in job_ids:
        meta = store.get_item(f"JOB#{job_id}", "META")
        if meta and meta.get("normalized_url"):
            store.delete_item(f"URL#{meta['normalized_url']}", "LOCK")
        for item in store.query_all(f"JOB#{job_id}"):
            store.delete_item(item["pk"], item["sk"])


def _copy_item(item: dict[str, Any], pk: str, sk: str) -> None:
    copied = dict(item)
    copied["pk"] = pk
    copied["sk"] = sk
    get_store().put_item(copied)
