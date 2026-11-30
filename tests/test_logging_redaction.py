"""Logging redaction tests: credentials must never reach the log file."""

from __future__ import annotations

import logging

from logging_config import RedactionFilter, setup_logging


def test_literal_secret_is_redacted():
    flt = RedactionFilter(["SECRET-TOKEN-XYZ123"])
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "value=SECRET-TOKEN-XYZ123", None, None
    )
    flt.filter(record)
    assert "SECRET-TOKEN-XYZ123" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()


def test_bearer_token_is_redacted():
    flt = RedactionFilter()
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "Authorization: Bearer abcdefghijklmnop", None, None
    )
    flt.filter(record)
    assert "abcdefghijklmnop" not in record.getMessage()


def test_google_key_pattern_is_redacted():
    flt = RedactionFilter()
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "key AIzaSyA1234567890abcdefghijklmnopqrstuv", None, None
    )
    flt.filter(record)
    assert "AIzaSyA1234567890" not in record.getMessage()


def test_access_token_query_param_is_redacted():
    flt = RedactionFilter()
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "url?access_token=abc123def456&x=1", None, None
    )
    flt.filter(record)
    assert "abc123def456" not in record.getMessage()


def test_log_file_never_contains_credentials(settings, tmp_path):
    settings.linkedin_access_token = "SECRET-TOKEN-XYZ123"
    settings.gemini_api_key = "AIzaSyA1234567890abcdefghijklmnopqrstuv"
    log_path = tmp_path / "automation.log"

    logger = setup_logging(settings, console=False, log_file=log_path)
    logger.info("token=%s", settings.linkedin_access_token)
    logger.info("key=%s", settings.gemini_api_key)
    logger.info("Authorization: Bearer abcdefghijklmnopqrstuvwxyz")

    for handler in list(logger.handlers):
        handler.flush()

    text = log_path.read_text(encoding="utf-8")
    assert "SECRET-TOKEN-XYZ123" not in text
    assert "AIzaSyA1234567890" not in text
    assert "abcdefghijklmnopqrstuvwxyz" not in text
    assert "[REDACTED]" in text


def test_exception_text_is_redacted(settings, tmp_path):
    settings.linkedin_access_token = "SECRET-TOKEN-XYZ123"
    log_path = tmp_path / "automation.log"
    logger = setup_logging(settings, console=False, log_file=log_path)

    try:
        raise RuntimeError("failed with SECRET-TOKEN-XYZ123 in the message")
    except RuntimeError:
        logger.exception("publish failed")

    for handler in list(logger.handlers):
        handler.flush()

    text = log_path.read_text(encoding="utf-8")
    assert "SECRET-TOKEN-XYZ123" not in text
    assert "publish failed" in text
