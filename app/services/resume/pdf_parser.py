"""PDF text extraction using PyMuPDF with scanned/image-only detection."""

from dataclasses import dataclass

import pymupdf as fitz  # PyMuPDF

MIN_READABLE_CHARS = 40


class PdfParsingError(Exception):
    """Raised when a PDF cannot be parsed safely."""


class PdfOcrRequiredError(PdfParsingError):
    """Raised when a PDF appears to be scanned/image-only and requires OCR."""


@dataclass(frozen=True)
class PdfParseResult:
    """Extracted text and page metadata from a PDF resume."""

    text: str
    page_count: int
    image_count: int


def extract_pdf_text(content: bytes) -> PdfParseResult:
    """Extract text page-by-page from a PDF byte payload while detecting scanned documents."""
    if not content:
        raise PdfParsingError("The uploaded PDF file is empty.")

    try:
        document = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise PdfParsingError("The uploaded file is not a valid or readable PDF document.") from exc

    try:
        if document.is_encrypted:
            raise PdfParsingError("Password-protected PDF files are not supported.")

        page_count = document.page_count
        if page_count == 0:
            raise PdfParsingError("The uploaded PDF document contains no pages.")

        page_sections: list[str] = []
        total_images = 0

        for page_index in range(page_count):
            page = document.load_page(page_index)
            total_images += len(page.get_images(full=False))
            page_text = (page.get_text("text") or "").strip()
            if page_text:
                page_sections.append(f"--- Page {page_index + 1} ---\n{page_text}")

        combined_text = "\n\n".join(page_sections).strip()
        readable_chars = sum(1 for ch in combined_text if ch.isalnum())

        if readable_chars < MIN_READABLE_CHARS:
            if total_images > 0:
                raise PdfOcrRequiredError(
                    "This PDF appears to be scanned or image-only. Please upload a text-based PDF/DOCX or run OCR first."
                )
            raise PdfParsingError(
                "The uploaded PDF does not contain enough readable text to analyze."
            )

        return PdfParseResult(
            text=combined_text,
            page_count=page_count,
            image_count=total_images,
        )
    finally:
        document.close()
