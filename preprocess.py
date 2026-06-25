"""
preprocess.py — image resize/compress + OCR grounding text.

The OCR text is the *grounding* for the vision model: numbers spoken to
the user must appear here. Run directly to OCR an image file:

    python preprocess.py path/to/image.png
"""

from __future__ import annotations

import io
import sys

from PIL import Image

import pytesseract

from config import CONFIG

# Allow a custom Tesseract path on Windows installs.
if CONFIG.tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = CONFIG.tesseract_cmd


def resize_for_api(image_bytes: bytes, max_edge: int | None = None) -> bytes:
    """Downscale so the longest edge <= max_edge, keeping aspect ratio.
    Returns PNG bytes. Keeps text readable while cutting payload size."""
    max_edge = max_edge or CONFIG.max_image_edge
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    longest = max(w, h)
    if longest > max_edge:
        scale = max_edge / longest
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def ocr(image_bytes: bytes) -> str:
    """Extract raw text from an image via Tesseract. This is the grounding
    text — never invent numbers that are not present here."""
    img = Image.open(io.BytesIO(image_bytes))
    try:
        text = pytesseract.image_to_string(img)
    except pytesseract.TesseractNotFoundError:
        return (
            "(OCR unavailable: Tesseract is not installed or not on PATH. "
            "Set TESSERACT_CMD in .env.)"
        )
    return text.strip()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python preprocess.py <image_path>")
        raise SystemExit(1)
    with open(sys.argv[1], "rb") as f:
        raw = f.read()
    resized = resize_for_api(raw)
    print(f"Resized: {len(raw)} -> {len(resized)} bytes")
    print("OCR text:\n" + "-" * 40)
    print(ocr(resized))
