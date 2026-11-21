"""PDF text extraction with page preservation (PyMuPDF)."""
from __future__ import annotations

from typing import List, Tuple


class PDFExtractionError(Exception):
    """Raised when a PDF cannot be parsed."""


def extract_pages(content: bytes) -> Tuple[List[Tuple[int, str]], bool]:
    """Extract text from PDF bytes.

    Returns (pages, is_scanned) where pages is a list of (page_number, text).
    page_number is 1-based. is_scanned is True when no selectable text was found.
    """
    import pymupdf

    try:
        doc = pymupdf.open(stream=content, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise PDFExtractionError(f"Could not open PDF: {str(exc)[:200]}") from exc

    try:
        if doc.page_count == 0:
            raise PDFExtractionError("The PDF has no pages.")
        pages: List[Tuple[int, str]] = []
        for i in range(doc.page_count):
            page = doc.load_page(i)
            text = page.get_text() or ""
            pages.append((i + 1, text))
        has_text = any(t.strip() for _, t in pages)
        return pages, (not has_text)
    finally:
        doc.close()