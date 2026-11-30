"""Windows toast notification tests. PowerShell is never actually started."""

from __future__ import annotations

import subprocess

import main
import notifier
from notifier import notify as real_notify


class FakeResult:
    def __init__(self, returncode: int = 0, stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = ""
        self.stderr = stderr


def capture_run(monkeypatch, result: FakeResult | None = None) -> dict:
    captured: dict = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})
        captured["kwargs"] = kwargs
        return result or FakeResult()

    monkeypatch.setattr(notifier.subprocess, "run", fake_run)
    return captured


def test_notify_succeeds(monkeypatch):
    captured = capture_run(monkeypatch)
    assert real_notify("Hello", "World") is True
    assert captured["env"]["LINKEDIN_NOTIFY_TITLE"] == "Hello"
    assert captured["env"]["LINKEDIN_NOTIFY_BODY"] == "World"


def test_text_never_appears_in_the_command_line(monkeypatch):
    captured = capture_run(monkeypatch)
    real_notify("Project Alpha", "secret caption (draft)")

    joined = " ".join(captured["command"])
    assert "Project Alpha" not in joined
    assert "secret caption" not in joined


def test_no_console_window_flag_is_used(monkeypatch):
    captured = capture_run(monkeypatch)
    real_notify("a", "b")
    assert captured["kwargs"]["creationflags"] == notifier.CREATE_NO_WINDOW


def test_missing_powershell_is_survivable(monkeypatch):
    def explode(*_args, **_kwargs):
        raise OSError("powershell not found")

    monkeypatch.setattr(notifier.subprocess, "run", explode)
    assert real_notify("a", "b") is False


def test_timeout_is_survivable(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=1)

    monkeypatch.setattr(notifier.subprocess, "run", timeout)
    assert real_notify("a", "b") is False


def test_nonzero_exit_returns_false(monkeypatch):
    capture_run(monkeypatch, FakeResult(returncode=1, stderr="boom"))
    assert real_notify("a", "b") is False


def test_long_text_is_truncated(monkeypatch):
    captured = capture_run(monkeypatch)
    real_notify("t" * 500, "b" * 500)
    assert len(captured["env"]["LINKEDIN_NOTIFY_TITLE"]) <= 120
    assert len(captured["env"]["LINKEDIN_NOTIFY_BODY"]) <= 250


def test_notify_event_respects_the_disabled_flag(settings, capture_logger, monkeypatch):
    logger, _ = capture_logger
    settings.notify_enabled = False
    calls: list = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: calls.append(a) or True)

    main.notify_event(settings, logger, "title", "body")

    assert calls == []


def test_notify_event_is_called_when_enabled(settings, capture_logger, monkeypatch):
    logger, _ = capture_logger
    settings.notify_enabled = True
    calls: list = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: calls.append(a) or True)

    main.notify_event(settings, logger, "title", "body")

    assert calls == [("title", "body")]
