import json
from urllib.parse import urlencode

from jobs.crypto import COOKIE_NAME
from jobs.domain import _apply_status, decide_job, get_job, post_job
from jobs.handler import handler
from jobs.keys import job_sk, tenant_pk
from jobs.store import get_store
from conftest import MCP_TOKEN, TEST_USER_ID, login, mcp_call, mcp_tool


def _session_cookie(make_event):
    response, session = login(make_event)
    assert response["statusCode"] == 302
    assert session
    return session


def _csrf_from_html(body: str) -> str:
    marker = 'name="csrf" value="'
    start = body.index(marker) + len(marker)
    end = body.index('"', start)
    return body[start:end]


def test_reject_ui_prompts_for_reason_without_inline_js(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Prompt Role", "company": "Co", "url": "https://jobs.example.com/prompt"})
    suggested = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    for body in (suggested["body"], detail["body"]):
        assert "<details class='reject-job'>" in body
        assert "Too senior" in body
        assert "Too junior" in body
        assert "Wrong stack" in body
        assert "Location / remote" in body
        assert "Salary / comp" in body
        assert "Company / domain" in body
        assert 'placeholder=\'Other reason (e.g. too senior, wrong stack)...\'' in body
        assert f"/jobs/{job['id']}/reject" in body
        assert "name='quick_reason'" in body
        assert "name='rejection_reason'" in body
        assert "<script" not in body.lower()
        assert "onclick" not in body.lower()
        csp = suggested["headers"]["content-security-policy"]
        assert csp.startswith("default-src 'none'")
        assert "unsafe-inline" not in csp


def test_reject_with_preset_reason_stores_and_displays_it(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Senior Role", "company": "Co", "url": "https://jobs.example.com/senior"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    rejected = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "next": "/suggested", "quick_reason": "Too senior"}),
        ),
        None,
    )
    stored = get_store().get_item(tenant_pk(TEST_USER_ID), job_sk(job["id"]))
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    history = next(entry for entry in get_job(job["id"])["history"] if entry["action"] == "rejected")
    assert rejected["statusCode"] == 302
    assert rejected["headers"]["location"] == "/suggested"
    assert stored["status"] == "rejected"
    assert stored["rejection_reason"] == "Too senior"
    assert history["actor"] == "user"
    assert history["detail"]["rejection_reason"] == "Too senior"
    assert "Rejected: Too senior" in detail["body"]
    assert "Rejected: Too senior" in board["body"]
    assert "rejection_reason: Too senior" in detail["body"]


def test_reject_with_custom_reason_prefers_typed_text(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Custom Role", "company": "Co", "url": "https://jobs.example.com/custom"})
    page = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    rejected = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode(
                {
                    "csrf": csrf,
                    "next": f"/jobs/{job['id']}",
                    "quick_reason": "Too senior",
                    "rejection_reason": "  too much travel  ",
                }
            ),
        ),
        None,
    )
    stored = get_job(job["id"])
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert rejected["statusCode"] == 302
    assert stored["rejection_reason"] == "too much travel"
    assert "Rejected: too much travel" in detail["body"]
    assert "Too senior" not in stored["rejection_reason"]


def test_reject_with_empty_reason_still_rejects(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Skip Role", "company": "Co", "url": "https://jobs.example.com/skip"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    rejected = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "rejection_reason": "   ", "quick_reason": ""}),
        ),
        None,
    )
    stored = get_job(job["id"])
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    history = next(entry for entry in stored["history"] if entry["action"] == "rejected")
    assert rejected["statusCode"] == 302
    assert stored["status"] == "rejected"
    assert stored["rejection_reason"] == ""
    assert history["detail"]["rejection_reason"] == ""
    assert "Rejected:" not in detail["body"]


def test_rejection_reason_is_html_escaped(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "XSS Role", "company": "Co", "url": "https://jobs.example.com/xss-reason"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    payload = "<script>alert(1)</script>"
    handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "rejection_reason": payload}),
        ),
        None,
    )
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    for body in (detail["body"], board["body"]):
        assert payload not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_reject_reason_requires_auth_and_csrf(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Guarded Reject", "company": "Co", "url": "https://jobs.example.com/guard-reject"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    missing = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            body=urlencode({"csrf": csrf, "quick_reason": "Too senior"}),
        ),
        None,
    )
    bearer = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            headers={"authorization": f"Bearer {MCP_TOKEN}"},
            body=urlencode({"csrf": csrf, "quick_reason": "Too senior"}),
        ),
        None,
    )
    missing_csrf = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"quick_reason": "Too senior"}),
        ),
        None,
    )
    bad_csrf = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": "wrong", "quick_reason": "Too senior"}),
        ),
        None,
    )
    still = get_job(job["id"])
    assert missing["statusCode"] == 401
    assert bearer["statusCode"] == 401
    assert missing_csrf["statusCode"] == 403
    assert bad_csrf["statusCode"] == 403
    assert still["status"] == "proposed"
    assert still["rejection_reason"] == ""


def test_overlong_rejection_reason_is_refused(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Long Role", "company": "Co", "url": "https://jobs.example.com/long-reason"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    rejected = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "rejection_reason": "x" * 501}),
        ),
        None,
    )
    still = get_job(job["id"])
    assert rejected["statusCode"] == 400
    assert "too long" in rejected["body"]
    assert still["status"] == "proposed"


def test_mcp_lists_rejection_reason_and_still_cannot_decide(make_event):
    job = post_job({"title": "MCP Rejected", "company": "Co", "url": "https://jobs.example.com/mcp-reason"})
    decide_job(job["id"], "rejected", actor="user", rejection_reason="Wrong stack")
    listed = mcp_tool(make_event, "list_jobs", {"status": "rejected"})[2]
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    tools = json.loads(mcp_call(make_event, "tools/list")["body"])["result"]["tools"]
    names = {tool["name"] for tool in tools}
    descriptions = {tool["name"]: tool["description"] for tool in tools}
    unknown_reject = mcp_tool(make_event, "reject_job", {"job_id": job["id"], "rejection_reason": "nope"})
    unknown_accept = mcp_tool(make_event, "accept_job", {"job_id": job["id"]})
    unknown_delete = mcp_tool(make_event, "delete_job", {"job_id": job["id"]})
    _, reject_update, _, reject_text = mcp_tool(
        make_event, "update_status", {"job_id": job["id"], "status": "rejected"}
    )
    history = next(entry for entry in detail["history"] if entry["action"] == "rejected")
    assert listed["jobs"][0]["id"] == job["id"]
    assert listed["jobs"][0]["rejection_reason"] == "Wrong stack"
    assert detail["rejection_reason"] == "Wrong stack"
    assert history["actor"] == "user"
    assert history["detail"]["rejection_reason"] == "Wrong stack"
    assert "rejection_reason" in descriptions["list_jobs"]
    assert "rejection_reason" in descriptions["get_job"]
    assert "accept_job" not in names
    assert "reject_job" not in names
    assert "delete_job" not in names
    assert unknown_reject[1]["isError"] is True
    assert unknown_accept[1]["isError"] is True
    assert unknown_delete[1]["isError"] is True
    assert reject_update["isError"] is True
    assert "accepted" in reject_text or "cannot set" in reject_text
    assert get_job(job["id"])["status"] == "rejected"


def test_accepting_or_leaving_rejected_clears_rejection_reason():
    accepted = post_job({"title": "Keep Role", "company": "Co", "url": "https://jobs.example.com/keep-reason"})
    decide_job(accepted["id"], "accepted", actor="user")
    kept = get_job(accepted["id"])
    rejected = post_job({"title": "Clear Role", "company": "Co", "url": "https://jobs.example.com/clear-reason"})
    decide_job(rejected["id"], "rejected", actor="user", rejection_reason="Salary / comp")
    raw = get_store().get_item(tenant_pk(TEST_USER_ID), job_sk(rejected["id"]))
    moved = _apply_status(raw, "closed", "", "reopened for cleanup", "user", "status_updated")
    cleared = get_job(rejected["id"])
    assert kept["status"] == "accepted"
    assert kept["rejection_reason"] == ""
    assert moved["status"] == "closed"
    assert moved["rejection_reason"] == ""
    assert cleared["rejection_reason"] == ""
