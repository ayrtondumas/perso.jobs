from jobs.crypto import COOKIE_NAME
from jobs.handler import handler
from jobs.keys import MIGRATION_PK, MIGRATION_SK, job_sk, tenant_pk, url_sk
from jobs.store import get_store
from jobs.urls import normalize_url
from conftest import OWNER_EMAIL, TEST_USER_ID, login

LEGACY_JOB_ID = "legacyjob0001"
LEGACY_MEETING_ID = "legacymeet0001"
LEGACY_URL = "https://jobs.example.com/legacy-role"
OWNER_SUB = "google-sub-owner"


def _seed_legacy():
    store = get_store()
    created = "2026-01-02T03:04:05Z"
    normalized = normalize_url(LEGACY_URL)
    job = {
        "pk": f"JOB#{LEGACY_JOB_ID}",
        "sk": "META",
        "id": LEGACY_JOB_ID,
        "title": "Legacy Role",
        "company": "Legacy Co",
        "url": LEGACY_URL,
        "normalized_url": normalized,
        "location": "Remote",
        "salary": "",
        "summary": "Migrated role",
        "source": "legacy",
        "status": "accepted",
        "waiting_on": "",
        "required_fields": [],
        "application_fields": {},
        "created_at": created,
        "updated_at": created,
    }
    index = dict(job)
    index["pk"] = "JOBS"
    index["sk"] = f"{created}#{LEGACY_JOB_ID}"
    status = dict(index)
    status["pk"] = "STATUS#accepted"
    store.put_item(job)
    store.put_item(index)
    store.put_item(status)
    store.put_item({"pk": f"URL#{normalized}", "sk": "LOCK", "job_id": LEGACY_JOB_ID})
    store.put_item(
        {
            "pk": f"JOB#{LEGACY_JOB_ID}",
            "sk": f"HIST#{created}#hist1",
            "id": "hist1",
            "at": created,
            "actor": "ops",
            "action": "created",
            "detail": {"status": "proposed"},
        }
    )
    store.put_item(
        {
            "pk": f"JOB#{LEGACY_JOB_ID}",
            "sk": f"MEET#{LEGACY_MEETING_ID}",
            "id": LEGACY_MEETING_ID,
            "job_id": LEGACY_JOB_ID,
            "title": "Legacy interview",
            "start": "2099-05-01T10:00:00Z",
            "end": "2099-05-01T11:00:00Z",
            "timezone": "UTC",
            "link": "",
            "participants": [],
            "note": "",
            "cancelled": False,
            "created_at": created,
            "updated_at": created,
        }
    )
    store.put_item(
        {
            "pk": "MEETINGS",
            "sk": f"2099-05-01T10:00:00Z#{LEGACY_MEETING_ID}",
            "id": LEGACY_MEETING_ID,
            "job_id": LEGACY_JOB_ID,
            "title": "Legacy interview",
            "start": "2099-05-01T10:00:00Z",
            "end": "2099-05-01T11:00:00Z",
            "timezone": "UTC",
            "job_title": "Legacy Role",
            "company": "Legacy Co",
        }
    )
    store.put_item(
        {
            "pk": "EVENTS",
            "sk": f"2099-05-01#2099-05-01T10:00:00Z#{LEGACY_MEETING_ID}",
            "id": LEGACY_MEETING_ID,
            "at": "2099-05-01T10:00:00Z",
            "day": "2099-05-01",
            "type": "meeting",
            "job_id": LEGACY_JOB_ID,
            "job_title": "Legacy Role",
            "company": "Legacy Co",
            "title": "Legacy interview",
            "status": "accepted",
        }
    )
    return normalized


def test_owner_login_migrates_legacy_data_idempotently(make_event):
    normalized = _seed_legacy()
    first = login(make_event, user_id=OWNER_SUB, email=OWNER_EMAIL, name="Owner")
    store = get_store()
    session = first[1]
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    calendar = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"], query={"month": "2099-05"}),
        None,
    )
    migrated = store.get_item(tenant_pk(OWNER_SUB), job_sk(LEGACY_JOB_ID))
    lock = store.get_item(tenant_pk(OWNER_SUB), url_sk(normalized))
    sentinel = store.get_item(MIGRATION_PK, MIGRATION_SK)
    second = login(make_event, user_id=OWNER_SUB, email=OWNER_EMAIL.upper(), name="Owner")
    again = store.get_item(tenant_pk(OWNER_SUB), job_sk(LEGACY_JOB_ID))
    assert first[0]["statusCode"] == 302
    assert "Legacy Role" in board["body"]
    assert "Legacy interview" in calendar["body"]
    assert migrated["title"] == "Legacy Role"
    assert lock["job_id"] == LEGACY_JOB_ID
    assert sentinel["status"] == "done"
    assert sentinel["user_id"] == OWNER_SUB
    assert store.get_item("JOBS", f"2026-01-02T03:04:05Z#{LEGACY_JOB_ID}") is None
    assert store.get_item(f"JOB#{LEGACY_JOB_ID}", "META") is None
    assert second[0]["statusCode"] == 302
    assert again["title"] == "Legacy Role"


def test_non_owner_login_does_not_migrate_or_see_legacy_data(make_event):
    _seed_legacy()
    session = login(make_event, user_id=TEST_USER_ID, email="user@example.com", name="Test User")[1]
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    suggested = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    store = get_store()
    assert "Legacy Role" not in board["body"]
    assert "Legacy Role" not in suggested["body"]
    assert store.get_item(tenant_pk(TEST_USER_ID), job_sk(LEGACY_JOB_ID)) is None
    assert store.get_item(f"JOB#{LEGACY_JOB_ID}", "META")["title"] == "Legacy Role"
    assert store.get_item(MIGRATION_PK, MIGRATION_SK) is None
