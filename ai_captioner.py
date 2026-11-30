"""AI caption generation.

Primary model: Google Gemini (``gemini-2.5-flash``) through the REST API.
Fallback: a locally running Ollama vision model (``llama3.2-vision``).

The API key travels in the ``x-goog-api-key`` header, never in the URL, so it
cannot leak through access logs or exception text. Every failure raises
``CaptionError``; the pipeline turns that into a failed, retryable record rather
than publishing something generic.
"""

from __future__ import annotations

import base64
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path

import requests

from config import Settings
from logging_config import get_logger

BUILD_IN_PUBLIC_PROMPT = (
    "Analyze the technical workflow, UI, or code shown in this screenshot and write an "
    "engaging, authentic Build in Public LinkedIn post of 100-150 words. Highlight the "
    "problem solved, implementation approach, and technologies used. STRICTLY EXCLUDE "
    "company names, client names, internal URLs, email addresses, personal information, "
    "and confidential business metrics. Never invent features or technical details that "
    "cannot be verified from the screenshot. End with four relevant technology hashtags."
)

DEFAULT_HASHTAGS = (
    "#BuildInPublic",
    "#AI",
    "#Python",
    "#Automation",
    "#MachineLearning",
    "#OpenCV",
    "#LLM",
    "#SoftwareEngineering",
)

_HASHTAG_RE = re.compile(r"#([A-Za-z][A-Za-z0-9_]*)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_IPV4_RE = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\d.])"
)


class CaptionError(RuntimeError):
    """Raised when no provider could produce a usable caption."""


@dataclass
class CaptionResult:
    text: str
    provider: str
    model: str

    @property
    def word_count(self) -> int:
        return len(self.text.split())


def _image_payload(image_path: Path) -> tuple[str, str]:
    """Return ``(base64_data, mime_type)`` for the processed screenshot."""
    try:
        data = image_path.read_bytes()
    except OSError as exc:
        raise CaptionError(f"cannot read image for captioning: {exc}") from exc
    if not data:
        raise CaptionError("processed image is empty")
    mime = mimetypes.guess_type(str(image_path))[0] or "image/png"
    if mime not in {"image/png", "image/jpeg", "image/webp"}:
        mime = "image/png"
    return base64.b64encode(data).decode("ascii"), mime


# --------------------------------------------------------------------- Gemini
def _gemini_caption(
    image_path: Path, settings: Settings, session: requests.Session
) -> str:
    if not settings.gemini_api_key:
        raise CaptionError("gemini: GEMINI_API_KEY is not set")

    encoded, mime = _image_payload(image_path)
    url = f"{settings.gemini_endpoint.rstrip('/')}/models/{settings.gemini_model}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": BUILD_IN_PUBLIC_PROMPT},
                    {"inline_data": {"mime_type": mime, "data": encoded}},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.7,
            "topP": 0.95,
            "maxOutputTokens": 1024,
        },
    }
    headers = {
        "x-goog-api-key": settings.gemini_api_key,
        "Content-Type": "application/json",
    }

    try:
        response = session.post(
            url, json=payload, headers=headers, timeout=settings.gemini_timeout
        )
    except requests.RequestException as exc:
        raise CaptionError(f"gemini: network error ({type(exc).__name__})") from exc

    if response.status_code == 429:
        raise CaptionError("gemini: rate limit or free-tier quota exhausted (429)")
    if response.status_code in (401, 403):
        raise CaptionError(f"gemini: API key rejected ({response.status_code})")
    if response.status_code == 404:
        raise CaptionError(f"gemini: model {settings.gemini_model!r} not available (404)")
    if response.status_code >= 400:
        raise CaptionError(f"gemini: HTTP {response.status_code}")

    try:
        body = response.json()
    except ValueError as exc:
        raise CaptionError("gemini: response was not valid JSON") from exc

    if body.get("promptFeedback", {}).get("blockReason"):
        raise CaptionError(
            f"gemini: prompt blocked ({body['promptFeedback']['blockReason']})"
        )

    candidates = body.get("candidates") or []
    if not candidates:
        raise CaptionError("gemini: no candidates returned")

    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        finish = candidates[0].get("finishReason", "unknown")
        raise CaptionError(f"gemini: empty response (finishReason={finish})")
    return text


# --------------------------------------------------------------------- Ollama
def ollama_available(settings: Settings, session: requests.Session) -> bool:
    """True only when Ollama responds *and* the configured model is pulled."""
    try:
        response = session.get(f"{settings.ollama_url.rstrip('/')}/api/tags", timeout=5)
    except requests.RequestException:
        return False
    if response.status_code != 200:
        return False
    try:
        models = [m.get("name", "") for m in response.json().get("models", [])]
    except ValueError:
        return False
    wanted = settings.ollama_model
    return any(name == wanted or name.startswith(f"{wanted}:") for name in models)


def _ollama_caption(
    image_path: Path, settings: Settings, session: requests.Session
) -> str:
    encoded, _ = _image_payload(image_path)
    payload = {
        "model": settings.ollama_model,
        "prompt": BUILD_IN_PUBLIC_PROMPT,
        "images": [encoded],
        "stream": False,
        "options": {"temperature": 0.7},
    }
    try:
        response = session.post(
            f"{settings.ollama_url.rstrip('/')}/api/generate",
            json=payload,
            timeout=settings.ollama_timeout,
        )
    except requests.RequestException as exc:
        raise CaptionError(f"ollama: network error ({type(exc).__name__})") from exc

    if response.status_code != 200:
        raise CaptionError(f"ollama: HTTP {response.status_code}")
    try:
        text = (response.json().get("response") or "").strip()
    except ValueError as exc:
        raise CaptionError("ollama: response was not valid JSON") from exc
    if not text:
        raise CaptionError("ollama: empty response")
    return text


# ------------------------------------------------------------------ cleanup
def _strip_wrapping(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    text = text.strip().strip('"').strip("'").strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def _dedupe_hashtags(text: str) -> str:
    """Drop repeated hashtags, keeping the first spelling."""
    seen: set[str] = set()
    out: list[str] = []
    last = 0
    for match in _HASHTAG_RE.finditer(text):
        tag = match.group(1).lower()
        if tag in seen:
            start = match.start()
            while start > last and text[start - 1] == " ":
                start -= 1
            out.append(text[last:start])
            last = match.end()
        else:
            seen.add(tag)
    out.append(text[last:])
    return "".join(out)


def ensure_hashtags(text: str, minimum: int = 4) -> str:
    """Guarantee at least ``minimum`` distinct hashtags without duplicating any."""
    text = _dedupe_hashtags(text)
    found: list[str] = []
    seen: set[str] = set()
    for tag in _HASHTAG_RE.findall(text):
        lowered = tag.lower()
        if lowered not in seen:
            seen.add(lowered)
            found.append(f"#{tag}")

    if len(found) >= minimum:
        return text

    extras: list[str] = []
    for candidate in DEFAULT_HASHTAGS:
        if len(found) + len(extras) >= minimum:
            break
        if candidate[1:].lower() not in seen:
            extras.append(candidate)
            seen.add(candidate[1:].lower())

    if not extras:
        return text
    return text.rstrip() + "\n\n" + " ".join(extras)


def scrub_personal_data(text: str) -> str:
    """Last-line defence: never publish an email or IP that slipped through."""
    text = _EMAIL_RE.sub("[removed]", text)
    text = _IPV4_RE.sub("[removed]", text)
    return text


def finalize_caption(raw: str, settings: Settings) -> str:
    text = scrub_personal_data(_strip_wrapping(raw))
    text = ensure_hashtags(text, minimum=4)
    if len(text) > settings.caption_max_chars:
        cut = text[: settings.caption_max_chars]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        text = cut.rstrip() + "..."
    if len(text.split()) < 15:
        raise CaptionError("caption is too short to be a real post")
    return text


# ---------------------------------------------------------------- orchestration
def generate_caption(
    image_path: Path,
    settings: Settings,
    session: requests.Session | None = None,
    logger=None,
) -> CaptionResult:
    """Generate a caption, falling back from Gemini to Ollama."""
    logger = logger or get_logger("captioner")
    session = session or requests.Session()
    image_path = Path(image_path)
    failures: list[str] = []

    if settings.gemini_api_key:
        try:
            raw = _gemini_caption(image_path, settings, session)
            text = finalize_caption(raw, settings)
            logger.info("Caption generated by Gemini (%s), %d words",
                        settings.gemini_model, len(text.split()))
            return CaptionResult(text=text, provider="gemini", model=settings.gemini_model)
        except CaptionError as exc:
            failures.append(str(exc))
            logger.warning("Gemini caption failed, trying local fallback: %s", exc)
    else:
        failures.append("gemini: no API key configured")
        logger.info("No GEMINI_API_KEY set; skipping Gemini")

    if ollama_available(settings, session):
        try:
            raw = _ollama_caption(image_path, settings, session)
            text = finalize_caption(raw, settings)
            logger.info("Caption generated by Ollama (%s), %d words",
                        settings.ollama_model, len(text.split()))
            return CaptionResult(text=text, provider="ollama", model=settings.ollama_model)
        except CaptionError as exc:
            failures.append(str(exc))
            logger.warning("Ollama caption failed: %s", exc)
    else:
        failures.append("ollama: not running or model not pulled")
        logger.info("Ollama fallback unavailable (not installed or model missing)")

    raise CaptionError("caption generation failed -> " + "; ".join(failures))
