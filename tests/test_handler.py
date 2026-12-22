import json

import pytest

from jobs.handler import handler


@pytest.fixture
def make_event():
    return lambda method, path: {"requestContext": {"http": {"method": method, "path": path}}}


def test_health_is_ok(make_event):
    # given
    event = make_event("GET", "/health")

    # when
    response = handler(event, None)

    # then
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"status": "ok"}


@pytest.mark.parametrize("method, path", [("GET", "/"), ("POST", "/health"), ("POST", "/mcp")])
def test_everything_else_is_not_found(make_event, method, path):
    # given
    event = make_event(method, path)

    # when
    response = handler(event, None)

    # then
    assert response["statusCode"] == 404
