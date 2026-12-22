import calendar
import html
from typing import Any
from urllib.parse import quote

from jobs.crypto import (
    COOKIE_NAME,
    LOGIN_CSRF_COOKIE,
    SESSION_TTL_SECONDS,
    clear_cookie_header,
    cookie_header,
    new_token,
    read_session,
    secrets_equal,
    sign_session,
)
from jobs.domain import (
    BOARD_COLUMNS,
    WAITING_STATUSES,
    AppError,
    calendar_view,
    decide_job,
    get_job,
    jobs_by_status,
)
from jobs.http import cookies_of, form_of, html_response, query_of, redirect
from jobs.secrets import user_secret
from jobs.urls import is_http_url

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

EVENT_LABELS = {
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
    "meeting": "Meeting",
    "meeting_cancelled": "Meeting cancelled",
}

CSS = """
:root { color-scheme: light; --bg:#f3efe6; --ink:#1d1a16; --muted:#6b6258; --card:#fffdf8; --line:#ddd4c6; --accent:#1f4d3a; --danger:#8a2b2b; }
* { box-sizing: border-box; }
body { margin:0; font: 15px/1.45 "Iowan Old Style", "Palatino Linotype", Palatino, serif; background:var(--bg); color:var(--ink); }
a { color: var(--accent); }
header { display:flex; justify-content:space-between; align-items:center; gap:16px; padding:16px 20px; border-bottom:1px solid var(--line); background:#efe8da; }
header h1 { margin:0; font-size:1.25rem; }
nav { display:flex; gap:14px; align-items:center; flex-wrap:wrap; }
main { padding:20px; }
.muted { color:var(--muted); }
.board { display:flex; gap:12px; overflow-x:auto; padding-bottom:12px; align-items:flex-start; }
.column { flex:0 0 260px; background:#e9e1d2; border:1px solid var(--line); border-radius:12px; min-height:180px; }
.column h2 { margin:0; padding:12px 12px 8px; font-size:0.95rem; display:flex; justify-content:space-between; }
.column .count { color:var(--muted); font-weight:normal; }
.cards { display:flex; flex-direction:column; gap:10px; padding:0 10px 12px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px; }
.card h3 { margin:0 0 4px; font-size:1rem; }
.meta { font-size:0.88rem; color:var(--muted); }
.badge { display:inline-block; margin-top:6px; padding:2px 8px; border-radius:999px; background:#dce8e1; color:#1f4d3a; font-size:0.78rem; }
.actions { display:flex; gap:8px; margin-top:8px; }
button, .button { appearance:none; border:0; border-radius:8px; padding:6px 10px; background:var(--accent); color:white; cursor:pointer; font:inherit; text-decoration:none; display:inline-block; }
button.danger { background:var(--danger); }
button.secondary, .button.secondary { background:#5c564c; }
form.inline { display:inline; }
details.rejected { margin-top:18px; background:#e9e1d2; border:1px solid var(--line); border-radius:12px; padding:10px 12px; }
details.rejected summary { cursor:pointer; font-weight:bold; }
.login { max-width:360px; margin:12vh auto; background:var(--card); padding:24px; border-radius:12px; border:1px solid var(--line); }
.login input[type=password] { width:100%; padding:8px; margin:8px 0 12px; font:inherit; }
.error { color:var(--danger); }
.cal-nav { display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; }
table.month { width:100%; border-collapse:collapse; background:var(--card); }
table.month th, table.month td { border:1px solid var(--line); vertical-align:top; width:14.28%; padding:6px; }
table.month th { height:auto; background:#efe8da; }
table.month td { height:110px; }
table.month td.other { background:#f7f3ea; color:var(--muted); }
table.month td.today { outline:2px solid var(--accent); outline-offset:-2px; }
.event { display:block; margin:3px 0; padding:3px 6px; border-radius:6px; font-size:0.75rem; text-decoration:none; color:inherit; }
.event-meeting { background:#d9e7f5; }
.event-meeting_cancelled { background:#ececec; text-decoration:line-through; }
.event-proposed { background:#efe6c9; }
.event-accepted { background:#dce8e1; }
.event-rejected, .event-declined { background:#f0d6d6; }
.event-applied { background:#d9e4f0; }
.event-waiting_confirmation, .event-waiting_hr, .event-waiting_interview, .event-waiting_decision { background:#f3e0c8; }
.event-offer { background:#d4edd8; }
.event-closed { background:#e4e0d8; }
.agenda { margin-top:24px; }
.agenda article { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 12px; margin:8px 0; }
.history { list-style:none; padding:0; }
.history li { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 12px; margin:8px 0; }
.legend { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0; }
"""


def handle_web(event: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    if path == "/login" and method == "GET":
        return _login_page()
    if path == "/login" and method == "POST":
        return _login_submit(event)
    session = _session(event)
    if path == "/logout" and method == "POST":
        if not session:
            return html_response(401, _page("Sign in required", "<p>Sign in required.</p>", session=None))
        if not _csrf_ok(session, form_of(event).get("csrf")):
            return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session=session))
        return redirect("/login", cookies=[clear_cookie_header(COOKIE_NAME)])
    if not session:
        if method == "GET":
            return redirect("/login")
        return html_response(401, _page("Sign in required", "<p>Sign in required.</p>", session=None))
    if path == "/" and method == "GET":
        return html_response(200, _board_page(session))
    if path == "/calendar" and method == "GET":
        try:
            return html_response(200, _calendar_page(session, query_of(event).get("month")))
        except AppError as exc:
            return html_response(exc.status, _page("Calendar", f"<p class='error'>{html.escape(exc.message)}</p>", session))
    if path.startswith("/jobs/") and method == "GET":
        job_id = path.split("/", 2)[2]
        if "/" in job_id:
            return html_response(404, _page("Not found", "<p>Not found.</p>", session))
        try:
            job = get_job(job_id)
        except AppError as exc:
            return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
        return html_response(200, _job_page(session, job))
    if path.startswith("/jobs/") and method == "POST":
        return _job_decision(event, session, path)
    return html_response(404, _page("Not found", "<p>Not found.</p>", session))


def _session(event: dict[str, Any]) -> dict[str, Any] | None:
    token = cookies_of(event).get(COOKIE_NAME)
    return read_session(user_secret(), token)


def _csrf_ok(session: dict[str, Any], provided: str | None) -> bool:
    return secrets_equal(provided, session.get("csrf"))


def _login_page(error: str = "", csrf: str | None = None) -> dict[str, Any]:
    token = csrf or new_token()
    body = f"""
    <div class="login">
      <h1>Jobs</h1>
      <p class="muted">Private job-search tracker</p>
      {"<p class='error'>" + html.escape(error) + "</p>" if error else ""}
      <form method="post" action="/login">
        <input type="hidden" name="csrf" value="{html.escape(token, quote=True)}">
        <label>Login secret<br><input type="password" name="secret" autocomplete="current-password" required></label>
        <button type="submit">Sign in</button>
      </form>
    </div>
    """
    return html_response(
        200 if not error else 401,
        _document("Sign in", body),
        cookies=[cookie_header(LOGIN_CSRF_COOKIE, token, max_age=3600)],
    )


def _login_submit(event: dict[str, Any]) -> dict[str, Any]:
    form = form_of(event)
    cookie_csrf = cookies_of(event).get(LOGIN_CSRF_COOKIE)
    if not secrets_equal(form.get("csrf"), cookie_csrf):
        return html_response(403, _document("Forbidden", "<div class='login'><p class='error'>Invalid CSRF token.</p></div>"))
    if not secrets_equal(form.get("secret"), user_secret()):
        return _login_page("Invalid login secret.", csrf=cookie_csrf)
    csrf = new_token()
    session_cookie = cookie_header(COOKIE_NAME, sign_session(user_secret(), csrf), max_age=SESSION_TTL_SECONDS)
    return redirect("/", cookies=[session_cookie, clear_cookie_header(LOGIN_CSRF_COOKIE)])


def _job_decision(event: dict[str, Any], session: dict[str, Any], path: str) -> dict[str, Any]:
    parts = path.strip("/").split("/")
    if len(parts) != 3 or parts[0] != "jobs" or parts[2] not in {"accept", "reject"}:
        return html_response(404, _page("Not found", "<p>Not found.</p>", session))
    form = form_of(event)
    if not _csrf_ok(session, form.get("csrf")):
        return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session))
    decision = "accepted" if parts[2] == "accept" else "rejected"
    try:
        decide_job(parts[1], decision, actor="user")
    except AppError as exc:
        return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
    return redirect("/")


def _board_page(session: dict[str, Any]) -> str:
    grouped = jobs_by_status()
    columns = []
    for status in BOARD_COLUMNS:
        jobs = grouped.get(status, [])
        cards = "".join(_job_card(job, session, show_actions=(status == "proposed")) for job in jobs) or "<p class='muted'>None</p>"
        columns.append(
            f"<section class='column' data-status='{html.escape(status)}'>"
            f"<h2>{html.escape(STATUS_LABELS[status])} <span class='count'>{len(jobs)}</span></h2>"
            f"<div class='cards'>{cards}</div></section>"
        )
    rejected = grouped.get("rejected", [])
    rejected_cards = "".join(_job_card(job, session, show_actions=False) for job in rejected) or "<p class='muted'>None</p>"
    body = f"""
    <p class="muted">Review proposed jobs, then track accepted applications across the board.</p>
    <div class="board">{''.join(columns)}</div>
    <details class="rejected">
      <summary>Rejected ({len(rejected)})</summary>
      <div class="cards">{rejected_cards}</div>
    </details>
    """
    return _page("Board", body, session)


def _job_card(job: dict[str, Any], session: dict[str, Any], show_actions: bool) -> str:
    bits = [f"<h3>{html.escape(job['title'])}</h3>", f"<div>{html.escape(job['company'])}</div>"]
    meta = " · ".join(html.escape(part) for part in (job.get("location"), job.get("salary")) if part)
    if meta:
        bits.append(f"<div class='meta'>{meta}</div>")
    if job.get("status") in WAITING_STATUSES and job.get("waiting_on"):
        bits.append(f"<div class='badge'>Waiting on {html.escape(job['waiting_on'])}</div>")
    bits.append(_safe_link(job.get("url"), "Job posting"))
    bits.append(f"<div><a href='/jobs/{quote(job['id'])}'>History and meetings</a></div>")
    if show_actions:
        csrf = html.escape(session["csrf"], quote=True)
        job_id = html.escape(job["id"], quote=True)
        bits.append(
            "<div class='actions'>"
            f"<form class='inline' method='post' action='/jobs/{job_id}/accept'>"
            f"<input type='hidden' name='csrf' value='{csrf}'><button type='submit'>Accept</button></form>"
            f"<form class='inline' method='post' action='/jobs/{job_id}/reject'>"
            f"<input type='hidden' name='csrf' value='{csrf}'><button class='danger' type='submit'>Reject</button></form>"
            "</div>"
        )
    return f"<article class='card' data-job-id='{html.escape(job['id'], quote=True)}'>{''.join(bits)}</article>"


def _calendar_page(session: dict[str, Any], month: str | None) -> str:
    view = calendar_view(month)
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(view["year"], view["month_number"])
    events_by_day: dict[str, list[dict[str, Any]]] = {}
    for event in view["events"]:
        events_by_day.setdefault(event.get("day") or event.get("at", "")[:10], []).append(event)
    rows = []
    for week in weeks:
        cells = []
        for day in week:
            iso = day.isoformat()
            classes = []
            if day.month != view["month_number"]:
                classes.append("other")
            if iso == view["today"]:
                classes.append("today")
            items = "".join(_calendar_event(event) for event in events_by_day.get(iso, []))
            class_attr = f" class='{' '.join(classes)}'" if classes else ""
            cells.append(f"<td{class_attr}><div class='meta'>{day.day}</div>{items}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    legend = "".join(
        f"<span class='event event-{html.escape(kind)}'>{html.escape(label)}</span>"
        for kind, label in EVENT_LABELS.items()
    )
    agenda = "".join(_agenda_item(event) for event in view["agenda"]) or "<p class='muted'>No upcoming events.</p>"
    month_label = html.escape(view["month"])
    body = f"""
    <div class="cal-nav">
      <a class="button secondary" href="/calendar?month={html.escape(view['prev_month'], quote=True)}">Previous</a>
      <h2>{month_label}</h2>
      <a class="button secondary" href="/calendar?month={html.escape(view['next_month'], quote=True)}">Next</a>
    </div>
    <div class="legend">{legend}</div>
    <table class="month">
      <thead><tr><th>Mon</th><th>Tue</th><th>Wed</th><th>Thu</th><th>Fri</th><th>Sat</th><th>Sun</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
    <section class="agenda">
      <h2>Upcoming agenda</h2>
      {agenda}
    </section>
    """
    return _page("Calendar", body, session)


def _calendar_event(event: dict[str, Any]) -> str:
    kind = event.get("type") or "proposed"
    label = event.get("title") or EVENT_LABELS.get(kind, kind)
    href = f"/jobs/{quote(str(event.get('job_id', '')))}"
    return (
        f"<a class='event event-{html.escape(kind)}' href='{html.escape(href, quote=True)}'>"
        f"{html.escape(label)}</a>"
    )


def _agenda_item(event: dict[str, Any]) -> str:
    kind = event.get("type") or "proposed"
    parts = [
        f"<span class='event event-{html.escape(kind)}'>{html.escape(EVENT_LABELS.get(kind, kind))}</span>",
        f"<strong>{html.escape(event.get('title') or '')}</strong>",
        f"<div class='meta'>{html.escape(_display_time(event.get('at')))} · {html.escape(event.get('company') or '')}</div>",
    ]
    if event.get("timezone"):
        parts.append(f"<div class='meta'>Timezone: {html.escape(event['timezone'])}</div>")
    if event.get("waiting_on"):
        parts.append(f"<div class='badge'>Waiting on {html.escape(event['waiting_on'])}</div>")
    participants = event.get("participants") or []
    if participants:
        parts.append("<div class='meta'>Participants: " + html.escape(", ".join(str(item) for item in participants)) + "</div>")
    if event.get("link"):
        parts.append(_safe_link(event.get("link"), "Meeting link"))
    parts.append(f"<div><a href='/jobs/{quote(str(event.get('job_id', '')))}'>Open job</a></div>")
    return f"<article>{''.join(parts)}</article>"


def _job_page(session: dict[str, Any], job: dict[str, Any]) -> str:
    waiting = ""
    if job.get("status") in WAITING_STATUSES and job.get("waiting_on"):
        waiting = f"<div class='badge'>Waiting on {html.escape(job['waiting_on'])}</div>"
    meetings = []
    for meeting in job.get("meetings") or []:
        status = "cancelled" if meeting.get("cancelled") else "scheduled"
        block = [
            f"<article class='card'><h3>{html.escape(meeting.get('title') or 'Meeting')}</h3>",
            f"<div class='meta'>{html.escape(_display_time(meeting.get('start')))} → {html.escape(_display_time(meeting.get('end')))} ({html.escape(meeting.get('timezone') or '')})</div>",
            f"<div class='badge'>{html.escape(status)}</div>",
        ]
        participants = meeting.get("participants") or []
        if participants:
            block.append("<div>Participants: " + html.escape(", ".join(participants)) + "</div>")
        if meeting.get("note"):
            block.append(f"<p>{html.escape(meeting['note'])}</p>")
        block.append(_safe_link(meeting.get("link"), "Meeting link"))
        block.append("</article>")
        meetings.append("".join(block))
    history = []
    for entry in job.get("history") or []:
        detail = entry.get("detail") or {}
        detail_text = ", ".join(f"{key}: {value}" for key, value in detail.items() if value not in ("", None, []))
        history.append(
            "<li>"
            f"<div><strong>{html.escape(entry.get('action') or '')}</strong> · {html.escape(entry.get('actor') or '')}</div>"
            f"<div class='meta'>{html.escape(_display_time(entry.get('at')))}</div>"
            f"<div>{html.escape(detail_text)}</div>"
            "</li>"
        )
    actions = ""
    if job.get("status") == "proposed":
        csrf = html.escape(session["csrf"], quote=True)
        job_id = html.escape(job["id"], quote=True)
        actions = (
            "<div class='actions'>"
            f"<form class='inline' method='post' action='/jobs/{job_id}/accept'>"
            f"<input type='hidden' name='csrf' value='{csrf}'><button type='submit'>Accept</button></form>"
            f"<form class='inline' method='post' action='/jobs/{job_id}/reject'>"
            f"<input type='hidden' name='csrf' value='{csrf}'><button class='danger' type='submit'>Reject</button></form>"
            "</div>"
        )
    body = f"""
    <p><a href="/">Back to board</a></p>
    <article class="card">
      <h2>{html.escape(job['title'])}</h2>
      <p>{html.escape(job['company'])}</p>
      <p class="meta">{html.escape(STATUS_LABELS.get(job['status'], job['status']))}</p>
      {waiting}
      <p class="meta">{html.escape(' · '.join(part for part in (job.get('location'), job.get('salary')) if part))}</p>
      <p>{html.escape(job.get('summary') or '')}</p>
      {_safe_link(job.get('url'), 'Job posting')}
      {actions}
    </article>
    <h2>Meetings</h2>
    {''.join(meetings) or "<p class='muted'>No meetings.</p>"}
    <h2>History</h2>
    <ul class="history">{''.join(history) or "<li class='muted'>No history.</li>"}</ul>
    """
    return _page(job["title"], body, session)


def _display_time(value: str | None) -> str:
    if not value:
        return ""
    text = value.replace("T", " ").replace("Z", " UTC")
    if "." in text:
        head, rest = text.split(".", 1)
        suffix = " UTC" if rest.endswith(" UTC") else ""
        return head + suffix
    return text


def _safe_link(url: str | None, label: str) -> str:
    if url and is_http_url(url):
        return f"<div><a href='{html.escape(url, quote=True)}' rel='noopener noreferrer'>{html.escape(label)}</a></div>"
    if url:
        return f"<div class='meta'>{html.escape(url)}</div>"
    return ""


def _page(title: str, body: str, session: dict[str, Any] | None) -> str:
    nav = ""
    if session:
        csrf = html.escape(session["csrf"], quote=True)
        nav = f"""
        <nav>
          <a href="/">Board</a>
          <a href="/calendar">Calendar</a>
          <form method="post" action="/logout">
            <input type="hidden" name="csrf" value="{csrf}">
            <button class="secondary" type="submit">Log out</button>
          </form>
        </nav>
        """
    header = f"<header><h1>Jobs</h1>{nav}</header>"
    return _document(title, header + f"<main>{body}</main>")


def _document(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>"
    )
