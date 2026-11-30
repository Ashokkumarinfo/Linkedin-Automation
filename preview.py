"""Manual approval stage.

Shows the privacy-filtered image next to the generated caption and asks for an
explicit decision. The dialog is built with tkinter so it works under
``pythonw.exe`` (no console window) and needs no extra dependency.

Fail-closed behaviour:

* No display / tkinter error -> rejected.
* Window closed -> rejected.
* Timeout -> rejected.

Rejecting is always safe: nothing is published.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from PIL import Image

from logging_config import get_logger

MAX_IMAGE_WIDTH = 880
MAX_IMAGE_HEIGHT = 520


@dataclass
class ApprovalResult:
    approved: bool
    caption: str
    reason: str = ""


def save_preview_artifacts(
    image_path: Path, caption: str, previews_dir: Path
) -> Path:
    """Persist exactly what a human saw, for the audit trail."""
    previews_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    image_copy = previews_dir / f"{stamp}_{Path(image_path).name}"
    shutil.copy2(image_path, image_copy)
    (previews_dir / f"{stamp}_caption.txt").write_text(caption, encoding="utf-8")
    return image_copy


def request_approval(
    image_path: Path,
    caption: str,
    timeout_seconds: int = 900,
    uncertain_reasons: Sequence[str] = (),
    previews_dir: Path | None = None,
    logger=None,
) -> ApprovalResult:
    """Open the approval dialog and block until the user decides."""
    logger = logger or get_logger("approval")

    if previews_dir:
        try:
            save_preview_artifacts(image_path, caption, previews_dir)
        except OSError as exc:  # pragma: no cover - disk issue
            logger.warning("Could not save preview artifacts: %s", exc)

    try:
        import tkinter as tk
        from tkinter import scrolledtext
    except ImportError:  # pragma: no cover - CPython always ships tkinter
        logger.error("tkinter is unavailable; cannot request approval")
        return ApprovalResult(False, caption, "tkinter_unavailable")

    try:
        root = tk.Tk()
    except Exception as exc:  # TclError when there is no display
        logger.error("Approval UI could not start (%s); refusing to publish", exc)
        return ApprovalResult(False, caption, "ui_unavailable")

    state = {
        "approved": False,
        "reason": "closed",
        "remaining": max(1, timeout_seconds),
        "caption": caption,
    }

    root.title("LinkedIn post approval - review before publishing")
    root.attributes("-topmost", True)
    root.resizable(True, True)
    root.configure(padx=14, pady=12)

    header = tk.Label(
        root,
        text="Review the privacy-filtered image and the caption, then publish.",
        font=("Segoe UI", 11, "bold"),
        anchor="w",
    )
    header.pack(fill="x")

    if uncertain_reasons:
        warning = tk.Label(
            root,
            text=(
                "PRIVACY CHECK UNCERTAIN: "
                + ", ".join(uncertain_reasons)
                + "\nInspect the image carefully before approving."
            ),
            fg="#8a4b00",
            bg="#fff4d6",
            justify="left",
            anchor="w",
            padx=8,
            pady=6,
        )
        warning.pack(fill="x", pady=(8, 0))

    body = tk.Frame(root)
    body.pack(fill="both", expand=True, pady=8)

    image_label = tk.Label(body, bg="#202020")
    image_label.pack(side="left", anchor="n")

    text_frame = tk.Frame(body)
    text_frame.pack(side="left", fill="both", expand=True, padx=(10, 0))

    tk.Label(text_frame, text="Caption (editable)", anchor="w").pack(fill="x")
    caption_box = scrolledtext.ScrolledText(
        text_frame, wrap="word", width=52, height=20, font=("Segoe UI", 10)
    )
    caption_box.insert("1.0", caption)
    caption_box.pack(fill="both", expand=True)

    status = tk.Label(root, text="", anchor="w", fg="#444444")
    status.pack(fill="x")

    buttons = tk.Frame(root)
    buttons.pack(fill="x", pady=(8, 0))

    photo_ref: dict[str, object] = {}

    def load_image() -> None:
        try:
            from PIL import ImageTk

            with Image.open(image_path) as opened:
                img = opened.convert("RGB")
                img.thumbnail((MAX_IMAGE_WIDTH, MAX_IMAGE_HEIGHT), Image.LANCZOS)
                photo = ImageTk.PhotoImage(img)
        except Exception as exc:  # pragma: no cover - unreadable file
            image_label.configure(text=f"Cannot display image:\n{exc}", fg="white")
            return
        photo_ref["photo"] = photo
        image_label.configure(image=photo)

    def finish(approved: bool, reason: str) -> None:
        state["approved"] = approved
        state["reason"] = reason
        root.destroy()

    def approve() -> None:
        # Capture the edited text before destroying its tkinter widget.
        state["caption"] = caption_box.get("1.0", "end").strip() or caption
        finish(True, "approved")

    def reject() -> None:
        finish(False, "rejected_by_user")

    def tick() -> None:
        state["remaining"] -= 1
        if state["remaining"] <= 0:
            finish(False, "approval_timeout")
            return
        minutes, seconds = divmod(state["remaining"], 60)
        status.configure(
            text=f"Auto-reject in {minutes:02d}:{seconds:02d}  |  Ctrl+Enter publish, Esc reject"
        )
        root.after(1000, tick)

    tk.Button(buttons, text="Reject", width=14, command=reject).pack(side="right")
    tk.Button(
        buttons, text="Publish to LinkedIn", width=22, command=approve, default="active"
    ).pack(side="right", padx=8)

    root.bind("<Control-Return>", lambda _event: approve())
    root.bind("<Escape>", lambda _event: reject())
    root.protocol("WM_DELETE_WINDOW", reject)

    load_image()
    tick()
    root.mainloop()

    final_caption = str(state["caption"]) if state["approved"] else caption
    if state["approved"]:
        logger.info("Approval granted by user")
    else:
        logger.info("Approval not granted (%s)", state["reason"])
    return ApprovalResult(bool(state["approved"]), final_caption or caption, state["reason"])
