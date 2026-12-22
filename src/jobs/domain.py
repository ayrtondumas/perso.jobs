from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from jobs import clock
from jobs.http import decode_cursor, encode_cursor
from jobs.keys import (
    event_sk,
    events_prefix,
    history_prefix,
    history_sk,
    job_sk,
    jobs_index_prefix,
    jobs_index_sk,
    meeting_prefix,
    meeting_sk,
    meetings_index_prefix,
    meetings_index_sk,
    status_index_prefix,
    status_index_sk,
    tenant_pk,
    url_sk,
)
from jobs.store import ConflictError, get_store
from jobs.urls import InvalidURL, is_http_url, normalize_url

STATUSES = (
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
WAITING_STATUSES = {
    "waiting_confirmation",
    "waiting_hr",
    "waiting_interview",
    "waiting_decision",
}
OPS_SETTABLE_STATUSES = set(STATUSES) - {"proposed", "accepted", "rejected"}
OPS_MOVABLE_FROM = set(STATUSES) - {"proposed", "rejected"}
ALREADY_APPLIED_NOTE = "Logged an already-submitted application"
PROMOTE_FROM_PROPOSED = {"proposed"}
BOARD_COLUMNS = (
    "proposed",
    "accepted",
    "applied",
    "waiting_confirmation",
    "waiting_hr",
    "waiting_interview",
    "waiting_decision",
    "offer",
    "declined",
    "closed",
)
CALENDAR_HISTORY_ACTIONS = {
    "created",
    "accepted",
    "rejected",
    "status_updated",
}
CALENDAR_HIDDEN_JOB_STATUSES = {"proposed", "rejected"}
CALENDAR_HIDDEN_EVENT_TYPES = {"proposed", "rejected", "required_fields_updated"}
MAX_TEXT = 4000
MAX_SHORT = 500
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
TRANSACT_WRITE_LIMIT = 100
MAX_REQUIRED_FIELDS = 40
MAX_FIELD_OPTIONS = 40
FIELD_TYPES = ("text", "textarea", "number", "url", "select", "checkbox")
FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
TRUTHY_VALUES = {"1", "true", "yes", "on", "checked"}
STATUS_LABELS = {
    "proposed": "Suggested",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "applied": "Applied",
    "waiting_confirmation": "Waiting confirmation",
    "waiting_hr": "Waiting HR",
    "waiting_interview": "Waiting interview",
    "waiting_decision": "Waiting decision",
    "offer": "Offer",
    "declined": "Declined",
    "closed": "Closed",
}


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status.replace("_", " "))


class AppError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class FieldValidationError(AppError):
    def __init__(
        self,
        message: str,
        *,
        values: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message, 400)
        self.values = values or {}
        self.errors = errors or {}


def _require_text(value: Any, field: str, *, required: bool = True, limit: int = MAX_SHORT) -> str:
    if value is None:
        if required:
            raise AppError(f"{field} is required")
        return ""
    if not isinstance(value, str):
        raise AppError(f"{field} must be a string")
    text = value.strip()
    if required and not text:
        raise AppError(f"{field} is required")
    if len(text) > limit:
        raise AppError(f"{field} is too long")
    return text


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in TRUTHY_VALUES
    return False


def _job_required_fields(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("required_fields") or []
    if not isinstance(raw, list):
        return []
    fields: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not isinstance(key, str) or not key:
            continue
        field_type = entry.get("type") if entry.get("type") in FIELD_TYPES else "text"
        required = entry.get("required")
        field: dict[str, Any] = {
            "key": key,
            "label": entry.get("label") or key,
            "type": field_type,
            "required": True if required is None else bool(required),
        }
        if "prefill" in entry and entry.get("prefill") not in (None, ""):
            field["prefill"] = entry.get("prefill")
        if entry.get("placeholder"):
            field["placeholder"] = entry.get("placeholder")
        if entry.get("help_text"):
            field["help_text"] = entry.get("help_text")
        if field_type == "select":
            field["options"] = [str(option) for option in (entry.get("options") or [])]
        fields.append(field)
    return fields


def _job_application_fields(item: dict[str, Any]) -> dict[str, Any]:
    raw = item.get("application_fields") or {}
    if not isinstance(raw, dict):
        return {}
    return dict(raw)


def _empty_prefill(value: Any) -> bool:
    return value is None or value == ""


def _aliased_prefill(item: dict[str, Any]) -> Any:
    if "prefill" in item and not _empty_prefill(item.get("prefill")):
        return item.get("prefill")
    for alias in ("default", "value"):
        if alias in item and not _empty_prefill(item.get(alias)):
            return item.get(alias)
    return None


def _parse_prefill(value: Any, field_type: str, options: list[str], key: str) -> Any:
    if value is None or value == "":
        return None
    if field_type == "checkbox":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in TRUTHY_VALUES:
                return True
            if lowered in {"0", "false", "no", "off", ""}:
                return False
        raise AppError(f"prefill for {key} must be a boolean or boolean string")
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise AppError(f"prefill for {key} must be a string")
    text = str(value).strip()
    limit = MAX_TEXT if field_type == "textarea" else MAX_SHORT
    if len(text) > limit:
        raise AppError(f"prefill for {key} is too long")
    if field_type == "number" and text:
        try:
            float(text)
        except ValueError as exc:
            raise AppError(f"prefill for {key} must be a number") from exc
    if field_type == "url" and text and not is_http_url(text):
        raise AppError(f"prefill for {key} must be an http or https URL")
    if field_type == "select" and text and text not in options:
        raise AppError(f"prefill for {key} must be one of the allowed options")
    return text


def parse_required_fields(value: Any) -> list[dict[str, Any]]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise AppError("required_fields must be a list")
    if len(value) > MAX_REQUIRED_FIELDS:
        raise AppError("too many required_fields")
    seen: set[str] = set()
    fields: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise AppError("required_fields items must be objects")
        key = item.get("key")
        if not isinstance(key, str) or not FIELD_KEY_RE.match(key):
            raise AppError("required_fields key must be a lowercase identifier")
        if key in seen:
            raise AppError("required_fields keys must be unique")
        seen.add(key)
        label = _require_text(item.get("label"), "label")
        field_type = item.get("type") or "text"
        if not isinstance(field_type, str) or field_type not in FIELD_TYPES:
            raise AppError("required_fields type is invalid")
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise AppError("required_fields required must be a boolean")
        placeholder = _require_text(item.get("placeholder"), "placeholder", required=False)
        help_text = _require_text(item.get("help_text"), "help_text", required=False, limit=MAX_TEXT)
        options: list[str] = []
        raw_options = item.get("options")
        if field_type == "select":
            if not isinstance(raw_options, list) or not raw_options:
                raise AppError("select fields require options")
            if len(raw_options) > MAX_FIELD_OPTIONS:
                raise AppError("too many select options")
            seen_options: set[str] = set()
            for option in raw_options:
                text = _require_text(option, "option")
                if text in seen_options:
                    raise AppError("select options must be unique")
                seen_options.add(text)
                options.append(text)
        elif raw_options not in (None, []):
            raise AppError("options are only valid for select fields")
        field: dict[str, Any] = {
            "key": key,
            "label": label,
            "type": field_type,
            "required": required,
        }
        prefill = _parse_prefill(_aliased_prefill(item), field_type, options, key)
        if prefill is not None:
            field["prefill"] = prefill
        if placeholder:
            field["placeholder"] = placeholder
        if help_text:
            field["help_text"] = help_text
        if field_type == "select":
            field["options"] = options
        fields.append(field)
    return fields


def normalize_application_fields(
    job: dict[str, Any],
    submitted: Any,
    *,
    enforce_required: bool,
) -> dict[str, Any]:
    if submitted in (None, ""):
        submitted = {}
    if not isinstance(submitted, dict):
        raise AppError("application_fields must be an object")
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for field in _job_required_fields(job):
        key = field["key"]
        label = field["label"]
        field_type = field["type"]
        required = bool(field.get("required", True))
        raw = submitted.get(key)
        if field_type == "checkbox":
            checked = _as_bool(raw)
            values[key] = checked
            if enforce_required and required and not checked:
                errors[key] = f"{label} is required"
            continue
        if raw is None:
            text = ""
        elif isinstance(raw, bool):
            text = "true" if raw else ""
        elif isinstance(raw, (int, float)):
            text = str(raw)
        elif isinstance(raw, str):
            text = raw.strip()
        else:
            errors[key] = f"{label} must be a string"
            values[key] = ""
            continue
        limit = MAX_TEXT if field_type == "textarea" else MAX_SHORT
        if len(text) > limit:
            errors[key] = f"{label} is too long"
        if field_type == "number" and text:
            try:
                float(text)
            except ValueError:
                errors[key] = f"{label} must be a number"
        if field_type == "url" and text and not is_http_url(text):
            errors[key] = f"{label} must be an http or https URL"
        if field_type == "select" and text and text not in (field.get("options") or []):
            errors[key] = f"{label} must be one of the allowed options"
        if enforce_required and required and not text:
            errors[key] = f"{label} is required"
        values[key] = text
    if errors:
        missing = ", ".join(errors[key] for key in errors)
        raise FieldValidationError(
            f"Please correct the application fields: {missing}",
            values=values,
            errors=errors,
        )
    return values


def filled_application_field_keys(values: dict[str, Any]) -> list[str]:
    keys = []
    for key, value in values.items():
        if value in ("", None, False):
            continue
        keys.append(key)
    return keys


def _pk() -> str:
    return tenant_pk()


def _public_job(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "title": item.get("title", ""),
        "company": item.get("company", ""),
        "url": item.get("url", ""),
        "location": item.get("location", ""),
        "salary": item.get("salary", ""),
        "summary": item.get("summary", ""),
        "source": item.get("source", ""),
        "status": item.get("status", ""),
        "waiting_on": item.get("waiting_on", ""),
        "rejection_reason": item.get("rejection_reason", "") or "",
        "created_at": item.get("created_at", ""),
        "updated_at": item.get("updated_at", ""),
        "required_fields": _job_required_fields(item),
        "application_fields": _job_application_fields(item),
    }


def _public_meeting(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "job_id": item["job_id"],
        "title": item.get("title", ""),
        "start": item.get("start", ""),
        "end": item.get("end", ""),
        "timezone": item.get("timezone", ""),
        "link": item.get("link", ""),
        "participants": list(item.get("participants") or []),
        "note": item.get("note", ""),
        "cancelled": bool(item.get("cancelled")),
        "created_at": item.get("created_at", ""),
        "updated_at": item.get("updated_at", ""),
    }


def _public_history(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "at": item.get("at", ""),
        "actor": item.get("actor", ""),
        "action": item.get("action", ""),
        "detail": item.get("detail") or {},
    }


def _index_item(job: dict[str, Any], sk: str) -> dict[str, Any]:
    return {
        "pk": _pk(),
        "sk": sk,
        "id": job["id"],
        "title": job["title"],
        "company": job["company"],
        "url": job["url"],
        "location": job.get("location", ""),
        "salary": job.get("salary", ""),
        "summary": job.get("summary", ""),
        "source": job.get("source", ""),
        "status": job["status"],
        "waiting_on": job.get("waiting_on", ""),
        "rejection_reason": job.get("rejection_reason", "") or "",
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "required_fields": _job_required_fields(job),
        "application_fields": _job_application_fields(job),
    }


def _history_item(job_id: str, at: str, actor: str, action: str, detail: dict[str, Any]) -> dict[str, Any]:
    entry_id = uuid.uuid4().hex
    return {
        "pk": _pk(),
        "sk": history_sk(job_id, at, entry_id),
        "id": entry_id,
        "at": at,
        "actor": actor,
        "action": action,
        "detail": detail,
    }


def _event_item(
    *,
    at: str,
    event_type: str,
    job: dict[str, Any],
    title: str,
    extra: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    identifier = event_id or uuid.uuid4().hex
    day = at[:10]
    item = {
        "pk": _pk(),
        "sk": event_sk(day, at, identifier),
        "id": identifier,
        "at": at,
        "day": day,
        "type": event_type,
        "job_id": job["id"],
        "job_title": job.get("title", ""),
        "company": job.get("company", ""),
        "title": title,
        "status": job.get("status", ""),
        "waiting_on": job.get("waiting_on", ""),
    }
    if extra:
        item.update(extra)
    return item


def _parse_limit(limit: Any) -> int:
    if limit is None or limit == "":
        return DEFAULT_LIMIT
    try:
        value = int(limit)
    except (TypeError, ValueError) as exc:
        raise AppError("limit must be an integer") from exc
    if value < 1 or value > MAX_LIMIT:
        raise AppError(f"limit must be between 1 and {MAX_LIMIT}")
    return value


def _parse_datetime(value: str, field: str) -> str:
    text = _require_text(value, field, limit=64)
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise AppError(f"{field} must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return clock.isoformat(parsed)


def _participants(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, list):
        parts = []
        for item in value:
            if not isinstance(item, str):
                raise AppError("participants must be strings")
            text = item.strip()
            if text:
                parts.append(text)
    else:
        raise AppError("participants must be a list of strings")
    if len(parts) > 50:
        raise AppError("too many participants")
    for part in parts:
        if len(part) > MAX_SHORT:
            raise AppError("participant is too long")
    return parts


def _meeting_link(value: Any) -> str:
    if value is None or value == "":
        return ""
    link = _require_text(value, "link", required=False, limit=2000)
    if link and not is_http_url(link):
        raise AppError("link must be an http or https URL")
    return link


def _load_job(job_id: str) -> dict[str, Any]:
    job_id = _require_text(job_id, "job_id", limit=64)
    item = get_store().get_item(_pk(), job_sk(job_id))
    if not item:
        raise AppError("job not found", 404)
    return item


def _load_meeting(job_id: str, meeting_id: str) -> dict[str, Any]:
    meeting_id = _require_text(meeting_id, "meeting_id", limit=64)
    item = get_store().get_item(_pk(), meeting_sk(job_id, meeting_id))
    if not item:
        raise AppError("meeting not found", 404)
    return item


def _replace_indexes(job: dict[str, Any], previous_status: str | None) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = [
        {"put": _index_item(job, jobs_index_sk(job["created_at"], job["id"]))},
        {"put": _index_item(job, status_index_sk(job["status"], job["created_at"], job["id"]))},
    ]
    if previous_status and previous_status != job["status"]:
        operations.append(
            {
                "delete": {
                    "pk": _pk(),
                    "sk": status_index_sk(previous_status, job["created_at"], job["id"]),
                }
            }
        )
    return operations


def _parse_already_applied(value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise AppError("already_applied must be a boolean")
    return value


def _optional_string(payload: dict[str, Any], field: str, *, limit: int = MAX_SHORT) -> str | None:
    if field not in payload or payload.get(field) is None:
        return None
    return _require_text(payload.get(field), field, required=False, limit=limit)


def _already_applied_note(note: str | None) -> str:
    return note if note else ALREADY_APPLIED_NOTE


def _post_job_result(
    job: dict[str, Any],
    *,
    created: bool,
    duplicate: bool,
    migrated: bool = False,
) -> dict[str, Any]:
    result = _public_job(job)
    result["created"] = created
    result["duplicate"] = duplicate
    result["migrated"] = migrated
    result["updated"] = migrated
    return result


def _existing_post_job(
    job: dict[str, Any],
    *,
    actor: str,
    required_fields: list[dict[str, Any]],
    already_applied: bool,
    waiting_on: str | None,
    note: str | None,
) -> dict[str, Any]:
    if already_applied and job.get("status") in PROMOTE_FROM_PROPOSED:
        promoted = _promote_proposed_to_applied(job, actor, waiting_on, note)
        return _post_job_result(promoted, created=False, duplicate=True, migrated=True)
    if required_fields and job.get("status") == "proposed":
        job = _store_required_fields(job, required_fields, actor)
    return _post_job_result(job, created=False, duplicate=True)


def _promote_proposed_to_applied(
    job: dict[str, Any],
    actor: str,
    waiting_on: str | None,
    note: str | None,
) -> dict[str, Any]:
    previous = job["status"]
    now = clock.isoformat()
    applied_note = _already_applied_note(note)
    job = dict(job)
    job["status"] = "applied"
    if waiting_on is not None:
        job["waiting_on"] = waiting_on
    job["updated_at"] = now
    history = _history_item(
        job["id"],
        now,
        actor,
        "status_updated",
        {
            "from": previous,
            "to": "applied",
            "waiting_on": job.get("waiting_on", ""),
            "note": applied_note,
            "already_applied": True,
        },
    )
    event = _event_item(
        at=now,
        event_type="applied",
        job=job,
        title=f"Applied: {job['title']}",
        extra={"note": applied_note, "from": previous},
    )
    get_store().transact_write(
        [
            {"put": job},
            {"put": history},
            {"put": event},
            *_replace_indexes(job, previous),
        ]
    )
    return job


def post_job(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    title = _require_text(payload.get("title"), "title")
    company = _require_text(payload.get("company"), "company")
    url = _require_text(payload.get("url"), "url", limit=2000)
    try:
        normalized = normalize_url(url)
    except InvalidURL as exc:
        raise AppError(str(exc)) from exc
    location = _require_text(payload.get("location"), "location", required=False)
    salary = _require_text(payload.get("salary"), "salary", required=False)
    summary = _require_text(payload.get("summary"), "summary", required=False, limit=MAX_TEXT)
    source = _require_text(payload.get("source"), "source", required=False)
    required_fields = parse_required_fields(payload.get("required_fields"))
    already_applied = _parse_already_applied(payload.get("already_applied"))
    waiting_on = _optional_string(payload, "waiting_on")
    note = _optional_string(payload, "note", limit=MAX_TEXT)
    store = get_store()
    existing_lock = store.get_item(_pk(), url_sk(normalized))
    if existing_lock:
        job = _load_job(existing_lock["job_id"])
        return _existing_post_job(
            job,
            actor=actor,
            required_fields=required_fields,
            already_applied=already_applied,
            waiting_on=waiting_on,
            note=note,
        )

    now = clock.isoformat()
    job_id = uuid.uuid4().hex
    status = "applied" if already_applied else "proposed"
    applied_note = _already_applied_note(note) if already_applied else ""
    job = {
        "pk": _pk(),
        "sk": job_sk(job_id),
        "id": job_id,
        "title": title,
        "company": company,
        "url": url,
        "normalized_url": normalized,
        "location": location,
        "salary": salary,
        "summary": summary,
        "source": source,
        "status": status,
        "waiting_on": (waiting_on or "") if already_applied else "",
        "rejection_reason": "",
        "required_fields": required_fields,
        "application_fields": {},
        "created_at": now,
        "updated_at": now,
    }
    history_detail: dict[str, Any] = {"status": status, "url": url}
    if already_applied:
        history_detail["note"] = applied_note
        history_detail["already_applied"] = True
        if job["waiting_on"]:
            history_detail["waiting_on"] = job["waiting_on"]
    history = _history_item(job_id, now, actor, "created", history_detail)
    event_title = f"Applied: {title}" if already_applied else f"Suggested: {title}"
    event_extra = {"note": applied_note} if already_applied else None
    event = _event_item(at=now, event_type=status, job=job, title=event_title, extra=event_extra)
    operations = [
        {"put": job},
        {"put": {"pk": _pk(), "sk": url_sk(normalized), "job_id": job_id}, "if_absent": True},
        {"put": history},
        {"put": event},
        *_replace_indexes(job, None),
    ]
    try:
        store.transact_write(operations)
    except ConflictError:
        lock = store.get_item(_pk(), url_sk(normalized))
        if not lock:
            raise AppError("could not create job", 409)
        existing = _load_job(lock["job_id"])
        return _existing_post_job(
            existing,
            actor=actor,
            required_fields=required_fields,
            already_applied=already_applied,
            waiting_on=waiting_on,
            note=note,
        )
    return _post_job_result(job, created=True, duplicate=False)


def list_jobs(status: Any = None, limit: Any = None, cursor: Any = None) -> dict[str, Any]:
    page_size = _parse_limit(limit)
    start_key = None
    if cursor:
        try:
            start_key = decode_cursor(str(cursor))
        except ValueError as exc:
            raise AppError("invalid cursor") from exc
    sk_begins = jobs_index_prefix()
    if status not in (None, ""):
        status_value = _require_text(status, "status")
        if status_value not in STATUSES:
            raise AppError("unknown status")
        sk_begins = status_index_prefix(status_value)
    items, last_key = get_store().query(
        _pk(),
        sk_begins=sk_begins,
        limit=page_size,
        start_key=start_key,
        reverse=True,
    )
    return {
        "jobs": [_public_job(item) for item in items],
        "cursor": encode_cursor(last_key) if last_key else None,
    }


def get_job(job_id: Any) -> dict[str, Any]:
    job = _load_job(str(job_id) if job_id is not None else "")
    store = get_store()
    history = [_public_history(item) for item in store.query_all(_pk(), sk_begins=history_prefix(job["id"]))]
    history.sort(key=lambda item: item["at"])
    meetings = [_public_meeting(item) for item in store.query_all(_pk(), sk_begins=meeting_prefix(job["id"]))]
    meetings.sort(key=lambda item: item["start"])
    result = _public_job(job)
    result["history"] = history
    result["meetings"] = meetings
    return result


def delete_job(user_id: str, job_id: Any) -> bool:
    if not isinstance(user_id, str) or not user_id:
        return False
    try:
        job_id = _require_text(job_id, "job_id", limit=64)
    except AppError:
        return False
    pk = tenant_pk(user_id)
    store = get_store()
    job = store.get_item(pk, job_sk(job_id))
    if not job or job.get("id") != job_id:
        return False
    related, final = _job_delete_keys(store, pk, job)
    _delete_keys(store, pk, related)
    _delete_keys(store, pk, final)
    return True


def _job_delete_keys(store: Any, pk: str, job: dict[str, Any]) -> tuple[list[str], list[str]]:
    job_id = job["id"]
    created_at = job.get("created_at") or ""
    related: list[str] = []
    seen: set[str] = set()

    def add(sk: str | None) -> None:
        if not sk or sk in seen:
            return
        seen.add(sk)
        related.append(sk)

    if created_at:
        add(jobs_index_sk(created_at, job_id))
        status = job.get("status") or ""
        if status:
            add(status_index_sk(status, created_at, job_id))
    for item in store.query_all(pk, sk_begins=jobs_index_prefix()):
        if item.get("id") == job_id:
            add(item.get("sk"))
    for status in STATUSES:
        for item in store.query_all(pk, sk_begins=status_index_prefix(status)):
            if item.get("id") == job_id:
                add(item.get("sk"))
    for item in store.query_all(pk, sk_begins=history_prefix(job_id)):
        add(item.get("sk"))
    meetings = store.query_all(pk, sk_begins=meeting_prefix(job_id))
    meeting_ids = set()
    for meeting in meetings:
        add(meeting.get("sk"))
        meeting_id = meeting.get("id")
        if isinstance(meeting_id, str) and meeting_id:
            meeting_ids.add(meeting_id)
            start = meeting.get("start") or ""
            if start:
                add(meetings_index_sk(start, meeting_id))
            event_key = meeting.get("event_sk")
            if isinstance(event_key, str) and event_key:
                add(event_key)
            elif start:
                add(event_sk(start[:10], start, meeting_id))
    for item in store.query_all(pk, sk_begins=meetings_index_prefix()):
        if item.get("job_id") == job_id or item.get("id") in meeting_ids:
            add(item.get("sk"))
    for item in store.query_all(pk, sk_begins=events_prefix()):
        if item.get("job_id") == job_id:
            add(item.get("sk"))

    final: list[str] = []
    normalized = job.get("normalized_url") or ""
    if isinstance(normalized, str) and normalized:
        lock = store.get_item(pk, url_sk(normalized))
        if lock and lock.get("job_id") == job_id:
            final.append(url_sk(normalized))
    final.append(job_sk(job_id))
    return related, final


def _delete_keys(store: Any, pk: str, keys: list[str]) -> None:
    unique = [sk for sk in keys if sk]
    if not unique:
        return
    for index in range(0, len(unique), TRANSACT_WRITE_LIMIT):
        chunk = unique[index : index + TRANSACT_WRITE_LIMIT]
        store.transact_write([{"delete": {"pk": pk, "sk": sk}} for sk in chunk])


def _store_required_fields(job: dict[str, Any], required_fields: list[dict[str, Any]], actor: str) -> dict[str, Any]:
    now = clock.isoformat()
    job = dict(job)
    job["required_fields"] = required_fields
    job["updated_at"] = now
    history = _history_item(
        job["id"],
        now,
        actor,
        "required_fields_updated",
        {"keys": [field["key"] for field in required_fields]},
    )
    operations = [
        {"put": job},
        {"put": history},
        *_replace_indexes(job, job["status"]),
    ]
    get_store().transact_write(operations)
    return job


def set_required_fields(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    if actor != "ops":
        raise AppError("only ops can set required fields", 403)
    job = _load_job(payload.get("job_id"))
    if job.get("status") != "proposed":
        raise AppError("required fields can only be set on proposed jobs", 409)
    required_fields = parse_required_fields(payload.get("required_fields"))
    stored = _store_required_fields(job, required_fields, actor)
    return _public_job(stored)


def _apply_status(
    job: dict[str, Any],
    status: str,
    waiting_on: str,
    note: str,
    actor: str,
    action: str,
    history_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    previous = job["status"]
    now = clock.isoformat()
    job = dict(job)
    job["status"] = status
    job["waiting_on"] = waiting_on if status in WAITING_STATUSES else ""
    if status == "rejected":
        job["rejection_reason"] = job.get("rejection_reason") or ""
    else:
        job["rejection_reason"] = ""
    job["updated_at"] = now
    detail = {"from": previous, "to": status, "waiting_on": job["waiting_on"], "note": note}
    if history_extra:
        detail.update(history_extra)
    history = _history_item(
        job["id"],
        now,
        actor,
        action,
        detail,
    )
    event_type = status if action != "status_updated" else status
    event = _event_item(
        at=now,
        event_type=event_type,
        job=job,
        title=f"{_status_label(status)}: {job['title']}",
        extra={"note": note, "from": previous},
    )
    operations = [
        {"put": job},
        {"put": history},
        {"put": event},
        *_replace_indexes(job, previous),
    ]
    get_store().transact_write(operations)
    return _public_job(job)


def update_status(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    job = _load_job(payload.get("job_id"))
    status = _require_text(payload.get("status"), "status")
    if status not in STATUSES:
        raise AppError("unknown status")
    note = _require_text(payload.get("note"), "note", required=False, limit=MAX_TEXT)
    waiting_on = _require_text(payload.get("waiting_on"), "waiting_on", required=False)
    if actor == "ops":
        if job["status"] not in OPS_MOVABLE_FROM:
            raise AppError("ops can only update a job the user has accepted", 403)
        if status not in OPS_SETTABLE_STATUSES:
            raise AppError("ops cannot set proposed, accepted, or rejected", 403)
    if status in WAITING_STATUSES and not waiting_on:
        raise AppError("waiting_on is required for waiting statuses")
    return _apply_status(job, status, waiting_on, note, actor, "status_updated")


def decide_job(
    job_id: str,
    decision: str,
    actor: str = "user",
    application_fields: dict[str, Any] | None = None,
    rejection_reason: Any = None,
) -> dict[str, Any]:
    if actor != "user":
        raise AppError("only the user can accept or reject a job", 403)
    if decision not in {"accepted", "rejected"}:
        raise AppError("decision must be accepted or rejected")
    job = _load_job(job_id)
    if job["status"] != "proposed":
        raise AppError("only proposed jobs can be accepted or rejected", 409)
    action = "accepted" if decision == "accepted" else "rejected"
    history_extra = None
    if decision == "accepted":
        values = normalize_application_fields(job, application_fields or {}, enforce_required=True)
        job = dict(job)
        job["application_fields"] = values
        job["rejection_reason"] = ""
        history_extra = {"application_field_keys": filled_application_field_keys(values)}
    else:
        reason = _require_text(rejection_reason, "rejection_reason", required=False, limit=MAX_SHORT)
        job = dict(job)
        job["rejection_reason"] = reason
        history_extra = {"rejection_reason": reason}
    return _apply_status(job, decision, "", "", actor, action, history_extra=history_extra)


def update_application_fields(
    job_id: str,
    application_fields: dict[str, Any] | None,
    actor: str = "user",
) -> dict[str, Any]:
    if actor != "user":
        raise AppError("only the user can update application fields", 403)
    job = _load_job(job_id)
    if job.get("status") != "accepted":
        raise AppError("application fields can only be edited while the job is accepted", 409)
    values = normalize_application_fields(job, application_fields or {}, enforce_required=True)
    now = clock.isoformat()
    job = dict(job)
    job["application_fields"] = values
    job["updated_at"] = now
    history = _history_item(
        job["id"],
        now,
        actor,
        "application_fields_updated",
        {"application_field_keys": filled_application_field_keys(values)},
    )
    operations = [
        {"put": job},
        {"put": history},
        *_replace_indexes(job, job["status"]),
    ]
    get_store().transact_write(operations)
    return _public_job(job)


def add_meeting(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    job = _load_job(payload.get("job_id"))
    start = _parse_datetime(payload.get("start"), "start")
    end = _parse_datetime(payload.get("end"), "end")
    if end < start:
        raise AppError("end must be after start")
    timezone_name = _require_text(payload.get("timezone"), "timezone", limit=64)
    link = _meeting_link(payload.get("link"))
    participants = _participants(payload.get("participants"))
    title = _require_text(payload.get("title"), "title", required=False)
    note = _require_text(payload.get("note"), "note", required=False, limit=MAX_TEXT)
    now = clock.isoformat()
    meeting_id = uuid.uuid4().hex
    meeting = {
        "pk": _pk(),
        "sk": meeting_sk(job["id"], meeting_id),
        "id": meeting_id,
        "job_id": job["id"],
        "title": title,
        "start": start,
        "end": end,
        "timezone": timezone_name,
        "link": link,
        "participants": participants,
        "note": note,
        "cancelled": False,
        "created_at": now,
        "updated_at": now,
        "event_sk": event_sk(start[:10], start, meeting_id),
    }
    index = {
        "pk": _pk(),
        "sk": meetings_index_sk(start, meeting_id),
        **_public_meeting(meeting),
        "job_title": job["title"],
        "company": job["company"],
    }
    history = _history_item(
        job["id"],
        now,
        actor,
        "meeting_added",
        {"meeting_id": meeting_id, "start": start, "end": end, "title": title},
    )
    event = _event_item(
        at=start,
        event_type="meeting",
        job=job,
        title=title or f"Meeting: {job['title']}",
        extra={
            "meeting_id": meeting_id,
            "end": end,
            "timezone": timezone_name,
            "link": link,
            "participants": participants,
            "cancelled": False,
            "note": note,
        },
        event_id=meeting_id,
    )
    get_store().transact_write(
        [
            {"put": meeting},
            {"put": index},
            {"put": history},
            {"put": event},
        ]
    )
    return _public_meeting(meeting)


def update_meeting(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    job = _load_job(payload.get("job_id"))
    meeting = _load_meeting(job["id"], payload.get("meeting_id"))
    if meeting.get("cancelled"):
        raise AppError("cancelled meetings cannot be updated", 409)
    previous_start = meeting["start"]
    previous_event_sk = meeting.get("event_sk") or event_sk(previous_start[:10], previous_start, meeting["id"])
    if payload.get("start") not in (None, ""):
        meeting["start"] = _parse_datetime(payload.get("start"), "start")
    if payload.get("end") not in (None, ""):
        meeting["end"] = _parse_datetime(payload.get("end"), "end")
    if meeting["end"] < meeting["start"]:
        raise AppError("end must be after start")
    if payload.get("timezone") not in (None, ""):
        meeting["timezone"] = _require_text(payload.get("timezone"), "timezone", limit=64)
    if "link" in payload:
        meeting["link"] = _meeting_link(payload.get("link"))
    if "participants" in payload:
        meeting["participants"] = _participants(payload.get("participants"))
    if "title" in payload:
        meeting["title"] = _require_text(payload.get("title"), "title", required=False)
    if "note" in payload:
        meeting["note"] = _require_text(payload.get("note"), "note", required=False, limit=MAX_TEXT)
    now = clock.isoformat()
    meeting["updated_at"] = now
    meeting["event_sk"] = event_sk(meeting["start"][:10], meeting["start"], meeting["id"])
    index = {
        "pk": _pk(),
        "sk": meetings_index_sk(meeting["start"], meeting["id"]),
        **_public_meeting(meeting),
        "job_title": job["title"],
        "company": job["company"],
    }
    history = _history_item(
        job["id"],
        now,
        actor,
        "meeting_updated",
        {"meeting_id": meeting["id"], "start": meeting["start"], "end": meeting["end"]},
    )
    event = _event_item(
        at=meeting["start"],
        event_type="meeting",
        job=job,
        title=meeting.get("title") or f"Meeting: {job['title']}",
        extra={
            "meeting_id": meeting["id"],
            "end": meeting["end"],
            "timezone": meeting.get("timezone", ""),
            "link": meeting.get("link", ""),
            "participants": meeting.get("participants") or [],
            "cancelled": False,
            "note": meeting.get("note", ""),
        },
        event_id=meeting["id"],
    )
    operations = [
        {"put": meeting},
        {"delete": {"pk": _pk(), "sk": meetings_index_sk(previous_start, meeting["id"])}},
        {"put": index},
        {"put": history},
        {"delete": {"pk": _pk(), "sk": previous_event_sk}},
        {"put": event},
    ]
    get_store().transact_write(operations)
    return _public_meeting(meeting)


def cancel_meeting(payload: dict[str, Any], actor: str = "ops") -> dict[str, Any]:
    job = _load_job(payload.get("job_id"))
    meeting = _load_meeting(job["id"], payload.get("meeting_id"))
    if meeting.get("cancelled"):
        return _public_meeting(meeting)
    note = _require_text(payload.get("note"), "note", required=False, limit=MAX_TEXT)
    now = clock.isoformat()
    meeting["cancelled"] = True
    meeting["updated_at"] = now
    if note:
        meeting["note"] = note
    stored_event_sk = meeting.get("event_sk") or event_sk(meeting["start"][:10], meeting["start"], meeting["id"])
    event = get_store().get_item(_pk(), stored_event_sk) or _event_item(
        at=meeting["start"],
        event_type="meeting",
        job=job,
        title=meeting.get("title") or f"Meeting: {job['title']}",
        extra={"meeting_id": meeting["id"]},
        event_id=meeting["id"],
    )
    event["cancelled"] = True
    event["type"] = "meeting_cancelled"
    history = _history_item(
        job["id"],
        now,
        actor,
        "meeting_cancelled",
        {"meeting_id": meeting["id"], "note": note},
    )
    get_store().transact_write(
        [
            {"put": meeting},
            {"delete": {"pk": _pk(), "sk": meetings_index_sk(meeting["start"], meeting["id"])}},
            {"put": event},
            {"put": history},
        ]
    )
    return _public_meeting(meeting)


def _meeting_sort_key(item: dict[str, Any], now: str) -> tuple[int, str]:
    upcoming = item.get("end", item.get("start", "")) >= now
    return (0 if upcoming else 1, item.get("start", ""))


def list_meetings(limit: Any = None, cursor: Any = None, job_id: Any = None) -> dict[str, Any]:
    page_size = _parse_limit(limit)
    offset = 0
    if cursor:
        try:
            payload = decode_cursor(str(cursor))
        except ValueError as exc:
            raise AppError("invalid cursor") from exc
        offset = int(payload.get("offset", 0))
        if offset < 0:
            raise AppError("invalid cursor")
    now = clock.isoformat()
    if job_id:
        job = _load_job(job_id)
        meetings = [
            _public_meeting(item)
            for item in get_store().query_all(_pk(), sk_begins=meeting_prefix(job["id"]))
            if not item.get("cancelled")
        ]
        for meeting in meetings:
            meeting["job_title"] = job["title"]
            meeting["company"] = job["company"]
    else:
        meetings = []
        for item in get_store().query_all(_pk(), sk_begins=meetings_index_prefix()):
            meeting = _public_meeting(item)
            meeting["job_title"] = item.get("job_title", "")
            meeting["company"] = item.get("company", "")
            meetings.append(meeting)
    meetings.sort(key=lambda item: _meeting_sort_key(item, now))
    page = meetings[offset : offset + page_size]
    next_cursor = encode_cursor({"offset": offset + page_size}) if offset + page_size < len(meetings) else None
    return {"meetings": page, "cursor": next_cursor}


def jobs_by_status() -> dict[str, list[dict[str, Any]]]:
    grouped = {status: [] for status in STATUSES}
    for item in get_store().query_all(_pk(), sk_begins=jobs_index_prefix(), reverse=True):
        job = _public_job(item)
        grouped.setdefault(job["status"], []).append(job)
    return grouped


def _parse_month(month: str | None) -> tuple[int, int, str]:
    if not month:
        today = clock.utcnow()
        return today.year, today.month, f"{today.year:04d}-{today.month:02d}"
    try:
        parsed = datetime.strptime(month, "%Y-%m")
    except ValueError as exc:
        raise AppError("month must be YYYY-MM") from exc
    return parsed.year, parsed.month, f"{parsed.year:04d}-{parsed.month:02d}"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    value = year * 12 + (month - 1) + delta
    return value // 12, value % 12 + 1


def _calendar_job_statuses(store: Any) -> dict[str, str]:
    return {
        item["id"]: item.get("status", "")
        for item in store.query_all(_pk(), sk_begins=jobs_index_prefix())
        if item.get("id")
    }


def _calendar_event_visible(event: dict[str, Any], statuses: dict[str, str]) -> bool:
    status = statuses.get(event.get("job_id"), "")
    if not status or status in CALENDAR_HIDDEN_JOB_STATUSES:
        return False
    return event.get("type") not in CALENDAR_HIDDEN_EVENT_TYPES


def calendar_view(month: str | None = None) -> dict[str, Any]:
    year, month_number, label = _parse_month(month)
    prefixes = []
    for delta in (-1, 0, 1):
        y, m = _shift_month(year, month_number, delta)
        prefixes.append(f"{y:04d}-{m:02d}")
    events: list[dict[str, Any]] = []
    store = get_store()
    statuses = _calendar_job_statuses(store)
    for prefix in prefixes:
        events.extend(
            item
            for item in store.query_all(_pk(), sk_begins=events_prefix(prefix))
            if _calendar_event_visible(item, statuses)
        )
    events.sort(key=lambda item: (item.get("at", ""), item.get("id", "")))
    now = clock.isoformat()
    agenda = [
        item
        for item in store.query_all(_pk(), sk_begins=events_prefix())
        if item.get("at", "") >= now
        and item.get("type") != "meeting_cancelled"
        and _calendar_event_visible(item, statuses)
    ]
    agenda.sort(key=lambda item: item.get("at", ""))
    prev_year, prev_month = _shift_month(year, month_number, -1)
    next_year, next_month = _shift_month(year, month_number, 1)
    return {
        "month": label,
        "year": year,
        "month_number": month_number,
        "prev_month": f"{prev_year:04d}-{prev_month:02d}",
        "next_month": f"{next_year:04d}-{next_month:02d}",
        "events": events,
        "agenda": agenda[:50],
        "today": clock.utcnow().date().isoformat(),
    }
