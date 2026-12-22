from contextvars import ContextVar, Token

_user_id: ContextVar[str | None] = ContextVar("jobs_user_id", default=None)


def set_user_id(user_id: str) -> Token:
    if not user_id or not isinstance(user_id, str):
        raise ValueError("user_id is required")
    return _user_id.set(user_id)


def reset_user_id(token: Token) -> None:
    _user_id.reset(token)


def current_user_id() -> str:
    user_id = _user_id.get()
    if not user_id:
        raise RuntimeError("no authenticated user")
    return user_id


def user_pk(user_id: str | None = None) -> str:
    return f"USER#{user_id or current_user_id()}"
