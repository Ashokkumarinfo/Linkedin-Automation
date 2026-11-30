"""Privacy filter tests.

OCR is injected so detection logic is deterministic and does not depend on
Tesseract being installed. A separate integration test exercises real OCR.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest
import pytesseract

from privacy_filter import (
    OcrResult,
    PrivacyError,
    Word,
    blur_regions,
    crop_image,
    detect_sensitive_regions,
    group_into_lines,
    load_image,
    process_screenshot,
    tesseract_available,
)


def fake_ocr(*specs: tuple[str, int, int, int, int], confidence: float = 95.0):
    """Build an OCR callable from (text, left, top, width, height) tuples."""
    words = [Word(*spec) for spec in specs]

    def _ocr(_image, _settings):
        return OcrResult(words=list(words), mean_confidence=confidence)

    return _ocr


def blank(width: int = 900, height: int = 600) -> np.ndarray:
    return np.full((height, width, 3), 255, dtype=np.uint8)


# --------------------------------------------------------------------- crop
def test_crop_removes_top_and_bottom():
    image = blank(900, 600)
    cropped = crop_image(image, 60, 45)
    assert cropped.shape[0] == 600 - 60 - 45
    assert cropped.shape[1] == 900


def test_crop_rejects_impossible_values():
    with pytest.raises(PrivacyError):
        crop_image(blank(400, 100), 60, 45)
    with pytest.raises(PrivacyError):
        crop_image(blank(400, 200), -5, 10)


# ---------------------------------------------------------------- detection
def test_detects_email():
    ocr = fake_ocr(
        ("Contact", 40, 100, 90, 22),
        ("ashok@example.com", 140, 100, 240, 22),
    )
    rects, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert report.matches.get("email") == 1
    assert len(rects) == 1
    x, y, w, h = rects[0]
    # The blurred box must cover the email word (140..380).
    assert x <= 140 and x + w >= 380


def test_detects_ipv4():
    ocr = fake_ocr(("server", 40, 60, 90, 22), ("192.168.1.10:8080", 140, 60, 200, 22))
    rects, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert report.matches.get("ipv4") == 1
    assert rects


def test_detects_multi_word_keyword_across_words():
    ocr = fake_ocr(
        ("internal", 40, 40, 90, 22),
        ("use", 140, 40, 45, 22),
        ("only", 195, 40, 55, 22),
    )
    rects, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert any(key.startswith("keyword:") for key in report.matches)
    assert len(rects) == 1


def test_urls_detected_when_enabled(settings):
    ocr = fake_ocr(("https://internal.corp.example/api/v1", 40, 40, 400, 22))
    rects, report = detect_sensitive_regions(blank(), settings, ocr=ocr)
    assert report.matches.get("url") == 1
    assert rects


def test_urls_ignored_when_disabled(settings):
    settings.detect_urls = False
    ocr = fake_ocr(("https://example.com/path", 40, 40, 300, 22))
    _, report = detect_sensitive_regions(blank(), settings, ocr=ocr)
    assert "url" not in report.matches


def test_clean_text_blurs_nothing():
    ocr = fake_ocr(("OpenCV", 40, 40, 120, 22), ("pipeline", 180, 40, 120, 22))
    rects, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert rects == []
    assert report.uncertain is False


# ------------------------------------------------------------- fail-closed
def test_no_text_is_uncertain():
    ocr = fake_ocr()
    rects, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert rects == []
    assert report.uncertain is True
    assert "no_text_detected" in report.reasons


def test_low_confidence_is_uncertain(settings):
    settings.ocr_confidence_threshold = 80.0
    ocr = fake_ocr(("hello", 40, 40, 80, 22), confidence=40.0)
    _, report = detect_sensitive_regions(blank(), settings, ocr=ocr)
    assert report.uncertain is True
    assert any("low_ocr_confidence" in r for r in report.reasons)


def test_ocr_exception_is_uncertain_not_fatal():
    def exploding(_image, _settings):
        raise RuntimeError("boom")

    _, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=exploding)
    assert report.uncertain is True
    assert report.ocr_available is False
    assert any(r.startswith("ocr_failed") for r in report.reasons)


def test_missing_tesseract_is_uncertain():
    def missing(_image, _settings):
        raise pytesseract.TesseractNotFoundError()

    _, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=missing)
    assert report.uncertain is True
    assert "tesseract_not_installed" in report.reasons


def test_excessive_blur_coverage_is_uncertain(settings):
    settings.max_blur_coverage = 0.0001
    ocr = fake_ocr(("password", 40, 40, 120, 22))
    _, report = detect_sensitive_regions(blank(), settings, ocr=ocr)
    assert report.matches
    assert report.uncertain is True
    assert any("blur_coverage_too_high" in r for r in report.reasons)


def test_report_never_contains_the_sensitive_text():
    ocr = fake_ocr(("ashok@example.com", 40, 40, 240, 22))
    _, report = detect_sensitive_regions(blank(), __import__("config").Settings(), ocr=ocr)
    assert "ashok" not in report.summary()
    assert "@" not in report.summary()


# -------------------------------------------------------------------- blur
def test_blur_changes_only_the_target_region():
    image = blank(400, 200)
    # A striped block, so blurring genuinely alters it.
    for x in range(100, 340, 6):
        cv2.line(image, (x, 80), (x, 102), (0, 0, 0), 2)
    original = image.copy()

    output = blur_regions(image, [(100, 80, 240, 22)], strength=10)

    assert not np.array_equal(output[80:102, 100:340], original[80:102, 100:340])
    # Everything outside is untouched.
    assert np.array_equal(output[0:79, :], original[0:79, :])
    assert np.array_equal(output[103:, :], original[103:, :])


def test_blur_reduces_detail():
    image = blank(200, 100)
    for x in range(20, 180, 4):
        cv2.line(image, (x, 20), (x, 80), (0, 0, 0), 1)
    before = float(np.std(image[20:80, 20:180]))
    after = float(np.std(blur_regions(image, [(20, 20, 160, 60)], strength=12)[20:80, 20:180]))
    assert after < before


# ---------------------------------------------------------------- grouping
def test_group_into_lines_clusters_same_row():
    words = [
        Word("alpha", 10, 50, 60, 20),
        Word("beta", 80, 52, 40, 20),
        Word("gamma", 10, 100, 60, 20),
    ]
    lines = group_into_lines(words)
    assert len(lines) == 2
    assert [w.text for w in lines[0]] == ["alpha", "beta"]


# ---------------------------------------------------------------- pipeline
def test_process_screenshot_writes_new_file_and_keeps_original(tmp_path, settings):
    from conftest import make_screenshot

    source = make_screenshot(tmp_path / "screenshots" / "shot.png", ["hello world"])
    original_bytes = source.read_bytes()
    destination = tmp_path / "processed" / "out.png"

    ocr = fake_ocr(("ashok@example.com", 40, 30, 240, 22))
    result_path, report = process_screenshot(source, destination, settings, ocr=ocr)

    assert result_path.exists()
    assert source.read_bytes() == original_bytes
    image = load_image(result_path)
    assert image.shape[0] == 600 - 60 - 45
    assert report.blurred_regions == 1


def test_process_screenshot_rejects_unreadable_file(tmp_path, settings):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    with pytest.raises(PrivacyError):
        process_screenshot(broken, tmp_path / "out.png", settings, ocr=fake_ocr())


# ------------------------------------------------------------- integration
@pytest.mark.skipif(
    not tesseract_available(), reason="Tesseract OCR is not installed"
)
def test_real_ocr_finds_planted_email(tmp_path, settings):
    from conftest import make_screenshot

    settings.crop_top = 0
    settings.crop_bottom = 0
    source = make_screenshot(
        tmp_path / "screenshots" / "real.png",
        ["Contact ashok@example.com for access", "Build pipeline running"],
        size=(1000, 300),
    )
    _, report = process_screenshot(source, tmp_path / "processed" / "real.png", settings)

    assert report.ocr_available is True
    assert report.matches.get("email") == 1
    assert report.blurred_regions >= 1
