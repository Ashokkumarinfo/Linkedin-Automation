"""Official LinkedIn REST API client: image upload + post creation.

Workflow implemented exactly as LinkedIn documents it:

1. ``POST /rest/images?action=initializeUpload`` -> ``uploadUrl`` + image URN
2. ``PUT <uploadUrl>`` with the processed image bytes
3. ``POST /rest/posts`` referencing the image URN

Access tokens are never logged. Errors are mapped to typed exceptions so the
pipeline can distinguish "re-authorize", "missing permission", "slow down" and
"try again later".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

from config import Settings
from logging_config import get_logger

API_BASE = "https://api.linkedin.com"

#: Characters LinkedIn's "little text" format requires to be backslash-escaped
#: in ``commentary``. Hashtags (#), asterisks and underscores are intentionally
#: excluded so normal markdown-ish posts render correctly.
RESERVED_COMMENTARY_CHARS = frozenset("\\|{}@[]()<>")


class LinkedInError(RuntimeError):
    """Base class for every LinkedIn failure."""

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class LinkedInAuthError(LinkedInError):
    """HTTP 401 - token missing, expired or revoked."""


class LinkedInPermissionError(LinkedInError):
    """HTTP 403 - the token lacks w_member_social."""


class LinkedInRateLimitError(LinkedInError):
    """HTTP 429 - back off and retry later."""


class LinkedInUploadError(LinkedInError):
    """Image initialization or binary upload failed."""


class LinkedInNetworkError(LinkedInError):
    """Connection, DNS, TLS or timeout problem."""


class LinkedInAPIError(LinkedInError):
    """Any other non-success response."""


@dataclass
class PublishResult:
    post_urn: str | None
    image_urn: str


def escape_commentary(text: str) -> str:
    """Escape the reserved characters LinkedIn requires in post text."""
    return "".join(("\\" + ch) if ch in RESERVED_COMMENTARY_CHARS else ch for ch in text)


def _retry_after_seconds(response: requests.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _short_body(response: requests.Response, limit: int = 300) -> str:
    text = (response.text or "").replace("\n", " ").strip()
    return text[:limit]


class LinkedInClient:
    """Minimal, well-behaved client for the endpoints this app needs."""

    def __init__(
        self,
        access_token: str,
        person_urn: str,
        api_version: str,
        timeout: int = 45,
        max_retries: int = 2,
        session: requests.Session | None = None,
        logger=None,
        sleep=time.sleep,
    ) -> None:
        self.access_token = access_token
        self.person_urn = person_urn
        self.api_version = api_version
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.session = session or requests.Session()
        self.logger = logger or get_logger("linkedin")
        self._sleep = sleep

    @classmethod
    def from_settings(cls, settings: Settings, **kwargs) -> "LinkedInClient":
        settings.require_publish_credentials()
        return cls(
            access_token=settings.linkedin_access_token,
            person_urn=settings.person_urn,
            api_version=settings.linkedin_api_version,
            timeout=settings.linkedin_timeout,
            max_retries=settings.linkedin_max_retries,
            **kwargs,
        )

    # ------------------------------------------------------------- plumbing
    def _headers(self, content_type: str | None = "application/json") -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Linkedin-Version": self.api_version,
            "X-Restli-Protocol-Version": "2.0.0",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Perform a request with bounded retries for 429/5xx/network errors."""
        attempt = 0
        while True:
            try:
                response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise LinkedInNetworkError(
                        f"network error contacting LinkedIn ({type(exc).__name__})"
                    ) from exc
                delay = min(2 ** attempt, 8)
                self.logger.warning(
                    "LinkedIn network error (%s), retrying in %ss", type(exc).__name__, delay
                )
                self._sleep(delay)
                attempt += 1
                continue

            if response.status_code == 429 or response.status_code >= 500:
                if attempt >= self.max_retries:
                    if response.status_code == 429:
                        raise LinkedInRateLimitError(
                            "LinkedIn rate limit reached (429)",
                            status=429,
                            retry_after=_retry_after_seconds(response),
                        )
                    raise LinkedInAPIError(
                        f"LinkedIn server error ({response.status_code})",
                        status=response.status_code,
                    )
                delay = _retry_after_seconds(response) or min(2 ** attempt, 8)
                self.logger.warning(
                    "LinkedIn returned %s, retrying in %.1fs", response.status_code, delay
                )
                self._sleep(delay)
                attempt += 1
                continue

            return response

    def _raise_for_status(self, response: requests.Response, context: str) -> None:
        status = response.status_code
        if status < 400:
            return
        body = _short_body(response)
        if status == 401:
            raise LinkedInAuthError(
                "LinkedIn access token is invalid or expired (401). "
                "Re-authorize and update LINKEDIN_ACCESS_TOKEN.",
                status=status,
            )
        if status == 403:
            raise LinkedInPermissionError(
                "LinkedIn denied the request (403). The token likely lacks the "
                "w_member_social permission for this member.",
                status=status,
            )
        if status == 429:
            raise LinkedInRateLimitError(
                "LinkedIn rate limit reached (429)",
                status=status,
                retry_after=_retry_after_seconds(response),
            )
        if status in (400, 426) and ("version" in body.lower() or status == 426):
            raise LinkedInAPIError(
                f"LinkedIn rejected the API version {self.api_version!r} ({status}). "
                "Set LINKEDIN_API_VERSION to a currently supported YYYYMM value.",
                status=status,
            )
        raise LinkedInAPIError(
            f"{context} failed with HTTP {status}: {body}", status=status
        )

    # ------------------------------------------------------------- endpoints
    def initialize_upload(self) -> tuple[str, str]:
        """Return ``(upload_url, image_urn)``."""
        url = f"{API_BASE}/rest/images?action=initializeUpload"
        body = {"initializeUploadRequest": {"owner": self.person_urn}}
        response = self._request("POST", url, json=body, headers=self._headers())
        self._raise_for_status(response, "image initializeUpload")

        try:
            value = response.json().get("value", {})
        except ValueError as exc:
            raise LinkedInUploadError("initializeUpload returned non-JSON") from exc

        upload_url = value.get("uploadUrl")
        image_urn = value.get("image")
        if not upload_url or not image_urn:
            raise LinkedInUploadError(
                "initializeUpload response missing uploadUrl/image URN"
            )
        self.logger.info("Image upload initialized (%s)", image_urn)
        return upload_url, image_urn

    def upload_binary(self, upload_url: str, image_path: Path) -> None:
        """PUT the image bytes to the pre-signed URL."""
        image_path = Path(image_path)
        try:
            payload = image_path.read_bytes()
        except OSError as exc:
            raise LinkedInUploadError(f"cannot read processed image: {exc}") from exc
        if not payload:
            raise LinkedInUploadError("processed image is empty")

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/octet-stream",
        }
        response = self._request("PUT", upload_url, data=payload, headers=headers)
        if response.status_code not in (200, 201):
            self._raise_for_status(response, "image binary upload")
            raise LinkedInUploadError(
                f"image upload returned unexpected HTTP {response.status_code}"
            )
        self.logger.info("Image binary uploaded (%d bytes)", len(payload))

    def create_post(
        self, image_urn: str, commentary: str, escape: bool = True
    ) -> str | None:
        """Publish an image post and return its URN."""
        text = escape_commentary(commentary) if escape else commentary
        body: dict[str, Any] = {
            "author": self.person_urn,
            "commentary": text,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "content": {
                "media": {
                    "id": image_urn,
                    "altText": "Screenshot of a technical build in progress",
                }
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        response = self._request(
            "POST", f"{API_BASE}/rest/posts", json=body, headers=self._headers()
        )
        if response.status_code != 201:
            self._raise_for_status(response, "post creation")
            raise LinkedInAPIError(
                f"post creation returned HTTP {response.status_code} (expected 201)",
                status=response.status_code,
            )

        post_urn = response.headers.get("x-restli-id") or response.headers.get("X-Restli-Id")
        self.logger.info("LinkedIn post published (status=201, urn=%s)", post_urn or "unknown")
        return post_urn

    def publish(self, image_path: Path, commentary: str, escape: bool = True) -> PublishResult:
        """Full three-step publish. Raises on any failure."""
        upload_url, image_urn = self.initialize_upload()
        self.upload_binary(upload_url, image_path)
        post_urn = self.create_post(image_urn, commentary, escape=escape)
        return PublishResult(post_urn=post_urn, image_urn=image_urn)

    # ------------------------------------------------------------- identity
    def whoami(self) -> dict[str, Any]:
        """Return the OpenID userinfo payload for the current token."""
        response = self._request(
            "GET",
            f"{API_BASE}/v2/userinfo",
            headers={"Authorization": f"Bearer {self.access_token}"},
        )
        if response.status_code != 200:
            self._raise_for_status(response, "userinfo lookup")
        try:
            return response.json()
        except ValueError as exc:
            raise LinkedInAPIError("userinfo returned non-JSON") from exc
