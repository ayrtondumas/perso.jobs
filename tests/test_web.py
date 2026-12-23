from urllib.parse import urlencode

from jobs.crypto import COOKIE_NAME
from jobs.clock import isoformat
from jobs.domain import add_meeting, decide_job, list_jobs, post_job, set_required_fields, update_status
from jobs.handler import handler
from jobs.keys import event_sk, job_sk, jobs_index_sk, tenant_pk
from jobs.store import get_store
from conftest import MCP_TOKEN, TEST_USER_ID, cookie_value, login


def _session_cookie(make_event):
    response, session = login(make_event)
    assert response["statusCode"] == 302
    assert session
    cookie = next(item for item in response["cookies"] if item.startswith(f"{COOKIE_NAME}="))
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    return session


def _csrf_from_html(body: str) -> str:
    marker = 'name="csrf" value="'
    start = body.index(marker) + len(marker)
    end = body.index('"', start)
    return body[start:end]


def test_login_page_offers_google_sign_in(make_event):
    page = handler(make_event("GET", "/login"), None)
    failed = handler(make_event("GET", "/login", query={"error": "cancelled"}), None)
    assert page["statusCode"] == 200
    assert "Sign in with Google" in page["body"]
    assert 'href="/auth/google/start"' in page["body"] or "href='/auth/google/start'" in page["body"]
    assert "Login secret" not in page["body"]
    assert 'action="/login"' in page["body"] or "action='/login'" in page["body"]
    assert 'href="/signup"' in page["body"] or "href='/signup'" in page["body"]
    assert "Create an account" in page["body"]
    assert 'type="password"' in page["body"] or "type='password'" in page["body"]
    assert failed["statusCode"] == 401
    assert "cancelled" in failed["body"].lower()
    assert cookie_value(failed, COOKIE_NAME) in {None, ""}


def test_website_rejects_missing_bad_cookie_and_ops_bearer(make_event):
    missing = handler(make_event("GET", "/"), None)
    suggested_missing = handler(make_event("GET", "/suggested"), None)
    proposed_missing = handler(make_event("GET", "/proposed"), None)
    calendar_missing = handler(make_event("GET", "/calendar"), None)
    bad = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}=not-a-session"]), None)
    suggested_bad = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}=not-a-session"]), None)
    proposed_bad = handler(make_event("GET", "/proposed", cookies=[f"{COOKIE_NAME}=not-a-session"]), None)
    bearer = handler(make_event("GET", "/", headers={"authorization": f"Bearer {MCP_TOKEN}"}), None)
    suggested_bearer = handler(
        make_event("GET", "/suggested", headers={"authorization": f"Bearer {MCP_TOKEN}"}),
        None,
    )
    proposed_bearer = handler(
        make_event("GET", "/proposed", headers={"authorization": f"Bearer {MCP_TOKEN}"}),
        None,
    )
    post = handler(make_event("POST", "/jobs/abc/accept", body="csrf=x"), None)
    assert missing["statusCode"] == 302
    assert missing["headers"]["location"] == "/login"
    assert suggested_missing["statusCode"] == 302
    assert suggested_missing["headers"]["location"] == "/login"
    assert proposed_missing["statusCode"] == 302
    assert proposed_missing["headers"]["location"] == "/login"
    assert calendar_missing["statusCode"] == 302
    assert calendar_missing["headers"]["location"] == "/login"
    assert bad["statusCode"] == 302
    assert suggested_bad["statusCode"] == 302
    assert suggested_bad["headers"]["location"] == "/login"
    assert proposed_bad["statusCode"] == 302
    assert proposed_bad["headers"]["location"] == "/login"
    assert bearer["statusCode"] == 302
    assert suggested_bearer["statusCode"] == 302
    assert proposed_bearer["statusCode"] == 302
    assert post["statusCode"] == 401


def test_csrf_required_on_accept_and_logout(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Role", "company": "Co", "url": "https://jobs.example.com/csrf"})
    accept_missing = handler(
        make_event("POST", f"/jobs/{job['id']}/accept", cookies=[f"{COOKIE_NAME}={session}"], body=""),
        None,
    )
    logout_bad = handler(
        make_event(
            "POST",
            "/logout",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": "wrong"}),
        ),
        None,
    )
    tokens_missing = handler(
        make_event("POST", "/tokens", cookies=[f"{COOKIE_NAME}={session}"], body=urlencode({"label": "bot"})),
        None,
    )
    assert accept_missing["statusCode"] == 403
    assert logout_bad["statusCode"] == 403
    assert tokens_missing["statusCode"] == 403


def test_user_can_accept_and_reject_from_website(make_event):
    session = _session_cookie(make_event)
    accepted = post_job({"title": "Accept me", "company": "Co", "url": "https://jobs.example.com/accept"})
    rejected = post_job({"title": "Reject me", "company": "Co", "url": "https://jobs.example.com/reject"})
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(board["body"])
    accept = handler(
        make_event(
            "POST",
            f"/jobs/{accepted['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    reject = handler(
        make_event(
            "POST",
            f"/jobs/{rejected['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    detail = handler(make_event("GET", f"/jobs/{accepted['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert accept["statusCode"] == 302
    assert reject["statusCode"] == 302
    assert "accepted" in detail["body"]
    assert "user" in detail["body"]


def test_homepage_renders_kanban_board(make_event):
    session = _session_cookie(make_event)
    proposed = post_job(
        {
            "title": "Board Role",
            "company": "Kanban Co",
            "url": "https://jobs.example.com/board",
            "location": "Remote",
            "salary": "100k",
        }
    )
    waiting = post_job({"title": "Waiting Role", "company": "Wait Co", "url": "https://jobs.example.com/wait"})
    rejected = post_job({"title": "Nope Role", "company": "No Co", "url": "https://jobs.example.com/nope"})
    decide_job(waiting["id"], "accepted", actor="user")
    update_status(
        {"job_id": waiting["id"], "status": "waiting_hr", "waiting_on": "recruiter", "note": "ping"},
        actor="ops",
    )
    decide_job(rejected["id"], "rejected", actor="user")
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = board["body"]
    assert board["statusCode"] == 200
    assert "text/html" in board["headers"]["content-type"]
    csp = board["headers"]["content-security-policy"]
    assert csp.startswith("default-src 'none'")
    assert "style-src 'self'" in csp
    assert "font-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "https:" not in csp
    assert board["headers"]["x-content-type-options"] == "nosniff"
    assert board["headers"]["x-frame-options"] == "DENY"
    assert "job-card" in body
    assert "button is-link" in body
    assert "<svg" in body
    assert "data-theme='light'" in body
    assert "/static/bulma.min.css" in body
    assert "class=\"board\"" in body
    assert "data-status='proposed'" not in body
    assert "id='status-proposed'" not in body
    assert "href='#status-proposed'" not in body
    assert "data-status='accepted'" in body
    assert "data-status='applied'" in body
    assert "data-status='interviewing'" in body
    assert "data-status='offer'" in body
    assert "data-status='waiting_hr'" not in body
    assert "data-status='waiting_confirmation'" not in body
    assert "data-status='waiting_interview'" not in body
    assert "data-status='waiting_decision'" not in body
    assert "To apply" in body
    assert "Interviewing" in body
    assert "Board Role" not in body
    assert "Kanban Co" not in body
    assert "Waiting Role" in body
    assert "Waiting HR" in body
    assert "status-pill" in body
    assert "Waiting on: recruiter" in body
    assert "History &amp; meetings" in body
    assert f"/jobs/{waiting['id']}" in body
    assert f"/jobs/{proposed['id']}" not in body
    assert "href=\"/suggested\"" in body or "href='/suggested'" in body
    assert "Suggested</span><span class=\"nav-count is-waiting\">1</span>" in body
    assert "Open the Suggested inbox" in body
    assert "Proposed" not in body
    assert "<details class=\"rejected\"" in body
    assert "Nope Role" in body
    assert "cdn" not in body.lower()


def test_proposed_redirects_to_suggested(make_event):
    logged_out = handler(make_event("GET", "/proposed"), None)
    session = _session_cookie(make_event)
    redirected = handler(make_event("GET", "/proposed", cookies=[f"{COOKIE_NAME}={session}"]), None)
    suggested = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert logged_out["statusCode"] == 302
    assert logged_out["headers"]["location"] == "/login"
    assert redirected["statusCode"] == 302
    assert redirected["headers"]["location"] == "/suggested"
    assert suggested["statusCode"] == 200
    assert "Suggested jobs" in suggested["body"]


def test_suggested_page_renders_review_cards_and_empty_state(make_event):
    session = _session_cookie(make_event)
    empty = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    job = post_job(
        {
            "title": "Review Role",
            "company": "Inbox Co",
            "url": "https://jobs.example.com/review",
            "location": "Remote",
            "salary": "120k",
            "summary": "Synthetic summary for the review inbox.",
            "source": "manual",
            "required_fields": [
                {"key": "passport_country", "label": "Passport country", "type": "text"},
                {
                    "key": "needs_sponsorship",
                    "label": "Needs sponsorship",
                    "type": "select",
                    "options": ["Yes", "No"],
                },
                {"key": "cover_note", "label": "Cover note", "type": "textarea", "prefill": "Hello team"},
            ],
        }
    )
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = page["body"]
    listed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert empty["statusCode"] == 200
    assert "No suggested jobs" in empty["body"]
    assert "Suggested</span><span class=\"nav-count is-empty\">0</span>" in empty["body"]
    assert "Proposed" not in empty["body"]
    assert page["statusCode"] == 200
    assert "Suggested jobs" in body
    assert listed["statusCode"] == 200
    assert "Review Role" in body
    assert "Inbox Co" in body
    assert "Remote" in body
    assert "120k" in body
    assert "Synthetic summary for the review inbox." in body
    assert "manual" in body
    assert "Job posting" in body
    assert "History &amp; meetings" in body
    assert "Passport country" in body
    assert "Needs sponsorship" in body
    assert "Cover note" in body
    assert "Hello team" in body
    assert "Accept" in body
    assert "Reject" in body
    assert "name='next' value='/suggested'" in body
    assert f"/jobs/{job['id']}/accept" in body
    assert f"/jobs/{job['id']}/reject" in body
    assert "Suggested</span><span class=\"nav-count is-waiting\">1</span>" in body
    assert "Proposed" not in body
    assert "cdn" not in body.lower()


def test_accept_and_reject_from_suggested_return_to_inbox(make_event):
    session = _session_cookie(make_event)
    accepted = post_job(
        {
            "title": "Accept Inbox Role",
            "company": "Co",
            "url": "https://jobs.example.com/accept-inbox",
            "required_fields": [
                {"key": "cover_note", "label": "Cover note", "type": "textarea"},
                {
                    "key": "start_window",
                    "label": "Start window",
                    "type": "select",
                    "options": ["Soon", "Later"],
                },
            ],
        }
    )
    rejected = post_job({"title": "Reject Inbox Role", "company": "Co", "url": "https://jobs.example.com/reject-inbox"})
    page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    missing_csrf = handler(
        make_event(
            "POST",
            f"/jobs/{accepted['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"next": "/suggested", "field_cover_note": "Hi", "field_start_window": "Soon"}),
        ),
        None,
    )
    invalid = handler(
        make_event(
            "POST",
            f"/jobs/{accepted['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "next": "/suggested", "field_cover_note": "Draft note"}),
        ),
        None,
    )
    accept = handler(
        make_event(
            "POST",
            f"/jobs/{accepted['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode(
                {
                    "csrf": csrf,
                    "next": "/suggested",
                    "field_cover_note": "Please consider me.",
                    "field_start_window": "Soon",
                }
            ),
        ),
        None,
    )
    reject = handler(
        make_event(
            "POST",
            f"/jobs/{rejected['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "next": "/suggested"}),
        ),
        None,
    )
    remaining = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    listed = list_jobs("accepted")
    assert missing_csrf["statusCode"] == 403
    assert invalid["statusCode"] == 400
    assert "Suggested jobs" in invalid["body"]
    assert "Draft note" in invalid["body"]
    assert "required" in invalid["body"].lower()
    assert accept["statusCode"] == 302
    assert accept["headers"]["location"] == "/suggested"
    assert reject["statusCode"] == 302
    assert reject["headers"]["location"] == "/suggested"
    assert "Accept Inbox Role" not in remaining["body"]
    assert "Reject Inbox Role" not in remaining["body"]
    assert "No suggested jobs" in remaining["body"]
    assert "Accept Inbox Role" in board["body"]
    assert listed["jobs"][0]["status"] == "accepted"


def test_calendar_shows_meetings_applied_and_status_events(make_event):
    session = _session_cookie(make_event)
    job = post_job({"title": "Calendar Role", "company": "Time Co", "url": "https://jobs.example.com/cal"})
    decide_job(job["id"], "accepted", actor="user")
    update_status({"job_id": job["id"], "status": "applied", "note": "sent"}, actor="ops")
    update_status(
        {"job_id": job["id"], "status": "waiting_interview", "waiting_on": "panel", "note": "booked"},
        actor="ops",
    )
    add_meeting(
        {
            "job_id": job["id"],
            "start": "2099-04-15T09:00:00Z",
            "end": "2099-04-15T10:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Panel interview",
            "link": "https://meet.example.com/panel",
            "participants": ["Sam", "Ri"],
        },
        actor="ops",
    )
    calendar = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"], query={"month": "2099-04"}),
        None,
    )
    current = handler(make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"]), None)
    body = calendar["body"]
    assert calendar["statusCode"] == 200
    assert "2099-04" in body
    assert "Previous" in body
    assert "Next" in body
    assert "month=2099-03" in body
    assert "month=2099-05" in body
    assert "Panel interview" in body
    assert "event-meeting" in body
    assert "Upcoming agenda" in body
    assert "Europe/Stockholm" in body
    assert "Sam, Ri" in body
    assert "https://meet.example.com/panel" in body
    assert "applied" in current["body"]
    assert "accepted" in current["body"]
    assert "waiting_interview" in current["body"]
    assert "event-applied" in current["body"]
    assert "Calendar Role" in current["body"]
    assert "Suggested: Calendar Role" not in current["body"]
    assert "Suggested: Calendar Role" not in body


def test_calendar_excludes_suggested_and_rejected_jobs(make_event):
    session = _session_cookie(make_event)
    suggested = post_job(
        {
            "title": "Suggested Calendar Role",
            "company": "Inbox Co",
            "url": "https://jobs.example.com/suggested-cal",
        }
    )
    set_required_fields(
        {
            "job_id": suggested["id"],
            "required_fields": [{"key": "cover_note", "label": "Cover note", "type": "text"}],
        }
    )
    add_meeting(
        {
            "job_id": suggested["id"],
            "start": "2099-04-16T09:00:00Z",
            "end": "2099-04-16T10:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Suggested interview",
        },
        actor="ops",
    )
    rejected = post_job(
        {
            "title": "Rejected Calendar Role",
            "company": "Skip Co",
            "url": "https://jobs.example.com/rejected-cal",
        }
    )
    decide_job(rejected["id"], "rejected", actor="user")
    accepted = post_job(
        {
            "title": "Accepted Calendar Role",
            "company": "Keep Co",
            "url": "https://jobs.example.com/accepted-cal",
        }
    )
    set_required_fields(
        {
            "job_id": accepted["id"],
            "required_fields": [{"key": "start_window", "label": "Start window", "type": "text"}],
        }
    )
    decide_job(
        accepted["id"],
        "accepted",
        actor="user",
        application_fields={"start_window": "Soon"},
    )
    applied = post_job(
        {
            "title": "Applied Calendar Role",
            "company": "Apply Co",
            "url": "https://jobs.example.com/applied-cal",
        }
    )
    decide_job(applied["id"], "accepted", actor="user")
    update_status({"job_id": applied["id"], "status": "applied", "note": "sent"}, actor="ops")
    direct = post_job(
        {
            "title": "Direct Applied Calendar Role",
            "company": "Mailbox Co",
            "url": "https://jobs.example.com/direct-cal",
            "already_applied": True,
        }
    )
    promoted = post_job(
        {
            "title": "Promoted Calendar Role",
            "company": "Promote Co",
            "url": "https://jobs.example.com/promoted-cal",
        }
    )
    promoted_applied = post_job(
        {
            "title": "Promoted Calendar Role",
            "company": "Promote Co",
            "url": "https://jobs.example.com/promoted-cal",
            "already_applied": True,
        }
    )
    later = post_job(
        {
            "title": "Interview Calendar Role",
            "company": "Panel Co",
            "url": "https://jobs.example.com/interview-cal",
        }
    )
    decide_job(later["id"], "accepted", actor="user")
    update_status({"job_id": later["id"], "status": "applied", "note": "sent"}, actor="ops")
    update_status(
        {"job_id": later["id"], "status": "waiting_interview", "waiting_on": "panel", "note": "booked"},
        actor="ops",
    )
    add_meeting(
        {
            "job_id": later["id"],
            "start": "2099-04-15T09:00:00Z",
            "end": "2099-04-15T10:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Accepted panel interview",
            "link": "https://meet.example.com/accepted-panel",
            "participants": ["Sam"],
        },
        actor="ops",
    )
    now = isoformat()
    get_store().put_item(
        {
            "pk": tenant_pk(TEST_USER_ID),
            "sk": event_sk(now[:10], now, "required-fields-accepted"),
            "id": "required-fields-accepted",
            "at": now,
            "day": now[:10],
            "type": "required_fields_updated",
            "job_id": accepted["id"],
            "job_title": accepted["title"],
            "company": accepted["company"],
            "title": "Required fields updated: Accepted Calendar Role",
            "status": "proposed",
        }
    )
    current = handler(make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"]), None)
    month = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"], query={"month": "2099-04"}),
        None,
    )
    current_body = current["body"]
    month_body = month["body"]
    assert current["statusCode"] == 200
    assert month["statusCode"] == 200
    assert "Suggested Calendar Role" not in current_body
    assert "Suggested Calendar Role" not in month_body
    assert "Suggested: Suggested Calendar Role" not in current_body
    assert "Suggested interview" not in current_body
    assert "Suggested interview" not in month_body
    assert "Rejected Calendar Role" not in current_body
    assert "Rejected Calendar Role" not in month_body
    assert "Rejected: Rejected Calendar Role" not in current_body
    assert "Required fields updated: Accepted Calendar Role" not in current_body
    assert "Suggested: Accepted Calendar Role" not in current_body
    assert "Suggested: Applied Calendar Role" not in current_body
    assert "Suggested: Promoted Calendar Role" not in current_body
    assert "Suggested: Interview Calendar Role" not in current_body
    assert "Accepted Calendar Role" in current_body
    assert "Accepted: Accepted Calendar Role" in current_body
    assert "Applied Calendar Role" in current_body
    assert "Applied: Applied Calendar Role" in current_body
    assert "Direct Applied Calendar Role" in current_body
    assert "Applied: Direct Applied Calendar Role" in current_body
    assert "Promoted Calendar Role" in current_body
    assert "Applied: Promoted Calendar Role" in current_body
    assert "Interview Calendar Role" in current_body
    assert "Waiting interview: Interview Calendar Role" in current_body
    assert "Accepted panel interview" in current_body
    assert "Accepted panel interview" in month_body
    assert "event-meeting" in month_body
    assert "Upcoming agenda" in current_body
    assert "Upcoming agenda" in month_body
    assert direct["status"] == "applied"
    assert promoted["status"] == "proposed"
    assert promoted_applied["status"] == "applied"
    assert promoted_applied["migrated"] is True


def test_html_escapes_job_text_and_blocks_unsafe_links(make_event):
    session = _session_cookie(make_event)
    job = post_job(
        {
            "title": "<script>alert(1)</script>",
            "company": "Co & Sons",
            "url": "https://jobs.example.com/xss",
            "summary": "<img src=x onerror=alert(1)>",
        }
    )
    store = get_store()
    meta = store.get_item(tenant_pk(TEST_USER_ID), job_sk(job["id"]))
    meta["url"] = "javascript:alert(1)"
    store.put_item(meta)
    index = store.get_item(tenant_pk(TEST_USER_ID), jobs_index_sk(meta["created_at"], job["id"]))
    index["url"] = "javascript:alert(1)"
    store.put_item(index)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    suggested = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    assert "<script>alert(1)</script>" not in board["body"]
    assert "<script>alert(1)</script>" not in suggested["body"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in suggested["body"]
    assert "Co &amp; Sons" in suggested["body"]
    assert "javascript:alert(1)" in suggested["body"]
    assert "href='javascript:alert(1)'" not in suggested["body"]
    assert "Suggested" in detail["body"]
    assert ">proposed<" not in detail["body"]
    assert "<img src=x onerror=alert(1)>" not in detail["body"]
    assert "&lt;img src=x onerror=alert(1)&gt;" in detail["body"]


def test_pages_include_mobile_viewport_and_responsive_layout(make_event):
    login_page = handler(make_event("GET", "/login"), None)
    login_body = login_page["body"]
    session = _session_cookie(make_event)
    job = post_job(
        {
            "title": "Mobile Role With A Very Long Title That Should Wrap Cleanly",
            "company": "Narrow Screen Company",
            "url": "https://jobs.example.com/very/long/path/that/should/wrap/on/phones",
            "location": "Stockholm",
            "salary": "Competitive",
            "summary": "A long summary that should wrap instead of forcing horizontal overflow on a phone.",
        }
    )
    decide_job(job["id"], "accepted", actor="user")
    update_status({"job_id": job["id"], "status": "applied", "note": "sent"}, actor="ops")
    add_meeting(
        {
            "job_id": job["id"],
            "start": "2099-04-15T09:00:00Z",
            "end": "2099-04-15T10:00:00Z",
            "timezone": "Europe/Stockholm",
            "title": "Mobile interview",
            "link": "https://meet.example.com/mobile",
            "participants": ["Alex"],
        },
        actor="ops",
    )
    proposed = post_job(
        {
            "title": "Proposed Mobile Role",
            "company": "Touch Co",
            "url": "https://jobs.example.com/proposed-mobile",
        }
    )
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    suggested_page = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    calendar = handler(
        make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"], query={"month": "2099-04"}),
        None,
    )
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    css = handler(make_event("GET", "/static/app.css"), None)
    pages = (login_body, board["body"], suggested_page["body"], calendar["body"], detail["body"])
    for body in pages:
        assert "name='viewport'" in body
        assert "width=device-width, initial-scale=1" in body
        assert "href='/static/bulma.min.css'" in body
        assert "href='/static/app.css'" in body
        assert "data-theme='light'" in body
        assert "button" in body or "card" in body
        assert "<style>" not in body
        assert "cdn" not in body.lower()
        assert "https://cdn" not in body.lower()
        assert "unsafe-inline" not in body
    stylesheet = css["body"]
    assert css["statusCode"] == 200
    assert "@media (max-width: 800px)" in stylesheet
    assert "min-height: var(--tap)" in stylesheet
    assert "--tap: 44px" in stylesheet
    assert "overflow-wrap: anywhere" in stylesheet
    assert "overflow-x: hidden" in stylesheet
    assert "header nav a, header nav button" in stylesheet
    assert "font-size: 16px" in stylesheet
    assert "Mingzat" in stylesheet
    assert "--primary: #8c58b6;" in stylesheet
    assert "gap: 0.45rem" in stylesheet
    assert "display: inline-flex" in stylesheet
    assert ".nav-tabs .button.is-selected .nav-count" in stylesheet
    assert "background: rgba(255, 255, 255, 0.22)" in stylesheet
    assert "background: var(--indigo-soft)" in stylesheet
    assert "grid-template-columns: 1fr 1fr" in stylesheet
    assert "Sign in with Google" in login_body
    assert "/auth/google/start" in login_body
    assert "class='status-jumps'" in board["body"]
    assert "href='#status-proposed'" not in board["body"]
    assert "id='status-proposed'" not in board["body"]
    assert "href='#status-accepted'" in board["body"]
    assert "id=\"status-rejected\"" in board["body"] or "id='status-rejected'" in board["body"]
    assert "Proposed Mobile Role" not in board["body"]
    assert "Proposed Mobile Role" in suggested_page["body"]
    assert f"/jobs/{proposed['id']}" in suggested_page["body"]
    assert "Suggested jobs" in suggested_page["body"]
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in stylesheet
    assert "grid-template-columns: 1fr" in stylesheet
    assert "word-break: normal" in stylesheet
    assert "overflow-wrap: break-word" in stylesheet
    assert "class=\"month-wrap\"" in calendar["body"]
    assert "day-events" in calendar["body"]
    assert "day-dots" in calendar["body"]
    assert "Mobile interview" in calendar["body"]
    assert "Upcoming agenda" in calendar["body"]
    assert "job-detail" in detail["body"]
    assert "back-link" in detail["body"]
    assert "https://jobs.example.com/very/long/path/that/should/wrap/on/phones" in detail["body"]


def test_logout_clears_session(make_event):
    session = _session_cookie(make_event)
    board = handler(make_event("GET", "/", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(board["body"])
    response = handler(
        make_event(
            "POST",
            "/logout",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    assert response["statusCode"] == 302
    assert response["headers"]["location"] == "/login"
    cleared = next(item for item in response["cookies"] if item.startswith(f"{COOKIE_NAME}="))
    assert "Max-Age=0" in cleared
