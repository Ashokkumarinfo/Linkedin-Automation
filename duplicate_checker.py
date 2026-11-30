"""SHA-256 duplicate prevention backed by an atomic JSON store.

Design notes:

* The key is the hash of the **original** file bytes, so a screenshot is never
  processed twice even if it is renamed.
* Writes are atomic (temp file + ``os.replace``) and serialised with a lock
  file, so a crashed run cannot corrupt the database.
* ``failed`` records may be retried; ``pending`` and ``posted`` may not.
* Errors stored here are already-redacted, truncated messages.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

STATUS_PENDING = "pending"
STATUS_POSTED = "posted"
STATUS_FAILED = "failed"

ACTIVE_STATUSES = (STATUS_PENDING, STATUS_POSTED)
DB_VERSION = 1


class DuplicateCheckerError(RuntimeError):
    """Raised when the database cannot be read or written."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class ImageRecord:
    sha256: str
    original_name: str
    status: str = STATUS_PENDING
    processed_name: str | None = None
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    attempts: int = 0
    post_urn: str | None = None
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ImageRecord":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


class DuplicateChecker:
    """Persistent record of every screenshot the pipeline has seen."""

    def __init__(self, db_path: Path, lock_path: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.lock_path = Path(lock_path) if lock_path else self.db_path.with_suffix(
            self.db_path.suffix + ".lock"
        )

    # ------------------------------------------------------------- hashing
    @staticmethod
    def sha256_of_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
        digest = hashlib.sha256()
        try:
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(chunk_size), b""):
                    digest.update(chunk)
        except OSError as exc:
            raise DuplicateCheckerError(f"cannot hash {path.name}: {exc}") from exc
        return digest.hexdigest()

    @staticmethod
    def sha256_of_bytes(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    # ------------------------------------------------------------ locking
    @contextmanager
    def _lock(self, timeout: float = 15.0, stale_after: float = 120.0) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout
        handle: int | None = None
        while handle is None:
            try:
                handle = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    age = time.time() - self.lock_path.stat().st_mtime
                    if age > stale_after:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.monotonic() >= deadline:
                    raise DuplicateCheckerError(
                        f"database is locked by another process ({self.lock_path.name})"
                    )
                time.sleep(0.05)
        try:
            os.write(handle, str(os.getpid()).encode())
            yield
        finally:
            os.close(handle)
            try:
                self.lock_path.unlink()
            except FileNotFoundError:
                pass

    # ---------------------------------------------------------------- IO
    def _read(self) -> dict[str, Any]:
        if not self.db_path.exists():
            return {"version": DB_VERSION, "images": {}}
        try:
            with open(self.db_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except json.JSONDecodeError as exc:
            raise DuplicateCheckerError(
                f"database is corrupt ({self.db_path.name}): {exc}"
            ) from exc
        except OSError as exc:
            raise DuplicateCheckerError(f"cannot read database: {exc}") from exc
        if not isinstance(data, dict) or "images" not in data:
            raise DuplicateCheckerError("database has an unexpected structure")
        data.setdefault("version", DB_VERSION)
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.db_path.with_suffix(self.db_path.suffix + ".tmp")
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.db_path)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise DuplicateCheckerError(f"cannot write database: {exc}") from exc

    def _mutate(self, mutate) -> Any:
        with self._lock():
            data = self._read()
            result = mutate(data["images"])
            self._write(data)
            return result

    # ------------------------------------------------------------ queries
    def records(self) -> dict[str, dict[str, Any]]:
        with self._lock():
            return self._read()["images"]

    def get(self, sha256: str) -> dict[str, Any] | None:
        with self._lock():
            return self._read()["images"].get(sha256)

    def status_of(self, sha256: str) -> str | None:
        record = self.get(sha256)
        return record.get("status") if record else None

    def is_processed(self, sha256: str) -> bool:
        """True when this image was already picked up (and not failed)."""
        return self.status_of(sha256) in ACTIVE_STATUSES

    def is_posted(self, sha256: str) -> bool:
        return self.status_of(sha256) == STATUS_POSTED

    def count(self, status: str | None = None) -> int:
        records = self.records()
        if status is None:
            return len(records)
        return sum(1 for r in records.values() if r.get("status") == status)

    # ------------------------------------------------------------ mutations
    def register_pending(
        self, sha256: str, original_name: str, processed_name: str | None = None
    ) -> dict[str, Any]:
        """Record a new image as in-flight. Re-registering increments attempts."""

        def mutate(images: dict[str, Any]) -> dict[str, Any]:
            existing = images.get(sha256)
            if existing:
                record = ImageRecord.from_dict(existing)
                record.attempts += 1
                record.status = STATUS_PENDING
                record.updated_at = _utc_now()
                if processed_name:
                    record.processed_name = processed_name
                record.last_error = None
            else:
                record = ImageRecord(
                    sha256=sha256,
                    original_name=original_name,
                    status=STATUS_PENDING,
                    processed_name=processed_name,
                    attempts=1,
                )
            images[sha256] = record.to_dict()
            return record.to_dict()

        return self._mutate(mutate)

    def mark_posted(self, sha256: str, post_urn: str | None = None) -> dict[str, Any]:
        def mutate(images: dict[str, Any]) -> dict[str, Any]:
            record = self._require(images, sha256)
            record.status = STATUS_POSTED
            record.post_urn = post_urn
            record.updated_at = _utc_now()
            record.last_error = None
            images[sha256] = record.to_dict()
            return record.to_dict()

        return self._mutate(mutate)

    def mark_failed(self, sha256: str, error: str) -> dict[str, Any]:
        safe_error = (error or "").strip()[:500]

        def mutate(images: dict[str, Any]) -> dict[str, Any]:
            record = self._require(images, sha256)
            record.status = STATUS_FAILED
            record.last_error = safe_error
            record.updated_at = _utc_now()
            images[sha256] = record.to_dict()
            return record.to_dict()

        return self._mutate(mutate)

    def mark_pending(self, sha256: str) -> dict[str, Any]:
        """Re-open a failed record so the image can be retried."""

        def mutate(images: dict[str, Any]) -> dict[str, Any]:
            record = self._require(images, sha256)
            record.status = STATUS_PENDING
            record.updated_at = _utc_now()
            images[sha256] = record.to_dict()
            return record.to_dict()

        return self._mutate(mutate)

    @staticmethod
    def _require(images: dict[str, Any], sha256: str) -> ImageRecord:
        raw = images.get(sha256)
        if raw is None:
            raise DuplicateCheckerError(f"unknown image hash: {sha256[:12]}...")
        return ImageRecord.from_dict(raw)
