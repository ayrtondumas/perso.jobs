import os

GOOGLE_CLIENT_ID_PARAM = "/jobs/google-client-id"
GOOGLE_CLIENT_SECRET_PARAM = "/jobs/google-client-secret"
SESSION_SECRET_PARAM = "/jobs/session-secret"
USER_SECRET_PARAM = "/jobs/user-secret"
OWNER_EMAIL_PARAM = "/jobs/owner-email"

_cache: dict[str, str] = {}
_MISSING = object()


class SecretNotFound(Exception):
    pass


def clear_cache() -> None:
    _cache.clear()


def get_secret(name: str) -> str:
    cached = _cache.get(name)
    if cached is not None:
        return cached
    value = _fetch(name)
    _cache[name] = value
    return value


def get_optional_secret(name: str) -> str | None:
    cached = _cache.get(name, _MISSING)
    if cached is _MISSING:
        try:
            value = _fetch(name)
        except SecretNotFound:
            return None
        _cache[name] = value
        return value
    return cached  # type: ignore[return-value]


def google_client_id() -> str:
    return get_secret(GOOGLE_CLIENT_ID_PARAM)


def google_client_secret() -> str:
    return get_secret(GOOGLE_CLIENT_SECRET_PARAM)


def session_secret() -> str:
    value = get_optional_secret(SESSION_SECRET_PARAM)
    if value:
        return value
    return get_secret(USER_SECRET_PARAM)


def owner_email() -> str | None:
    value = get_optional_secret(OWNER_EMAIL_PARAM)
    if not value:
        return None
    text = value.strip()
    return text or None


def _fetch(name: str) -> str:
    import boto3
    from botocore.exceptions import ClientError

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "eu-north-1"
    client = boto3.client("ssm", region_name=region)
    try:
        response = client.get_parameter(Name=name, WithDecryption=True)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ParameterNotFound":
            raise SecretNotFound(name) from exc
        raise
    return response["Parameter"]["Value"]
