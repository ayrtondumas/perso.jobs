import os

OPS_TOKEN_PARAM = "/jobs/ops-token"
USER_SECRET_PARAM = "/jobs/user-secret"

_cache: dict[str, str] = {}


def clear_cache() -> None:
    _cache.clear()


def get_secret(name: str) -> str:
    cached = _cache.get(name)
    if cached is not None:
        return cached
    value = _fetch(name)
    _cache[name] = value
    return value


def ops_token() -> str:
    return get_secret(OPS_TOKEN_PARAM)


def user_secret() -> str:
    return get_secret(USER_SECRET_PARAM)


def _fetch(name: str) -> str:
    import boto3

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "eu-north-1"
    client = boto3.client("ssm", region_name=region)
    response = client.get_parameter(Name=name, WithDecryption=True)
    return response["Parameter"]["Value"]
