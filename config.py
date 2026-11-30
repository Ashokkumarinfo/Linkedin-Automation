"""Central configuration for the LinkedIn build-in-public automation.

Every tunable lives here and is sourced from environment variables (``.env``),
so no credential or policy decision is ever hardcoded in the pipeline.

Import ``settings`` for the process-wide configuration, or call
``Settings.from_env()`` to build a fresh one (used by the tests).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")

#: LinkedIn rejects a post body longer than 3000 characters.
LINKEDIN_MAX_COMMENTARY = 3000

#: Sensible defaults for ``CONFIDENTIAL_KEYWORDS``. Deliberately short and
#: generic: over-blurring destroys the very UI the post is meant to show.
DEFAULT_CONFIDENTIAL_KEYWORDS = (
    "confidential",
    "internal use only",
    "internal only",
    "do not distribute",
    "do not share",
    "proprietary",
    "password",
    "passwd",
    "secret key",
    "api key",
    "apikey",
    "access token",
    "private key",
    "ssh-rsa",
)


class ConfigError(RuntimeError):
    """Raised when configuration is missing, malformed or unsafe."""


def _raw(name: str) -> str | None:
    return os.getenv(name)


def _text(name: str, default: str = "") -> str:
    value = _raw(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _int(name: str, default: int) -> int:
    value = _text(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc


def _float(name: str, default: float) -> float:
    value = _text(name)
    if not value:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc


def _bool(name: str, default: bool) -> bool:
    value = _text(name)
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "y", "on"}


def _csv(name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    value = _text(name)
    if not value:
        return tuple(default)
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _path(name: str, default: Path) -> Path:
    value = _text(name)
    return Path(value).expanduser() if value else default


def _load_env() -> None:
    """Load ``.env`` if present. Real environment variables always win."""
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=False)


_load_env()


@dataclass
class Settings:
    """Resolved, typed application settings."""

    # --- filesystem -------------------------------------------------------
    base_dir: Path = BASE_DIR
    screenshot_dir: Path = field(
        default_factory=lambda: _path("SCREENSHOT_DIR", Path(r"C:\LinkedIn_Daily_Screenshots"))
    )
    processed_dir: Path = field(default_factory=lambda: _path("PROCESSED_DIR", BASE_DIR / "processed"))
    posted_dir: Path = field(default_factory=lambda: _path("POSTED_DIR", BASE_DIR / "posted"))
    failed_dir: Path = field(default_factory=lambda: _path("FAILED_DIR", BASE_DIR / "failed"))
    previews_dir: Path = field(default_factory=lambda: _path("PREVIEWS_DIR", BASE_DIR / "previews"))
    data_dir: Path = field(default_factory=lambda: _path("DATA_DIR", BASE_DIR / "data"))
    log_file: Path = field(default_factory=lambda: _path("LOG_FILE", BASE_DIR / "automation.log"))

    # --- privacy ----------------------------------------------------------
    crop_top: int = field(default_factory=lambda: _int("CROP_TOP", 60))
    crop_bottom: int = field(default_factory=lambda: _int("CROP_BOTTOM", 45))
    blur_strength: int = field(default_factory=lambda: _int("BLUR_STRENGTH", 12))
    ocr_language: str = field(default_factory=lambda: _text("OCR_LANGUAGE", "eng"))
    ocr_psm: int = field(default_factory=lambda: _int("OCR_PSM", 3))
    ocr_confidence_threshold: float = field(
        default_factory=lambda: _float("OCR_CONFIDENCE_THRESHOLD", 60.0)
    )
    tesseract_cmd: str = field(default_factory=lambda: _text("TESSERACT_CMD", ""))
    confidential_keywords: tuple[str, ...] = field(
        default_factory=lambda: _csv("CONFIDENTIAL_KEYWORDS", DEFAULT_CONFIDENTIAL_KEYWORDS)
    )
    detect_urls: bool = field(default_factory=lambda: _bool("DETECT_URLS", True))
    detect_phone_numbers: bool = field(default_factory=lambda: _bool("DETECT_PHONE_NUMBERS", False))
    max_blur_coverage: float = field(default_factory=lambda: _float("MAX_BLUR_COVERAGE", 0.60))

    # --- screenshot intake -------------------------------------------------
    screenshot_min_age: float = field(default_factory=lambda: _float("SCREENSHOT_MIN_AGE", 5.0))
    screenshot_stability_interval: float = field(
        default_factory=lambda: _float("SCREENSHOT_STABILITY_INTERVAL", 1.5)
    )
    screenshot_stability_timeout: float = field(
        default_factory=lambda: _float("SCREENSHOT_STABILITY_TIMEOUT", 60.0)
    )

    # --- approval ----------------------------------------------------------
    auto_publish: bool = field(default_factory=lambda: _bool("AUTO_PUBLISH", False))
    approval_timeout: int = field(default_factory=lambda: _int("APPROVAL_TIMEOUT_SECONDS", 900))
    notify_enabled: bool = field(default_factory=lambda: _bool("NOTIFY_ENABLED", True))
    telegram_enabled: bool = field(default_factory=lambda: _bool("TELEGRAM_ENABLED", True))
    telegram_bot_token: str = field(default_factory=lambda: _text("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str = field(default_factory=lambda: _text("TELEGRAM_CHAT_ID"))

    # --- captioning --------------------------------------------------------
    caption_provider: str = field(default_factory=lambda: _text("CAPTION_PROVIDER", "gemini").lower())
    opencode_cli: str = field(default_factory=lambda: _text("OPENCODE_CLI", ""))
    opencode_model: str = field(
        default_factory=lambda: _text("OPENCODE_MODEL", "openai/gpt-5.6-sol")
    )
    opencode_fallback_model: str = field(
        default_factory=lambda: _text("OPENCODE_FALLBACK_MODEL", "")
    )
    opencode_timeout: int = field(default_factory=lambda: _int("OPENCODE_TIMEOUT_SECONDS", 180))
    gemini_api_key: str = field(default_factory=lambda: _text("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: _text("GEMINI_MODEL", "gemini-2.5-flash"))
    gemini_timeout: int = field(default_factory=lambda: _int("GEMINI_TIMEOUT_SECONDS", 60))
    gemini_endpoint: str = field(
        default_factory=lambda: _text(
            "GEMINI_ENDPOINT", "https://generativelanguage.googleapis.com/v1beta"
        )
    )
    ollama_url: str = field(default_factory=lambda: _text("OLLAMA_URL", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: _text("OLLAMA_MODEL", "llama3.2-vision"))
    ollama_timeout: int = field(default_factory=lambda: _int("OLLAMA_TIMEOUT_SECONDS", 300))
    caption_max_chars: int = field(default_factory=lambda: _int("CAPTION_MAX_CHARS", 2900))

    # --- LinkedIn ----------------------------------------------------------
    linkedin_access_token: str = field(default_factory=lambda: _text("LINKEDIN_ACCESS_TOKEN"))
    person_urn: str = field(default_factory=lambda: _text("PERSON_URN"))
    linkedin_api_version: str = field(default_factory=lambda: _text("LINKEDIN_API_VERSION", "202601"))
    linkedin_timeout: int = field(default_factory=lambda: _int("LINKEDIN_TIMEOUT_SECONDS", 45))
    linkedin_max_retries: int = field(default_factory=lambda: _int("LINKEDIN_MAX_RETRIES", 2))
    linkedin_escape_commentary: bool = field(
        default_factory=lambda: _bool("LINKEDIN_ESCAPE_COMMENTARY", True)
    )

    # ------------------------------------------------------------------ paths
    @property
    def db_file(self) -> Path:
        return self.data_dir / "processed_images.json"

    @property
    def telegram_configured(self) -> bool:
        """True only when both Telegram credentials are present."""
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def lock_file(self) -> Path:
        return self.data_dir / "processed_images.lock"

    def ensure_directories(self) -> None:
        """Create every working directory the pipeline writes to."""
        for directory in (
            self.processed_dir,
            self.posted_dir,
            self.failed_dir,
            self.previews_dir,
            self.data_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- factories
    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from the current environment."""
        return cls()

    # ------------------------------------------------------------ validation
    def validate(self) -> list[str]:
        """Return a list of human-readable configuration problems."""
        problems: list[str] = []

        if self.crop_top < 0:
            problems.append("CROP_TOP must be >= 0")
        if self.crop_bottom < 0:
            problems.append("CROP_BOTTOM must be >= 0")
        if self.blur_strength < 1:
            problems.append("BLUR_STRENGTH must be >= 1")
        if not 0 <= self.ocr_confidence_threshold <= 100:
            problems.append("OCR_CONFIDENCE_THRESHOLD must be between 0 and 100")
        if not 0 < self.max_blur_coverage <= 1:
            problems.append("MAX_BLUR_COVERAGE must be between 0 and 1")
        if self.caption_max_chars > LINKEDIN_MAX_COMMENTARY:
            problems.append(
                f"CAPTION_MAX_CHARS must be <= {LINKEDIN_MAX_COMMENTARY} (LinkedIn limit)"
            )
        if self.caption_provider not in {"opencode", "gemini", "auto"}:
            problems.append("CAPTION_PROVIDER must be one of: opencode, gemini, auto")
        if self.caption_provider in {"opencode", "auto"} and not self.opencode_model:
            problems.append("OPENCODE_MODEL must be set when CAPTION_PROVIDER uses opencode")
        if self.opencode_timeout < 10:
            problems.append("OPENCODE_TIMEOUT_SECONDS must be at least 10")
        if self.approval_timeout < 30:
            problems.append("APPROVAL_TIMEOUT_SECONDS must be at least 30")

        version = self.linkedin_api_version
        if version and (len(version) != 6 or not version.isdigit()):
            problems.append(
                "LINKEDIN_API_VERSION must be a 6-digit YYYYMM value, "
                f"got {version!r} (for example 202601)"
            )

        if self.person_urn and not self.person_urn.startswith("urn:li:person:"):
            problems.append("PERSON_URN must look like urn:li:person:XXXXXXXX")

        if self.auto_publish:
            # Publishing unattended is only meaningful if we can actually publish.
            problems.extend(self.publish_credential_problems())

        return problems

    def publish_credential_problems(self) -> list[str]:
        """Problems that block any real publish attempt."""
        problems: list[str] = []
        if not self.linkedin_access_token:
            problems.append("LINKEDIN_ACCESS_TOKEN is not set")
        if not self.person_urn:
            problems.append("PERSON_URN is not set (run get_linkedin_urn.py)")
        if not self.linkedin_api_version:
            problems.append("LINKEDIN_API_VERSION is not set")
        return problems

    def require_publish_credentials(self) -> None:
        problems = self.publish_credential_problems()
        if problems:
            raise ConfigError(
                "Cannot publish to LinkedIn:\n  - " + "\n  - ".join(problems)
            )


#: Process-wide settings instance.
settings = Settings.from_env()


def load_settings() -> Settings:
    """Reload settings from the environment (handy for scripts and tests)."""
    return Settings.from_env()
