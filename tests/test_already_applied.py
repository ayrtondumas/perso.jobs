from jobs.crypto import COOKIE_NAME
from jobs.domain import decide_job, post_job, update_status
from jobs.handler import handler
from conftest import login, mcp_call, mcp_tool


def _payload(**overrides):
    payload = {
        "title": "Platform Engineer",
        "company": "Example Labs",
        "url": "https://jobs.example.com/platform",
        "location": "Remote",
        "salary": "100k",
        "summary": "Synthetic posting for tests",
        "source": "manual",
    }
    payload.update(overrides)
    return payload


def _post(make_event, **overrides):
    _, result, parsed, text = mcp_tool(make_event, "post_job", _payload(**overrides))
    return result, parsed, text


def _session_cookie(make_event):
    response, session = login(make_event)
    assert response["statusCode"] == 302
    assert session
    return session


def test_post_job_already_applied_creates_applied_job_with_waiting_on_and_history(make_event):
    result, parsed, _ = _post(
        make_event,
        already_applied=True,
        waiting_on="HR",
        note="Submitted last week",
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": parsed["id"]})[2]
    history = detail["history"]
    assert result["isError"] is False
    assert parsed["status"] == "applied"
    assert parsed["waiting_on"] == "HR"
    assert parsed["created"] is True
    assert parsed["duplicate"] is False
    assert parsed["migrated"] is False
    assert history[0]["actor"] == "ops"
    assert history[0]["action"] == "created"
    assert history[0]["at"].endswith("Z")
    assert history[0]["detail"]["status"] == "applied"
    assert history[0]["detail"]["note"] == "Submitted last week"
    assert history[0]["detail"]["already_applied"] is True
    assert "accepted" not in {entry["action"] for entry in history}


def test_post_job_already_applied_uses_default_history_note(make_event):
    _, parsed, _ = _post(make_event, already_applied=True, url="https://jobs.example.com/default-note")
    detail = mcp_tool(make_event, "get_job", {"job_id": parsed["id"]})[2]
    assert parsed["status"] == "applied"
    assert "already-submitted application" in detail["history"][0]["detail"]["note"]


def test_post_job_already_applied_promotes_existing_proposed_job(make_event):
    first, created, _ = _post(make_event, url="HTTPS://Jobs.Example.COM/promote/?utm_campaign=x")
    assert first["isError"] is False
    assert created["status"] == "proposed"
    result, promoted, _ = _post(
        make_event,
        url="https://jobs.example.com/promote",
        already_applied=True,
        waiting_on="HR",
        note="Found the submitted application",
        title="Different title",
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": created["id"]})[2]
    listed = mcp_tool(make_event, "list_jobs")[2]
    assert result["isError"] is False
    assert promoted["id"] == created["id"]
    assert promoted["title"] == "Platform Engineer"
    assert promoted["status"] == "applied"
    assert promoted["waiting_on"] == "HR"
    assert promoted["created"] is False
    assert promoted["duplicate"] is True
    assert promoted["migrated"] is True
    assert promoted["updated"] is True
    assert len(listed["jobs"]) == 1
    assert [entry["action"] for entry in detail["history"]] == ["created", "status_updated"]
    assert detail["history"][1]["actor"] == "ops"
    assert detail["history"][1]["detail"]["from"] == "proposed"
    assert detail["history"][1]["detail"]["to"] == "applied"
    assert detail["history"][1]["detail"]["note"] == "Found the submitted application"


def test_post_job_already_applied_does_not_override_rejected_or_later_status(make_event):
    rejected = post_job(_payload(url="https://jobs.example.com/rejected"))
    decide_job(rejected["id"], "rejected", actor="user")
    offer = post_job(_payload(url="https://jobs.example.com/offer", title="Offer Role"))
    decide_job(offer["id"], "accepted", actor="user")
    update_status({"job_id": offer["id"], "status": "offer", "note": "written offer"}, actor="ops")
    interview = post_job(_payload(url="https://jobs.example.com/interview", title="Interview Role"))
    decide_job(interview["id"], "accepted", actor="user")
    update_status(
        {"job_id": interview["id"], "status": "waiting_interview", "waiting_on": "panel", "note": "booked"},
        actor="ops",
    )

    rejected_result, rejected_job, _ = _post(
        make_event,
        url="https://jobs.example.com/rejected",
        already_applied=True,
        waiting_on="HR",
        note="should not revive",
    )
    offer_result, offer_job, _ = _post(
        make_event,
        url="https://jobs.example.com/offer",
        already_applied=True,
        waiting_on="HR",
    )
    interview_result, interview_job, _ = _post(
        make_event,
        url="https://jobs.example.com/interview",
        already_applied=True,
        waiting_on="HR",
    )

    assert rejected_result["isError"] is False
    assert rejected_job["status"] == "rejected"
    assert rejected_job["created"] is False
    assert rejected_job["migrated"] is False
    assert rejected_job["waiting_on"] == ""
    assert offer_result["isError"] is False
    assert offer_job["status"] == "offer"
    assert offer_job["created"] is False
    assert offer_job["migrated"] is False
    assert interview_result["isError"] is False
    assert interview_job["status"] == "waiting_interview"
    assert interview_job["waiting_on"] == "panel"
    assert interview_job["created"] is False
    assert interview_job["migrated"] is False


def test_normal_post_job_still_creates_proposed_only(make_event):
    omitted, omitted_job, _ = _post(make_event, url="https://jobs.example.com/omitted")
    explicit, explicit_job, _ = _post(
        make_event,
        url="https://jobs.example.com/explicit-false",
        already_applied=False,
        waiting_on="HR",
        note="ignored",
    )
    duplicate, duplicate_job, _ = _post(
        make_event,
        url="https://jobs.example.com/omitted",
        title="Other title",
    )
    assert omitted["isError"] is False
    assert omitted_job["status"] == "proposed"
    assert omitted_job["waiting_on"] == ""
    assert omitted_job["created"] is True
    assert explicit["isError"] is False
    assert explicit_job["status"] == "proposed"
    assert explicit_job["waiting_on"] == ""
    assert duplicate["isError"] is False
    assert duplicate_job["id"] == omitted_job["id"]
    assert duplicate_job["status"] == "proposed"
    assert duplicate_job["duplicate"] is True
    assert duplicate_job["created"] is False


def test_update_status_still_refuses_proposed_and_rejected_jobs(make_event):
    proposed = post_job(_payload(url="https://jobs.example.com/still-proposed"))
    rejected = post_job(_payload(url="https://jobs.example.com/still-rejected", title="Rejected Role"))
    decide_job(rejected["id"], "rejected", actor="user")
    _, proposed_update, _, proposed_text = mcp_tool(
        make_event, "update_status", {"job_id": proposed["id"], "status": "applied"}
    )
    _, rejected_update, _, rejected_text = mcp_tool(
        make_event, "update_status", {"job_id": rejected["id"], "status": "closed"}
    )
    accepted = post_job(_payload(url="https://jobs.example.com/still-accepted", title="Accepted Role"))
    decide_job(accepted["id"], "accepted", actor="user")
    _, accept_update, _, accept_text = mcp_tool(
        make_event, "update_status", {"job_id": accepted["id"], "status": "accepted"}
    )
    _, reject_update, _, reject_text = mcp_tool(
        make_event, "update_status", {"job_id": accepted["id"], "status": "rejected"}
    )
    assert proposed_update["isError"] is True
    assert "accepted" in proposed_text
    assert rejected_update["isError"] is True
    assert "accepted" in rejected_text
    assert accept_update["isError"] is True
    assert reject_update["isError"] is True
    assert "cannot set" in accept_text
    assert "cannot set" in reject_text


def test_already_applied_job_can_be_moved_by_ops(make_event):
    _, parsed, _ = _post(
        make_event,
        url="https://jobs.example.com/ops-move",
        already_applied=True,
        waiting_on="HR",
    )
    _, result, moved, _ = mcp_tool(
        make_event,
        "update_status",
        {"job_id": parsed["id"], "status": "waiting_hr", "waiting_on": "HR", "note": "follow up"},
    )
    assert result["isError"] is False
    assert moved["status"] == "waiting_hr"


def test_post_job_rejects_invalid_already_applied_and_waiting_on_types(make_event):
    _, bad_flag, _, flag_text = mcp_tool(
        make_event,
        "post_job",
        _payload(url="https://jobs.example.com/bad-flag", already_applied="true"),
    )
    _, bad_waiting, _, waiting_text = mcp_tool(
        make_event,
        "post_job",
        _payload(url="https://jobs.example.com/bad-waiting", already_applied=True, waiting_on=["HR"]),
    )
    _, bad_note, _, note_text = mcp_tool(
        make_event,
        "post_job",
        _payload(url="https://jobs.example.com/bad-note", already_applied=True, note=12),
    )
    listed = mcp_tool(make_event, "list_jobs")[2]
    assert bad_flag["isError"] is True
    assert "boolean" in flag_text
    assert bad_waiting["isError"] is True
    assert "string" in waiting_text
    assert bad_note["isError"] is True
    assert "string" in note_text
    assert listed["jobs"] == []


def test_unauthenticated_mcp_requests_are_refused(make_event):
    missing = handler(make_event("POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}), None)
    listed = mcp_call(make_event, "tools/list", token=None)
    posted = mcp_call(
        make_event,
        "tools/call",
        {"name": "post_job", "arguments": _payload(already_applied=True)},
        token=None,
    )
    assert missing["statusCode"] == 401
    assert listed["statusCode"] == 401
    assert posted["statusCode"] == 401


def test_calendar_and_job_detail_render_directly_applied_jobs(make_event):
    session = _session_cookie(make_event)
    _, parsed, _ = _post(
        make_event,
        title="<script>alert(1)</script>",
        company="Example Labs",
        url="https://jobs.example.com/direct-applied",
        already_applied=True,
        waiting_on="HR",
        note="Logged from mailbox",
        summary="<img src=x onerror=alert(1)>",
    )
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    calendar = handler(make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"]), None)
    detail = handler(make_event("GET", f"/jobs/{parsed['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    board_body = board["body"]
    calendar_body = calendar["body"]
    detail_body = detail["body"]
    applied_section = board_body.split("data-status='applied'", 1)[1].split("data-status=", 1)[0]
    proposed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)

    assert board["statusCode"] == 200
    assert calendar["statusCode"] == 200
    assert detail["statusCode"] == 200
    assert "data-status='proposed'" not in board_body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in applied_section
    assert "<script>alert(1)</script>" not in board_body
    assert "Waiting on: HR" in applied_section
    assert "Accept" not in applied_section
    assert "Reject" not in applied_section
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" not in proposed["body"]
    assert "No suggested jobs" in proposed["body"]
    assert "event-applied" in calendar_body
    assert "Applied: &lt;script&gt;alert(1)&lt;/script&gt;" in calendar_body
    assert "Proposed: &lt;script&gt;alert(1)&lt;/script&gt;" not in calendar_body
    assert "Applied" in detail_body
    assert "Waiting on: HR" in detail_body
    assert "Logged from mailbox" in detail_body
    assert "created" in detail_body
    assert "ops" in detail_body
    assert "accepted" not in detail_body
    assert "Accept" not in detail_body
    assert "Reject" not in detail_body
    assert "<img src=x onerror=alert(1)>" not in detail_body
    assert "&lt;img src=x onerror=alert(1)&gt;" in detail_body
    assert "javascript:" not in detail_body
