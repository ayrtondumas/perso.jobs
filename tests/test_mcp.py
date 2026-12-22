import json

from jobs.domain import decide_job
from jobs.handler import handler
from conftest import LEGACY_OPS_TOKEN, MCP_TOKEN, SESSION_SECRET, mcp_call, mcp_tool


def _post(make_event, **overrides):
    payload = {
        "title": "Staff Engineer",
        "company": "Northwind",
        "url": "https://jobs.example.com/staff",
        "location": "Stockholm",
        "salary": "SEK 80k",
        "summary": "Build the tracker",
        "source": "manual",
    }
    payload.update(overrides)
    _, result, parsed, _ = mcp_tool(make_event, "post_job", payload)
    assert result["isError"] is False
    return parsed


def test_mcp_rejects_missing_wrong_session_secret_and_legacy_ops_token(make_event):
    missing = handler(make_event("POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}), None)
    wrong = mcp_call(make_event, "ping", token="wrong-token")
    session = mcp_call(make_event, "ping", token=SESSION_SECRET)
    legacy = mcp_call(make_event, "ping", token=LEGACY_OPS_TOKEN)
    assert missing["statusCode"] == 401
    assert wrong["statusCode"] == 401
    assert session["statusCode"] == 401
    assert legacy["statusCode"] == 401


def test_mcp_initialize_and_lists_tools(make_event):
    init = json.loads(mcp_call(make_event, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})["body"])
    listed = json.loads(mcp_call(make_event, "tools/list")["body"])
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert init["result"]["serverInfo"]["name"] == "jobs"
    assert names == {
        "post_job",
        "set_required_fields",
        "list_jobs",
        "get_job",
        "update_status",
        "add_meeting",
        "update_meeting",
        "cancel_meeting",
        "list_meetings",
    }
    assert "accept_job" not in names
    assert "reject_job" not in names
    assert "delete_job" not in names
    assert "delete" not in names
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert "prefill" in tools["post_job"]["description"]
    assert "default" in tools["post_job"]["description"]
    assert "value" in tools["post_job"]["description"]
    assert "required_fields" in tools["post_job"]["description"]


def test_post_job_creates_proposed_and_deduplicates_normalized_url(make_event):
    first = _post(make_event, url="HTTPS://Jobs.Example.COM/staff/?utm_campaign=x")
    second = _post(make_event, url="https://jobs.example.com/staff", title="Other title")
    listed = mcp_tool(make_event, "list_jobs")[2]
    assert first["status"] == "proposed"
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert len(listed["jobs"]) == 1


def test_post_job_rejects_non_http_url(make_event):
    _, result, _, text = mcp_tool(
        make_event,
        "post_job",
        {"title": "X", "company": "Y", "url": "javascript:alert(1)"},
    )
    assert result["isError"] is True
    assert "http" in text


def test_list_jobs_filters_and_paginates(make_event):
    ids = []
    for index in range(3):
        job = _post(make_event, url=f"https://jobs.example.com/{index}", title=f"Role {index}")
        ids.append(job["id"])
    page1 = mcp_tool(make_event, "list_jobs", {"limit": 2})[2]
    page2 = mcp_tool(make_event, "list_jobs", {"limit": 2, "cursor": page1["cursor"]})[2]
    proposed = mcp_tool(make_event, "list_jobs", {"status": "proposed"})[2]
    accepted = mcp_tool(make_event, "list_jobs", {"status": "accepted"})[2]
    assert len(page1["jobs"]) == 2
    assert page1["cursor"]
    assert len(page2["jobs"]) == 1
    assert {job["id"] for job in page1["jobs"] + page2["jobs"]} == set(ids)
    assert len(proposed["jobs"]) == 3
    assert accepted["jobs"] == []


def test_ops_cannot_update_proposed_or_set_decision_statuses(make_event):
    job = _post(make_event)
    _, proposed_update, _, proposed_text = mcp_tool(
        make_event, "update_status", {"job_id": job["id"], "status": "applied"}
    )
    decide_job(job["id"], "accepted", actor="user")
    _, accept_update, _, accept_text = mcp_tool(
        make_event, "update_status", {"job_id": job["id"], "status": "accepted"}
    )
    _, reject_update, _, reject_text = mcp_tool(
        make_event, "update_status", {"job_id": job["id"], "status": "rejected"}
    )
    assert proposed_update["isError"] is True
    assert "accepted" in proposed_text
    assert accept_update["isError"] is True
    assert reject_update["isError"] is True
    assert "cannot set" in accept_text
    assert "cannot set" in reject_text


def test_ops_can_move_accepted_job_and_history_records_actors(make_event):
    job = _post(make_event)
    decide_job(job["id"], "accepted", actor="user")
    _, result, parsed, _ = mcp_tool(
        make_event,
        "update_status",
        {"job_id": job["id"], "status": "waiting_interview", "waiting_on": "hiring manager", "note": "loop booked"},
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    actors = [entry["actor"] for entry in detail["history"]]
    actions = [entry["action"] for entry in detail["history"]]
    assert result["isError"] is False
    assert parsed["status"] == "waiting_interview"
    assert parsed["waiting_on"] == "hiring manager"
    assert actors == ["ops", "user", "ops"]
    assert actions == ["created", "accepted", "status_updated"]
    assert all(entry["at"].endswith("Z") for entry in detail["history"])


def test_ops_cannot_move_rejected_job(make_event):
    job = _post(make_event)
    decide_job(job["id"], "rejected", actor="user")
    _, result, _, text = mcp_tool(make_event, "update_status", {"job_id": job["id"], "status": "closed"})
    assert result["isError"] is True
    assert "accepted" in text


def test_meetings_crud_and_upcoming_first(make_event):
    job = _post(make_event)
    decide_job(job["id"], "accepted", actor="user")
    past = mcp_tool(
        make_event,
        "add_meeting",
        {
            "job_id": job["id"],
            "start": "2020-01-01T10:00:00Z",
            "end": "2020-01-01T11:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Past screen",
            "link": "https://meet.example.com/past",
            "participants": ["Ada"],
        },
    )[2]
    later = mcp_tool(
        make_event,
        "add_meeting",
        {
            "job_id": job["id"],
            "start": "2099-06-02T10:00:00Z",
            "end": "2099-06-02T11:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Later loop",
        },
    )[2]
    sooner = mcp_tool(
        make_event,
        "add_meeting",
        {
            "job_id": job["id"],
            "start": "2099-06-01T10:00:00Z",
            "end": "2099-06-01T11:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Sooner loop",
        },
    )[2]
    listed = mcp_tool(make_event, "list_meetings")[2]["meetings"]
    assert [item["id"] for item in listed] == [sooner["id"], later["id"], past["id"]]

    updated = mcp_tool(
        make_event,
        "update_meeting",
        {"job_id": job["id"], "meeting_id": sooner["id"], "title": "Sooner loop updated"},
    )[2]
    cancelled = mcp_tool(
        make_event,
        "cancel_meeting",
        {"job_id": job["id"], "meeting_id": later["id"], "note": "reschedule"},
    )[2]
    remaining = mcp_tool(make_event, "list_meetings")[2]["meetings"]
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert updated["title"] == "Sooner loop updated"
    assert cancelled["cancelled"] is True
    assert later["id"] not in {item["id"] for item in remaining}
    assert any(entry["action"] == "meeting_added" and entry["actor"] == "ops" for entry in detail["history"])
    assert any(entry["action"] == "meeting_cancelled" for entry in detail["history"])


def test_meeting_link_must_be_http(make_event):
    job = _post(make_event)
    _, result, _, text = mcp_tool(
        make_event,
        "add_meeting",
        {
            "job_id": job["id"],
            "start": "2099-01-01T10:00:00Z",
            "end": "2099-01-01T11:00:00Z",
            "timezone": "UTC",
            "link": "javascript:alert(1)",
        },
    )
    assert result["isError"] is True
    assert "http" in text


def test_valid_user_mcp_token_is_accepted(make_event):
    response = mcp_call(make_event, "ping", token=MCP_TOKEN)
    assert response["statusCode"] == 200
    assert json.loads(response["body"])["result"] == {}
