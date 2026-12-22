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


def test_health_rejects_post(make_event):
    response = handler(make_event("POST", "/health"), None)
    assert response["statusCode"] in {302, 401, 404}


def test_unknown_get_redirects_to_login(make_event):
    response = handler(make_event("GET", "/"), None)
    assert response["statusCode"] == 302
    assert response["headers"]["location"] == "/login"
