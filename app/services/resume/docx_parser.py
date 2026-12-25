"""DOCX text extraction using python-docx preserving headings and tables."""

from dataclasses import dataclass
from io import BytesIO
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph

MIN_READABLE_CHARS = 40


class DocxParsingError(Exception):
    """Raised when a DOCX file cannot be parsed safely."""


@dataclass(frozen=True)
class DocxParseResult:
    """Extracted text and block metadata from a DOCX resume."""

    text: str
    section_count: int


def _iter_block_items(document: Document):
    """Yield paragraphs and tables in document reading order."""
    body = document.element.body
    for child in body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, document)
        elif child.tag.endswith("}tbl"):
            yield Table(child, document)


def extract_docx_text(content: bytes) -> DocxParseResult:
    """Extract text from a DOCX byte payload preserving headings and table rows."""
    if not content:
        raise DocxParsingError("The uploaded DOCX file is empty.")

    try:
        document = Document(BytesIO(content))
    except (BadZipFile, PackageNotFoundError, ValueError, KeyError) as exc:
        raise DocxParsingError(
            "The uploaded file is not a valid or readable DOCX document."
        ) from exc
    except Exception as exc:
        raise DocxParsingError("Failed to read the uploaded DOCX document.") from exc

    blocks: list[str] = []
    heading_count = 0

    for item in _iter_block_items(document):
        if isinstance(item, Paragraph):
            text = (item.text or "").strip()
            if not text:
                continue
            style_name = (item.style.name if item.style else "") or ""
            if style_name.lower().startswith("heading"):
                heading_count += 1
                blocks.append(f"\n## {text}")
            else:
                blocks.append(text)
        elif isinstance(item, Table):
            for row in item.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells if cell.text.strip()]
                if cells:
                    blocks.append(" | ".join(cells))

    combined = "\n".join(blocks).strip()
    readable_chars = sum(1 for ch in combined if ch.isalnum())

    if readable_chars < MIN_READABLE_CHARS:
        raise DocxParsingError(
            "The uploaded DOCX document does not contain enough readable text to analyze."
        )

    return DocxParseResult(text=combined, section_count=heading_count)
