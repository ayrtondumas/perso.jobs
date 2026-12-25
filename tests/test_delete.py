import json
from urllib.parse import urlencode

from jobs.crypto import COOKIE_NAME
from jobs.domain import add_meeting, cancel_meeting, decide_job, delete_job, get_job, post_job, update_status
from jobs.handler import handler
from jobs.keys import (
    events_prefix,
    history_prefix,
    job_sk,
    jobs_index_prefix,
    meeting_prefix,
    meetings_index_prefix,
    tenant_pk,
    url_sk,
)
from jobs.store import get_store
from jobs.tenant import reset_user_id, set_user_id
from jobs.urls import normalize_url
from conftest import MCP_TOKEN, TEST_USER_ID, login, mcp_call, mcp_tool, seed_mcp_token

USER_A = "google-sub-user-a"
USER_B = "google-sub-user-b"
TOKEN_A = "jt_user-a-mcp-token-32bytes-ok"
TOKEN_B = "jt_user-b-mcp-token-32bytes-ok"
JOB_URL = "https://jobs.example.com/delete-me"


def _session_cookie(make_event, **login_kwargs):
    response, session = login(make_event, **login_kwargs)
    assert response["statusCode"] == 302
    assert session
    return session


def _csrf_from_html(body: str) -> str:
    marker = 'name="csrf" value="'
    start = body.index(marker) + len(marker)
    end = body.index('"', start)
    return body[start:end]


def _partition_items(user_id: str) -> list[dict]:
    return get_store().query_all(tenant_pk(user_id))


def _job_owned_items(user_id: str, job_id: str, url: str) -> list[dict]:
    normalized = normalize_url(url)
    owned = []
    for item in _partition_items(user_id):
        sk = item.get("sk") or ""
        if sk == job_sk(job_id) or sk.startswith(f"JOB#{job_id}#"):
            owned.append(item)
            continue
        if sk == url_sk(normalized) and item.get("job_id") == job_id:
            owned.append(item)
            continue
        if item.get("id") == job_id or item.get("job_id") == job_id:
            owned.append(item)
    return owned


def _prepare_job_with_history_and_meetings():
    job = post_job(
        {
            "title": "Delete Role",
            "company": "Delete Co",
            "url": JOB_URL,
            "location": "Remote",
            "summary": "Synthetic delete fixture",
        }
    )
    decide_job(job["id"], "accepted", actor="user")
    update_status(
        {"job_id": job["id"], "status": "applied", "note": "sent"},
        actor="ops",
    )
    meeting = add_meeting(
        {
            "job_id": job["id"],
            "start": "2026-12-23T10:00:00Z",
            "end": "2026-12-23T11:00:00Z",
            "timezone": "UTC",
            "title": "Intro call",
            "link": "https://meet.example.com/intro",
            "participants": ["Alex"],
        },
        actor="ops",
    )
    cancelled = add_meeting(
        {
            "job_id": job["id"],
            "start": "2026-12-24T10:00:00Z",
            "end": "2026-12-24T11:00:00Z",
            "timezone": "UTC",
            "title": "Follow up",
        },
        actor="ops",
    )
    cancel_meeting({"job_id": job["id"], "meeting_id": cancelled["id"], "note": "skip"}, actor="ops")
    leftover = {
        "pk": tenant_pk(TEST_USER_ID),
        "sk": f"STATUS#proposed#{job['created_at'] if 'created_at' in job else ''}#{job['id']}",
        "id": job["id"],
        "status": "proposed",
    }
    stored = get_store().get_item(tenant_pk(TEST_USER_ID), job_sk(job["id"]))
    leftover["sk"] = f"STATUS#proposed#{stored['created_at']}#{job['id']}"
    leftover["created_at"] = stored["created_at"]
    get_store().put_item(leftover)
    return job, meeting, cancelled


def test_job_page_shows_csp_safe_delete_confirmation(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Visible Role", "company": "Co", "url": "https://jobs.example.com/visible"})
    page = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = page["body"]
    csp = page["headers"]["content-security-policy"]
    assert page["statusCode"] == 200
    assert "<details class='delete-job'>" in body
    assert "Delete job" in body
    assert "Confirm permanent delete" in body
    assert f"/jobs/{job['id']}/delete" in body
    assert "name='csrf'" in body or 'name="csrf"' in body
    assert "<script" not in body.lower()
    assert "onclick" not in body.lower()
    assert csp.startswith("default-src 'none'")
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp


def test_authenticated_user_can_permanently_delete_own_job(make_event):
    session = _session_cookie(make_event)
    job, meeting, cancelled = _prepare_job_with_history_and_meetings()
    before = _job_owned_items(TEST_USER_ID, job["id"], JOB_URL)
    store = get_store()
    pk = tenant_pk(TEST_USER_ID)
    assert store.get_item(pk, job_sk(job["id"]))
    assert store.get_item(pk, url_sk(normalize_url(JOB_URL)))
    assert store.query_all(pk, sk_begins=history_prefix(job["id"]))
    assert store.query_all(pk, sk_begins=meeting_prefix(job["id"]))
    assert any(item.get("id") == meeting["id"] for item in store.query_all(pk, sk_begins=meetings_index_prefix()))
    assert any(item.get("job_id") == job["id"] for item in store.query_all(pk, sk_begins=events_prefix()))
    assert any(item.get("id") == job["id"] for item in store.query_all(pk, sk_begins=jobs_index_prefix()))
    assert before
    profile_before = [item for item in _partition_items(TEST_USER_ID) if item.get("sk") in {"PROFILE"} or str(item.get("sk", "")).startswith("TOKEN#")]

    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(detail["body"])
    deleted = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/delete",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    board = handler(
        make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"], query={"deleted": "1"}),
        None,
    )
    missing = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    remaining = _job_owned_items(TEST_USER_ID, job["id"], JOB_URL)
    profile_after = [item for item in _partition_items(TEST_USER_ID) if item.get("sk") in {"PROFILE"} or str(item.get("sk", "")).startswith("TOKEN#")]
    listed = mcp_tool(make_event, "get_job", {"job_id": job["id"]})
    calendar = handler(make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"]), None)
    url_lock_after_delete = store.get_item(pk, url_sk(normalize_url(JOB_URL)))
    job_after_delete = store.get_item(pk, job_sk(job["id"]))
    history_after_delete = store.query_all(pk, sk_begins=history_prefix(job["id"]))
    meetings_after_delete = store.query_all(pk, sk_begins=meeting_prefix(job["id"]))
    meeting_index_after_delete = [
        item for item in store.query_all(pk, sk_begins=meetings_index_prefix()) if item.get("job_id") == job["id"]
    ]
    events_after_delete = [item for item in store.query_all(pk, sk_begins=events_prefix()) if item.get("job_id") == job["id"]]
    jobs_index_after_delete = [item for item in store.query_all(pk, sk_begins=jobs_index_prefix()) if item.get("id") == job["id"]]
    reposted = post_job({"title": "Delete Role", "company": "Delete Co", "url": JOB_URL})

    assert deleted["statusCode"] == 302
    assert deleted["headers"]["location"] == "/?deleted=1"
    assert board["statusCode"] == 200
    assert "Job deleted." in board["body"]
    assert "Delete Role" not in board["body"]
    assert missing["statusCode"] == 404
    assert remaining == []
    assert job_after_delete is None
    assert url_lock_after_delete is None
    assert history_after_delete == []
    assert meetings_after_delete == []
    assert meeting_index_after_delete == []
    assert events_after_delete == []
    assert jobs_index_after_delete == []
    assert profile_after == profile_before
    assert cancelled["id"]
    assert listed[1]["isError"] is True
    assert "Intro call" not in calendar["body"]
    assert "Follow up" not in calendar["body"]
    assert reposted["duplicate"] is False
    assert reposted["created"] is True
    assert reposted["id"] != job["id"]
    assert get_job(reposted["id"])["url"] == JOB_URL


def test_deleting_proposed_job_returns_to_suggested(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Inbox Role", "company": "Co", "url": "https://jobs.example.com/inbox-delete"})
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(detail["body"])
    deleted = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/delete",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    suggested = handler(
        make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"], query={"deleted": "1"}),
        None,
    )
    assert deleted["statusCode"] == 302
    assert deleted["headers"]["location"] == "/suggested?deleted=1"
    assert suggested["statusCode"] == 200
    assert "Job deleted." in suggested["body"]
    assert "Inbox Role" not in suggested["body"]


def test_user_cannot_delete_another_users_job(make_event):
    seed_mcp_token(USER_A, TOKEN_A, "token-a", "A")
    seed_mcp_token(USER_B, TOKEN_B, "token-b", "B")
    posted_b = mcp_tool(
        make_event,
        "post_job",
        {"title": "Keep B", "company": "Beta", "url": "https://jobs.example.com/keep-b"},
        token=TOKEN_B,
    )[2]
    session_a = _session_cookie(make_event, user_id=USER_A, email="a@example.com", name="User A")
    session_b = _session_cookie(make_event, user_id=USER_B, email="b@example.com", name="User B")
    board_a = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session_a}"]), None)
    csrf_a = _csrf_from_html(board_a["body"])
    cross = handler(
        make_event(
            "POST",
            f"/jobs/{posted_b['id']}/delete",
            cookies=[f"{COOKIE_NAME}={session_a}"],
            body=urlencode({"csrf": csrf_a}),
        ),
        None,
    )
    detail_b = handler(
        make_event("GET", f"/jobs/{posted_b['id']}", cookies=[f"{COOKIE_NAME}={session_b}"]),
        None,
    )
    token_a = set_user_id(USER_A)
    try:
        deleted = delete_job(USER_A, posted_b["id"])
    finally:
        reset_user_id(token_a)
    token_b = set_user_id(USER_B)
    try:
        kept = get_job(posted_b["id"])
    finally:
        reset_user_id(token_b)
    assert cross["statusCode"] == 404
    assert deleted is False
    assert detail_b["statusCode"] == 200
    assert "Keep B" in detail_b["body"]
    assert kept["title"] == "Keep B"
    assert _job_owned_items(USER_B, posted_b["id"], "https://jobs.example.com/keep-b")


def test_delete_refuses_unauthenticated_bearer_and_bad_csrf(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Guarded Role", "company": "Co", "url": "https://jobs.example.com/guarded"})
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(detail["body"])
    missing = handler(make_event("POST", f"/jobs/{job['id']}/delete", body=urlencode({"csrf": csrf})), None)
    bad_cookie = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/delete",
            cookies=[f"{COOKIE_NAME}=not-a-session"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    bearer = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/delete",
            headers={"authorization": f"Bearer {MCP_TOKEN}"},
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    missing_csrf = handler(
        make_event("POST", f"/jobs/{job['id']}/delete", cookies=[f"{COOKIE_NAME}={session}"], body=""),
        None,
    )
    invalid_csrf = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/delete",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": "wrong-token"}),
        ),
        None,
    )
    get_delete = handler(
        make_event("GET", f"/jobs/{job['id']}/delete", cookies=[f"{COOKIE_NAME}={session}"]),
        None,
    )
    still = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert missing["statusCode"] == 401
    assert bad_cookie["statusCode"] == 401
    assert bearer["statusCode"] == 401
    assert missing_csrf["statusCode"] == 403
    assert invalid_csrf["statusCode"] == 403
    assert get_delete["statusCode"] == 404
    assert still["statusCode"] == 200
    assert "Guarded Role" in still["body"]
    assert get_job(job["id"])["id"] == job["id"]


def test_mcp_has_no_delete_tool(make_event):
    job = post_job({"title": "MCP Role", "company": "Co", "url": "https://jobs.example.com/mcp-keep"})
    listed = json.loads(mcp_call(make_event, "tools/list")["body"])
    names = {tool["name"] for tool in listed["result"]["tools"]}
    unknown = mcp_tool(make_event, "delete_job", {"job_id": job["id"]})
    still = mcp_tool(make_event, "get_job", {"job_id": job["id"]})
    assert "delete_job" not in names
    assert "delete" not in names
    assert unknown[1]["isError"] is True
    assert "unknown tool" in unknown[3]
    assert still[1]["isError"] is False
    assert still[2]["id"] == job["id"]


def test_delete_job_is_scoped_and_returns_false_when_missing():
    job = post_job({"title": "Scoped Role", "company": "Co", "url": "https://jobs.example.com/scoped"})
    other = set_user_id("google-sub-other")
    try:
        other_job = post_job({"title": "Other Role", "company": "Other", "url": "https://jobs.example.com/other"})
        missing = delete_job("google-sub-other", job["id"])
        still_other = get_job(other_job["id"])
    finally:
        reset_user_id(other)
    token = set_user_id(TEST_USER_ID)
    try:
        kept = get_job(job["id"])
        gone = delete_job(TEST_USER_ID, "missing-job-id")
        empty = delete_job("", job["id"])
        deleted = delete_job(TEST_USER_ID, job["id"])
        again = delete_job(TEST_USER_ID, job["id"])
    finally:
        reset_user_id(token)
    assert missing is False
    assert still_other["title"] == "Other Role"
    assert kept["id"] == job["id"]
    assert gone is False
    assert empty is False
    assert deleted is True
    assert again is False
    assert _job_owned_items(TEST_USER_ID, job["id"], "https://jobs.example.com/scoped") == []
