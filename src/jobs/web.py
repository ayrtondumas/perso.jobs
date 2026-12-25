import calendar
import html
from typing import Any
from urllib.parse import quote

from jobs.accounts import (
    GENERIC_LOGIN_ERROR,
    AuthError,
    TokenError,
    create_mcp_token,
    list_mcp_tokens,
    login_password_user,
    revoke_mcp_token,
    signup_password_user,
    upsert_profile,
)
from jobs.crypto import (
    COOKIE_NAME,
    LOGIN_CSRF_COOKIE,
    LOGIN_CSRF_TTL_SECONDS,
    OAUTH_COOKIE,
    OAUTH_TTL_SECONDS,
    SESSION_TTL_SECONDS,
    clear_cookie_header,
    cookie_header,
    new_token,
    read_login_csrf,
    read_oauth_state,
    read_session,
    secrets_equal,
    sign_login_csrf,
    sign_oauth_state,
    sign_session,
)
from jobs.domain import (
    AppError,
    FieldValidationError,
    WAITING_STATUSES,
    calendar_view,
    decide_job,
    delete_job,
    get_job,
    jobs_by_status,
    update_application_fields,
)
from jobs.http import cookies_of, form_of, html_response, query_of, redirect
from jobs.icons import icon
from jobs.oauth import (
    OAuthError,
    authorization_url,
    exchange_code,
    identity_from_tokens,
    new_pkce_verifier,
    public_base_url,
)
from jobs.secrets import SecretNotFound, session_secret
from jobs.static_assets import handle_static
from jobs.tenant import reset_user_id, set_user_id
from jobs.urls import is_http_url

LOGIN_ERRORS = {
    "cancelled": "Google sign-in was cancelled.",
    "signin_failed": "Google sign-in failed. Please try again.",
    "unverified_email": "Google sign-in requires a verified email address.",
    "invalid_state": "Google sign-in expired or was invalid. Please try again.",
}

STATUS_LABELS = {
    "proposed": "Suggested",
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
    "proposed": "Suggested",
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
    "proposed": "is-link",
    "accepted": "is-light",
    "rejected": "is-danger",
    "applied": "is-info",
    "waiting_confirmation": "is-warning",
    "waiting_hr": "is-warning",
    "waiting_interview": "is-warning",
    "waiting_decision": "is-warning",
    "interviewing": "is-warning",
    "offer": "is-success",
    "declined": "is-danger",
    "closed": "is-light",
    "meeting": "is-info",
    "meeting_cancelled": "is-light",
}

FINISHED_STATUSES = {"rejected", "declined", "closed"}
ACTIVE_BOARD_COLUMNS = (
    {
        "id": "accepted",
        "label": "To apply",
        "dot": "accepted",
        "chip": "accepted",
        "statuses": ("accepted",),
    },
    {
        "id": "applied",
        "label": "Applied",
        "dot": "applied",
        "chip": "applied",
        "statuses": ("applied", "waiting_confirmation", "waiting_hr"),
    },
    {
        "id": "interviewing",
        "label": "Interviewing",
        "dot": "interviewing",
        "chip": "interviewing",
        "statuses": ("waiting_interview", "waiting_decision"),
    },
    {
        "id": "offer",
        "label": "Offer",
        "dot": "offer",
        "chip": "offer",
        "statuses": ("offer",),
    },
)
ARCHIVED_SECTIONS = (
    ("rejected", "Rejected", "x"),
    ("declined", "Declined", "x"),
    ("closed", "Closed", "circle-dot"),
)
COLUMN_STATUS_PILLS = WAITING_STATUSES
REJECT_REASONS = (
    "Too senior",
    "Too junior",
    "Wrong stack",
    "Location / remote",
    "Salary / comp",
    "Company / domain",
)
MCP_ENDPOINT = "https://jobs.tonton.company/mcp"
MCP_CONFIG_EXAMPLE = """{
  "mcpServers": {
    "jobs": {
      "url": "https://jobs.tonton.company/mcp",
      "headers": {
        "Authorization": "Bearer <your-token>"
      }
    }
  }
}"""
SEARCH_JOBS_PROMPT = """Search jobs.tonton.company for new roles and post strong matches for me to review.

Use the jobs.tonton.company MCP server at https://jobs.tonton.company/mcp.

1. Check existing jobs first.
   - Call list_jobs and skip any role that is already tracked. Do not re-suggest a job with the same URL or the same role at the same company.
   - Call list_jobs(status="rejected") and read each rejection_reason. Steer clear of patterns I turned down, such as seniority, stack, location, salary, or company type.

2. Search for open roles that match my CV and these preferences:
   [describe your target roles, locations/remote preference, and salary or stack preferences]

3. For each strong match, open the application form and inspect job-specific screening questions, including cover letters, custom questions, salary expectations, and dropdowns. Then call post_job with title, company, url, location, salary, summary, source, and required_fields. Prefill obvious defaults from my CV and profile where possible.

4. Summarize the new suggestions in this chat so I can accept or reject them on https://jobs.tonton.company. If nothing strong turns up, stay quiet and do not post filler roles.

This works well as a daily routine."""
APPLY_ACCEPTED_PROMPT = """Apply to jobs I already accepted on jobs.tonton.company.

Use the jobs.tonton.company MCP server at https://jobs.tonton.company/mcp. Work only on jobs I accepted on the website. Do not accept, reject, or apply to suggested jobs.

1. Call list_jobs(status="accepted"). If no accepted jobs are waiting, stay quiet.

2. For each accepted job, call get_job and read the application URL plus the per-job application_fields answers I filled in on the website.

3. Open each application form, attach my CV, and autofill every field using my profile and defaults plus the saved application_fields.

4. Stop right before clicking Submit. Show a short summary of what you filled in, then ask me to review and approve before you submit.

5. After I approve and the application is submitted, call update_status to mark the job applied, with a short note.

This also works well as a daily routine."""


def handle_web(event: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    if path == "/static" or path.startswith("/static/"):
        return handle_static(method, path)
    if path == "/login" and method == "GET":
        session = _session(event)
        if session:
            return redirect("/")
        error_code = query_of(event).get("error") or ""
        return _login_page(LOGIN_ERRORS.get(error_code, ""))
    if path == "/login" and method == "POST":
        return _login_submit(event)
    if path == "/signup" and method == "GET":
        session = _session(event)
        if session:
            return redirect("/")
        return _signup_page()
    if path == "/signup" and method == "POST":
        return _signup_submit(event)
    if path == "/auth/google/start" and method == "GET":
        return _google_start(event)
    if path == "/auth/google/callback" and method == "GET":
        return _google_callback(event)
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
    token = set_user_id(session["user_id"])
    try:
        return _authenticated(event, method, path, session)
    finally:
        reset_user_id(token)


def _authenticated(event: dict[str, Any], method: str, path: str, session: dict[str, Any]) -> dict[str, Any]:
    if path == "/" and method == "GET":
        if _show_onboarding(event):
            return html_response(200, _onboarding_page(session))
        return html_response(200, _board_page(session, notice=_deleted_notice(event)))
    if path == "/suggested" and method == "GET":
        return html_response(200, _suggested_page(session, notice=_deleted_notice(event)))
    if path == "/proposed" and method == "GET":
        return redirect("/suggested")
    if path == "/calendar" and method == "GET":
        try:
            return html_response(200, _calendar_page(session, query_of(event).get("month")))
        except AppError as exc:
            return html_response(
                exc.status,
                _page("Calendar", f"<p class='error'>{html.escape(exc.message)}</p>", session, active="calendar"),
            )
    if path == "/tokens" and method == "GET":
        return html_response(200, _tokens_page(session))
    if path == "/tokens" and method == "POST":
        return _tokens_create(event, session)
    if path.startswith("/tokens/") and method == "POST":
        return _tokens_revoke(event, session, path)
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
    try:
        secret = session_secret()
    except Exception:
        return None
    return read_session(secret, token)


def _csrf_ok(session: dict[str, Any], provided: str | None) -> bool:
    return secrets_equal(provided, session.get("csrf"))


def _preauth_csrf() -> tuple[str, str | None]:
    csrf = new_token()
    try:
        cookie = cookie_header(
            LOGIN_CSRF_COOKIE,
            sign_login_csrf(session_secret(), csrf),
            max_age=LOGIN_CSRF_TTL_SECONDS,
        )
    except Exception:
        cookie = None
    return csrf, cookie


def _preauth_csrf_ok(event: dict[str, Any], provided: str | None) -> bool:
    try:
        expected = read_login_csrf(session_secret(), cookies_of(event).get(LOGIN_CSRF_COOKIE))
    except Exception:
        return False
    return secrets_equal(provided, expected)


def _auth_cookies(csrf_cookie: str | None) -> list[str] | None:
    return [csrf_cookie] if csrf_cookie else None


def _login_page(error: str = "", *, email: str = "", status: int | None = None) -> dict[str, Any]:
    csrf, csrf_cookie = _preauth_csrf()
    email_value = html.escape(email, quote=True)
    body = f"""
    <div class="login-shell">
      <div class="box login">
        <div class="brand login-brand">
          <span class="brand-mark">{icon("briefcase", 18)}</span>
          <h1 class="title is-4">Jobs Tracker</h1>
        </div>
        <p class="muted">Sign in to open your job-search tracker.</p>
        {"<p class='error'>" + html.escape(error) + "</p>" if error else ""}
        <p class="login-action">
          <a class="button is-link is-fullwidth" href="/auth/google/start">{icon("lock")} Sign in with Google</a>
        </p>
        <p class="login-divider"><span>or</span></p>
        <form method="post" action="/login">
          <input type="hidden" name="csrf" value="{html.escape(csrf, quote=True)}">
          <div class="field">
            <label class="label" for="login-email">Email</label>
            <div class="control">
              <input class="input" id="login-email" type="email" name="email" value="{email_value}" autocomplete="username" required>
            </div>
          </div>
          <div class="field">
            <label class="label" for="login-password">Password</label>
            <div class="control">
              <input class="input" id="login-password" type="password" name="password" autocomplete="current-password" required>
            </div>
          </div>
          <button class="button is-link is-fullwidth" type="submit">{icon("user")} Sign in with email</button>
        </form>
        <p class="login-switch muted">Need an account? <a href="/signup">Create an account</a></p>
      </div>
    </div>
    """
    code = status if status is not None else (200 if not error else 401)
    return html_response(code, _document("Sign in", body), cookies=_auth_cookies(csrf_cookie))


def _signup_page(
    error: str = "",
    *,
    email: str = "",
    name: str = "",
    field_errors: dict[str, str] | None = None,
    status: int | None = None,
) -> dict[str, Any]:
    csrf, csrf_cookie = _preauth_csrf()
    errors = field_errors or {}
    body = f"""
    <div class="login-shell">
      <div class="box login">
        <div class="brand login-brand">
          <span class="brand-mark">{icon("briefcase", 18)}</span>
          <h1 class="title is-4">Create an account</h1>
        </div>
        <p class="muted">Sign up with email and password. You can also use Google from the sign-in page.</p>
        {"<p class='error'>" + html.escape(error) + "</p>" if error else ""}
        <form method="post" action="/signup">
          <input type="hidden" name="csrf" value="{html.escape(csrf, quote=True)}">
          {_auth_field("signup-email", "Email", "email", "email", email, "username", errors.get("email", ""), required=True)}
          {_auth_field("signup-name", "Name", "text", "name", name, "name", errors.get("name", ""), required=False)}
          {_auth_field("signup-password", "Password", "password", "password", "", "new-password", errors.get("password", ""), required=True, help_text="At least 10 characters.")}
          {_auth_field("signup-confirm", "Confirm password", "password", "confirm", "", "new-password", errors.get("confirm", ""), required=True)}
          <button class="button is-link is-fullwidth" type="submit">{icon("user")} Create account</button>
        </form>
        <p class="login-switch muted">Already have an account? <a href="/login">Sign in</a></p>
      </div>
    </div>
    """
    code = status if status is not None else (200 if not error else 400)
    return html_response(code, _document("Create an account", body), cookies=_auth_cookies(csrf_cookie))


def _auth_field(
    field_id: str,
    label: str,
    input_type: str,
    name: str,
    value: str,
    autocomplete: str,
    error: str,
    *,
    required: bool,
    help_text: str = "",
) -> str:
    invalid = " aria-invalid='true'" if error else ""
    invalid_class = " is-danger" if error else ""
    required_attr = " required" if required else ""
    value_attr = "" if input_type == "password" else f" value='{html.escape(value, quote=True)}'"
    help_html = f"<p class='help'>{html.escape(help_text)}</p>" if help_text else ""
    error_html = f"<p class='help is-danger field-error'>{html.escape(error)}</p>" if error else ""
    optional = "" if required else " <span class='muted'>(optional)</span>"
    return (
        f"<div class='field'><label class='label' for='{html.escape(field_id, quote=True)}'>"
        f"{html.escape(label)}{optional}</label>"
        f"<div class='control'><input class='input{invalid_class}' id='{html.escape(field_id, quote=True)}' "
        f"type='{html.escape(input_type, quote=True)}' name='{html.escape(name, quote=True)}'{value_attr} "
        f"autocomplete='{html.escape(autocomplete, quote=True)}'{required_attr}{invalid}></div>"
        f"{help_html}{error_html}</div>"
    )


def _login_submit(event: dict[str, Any]) -> dict[str, Any]:
    form = form_of(event)
    if not _preauth_csrf_ok(event, form.get("csrf")):
        return html_response(403, _document("Forbidden", "<div class='login-shell'><div class='box login'><p class='error'>Invalid CSRF token.</p></div></div>"))
    try:
        identity = login_password_user(email=form.get("email") or "", password=form.get("password") or "")
    except AuthError:
        return _login_page(GENERIC_LOGIN_ERROR, email=form.get("email") or "", status=401)
    except Exception:
        return _login_page(GENERIC_LOGIN_ERROR, email=form.get("email") or "", status=401)
    return _issue_session(identity)


def _signup_submit(event: dict[str, Any]) -> dict[str, Any]:
    form = form_of(event)
    email = form.get("email") or ""
    name = form.get("name") or ""
    if not _preauth_csrf_ok(event, form.get("csrf")):
        return html_response(403, _document("Forbidden", "<div class='login-shell'><div class='box login'><p class='error'>Invalid CSRF token.</p></div></div>"))
    try:
        identity = signup_password_user(
            email=email,
            password=form.get("password") or "",
            confirm=form.get("confirm") or "",
            name=name,
        )
    except AuthError as exc:
        return _signup_page(exc.message, email=email, name=name, field_errors=exc.field_errors, status=exc.status)
    except Exception:
        return _signup_page("Could not create the account. Please try again.", email=email, name=name, status=400)
    return _issue_session(identity)


def _issue_session(identity: dict[str, Any]) -> dict[str, Any]:
    csrf = new_token()
    session_cookie = cookie_header(
        COOKIE_NAME,
        sign_session(
            session_secret(),
            user_id=identity["user_id"],
            email=identity["email"],
            name=identity["name"],
            csrf=csrf,
        ),
        max_age=SESSION_TTL_SECONDS,
    )
    return redirect(
        "/",
        cookies=[session_cookie, clear_cookie_header(LOGIN_CSRF_COOKIE), clear_cookie_header(OAUTH_COOKIE)],
    )


def _google_start(event: dict[str, Any]) -> dict[str, Any]:
    try:
        secret = session_secret()
        state = new_token(24)
        nonce = new_token(24)
        verifier = new_pkce_verifier()
        location = authorization_url(event=event, state=state, nonce=nonce, code_verifier=verifier)
    except (SecretNotFound, OAuthError, Exception):
        return redirect("/login?error=signin_failed")
    cookie = cookie_header(
        OAUTH_COOKIE,
        sign_oauth_state(secret, state=state, nonce=nonce, code_verifier=verifier),
        max_age=OAUTH_TTL_SECONDS,
    )
    return redirect(location, cookies=[cookie])


def _google_callback(event: dict[str, Any]) -> dict[str, Any]:
    query = query_of(event)
    clear_oauth = clear_cookie_header(OAUTH_COOKIE)
    if query.get("error"):
        code = "cancelled" if query.get("error") == "access_denied" else "signin_failed"
        return redirect(f"/login?error={code}", cookies=[clear_oauth])
    try:
        secret = session_secret()
    except Exception:
        return redirect("/login?error=signin_failed", cookies=[clear_oauth])
    stored = read_oauth_state(secret, cookies_of(event).get(OAUTH_COOKIE))
    state = query.get("state") or ""
    code = query.get("code") or ""
    if not stored or not code or not secrets_equal(state, stored.get("state")):
        return redirect("/login?error=invalid_state", cookies=[clear_oauth])
    try:
        tokens = exchange_code(event=event, code=code, code_verifier=stored["code_verifier"])
        identity = identity_from_tokens(tokens, stored["nonce"])
        upsert_profile(
            user_id=identity["user_id"],
            email=identity["email"],
            name=identity["name"],
            auth_provider="google",
        )
    except OAuthError as exc:
        error = exc.code if exc.code in LOGIN_ERRORS else "signin_failed"
        return redirect(f"/login?error={error}", cookies=[clear_oauth])
    except Exception:
        return redirect("/login?error=signin_failed", cookies=[clear_oauth])
    response = _issue_session(identity)
    cookies = list(response.get("cookies") or [])
    cookies.append(clear_oauth)
    response["cookies"] = cookies
    response["headers"].pop("set-cookie", None)
    return response


def _tokens_page(
    session: dict[str, Any],
    *,
    created: dict[str, Any] | None = None,
    error: str = "",
    mcp_url: str = "",
) -> str:
    tokens = list_mcp_tokens(session["user_id"])
    csrf = html.escape(session["csrf"], quote=True)
    created_html = ""
    if created:
        endpoint = html.escape(mcp_url, quote=True)
        raw = html.escape(created["token"])
        created_html = f"""
        <div class="notification is-link is-light token-created">
          <p><strong>Copy this token now.</strong> It is shown only once.</p>
          <p class="wrap"><code>{raw}</code></p>
          <p class="muted">MCP endpoint: <code>{endpoint}</code></p>
        </div>
        """
    rows = []
    for item in tokens:
        status = item.get("status") or "active"
        revoke = ""
        if status == "active":
            token_id = html.escape(item["token_id"], quote=True)
            revoke = (
                f"<form method='post' action='/tokens/{token_id}/revoke'>"
                f"<input type='hidden' name='csrf' value='{csrf}'>"
                f"<button class='button is-danger is-outlined' type='submit'>Revoke</button></form>"
            )
        rows.append(
            "<tr>"
            f"<td>{html.escape(item.get('label') or '')}</td>"
            f"<td><code>{html.escape(item.get('prefix') or '')}</code></td>"
            f"<td>{html.escape(_display_time(item.get('created_at')))}</td>"
            f"<td>{html.escape(status)}</td>"
            f"<td>{revoke}</td>"
            "</tr>"
        )
    table = (
        "<div class='token-table-wrap'><table class='table is-fullwidth token-table'>"
        "<thead><tr><th>Label</th><th>Prefix</th><th>Created</th><th>Status</th><th></th></tr></thead>"
        f"<tbody>{''.join(rows) or '<tr><td colspan=\"5\" class=\"muted\">No tokens yet.</td></tr>'}</tbody>"
        "</table></div>"
    )
    error_html = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    body = f"""
    <div class="tokens-page">
      <h1 class="title is-4">MCP Tokens</h1>
      <p class="muted page-lead">Create a personal Bearer token for the MCP server. Tokens work only on <code>/mcp</code> and only for your jobs.
      Copy the bot prompts below, or <a href="/?setup=1">open the setup guide</a>.</p>
      {created_html}
      {error_html}
      <form class="box token-create" method="post" action="/tokens">
        <input type="hidden" name="csrf" value="{csrf}">
        <div class="field">
          <label class="label" for="token-label">Label</label>
          <div class="control">
            <input class="input" id="token-label" type="text" name="label" maxlength="80" required>
          </div>
        </div>
        <button class="button is-link" type="submit">{icon("key")} Create token</button>
      </form>
      {table}
      {_bot_prompts_section(on_tokens=True)}
    </div>
    """
    return _page("MCP Tokens", body, session, active="tokens", copy_script=True)


def _tokens_create(event: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    form = form_of(event)
    if not _csrf_ok(session, form.get("csrf")):
        return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session, active="tokens"))
    try:
        created = create_mcp_token(session["user_id"], form.get("label") or "")
    except TokenError as exc:
        return html_response(
            exc.status,
            _tokens_page(session, error=exc.message, mcp_url=f"{public_base_url(event)}/mcp"),
        )
    return html_response(
        200,
        _tokens_page(session, created=created, mcp_url=f"{public_base_url(event)}/mcp"),
    )


def _tokens_revoke(event: dict[str, Any], session: dict[str, Any], path: str) -> dict[str, Any]:
    parts = path.strip("/").split("/")
    if len(parts) != 3 or parts[0] != "tokens" or parts[2] != "revoke":
        return html_response(404, _page("Not found", "<p>Not found.</p>", session, active="tokens"))
    form = form_of(event)
    if not _csrf_ok(session, form.get("csrf")):
        return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session, active="tokens"))
    try:
        revoke_mcp_token(session["user_id"], parts[1])
    except TokenError as exc:
        return html_response(exc.status, _page("MCP Tokens", f"<p class='error'>{html.escape(exc.message)}</p>", session, active="tokens"))
    return redirect("/tokens")


def _job_post(event: dict[str, Any], session: dict[str, Any], path: str) -> dict[str, Any]:
    parts = path.strip("/").split("/")
    if len(parts) != 3 or parts[0] != "jobs" or parts[2] not in {"accept", "reject", "fields", "delete"}:
        return html_response(404, _page("Not found", "<p>Not found.</p>", session))
    form = form_of(event)
    if not _csrf_ok(session, form.get("csrf")):
        return html_response(403, _page("Forbidden", "<p>Invalid CSRF token.</p>", session))
    job_id = parts[1]
    action = parts[2]
    if action == "delete":
        return _delete_job_post(session, job_id)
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
        decide_job(
            job_id,
            decision,
            actor="user",
            application_fields=submitted if decision == "accepted" else None,
            rejection_reason=_rejection_reason_from_form(form) if decision == "rejected" else None,
        )
    except FieldValidationError as exc:
        return _render_job_form_error(session, job_id, return_to, exc, submitted, editing=False)
    except AppError as exc:
        return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
    if return_to == "/suggested":
        return redirect("/suggested")
    return redirect("/")


def _deleted_notice(event: dict[str, Any]) -> str:
    if query_of(event).get("deleted") == "1":
        return "Job deleted."
    return ""


def _notice_banner(notice: str) -> str:
    if not notice:
        return ""
    return f"<div class='notification is-success is-light deleted-banner'><p>{html.escape(notice)}</p></div>"


def _delete_job_post(session: dict[str, Any], job_id: str) -> dict[str, Any]:
    try:
        job = get_job(job_id)
    except AppError as exc:
        return html_response(exc.status, _page("Job", f"<p class='error'>{html.escape(exc.message)}</p>", session))
    if not delete_job(session["user_id"], job_id):
        return html_response(404, _page("Job", "<p class='error'>job not found</p>", session))
    if job.get("status") == "proposed":
        return redirect("/suggested?deleted=1")
    return redirect("/?deleted=1")


def _application_fields_from_form(form: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, value in form.items():
        if key.startswith("field_"):
            values[key[6:]] = value
    return values


def _rejection_reason_from_form(form: dict[str, str]) -> str:
    custom = (form.get("rejection_reason") or "").strip()
    if custom:
        return custom
    return (form.get("quick_reason") or "").strip()


def _safe_return_path(value: str | None, job_id: str) -> str:
    if value == "/":
        return "/"
    if value in {"/suggested", "/proposed"}:
        return "/suggested"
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
        if return_to in {"/", "/suggested"} and not editing:
            return html_response(
                400,
                _suggested_page(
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


def _status_chip(status: str, label: str, count: int, href: str) -> str:
    tone = STATUS_TONE.get(status, "is-light")
    return (
        f"<a class='tag is-rounded status-chip {tone}' href='{html.escape(href, quote=True)}'>"
        f"<span class='chip-dot status-{html.escape(status)}'></span>"
        f"{html.escape(label)} <span class='count'>{count}</span></a>"
    )


def _column_jobs(grouped: dict[str, list[dict[str, Any]]], statuses: tuple[str, ...]) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for status in statuses:
        jobs.extend(grouped.get(status, []))
    return jobs


def _status_jumps(grouped: dict[str, list[dict[str, Any]]]) -> str:
    links = [
        _status_chip(
            column["chip"],
            column["label"],
            len(_column_jobs(grouped, column["statuses"])),
            f"#status-{column['id']}",
        )
        for column in ACTIVE_BOARD_COLUMNS
    ]
    for status, label, _icon_name in ARCHIVED_SECTIONS:
        links.append(_status_chip(status, label, len(grouped.get(status, [])), f"#status-{status}"))
    return f"<nav class='status-jumps' aria-label='Jump to status'>{''.join(links)}</nav>"


def _active_job_count(grouped: dict[str, list[dict[str, Any]]]) -> int:
    total = 0
    for status, jobs in grouped.items():
        if status not in FINISHED_STATUSES and status != "proposed":
            total += len(jobs)
    return total


def _proposed_banner(count: int) -> str:
    if count <= 0:
        return ""
    noun = "job" if count == 1 else "jobs"
    verb = "is" if count == 1 else "are"
    return (
        f"<div class='notification is-link is-light proposed-banner'>"
        f"<p>{count} suggested {noun} {verb} waiting for review. "
        f"<a href='/suggested'>Open the Suggested inbox</a></p></div>"
    )


def _user_has_jobs() -> bool:
    return any(jobs_by_status().values())


def _has_active_mcp_token(user_id: str) -> bool:
    return any(item.get("status") == "active" for item in list_mcp_tokens(user_id))


def _show_onboarding(event: dict[str, Any]) -> bool:
    query = query_of(event)
    if query.get("board") == "1" or query.get("deleted") == "1":
        return False
    if query.get("setup") == "1":
        return True
    return not _user_has_jobs()


def _onboarding_step(
    number: int,
    title: str,
    body: str,
    *,
    state: str,
    badge_class: str = "",
    badge_text: str = "",
) -> str:
    badge_html = ""
    if badge_text:
        badge_html = (
            f"<span class='tag is-rounded {html.escape(badge_class, quote=True)}'>"
            f"{html.escape(badge_text)}</span>"
        )
    return (
        f"<li class='box onboarding-step {html.escape(state, quote=True)}' data-step='{number}'>"
        f"<div class='onboarding-step-head'>"
        f"<span class='onboarding-step-num' aria-hidden='true'>{number}</span>"
        f"<h2 class='title is-5'>{html.escape(title)}</h2>"
        f"{badge_html}</div>"
        f"{body}</li>"
    )


def _bot_prompt_card(
    prompt_id: str,
    title: str,
    lead: str,
    prompt: str,
    copy_label: str,
) -> str:
    field_id = html.escape(prompt_id, quote=True)
    heading_id = html.escape(f"{prompt_id}-title", quote=True)
    return (
        f"<article class='box bot-prompt' data-prompt='{field_id}'>"
        "<div class='bot-prompt-head'>"
        f"<h3 class='title is-5' id='{heading_id}'>{html.escape(title)}</h3>"
        f"<button class='button copy-button' type='button' data-copy-target='{field_id}' "
        f"data-copy-label='{html.escape(copy_label, quote=True)}' "
        f"data-copied-label='Copied {html.escape(title, quote=True)} prompt' "
        f"aria-label='{html.escape(copy_label, quote=True)}'>"
        f"{icon('copy')}<span class='copy-label'>Copy</span></button>"
        "</div>"
        f"<p class='muted'>{html.escape(lead)}</p>"
        f"<label class='visually-hidden' for='{field_id}'>{html.escape(title)} prompt</label>"
        f"<textarea class='bot-prompt-text' id='{field_id}' readonly rows='{prompt.count(chr(10)) + 8}' "
        f"aria-labelledby='{heading_id}'>{html.escape(prompt)}</textarea>"
        "</article>"
    )


def _bot_prompts_section(*, on_tokens: bool = False) -> str:
    cards = "".join(
        [
            _bot_prompt_card(
                "prompt-search-jobs",
                "Search for jobs",
                "Daily discovery: find new roles and post them here for you to accept or reject.",
                SEARCH_JOBS_PROMPT,
                "Copy search for jobs prompt",
            ),
            _bot_prompt_card(
                "prompt-apply-accepted",
                "Load accepted jobs and apply",
                "Daily applications: pick up jobs you accepted, fill the forms, and wait for your approval before submitting.",
                APPLY_ACCEPTED_PROMPT,
                "Copy apply to accepted jobs prompt",
            ),
        ]
    )
    revisit = (
        "These prompts stay available on this page."
        if on_tokens
        else "You can copy them again later from <a href='/tokens'>MCP Tokens</a>."
    )
    return (
        "<section class='bot-prompts' aria-labelledby='bot-prompts-heading'>"
        "<h2 class='title is-4' id='bot-prompts-heading'>Ready-to-copy bot prompts</h2>"
        "<p class='muted page-lead'>Paste one of these into your job-hunter bot after the MCP client is connected. "
        f"Replace the placeholder with your own preferences. {revisit}</p>"
        f"<div class='bot-prompt-list'>{cards}</div>"
        "</section>"
    )


def _onboarding_page(session: dict[str, Any]) -> str:
    has_token = _has_active_mcp_token(session["user_id"])
    has_jobs = _user_has_jobs()
    endpoint = html.escape(MCP_ENDPOINT)
    snippet = html.escape(MCP_CONFIG_EXAMPLE)
    if has_token:
        step1_state = "is-done"
        step1_badge_class = "is-success is-light"
        step1_badge_text = "Done"
        step1_body = (
            "<p class='muted'>Your MCP token is ready. Keep it private; it is shown only once when you create it.</p>"
            "<p class='onboarding-step-action'>"
            f"<a class='button' href='/tokens'>{icon('key')} Manage MCP tokens</a></p>"
        )
        step2_state = "is-current"
        step2_badge_class = "is-primary is-light"
        step2_badge_text = "Next"
    else:
        step1_state = "is-current"
        step1_badge_class = "is-primary is-light"
        step1_badge_text = "Start here"
        step1_body = (
            "<p class='muted'>Create a personal Bearer token on the MCP Tokens page. "
            "The token works only on <code>/mcp</code> and only for your jobs.</p>"
            "<p class='onboarding-step-action'>"
            f"<a class='button is-primary' href='/tokens'>{icon('key')} Create MCP token</a></p>"
        )
        step2_state = "is-upcoming"
        step2_badge_class = ""
        step2_badge_text = ""
    if has_jobs and has_token:
        step2_state = "is-done"
        step2_badge_class = "is-success is-light"
        step2_badge_text = "Done"
    step2_body = (
        "<p class='muted'>jobs.tonton.company works with an MCP agent or client over Streamable HTTP. "
        "Point your client at this endpoint and send your token as a Bearer header.</p>"
        "<dl class='onboarding-config'>"
        "<div><dt>Endpoint</dt>"
        f"<dd><code>{endpoint}</code></dd></div>"
        "<div><dt>Header</dt>"
        "<dd><code>Authorization: Bearer &lt;your-token&gt;</code></dd></div>"
        "</dl>"
        "<p class='muted onboarding-snippet-label'>Example client config</p>"
        f"<pre class='onboarding-snippet'><code>{snippet}</code></pre>"
    )
    step3_body = (
        "<p class='muted'>Once your agent posts a job through MCP, it lands in "
        "<a href='/suggested'>Suggested</a> for you to accept or reject. "
        "Accepted jobs appear on the Kanban board and Calendar.</p>"
        "<p class='onboarding-step-action'>"
        f"<a class='button' href='/suggested'>{icon('inbox')} Open Suggested</a></p>"
    )
    steps = "".join(
        [
            _onboarding_step(
                1,
                "Create your MCP token",
                step1_body,
                state=step1_state,
                badge_class=step1_badge_class,
                badge_text=step1_badge_text,
            ),
            _onboarding_step(
                2,
                "Connect your MCP client",
                step2_body,
                state=step2_state,
                badge_class=step2_badge_class,
                badge_text=step2_badge_text,
            ),
            _onboarding_step(
                3,
                "Review your first suggested job",
                step3_body,
                state="is-done" if has_jobs else "is-upcoming",
                badge_class="is-success is-light" if has_jobs else "",
                badge_text="Done" if has_jobs else "",
            ),
        ]
    )
    skip = (
        "<p class='onboarding-skip muted'><a href='/'>Back to the board</a></p>"
        if has_jobs
        else "<p class='onboarding-skip muted'>Want to look around first? "
        "<a href='/?board=1'>View the empty board</a></p>"
    )
    body = f"""
    <div class="onboarding-page">
      <div class="onboarding-hero">
        <p class="onboarding-kicker">{icon("briefcase", 18)} First-time setup</p>
        <h1 class="title is-3">Welcome to Jobs Tracker</h1>
        <p class="muted page-lead">Connect an MCP agent to start receiving suggested jobs.
        You review each role on this website, then track applications on the board and calendar.</p>
      </div>
      <ol class="onboarding-steps">{steps}</ol>
      {_bot_prompts_section()}
      {skip}
    </div>
    """
    return _page("Welcome", body, session, active="board", copy_script=True)


def _archived_section(status: str, label: str, icon_name: str, jobs: list[dict[str, Any]], session: dict[str, Any]) -> str:
    cards = "".join(_job_card(job, session, show_actions=False) for job in jobs) or "<p class='muted empty-column'>None</p>"
    css_class = "rejected" if status == "rejected" else "archived"
    return (
        f"<details class=\"{css_class}\" id='status-{html.escape(status)}'>"
        f"<summary>{icon(icon_name)} {html.escape(label)} ({len(jobs)})</summary>"
        f"<div class='cards'>{cards}</div></details>"
    )


def _board_page(session: dict[str, Any], notice: str = "") -> str:
    grouped = jobs_by_status()
    columns = []
    for column in ACTIVE_BOARD_COLUMNS:
        jobs = _column_jobs(grouped, column["statuses"])
        cards = "".join(_job_card(job, session, show_actions=False) for job in jobs) or "<p class='muted empty-column'>None</p>"
        columns.append(
            f"<section class='kanban-column' id='status-{html.escape(column['id'])}' data-status='{html.escape(column['id'])}'>"
            f"<h2><span class='column-title'><span class='chip-dot status-{html.escape(column['dot'])}'></span>"
            f"{html.escape(column['label'])}</span>"
            f"<span class='tag is-rounded is-light count'>{len(jobs)}</span></h2>"
            f"<div class='cards'>{cards}</div></section>"
        )
    archived = "".join(
        _archived_section(status, label, icon_name, grouped.get(status, []), session)
        for status, label, icon_name in ARCHIVED_SECTIONS
    )
    active = _active_job_count(grouped)
    noun = "job" if active == 1 else "jobs"
    proposed_count = len(grouped.get("proposed", []))
    body = f"""
    <div class="board-head">
      <div>
        <h1 class="title is-4">Board</h1>
        <p class="muted page-lead">{active} active {noun}</p>
      </div>
      {_status_jumps(grouped)}
    </div>
    {_notice_banner(notice)}
    {_proposed_banner(proposed_count)}
    <div class="board">{''.join(columns)}</div>
    {archived}
    """
    return _page("Board", body, session, active="board")


def _suggested_page(
    session: dict[str, Any],
    error_job_id: str | None = None,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
    notice: str = "",
) -> str:
    grouped = jobs_by_status()
    jobs = grouped.get("proposed", [])
    count = len(jobs)
    noun = "job" if count == 1 else "jobs"
    if jobs:
        cards = "".join(
            _review_card(
                job,
                session,
                error_message=error_message if job.get("id") == error_job_id else "",
                draft_fields=draft_fields if job.get("id") == error_job_id else None,
                field_errors=field_errors if job.get("id") == error_job_id else None,
            )
            for job in jobs
        )
        listing = f"<div class='proposed-list'>{cards}</div>"
    else:
        listing = (
            "<div class='box proposed-empty'>"
            "<h2 class='title is-5'>No suggested jobs</h2>"
            "<p class='muted'>New roles posted for review will appear here. "
            "Accepted applications stay on the board.</p>"
            "<a class='button is-link' href='/'>Go to board</a>"
            "</div>"
        )
    body = f"""
    <div class="proposed-page">
      <div class="proposed-head">
        <h1 class="title is-3">Suggested jobs <span class="tag is-rounded is-link is-light proposed-count">{count}</span></h1>
        <p class="muted page-lead">{count} {noun} waiting for review. Accept a role to add it to the board, or reject it.</p>
      </div>
      {_notice_banner(notice)}
      {listing}
    </div>
    """
    return _page("Suggested jobs", body, session, active="proposed")


def _review_card(
    job: dict[str, Any],
    session: dict[str, Any],
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
) -> str:
    bits = [
        "<div class='card-content'>",
        f"<h2 class='title is-4'>{html.escape(job['title'])}</h2>",
        f"<div class='company'>{icon('building')} {html.escape(job['company'])}</div>",
    ]
    meta_bits = []
    if job.get("location"):
        meta_bits.append(f"<span>{icon('map-pin')} {html.escape(job['location'])}</span>")
    if job.get("salary"):
        meta_bits.append(f"<span>{icon('banknote')} {html.escape(job['salary'])}</span>")
    if job.get("source"):
        meta_bits.append(f"<span>{icon('link')} {html.escape(job['source'])}</span>")
    if meta_bits:
        bits.append(f"<div class='meta'>{''.join(meta_bits)}</div>")
    if job.get("summary"):
        bits.append(f"<p class='wrap review-summary'>{html.escape(job['summary'])}</p>")
    bits.append(_safe_link(job.get("url"), "Job posting"))
    bits.append(
        f"<div><a class='card-link' href='/jobs/{quote(job['id'])}'>{icon('history')} History &amp; meetings</a></div>"
    )
    bits.append(
        _decision_forms(
            job,
            session,
            return_to="/suggested",
            compact=False,
            error_message=error_message,
            draft_fields=draft_fields,
            field_errors=field_errors,
        )
    )
    bits.append("</div>")
    return (
        f"<article class='card job-card review-card' data-job-id='{html.escape(job['id'], quote=True)}'>"
        f"{''.join(bits)}</article>"
    )


def _waiting_tag(waiting_on: str) -> str:
    return (
        f"<div><span class='tag is-warning is-light is-rounded waiting-tag'>"
        f"{icon('hourglass')} Waiting on: {html.escape(waiting_on)}</span></div>"
    )


def _status_pill(status: str) -> str:
    if status not in COLUMN_STATUS_PILLS:
        return ""
    tone = STATUS_TONE.get(status, "is-light")
    return (
        f"<div class='card-pills'><span class='tag is-light is-rounded {tone} status-pill'>"
        f"<span class='chip-dot status-{html.escape(status)}'></span>"
        f"{html.escape(STATUS_LABELS.get(status, status))}</span></div>"
    )


def _job_card(
    job: dict[str, Any],
    session: dict[str, Any],
    show_actions: bool,
    error_message: str = "",
    draft_fields: dict[str, Any] | None = None,
    field_errors: dict[str, str] | None = None,
) -> str:
    status = job.get("status") or ""
    extra = " is-offer" if status == "offer" else ""
    bits = [
        "<div class='card-content'>",
        f"<h3 class='title is-5'>{html.escape(job['title'])}</h3>",
        f"<div class='company'>{icon('building')} {html.escape(job['company'])}</div>",
    ]
    meta_bits = []
    if job.get("location"):
        meta_bits.append(f"<span>{icon('map-pin')} {html.escape(job['location'])}</span>")
    if job.get("salary"):
        meta_bits.append(f"<span>{icon('banknote')} {html.escape(job['salary'])}</span>")
    if meta_bits:
        bits.append(f"<div class='meta'>{''.join(meta_bits)}</div>")
    pill = _status_pill(status)
    if pill:
        bits.append(pill)
    if job.get("waiting_on"):
        bits.append(_waiting_tag(job["waiting_on"]))
    if status == "offer":
        bits.append(f"<div class='offer-line'>{icon('award')} Offer received</div>")
    bits.append(_rejection_reason_html(job))
    bits.append(_safe_link(job.get("url"), "Job posting"))
    bits.append(
        f"<div><a class='card-link' href='/jobs/{quote(job['id'])}'>{icon('history')} History &amp; meetings</a></div>"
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
        f"<article class='card job-card{extra}' data-job-id='{html.escape(job['id'], quote=True)}'>"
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
    <h1 class="title is-4">Calendar</h1>
    <div class="cal-nav">
      <a class="button" href="/calendar?month={html.escape(view['prev_month'], quote=True)}">{icon("chevron-left")} Previous</a>
      <h2 class="title is-5">{month_label}</h2>
      <a class="button" href="/calendar?month={html.escape(view['next_month'], quote=True)}">Next {icon("chevron-right")}</a>
    </div>
    <div class="legend">{legend}</div>
    <div class="month-wrap">
      <table class="table month is-fullwidth">
        <thead><tr><th>Mon</th><th>Tue</th><th>Wed</th><th>Thu</th><th>Fri</th><th>Sat</th><th>Sun</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
    <section class="agenda">
      <h2 class="section-title">{icon("calendar", 18)} Upcoming agenda</h2>
      {agenda}
    </section>
    """
    return _page("Calendar", body, session, active="calendar")


def _calendar_event(event: dict[str, Any]) -> str:
    kind = event.get("type") or "proposed"
    label = _event_title(event) or EVENT_LABELS.get(kind, kind)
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
    tone = STATUS_TONE.get(kind, "is-light")
    parts = [
        "<div class='card-content'>",
        f"<span class='tag is-light is-rounded {tone} event event-{html.escape(kind)}'>{html.escape(EVENT_LABELS.get(kind, kind))}</span>",
        f"<strong>{html.escape(_event_title(event))}</strong>",
        f"<div class='meta'><span>{icon('clock')} {html.escape(_display_time(event.get('at')))}</span>"
        f"<span>{icon('building')} {html.escape(event.get('company') or '')}</span></div>",
    ]
    if event.get("timezone"):
        parts.append(f"<div class='meta'><span>{icon('map-pin')} Timezone: {html.escape(event['timezone'])}</span></div>")
    if event.get("waiting_on"):
        parts.append(_waiting_tag(event["waiting_on"]))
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
    return f"<article class='card'>{''.join(parts)}</article>"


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
        waiting = _waiting_tag(job["waiting_on"])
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
        tone = "is-light" if cancelled else "is-info"
        block = [
            "<div class='card-content'>",
            f"<h3 class='title is-6'>{icon('video')} {html.escape(meeting.get('title') or 'Meeting')}</h3>",
            f"<div class='meta'><span>{icon('clock')} {html.escape(_display_time(meeting.get('start')))} → {html.escape(_display_time(meeting.get('end')))} ({html.escape(meeting.get('timezone') or '')})</span></div>",
            f"<div><span class='tag is-light {tone}'>{html.escape(status)}</span></div>",
        ]
        participants = meeting.get("participants") or []
        if participants:
            block.append("<div class='meta'><span>" + icon("users") + " Participants: " + html.escape(", ".join(participants)) + "</span></div>")
        if meeting.get("note"):
            block.append(f"<p>{html.escape(meeting['note'])}</p>")
        block.append(_safe_link(meeting.get("link"), "Meeting link"))
        block.append("</div>")
        meetings.append(f"<article class='card'>{''.join(block)}</article>")
    history = []
    for entry in job.get("history") or []:
        detail = entry.get("detail") or {}
        detail_text = ", ".join(
            f"{key}: {_history_display_value(value)}" for key, value in detail.items() if value not in ("", None, [])
        )
        action = entry.get("action") or ""
        tone = STATUS_TONE.get(action, "is-link")
        history.append(
            "<li class='history-item'>"
            f"<span class='history-icon tag is-light {tone}'>{icon('circle-dot', 14)}</span>"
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
    tone = STATUS_TONE.get(status, "is-light")
    meta_bits = []
    if job.get("location"):
        meta_bits.append(f"<span>{icon('map-pin')} {html.escape(job['location'])}</span>")
    if job.get("salary"):
        meta_bits.append(f"<span>{icon('banknote')} {html.escape(job['salary'])}</span>")
    offer_line = f"<p class='offer-line'>{icon('award')} Offer received</p>" if status == "offer" else ""
    back_href = "/suggested" if status == "proposed" else "/"
    back_label = "Back to suggested jobs" if status == "proposed" else "Back to board"
    body = f"""
    <p><a class="back-link" href="{back_href}">{icon("arrow-left")} {back_label}</a></p>
    <div class="detail-grid">
      <article class="card job-detail{" is-offer" if status == "offer" else ""}">
        <div class="card-content">
          <h2 class="title is-4">{html.escape(job['title'])}</h2>
          <p class="company">{icon("building")} {html.escape(job['company'])}</p>
          <p><span class="tag is-light is-rounded {tone}">{html.escape(STATUS_LABELS.get(status, status))}</span></p>
          {waiting}
          {applied_line}
          {offer_line}
          {_rejection_reason_html(job)}
          <p class="meta">{''.join(meta_bits)}</p>
          <p class="wrap">{html.escape(job.get('summary') or '')}</p>
          {_safe_link(job.get('url'), 'Job posting')}
          {saved_fields}
          {actions}
          {_delete_job_form(job, session)}
        </div>
      </article>
      <div>
        <h2 class="section-title">{icon("video", 18)} Meetings</h2>
        <div class="meetings">{''.join(meetings) or "<p class='muted'>No meetings.</p>"}</div>
        <h2 class="section-title">{icon("history", 18)} History</h2>
        <ul class="history">{''.join(history) or "<li class='muted'>No history.</li>"}</ul>
      </div>
    </div>
    """
    return _page(job["title"], body, session, active="proposed" if status == "proposed" else "board")


def _delete_job_form(job: dict[str, Any], session: dict[str, Any]) -> str:
    csrf = html.escape(session["csrf"], quote=True)
    job_id = html.escape(job["id"], quote=True)
    return (
        "<details class='delete-job'>"
        f"<summary class='button is-danger is-outlined is-fullwidth'>{icon('trash')} Delete job</summary>"
        "<p>This permanently deletes the job, including its history and meetings. This cannot be undone.</p>"
        f"<form method='post' action='/jobs/{job_id}/delete'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        f"<button class='button is-danger is-fullwidth' type='submit'>Confirm permanent delete</button>"
        "</form></details>"
    )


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
    accept_form_id = html.escape(f"accept-{job['id']}", quote=True)
    if fields:
        form_fields = _render_application_fields(
            fields,
            values=_field_values(fields, job.get("application_fields") or {}, draft_fields),
            field_errors=field_errors or {},
            compact=compact,
            open_details=True,
            id_prefix=job["id"],
        )
        accept_form = (
            f"<form class='accept-form' id='{accept_form_id}' method='post' action='/jobs/{job_id}/accept'>"
            f"<input type='hidden' name='csrf' value='{csrf}'>"
            f"<input type='hidden' name='next' value='{next_value}'>"
            f"{error_html}{form_fields}</form>"
        )
        accept_button = (
            f"<button class='button is-link is-fullwidth' type='submit' form='{accept_form_id}'>"
            f"{icon('check')} Accept</button>"
        )
        reject = _reject_job_form(job, session, return_to)
        return (
            f"<div class='application-actions'>{accept_form}"
            f"<div class='actions'>{accept_button}{reject}</div></div>"
        )
    accept = (
        f"<form class='inline' method='post' action='/jobs/{job_id}/accept'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        f"<input type='hidden' name='next' value='{next_value}'>"
        f"<button class='button is-link is-fullwidth' type='submit'>{icon('check')} Accept</button></form>"
    )
    reject = _reject_job_form(job, session, return_to)
    return f"<div class='actions'>{accept}{reject}</div>"


def _reject_job_form(job: dict[str, Any], session: dict[str, Any], return_to: str) -> str:
    csrf = html.escape(session["csrf"], quote=True)
    job_id = html.escape(job["id"], quote=True)
    next_value = html.escape(return_to, quote=True)
    reason_id = html.escape(f"reject-reason-{job['id']}", quote=True)
    picks = "".join(
        "<button class='button is-light' type='submit' name='quick_reason' "
        f"value='{html.escape(reason, quote=True)}'>{html.escape(reason)}</button>"
        for reason in REJECT_REASONS
    )
    return (
        "<details class='reject-job'>"
        f"<summary class='button is-danger is-outlined is-fullwidth danger'>{icon('x')} Reject</summary>"
        "<p class='muted'>Why reject this job? A reason helps tune future searches. "
        "You can also reject without a reason.</p>"
        f"<form class='reject-form' method='post' action='/jobs/{job_id}/reject'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        f"<input type='hidden' name='next' value='{next_value}'>"
        f"<div class='reject-reasons'>{picks}</div>"
        f"<div class='field'><label class='label' for='{reason_id}'>Other reason</label>"
        f"<div class='control'><input class='input' id='{reason_id}' type='text' name='rejection_reason' "
        "maxlength='500' placeholder='Other reason (e.g. too senior, wrong stack)...'></div></div>"
        "<button class='button is-danger is-fullwidth' type='submit'>Reject</button>"
        "</form></details>"
    )


def _rejection_reason_html(job: dict[str, Any]) -> str:
    if job.get("status") != "rejected":
        return ""
    reason = str(job.get("rejection_reason") or "").strip()
    if not reason:
        return ""
    return f"<p class='rejection-reason wrap'>{icon('x')} Rejected: {html.escape(reason)}</p>"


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
    return f"<div class='application-fields'>{rendered}</div>"


def _render_application_field(field: dict[str, Any], value: Any, error: str, *, id_prefix: str) -> str:
    key = html.escape(str(field.get("key") or ""), quote=True)
    label = html.escape(str(field.get("label") or field.get("key") or ""))
    field_type = field.get("type") or "text"
    required = bool(field.get("required", True))
    required_mark = " *" if required else ""
    help_text = field.get("help_text") or ""
    placeholder = html.escape(str(field.get("placeholder") or ""), quote=True)
    help_html = f"<p class='help'>{html.escape(str(help_text))}</p>" if help_text else ""
    error_html = f"<p class='help is-danger field-error'>{html.escape(error)}</p>" if error else ""
    name = f"field_{key}"
    field_id = html.escape(f"{id_prefix}_{name}", quote=True)
    invalid = " aria-invalid='true'" if error else ""
    invalid_class = " is-danger" if error else ""
    if field_type == "checkbox":
        checked_attr = " checked" if _checkbox_checked(value) else ""
        return (
            f"<div class='field'><label class='checkbox field-checkbox'>"
            f"<input type='checkbox' id='{field_id}' name='{name}' value='true'{checked_attr}{invalid}>"
            f"<span>{label}{required_mark}</span></label>{help_html}{error_html}</div>"
        )
    current = "" if value in (None, False) else str(value)
    escaped_value = html.escape(current, quote=True)
    if field_type == "textarea":
        control = (
            f"<textarea class='textarea{invalid_class}' id='{field_id}' name='{name}' placeholder='{placeholder}'{invalid}>"
            f"{html.escape(current)}</textarea>"
        )
    elif field_type == "select":
        options = ["<option value=''>Select…</option>"]
        for option in field.get("options") or []:
            selected = " selected" if str(option) == current else ""
            options.append(
                f"<option value='{html.escape(str(option), quote=True)}'{selected}>{html.escape(str(option))}</option>"
            )
        control = (
            f"<div class='select is-fullwidth'><select class='{invalid_class.strip()}' id='{field_id}' name='{name}'{invalid}>"
            f"{''.join(options)}</select></div>"
        )
    else:
        input_type = field_type if field_type in {"number", "url"} else "text"
        control = (
            f"<input class='input{invalid_class}' type='{input_type}' id='{field_id}' name='{name}' value='{escaped_value}' "
            f"placeholder='{placeholder}'{invalid}>"
        )
    return (
        f"<div class='field'><label class='label' for='{field_id}'>{label}{required_mark}</label>"
        f"<div class='control'>{control}</div>{help_html}{error_html}</div>"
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
        blocks.append(f"<article class='saved-field'><div class='meta'>{label}</div><div class='wrap'>{body or '—'}</div></article>")
    return f"<section class='saved-fields'><h3 class='title is-6'>Application answers</h3>{''.join(blocks)}</section>"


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
        f"<button class='button is-link' type='submit'>Save answers</button></form></details>"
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


def _event_title(event: dict[str, Any]) -> str:
    title = str(event.get("title") or "")
    if title.startswith("Proposed: "):
        return "Suggested: " + title[len("Proposed: ") :]
    return title


def _history_display_value(value: Any) -> str:
    if isinstance(value, str) and value in STATUS_LABELS:
        return STATUS_LABELS[value]
    return str(value)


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


def _proposed_nav_count() -> int:
    return len(jobs_by_status().get("proposed", []))


def _page(
    title: str,
    body: str,
    session: dict[str, Any] | None,
    active: str = "",
    copy_script: bool = False,
) -> str:
    nav = ""
    if session:
        csrf = html.escape(session["csrf"], quote=True)
        proposed_count = _proposed_nav_count()
        board_class = "button is-link is-selected" if active == "board" else "button"
        proposed_class = "button is-link is-selected" if active == "proposed" else "button"
        calendar_class = "button is-link is-selected" if active == "calendar" else "button"
        tokens_class = "button is-link is-selected" if active == "tokens" else "button"
        count_class = "nav-count is-waiting" if proposed_count else "nav-count is-empty"
        identity = session.get("name") or session.get("email") or ""
        email = session.get("email") or ""
        nav = f"""
        <nav class="site-nav">
          <div class="nav-tabs buttons has-addons">
            <a class="{board_class}" href="/">{icon("layout-dashboard")}<span>Board</span></a>
            <a class="{proposed_class}" href="/suggested">{icon("inbox")}<span>Suggested</span><span class="{count_class}">{proposed_count}</span></a>
            <a class="{calendar_class}" href="/calendar">{icon("calendar")}<span>Calendar</span></a>
            <a class="{tokens_class}" href="/tokens">{icon("key")}<span>MCP Tokens</span></a>
          </div>
          <div class="nav-user">
            <span class="nav-identity" title="{html.escape(email, quote=True)}">{icon("user")} {html.escape(identity)}</span>
            <form method="post" action="/logout">
              <input type="hidden" name="csrf" value="{csrf}">
              <button class="button is-light" type="submit">{icon("log-out")}<span>Sign out</span></button>
            </form>
          </div>
        </nav>
        """
    header = (
        "<header class='site-header'>"
        f"<a class='brand' href='/'><span class='brand-mark'>{icon('briefcase', 18)}</span>"
        f"<span class='brand-name'>Jobs Tracker</span></a>"
        f"{nav}</header>"
    )
    return _document(title, header + f"<main class='site-main'>{body}</main>", copy_script=copy_script)


def _document(title: str, body: str, copy_script: bool = False) -> str:
    script = "<script src='/static/copy.js' defer></script>" if copy_script else ""
    return (
        "<!doctype html><html lang='en' data-theme='light'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<link rel='stylesheet' href='/static/bulma.min.css'>"
        "<link rel='stylesheet' href='/static/app.css'>"
        f"</head><body>{body}{script}</body></html>"
    )
