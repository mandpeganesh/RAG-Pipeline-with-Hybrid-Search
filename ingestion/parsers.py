"""Format parsers: raw document bytes -> Markdown text.

Each parser takes the bytes fetched by a connector and returns Markdown so the
downstream chunker can split on headings regardless of the source format.
Parsers do no whitespace canonicalization; ``ingestion.normalizer`` does that in
one place so every format hashes stably.  Corrupt input raises the underlying
library's exception; the caller decides how to handle it.

``PARSERS`` maps a bare MIME type (no parameters) to its parser.
"""

from __future__ import annotations

import io
from collections.abc import Callable

import docx
import pypdfium2 as pdfium
import pytesseract
from bs4 import BeautifulSoup, Tag
from docx.table import Table
from PIL import Image


def parse_text(data: bytes) -> str:
    """Decode UTF-8 text (dropping any BOM), replacing undecodable bytes."""
    return data.decode("utf-8-sig", errors="replace")


# Markdown is already the target format; title extraction (markdown-it-py)
# happens in the normalizer for every format.
parse_markdown = parse_text


def _text(tag: Tag) -> str:
    """Return the tag's text with all whitespace runs collapsed to single spaces."""
    return " ".join(tag.get_text(" ").split())


def parse_html(data: bytes) -> str:
    """Convert HTML to simple Markdown: headings, list items, paragraphs."""
    soup = BeautifulSoup(data, "html.parser")
    # ac:parameter = Confluence macro settings (language, server ids), not content.
    for tag in soup(["script", "style", "noscript", "template", "ac:parameter"]):
        tag.decompose()
    for br in soup("br"):
        br.replace_with("\n")
    for h in soup(["h1", "h2", "h3", "h4", "h5", "h6"]):
        h.replace_with(f"\n\n{'#' * int(h.name[1])} {_text(h)}\n\n")
    for p in soup("p"):
        p.replace_with(f"\n\n{_text(p)}\n\n")
    for li in soup("li"):
        li.replace_with(f"\n- {_text(li)}")
    # Source indentation is meaningless in HTML; drop it so it isn't read as code.
    # Newline separator keeps text of adjacent blocks (div, td, ...) from fusing.
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines())


# Pages whose text layer is shorter than this are treated as scans and OCR'd.
_MIN_TEXT_LAYER_CHARS = 50


def _ocr(image: Image.Image) -> str:
    """OCR one image (the call needs the ``tesseract`` binary installed)."""
    return str(pytesseract.image_to_string(image))


def parse_image(data: bytes) -> str:
    """Extract text from a PNG/JPEG image via OCR."""
    # Pillow sniffs the real format from magic bytes; pin it so a renamed EPS etc. is
    # rejected instead of being handed to a riskier decoder (e.g. Ghostscript).
    with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
        return _ocr(image)


def parse_pdf(data: bytes) -> str:
    """Extract text per page, falling back to OCR for pages with no text layer."""
    pdf = pdfium.PdfDocument(data)
    try:
        pages = []
        for page in pdf:
            text = page.get_textpage().get_text_bounded()
            # A scan may carry a tiny text layer (page number, Bates stamp), so OCR any
            # near-empty page at 300 DPI grayscale and keep whichever text is longer.
            # ponytail: length heuristic; check for page images if it misfires.
            if len(text.strip()) < _MIN_TEXT_LAYER_CHARS:
                ocr = _ocr(page.render(scale=300 / 72, grayscale=True).to_pil())
                text = max(text, ocr, key=lambda t: len(t.strip()))
            pages.append(text)
    finally:
        pdf.close()
    return "\n\n".join(pages)


def parse_docx(data: bytes) -> str:
    """Convert DOCX to Markdown; ``Heading N`` styles become ``#`` headings, table rows ``|``-joined."""
    blocks: list[str] = []
    for para in docx.Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(para, Table):
            blocks.extend(" | ".join(cell.text for cell in row.cells) for row in para.rows)
            continue
        style = para.style.name if para.style is not None else ""
        level = style.removeprefix("Heading ")
        prefix = (
            f"{'#' * min(int(level), 6)} "
            if style.startswith("Heading ") and level.isdigit()
            else ""
        )
        blocks.append(prefix + para.text)
    return "\n\n".join(blocks)


PARSERS: dict[str, Callable[[bytes], str]] = {
    "text/plain": parse_text,
    "text/markdown": parse_markdown,
    "text/x-markdown": parse_markdown,
    "text/html": parse_html,
    "application/pdf": parse_pdf,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": parse_docx,
    "image/png": parse_image,
    "image/jpeg": parse_image,
}
