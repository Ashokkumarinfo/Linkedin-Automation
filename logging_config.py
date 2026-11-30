"""Logging setup with credential redaction.

Two independent layers stop a secret from reaching ``automation.log``:

1. Literal redaction of the configured secrets (access token, API key), so a
   value can never be logged even if a library formats it into an exception.
2. Pattern redaction for ``Bearer ...`` headers, ``access_token=`` style query
   strings, and the two well-known key formats (Google ``AIza...`` and LinkedIn
   ``AQ...`` tokens).

Screenshot *contents* are never logged: callers log match counts and types,
never the matched text.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import Settings

LOGGER_NAME = "linkedin_automation"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)((?:access_token|refresh_token|api[_-]?key|key)\s*[=:]\s*[\"']?)[^\"'&\s,}]+"),
        r"\1[REDACTED]",
    ),
    (re.compile(r"(?i)(x-goog-api-key\s*[=:]\s*[\"']?)[^\"'\s,}]+"), r"\1[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"AQ[A-Za-z0-9_.\-]{25,}"), "[REDACTED_LINKEDIN_TOKEN]"),
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"), "[REDACTED_TELEGRAM_TOKEN]"),
)

REDACTED = "[REDACTED]"


class RedactionFilter(logging.Filter):
    """Scrub credentials out of every record before it is emitted."""

    def __init__(self, secrets: list[str] | tuple[str, ...] = ()) -> None:
        super().__init__()
        # Longest first so a token that contains another secret is fully removed.
        self._secrets = sorted({s for s in secrets if s and len(s) >= 8}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - logging API
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            message = str(record.msg)
        record.msg = self.redact(message)
        record.args = ()
        if record.exc_info and record.exc_text is None:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        return True


def build_redactor(settings: Settings) -> RedactionFilter:
    return RedactionFilter(
        [
            settings.linkedin_access_token,
            settings.gemini_api_key,
            settings.telegram_bot_token,
        ]
    )


def setup_logging(
    settings: Settings,
    *,
    console: bool = True,
    level: int = logging.INFO,
    log_file: Path | None = None,
) -> logging.Logger:
    """Configure the application logger.

    ``console`` must be False when running under ``pythonw.exe`` because there
    is no stdout to write to.
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    # Idempotent: drop handlers from a previous call (tests, re-entrancy).
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    target = log_file or settings.log_file
    target.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = build_redactor(settings)

    file_handler = RotatingFileHandler(
        target, maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.addFilter(redactor)
        logger.addHandler(console_handler)

    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return the shared application logger (or a child of it)."""
    if name:
        return logging.getLogger(f"{LOGGER_NAME}.{name}")
    return logging.getLogger(LOGGER_NAME)
