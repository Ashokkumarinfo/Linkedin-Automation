"""Windows toast notifications.

Free, offline, no extra dependency: a short PowerShell script drives the
built-in ``Windows.UI.Notifications`` API.

Design rules:

* Notification text is passed through **environment variables**, never
  interpolated into the command line. That removes any quoting or injection
  risk from a caption or a filename.
* Every failure is swallowed and logged. A missing toast must never break a
  publish run.
* ``CREATE_NO_WINDOW`` keeps PowerShell from flashing a console under
  ``pythonw.exe``.
"""

from __future__ import annotations

import os
import subprocess
import sys

import requests

from logging_config import get_logger

#: subprocess.CREATE_NO_WINDOW - keeps the helper invisible.
CREATE_NO_WINDOW = 0x08000000

#: PowerShell's own AppUserModelID. Using it means the toast appears without
#: registering our own shortcut in the Start menu.
_POWERSHELL_APP_ID = (
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
)

_TOAST_SCRIPT = f"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null

$title = $env:LINKEDIN_NOTIFY_TITLE
$body  = $env:LINKEDIN_NOTIFY_BODY

$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(
    [Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$texts = $template.GetElementsByTagName('text')
$texts.Item(0).AppendChild($template.CreateTextNode($title)) | Out-Null
$texts.Item(1).AppendChild($template.CreateTextNode($body)) | Out-Null

$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_POWERSHELL_APP_ID}')
$notifier.Show($toast)
"""


def _powershell_path() -> str:
    """Locate powershell.exe without relying on PATH."""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return candidate if os.path.exists(candidate) else "powershell.exe"


def notify(
    title: str,
    message: str,
    *,
    logger=None,
    timeout: int = 20,
) -> bool:
    """Show a Windows toast. Returns True only when the call succeeded."""
    logger = logger or get_logger("notifier")

    if sys.platform != "win32":
        logger.debug("Toast notifications are Windows-only; skipping")
        return False

    environment = os.environ.copy()
    environment["LINKEDIN_NOTIFY_TITLE"] = (title or "LinkedIn automation")[:120]
    environment["LINKEDIN_NOTIFY_BODY"] = (message or "")[:250]

    command = [
        _powershell_path(),
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        _TOAST_SCRIPT,
    ]

    try:
        result = subprocess.run(
            command,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Toast notification timed out")
        return False
    except OSError as exc:
        logger.warning("Could not start PowerShell for notification: %s", exc)
        return False

    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        logger.warning(
            "Toast notification failed (exit %s): %s",
            result.returncode,
            detail[-1] if detail else "unknown error",
        )
        return False

    logger.debug("Toast shown: %s", title)
    return True


# ------------------------------------------------------------------ Telegram
TELEGRAM_API = "https://api.telegram.org"
TELEGRAM_MAX_CHARS = 4000


def send_telegram(
    bot_token: str,
    chat_id: str,
    message: str,
    *,
    timeout: int = 15,
    session: requests.Session | None = None,
    logger=None,
) -> bool:
    """Send a Telegram message. Never raises, never logs the token.

    The bot token is part of the URL because that is how the Telegram API
    works, so only status codes and exception *types* are logged.
    """
    logger = logger or get_logger("notifier")

    if not bot_token or not chat_id:
        logger.debug("Telegram is not configured; skipping")
        return False

    session = session or requests.Session()
    url = f"{TELEGRAM_API}/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": (message or "")[:TELEGRAM_MAX_CHARS],
        "disable_web_page_preview": True,
    }

    try:
        response = session.post(url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        logger.warning("Telegram notification failed (%s)", type(exc).__name__)
        return False

    if response.status_code != 200:
        logger.warning("Telegram notification failed (HTTP %s)", response.status_code)
        return False

    logger.debug("Telegram notification sent")
    return True


def dispatch(settings, title: str, message: str, *, logger=None) -> dict[str, bool]:
    """Send to every enabled channel. Returns ``{channel: success}``."""
    logger = logger or get_logger("notifier")
    results: dict[str, bool] = {}

    if settings.notify_enabled:
        results["toast"] = notify(title, message, logger=logger)

    if settings.telegram_enabled:
        if settings.telegram_configured:
            body = f"{title}\n\n{message}"
            results["telegram"] = send_telegram(
                settings.telegram_bot_token,
                settings.telegram_chat_id,
                body,
                logger=logger,
            )
        else:
            logger.debug("Telegram enabled but token/chat id missing; skipping")

    return results
