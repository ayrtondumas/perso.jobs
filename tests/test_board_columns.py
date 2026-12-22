from jobs.crypto import COOKIE_NAME
from jobs.domain import STATUSES, decide_job, list_jobs, post_job, update_status
from jobs.handler import handler
from conftest import MCP_TOKEN, login, mcp_tool


EXPECTED_STATUSES = (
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

COLUMN_FOR_STATUS = {
    "accepted": "accepted",
    "applied": "applied",
    "waiting_confirmation": "applied",
    "waiting_hr": "applied",
    "waiting_interview": "interviewing",
    "waiting_decision": "interviewing",
    "offer": "offer",
}

PILL_LABELS = {
    "waiting_confirmation": "Waiting confirmation",
    "waiting_hr": "Waiting HR",
    "waiting_interview": "Waiting interview",
    "waiting_decision": "Waiting decision",
}


def _session_cookie(make_event):
    response, session = login(make_event)
    assert response["statusCode"] == 302
    assert session
    return session


def _job_in_status(title: str, url: str, status: str, waiting_on: str = "recruiter"):
    job = post_job({"title": title, "company": "Board Co", "url": url})
    if status == "rejected":
        decide_job(job["id"], "rejected", actor="user")
        return job
    decide_job(job["id"], "accepted", actor="user")
    if status == "accepted":
        return job
    payload = {"job_id": job["id"], "status": status, "note": "moved"}
    if status.startswith("waiting_"):
        payload["waiting_on"] = waiting_on
    update_status(payload, actor="ops")
    return job


def _board_columns(body: str) -> dict[str, str]:
    board = body.split('<div class="board">', 1)[1].split("<details", 1)[0]
    columns = {}
    parts = board.split("data-status='")
    for part in parts[1:]:
        column_id, rest = part.split("'", 1)
        columns[column_id] = rest
    return columns


def test_board_requires_session_and_refuses_mcp_bearer(make_event):
    missing = handler(make_event("GET", "/"), None)
    bearer = handler(make_event("GET", "/", headers={"authorization": f"Bearer {MCP_TOKEN}"}), None)
    assert missing["statusCode"] == 302
    assert missing["headers"]["location"] == "/login"
    assert bearer["statusCode"] == 302
    assert bearer["headers"]["location"] == "/login"


def test_active_statuses_render_in_four_board_columns(make_event):
    session = _session_cookie(make_event)
    jobs = {
        "accepted": _job_in_status("To Apply Role", "https://jobs.example.com/to-apply", "accepted"),
        "applied": _job_in_status("Applied Role", "https://jobs.example.com/applied-col", "applied"),
        "waiting_confirmation": _job_in_status(
            "Confirm Role",
            "https://jobs.example.com/confirm-col",
            "waiting_confirmation",
            "portal",
        ),
        "waiting_hr": _job_in_status("HR Role", "https://jobs.example.com/hr-col", "waiting_hr", "hr"),
        "waiting_interview": _job_in_status(
            "Interview Role",
            "https://jobs.example.com/interview-col",
            "waiting_interview",
            "panel",
        ),
        "waiting_decision": _job_in_status(
            "Decision Role",
            "https://jobs.example.com/decision-col",
            "waiting_decision",
            "hiring manager",
        ),
        "offer": _job_in_status("Offer Role", "https://jobs.example.com/offer-col", "offer"),
    }
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = board["body"]
    columns = _board_columns(body)
    assert board["statusCode"] == 200
    assert list(columns) == ["accepted", "applied", "interviewing", "offer"]
    assert "To apply" in body
    assert "Interviewing" in body
    assert "data-status='waiting_confirmation'" not in body
    assert "data-status='waiting_hr'" not in body
    assert "data-status='waiting_interview'" not in body
    assert "data-status='waiting_decision'" not in body
    assert "data-status='declined'" not in body
    assert "data-status='closed'" not in body
    for status, job in jobs.items():
        column_id = COLUMN_FOR_STATUS[status]
        column_html = columns[column_id]
        assert job["title"] in column_html
        for other_id, other_html in columns.items():
            if other_id != column_id:
                assert job["title"] not in other_html
        listed = list_jobs(status)
        assert listed["jobs"][0]["status"] == status
        assert listed["jobs"][0]["id"] == job["id"]


def test_grouped_columns_show_substatus_pills_without_redundant_labels(make_event):
    session = _session_cookie(make_event)
    accepted = _job_in_status("Accepted Quiet Role", "https://jobs.example.com/quiet-accepted", "accepted")
    applied = _job_in_status("Applied Quiet Role", "https://jobs.example.com/quiet-applied", "applied")
    offer = _job_in_status("Offer Quiet Role", "https://jobs.example.com/quiet-offer", "offer")
    waiting = {
        status: _job_in_status(
            f"{label} Role",
            f"https://jobs.example.com/pill-{status}",
            status,
            "owner",
        )
        for status, label in PILL_LABELS.items()
    }
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    columns = _board_columns(board["body"])
    accepted_card = columns["accepted"]
    applied_card = columns["applied"]
    interviewing_card = columns["interviewing"]
    offer_card = columns["offer"]
    assert accepted["title"] in accepted_card
    assert "status-pill" not in accepted_card
    assert applied["title"] in applied_card
    assert offer["title"] in offer_card
    assert "status-pill" not in offer_card
    for status, job in waiting.items():
        column_html = columns[COLUMN_FOR_STATUS[status]]
        assert job["title"] in column_html
        assert PILL_LABELS[status] in column_html
        assert "status-pill" in column_html
        assert "Waiting on: owner" in column_html
    assert "Waiting confirmation" in applied_card
    assert "Waiting HR" in applied_card
    assert "Waiting interview" in interviewing_card
    assert "Waiting decision" in interviewing_card
    applied_quiet = applied_card.split(applied["title"], 1)[1].split("job-card", 1)[0]
    assert "status-pill" not in applied_quiet
    assert "Applied Quiet Role" in applied_card


def test_status_jumps_match_four_columns_and_keep_archived_views(make_event):
    session = _session_cookie(make_event)
    rejected = _job_in_status("Rejected Archive Role", "https://jobs.example.com/arch-rejected", "rejected")
    declined = _job_in_status("Declined Archive Role", "https://jobs.example.com/arch-declined", "declined")
    closed = _job_in_status("Closed Archive Role", "https://jobs.example.com/arch-closed", "closed")
    _job_in_status("Applied Jump Role", "https://jobs.example.com/jump-applied", "applied")
    _job_in_status(
        "HR Jump Role",
        "https://jobs.example.com/jump-hr",
        "waiting_hr",
        "hr",
    )
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = board["body"]
    jumps = body.split("class='status-jumps'", 1)[1].split("</nav>", 1)[0]
    assert "href='#status-accepted'" in jumps
    assert "href='#status-applied'" in jumps
    assert "href='#status-interviewing'" in jumps
    assert "href='#status-offer'" in jumps
    assert "href='#status-rejected'" in jumps
    assert "href='#status-declined'" in jumps
    assert "href='#status-closed'" in jumps
    assert "href='#status-waiting_hr'" not in jumps
    assert "href='#status-waiting_confirmation'" not in jumps
    assert "href='#status-waiting_interview'" not in jumps
    assert "href='#status-waiting_decision'" not in jumps
    assert "To apply" in jumps
    assert "Applied" in jumps
    assert "Interviewing" in jumps
    assert "Offer" in jumps
    assert "Rejected" in jumps
    assert "Declined" in jumps
    assert "Closed" in jumps
    assert "<details class=\"rejected\" id='status-rejected'>" in body
    assert "<details class=\"archived\" id='status-declined'>" in body
    assert "<details class=\"archived\" id='status-closed'>" in body
    assert rejected["title"] in body
    assert declined["title"] in body
    assert closed["title"] in body
    columns = _board_columns(body)
    for title in (rejected["title"], declined["title"], closed["title"]):
        for column_html in columns.values():
            assert title not in column_html


def test_backend_and_mcp_statuses_are_unchanged(make_event):
    assert STATUSES == EXPECTED_STATUSES
    job = post_job({"title": "MCP Status Role", "company": "MCP Co", "url": "https://jobs.example.com/mcp-status"})
    decide_job(job["id"], "accepted", actor="user")
    for status in (
        "applied",
        "waiting_confirmation",
        "waiting_hr",
        "waiting_interview",
        "waiting_decision",
        "offer",
        "declined",
        "closed",
    ):
        arguments = {"job_id": job["id"], "status": status, "note": "keep status"}
        if status.startswith("waiting_"):
            arguments["waiting_on"] = "team"
        _, result, parsed, _ = mcp_tool(make_event, "update_status", arguments)
        listed = mcp_tool(make_event, "list_jobs", {"status": status})[2]
        assert result["isError"] is False
        assert parsed["status"] == status
        assert listed["jobs"][0]["status"] == status
        assert listed["jobs"][0]["id"] == job["id"]
    unknown = mcp_tool(make_event, "update_status", {"job_id": job["id"], "status": "interviewing"})
    assert unknown[1]["isError"] is True
    assert "unknown status" in unknown[3]
