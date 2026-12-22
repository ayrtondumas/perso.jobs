"""DynamoDB keys for the single-table, no-GSI multi-tenant layout."""

from jobs.tenant import user_pk

PROFILE_SK = "PROFILE"
TOKEN_SK = "META"
AUTH_SK = "AUTH"


def job_sk(job_id: str) -> str:
    return f"JOB#{job_id}"


def history_sk(job_id: str, at: str, entry_id: str) -> str:
    return f"JOB#{job_id}#HIST#{at}#{entry_id}"


def history_prefix(job_id: str) -> str:
    return f"JOB#{job_id}#HIST#"


def meeting_sk(job_id: str, meeting_id: str) -> str:
    return f"JOB#{job_id}#MEET#{meeting_id}"


def meeting_prefix(job_id: str) -> str:
    return f"JOB#{job_id}#MEET#"


def url_sk(normalized_url: str) -> str:
    return f"URL#{normalized_url}"


def jobs_index_sk(created_at: str, job_id: str) -> str:
    return f"JOBS#{created_at}#{job_id}"


def jobs_index_prefix() -> str:
    return "JOBS#"


def status_index_sk(status: str, created_at: str, job_id: str) -> str:
    return f"STATUS#{status}#{created_at}#{job_id}"


def status_index_prefix(status: str) -> str:
    return f"STATUS#{status}#"


def meetings_index_sk(start: str, meeting_id: str) -> str:
    return f"MEETINGS#{start}#{meeting_id}"


def meetings_index_prefix() -> str:
    return "MEETINGS#"


def event_sk(day: str, at: str, event_id: str) -> str:
    return f"EVENTS#{day}#{at}#{event_id}"


def events_prefix(day_prefix: str | None = None) -> str:
    if day_prefix:
        return f"EVENTS#{day_prefix}"
    return "EVENTS#"


def token_lookup_pk(token_hash: str) -> str:
    return f"TOKEN#{token_hash}"


def email_auth_pk(email: str) -> str:
    return f"EMAIL#{email}"


def user_token_sk(token_id: str) -> str:
    return f"TOKEN#{token_id}"


def user_token_prefix() -> str:
    return "TOKEN#"


def tenant_pk(user_id: str | None = None) -> str:
    return user_pk(user_id)
