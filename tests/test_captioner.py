"""Caption generation tests: Gemini primary, Ollama fallback, cleanup rules."""

from __future__ import annotations

import re

import pytest
import responses

from ai_captioner import (
    CaptionError,
    ensure_hashtags,
    finalize_caption,
    generate_caption,
    scrub_personal_data,
)

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
)
OLLAMA_TAGS = "http://127.0.0.1:59999/api/tags"
OLLAMA_GENERATE = "http://127.0.0.1:59999/api/generate"

POST_TEXT = (
    "Today I wired an OpenCV pipeline that watches a folder, crops browser chrome, "
    "and runs OCR before anything leaves my machine. The tricky part was deciding "
    "when the privacy check should fail closed instead of guessing. I ended up "
    "requiring manual approval whenever OCR confidence drops, which made the tool "
    "slower but far more trustworthy. Next step is automating the caption draft "
    "with a vision model while keeping the final publish manual. #BuildInPublic"
)


@pytest.fixture
def image(tmp_path):
    from conftest import make_screenshot

    return make_screenshot(tmp_path / "processed" / "shot.png", ["pipeline running"])


def gemini_ok(text: str = POST_TEXT):
    responses.add(
        responses.POST,
        GEMINI_URL,
        json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        status=200,
    )


def ollama_model_present():
    responses.add(
        responses.GET,
        OLLAMA_TAGS,
        json={"models": [{"name": "llama3.2-vision:11b"}]},
        status=200,
    )


@responses.activate
def test_gemini_is_used_when_available(settings, image):
    settings.gemini_api_key = "gemini-test-key"
    gemini_ok()

    result = generate_caption(image, settings)

    assert result.provider == "gemini"
    assert result.model == "gemini-2.5-flash"
    assert len(re.findall(r"#\w+", result.text)) >= 4

    request = responses.calls[0].request
    # The key travels in a header, never in the URL.
    assert request.headers["x-goog-api-key"] == "gemini-test-key"
    assert "gemini-test-key" not in request.url


@responses.activate
def test_gemini_rate_limit_falls_back_to_ollama(settings, image):
    settings.gemini_api_key = "gemini-test-key"
    responses.add(responses.POST, GEMINI_URL, json={"error": "quota"}, status=429)
    ollama_model_present()
    responses.add(responses.POST, OLLAMA_GENERATE, json={"response": POST_TEXT}, status=200)

    result = generate_caption(image, settings)

    assert result.provider == "ollama"
    assert result.model == settings.ollama_model


@responses.activate
def test_gemini_invalid_key_falls_back(settings, image):
    settings.gemini_api_key = "bad-key"
    responses.add(responses.POST, GEMINI_URL, json={"error": "denied"}, status=403)
    ollama_model_present()
    responses.add(responses.POST, OLLAMA_GENERATE, json={"response": POST_TEXT}, status=200)

    assert generate_caption(image, settings).provider == "ollama"


@responses.activate
def test_both_providers_failing_raises(settings, image):
    settings.gemini_api_key = "gemini-test-key"
    responses.add(responses.POST, GEMINI_URL, json={"error": "boom"}, status=500)
    ollama_model_present()
    responses.add(responses.POST, OLLAMA_GENERATE, json={"error": "boom"}, status=500)

    with pytest.raises(CaptionError) as excinfo:
        generate_caption(image, settings)
    assert "gemini" in str(excinfo.value)


@responses.activate
def test_no_providers_configured_raises(settings, image):
    settings.gemini_api_key = ""
    # No Ollama responses registered -> connection error -> unavailable.

    with pytest.raises(CaptionError) as excinfo:
        generate_caption(image, settings)
    message = str(excinfo.value)
    assert "gemini" in message and "ollama" in message


@responses.activate
def test_blocked_prompt_falls_back(settings, image):
    settings.gemini_api_key = "gemini-test-key"
    responses.add(
        responses.POST,
        GEMINI_URL,
        json={"promptFeedback": {"blockReason": "SAFETY"}},
        status=200,
    )
    ollama_model_present()
    responses.add(responses.POST, OLLAMA_GENERATE, json={"response": POST_TEXT}, status=200)

    assert generate_caption(image, settings).provider == "ollama"


# ------------------------------------------------------------------ cleanup
def test_strips_code_fences(settings):
    text = "```text\n" + POST_TEXT + "\n```"
    assert not finalize_caption(text, settings).startswith("```")


def test_scrubs_email_and_ip():
    cleaned = scrub_personal_data("ping me at a@b.com or 10.0.0.5 now")
    assert "a@b.com" not in cleaned
    assert "10.0.0.5" not in cleaned


def test_ensure_hashtags_adds_missing_ones():
    text = "Some post body without tags."
    result = ensure_hashtags(text, minimum=4)
    assert len(re.findall(r"#\w+", result)) == 4


def test_ensure_hashtags_does_not_duplicate():
    text = "Body #AI #ai #Python #Automation #OpenCV"
    result = ensure_hashtags(text, minimum=4)
    tags = [t.lower() for t in re.findall(r"#\w+", result)]
    assert len(tags) == len(set(tags))


def test_too_short_caption_is_rejected(settings):
    with pytest.raises(CaptionError):
        finalize_caption("Too short.", settings)


def test_long_caption_is_truncated(settings):
    settings.caption_max_chars = 200
    result = finalize_caption(POST_TEXT * 5, settings)
    assert len(result) <= 203
