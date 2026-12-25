"""Unified resume document parsing dispatcher."""

from dataclasses import dataclass
from typing import Literal

from app.services.resume.docx_parser import DocxParsingError, extract_docx_text
from app.services.resume.pdf_parser import PdfOcrRequiredError, PdfParsingError, extract_pdf_text


class DocumentParsingError(Exception):
    """Generic parsing failure for unsupported or corrupted resumes."""


class OcrRequiredError(DocumentParsingError):
    """Raised when a document requires OCR before text analysis."""


@dataclass(frozen=True)
class ParsedDocument:
    """Normalized parsing output independent of file format."""

    text: str
    file_type: Literal["pdf", "docx"]
    char_count: int


def parse_resume_document(content: bytes, file_type: str) -> ParsedDocument:
    """Dispatch document extraction by validated file type."""
    normalized = file_type.lower().lstrip(".")

    if normalized == "pdf":
        try:
            pdf_result = extract_pdf_text(content)
        except PdfOcrRequiredError as exc:
            raise OcrRequiredError(str(exc)) from exc
        except PdfParsingError as exc:
            raise DocumentParsingError(str(exc)) from exc
        return ParsedDocument(
            text=pdf_result.text,
            file_type="pdf",
            char_count=len(pdf_result.text),
        )

    if normalized == "docx":
        try:
            docx_result = extract_docx_text(content)
        except DocxParsingError as exc:
            raise DocumentParsingError(str(exc)) from exc
        return ParsedDocument(
            text=docx_result.text,
            file_type="docx",
            char_count=len(docx_result.text),
        )

    raise DocumentParsingError(f"Unsupported document format: {file_type}.")
