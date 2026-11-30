"""Configuration validation tests."""

from __future__ import annotations

from config import Settings


def test_defaults_are_safe(settings: Settings) -> None:
    assert settings.auto_publish is False
    assert settings.crop_top == 60
    assert settings.crop_bottom == 45
    assert settings.validate() == []


def test_invalid_api_version_is_rejected(settings: Settings) -> None:
    settings.linkedin_api_version = "v2"
    problems = settings.validate()
    assert any("LINKEDIN_API_VERSION" in p for p in problems)


def test_person_urn_must_be_a_person(settings: Settings) -> None:
    settings.person_urn = "urn:li:organization:123"
    assert any("PERSON_URN" in p for p in settings.validate())


def test_caption_limit_cannot_exceed_linkedin_max(settings: Settings) -> None:
    settings.caption_max_chars = 5000
    assert any("CAPTION_MAX_CHARS" in p for p in settings.validate())


def test_auto_publish_requires_credentials(settings: Settings) -> None:
    settings.auto_publish = True
    problems = settings.validate()
    assert any("LINKEDIN_ACCESS_TOKEN" in p for p in problems)
    assert any("PERSON_URN" in p for p in problems)


def test_auto_publish_is_valid_with_credentials(settings: Settings) -> None:
    settings.auto_publish = True
    settings.linkedin_access_token = "fake-token"
    settings.person_urn = "urn:li:person:abc123"
    assert settings.validate() == []


def test_negative_crop_is_rejected(settings: Settings) -> None:
    settings.crop_top = -1
    assert any("CROP_TOP" in p for p in settings.validate())


def test_invalid_caption_provider_is_rejected(settings: Settings) -> None:
    settings.caption_provider = "unknown"
    assert any("CAPTION_PROVIDER" in p for p in settings.validate())
