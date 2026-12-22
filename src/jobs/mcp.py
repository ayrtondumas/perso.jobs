import json
from typing import Any

from jobs.domain import (
    AppError,
    add_meeting,
    cancel_meeting,
    get_job,
    list_jobs,
    list_meetings,
    post_job,
    set_required_fields,
    update_meeting,
    update_status,
)
from jobs.http import body_of, empty_response, headers_of, json_response

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "jobs", "version": "0.1.0"}

TOOLS = [
    {
        "name": "post_job",
        "description": "Post a job. By default creates status proposed for the user to accept or reject, and deduplicates on the normalized URL without changing status. Set already_applied to true to log an already-submitted application directly as applied, skipping proposed and accepted. already_applied also promotes an existing proposed job with the same normalized URL to applied; rejected jobs and jobs already applied or later are left unchanged. waiting_on and note are used only when already_applied is true. Optional required_fields are shown to the user on Accept. Each field may set prefill, or the aliases default and then value, for the website default. If this URL already exists as a proposed job and already_applied is not true, provided required_fields replace that job's required_fields in place without changing status or application_fields. Non-proposed jobs are left unchanged.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "company": {"type": "string"},
                "url": {"type": "string"},
                "location": {"type": "string"},
                "salary": {"type": "string"},
                "summary": {"type": "string"},
                "source": {"type": "string"},
                "already_applied": {
                    "type": "boolean",
                    "description": "When true, log an already-submitted application as applied. Defaults to false. Must be a boolean if provided.",
                },
                "waiting_on": {
                    "type": "string",
                    "description": "Who or what the application is waiting on. Applied only when already_applied is true.",
                },
                "note": {
                    "type": "string",
                    "description": "History note recorded when already_applied is true.",
                },
                "required_fields": {
                    "type": "array",
                    "description": "Fields the user must review before accepting. Prefill from the CV when possible using prefill, or the aliases default and value. The user submits answers as application_fields on Accept.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {
                                "type": "string",
                                "description": "Unique lowercase identifier, e.g. cover_letter or expected_salary.",
                            },
                            "label": {"type": "string", "description": "Human-readable label shown on the website."},
                            "type": {
                                "type": "string",
                                "enum": ["text", "textarea", "number", "url", "select", "checkbox"],
                                "description": "Input type. Defaults to text.",
                            },
                            "required": {
                                "type": "boolean",
                                "description": "Whether the user must fill this field to accept. Defaults to true.",
                            },
                            "prefill": {
                                "description": "Default value from the user's CV. String for most types; boolean or boolean string for checkbox. If omitted or empty, default is used, then value.",
                            },
                            "default": {
                                "description": "Alias for prefill. Used only when prefill is omitted or empty.",
                            },
                            "value": {
                                "description": "Alias for prefill. Used only when prefill and default are omitted or empty.",
                            },
                            "placeholder": {"type": "string"},
                            "help_text": {"type": "string"},
                            "options": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Allowed values when type is select.",
                            },
                        },
                        "required": ["key", "label"],
                    },
                },
            },
            "required": ["title", "company", "url"],
        },
    },
    {
        "name": "set_required_fields",
        "description": "Replace required_fields on a proposed job before the user accepts. Each field may set prefill, or the aliases default and then value. Cannot accept, reject, or change the user's application_fields. Refuses jobs that are not proposed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "required_fields": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "label": {"type": "string"},
                            "type": {
                                "type": "string",
                                "enum": ["text", "textarea", "number", "url", "select", "checkbox"],
                            },
                            "required": {"type": "boolean"},
                            "prefill": {
                                "description": "Default value shown on the website. If omitted or empty, default is used, then value.",
                            },
                            "default": {
                                "description": "Alias for prefill. Used only when prefill is omitted or empty.",
                            },
                            "value": {
                                "description": "Alias for prefill. Used only when prefill and default are omitted or empty.",
                            },
                            "placeholder": {"type": "string"},
                            "help_text": {"type": "string"},
                            "options": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["key", "label"],
                    },
                },
            },
            "required": ["job_id", "required_fields"],
        },
    },
    {
        "name": "list_jobs",
        "description": "List jobs, optionally filtered by status. Paginated. Each job includes required_fields, the user's application_fields, and rejection_reason. Rejected jobs include the user's rejection_reason so future searches can be tuned, for example too senior or wrong stack. list_jobs with status rejected returns past rejections and why.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "limit": {"type": "integer"},
                "cursor": {"type": "string"},
            },
        },
    },
    {
        "name": "get_job",
        "description": "Get a job with its full history, meetings, required_fields, the user's application_fields, and rejection_reason. When the job is rejected, rejection_reason is on the job and in the rejected history entry.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    {
        "name": "update_status",
        "description": "Update the status of a job the user has accepted. Cannot accept or reject jobs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "status": {"type": "string"},
                "waiting_on": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["job_id", "status"],
        },
    },
    {
        "name": "add_meeting",
        "description": "Add a meeting for a job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "timezone": {"type": "string"},
                "link": {"type": "string"},
                "participants": {"type": "array", "items": {"type": "string"}},
                "title": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["job_id", "start", "end", "timezone"],
        },
    },
    {
        "name": "update_meeting",
        "description": "Update a meeting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "meeting_id": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "timezone": {"type": "string"},
                "link": {"type": "string"},
                "participants": {"type": "array", "items": {"type": "string"}},
                "title": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["job_id", "meeting_id"],
        },
    },
    {
        "name": "cancel_meeting",
        "description": "Cancel a meeting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "meeting_id": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["job_id", "meeting_id"],
        },
    },
    {
        "name": "list_meetings",
        "description": "List meetings, upcoming first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "cursor": {"type": "string"},
                "job_id": {"type": "string"},
            },
        },
    },
]


def handle_mcp(event: dict[str, Any], method: str) -> dict[str, Any]:
    if method == "GET":
        return empty_response(405, {"allow": "POST, DELETE"})
    if method == "DELETE":
        return empty_response(200)
    if method == "OPTIONS":
        return empty_response(204, {"allow": "POST, DELETE, OPTIONS"})
    if method != "POST":
        return empty_response(405, {"allow": "POST, DELETE"})

    raw = body_of(event)
    if not raw:
        return json_response(400, {"error": "empty body"})
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return json_response(400, {"error": "invalid json"})

    if isinstance(payload, list):
        responses = []
        for item in payload:
            result = _dispatch(item)
            if result is not None:
                responses.append(result)
        if not responses:
            return empty_response(202)
        return json_response(200, responses, extra_headers=_session_headers())

    result = _dispatch(payload)
    if result is None:
        return empty_response(202, extra_headers=_session_headers())
    return json_response(200, result, extra_headers=_session_headers())


def _session_headers() -> dict[str, str]:
    return {"mcp-session-id": "jobs-session"}


def _dispatch(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _rpc_error(None, -32600, "invalid request")
    rpc_id = message.get("id", None)
    method = message.get("method")
    is_notification = "id" not in message
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        if is_notification:
            return None
        return _rpc_error(rpc_id, -32600, "invalid request")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        if is_notification:
            return None
        return _rpc_error(rpc_id, -32602, "invalid params")

    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        }
        return None if is_notification else _rpc_result(rpc_id, result)
    if method in {"notifications/initialized", "notifications/cancelled"}:
        return None
    if method == "ping":
        return None if is_notification else _rpc_result(rpc_id, {})
    if method == "tools/list":
        return None if is_notification else _rpc_result(rpc_id, {"tools": TOOLS})
    if method == "tools/call":
        result = _call_tool(params)
        return None if is_notification else _rpc_result(rpc_id, result)
    if is_notification:
        return None
    return _rpc_error(rpc_id, -32601, f"method not found: {method}")


def _call_tool(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _tool_error("arguments must be an object")
    handlers = {
        "post_job": lambda: post_job(arguments, actor="ops"),
        "set_required_fields": lambda: set_required_fields(arguments, actor="ops"),
        "list_jobs": lambda: list_jobs(arguments.get("status"), arguments.get("limit"), arguments.get("cursor")),
        "get_job": lambda: get_job(arguments.get("job_id")),
        "update_status": lambda: update_status(arguments, actor="ops"),
        "add_meeting": lambda: add_meeting(arguments, actor="ops"),
        "update_meeting": lambda: update_meeting(arguments, actor="ops"),
        "cancel_meeting": lambda: cancel_meeting(arguments, actor="ops"),
        "list_meetings": lambda: list_meetings(arguments.get("limit"), arguments.get("cursor"), arguments.get("job_id")),
    }
    handler = handlers.get(name)
    if handler is None:
        return _tool_error(f"unknown tool: {name}")
    try:
        result = handler()
    except AppError as exc:
        return _tool_error(exc.message)
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "isError": False,
    }


def _tool_error(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


def _rpc_result(rpc_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def _rpc_error(rpc_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}


def wants_json(event: dict[str, Any]) -> bool:
    accept = headers_of(event).get("accept", "")
    return (not accept) or ("application/json" in accept) or ("*/*" in accept) or ("text/event-stream" in accept)
