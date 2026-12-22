from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from jobs import clock
from jobs.http import decode_cursor, encode_cursor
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
MAX_TEXT = 4000
MAX_SHORT = 500
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
STATUS_LABELS = {
    "proposed": "Proposed",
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


def _job_pk(job_id: str) -> str:
    return f"JOB#{job_id}"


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
        "created_at": item.get("created_at", ""),
        "updated_at": item.get("updated_at", ""),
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


def _index_item(job: dict[str, Any], pk: str) -> dict[str, Any]:
    return {
        "pk": pk,
        "sk": f"{job['created_at']}#{job['id']}",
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
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


def _history_item(job_id: str, at: str, actor: str, action: str, detail: dict[str, Any]) -> dict[str, Any]:
    entry_id = uuid.uuid4().hex
    return {
        "pk": _job_pk(job_id),
        "sk": f"HIST#{at}#{entry_id}",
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
        "pk": "EVENTS",
        "sk": f"{day}#{at}#{identifier}",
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
    item = get_store().get_item(_job_pk(job_id), "META")
    if not item:
        raise AppError("job not found", 404)
    return item


def _load_meeting(job_id: str, meeting_id: str) -> dict[str, Any]:
    meeting_id = _require_text(meeting_id, "meeting_id", limit=64)
    item = get_store().get_item(_job_pk(job_id), f"MEET#{meeting_id}")
    if not item:
        raise AppError("meeting not found", 404)
    return item


def _replace_indexes(job: dict[str, Any], previous_status: str | None) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = [
        {"put": _index_item(job, "JOBS")},
        {"put": _index_item(job, f"STATUS#{job['status']}")},
    ]
    if previous_status and previous_status != job["status"]:
        operations.append({"delete": {"pk": f"STATUS#{previous_status}", "sk": f"{job['created_at']}#{job['id']}"}})
    return operations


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
    store = get_store()
    existing_lock = store.get_item(f"URL#{normalized}", "LOCK")
    if existing_lock:
        job = _load_job(existing_lock["job_id"])
        result = _public_job(job)
        result["duplicate"] = True
        return result

    now = clock.isoformat()
    job_id = uuid.uuid4().hex
    job = {
        "pk": _job_pk(job_id),
        "sk": "META",
        "id": job_id,
        "title": title,
        "company": company,
        "url": url,
        "normalized_url": normalized,
        "location": location,
        "salary": salary,
        "summary": summary,
        "source": source,
        "status": "proposed",
        "waiting_on": "",
        "created_at": now,
        "updated_at": now,
    }
    history = _history_item(job_id, now, actor, "created", {"status": "proposed", "url": url})
    event = _event_item(at=now, event_type="proposed", job=job, title=f"Proposed: {title}")
    operations = [
        {"put": job},
        {"put": {"pk": f"URL#{normalized}", "sk": "LOCK", "job_id": job_id}, "if_absent": True},
        {"put": history},
        {"put": event},
        *_replace_indexes(job, None),
    ]
    try:
        store.transact_write(operations)
    except ConflictError:
        lock = store.get_item(f"URL#{normalized}", "LOCK")
        if not lock:
            raise AppError("could not create job", 409)
        existing = _load_job(lock["job_id"])
        result = _public_job(existing)
        result["duplicate"] = True
        return result
    result = _public_job(job)
    result["duplicate"] = False
    return result


def list_jobs(status: Any = None, limit: Any = None, cursor: Any = None) -> dict[str, Any]:
    page_size = _parse_limit(limit)
    start_key = None
    if cursor:
        try:
            start_key = decode_cursor(str(cursor))
        except ValueError as exc:
            raise AppError("invalid cursor") from exc
    pk = "JOBS"
    if status not in (None, ""):
        status_value = _require_text(status, "status")
        if status_value not in STATUSES:
            raise AppError("unknown status")
        pk = f"STATUS#{status_value}"
    items, last_key = get_store().query(pk, limit=page_size, start_key=start_key, reverse=True)
    return {
        "jobs": [_public_job(item) for item in items],
        "cursor": encode_cursor(last_key) if last_key else None,
    }


def get_job(job_id: Any) -> dict[str, Any]:
    job = _load_job(str(job_id) if job_id is not None else "")
    store = get_store()
    history = [_public_history(item) for item in store.query_all(_job_pk(job["id"]), sk_begins="HIST#")]
    history.sort(key=lambda item: item["at"])
    meetings = [_public_meeting(item) for item in store.query_all(_job_pk(job["id"]), sk_begins="MEET#")]
    meetings.sort(key=lambda item: item["start"])
    result = _public_job(job)
    result["history"] = history
    result["meetings"] = meetings
    return result


def _apply_status(job: dict[str, Any], status: str, waiting_on: str, note: str, actor: str, action: str) -> dict[str, Any]:
    previous = job["status"]
    now = clock.isoformat()
    job = dict(job)
    job["status"] = status
    job["waiting_on"] = waiting_on if status in WAITING_STATUSES else ""
    job["updated_at"] = now
    history = _history_item(
        job["id"],
        now,
        actor,
        action,
        {"from": previous, "to": status, "waiting_on": job["waiting_on"], "note": note},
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


def decide_job(job_id: str, decision: str, actor: str = "user") -> dict[str, Any]:
    if actor != "user":
        raise AppError("only the user can accept or reject a job", 403)
    if decision not in {"accepted", "rejected"}:
        raise AppError("decision must be accepted or rejected")
    job = _load_job(job_id)
    if job["status"] != "proposed":
        raise AppError("only proposed jobs can be accepted or rejected", 409)
    action = "accepted" if decision == "accepted" else "rejected"
    return _apply_status(job, decision, "", "", actor, action)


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
        "pk": _job_pk(job["id"]),
        "sk": f"MEET#{meeting_id}",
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
        "event_sk": f"{start[:10]}#{start}#{meeting_id}",
    }
    index = {
        "pk": "MEETINGS",
        "sk": f"{start}#{meeting_id}",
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
    previous_event_sk = meeting.get("event_sk") or f"{previous_start[:10]}#{previous_start}#{meeting['id']}"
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
    meeting["event_sk"] = f"{meeting['start'][:10]}#{meeting['start']}#{meeting['id']}"
    index = {
        "pk": "MEETINGS",
        "sk": f"{meeting['start']}#{meeting['id']}",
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
        {"delete": {"pk": "MEETINGS", "sk": f"{previous_start}#{meeting['id']}"}},
        {"put": index},
        {"put": history},
        {"delete": {"pk": "EVENTS", "sk": previous_event_sk}},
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
    event_sk = meeting.get("event_sk") or f"{meeting['start'][:10]}#{meeting['start']}#{meeting['id']}"
    event = get_store().get_item("EVENTS", event_sk) or _event_item(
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
            {"delete": {"pk": "MEETINGS", "sk": f"{meeting['start']}#{meeting['id']}"}},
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
            for item in get_store().query_all(_job_pk(job["id"]), sk_begins="MEET#")
            if not item.get("cancelled")
        ]
        for meeting in meetings:
            meeting["job_title"] = job["title"]
            meeting["company"] = job["company"]
    else:
        meetings = []
        for item in get_store().query_all("MEETINGS"):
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
    for item in get_store().query_all("JOBS", reverse=True):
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


def calendar_view(month: str | None = None) -> dict[str, Any]:
    year, month_number, label = _parse_month(month)
    prefixes = []
    for delta in (-1, 0, 1):
        y, m = _shift_month(year, month_number, delta)
        prefixes.append(f"{y:04d}-{m:02d}")
    events: list[dict[str, Any]] = []
    store = get_store()
    for prefix in prefixes:
        events.extend(store.query_all("EVENTS", sk_begins=prefix))
    events.sort(key=lambda item: (item.get("at", ""), item.get("id", "")))
    now = clock.isoformat()
    agenda = [item for item in store.query_all("EVENTS") if item.get("at", "") >= now and item.get("type") != "meeting_cancelled"]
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
