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
    AppError,
    FieldValidationError,
    calendar_view,
    decide_job,
    get_job,
    jobs_by_status,
    update_application_fields,
)
from jobs.http import cookies_of, form_of, html_response, query_of, redirect
from jobs.icons import icon
from jobs.secrets import user_secret
from jobs.static_assets import handle_static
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

STATUS_TONE = {
    "proposed": "pui-warn",
    "accepted": "pui-success",
    "rejected": "pui-error",
    "applied": "pui-theme",
    "waiting_confirmation": "pui-warn",
    "waiting_hr": "pui-warn",
    "waiting_interview": "pui-warn",
    "waiting_decision": "pui-warn",
    "offer": "pui-success",
    "declined": "pui-error",
    "closed": "pui-muted",
    "meeting": "pui-theme",
    "meeting_cancelled": "pui-muted",
}


def handle_web(event: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    if path == "/static" or path.startswith("/static/"):
        return handle_static(method, path)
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
        return _job_post(event, session, path)
    return html_response(404, _page("Not found", "<p>Not found.</p>", session))


def _session(event: dict[str, Any]) -> dict[str, Any] | None:
    token = cookies_of(event).get(COOKIE_NAME)
    return read_session(user_secret(), token)


def _csrf_ok(session: dict[str, Any], provided: str | None) -> bool:
    return secrets_equal(provided, session.get("csrf"))


def _login_page(error: str = "", csrf: str | None = None) -> dict[str, Any]:
    token = csrf or new_token()
    body = f"""
    <div class="login-shell">
      <div class="pui-card login">
        <div class="pui-card-content">
          <div class="brand">
            <span class="brand-mark">{icon("briefcase", 18)}</span>
            <h1>Jobs</h1>
          </div>
          <p class="muted">Private job-search tracker</p>
          {"<p class='error'>" + html.escape(error) + "</p>" if error else ""}
          <form method="post" action="/login">
            <input type="hidden" name="csrf" value="{html.escape(token, quote=True)}">
            <label class="pui-field-group">
              <span>Login secret</span>
              <input class="pui-input" type="password" name="secret" autocomplete="current-password" required>
            </label>
            <button class="pui-btn pui-solid pui-theme" type="submit">{icon("lock")} Sign in</button>
          </form>
        </div>
      </div>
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


def _job_post(event: dict[str, Any], session: dict[str, Any], path: str) -> dict[str, Any]:
    parts = path.strip("/").split("/")
    if len(parts) != 3 or parts[0] != "jobs" or parts[2] not in {"accept", "reject", "fields"}:
        return html_response(404, _page("Not found", "<p>Not found.</p>", session))
    form = form_of(event)
    if not _csrf_ok(session, form.get("csrf")):
        return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session))
    job_id = parts[1]
    action = parts[2]
    submitted = _application_fields_from_form(form)
    return_to = _safe_return_path(form.get("next"), job_id)
    if action == "fields":
        try:
            update_application_fields(job_id, submitted, actor="user")
        except FieldValidationError as exc:
            return _render_job_form_error(session, job_id, return_to, exc, submitted, editing=True)
        except AppError as exc:
            return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
        return redirect(f"/jobs/{quote(job_id)}")
    decision = "accepted" if action == "accept" else "rejected"
    try:
        decide_job(job_id, decision, actor="user", application_fields=submitted if decision == "accepted" else None)
    except FieldValidationError as exc:
        return _render_job_form_error(session, job_id, return_to, exc, submitted, editing=False)
    except AppError as exc:
        return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
    return redirect("/")


def _application_fields_from_form(form: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, value in form.items():
        if key.startswith("field_"):
            values[key[6:]] = value
    return values


def _safe_return_path(value: str | None, job_id: str) -> str:
    if value == "/":
        return "/"
    detail = f"/jobs/{job_id}"
    if value == detail:
        return detail
    return detail


def _render_job_form_error(
    session: dict[str, Any],
    job_id: str,
    return_to: str,
    exc: FieldValidationError,
    submitted: dict[str, Any],
    *,
    editing: bool,
) -> dict[str, Any]:
    draft = dict(exc.values)
    draft.update({key: submitted[key] for key in submitted})
    try:
        if return_to == "/" and not editing:
            return html_response(
                400,
                _board_page(
                    session,
                    error_job_id=job_id,
                    error_message=exc.message,
                    draft_fields=draft,
                    field_errors=exc.errors,
                ),
            )
        job = get_job(job_id)
    except AppError as load_exc:
        return html_response(load_exc.status, _page("Job", f"<p class='error'>{html.escape(load_exc.message)}</p>", session))
    return html_response(
        400,
        _job_page(
            session,
            job,
            error_message=exc.message,
            draft_fields=draft,
            field_errors=exc.errors,
            editing=editing or job.get("status") == "proposed",
        ),
    )


def _status_jumps(grouped: dict[str, list[dict[str, Any]]]) -> str:
    links = []
    for status in BOARD_COLUMNS:
        count = len(grouped.get(status, []))
        tone = STATUS_TONE.get(status, "pui-muted")
        links.append(
            f"<a class='pui-chip pui-soft {tone} pui-rounded-full' href='#status-{html.escape(status)}'>"
            f"{html.escape(STATUS_LABELS[status])} <span class='count'>{count}</span></a>"
        )
    rejected_count = len(grouped.get("rejected", []))
    links.append(
        f"<a class='pui-chip pui-soft pui-error pui-rounded-full' href='#status-rejected'>"
        f"Rejected <span class='count'>{rejected_count}</span></a>"
    )
    return f"<nav class='status-jumps' aria-label='Jump to status'>{''.join(links)}</nav>"


def _board_page(
    session: dict[str, Any],
    error_job_id: str | None = None,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
) -> str:
    grouped = jobs_by_status()
    columns = []
    for status in BOARD_COLUMNS:
        jobs = grouped.get(status, [])
        cards = "".join(
            _job_card(
                job,
                session,
                show_actions=(status == "proposed"),
                error_message=error_message if job.get("id") == error_job_id else "",
                draft_fields=draft_fields if job.get("id") == error_job_id else None,
                field_errors=field_errors if job.get("id") == error_job_id else None,
            )
            for job in jobs
        ) or "<p class='muted'>None</p>"
        columns.append(
            f"<section class='column' id='status-{html.escape(status)}' data-status='{html.escape(status)}'>"
            f"<h2><span>{html.escape(STATUS_LABELS[status])}</span>"
            f"<span class='pui-badge pui-soft {STATUS_TONE.get(status, 'pui-muted')} pui-rounded-full count'>{len(jobs)}</span></h2>"
            f"<div class='cards'>{cards}</div></section>"
        )
    rejected = grouped.get("rejected", [])
    rejected_cards = "".join(_job_card(job, session, show_actions=False) for job in rejected) or "<p class='muted'>None</p>"
    body = f"""
    <p class="muted page-lead">Review proposed jobs, then track accepted applications across the board.</p>
    {_status_jumps(grouped)}
    <div class="board">{''.join(columns)}</div>
    <details class="rejected" id="status-rejected">
      <summary>{icon("x")} Rejected ({len(rejected)})</summary>
      <div class="cards">{rejected_cards}</div>
    </details>
    """
    return _page("Board", body, session)


def _job_card(
    job: dict[str, Any],
    session: dict[str, Any],
    show_actions: bool,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
) -> str:
    bits = [
        "<div class='pui-card-content'>",
        f"<h3>{html.escape(job['title'])}</h3>",
        f"<div class='company'>{icon('building')} {html.escape(job['company'])}</div>",
    ]
    meta_bits = []
    if job.get("location"):
        meta_bits.append(f"<span>{icon('map-pin')} {html.escape(job['location'])}</span>")
    if job.get("salary"):
        meta_bits.append(f"<span>{icon('banknote')} {html.escape(job['salary'])}</span>")
    if meta_bits:
        bits.append(f"<div class='meta'>{''.join(meta_bits)}</div>")
    if job.get("waiting_on"):
        bits.append(
            f"<div><span class='pui-chip pui-soft pui-warn'>{icon('clock')} Waiting on {html.escape(job['waiting_on'])}</span></div>"
        )
    bits.append(_safe_link(job.get("url"), "Job posting"))
    bits.append(
        f"<div><a class='card-link' href='/jobs/{quote(job['id'])}'>{icon('history')} History and meetings</a></div>"
    )
    if show_actions:
        bits.append(
            _decision_forms(
                job,
                session,
                return_to="/",
                compact=True,
                error_message=error_message,
                draft_fields=draft_fields,
                field_errors=field_errors,
            )
        )
    bits.append("</div>")
    return (
        f"<article class='pui-card job-card card' data-job-id='{html.escape(job['id'], quote=True)}'>"
        f"{''.join(bits)}</article>"
    )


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
            day_events = events_by_day.get(iso, [])
            items = "".join(_calendar_event(event) for event in day_events)
            class_attr = f" class='{' '.join(classes)}'" if classes else ""
            cells.append(
                f"<td{class_attr}><div class='day-num'>{day.day}</div>"
                f"<div class='day-events'>{items}</div>{_calendar_dots(day_events)}</td>"
            )
        rows.append("<tr>" + "".join(cells) + "</tr>")
    legend = "".join(
        f"<span class='event event-{html.escape(kind)}'>{html.escape(label)}</span>"
        for kind, label in EVENT_LABELS.items()
    )
    agenda = "".join(_agenda_item(event) for event in view["agenda"]) or "<p class='muted'>No upcoming events.</p>"
    month_label = html.escape(view["month"])
    body = f"""
    <div class="cal-nav">
      <a class="pui-btn pui-outline pui-surface" href="/calendar?month={html.escape(view['prev_month'], quote=True)}">{icon("chevron-left")} Previous</a>
      <h2>{month_label}</h2>
      <a class="pui-btn pui-outline pui-surface" href="/calendar?month={html.escape(view['next_month'], quote=True)}">Next {icon("chevron-right")}</a>
    </div>
    <div class="legend">{legend}</div>
    <div class="month-wrap">
      <table class="month">
        <thead><tr><th>Mon</th><th>Tue</th><th>Wed</th><th>Thu</th><th>Fri</th><th>Sat</th><th>Sun</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
    <section class="agenda">
      <h2 class="section-title">{icon("calendar", 18)} Upcoming agenda</h2>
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


def _calendar_dots(events: list[dict[str, Any]]) -> str:
    if not events:
        return "<div class='day-dots' aria-hidden='true'></div>"
    dots = "".join(
        f"<span class='dot event-{html.escape(event.get('type') or 'proposed')}'></span>"
        for event in events[:3]
    )
    count = f"<span class='dot-count'>{len(events)}</span>"
    return f"<div class='day-dots' aria-hidden='true'>{dots}{count}</div>"


def _agenda_item(event: dict[str, Any]) -> str:
    kind = event.get("type") or "proposed"
    tone = STATUS_TONE.get(kind, "pui-muted")
    parts = [
        "<div class='pui-card-content'>",
        f"<span class='pui-chip pui-soft {tone} event event-{html.escape(kind)}'>{html.escape(EVENT_LABELS.get(kind, kind))}</span>",
        f"<strong>{html.escape(event.get('title') or '')}</strong>",
        f"<div class='meta'><span>{icon('clock')} {html.escape(_display_time(event.get('at')))}</span>"
        f"<span>{icon('building')} {html.escape(event.get('company') or '')}</span></div>",
    ]
    if event.get("timezone"):
        parts.append(f"<div class='meta'><span>{icon('map-pin')} Timezone: {html.escape(event['timezone'])}</span></div>")
    if event.get("waiting_on"):
        parts.append(
            f"<div><span class='pui-chip pui-soft pui-warn'>{icon('clock')} Waiting on {html.escape(event['waiting_on'])}</span></div>"
        )
    participants = event.get("participants") or []
    if participants:
        parts.append(
            "<div class='meta'><span>"
            + icon("users")
            + " Participants: "
            + html.escape(", ".join(str(item) for item in participants))
            + "</span></div>"
        )
    if event.get("link"):
        parts.append(_safe_link(event.get("link"), "Meeting link"))
    parts.append(
        f"<div><a class='card-link' href='/jobs/{quote(str(event.get('job_id', '')))}'>{icon('briefcase')} Open job</a></div>"
    )
    parts.append("</div>")
    return f"<article class='pui-card'>{''.join(parts)}</article>"


def _job_page(
    session: dict[str, Any],
    job: dict[str, Any],
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
    editing: bool = False,
) -> str:
    waiting = ""
    if job.get("waiting_on"):
        waiting = (
            f"<div><span class='pui-chip pui-soft pui-warn'>{icon('clock')} Waiting on {html.escape(job['waiting_on'])}</span></div>"
        )
    applied_at = _applied_at(job)
    applied_line = ""
    if applied_at:
        applied_line = (
            f"<p class='meta'><span>{icon('clock')} Applied {html.escape(_display_time(applied_at))}</span></p>"
        )
    meetings = []
    for meeting in job.get("meetings") or []:
        cancelled = bool(meeting.get("cancelled"))
        status = "cancelled" if cancelled else "scheduled"
        tone = "pui-muted" if cancelled else "pui-theme"
        block = [
            "<div class='pui-card-content'>",
            f"<h3>{icon('video')} {html.escape(meeting.get('title') or 'Meeting')}</h3>",
            f"<div class='meta'><span>{icon('clock')} {html.escape(_display_time(meeting.get('start')))} → {html.escape(_display_time(meeting.get('end')))} ({html.escape(meeting.get('timezone') or '')})</span></div>",
            f"<div><span class='pui-badge pui-soft {tone}'>{html.escape(status)}</span></div>",
        ]
        participants = meeting.get("participants") or []
        if participants:
            block.append("<div class='meta'><span>" + icon("users") + " Participants: " + html.escape(", ".join(participants)) + "</span></div>")
        if meeting.get("note"):
            block.append(f"<p>{html.escape(meeting['note'])}</p>")
        block.append(_safe_link(meeting.get("link"), "Meeting link"))
        block.append("</div>")
        meetings.append(f"<article class='pui-card card'>{''.join(block)}</article>")
    history = []
    for entry in job.get("history") or []:
        detail = entry.get("detail") or {}
        detail_text = ", ".join(f"{key}: {value}" for key, value in detail.items() if value not in ("", None, []))
        action = entry.get("action") or ""
        tone = STATUS_TONE.get(action, "pui-theme")
        history.append(
            "<li class='pui-checkpoint'>"
            f"<i class='pui-checkpoint-icon pui-soft {tone}'>{icon('circle-dot', 14)}</i>"
            "<div class='checkpoint-body'>"
            f"<div><strong>{html.escape(action)}</strong> · {html.escape(entry.get('actor') or '')}</div>"
            f"<div class='meta'><span>{icon('clock')} {html.escape(_display_time(entry.get('at')))}</span></div>"
            f"<div>{html.escape(detail_text)}</div>"
            "</div></li>"
        )
    actions = ""
    if job.get("status") == "proposed":
        actions = _decision_forms(
            job,
            session,
            return_to=f"/jobs/{job['id']}",
            compact=False,
            error_message=error_message,
            draft_fields=draft_fields,
            field_errors=field_errors,
        )
    saved_fields = ""
    if job.get("status") != "proposed" and (job.get("required_fields") or job.get("application_fields")):
        saved_fields = _saved_application_fields(job)
        if job.get("status") == "accepted" and job.get("required_fields"):
            saved_fields += _edit_application_fields_form(
                job,
                session,
                error_message=error_message,
                draft_fields=draft_fields,
                field_errors=field_errors,
                open_form=editing or bool(error_message),
            )
    status = job.get("status") or ""
    tone = STATUS_TONE.get(status, "pui-muted")
    meta_bits = []
    if job.get("location"):
        meta_bits.append(f"<span>{icon('map-pin')} {html.escape(job['location'])}</span>")
    if job.get("salary"):
        meta_bits.append(f"<span>{icon('banknote')} {html.escape(job['salary'])}</span>")
    body = f"""
    <p><a class="back-link" href="/">{icon("arrow-left")} Back to board</a></p>
    <div class="detail-grid">
      <article class="pui-card job-detail card">
        <div class="pui-card-content">
          <h2>{html.escape(job['title'])}</h2>
          <p class="company">{icon("building")} {html.escape(job['company'])}</p>
          <p><span class="pui-chip pui-soft {tone}">{html.escape(STATUS_LABELS.get(status, status))}</span></p>
          {waiting}
          {applied_line}
          <p class="meta">{''.join(meta_bits)}</p>
          <p class="wrap">{html.escape(job.get('summary') or '')}</p>
          {_safe_link(job.get('url'), 'Job posting')}
          {saved_fields}
          {actions}
        </div>
      </article>
      <div>
        <h2 class="section-title">{icon("video", 18)} Meetings</h2>
        <div class="meetings">{''.join(meetings) or "<p class='muted'>No meetings.</p>"}</div>
        <h2 class="section-title">{icon("history", 18)} History</h2>
        <ul class="history pui-timeline">{''.join(history) or "<li class='muted'>No history.</li>"}</ul>
      </div>
    </div>
    """
    return _page(job["title"], body, session)


def _decision_forms(
    job: dict[str, Any],
    session: dict[str, Any],
    *,
    return_to: str,
    compact: bool,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
) -> str:
    csrf = html.escape(session["csrf"], quote=True)
    job_id = html.escape(job["id"], quote=True)
    next_value = html.escape(return_to, quote=True)
    fields = job.get("required_fields") or []
    error_html = f"<p class='error'>{html.escape(error_message)}</p>" if error_message else ""
    if fields:
        form_fields = _render_application_fields(
            fields,
            values=_field_values(fields, job.get("application_fields") or {}, draft_fields),
            field_errors=field_errors or {},
            compact=compact,
            open_details=True,
            id_prefix=job["id"],
        )
        accept = (
            f"<form class='accept-form' method='post' action='/jobs/{job_id}/accept'>"
            f"<input type='hidden' name='csrf' value='{csrf}'>"
            f"<input type='hidden' name='next' value='{next_value}'>"
            f"{error_html}{form_fields}"
            f"<button class='pui-btn pui-solid pui-success' type='submit'>{icon('check')} Accept</button></form>"
        )
    else:
        accept = (
            f"<form class='inline' method='post' action='/jobs/{job_id}/accept'>"
            f"<input type='hidden' name='csrf' value='{csrf}'>"
            f"<input type='hidden' name='next' value='{next_value}'>"
            f"<button class='pui-btn pui-solid pui-success' type='submit'>{icon('check')} Accept</button></form>"
        )
    reject = (
        f"<form class='reject-form inline' method='post' action='/jobs/{job_id}/reject'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        f"<button class='pui-btn pui-outline pui-error danger' type='submit'>{icon('x')} Reject</button></form>"
    )
    if fields:
        return f"<div class='actions application-actions'>{accept}{reject}</div>"
    return f"<div class='actions'>{accept}{reject}</div>"


def _field_values(
    fields: list[dict[str, Any]],
    saved: dict[str, Any],
    draft: dict[str, Any] | None,
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field in fields:
        key = field["key"]
        if draft is not None and key in draft:
            values[key] = draft[key]
        elif key in saved:
            values[key] = saved[key]
        elif "prefill" in field:
            values[key] = field["prefill"]
        elif field.get("type") == "checkbox":
            values[key] = False
        else:
            values[key] = ""
    return values


def _render_application_fields(
    fields: list[dict[str, Any]],
    *,
    values: dict[str, Any],
    field_errors: dict[str, str],
    compact: bool,
    open_details: bool,
    id_prefix: str,
) -> str:
    rendered = "".join(
        _render_application_field(
            field,
            values.get(field["key"]),
            field_errors.get(field["key"], ""),
            id_prefix=id_prefix,
        )
        for field in fields
    )
    if compact:
        open_attr = " open" if open_details else ""
        return (
            f"<div class='application-fields'><details{open_attr}>"
            f"<summary>Application fields ({len(fields)})</summary>{rendered}</details></div>"
        )
    return f"<div class='application-fields'>{rendered}</div>"


def _render_application_field(field: dict[str, Any], value: Any, error: str, *, id_prefix: str) -> str:
    key = html.escape(str(field.get("key") or ""), quote=True)
    label = html.escape(str(field.get("label") or field.get("key") or ""))
    field_type = field.get("type") or "text"
    required = bool(field.get("required", True))
    required_mark = " *" if required else ""
    help_text = field.get("help_text") or ""
    placeholder = html.escape(str(field.get("placeholder") or ""), quote=True)
    help_html = f"<small>{html.escape(str(help_text))}</small>" if help_text else ""
    error_html = f"<small class='field-error'>{html.escape(error)}</small>" if error else ""
    name = f"field_{key}"
    field_id = html.escape(f"{id_prefix}_{name}", quote=True)
    invalid = " aria-invalid='true'" if error else ""
    if field_type == "checkbox":
        checked_attr = " checked" if _checkbox_checked(value) else ""
        return (
            f"<label class='pui-field-group field checkbox'>"
            f"<input type='checkbox' id='{field_id}' name='{name}' value='true'{checked_attr}{invalid}>"
            f"<span>{label}{required_mark}</span></label>{help_html}{error_html}"
        )
    current = "" if value in (None, False) else str(value)
    escaped_value = html.escape(current, quote=True)
    if field_type == "textarea":
        control = (
            f"<textarea class='pui-input' id='{field_id}' name='{name}' placeholder='{placeholder}'{invalid}>"
            f"{html.escape(current)}</textarea>"
        )
    elif field_type == "select":
        options = ["<option value=''>Select…</option>"]
        for option in field.get("options") or []:
            selected = " selected" if str(option) == current else ""
            options.append(
                f"<option value='{html.escape(str(option), quote=True)}'{selected}>{html.escape(str(option))}</option>"
            )
        control = f"<select class='pui-input' id='{field_id}' name='{name}'{invalid}>{''.join(options)}</select>"
    else:
        input_type = field_type if field_type in {"number", "url"} else "text"
        control = (
            f"<input class='pui-input' type='{input_type}' id='{field_id}' name='{name}' value='{escaped_value}' "
            f"placeholder='{placeholder}'{invalid}>"
        )
    return (
        f"<label class='pui-field-group field'><span>{label}{required_mark}</span>"
        f"{control}{help_html}{error_html}</label>"
    )


def _checkbox_checked(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on", "checked"}


def _saved_application_fields(job: dict[str, Any]) -> str:
    fields = job.get("required_fields") or []
    answers = job.get("application_fields") or {}
    if not fields and not answers:
        return ""
    blocks = []
    labels = {field["key"]: field for field in fields}
    keys = [field["key"] for field in fields] or list(answers)
    for key in keys:
        field = labels.get(key) or {"key": key, "label": key, "type": "text"}
        value = answers.get(key, "")
        label = html.escape(str(field.get("label") or key))
        if field.get("type") == "checkbox":
            display = "Yes" if _checkbox_checked(value) else "No"
            body = html.escape(display)
        elif field.get("type") == "url" and isinstance(value, str) and is_http_url(value):
            body = (
                f"<a class='card-link' href='{html.escape(value, quote=True)}' rel='noopener noreferrer'>"
                f"{icon('external-link')} {html.escape(value)}</a>"
            )
        else:
            body = html.escape("" if value in (None,) else str(value))
        blocks.append(f"<article><div class='meta'>{label}</div><div class='wrap'>{body or '—'}</div></article>")
    return f"<section class='saved-fields'><h3>Application answers</h3>{''.join(blocks)}</section>"


def _edit_application_fields_form(
    job: dict[str, Any],
    session: dict[str, Any],
    *,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
    open_form: bool = False,
) -> str:
    csrf = html.escape(session["csrf"], quote=True)
    job_id = html.escape(job["id"], quote=True)
    fields = job.get("required_fields") or []
    error_html = f"<p class='error'>{html.escape(error_message)}</p>" if error_message else ""
    form_fields = _render_application_fields(
        fields,
        values=_field_values(fields, job.get("application_fields") or {}, draft_fields),
        field_errors=field_errors or {},
        compact=False,
        open_details=True,
        id_prefix=f"{job['id']}-edit",
    )
    open_attr = " open" if open_form else ""
    return (
        f"<details class='application-fields'{open_attr}><summary>Edit application answers</summary>"
        f"<form class='fields-form' method='post' action='/jobs/{job_id}/fields'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        f"<input type='hidden' name='next' value='/jobs/{job_id}'>"
        f"{error_html}{form_fields}"
        f"<button class='pui-btn pui-solid pui-theme' type='submit'>Save answers</button></form></details>"
    )


def _applied_at(job: dict[str, Any]) -> str:
    for entry in job.get("history") or []:
        detail = entry.get("detail") or {}
        if entry.get("action") == "created" and detail.get("status") == "applied":
            return entry.get("at") or ""
        if detail.get("to") == "applied":
            return entry.get("at") or ""
    if job.get("status") == "applied":
        return job.get("updated_at") or job.get("created_at") or ""
    return ""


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
        return (
            f"<div class='wrap'><a class='card-link' href='{html.escape(url, quote=True)}' "
            f"rel='noopener noreferrer'>{icon('external-link')} {html.escape(label)}</a></div>"
        )
    if url:
        return f"<div class='meta wrap'>{html.escape(url)}</div>"
    return ""


def _page(title: str, body: str, session: dict[str, Any] | None) -> str:
    nav = ""
    if session:
        csrf = html.escape(session["csrf"], quote=True)
        nav = f"""
        <nav>
          <a class="pui-btn pui-outline pui-surface" href="/">{icon("layout-dashboard")} Board</a>
          <a class="pui-btn pui-outline pui-surface" href="/calendar">{icon("calendar")} Calendar</a>
          <form method="post" action="/logout">
            <input type="hidden" name="csrf" value="{csrf}">
            <button class="pui-btn pui-soft pui-muted secondary" type="submit">{icon("log-out")} Log out</button>
          </form>
        </nav>
        """
    header = (
        "<header class='site-header'>"
        f"<a class='brand' href='/'><span class='brand-mark'>{icon('briefcase', 18)}</span><h1>Jobs</h1></a>"
        f"{nav}</header>"
    )
    return _document(title, header + f"<main>{body}</main>")


def _document(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang='en' data-pui-mode='light'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<link rel='stylesheet' href='/static/perfectui.css'>"
        "<link rel='stylesheet' href='/static/app.css'>"
        f"</head><body>{body}</body></html>"
    )
