"""The ``POST /api/ask`` request body cap (docs/api.md, the Ask section).

A question carries at most five base64 images of at most 10 MB each, the
Claude API's own limit per image, so a larger body can never be a question the
model would take. Without a cap the api read and parsed a body of any size
before refusing it: on a local stack a 110 MB body raised the api's memory by
about 200 MiB of its 512 MiB, and the 422 sent all 110 MB back. Now a body
over the cap is refused with ``413`` before it is parsed, and a refused image
is not echoed.
"""

import pytest

from library.api import ask as ask_api
from tests.conftest import AuthUser, OpenClient

pytestmark = pytest.mark.integration

#: A small cap stands in for the real one, so the bodies here stay small.
_CAP: int = 4096


@pytest.fixture
def small_cap(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(ask_api, "ASK_BODY_CAP_BYTES", _CAP)
    return _CAP


def test_an_image_is_at_most_the_claude_apis_10_mb() -> None:
    """The Claude API refuses a base64 image over 10 MB; reading one is wasted."""
    assert ask_api.MAX_ASK_IMAGE_BASE64 == 10_000_000


def test_the_cap_is_five_of_the_largest_images_plus_a_mebibyte() -> None:
    assert ask_api.ASK_BODY_CAP_BYTES == 5 * 10_000_000 + 1024 * 1024


def _body(size: int) -> bytes:
    """A JSON body of exactly ``size`` bytes: one question padded with spaces."""
    head = b'{"question": "hi"'
    return head + b" " * (size - len(head) - 1) + b"}"


def test_a_body_over_the_cap_is_refused_with_413(
    client_for: OpenClient, auth_user: AuthUser, small_cap: int
) -> None:
    client = client_for(auth_user)
    response = client.post(
        "/api/ask", content=_body(small_cap + 1), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413, response.text
    assert response.json() == {
        "detail": f"The request body is larger than this server accepts ({small_cap} bytes)."
    }


def test_a_body_at_the_cap_reaches_the_route(
    client_for: OpenClient, auth_user: AuthUser, small_cap: int
) -> None:
    """At the cap the body is parsed: no key is configured, so Ask answers 503."""
    client = client_for(auth_user)
    response = client.post(
        "/api/ask", content=_body(small_cap), headers={"Content-Type": "application/json"}
    )
    assert response.status_code != 413, response.text


def test_the_cap_is_only_on_ask(
    client_for: OpenClient, auth_user: AuthUser, small_cap: int
) -> None:
    """Another route with a body larger than Ask's cap is not refused for its size."""
    client = client_for(auth_user)
    response = client.post(
        "/api/ask/threads",
        content=_body(small_cap + 1),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code != 413, response.text


def test_an_image_over_the_limit_is_refused_without_echoing_it(
    client_for: OpenClient, auth_user: AuthUser
) -> None:
    client = client_for(auth_user)
    image = {"media_type": "image/png", "data": "A" * (ask_api.MAX_ASK_IMAGE_BASE64 + 1)}
    response = client.post("/api/ask", json={"question": "hi", "images": [image]})
    assert response.status_code == 422
    (error,) = response.json()["detail"]
    assert error["type"] == "string_too_long"
    assert error["loc"] == ["body", "images", 0, "data"]
    assert "input" not in error
    assert len(response.content) < 1000
