"""Privacy filtering: deterministic cropping plus OCR-driven redaction.

The pipeline is deliberately fail-closed. Any of the following marks the result
as *uncertain*, which forces manual review even when ``AUTO_PUBLISH=true``:

* Tesseract is missing or OCR raises.
* OCR finds no text at all (a screenshot with zero readable text is suspicious).
* Mean OCR confidence is below ``OCR_CONFIDENCE_THRESHOLD``.
* Redaction would cover more than ``MAX_BLUR_COVERAGE`` of the frame.

This is best-effort protection, not a guarantee. OCR can miss text that a human
would read (stylised fonts, low contrast, images inside the screenshot), which
is why manual approval is mandatory by default.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

import cv2
import numpy as np
import pytesseract
from PIL import Image

from config import Settings

_TESSERACT_CANDIDATES = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
IPV4_RE = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\d.])"
)
URL_RE = re.compile(r"\bhttps?://[^\s<>\"')\]]+", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<![\d+])(?:\+\d{1,3}[\s\-]?)?(?:\(?\d{3,5}\)?[\s\-]){1,3}\d{3,5}(?![\d])")


class PrivacyError(RuntimeError):
    """Raised when an image cannot be read or processed at all."""


@dataclass(frozen=True)
class Word:
    """A single OCR word with its pixel box."""

    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float = 100.0

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def center_y(self) -> float:
        return self.top + self.height / 2


@dataclass
class OcrResult:
    words: list[Word]
    mean_confidence: float


@dataclass
class PrivacyReport:
    """What the filter did. Never contains the sensitive text itself."""

    matches: dict[str, int] = field(default_factory=dict)
    uncertain: bool = False
    reasons: list[str] = field(default_factory=list)
    ocr_available: bool = True
    mean_confidence: float = 0.0
    blurred_regions: int = 0
    blur_coverage: float = 0.0
    source_size: tuple[int, int] = (0, 0)
    output_size: tuple[int, int] = (0, 0)

    @property
    def total_matches(self) -> int:
        return sum(self.matches.values())

    def summary(self) -> str:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(self.matches.items())) or "none"
        state = "UNCERTAIN" if self.uncertain else "ok"
        return (
            f"{state}; matches: {parts}; blurred regions={self.blurred_regions}; "
            f"coverage={self.blur_coverage:.1%}; ocr_confidence={self.mean_confidence:.1f}"
        )


OcrCallable = Callable[[Image.Image, Settings], OcrResult]


# --------------------------------------------------------------------- IO
def load_image(path: Path) -> np.ndarray:
    """Read an image as BGR, handling non-ASCII paths and alpha channels."""
    try:
        raw = np.fromfile(str(path), dtype=np.uint8)
    except OSError as exc:
        raise PrivacyError(f"cannot read file: {exc}") from exc
    if raw.size == 0:
        raise PrivacyError("file is empty")
    image = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise PrivacyError("unsupported or corrupt image format")
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        alpha = image[:, :, 3:4].astype(np.float32) / 255.0
        colour = image[:, :, :3].astype(np.float32)
        white = np.full_like(colour, 255.0)
        return (colour * alpha + white * (1.0 - alpha)).astype(np.uint8)
    return image


def save_image(path: Path, image: np.ndarray) -> None:
    """Write a BGR image to disk, handling non-ASCII paths."""
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower() or ".png"
    ok, buffer = cv2.imencode(suffix, image)
    if not ok:
        raise PrivacyError(f"failed to encode image as {suffix}")
    buffer.tofile(str(path))


# ------------------------------------------------------------------- crop
def crop_image(image: np.ndarray, top: int, bottom: int) -> np.ndarray:
    """Remove the configured top/bottom bands (browser chrome, taskbar, etc.)."""
    if top < 0 or bottom < 0:
        raise PrivacyError("crop values must be non-negative")
    height = image.shape[0]
    if top + bottom >= height - 10:
        raise PrivacyError(
            f"crop removes too much: top={top} bottom={bottom} height={height}"
        )
    cropped = image[top: height - bottom, :]
    if cropped.size == 0:
        raise PrivacyError("crop produced an empty image")
    return cropped


# -------------------------------------------------------------------- OCR
def configure_tesseract(settings: Settings) -> None:
    """Point pytesseract at a Tesseract binary.

    Order: explicit ``TESSERACT_CMD`` -> PATH -> the standard Windows install
    locations. The last step matters because a fresh ``winget`` install does not
    update the PATH of an already-running process.
    """
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
        return
    if shutil.which("tesseract"):
        return
    for candidate in _TESSERACT_CANDIDATES:
        if candidate.exists():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            return


def tesseract_available(settings: Settings | None = None) -> bool:
    """True when a usable Tesseract binary can be found."""
    if settings is not None and settings.tesseract_cmd:
        return Path(settings.tesseract_cmd).exists()
    if shutil.which("tesseract"):
        return True
    return any(candidate.exists() for candidate in _TESSERACT_CANDIDATES)


def run_ocr(image: np.ndarray, settings: Settings) -> OcrResult:
    """OCR a BGR image and return words plus mean confidence."""
    configure_tesseract(settings)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb)
    data = pytesseract.image_to_data(
        pil,
        lang=settings.ocr_language,
        config=f"--psm {settings.ocr_psm}",
        output_type=pytesseract.Output.DICT,
    )

    words: list[Word] = []
    confidences: list[float] = []
    for index, raw_text in enumerate(data.get("text", [])):
        text = (raw_text or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][index])
        except (TypeError, ValueError):
            conf = -1.0
        if conf >= 0:
            confidences.append(conf)
        words.append(
            Word(
                text=text,
                left=int(data["left"][index]),
                top=int(data["top"][index]),
                width=int(data["width"][index]),
                height=int(data["height"][index]),
                conf=max(conf, 0.0),
            )
        )

    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return OcrResult(words=words, mean_confidence=mean_conf)


# ------------------------------------------------------------ text grouping
def group_into_lines(words: Sequence[Word]) -> list[list[Word]]:
    """Cluster words into visual lines.

    Geometric clustering (rather than Tesseract's block/line ids) keeps
    multi-word matching working under every ``--psm`` mode.
    """
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.top, w.left)):
        placed = False
        for line in lines:
            anchor = line[-1]
            tolerance = max(anchor.height, word.height) * 0.6
            gap_limit = max(anchor.height, word.height) * 2.5
            if abs(word.center_y - anchor.center_y) <= tolerance and (word.left - anchor.right) <= gap_limit:
                line.append(word)
                placed = True
                break
        if not placed:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda w: w.left)
    return lines


def _line_with_offsets(line: Sequence[Word]) -> tuple[str, list[tuple[int, int, Word]]]:
    parts: list[str] = []
    spans: list[tuple[int, int, Word]] = []
    cursor = 0
    for word in line:
        if parts:
            cursor += 1  # the joining space
        parts.append(word.text)
        spans.append((cursor, cursor + len(word.text), word))
        cursor += len(word.text)
    return " ".join(parts), spans


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    escaped = re.escape(keyword)
    if re.match(r"^[\w\s]+$", keyword):
        return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def build_detectors(settings: Settings) -> dict[str, re.Pattern[str]]:
    detectors: dict[str, re.Pattern[str]] = {
        "email": EMAIL_RE,
        "ipv4": IPV4_RE,
    }
    if settings.detect_urls:
        detectors["url"] = URL_RE
    if settings.detect_phone_numbers:
        detectors["phone"] = PHONE_RE
    for keyword in settings.confidential_keywords:
        if keyword:
            detectors[f"keyword:{keyword}"] = _keyword_pattern(keyword)
    return detectors


Rect = tuple[int, int, int, int]


def _pad_rect(rect: Rect, width: int, height: int) -> Rect:
    x, y, w, h = rect
    pad_x = max(3, int(w * 0.20))
    pad_y = max(3, int(h * 0.25))
    x0 = max(0, x - pad_x)
    y0 = max(0, y - pad_y)
    x1 = min(width, x + w + pad_x)
    y1 = min(height, y + h + pad_y)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def _merge_rects(rects: Iterable[Rect]) -> list[Rect]:
    merged: list[Rect] = []
    for rect in rects:
        x, y, w, h = rect
        x2, y2 = x + w, y + h
        for index, (mx, my, mw, mh) in enumerate(merged):
            mx2, my2 = mx + mw, my + mh
            # Merge on overlap or near-adjacency (2px tolerance).
            if x <= mx2 + 2 and mx <= x2 + 2 and y <= my2 + 2 and my <= y2 + 2:
                nx, ny = min(x, mx), min(y, my)
                nx2, ny2 = max(x2, mx2), max(y2, my2)
                merged[index] = (nx, ny, nx2 - nx, ny2 - ny)
                break
        else:
            merged.append((x, y, w, h))

    # One more pass so merges triggered by earlier unions collapse fully.
    changed = True
    while changed:
        changed = False
        result: list[Rect] = []
        for rect in merged:
            x, y, w, h = rect
            x2, y2 = x + w, y + h
            for index, (mx, my, mw, mh) in enumerate(result):
                mx2, my2 = mx + mw, my + mh
                if x <= mx2 and mx <= x2 and y <= my2 and my <= y2:
                    nx, ny = min(x, mx), min(y, my)
                    nx2, ny2 = max(x2, mx2), max(y2, my2)
                    result[index] = (nx, ny, nx2 - nx, ny2 - ny)
                    changed = True
                    break
            else:
                result.append(rect)
        merged = result
    return merged


def detect_sensitive_regions(
    image: np.ndarray,
    settings: Settings,
    ocr: OcrCallable | None = None,
) -> tuple[list[Rect], PrivacyReport]:
    """Find the pixel boxes that must be redacted."""
    height, width = image.shape[:2]
    report = PrivacyReport(source_size=(width, height), output_size=(width, height))

    ocr_impl = ocr or run_ocr
    try:
        result = ocr_impl(image, settings)
    except pytesseract.TesseractNotFoundError:
        report.ocr_available = False
        report.uncertain = True
        report.reasons.append("tesseract_not_installed")
        return [], report
    except Exception as exc:  # OCR must never be fatal, only "uncertain".
        report.ocr_available = False
        report.uncertain = True
        report.reasons.append(f"ocr_failed:{type(exc).__name__}")
        return [], report

    report.mean_confidence = result.mean_confidence
    if not result.words:
        report.uncertain = True
        report.reasons.append("no_text_detected")
        return [], report

    if result.mean_confidence < settings.ocr_confidence_threshold:
        report.uncertain = True
        report.reasons.append(
            f"low_ocr_confidence({result.mean_confidence:.1f}<{settings.ocr_confidence_threshold:.1f})"
        )

    detectors = build_detectors(settings)
    raw_rects: list[Rect] = []

    for line in group_into_lines(result.words):
        text, spans = _line_with_offsets(line)
        if not text:
            continue
        for name, pattern in detectors.items():
            for match in pattern.finditer(text):
                start, end = match.span()
                if start == end:
                    continue
                report.matches[name] = report.matches.get(name, 0) + 1
                for span_start, span_end, word in spans:
                    if span_start < end and start < span_end:
                        raw_rects.append((word.left, word.top, word.width, word.height))

    padded = [_pad_rect(rect, width, height) for rect in raw_rects]
    merged = _merge_rects(padded)

    area = sum(w * h for _, _, w, h in merged)
    report.blur_coverage = area / float(width * height) if width * height else 0.0
    if report.blur_coverage > settings.max_blur_coverage:
        report.uncertain = True
        report.reasons.append(f"blur_coverage_too_high({report.blur_coverage:.1%})")

    return merged, report


# ------------------------------------------------------------------- blur
def blur_regions(image: np.ndarray, rects: Sequence[Rect], strength: int = 12) -> np.ndarray:
    """Irreversibly obscure each rectangle: Gaussian blur, then pixelate."""
    output = image.copy()
    height, width = image.shape[:2]
    for x, y, w, h in rects:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(width, x + w), min(height, y + h)
        if x1 <= x0 or y1 <= y0:
            continue
        roi = output[y0:y1, x0:x1]
        kernel = min(strength * 2 + 1, max(3, min(roi.shape[0], roi.shape[1]) // 2 * 2 - 1))
        if kernel >= 3:
            roi = cv2.GaussianBlur(roi, (kernel, kernel), 0)
        # Pixelation destroys residual structure the blur leaves behind.
        blocks = max(3, min(roi.shape[0], roi.shape[1]) // 8)
        small = cv2.resize(roi, (max(1, blocks), max(1, blocks)), interpolation=cv2.INTER_AREA)
        roi = cv2.resize(small, (roi.shape[1], roi.shape[0]), interpolation=cv2.INTER_NEAREST)
        output[y0:y1, x0:x1] = roi
    return output


# -------------------------------------------------------------- pipeline
def process_screenshot(
    source: Path,
    destination: Path,
    settings: Settings,
    ocr: OcrCallable | None = None,
) -> tuple[Path, PrivacyReport]:
    """Crop, redact and save ``source`` to ``destination``.

    The original file is never modified and never uploaded.
    """
    image = load_image(source)
    cropped = crop_image(image, settings.crop_top, settings.crop_bottom)
    rects, report = detect_sensitive_regions(cropped, settings, ocr=ocr)
    report.blurred_regions = len(rects)
    filtered = blur_regions(cropped, rects, settings.blur_strength)
    save_image(destination, filtered)
    report.output_size = (filtered.shape[1], filtered.shape[0])
    return destination, report
