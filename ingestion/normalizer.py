"""Turn a fetched raw document into the canonical ``NormalizedDoc``.

The normalizer picks a parser by MIME type, canonicalizes the resulting
Markdown (the single place whitespace is normalized, so hashes are stable
across formats and runs), and derives a deterministic ``doc_id`` and
``content_hash``.  Documents that cannot be ingested are skipped with a
structured ``audit`` log entry and ``None`` is returned; the persisted audit
row is written by the caller.

Usage::

    doc = Normalizer().normalize(ref, connector.fetch(ref), ctx=ctx, source_id=source.id)
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
import uuid
from dataclasses import dataclass
from itertools import pairwise

import structlog
from markdown_it import MarkdownIt

from core.context import RequestContext
from ingestion.connectors.base import RawDocRef
from ingestion.parsers import PARSERS

logger = structlog.get_logger(__name__)

_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")

# Slim images ship no /etc/mime.types, and the stdlib table lacks ``.docx``.
mimetypes.add_type(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"
)
# Declared types that say nothing about the format; fall back to the file name.
_GENERIC_MIME_TYPES = {"", "application/octet-stream", "binary/octet-stream"}


@dataclass(frozen=True, slots=True)
class NormalizedDoc:
    """Canonical, format-independent representation of one source document.

    Attributes:
        doc_id:         Deterministic ``uuid5`` of ``source_id`` + ``ref.uri``;
                        re-ingesting the same document keeps the same id.
        source_id:      UUID of the registered source the document came from.
        tenant_id:      UUID of the owning tenant.
        title:          ``metadata["title"]``, else the first Markdown heading,
                        else ``metadata["filename"]`` or the URI's basename.
        body_markdown:  Canonicalized Markdown body (never empty).
        metadata:       Source metadata plus ``last_modified`` (ISO 8601) and
                        ``mime_type``.
        content_hash:   Hex SHA-256 of ``body_markdown`` encoded as UTF-8.
    """

    doc_id: uuid.UUID
    source_id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    body_markdown: str
    metadata: dict[str, str]
    content_hash: str


def canonicalize(text: str) -> str:
    """Normalize line endings and whitespace so equal content hashes equally."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _EXCESS_BLANK_LINES.sub("\n\n", text).strip()


def _first_heading(markdown: str) -> str | None:
    """Return the text of the first Markdown heading, if any."""
    tokens = MarkdownIt().parse(markdown)
    for token, inline in pairwise(tokens):
        if token.type == "heading_open" and (text := inline.content.strip()):
            return text
    return None


class Normalizer:
    """Parses raw document bytes into ``NormalizedDoc`` records."""

    def normalize(
        self,
        ref: RawDocRef,
        data: bytes,
        *,
        ctx: RequestContext,
        source_id: uuid.UUID,
    ) -> NormalizedDoc | None:
        """Parse and normalize one document for ``ctx.tenant_id``.

        Returns ``None`` (after an ``audit`` log entry) when the MIME type is
        unsupported (``unsupported_format``) or the parsed body is empty
        (``empty_document``).  Parser errors on corrupt input propagate.
        """
        # ``filename`` lets connectors whose URIs are opaque ids supply a real name.
        name = ref.metadata.get("filename") or ref.uri.replace("\\", "/").rsplit("/", 1)[-1]
        # Connectors report only a declared MIME type; fall back to the file name here.
        mime_type = ref.mime_type.split(";", 1)[0].strip().lower()
        if mime_type in _GENERIC_MIME_TYPES:
            mime_type = mimetypes.guess_type(name)[0] or ""
        parser = PARSERS.get(mime_type)
        if parser is None:
            self._skip("unsupported_format", ref, mime_type, ctx, source_id)
            return None
        body = canonicalize(parser(data))
        if not body:
            self._skip("empty_document", ref, mime_type, ctx, source_id)
            return None
        return NormalizedDoc(
            doc_id=uuid.uuid5(source_id, ref.uri),
            source_id=source_id,
            tenant_id=ctx.tenant_id,
            title=ref.metadata.get("title") or _first_heading(body) or name or ref.uri,
            body_markdown=body,
            metadata={
                **ref.metadata,
                "last_modified": ref.modified_at.isoformat(),
                "mime_type": mime_type,
            },
            content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        )

    @staticmethod
    def _skip(
        reason: str, ref: RawDocRef, mime_type: str, ctx: RequestContext, source_id: uuid.UUID
    ) -> None:
        logger.warning(
            "audit",
            reason=reason,
            uri=ref.uri,
            mime_type=mime_type,
            tenant_id=str(ctx.tenant_id),
            source_id=str(source_id),
            trace_id=ctx.trace_id,
        )
