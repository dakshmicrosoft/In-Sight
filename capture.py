"""
capture.py — screen capture (mss) and PDF/image loading (PyMuPDF / Pillow).

Returns PNG bytes plus a source type so the rest of the pipeline is
source-agnostic. Run directly to grab the screen to a file:

    python capture.py            # saves a screenshot to ./_capture_test.png
    python capture.py file.pdf   # renders first PDF page
"""

from __future__ import annotations

import io
import sys
from dataclasses import dataclass
from pathlib import Path

import mss
from PIL import Image


@dataclass
class Capture:
    image_bytes: bytes
    source_type: str  # "screenshot" | "pdf" | "image"


def grab_screen(monitor: int = 0) -> Capture:
    """Capture the full virtual screen (all monitors) as PNG bytes.

    monitor=0 is the combined virtual screen in mss; pass 1, 2, ... for a
    single physical monitor.
    """
    with mss.MSS() as sct:
        shot = sct.grab(sct.monitors[monitor])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return Capture(image_bytes=out.getvalue(), source_type="screenshot")


def load_image(path: str | Path) -> Capture:
    """Load a standalone image file as PNG bytes."""
    img = Image.open(path).convert("RGB")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return Capture(image_bytes=out.getvalue(), source_type="image")


def load_pdf(path: str | Path, page_number: int = 0, zoom: float = 2.0) -> Capture:
    """Render a single PDF page to a PNG image using PyMuPDF.

    `zoom` upscales the render (2.0 ≈ 144 DPI) so OCR/vision stay sharp.
    """
    import fitz  # PyMuPDF

    doc = fitz.open(path)
    try:
        page = doc.load_page(page_number)
        matrix = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=matrix)
        png_bytes = pix.tobytes("png")
    finally:
        doc.close()
    return Capture(image_bytes=png_bytes, source_type="pdf")


def extract_pdf_text(path: str | Path, page_number: int = 0) -> str:
    """Extract the embedded text layer of a PDF page (if any). Useful as a
    cleaner grounding source than OCR when the PDF is digital."""
    import fitz

    doc = fitz.open(path)
    try:
        return doc.load_page(page_number).get_text().strip()
    finally:
        doc.close()


def load_source(path: str | Path) -> Capture:
    """Dispatch by extension: PDF → render, image → load."""
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        return load_pdf(path)
    return load_image(path)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cap = load_source(sys.argv[1])
        out_path = "_capture_test.png"
    else:
        cap = grab_screen()
        out_path = "_capture_test.png"
    Path(out_path).write_bytes(cap.image_bytes)
    print(f"{cap.source_type}: wrote {len(cap.image_bytes)} bytes to {out_path}")
