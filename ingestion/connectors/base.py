"""``SourceConnector`` protocol shared by every source type.

A connector only knows how to enumerate and download raw bytes from its
backing system (local filesystem, S3, SharePoint, ...).  Parsing and
normalization happen downstream in the loader, so connectors stay
format-agnostic.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class RawDocRef:
    """Pointer to one raw document inside a source.

    Attributes:
        uri:          Connector-specific locator (path, ``s3://`` key, item URL).
                      Stable across runs so it can identify the document.
        mime_type:    MIME type declared by the source, or ``""`` when it declares
                      none (the normalizer then guesses from the file name).
        modified_at:  Last-modified timestamp (timezone-aware) reported by
                      the source.
        metadata:     Extra source metadata (e.g. ``author``, ``url``,
                      ``title``) carried into the normalized document.
    """

    uri: str
    mime_type: str
    modified_at: datetime
    metadata: dict[str, str] = field(default_factory=dict)


class SourceConnector(Protocol):
    """Enumerates and fetches raw documents from one configured source."""

    def list_documents(self, since: datetime | None) -> Iterable[RawDocRef]:
        """Yield documents modified after *since* (all documents when ``None``)."""
        ...

    def fetch(self, ref: RawDocRef) -> bytes:
        """Return the raw bytes of the document referenced by *ref*."""
        ...
