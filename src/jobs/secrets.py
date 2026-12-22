import os

GOOGLE_CLIENT_ID_PARAM = "/jobs/auth/google/client"
GOOGLE_CLIENT_SECRET_PARAM = "/jobs/auth/google/secret"
SESSION_SECRET_PARAM = "/jobs/session-secret"

_cache: dict[str, str] = {}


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


def google_client_id() -> str:
    return get_secret(GOOGLE_CLIENT_ID_PARAM)


def google_client_secret() -> str:
    return get_secret(GOOGLE_CLIENT_SECRET_PARAM)


def session_secret() -> str:
    return get_secret(SESSION_SECRET_PARAM)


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
