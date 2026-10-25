"""Unit tests for document loading: parsers, normalizer, connector registry."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from pathlib import Path

import docx
import pytest
from structlog.testing import capture_logs

from core.context import RequestContext
from ingestion.connectors.base import RawDocRef
from ingestion.connectors.registry import UnknownConnectorTypeError, build_connector
from ingestion.normalizer import NormalizedDoc, Normalizer

_CTX = RequestContext(
    tenant_id=uuid.UUID("00000000-0000-0000-0000-00000000000a"),
    user_id="test@example.com",
    scopes=frozenset({"ingest"}),
)
_SOURCE = uuid.UUID("00000000-0000-0000-0000-00000000000b")
_MODIFIED = datetime(2026, 1, 1, tzinfo=UTC)


def _pdf(text: str) -> bytes:
    """Build a minimal one-page PDF with a text layer (no OCR needed)."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def _docx() -> bytes:
    document = docx.Document()
    document.add_heading("Intro", level=1)
    document.add_paragraph("Body text.")
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


_SAMPLES = {
    "text/plain": b"Hello plain\r\nsecond line  \r\n",
    "text/markdown": b"# Title\n\nSome *markdown*.\n",
    "text/html": (
        b"<html><body><h1>Title</h1><p>Para</p><script>x()</script>"
        b"<div>foo</div><div>bar</div></body></html>"
    ),
    "application/pdf": _pdf("Hello PDF - this page has a real text layer so no OCR is needed"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": _docx(),
}
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _normalize(mime_type: str, data: bytes, uri: str = "doc") -> NormalizedDoc | None:
    ref = RawDocRef(uri=uri, mime_type=mime_type, modified_at=_MODIFIED)
    return Normalizer().normalize(ref, data, ctx=_CTX, source_id=_SOURCE)


@pytest.mark.unit
@pytest.mark.parametrize("mime_type", list(_SAMPLES))
def test_each_parser_produces_stable_hash(mime_type: str) -> None:
    first = _normalize(mime_type, _SAMPLES[mime_type])
    second = _normalize(mime_type, _SAMPLES[mime_type])
    assert first is not None
    assert second is not None
    assert first.body_markdown
    assert first.content_hash == second.content_hash
    assert first.doc_id == second.doc_id


@pytest.mark.unit
def test_line_endings_and_trailing_whitespace_do_not_change_hash() -> None:
    crlf = _normalize("text/plain", b"a  \r\n\r\n\r\n\r\nb\r\n")
    lf = _normalize("text/plain", b"a\n\nb")
    assert crlf is not None
    assert lf is not None
    assert crlf.content_hash == lf.content_hash


@pytest.mark.unit
def test_pdf_and_html_text_extracted() -> None:
    pdf = _normalize("application/pdf", _SAMPLES["application/pdf"])
    html = _normalize("text/html", _SAMPLES["text/html"])
    assert pdf is not None
    assert "Hello PDF" in pdf.body_markdown
    assert html is not None
    assert html.body_markdown.startswith("# Title\n\nPara")
    assert "foobar" not in html.body_markdown  # adjacent blocks stay separate words
    assert "x()" not in html.body_markdown
    assert html.title == "Title"


@pytest.mark.unit
def test_unsupported_mime_logs_audit_and_returns_none() -> None:
    with capture_logs() as logs:
        result = _normalize("application/zip", b"PK\x03\x04", uri="bundle.zip")
    assert result is None
    assert logs == [
        {
            "event": "audit",
            "log_level": "warning",
            "reason": "unsupported_format",
            "uri": "bundle.zip",
            "mime_type": "application/zip",
            "tenant_id": str(_CTX.tenant_id),
            "source_id": str(_SOURCE),
            "trace_id": _CTX.trace_id,
        }
    ]


@pytest.mark.unit
def test_mime_parameters_are_ignored() -> None:
    assert _normalize("text/plain; charset=utf-8", b"hi") is not None


@pytest.mark.unit
@pytest.mark.parametrize("declared", ["", "application/octet-stream"])
def test_generic_mime_falls_back_to_file_name(declared: str) -> None:
    doc = _normalize(declared, _docx(), uri="dir/report.docx")
    assert doc is not None
    assert doc.metadata["mime_type"] == _DOCX_MIME


@pytest.mark.unit
def test_bom_does_not_change_hash_or_hide_heading() -> None:
    with_bom = _normalize("text/markdown", b"\xef\xbb\xbf# Title\n\nBody")
    without = _normalize("text/markdown", b"# Title\n\nBody")
    assert with_bom is not None
    assert without is not None
    assert with_bom.content_hash == without.content_hash
    assert with_bom.title == "Title"


@pytest.mark.unit
def test_docx_tables_are_kept() -> None:
    document = docx.Document()
    document.add_table(rows=1, cols=2).rows[0].cells[0].text = "SLA"
    buf = io.BytesIO()
    document.save(buf)
    doc = _normalize(_DOCX_MIME, buf.getvalue())
    assert doc is not None
    assert "SLA" in doc.body_markdown


@pytest.mark.unit
def test_unknown_connector_type_rejected() -> None:
    with pytest.raises(UnknownConnectorTypeError) as exc:
        build_connector("dropbox", {})
    assert exc.value.code == "unknown_connector_type"


@pytest.mark.unit
def test_local_fs_lists_and_refuses_paths_outside_root(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# A", encoding="utf-8")
    connector = build_connector("local_fs", {"root": str(tmp_path)})
    [ref] = list(connector.list_documents(since=None))
    doc = Normalizer().normalize(ref, connector.fetch(ref), ctx=_CTX, source_id=_SOURCE)
    assert doc is not None
    assert doc.metadata["mime_type"] == "text/markdown"
    assert doc.title == "A"
    outside = RawDocRef(uri="../x", mime_type="text/plain", modified_at=_MODIFIED)
    with pytest.raises(PermissionError):
        connector.fetch(outside)
