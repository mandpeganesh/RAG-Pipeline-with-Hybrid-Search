"""DocumentRepository — tenant-scoped async access to the ``documents`` table."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select

from core.db.models import Document
from core.db.repositories.base import BaseRepository


class DocumentRepository(BaseRepository):
    """All methods automatically scope queries to ``ctx.tenant_id``."""

    async def get(self, doc_id: uuid.UUID) -> Document | None:
        """Return a document owned by the context tenant, or ``None``."""
        stmt = (
            select(Document)
            .where(Document.tenant_id == self._ctx.tenant_id)
            .where(Document.id == doc_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_content_hash(self, content_hash: str) -> Document | None:
        """Return an existing document with *content_hash*, or ``None``.

        Used during incremental ingestion to skip unchanged documents.
        """
        stmt = (
            select(Document)
            .where(Document.tenant_id == self._ctx.tenant_id)
            .where(Document.content_hash == content_hash)
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_source(self, source_id: uuid.UUID) -> Sequence[Document]:
        """Return all documents belonging to *source_id* for the context tenant."""
        stmt = (
            select(Document)
            .where(Document.tenant_id == self._ctx.tenant_id)
            .where(Document.source_id == source_id)
            .order_by(Document.ingested_at.desc())
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def add(self, document: Document) -> None:
        """Persist a new document row (caller must flush/commit the session)."""
        self._session.add(document)

    async def update_content_hash(self, doc_id: uuid.UUID, content_hash: str) -> None:
        """Update the content hash of an existing document."""
        from sqlalchemy import update  # local to avoid circular dep

        stmt = (
            update(Document)
            .where(Document.tenant_id == self._ctx.tenant_id)
            .where(Document.id == doc_id)
            .values(content_hash=content_hash)
        )
        await self._session.execute(stmt)
