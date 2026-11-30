"""End-to-end pipeline tests. Every external dependency is faked."""

from __future__ import annotations

import pytest

import main
import notifier
import privacy_filter
from ai_captioner import CaptionError, CaptionResult
from conftest import make_screenshot
from duplicate_checker import DuplicateChecker
from linkedin_poster import LinkedInAuthError, PublishResult
from preview import ApprovalResult

CAPTION = (
    "Today I rebuilt the folder watcher so it waits for a screenshot to finish "
    "writing before hashing it. The pipeline crops browser chrome, runs OCR, blurs "
    "anything that looks like an email or an internal hostname, and only then asks "
    "for approval. Small reliability win, but it removed a whole class of bad posts. "
    "#BuildInPublic #Python #OpenCV #Automation"
)


class FakePublisher:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.error = error

    def publish(self, image_path, caption):
        if self.error:
            raise self.error
        self.calls.append((image_path, caption))
        return PublishResult("urn:li:share:42", "urn:li:image:7")


def fake_captioner(image_path, settings, logger=None):
    return CaptionResult(CAPTION, "gemini", "test-model")


def approve_all(**kwargs):
    return ApprovalResult(True, kwargs["caption"], "approved")


def reject_all(**kwargs):
    return ApprovalResult(False, kwargs["caption"], "rejected_by_user")


@pytest.fixture
def fake_ocr(monkeypatch):
    def impl(_image, _settings):
        return privacy_filter.OcrResult(
            words=[
                privacy_filter.Word("user@example.com", 40, 20, 240, 22, 95.0),
                privacy_filter.Word("pipeline", 40, 60, 120, 22, 95.0),
            ],
            mean_confidence=95.0,
        )

    monkeypatch.setattr(privacy_filter, "run_ocr", impl)
    return impl


@pytest.fixture
def broken_ocr(monkeypatch):
    def impl(_image, _settings):
        raise RuntimeError("ocr exploded")

    monkeypatch.setattr(privacy_filter, "run_ocr", impl)
    return impl


def add_screenshot(settings, name: str = "shot.png"):
    return make_screenshot(
        settings.screenshot_dir / name, ["user@example.com", "OpenCV pipeline"]
    )


def new_checker(settings) -> DuplicateChecker:
    return DuplicateChecker(settings.db_file, settings.lock_file)


# ------------------------------------------------------------------- tests
def test_empty_folder_is_a_no_op(settings, capture_logger):
    logger, handler = capture_logger
    code = main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=FakePublisher(), approver=approve_all,
    )
    assert code == main.EXIT_OK
    assert "No new screenshots found." in handler.messages


def test_successful_run_publishes_and_archives(settings, capture_logger, fake_ocr):
    logger, handler = capture_logger
    shot = add_screenshot(settings)
    digest = DuplicateChecker.sha256_of_file(shot)
    publisher = FakePublisher()
    checker = new_checker(settings)

    code = main.run_once(
        settings, logger, checker=checker,
        captioner=fake_captioner, publisher=publisher, approver=approve_all,
    )

    assert code == main.EXIT_OK
    assert len(publisher.calls) == 1
    published_path, published_caption = publisher.calls[0]
    # The processed image is published, never the original.
    assert published_path.parent == settings.processed_dir
    assert published_caption == CAPTION

    assert not shot.exists()
    assert len(list(settings.posted_dir.iterdir())) >= 1

    record = checker.get(digest)
    assert record["status"] == "posted"
    assert record["post_urn"] == "urn:li:share:42"
    assert "Published successfully" in handler.text()


def test_processed_image_is_redacted_before_publish(settings, capture_logger, fake_ocr):
    logger, _ = capture_logger
    add_screenshot(settings)
    publisher = FakePublisher()

    main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=publisher, approver=approve_all,
    )

    published_path, _ = publisher.calls[0]
    image = privacy_filter.load_image(published_path)
    # Crop applied: 600 - 60 - 45.
    assert image.shape[0] == 495


def test_duplicate_image_is_not_published_twice(settings, capture_logger, fake_ocr):
    logger, _ = capture_logger
    shot = add_screenshot(settings)
    digest = DuplicateChecker.sha256_of_file(shot)

    checker = new_checker(settings)
    checker.register_pending(digest, shot.name)
    checker.mark_posted(digest, "urn:li:share:1")

    publisher = FakePublisher()
    code = main.run_once(
        settings, logger, checker=checker,
        captioner=fake_captioner, publisher=publisher, approver=approve_all,
    )

    assert code == main.EXIT_OK
    assert publisher.calls == []
    assert shot.exists()  # untouched, just skipped


def test_publish_failure_archives_to_failed(settings, capture_logger, fake_ocr):
    logger, handler = capture_logger
    shot = add_screenshot(settings)
    digest = DuplicateChecker.sha256_of_file(shot)
    checker = new_checker(settings)
    publisher = FakePublisher(LinkedInAuthError("token expired", status=401))

    code = main.run_once(
        settings, logger, checker=checker,
        captioner=fake_captioner, publisher=publisher, approver=approve_all,
    )

    assert code == main.EXIT_ERROR
    assert checker.get(digest)["status"] == "failed"
    assert not shot.exists()
    assert len(list(settings.failed_dir.iterdir())) == 1
    assert "LinkedIn publish failed" in handler.text()


def test_caption_failure_archives_to_failed(settings, capture_logger, fake_ocr):
    logger, _ = capture_logger
    shot = add_screenshot(settings)
    checker = new_checker(settings)

    def failing_captioner(*_args, **_kwargs):
        raise CaptionError("no provider available")

    code = main.run_once(
        settings, logger, checker=checker,
        captioner=failing_captioner, publisher=FakePublisher(), approver=approve_all,
    )

    assert code == main.EXIT_ERROR
    assert not shot.exists()
    assert len(list(settings.failed_dir.iterdir())) == 1


def test_rejection_does_not_publish(settings, capture_logger, fake_ocr):
    logger, handler = capture_logger
    add_screenshot(settings)
    publisher = FakePublisher()
    checker = new_checker(settings)

    code = main.run_once(
        settings, logger, checker=checker,
        captioner=fake_captioner, publisher=publisher, approver=reject_all,
    )

    assert code == main.EXIT_OK
    assert publisher.calls == []
    assert "not approved" in handler.text().lower()
    assert len(list(settings.failed_dir.iterdir())) == 1


def test_dry_run_publishes_nothing_and_keeps_the_inbox(
    settings, capture_logger, fake_ocr
):
    logger, _ = capture_logger
    shot = add_screenshot(settings)
    publisher = FakePublisher()

    code = main.run_once(
        settings, logger, dry_run=True,
        captioner=fake_captioner, publisher=publisher, approver=approve_all,
    )

    assert code == main.EXIT_OK
    assert publisher.calls == []
    assert shot.exists()
    assert list(settings.previews_dir.iterdir())


def test_clean_auto_publish_skips_the_dialog(settings, capture_logger, fake_ocr):
    logger, _ = capture_logger
    settings.auto_publish = True
    add_screenshot(settings)
    publisher = FakePublisher()

    def must_not_be_called(**_kwargs):
        raise AssertionError("approval dialog should have been skipped")

    code = main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=publisher, approver=must_not_be_called,
    )

    assert code == main.EXIT_OK
    assert len(publisher.calls) == 1


def test_uncertain_privacy_forces_review_even_in_auto_mode(
    settings, capture_logger, broken_ocr
):
    logger, _ = capture_logger
    settings.auto_publish = True
    add_screenshot(settings)
    publisher = FakePublisher()
    seen: list[dict] = []

    def recording_approver(**kwargs):
        seen.append(kwargs)
        return ApprovalResult(False, kwargs["caption"], "rejected_by_user")

    code = main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=publisher, approver=recording_approver,
    )

    assert code == main.EXIT_OK
    assert seen, "approval must still be requested when the privacy check is uncertain"
    assert "ocr_failed" in " ".join(seen[0]["uncertain_reasons"])
    assert publisher.calls == []


def test_uncertain_privacy_ignores_no_approval_flag(
    settings, capture_logger, broken_ocr
):
    logger, _ = capture_logger
    add_screenshot(settings)
    seen: list[dict] = []

    def recording_approver(**kwargs):
        seen.append(kwargs)
        return ApprovalResult(False, kwargs["caption"], "rejected_by_user")

    main.run_once(
        settings, logger, no_approval=True,
        captioner=fake_captioner, publisher=FakePublisher(), approver=recording_approver,
    )

    assert seen, "--no-approval must not bypass an uncertain privacy result"


# --------------------------------------------------------------- helpers
def test_wait_for_stable_file_accepts_settled_file(tmp_path):
    path = tmp_path / "settled.png"
    path.write_bytes(b"x" * 64)
    assert main.wait_for_stable_file(path, min_age=0, interval=0.01, timeout=1.0) is True


def test_wait_for_stable_file_rejects_fresh_file(tmp_path):
    path = tmp_path / "fresh.png"
    path.write_bytes(b"x" * 64)
    assert main.wait_for_stable_file(path, min_age=999, interval=0.01, timeout=0.2) is False


def test_retry_failed_moves_images_back_to_inbox(settings, capture_logger):
    logger, _ = capture_logger
    shot = add_screenshot(settings)
    digest = DuplicateChecker.sha256_of_file(shot)
    checker = new_checker(settings)
    checker.register_pending(digest, shot.name)
    checker.mark_failed(digest, "previous failure")
    destination = settings.failed_dir / shot.name
    shot.rename(destination)

    code = main.retry_failed(settings, checker, logger)

    assert code == main.EXIT_OK
    assert (settings.screenshot_dir / shot.name).exists()
    assert checker.status_of(digest) == "pending"


def test_status_summary_runs(settings, capsys):
    checker = new_checker(settings)
    assert main.print_status(settings, checker) == main.EXIT_OK
    assert "Posted" in capsys.readouterr().out


# ------------------------------------------------------------ notifications
def test_notifies_when_approval_is_needed_and_when_published(
    settings, capture_logger, fake_ocr, monkeypatch
):
    logger, _ = capture_logger
    add_screenshot(settings)
    events: list[str] = []
    monkeypatch.setattr(
        notifier, "notify", lambda title, message, **kwargs: events.append(title) or True
    )

    code = main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=FakePublisher(), approver=approve_all,
    )

    assert code == main.EXIT_OK
    assert "LinkedIn post ready" in events
    assert "Posted to LinkedIn" in events


def test_notifies_on_publish_failure(settings, capture_logger, fake_ocr, monkeypatch):
    logger, _ = capture_logger
    add_screenshot(settings)
    events: list[str] = []
    monkeypatch.setattr(
        notifier, "notify", lambda title, message, **kwargs: events.append(title) or True
    )

    main.run_once(
        settings, logger,
        captioner=fake_captioner,
        publisher=FakePublisher(LinkedInAuthError("expired", status=401)),
        approver=approve_all,
    )

    assert "LinkedIn publish failed" in events


def test_notifications_can_be_disabled(settings, capture_logger, fake_ocr, monkeypatch):
    logger, _ = capture_logger
    settings.notify_enabled = False
    add_screenshot(settings)
    events: list[str] = []
    monkeypatch.setattr(
        notifier, "notify", lambda title, message, **kwargs: events.append(title) or True
    )

    main.run_once(
        settings, logger,
        captioner=fake_captioner, publisher=FakePublisher(), approver=approve_all,
    )

    assert events == []
