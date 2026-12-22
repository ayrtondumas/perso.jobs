import json
from urllib.parse import urlencode

import pytest

from jobs.crypto import COOKIE_NAME
from jobs.domain import AppError, FieldValidationError, decide_job, post_job, update_status
from jobs.handler import handler
from jobs.store import get_store
from conftest import MCP_TOKEN, TEST_USER_ID, login, mcp_call, mcp_tool
from jobs.keys import job_sk, tenant_pk


REQUIRED_FIELDS = [
    {
        "key": "cover_letter",
        "label": "Cover letter",
        "type": "textarea",
        "prefill": "I build reliable systems.",
        "placeholder": "Why this role?",
        "help_text": "A short note for the hiring team.",
    },
    {
        "key": "expected_salary",
        "label": "Expected salary",
        "type": "number",
        "prefill": "80000",
    },
    {
        "key": "portfolio_url",
        "label": "Portfolio URL",
        "type": "url",
        "required": False,
        "prefill": "https://cv.example.com/me",
    },
    {
        "key": "notice_period",
        "label": "Notice period",
        "type": "select",
        "options": ["Immediate", "1 month", "3 months"],
        "prefill": "1 month",
    },
    {
        "key": "work_permit",
        "label": "I have a work permit",
        "type": "checkbox",
        "prefill": True,
    },
]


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


def _post_with_fields(make_event, **overrides):
    payload = {
        "title": "Staff Engineer",
        "company": "Northwind",
        "url": "https://jobs.example.com/fields",
        "required_fields": REQUIRED_FIELDS,
    }
    payload.update(overrides)
    _, result, parsed, _ = mcp_tool(make_event, "post_job", payload)
    assert result["isError"] is False
    return parsed


def test_post_job_stores_required_fields_and_prefill(make_event):
    job = _post_with_fields(make_event)
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    listed = mcp_tool(make_event, "list_jobs", {"status": "proposed"})[2]["jobs"][0]
    assert job["status"] == "proposed"
    assert job["application_fields"] == {}
    assert [field["key"] for field in job["required_fields"]] == [
        "cover_letter",
        "expected_salary",
        "portfolio_url",
        "notice_period",
        "work_permit",
    ]
    assert job["required_fields"][0]["prefill"] == "I build reliable systems."
    assert job["required_fields"][0]["type"] == "textarea"
    assert job["required_fields"][4]["prefill"] is True
    assert detail["required_fields"] == job["required_fields"]
    assert listed["required_fields"] == job["required_fields"]
    assert listed["application_fields"] == {}


def test_post_job_without_required_fields_stays_backwards_compatible(make_event):
    _, result, parsed, _ = mcp_tool(
        make_event,
        "post_job",
        {"title": "Plain Role", "company": "Co", "url": "https://jobs.example.com/plain"},
    )
    store = get_store()
    meta = store.get_item(tenant_pk(TEST_USER_ID), job_sk(parsed["id"]))
    meta.pop("required_fields", None)
    meta.pop("application_fields", None)
    store.put_item(meta)
    detail = mcp_tool(make_event, "get_job", {"job_id": parsed["id"]})[2]
    listed = mcp_tool(make_event, "list_jobs")[2]["jobs"][0]
    assert result["isError"] is False
    assert parsed["required_fields"] == []
    assert parsed["application_fields"] == {}
    assert detail["required_fields"] == []
    assert listed["required_fields"] == []
    accepted = decide_job(parsed["id"], "accepted", actor="user")
    assert accepted["status"] == "accepted"
    assert accepted["application_fields"] == {}


@pytest.mark.parametrize(
    "required_fields, snippet",
    [
        ([{"key": "cover_letter", "label": "Cover"}, {"key": "cover_letter", "label": "Again"}], "unique"),
        ([{"key": "CoverLetter", "label": "Cover"}], "identifier"),
        ([{"key": "cover-letter", "label": "Cover"}], "identifier"),
        ([{"key": "cover_letter"}], "label"),
        ([{"key": "cover_letter", "label": "Cover", "type": "email"}], "type"),
        ([{"key": "notice_period", "label": "Notice", "type": "select"}], "options"),
        ([{"key": "cover_letter", "label": "Cover", "options": ["A"]}], "options"),
        ("cover_letter", "list"),
    ],
)
def test_post_job_rejects_invalid_required_fields(make_event, required_fields, snippet):
    _, result, _, text = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Bad Fields",
            "company": "Co",
            "url": "https://jobs.example.com/bad-fields",
            "required_fields": required_fields,
        },
    )
    assert result["isError"] is True
    assert snippet in text


def test_duplicate_proposed_job_can_attach_required_fields(make_event):
    first = mcp_tool(
        make_event,
        "post_job",
        {"title": "Role", "company": "Co", "url": "https://jobs.example.com/attach"},
    )[2]
    second = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Role",
            "company": "Co",
            "url": "https://jobs.example.com/attach",
            "required_fields": [{"key": "cover_letter", "label": "Cover letter", "prefill": "Hello"}],
        },
    )[2]
    assert first["required_fields"] == []
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert second["required_fields"][0]["key"] == "cover_letter"
    assert second["required_fields"][0]["prefill"] == "Hello"


def test_set_required_fields_only_on_proposed_jobs(make_event):
    job = mcp_tool(
        make_event,
        "post_job",
        {"title": "Role", "company": "Co", "url": "https://jobs.example.com/set-fields"},
    )[2]
    updated = mcp_tool(
        make_event,
        "set_required_fields",
        {
            "job_id": job["id"],
            "required_fields": [{"key": "motivation", "label": "Motivation", "type": "textarea"}],
        },
    )[2]
    decide_job(
        job["id"],
        "accepted",
        actor="user",
        application_fields={"motivation": "I care about this work."},
    )
    _, blocked, _, text = mcp_tool(
        make_event,
        "set_required_fields",
        {"job_id": job["id"], "required_fields": [{"key": "other", "label": "Other"}]},
    )
    assert updated["required_fields"][0]["key"] == "motivation"
    assert blocked["isError"] is True
    assert "proposed" in text


def test_website_accept_requires_fields_and_preserves_proposed_status(make_event):
    session = _session_cookie(make_event)
    job = _post_with_fields(make_event, url="https://jobs.example.com/need-fields")
    proposed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(proposed["body"])
    refused = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode(
                {
                    "csrf": csrf,
                    "next": "/suggested",
                    "field_cover_letter": "Draft letter",
                    "field_expected_salary": "90000",
                    "field_notice_period": "1 month",
                }
            ),
        ),
        None,
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert "Cover letter" in proposed["body"]
    assert "I build reliable systems." in proposed["body"]
    assert "Accept" in proposed["body"]
    assert refused["statusCode"] == 400
    assert "Suggested jobs" in refused["body"]
    assert "required" in refused["body"].lower()
    assert "Draft letter" in refused["body"]
    assert "90000" in refused["body"]
    assert detail["status"] == "proposed"
    assert detail["application_fields"] == {}


def test_website_accept_saves_application_fields_and_user_history(make_event):
    session = _session_cookie(make_event)
    job = _post_with_fields(make_event, url="https://jobs.example.com/save-fields")
    proposed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(proposed["body"])
    accepted = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode(
                {
                    "csrf": csrf,
                    "next": f"/jobs/{job['id']}",
                    "field_cover_letter": "Please consider my application.",
                    "field_expected_salary": "91000",
                    "field_portfolio_url": "https://cv.example.com/updated",
                    "field_notice_period": "3 months",
                    "field_work_permit": "true",
                }
            ),
        ),
        None,
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    listed = mcp_tool(make_event, "list_jobs", {"status": "accepted"})[2]["jobs"]
    page = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    history = next(entry for entry in detail["history"] if entry["action"] == "accepted")
    assert accepted["statusCode"] == 302
    assert detail["status"] == "accepted"
    assert detail["application_fields"]["cover_letter"] == "Please consider my application."
    assert detail["application_fields"]["expected_salary"] == "91000"
    assert detail["application_fields"]["work_permit"] is True
    assert listed[0]["application_fields"] == detail["application_fields"]
    assert history["actor"] == "user"
    assert "cover_letter" in history["detail"]["application_field_keys"]
    assert "Please consider my application." not in str(history["detail"])
    assert "Please consider my application." in page["body"]
    assert "Application answers" in page["body"]
    assert "Edit application answers" in page["body"]


def test_website_reject_does_not_require_fields(make_event):
    session = _session_cookie(make_event)
    job = _post_with_fields(make_event, url="https://jobs.example.com/reject-fields")
    proposed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(proposed["body"])
    rejected = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/reject",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf}),
        ),
        None,
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert rejected["statusCode"] == 302
    assert detail["status"] == "rejected"
    assert detail["application_fields"] == {}


def test_user_can_edit_application_fields_while_accepted(make_event):
    session = _session_cookie(make_event)
    job = post_job(
        {
            "title": "Editable",
            "company": "Co",
            "url": "https://jobs.example.com/edit-fields",
            "required_fields": [{"key": "cover_letter", "label": "Cover letter", "type": "textarea"}],
        }
    )
    decide_job(job["id"], "accepted", actor="user", application_fields={"cover_letter": "First draft"})
    page = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(page["body"])
    saved = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/fields",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "field_cover_letter": "Revised letter"}),
        ),
        None,
    )
    update_status({"job_id": job["id"], "status": "applied", "note": "sent"}, actor="ops")
    blocked = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/fields",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"csrf": csrf, "field_cover_letter": "Too late"}),
        ),
        None,
    )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert saved["statusCode"] == 302
    assert blocked["statusCode"] == 409
    assert detail["application_fields"]["cover_letter"] == "Revised letter"
    assert detail["status"] == "applied"


def test_ops_cannot_accept_reject_or_overwrite_application_fields(make_event):
    job = _post_with_fields(make_event, url="https://jobs.example.com/ops-lock")
    listed = json.loads(mcp_call(make_event, "tools/list")["body"])
    names = {tool["name"] for tool in listed["result"]["tools"]}
    _, accept, _, _ = mcp_tool(make_event, "update_status", {"job_id": job["id"], "status": "accepted"})
    _, reject, _, _ = mcp_tool(make_event, "update_status", {"job_id": job["id"], "status": "rejected"})
    decide_job(
        job["id"],
        "accepted",
        actor="user",
        application_fields={
            "cover_letter": "User answer",
            "expected_salary": "88000",
            "notice_period": "1 month",
            "work_permit": True,
        },
    )
    moved = mcp_tool(
        make_event,
        "update_status",
        {
            "job_id": job["id"],
            "status": "applied",
            "application_fields": {"cover_letter": "ops overwrite"},
        },
    )[2]
    with pytest.raises(AppError):
        decide_job(job["id"], "rejected", actor="ops")
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert "accept_job" not in names
    assert "reject_job" not in names
    assert "update_application_fields" not in names
    assert accept["isError"] is True
    assert reject["isError"] is True
    assert moved["status"] == "applied"
    assert detail["application_fields"]["cover_letter"] == "User answer"
    assert "ops overwrite" not in str(detail["application_fields"])


def test_invalid_url_field_is_rejected_on_accept(make_event):
    job = post_job(
        {
            "title": "URL Role",
            "company": "Co",
            "url": "https://jobs.example.com/url-field",
            "required_fields": [{"key": "portfolio_url", "label": "Portfolio", "type": "url"}],
        }
    )
    with pytest.raises(FieldValidationError):
        decide_job(
            job["id"],
            "accepted",
            actor="user",
            application_fields={"portfolio_url": "javascript:alert(1)"},
        )
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert detail["status"] == "proposed"


def test_xss_payloads_in_fields_are_escaped(make_event):
    session = _session_cookie(make_event)
    payload = "<script>alert(1)</script>"
    job = post_job(
        {
            "title": "XSS Role",
            "company": "Co",
            "url": "https://jobs.example.com/xss-fields",
            "required_fields": [
                {
                    "key": "cover_letter",
                    "label": payload,
                    "type": "textarea",
                    "prefill": payload,
                    "placeholder": payload,
                    "help_text": payload,
                },
                {
                    "key": "notice_period",
                    "label": "Notice",
                    "type": "select",
                    "options": [payload, "1 month"],
                    "required": False,
                },
            ],
        }
    )
    proposed = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    csrf = _csrf_from_html(proposed["body"])
    handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode(
                {
                    "csrf": csrf,
                    "field_cover_letter": payload,
                    "field_notice_period": "1 month",
                }
            ),
        ),
        None,
    )
    accepted = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    for body in (proposed["body"], detail["body"], accepted["body"]):
        assert payload not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_csrf_still_required_on_accept_reject_and_field_updates(make_event):
    session = _session_cookie(make_event)
    job = _post_with_fields(make_event, url="https://jobs.example.com/csrf-fields")
    missing_accept = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/accept",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"field_cover_letter": "Hello"}),
        ),
        None,
    )
    missing_reject = handler(
        make_event("POST", f"/jobs/{job['id']}/reject", cookies=[f"{COOKIE_NAME}={session}"], body=""),
        None,
    )
    decide_job(
        job["id"],
        "accepted",
        actor="user",
        application_fields={
            "cover_letter": "Hello",
            "expected_salary": "1",
            "notice_period": "1 month",
            "work_permit": True,
        },
    )
    missing_fields = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/fields",
            cookies=[f"{COOKIE_NAME}={session}"],
            body=urlencode({"field_cover_letter": "Hello"}),
        ),
        None,
    )
    bearer = handler(
        make_event(
            "POST",
            f"/jobs/{job['id']}/accept",
            headers={"authorization": f"Bearer {MCP_TOKEN}"},
            body=urlencode({"csrf": "x"}),
        ),
        None,
    )
    assert missing_accept["statusCode"] == 403
    assert missing_reject["statusCode"] == 403
    assert missing_fields["statusCode"] == 403
    assert bearer["statusCode"] == 401


def test_mcp_requires_token_for_required_fields_tools(make_event):
    missing = mcp_call(
        make_event,
        "tools/call",
        {
            "name": "post_job",
            "arguments": {
                "title": "X",
                "company": "Y",
                "url": "https://jobs.example.com/token-fields",
                "required_fields": REQUIRED_FIELDS,
            },
        },
        token=None,
    )
    assert missing["statusCode"] == 401


def test_post_job_and_set_required_fields_accept_prefill_aliases(make_event):
    posted = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Alias Role",
            "company": "Co",
            "url": "https://jobs.example.com/prefill-aliases",
            "required_fields": [
                {"key": "cover_letter", "label": "Cover letter", "type": "textarea", "default": "From default"},
                {"key": "portfolio_url", "label": "Portfolio", "type": "url", "value": "https://cv.example.com/alias"},
                {
                    "key": "notice_period",
                    "label": "Notice period",
                    "prefill": "Wins",
                    "default": "Ignored default",
                    "value": "Ignored value",
                },
                {"key": "start_window", "label": "Start window", "prefill": "", "default": "Soon"},
                {"key": "work_permit", "label": "Work permit", "type": "checkbox", "value": True},
            ],
        },
    )[2]
    updated = mcp_tool(
        make_event,
        "set_required_fields",
        {
            "job_id": posted["id"],
            "required_fields": [
                {"key": "motivation", "label": "Motivation", "type": "textarea", "default": "Alias motivation"},
                {"key": "salary_ask", "label": "Salary", "type": "number", "value": "91000"},
            ],
        },
    )[2]
    listed = json.loads(mcp_call(make_event, "tools/list")["body"])
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    post_props = tools["post_job"]["inputSchema"]["properties"]["required_fields"]["items"]["properties"]
    set_props = tools["set_required_fields"]["inputSchema"]["properties"]["required_fields"]["items"]["properties"]
    assert posted["status"] == "proposed"
    assert posted["required_fields"][0]["prefill"] == "From default"
    assert posted["required_fields"][1]["prefill"] == "https://cv.example.com/alias"
    assert posted["required_fields"][2]["prefill"] == "Wins"
    assert posted["required_fields"][3]["prefill"] == "Soon"
    assert posted["required_fields"][4]["prefill"] is True
    assert "default" not in posted["required_fields"][0]
    assert "value" not in posted["required_fields"][1]
    assert updated["required_fields"][0]["prefill"] == "Alias motivation"
    assert updated["required_fields"][1]["prefill"] == "91000"
    assert updated["status"] == "proposed"
    for props in (post_props, set_props):
        assert "prefill" in props
        assert "default" in props
        assert "value" in props
    assert "default" in tools["post_job"]["description"]
    assert "value" in tools["post_job"]["description"]
    assert "prefill" in tools["set_required_fields"]["description"]
    assert "default" in tools["set_required_fields"]["description"]
    assert "value" in tools["set_required_fields"]["description"]


def test_set_required_fields_keeps_application_fields_on_proposed_jobs(make_event):
    job = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Keep answers",
            "company": "Co",
            "url": "https://jobs.example.com/keep-answers",
            "required_fields": [{"key": "cover_letter", "label": "Cover letter", "prefill": "Hello"}],
        },
    )[2]
    store = get_store()
    meta = store.get_item(tenant_pk(TEST_USER_ID), job_sk(job["id"]))
    meta["application_fields"] = {"cover_letter": "User draft"}
    store.put_item(meta)
    updated = mcp_tool(
        make_event,
        "set_required_fields",
        {
            "job_id": job["id"],
            "required_fields": [{"key": "motivation", "label": "Motivation", "default": "Because"}],
        },
    )[2]
    detail = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert updated["status"] == "proposed"
    assert updated["required_fields"][0]["key"] == "motivation"
    assert updated["required_fields"][0]["prefill"] == "Because"
    assert updated["application_fields"] == {"cover_letter": "User draft"}
    assert detail["application_fields"] == {"cover_letter": "User draft"}
    decide_job(job["id"], "accepted", actor="user", application_fields={"motivation": "Ready"})
    _, blocked, _, text = mcp_tool(
        make_event,
        "set_required_fields",
        {"job_id": job["id"], "required_fields": [{"key": "other", "label": "Other", "value": "Nope"}]},
    )
    after = mcp_tool(make_event, "get_job", {"job_id": job["id"]})[2]
    assert blocked["isError"] is True
    assert "proposed" in text
    assert after["status"] == "accepted"
    assert after["required_fields"][0]["key"] == "motivation"
    assert after["application_fields"]["motivation"] == "Ready"


def test_post_job_updates_required_fields_on_existing_proposed_job(make_event):
    first = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Role",
            "company": "Co",
            "url": "https://jobs.example.com/replace-fields",
            "required_fields": [{"key": "cover_letter", "label": "Cover letter", "prefill": "First"}],
        },
    )[2]
    store = get_store()
    meta = store.get_item(tenant_pk(TEST_USER_ID), job_sk(first["id"]))
    meta["application_fields"] = {"cover_letter": "Keep me"}
    store.put_item(meta)
    second = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Role",
            "company": "Co",
            "url": "https://jobs.example.com/replace-fields",
            "required_fields": [
                {"key": "motivation", "label": "Motivation", "type": "textarea", "default": "Updated via post_job"},
                {"key": "salary_ask", "label": "Salary", "type": "number", "value": "88000"},
            ],
        },
    )[2]
    decide_job(
        first["id"],
        "accepted",
        actor="user",
        application_fields={"motivation": "Accepted later", "salary_ask": "88000"},
    )
    third = mcp_tool(
        make_event,
        "post_job",
        {
            "title": "Role",
            "company": "Co",
            "url": "https://jobs.example.com/replace-fields",
            "required_fields": [{"key": "other", "label": "Other", "prefill": "Should not apply"}],
        },
    )[2]
    detail = mcp_tool(make_event, "get_job", {"job_id": first["id"]})[2]
    assert first["status"] == "proposed"
    assert second["duplicate"] is True
    assert second["id"] == first["id"]
    assert second["status"] == "proposed"
    assert [field["key"] for field in second["required_fields"]] == ["motivation", "salary_ask"]
    assert second["required_fields"][0]["prefill"] == "Updated via post_job"
    assert second["required_fields"][1]["prefill"] == "88000"
    assert second["application_fields"] == {"cover_letter": "Keep me"}
    assert third["duplicate"] is True
    assert third["status"] == "accepted"
    assert [field["key"] for field in detail["required_fields"]] == ["motivation", "salary_ask"]
    assert detail["application_fields"]["motivation"] == "Accepted later"
    assert "other" not in {field["key"] for field in detail["required_fields"]}


def test_suggested_ui_labels_keep_proposed_mcp_status(make_event):
    session = _session_cookie(make_event)
    job = mcp_tool(
        make_event,
        "post_job",
        {"title": "Label Role", "company": "Co", "url": "https://jobs.example.com/label-role"},
    )[2]
    suggested = handler(make_event("GET", "/suggested", cookies=[f"{COOKIE_NAME}={session}"]), None)
    detail = handler(make_event("GET", f"/jobs/{job['id']}", cookies=[f"{COOKIE_NAME}={session}"]), None)
    calendar = handler(make_event("GET", "/calendar", cookies=[f"{COOKIE_NAME}={session}"]), None)
    listed = mcp_tool(make_event, "list_jobs", {"status": "proposed"})[2]["jobs"][0]
    stored = get_store().get_item(tenant_pk(TEST_USER_ID), job_sk(job["id"]))
    assert job["status"] == "proposed"
    assert listed["status"] == "proposed"
    assert stored["status"] == "proposed"
    assert "Suggested jobs" in suggested["body"]
    assert "Suggested" in suggested["body"]
    assert "Proposed" not in suggested["body"]
    assert "Suggested" in detail["body"]
    assert "status: Suggested" in detail["body"]
    assert "Suggested" in calendar["body"]
    assert "Label Role" not in calendar["body"]
    assert "Suggested: Label Role" not in calendar["body"]
    assert "Proposed" not in calendar["body"]
