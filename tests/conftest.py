"""Shared pytest fixtures.

Every test runs with network access hard-blocked, so no test can ever reach
Gemini, Ollama or LinkedIn. HTTP interactions are mocked with ``responses`` or
with fake session objects.
"""

from __future__ import annotations

import logging
import socket
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings  # noqa: E402
import notifier  # noqa: E402


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Fail loudly if a test tries to open a real socket."""

    def guard(*args, **kwargs):
        raise RuntimeError("network access is blocked during tests")

    monkeypatch.setattr(socket.socket, "connect", guard, raising=False)
    monkeypatch.setattr(socket, "create_connection", guard, raising=False)
    yield


@pytest.fixture(autouse=True)
def no_real_toasts(monkeypatch):
    """Guarantee no test ever spawns PowerShell for a toast.

    Patches the module attribute, so ``main.notify_event`` gets the stub while
    tests that need the real function import it directly at module load.
    """
    calls: list[tuple[str, str]] = []

    def fake_notify(title, message, **_kwargs):
        calls.append((title, message))
        return True

    monkeypatch.setattr(notifier, "notify", fake_notify)
    yield calls


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Isolated settings with every credential explicitly empty."""
    cfg = Settings()
    cfg.base_dir = tmp_path
    cfg.screenshot_dir = tmp_path / "screenshots"
    cfg.processed_dir = tmp_path / "processed"
    cfg.posted_dir = tmp_path / "posted"
    cfg.failed_dir = tmp_path / "failed"
    cfg.previews_dir = tmp_path / "previews"
    cfg.data_dir = tmp_path / "data"
    cfg.log_file = tmp_path / "automation.log"

    # Never inherit real credentials from a developer .env.
    cfg.caption_provider = "gemini"
    cfg.opencode_fallback_model = ""
    cfg.gemini_api_key = ""
    cfg.linkedin_access_token = ""
    cfg.person_urn = ""
    cfg.ollama_url = "http://127.0.0.1:59999"
    cfg.telegram_bot_token = ""
    cfg.telegram_chat_id = ""
    cfg.notify_enabled = True
    cfg.auto_publish = False

    cfg.crop_top = 60
    cfg.crop_bottom = 45
    cfg.blur_strength = 12
    cfg.ocr_confidence_threshold = 60.0
    cfg.screenshot_min_age = 0.0
    cfg.screenshot_stability_interval = 0.01
    cfg.screenshot_stability_timeout = 2.0
    cfg.ensure_directories()
    return cfg


class ListHandler(logging.Handler):
    """Collect log records so tests can assert on messages."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    @property
    def messages(self) -> list[str]:
        return [record.getMessage() for record in self.records]

    def text(self) -> str:
        return "\n".join(self.messages)


@pytest.fixture
def capture_logger():
    """A real logger that records everything and writes nowhere else."""
    logger = logging.getLogger("test.capture")
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    handler = ListHandler()
    logger.addHandler(handler)
    yield logger, handler
    logger.handlers.clear()


# ----------------------------------------------------------------- helpers
def _font(size: int = 26) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_screenshot(path: Path, lines: list[str], size=(900, 600), font_size: int = 26) -> Path:
    """Render a synthetic screenshot with readable text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = _font(font_size)
    y = 90
    for line in lines:
        draw.text((40, y), line, fill="black", font=font)
        y += font_size + 18
    image.save(path)
    return path
