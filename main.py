"""Entry point and pipeline orchestration.

    discover -> stability check -> hash/dedupe -> crop+redact -> caption
             -> approve -> upload+publish -> archive

Exit codes:
    0  success, or nothing to do
    1  a stage failed (details in automation.log)
    2  configuration problem
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import preview
import notifier
from ai_captioner import CaptionError, CaptionResult, generate_caption
from config import IMAGE_EXTENSIONS, ConfigError, Settings, load_settings
from duplicate_checker import (
    STATUS_FAILED,
    STATUS_POSTED,
    DuplicateChecker,
    DuplicateCheckerError,
)
from linkedin_poster import LinkedInClient, LinkedInError
from logging_config import get_logger, setup_logging
from privacy_filter import PrivacyError, process_screenshot

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2

Captioner = Callable[..., CaptionResult]
Approver = Callable[..., preview.ApprovalResult]


# ----------------------------------------------------------------- helpers
def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def safe_stem(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name).strip("-")
    return cleaned[:60] or "screenshot"


def unique_path(path: Path) -> Path:
    """Avoid overwriting an archive file created in the same second."""
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"could not find a free filename for {path.name}")


def list_screenshots(directory: Path) -> list[Path]:
    """Newest-first list of usable screenshots, ignoring temp files."""
    if not directory.exists():
        return []
    found: list[tuple[float, Path]] = []
    for entry in directory.iterdir():
        try:
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            if entry.name.startswith("~$") or entry.name.endswith((".tmp", ".part", ".crdownload")):
                continue
            found.append((entry.stat().st_mtime, entry))
        except OSError:
            continue
    found.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in found]


def find_latest_unprocessed(
    directory: Path, checker: DuplicateChecker, logger
) -> Path | None:
    for candidate in list_screenshots(directory):
        try:
            digest = checker.sha256_of_file(candidate)
        except DuplicateCheckerError as exc:
            logger.warning("Could not hash %s: %s", candidate.name, exc)
            continue
        if checker.is_processed(digest):
            logger.info("Skipping already processed image: %s", candidate.name)
            continue
        return candidate
    return None


def wait_for_stable_file(
    path: Path,
    min_age: float = 5.0,
    interval: float = 1.5,
    timeout: float = 60.0,
) -> bool:
    """True once the file stops growing and is older than ``min_age``."""
    deadline = time.monotonic() + timeout
    previous_size: int | None = None
    while time.monotonic() < deadline:
        try:
            stat = path.stat()
        except OSError:
            return False
        age = time.time() - stat.st_mtime
        if stat.st_size > 0 and previous_size == stat.st_size and age >= min_age:
            return True
        previous_size = stat.st_size
        time.sleep(interval)
    return False


def _move(src: Path, destination: Path, logger) -> Path:
    destination = unique_path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(src), str(destination))
    except OSError as exc:
        logger.error("Could not move %s to %s: %s", src.name, destination.parent.name, exc)
        raise
    logger.info("Moved %s -> %s/", src.name, destination.parent.name)
    return destination


def archive_posted(source: Path, processed: Path, settings: Settings, stamp: str, logger) -> None:
    _move(
        source,
        settings.posted_dir / f"{stamp}_{safe_stem(source.stem)}{source.suffix.lower()}",
        logger,
    )
    try:
        shutil.copy2(processed, settings.posted_dir / f"{stamp}_{processed.name}")
    except OSError as exc:
        logger.warning("Could not copy processed image to posted/: %s", exc)


def archive_failed(source: Path, settings: Settings, stamp: str, logger) -> None:
    try:
        _move(
            source,
            settings.failed_dir / f"{stamp}_{safe_stem(source.stem)}{source.suffix.lower()}",
            logger,
        )
    except OSError:
        pass  # the failure is already recorded in the database


def notify_event(settings: Settings, logger, title: str, message: str) -> None:
    """Best-effort notification to every enabled channel. Never affects the run."""
    try:
        notifier.dispatch(settings, title, message, logger=logger)
    except Exception:  # pragma: no cover - notifier already swallows most
        logger.debug("Notification raised unexpectedly", exc_info=True)


# ---------------------------------------------------------------- pipeline
def run_once(
    settings: Settings,
    logger,
    *,
    dry_run: bool = False,
    no_approval: bool = False,
    force: bool = False,
    source: Path | None = None,
    checker: DuplicateChecker | None = None,
    captioner: Captioner = generate_caption,
    publisher: LinkedInClient | None = None,
    approver: Approver = preview.request_approval,
) -> int:
    settings.ensure_directories()
    checker = checker or DuplicateChecker(settings.db_file, settings.lock_file)

    # 1. discover -----------------------------------------------------------
    screenshot = Path(source) if source else None
    if screenshot is None:
        screenshot = find_latest_unprocessed(settings.screenshot_dir, checker, logger)
        if screenshot is None:
            logger.info("No new screenshots found.")
            return EXIT_OK
    elif not screenshot.exists():
        logger.error("Requested file does not exist: %s", screenshot)
        return EXIT_ERROR

    logger.info("Screenshot detected: %s", screenshot.name)

    # 2. make sure the file is complete -------------------------------------
    if not wait_for_stable_file(
        screenshot,
        settings.screenshot_min_age,
        settings.screenshot_stability_interval,
        settings.screenshot_stability_timeout,
    ):
        logger.warning("Screenshot still being written; leaving it for the next run: %s", screenshot.name)
        return EXIT_OK

    # 3. dedupe -------------------------------------------------------------
    try:
        digest = checker.sha256_of_file(screenshot)
    except DuplicateCheckerError as exc:
        logger.error("Could not hash screenshot: %s", exc)
        return EXIT_ERROR

    if checker.is_processed(digest) and not force:
        logger.info("Duplicate image (sha256=%s...); nothing to do", digest[:12])
        return EXIT_OK

    stamp = timestamp()
    processed_path = settings.processed_dir / f"{stamp}_{safe_stem(screenshot.stem)}.png"

    # 4. privacy filter -----------------------------------------------------
    try:
        processed_path, report = process_screenshot(screenshot, processed_path, settings)
    except PrivacyError as exc:
        logger.error("Image processing failed: %s", exc)
        notify_event(settings, logger, "LinkedIn automation failed",
                     "Image processing failed. Check automation.log.")
        checker.register_pending(digest, screenshot.name)
        checker.mark_failed(digest, f"privacy_filter: {exc}")
        archive_failed(screenshot, settings, stamp, logger)
        return EXIT_ERROR

    logger.info("Image processed: %s (%s)", processed_path.name, report.summary())
    if report.uncertain:
        logger.warning("Privacy check is UNCERTAIN (%s); manual review required",
                       ", ".join(report.reasons))

        # An unattended run must fail closed rather than leave an approval
        # window waiting or publish an image whose OCR check was uncertain.
        if settings.auto_publish:
            reason = "privacy check uncertain: " + ", ".join(report.reasons)
            logger.error("AUTO_PUBLISH blocked: %s", reason)
            notify_event(
                settings,
                logger,
                "LinkedIn automation blocked",
                "Privacy check was uncertain. The image was not published.",
            )
            checker.register_pending(digest, screenshot.name, processed_path.name)
            checker.mark_failed(digest, reason)
            archive_failed(screenshot, settings, stamp, logger)
            return EXIT_ERROR

    # 5. caption ------------------------------------------------------------
    try:
        caption_result = captioner(processed_path, settings, logger=logger)
    except CaptionError as exc:
        logger.error("Caption generation failed: %s", exc)
        notify_event(settings, logger, "LinkedIn automation failed",
                     "Caption generation failed. Check automation.log.")
        checker.register_pending(digest, screenshot.name, processed_path.name)
        checker.mark_failed(digest, str(exc))
        archive_failed(screenshot, settings, stamp, logger)
        return EXIT_ERROR

    caption = caption_result.text
    logger.info(
        "Caption ready (%s/%s, %d words)",
        caption_result.provider,
        caption_result.model,
        caption_result.word_count,
    )

    if dry_run:
        logger.info("DRY RUN: skipping approval and publishing")
        try:
            preview.save_preview_artifacts(processed_path, caption, settings.previews_dir)
        except OSError as exc:
            logger.warning("Could not save preview: %s", exc)
        if sys.stdout is not None:  # pythonw.exe has no stdout
            print("\n--- GENERATED CAPTION (dry run) ---\n" + caption + "\n")
        return EXIT_OK

    # 6. approval -----------------------------------------------------------
    def ask_human(reasons: Sequence[str]) -> preview.ApprovalResult:
        notify_event(
            settings, logger,
            "LinkedIn post ready",
            "Review the draft and approve or reject it.",
        )
        return approver(
            image_path=processed_path,
            caption=caption,
            timeout_seconds=settings.approval_timeout,
            uncertain_reasons=reasons,
            previews_dir=settings.previews_dir,
            logger=logger,
        )

    if report.uncertain:
        if no_approval:
            logger.warning("Privacy check is uncertain; ignoring --no-approval")
        approval = ask_human(report.reasons)
    elif settings.auto_publish:
        logger.info("AUTO_PUBLISH is enabled and the privacy check is clean")
        approval = preview.ApprovalResult(True, caption, "auto_publish")
    elif no_approval:
        logger.warning("--no-approval supplied: publishing without human review")
        approval = preview.ApprovalResult(True, caption, "no_approval_flag")
    else:
        approval = ask_human(())

    if not approval.approved:
        logger.warning("Post not approved (%s); image archived to failed/", approval.reason)
        checker.register_pending(digest, screenshot.name, processed_path.name)
        checker.mark_failed(digest, f"not approved: {approval.reason}")
        archive_failed(screenshot, settings, stamp, logger)
        return EXIT_OK

    caption = approval.caption or caption

    # 7. publish ------------------------------------------------------------
    checker.register_pending(digest, screenshot.name, processed_path.name)
    try:
        client = publisher or LinkedInClient.from_settings(settings)
        result = client.publish(processed_path, caption)
    except LinkedInError as exc:
        logger.error("LinkedIn publish failed: %s", exc)
        notify_event(settings, logger, "LinkedIn publish failed",
                     "The post was not published. Check automation.log.")
        checker.mark_failed(digest, str(exc))
        archive_failed(screenshot, settings, stamp, logger)
        return EXIT_ERROR
    except ConfigError as exc:
        logger.error("Cannot publish: %s", exc)
        checker.mark_failed(digest, str(exc))
        return EXIT_CONFIG

    # 8. archive ------------------------------------------------------------
    checker.mark_posted(digest, result.post_urn)
    archive_posted(screenshot, processed_path, settings, stamp, logger)
    logger.info("Published successfully (post_urn=%s)", result.post_urn or "unknown")
    notify_event(settings, logger, "Posted to LinkedIn",
                 "Your build-in-public post is live.")
    return EXIT_OK


# ------------------------------------------------------------------ extras
def retry_failed(settings: Settings, checker: DuplicateChecker, logger) -> int:
    """Move images from failed/ back into the inbox and reopen their records."""
    failed_files = list_screenshots(settings.failed_dir)
    if not failed_files:
        logger.info("No failed images to retry.")
        return EXIT_OK
    moved = 0
    for path in failed_files:
        try:
            digest = checker.sha256_of_file(path)
        except DuplicateCheckerError:
            continue
        record = checker.get(digest)
        if record and record.get("status") != STATUS_FAILED:
            continue
        destination = unique_path(settings.screenshot_dir / path.name)
        try:
            settings.screenshot_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(destination))
        except OSError as exc:
            logger.error("Could not move %s back to inbox: %s", path.name, exc)
            continue
        if record:
            checker.mark_pending(digest)
        moved += 1
    logger.info("Requeued %d failed image(s) for the next run", moved)
    return EXIT_OK


def print_status(settings: Settings, checker: DuplicateChecker) -> int:
    records = checker.records()
    posted = sum(1 for r in records.values() if r.get("status") == STATUS_POSTED)
    failed = sum(1 for r in records.values() if r.get("status") == STATUS_FAILED)
    pending = len(records) - posted - failed
    print(f"Database : {settings.db_file}")
    print(f"Total    : {len(records)}")
    print(f"Posted   : {posted}")
    print(f"Failed   : {failed}")
    print(f"Pending  : {pending}")
    inbox = list_screenshots(settings.screenshot_dir)
    print(f"Inbox    : {len(inbox)} image(s) in {settings.screenshot_dir}")
    return EXIT_OK


# -------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Turn a daily project screenshot into an approved LinkedIn post."
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="run everything except approval and publishing")
    parser.add_argument("--no-approval", action="store_true",
                        help="skip the approval dialog (ignored when privacy is uncertain)")
    parser.add_argument("--force", action="store_true",
                        help="process the image even if its hash is already recorded")
    parser.add_argument("--file", type=Path, help="process a specific image instead of the inbox")
    parser.add_argument("--retry-failed", action="store_true",
                        help="move failed images back to the inbox")
    parser.add_argument("--status", action="store_true", help="show database summary and exit")
    parser.add_argument("--test-notify", action="store_true",
                        help="send a test Windows notification and exit")
    parser.add_argument("--no-console", action="store_true",
                        help="log to file only (used with pythonw.exe)")
    parser.add_argument("--verbose", action="store_true", help="debug-level logging")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    # pythonw.exe has no stdout; never try to write to it.
    console = sys.stdout is not None and not args.no_console
    logger = setup_logging(settings, console=console, level=10 if args.verbose else 20)

    if args.test_notify:
        results = notifier.dispatch(
            settings, "LinkedIn automation", "Notifications are working.", logger=logger
        )
        logger.info("Test notification result: %s", results or "no channels configured")
        if sys.stdout is not None:
            if not results:
                print("No notification channels configured (check NOTIFY_ENABLED / TELEGRAM_*).")
            else:
                for channel, ok in results.items():
                    print(f"  {channel}: {'sent' if ok else 'failed'}")
        if not results:
            return EXIT_ERROR
        return EXIT_OK

    problems = settings.validate()
    if problems:
        for problem in problems:
            logger.error("Configuration: %s", problem)
        return EXIT_CONFIG

    logger.info("=== Run started ===")

    try:
        checker = DuplicateChecker(settings.db_file, settings.lock_file)
        if args.status:
            return print_status(settings, checker)
        if args.retry_failed:
            return retry_failed(settings, checker, logger)
        return run_once(
            settings,
            logger,
            dry_run=args.dry_run,
            no_approval=args.no_approval,
            force=args.force,
            source=args.file,
            checker=checker,
        )
    except DuplicateCheckerError as exc:
        logger.error("Database error: %s", exc)
        return EXIT_ERROR
    except Exception:
        logger.exception("Unhandled error")
        crash = settings.log_file.parent / f"crash-{timestamp()}.log"
        try:
            crash.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        return EXIT_ERROR
    finally:
        logger.info("=== Run finished ===")


if __name__ == "__main__":
    raise SystemExit(main())
