"""Duplicate-prevention database tests."""

from __future__ import annotations

import json

import pytest

from duplicate_checker import (
    STATUS_FAILED,
    STATUS_POSTED,
    DuplicateChecker,
    DuplicateCheckerError,
)


@pytest.fixture
def checker(tmp_path) -> DuplicateChecker:
    return DuplicateChecker(tmp_path / "data" / "db.json")


def test_hash_matches_file_and_bytes(tmp_path, checker):
    payload = b"hello screenshot"
    path = tmp_path / "a.png"
    path.write_bytes(payload)
    assert checker.sha256_of_file(path) == checker.sha256_of_bytes(payload)


def test_new_database_is_empty(checker):
    assert checker.count() == 0
    assert checker.is_processed("0" * 64) is False


def test_register_marks_processed(checker):
    digest = "a" * 64
    checker.register_pending(digest, "shot.png", "20260101-120000_shot.png")
    assert checker.is_processed(digest) is True
    assert checker.status_of(digest) == "pending"
    record = checker.get(digest)
    assert record["original_name"] == "shot.png"
    assert record["attempts"] == 1


def test_mark_posted(checker):
    digest = "b" * 64
    checker.register_pending(digest, "shot.png")
    checker.mark_posted(digest, "urn:li:share:1")
    assert checker.is_posted(digest) is True
    assert checker.get(digest)["post_urn"] == "urn:li:share:1"


def test_failed_records_can_be_retried(checker):
    digest = "c" * 64
    checker.register_pending(digest, "shot.png")
    checker.mark_failed(digest, "linkedin 500")
    assert checker.status_of(digest) == STATUS_FAILED
    # A failed image must not be treated as "already handled".
    assert checker.is_processed(digest) is False

    checker.mark_pending(digest)
    assert checker.status_of(digest) == "pending"


def test_reregister_increments_attempts(checker):
    digest = "d" * 64
    checker.register_pending(digest, "shot.png")
    checker.register_pending(digest, "shot.png")
    assert checker.get(digest)["attempts"] == 2


def test_error_message_is_truncated(checker):
    digest = "e" * 64
    checker.register_pending(digest, "shot.png")
    checker.mark_failed(digest, "x" * 5000)
    assert len(checker.get(digest)["last_error"]) <= 500


def test_unknown_hash_raises(checker):
    with pytest.raises(DuplicateCheckerError):
        checker.mark_posted("f" * 64, "urn:li:share:2")


def test_database_is_written_atomically(checker, tmp_path):
    checker.register_pending("1" * 64, "shot.png")
    data = json.loads((tmp_path / "data" / "db.json").read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "1" * 64 in data["images"]
    # No temp file or stale lock left behind.
    assert not list((tmp_path / "data").glob("*.tmp"))
    assert not list((tmp_path / "data").glob("*.lock"))


def test_corrupt_database_raises(checker, tmp_path):
    db = tmp_path / "data" / "db.json"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_text("{not json", encoding="utf-8")
    with pytest.raises(DuplicateCheckerError):
        checker.records()


def test_status_counts(checker):
    checker.register_pending("2" * 64, "a.png")
    checker.register_pending("3" * 64, "b.png")
    checker.mark_posted("3" * 64, "urn:li:share:3")
    checker.register_pending("4" * 64, "c.png")
    checker.mark_failed("4" * 64, "boom")
    assert checker.count(STATUS_POSTED) == 1
    assert checker.count(STATUS_FAILED) == 1
    assert checker.count() == 3
