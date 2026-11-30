"""LinkedIn REST client tests. Nothing here ever touches the real API."""

from __future__ import annotations

import json

import pytest
import requests
import responses

from linkedin_poster import (
    LinkedInAPIError,
    LinkedInAuthError,
    LinkedInClient,
    LinkedInPermissionError,
    LinkedInRateLimitError,
    LinkedInUploadError,
    escape_commentary,
)

INIT_URL = "https://api.linkedin.com/rest/images?action=initializeUpload"
UPLOAD_URL = "https://upload.linkedin.example/image/123"
POSTS_URL = "https://api.linkedin.com/rest/posts"
TOKEN = "SECRET-TOKEN-XYZ123"
PERSON = "urn:li:person:abc123"


@pytest.fixture
def client(capture_logger) -> LinkedInClient:
    logger, _ = capture_logger
    return LinkedInClient(
        access_token=TOKEN,
        person_urn=PERSON,
        api_version="202601",
        timeout=5,
        max_retries=0,
        session=requests.Session(),
        logger=logger,
        sleep=lambda _seconds: None,
    )


@pytest.fixture
def image(tmp_path):
    from conftest import make_screenshot

    return make_screenshot(tmp_path / "processed" / "post.png", ["hello"])


def init_ok():
    responses.add(
        responses.POST,
        INIT_URL,
        json={"value": {"uploadUrl": UPLOAD_URL, "image": "urn:li:image:xyz"}},
        status=200,
    )


@responses.activate
def test_publish_success_returns_post_urn(client, image):
    init_ok()
    responses.add(responses.PUT, UPLOAD_URL, status=201)
    responses.add(
        responses.POST, POSTS_URL, status=201, headers={"x-restli-id": "urn:li:share:999"}
    )

    result = client.publish(image, "Built a thing #AI")

    assert result.post_urn == "urn:li:share:999"
    assert result.image_urn == "urn:li:image:xyz"

    post_body = json.loads(responses.calls[2].request.body)
    assert post_body["author"] == PERSON
    assert post_body["visibility"] == "PUBLIC"
    assert post_body["lifecycleState"] == "PUBLISHED"
    assert post_body["content"]["media"]["id"] == "urn:li:image:xyz"
    assert post_body["distribution"]["feedDistribution"] == "MAIN_FEED"


@responses.activate
def test_required_headers_are_sent(client, image):
    init_ok()
    responses.add(responses.PUT, UPLOAD_URL, status=201)
    responses.add(responses.POST, POSTS_URL, status=201)

    client.publish(image, "text")

    init_request = responses.calls[0].request
    assert init_request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert init_request.headers["Linkedin-Version"] == "202601"
    assert init_request.headers["X-Restli-Protocol-Version"] == "2.0.0"

    upload_request = responses.calls[1].request
    assert upload_request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert upload_request.headers["Content-Type"] == "application/octet-stream"


@responses.activate
def test_401_raises_auth_error(client, image, capture_logger):
    _, handler = capture_logger
    responses.add(responses.POST, INIT_URL, json={"message": "expired"}, status=401)

    with pytest.raises(LinkedInAuthError) as excinfo:
        client.publish(image, "text")

    assert excinfo.value.status == 401
    assert "re-authorize" in str(excinfo.value).lower() or "expired" in str(excinfo.value).lower()
    assert TOKEN not in handler.text()
    assert TOKEN not in str(excinfo.value)


@responses.activate
def test_403_raises_permission_error(client, image):
    responses.add(responses.POST, INIT_URL, json={"message": "forbidden"}, status=403)

    with pytest.raises(LinkedInPermissionError) as excinfo:
        client.publish(image, "text")
    assert "w_member_social" in str(excinfo.value)


@responses.activate
def test_429_raises_rate_limit_error(client, image):
    responses.add(
        responses.POST, INIT_URL, json={"message": "slow down"}, status=429,
        headers={"Retry-After": "30"},
    )

    with pytest.raises(LinkedInRateLimitError) as excinfo:
        client.publish(image, "text")
    assert excinfo.value.retry_after == 30.0


@responses.activate
def test_retries_then_succeeds_on_500(settings, image):
    settings.linkedin_max_retries = 2
    client = LinkedInClient(
        access_token=TOKEN,
        person_urn=PERSON,
        api_version="202601",
        max_retries=2,
        session=requests.Session(),
        sleep=lambda _seconds: None,
    )
    responses.add(responses.POST, INIT_URL, json={}, status=500)
    responses.add(responses.POST, INIT_URL, json={}, status=500)
    responses.add(
        responses.POST,
        INIT_URL,
        json={"value": {"uploadUrl": UPLOAD_URL, "image": "urn:li:image:xyz"}},
        status=200,
    )

    upload_url, image_urn = client.initialize_upload()
    assert upload_url == UPLOAD_URL
    assert image_urn == "urn:li:image:xyz"
    assert len(responses.calls) == 3


@responses.activate
def test_image_upload_failure_raises(client, image):
    init_ok()
    responses.add(responses.PUT, UPLOAD_URL, json={"message": "bad"}, status=500)

    with pytest.raises(LinkedInAPIError):
        client.publish(image, "text")


@responses.activate
def test_initialize_upload_missing_fields(client):
    responses.add(responses.POST, INIT_URL, json={"value": {}}, status=200)

    with pytest.raises(LinkedInUploadError):
        client.initialize_upload()


@responses.activate
def test_post_requires_201(client, image):
    init_ok()
    responses.add(responses.PUT, UPLOAD_URL, status=201)
    responses.add(responses.POST, POSTS_URL, status=200, json={})

    with pytest.raises(LinkedInAPIError):
        client.publish(image, "text")


@responses.activate
def test_version_rejection_is_explained(client):
    responses.add(
        responses.POST, INIT_URL, json={"message": "Unsupported version"}, status=426
    )

    with pytest.raises(LinkedInAPIError) as excinfo:
        client.initialize_upload()
    assert "LINKEDIN_API_VERSION" in str(excinfo.value)


def test_escape_commentary_handles_reserved_characters():
    escaped = escape_commentary("(hello) @world [1]")
    assert escaped == "\\(hello\\) \\@world \\[1\\]"


def test_escape_commentary_leaves_hashtags_alone():
    assert escape_commentary("Shipping today #BuildInPublic #AI") == "Shipping today #BuildInPublic #AI"


@responses.activate
def test_escaped_commentary_is_sent(client, image):
    init_ok()
    responses.add(responses.PUT, UPLOAD_URL, status=201)
    responses.add(responses.POST, POSTS_URL, status=201)

    client.publish(image, "Result (finally) #AI")

    body = json.loads(responses.calls[2].request.body)
    assert body["commentary"] == "Result \\(finally\\) #AI"


def test_missing_credentials_raise_config_error(settings):
    with pytest.raises(Exception) as excinfo:
        LinkedInClient.from_settings(settings)
    assert "LINKEDIN_ACCESS_TOKEN" in str(excinfo.value)
