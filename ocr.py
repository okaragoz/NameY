"""OCR support for NameY.

Some PDFs (older papers, scans) have no text layer, so there is nothing for
NameY to read a DOI or title out of. This module renders the first page(s) to
an image and recognises the text, which is then searched for a DOI just like a
normal text layer.

OCR ships with NameY (PyMuPDF for page rendering and rapidocr-onnxruntime, a
self-contained OCR engine that needs no extra system software). It is toggled
on or off per scan with the "OCR scanned PDFs" checkbox in the app. The
is_available() check below is a defensive fallback: if the components ever
fail to load, NameY still works for every PDF that already has a text layer.
"""
from __future__ import annotations

import logging
from pathlib import Path

logging.getLogger("ppocr").setLevel(logging.ERROR)

_engine = None          # cached RapidOCR engine (loading it is slow)
_AVAILABLE = None       # cached availability check


def is_available() -> bool:
    """True if the optional OCR dependencies can be imported."""
    global _AVAILABLE
    if _AVAILABLE is None:
        try:
            import fitz  # noqa: F401  (PyMuPDF)
            import rapidocr_onnxruntime  # noqa: F401
            _AVAILABLE = True
        except Exception:
            _AVAILABLE = False
    return _AVAILABLE


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def ocr_pdf(path, max_pages: int = 2, dpi: int = 200) -> str:
    """Render the first `max_pages` pages of a PDF and OCR them.

    Returns the recognised text as one string, or "" if OCR is unavailable
    or fails. Safe to call unconditionally; it never raises.
    """
    if not is_available():
        return ""
    try:
        import fitz
        import numpy as np
    except Exception:
        return ""

    pieces = []
    try:
        doc = fitz.open(str(path))
    except Exception:
        return ""
    try:
        engine = _get_engine()
        pages = min(max_pages, doc.page_count)
        for i in range(pages):
            try:
                page = doc[i]
                pix = page.get_pixmap(dpi=dpi, alpha=False, colorspace=fitz.csRGB)
                img = np.frombuffer(pix.samples, dtype=np.uint8)
                img = img.reshape(pix.height, pix.width, 3)
                result, _ = engine(img)
                if result:
                    pieces.extend(line[1] for line in result if len(line) > 1)
            except Exception:
                continue
    finally:
        doc.close()
    return "\n".join(pieces)


def has_text_layer(path, min_chars: int = 80) -> bool:
    """Heuristic: does this PDF already have an extractable text layer?

    Used to decide whether OCR is worth attempting. Returns True as soon as
    enough text is found, so it is cheap for normal PDFs.
    """
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
    except Exception:
        return True  # if unsure, assume yes and skip OCR
    found = 0
    for page in reader.pages[:3]:
        try:
            found += len((page.extract_text() or "").strip())
        except Exception:
            continue
        if found >= min_chars:
            return True
    return found >= min_chars
