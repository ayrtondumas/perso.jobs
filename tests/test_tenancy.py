from jobs.crypto import COOKIE_NAME
from jobs.domain import get_job, list_jobs, post_job
from jobs.handler import handler
from jobs.tenant import reset_user_id, set_user_id
from conftest import login, mcp_tool, seed_mcp_token

USER_A = "google-sub-user-a"
USER_B = "google-sub-user-b"
TOKEN_A = "jt_user-a-mcp-token-32bytes-ok"
TOKEN_B = "jt_user-b-mcp-token-32bytes-ok"
SHARED_URL = "https://jobs.example.com/shared-role"


def _as_user(user_id):
    return set_user_id(user_id)


def test_two_users_can_track_the_same_url_on_mcp_and_website(make_event):
    seed_mcp_token(USER_A, TOKEN_A, "token-a", "A")
    seed_mcp_token(USER_B, TOKEN_B, "token-b", "B")
    posted_a = mcp_tool(
        make_event,
        "post_job",
        {"title": "Role A", "company": "Alpha", "url": SHARED_URL},
        token=TOKEN_A,
    )[2]
    posted_b = mcp_tool(
        make_event,
        "post_job",
        {"title": "Role B", "company": "Beta", "url": SHARED_URL},
        token=TOKEN_B,
    )[2]
    listed_a = mcp_tool(make_event, "list_jobs", token=TOKEN_A)[2]
    listed_b = mcp_tool(make_event, "list_jobs", token=TOKEN_B)[2]
    missing = mcp_tool(make_event, "get_job", {"job_id": posted_a["id"]}, token=TOKEN_B)
    session_a = login(make_event, user_id=USER_A, email="a@example.com", name="User A")[1]
    session_b = login(make_event, user_id=USER_B, email="b@example.com", name="User B")[1]
    board_a = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session_a}"]), None)
    board_b = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session_b}"]), None)
    detail_cross = handler(
        make_event("GET", f"/jobs/{posted_a['id']}", cookies=[f"{COOKIE_NAME}={session_b}"]),
        None,
    )
    assert posted_a["id"] != posted_b["id"]
    assert posted_a["duplicate"] is False
    assert posted_b["duplicate"] is False
    assert [job["id"] for job in listed_a["jobs"]] == [posted_a["id"]]
    assert [job["id"] for job in listed_b["jobs"]] == [posted_b["id"]]
    assert missing[1]["isError"] is True
    assert "Role A" in board_a["body"]
    assert "Role B" not in board_a["body"]
    assert "Role B" in board_b["body"]
    assert "Role A" not in board_b["body"]
    assert detail_cross["statusCode"] == 404
    assert "User A" in board_a["body"]
    assert "User B" in board_b["body"]


def test_domain_reads_are_partition_scoped(make_event):
    token_a = _as_user(USER_A)
    try:
        job_a = post_job({"title": "Only A", "company": "A Co", "url": "https://jobs.example.com/only-a"})
    finally:
        reset_user_id(token_a)
    token_b = _as_user(USER_B)
    try:
        listed = list_jobs()
        try:
            get_job(job_a["id"])
            found = True
        except Exception:
            found = False
    finally:
        reset_user_id(token_b)
    assert listed["jobs"] == []
    assert found is False
