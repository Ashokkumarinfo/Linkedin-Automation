"""Telegram notification tests. The real API is never contacted."""

from __future__ import annotations

import json

import pytest
import responses

import notifier
from notifier import dispatch, send_telegram

TOKEN = "123456789:AAHfakeTokenValueForTesting_abcdefghi"
CHAT = "987654321"
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


@responses.activate
def test_sends_message_payload():
    responses.add(responses.POST, URL, json={"ok": True}, status=200)

    assert send_telegram(TOKEN, CHAT, "hello") is True

    body = json.loads(responses.calls[0].request.body)
    assert body["chat_id"] == CHAT
    assert body["text"] == "hello"
    assert body["disable_web_page_preview"] is True


@responses.activate
def test_unauthorized_returns_false():
    responses.add(responses.POST, URL, json={"ok": False}, status=401)
    assert send_telegram(TOKEN, CHAT, "hello") is False


@responses.activate
def test_rate_limit_returns_false():
    responses.add(responses.POST, URL, json={"ok": False}, status=429)
    assert send_telegram(TOKEN, CHAT, "hello") is False


@responses.activate
def test_network_failure_returns_false():
    # No response registered -> connection error -> must be swallowed.
    assert send_telegram(TOKEN, CHAT, "hello") is False


def test_missing_credentials_returns_false():
    assert send_telegram("", CHAT, "hello") is False
    assert send_telegram(TOKEN, "", "hello") is False


@responses.activate
def test_long_message_is_truncated():
    responses.add(responses.POST, URL, json={"ok": True}, status=200)

    send_telegram(TOKEN, CHAT, "x" * 10_000)

    body = json.loads(responses.calls[0].request.body)
    assert len(body["text"]) == notifier.TELEGRAM_MAX_CHARS


@responses.activate
def test_token_never_appears_in_logs(capture_logger):
    logger, handler = capture_logger
    responses.add(responses.POST, URL, json={"ok": False}, status=401)

    send_telegram(TOKEN, CHAT, "hello", logger=logger)

    assert TOKEN not in handler.text()
    assert "AAHfakeTokenValueForTesting" not in handler.text()


# ---------------------------------------------------------------- dispatch
@responses.activate
def test_dispatch_reaches_both_channels(settings, capture_logger):
    logger, _ = capture_logger
    settings.notify_enabled = True
    settings.telegram_enabled = True
    settings.telegram_bot_token = TOKEN
    settings.telegram_chat_id = CHAT
    responses.add(responses.POST, URL, json={"ok": True}, status=200)

    results = dispatch(settings, "Title", "Body", logger=logger)

    assert results == {"toast": True, "telegram": True}
    body = json.loads(responses.calls[0].request.body)
    assert body["text"] == "Title\n\nBody"


def test_dispatch_skips_telegram_when_disabled(settings, capture_logger):
    logger, _ = capture_logger
    settings.notify_enabled = True
    settings.telegram_enabled = False
    settings.telegram_bot_token = TOKEN
    settings.telegram_chat_id = CHAT

    results = dispatch(settings, "Title", "Body", logger=logger)

    assert "telegram" not in results
    assert results["toast"] is True


def test_dispatch_skips_telegram_without_credentials(settings, capture_logger):
    logger, _ = capture_logger
    settings.notify_enabled = True
    settings.telegram_enabled = True

    results = dispatch(settings, "Title", "Body", logger=logger)

    assert "telegram" not in results


def test_dispatch_with_everything_off_returns_nothing(settings, capture_logger):
    logger, _ = capture_logger
    settings.notify_enabled = False
    settings.telegram_enabled = False

    assert dispatch(settings, "Title", "Body", logger=logger) == {}


def test_telegram_configured_property(settings):
    assert settings.telegram_configured is False
    settings.telegram_bot_token = TOKEN
    assert settings.telegram_configured is False
    settings.telegram_chat_id = CHAT
    assert settings.telegram_configured is True
