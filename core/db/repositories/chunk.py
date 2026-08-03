"""ChunkRepository — tenant-scoped async access to the ``chunks`` table."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select, update

from core.db.models import Chunk
from core.db.repositories.base import BaseRepository


class ChunkRepository(BaseRepository):
    """All methods automatically scope queries to ``ctx.tenant_id``."""

    async def get(self, chunk_id: uuid.UUID) -> Chunk | None:
        """Return a single chunk owned by the context tenant, or ``None``."""
        stmt = (
            select(Chunk).where(Chunk.tenant_id == self._ctx.tenant_id).where(Chunk.id == chunk_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_document(
        self,
        doc_id: uuid.UUID,
        *,
        include_tombstoned: bool = False,
    ) -> Sequence[Chunk]:
        """Return all chunks belonging to *doc_id* within the context tenant."""
        stmt = (
            select(Chunk)
            .where(Chunk.tenant_id == self._ctx.tenant_id)
            .where(Chunk.doc_id == doc_id)
            .order_by(Chunk.chunk_index)
        )
        if not include_tombstoned:
            stmt = stmt.where(Chunk.tombstoned.is_(False))
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def get_by_content_hash(self, content_hash: str) -> Chunk | None:
        """Return an existing live chunk with the given *content_hash*, or ``None``.

        Used during incremental ingestion to skip unchanged sections.
        """
        stmt = (
            select(Chunk)
            .where(Chunk.tenant_id == self._ctx.tenant_id)
            .where(Chunk.content_hash == content_hash)
            .where(Chunk.tombstoned.is_(False))
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def add(self, chunk: Chunk) -> None:
        """Persist a new chunk row (caller must flush/commit the session)."""
        self._session.add(chunk)

    async def tombstone_for_document(self, doc_id: uuid.UUID) -> int:
        """Mark all chunks for *doc_id* as tombstoned.

        Returns the number of rows updated.
        """
        stmt = (
            update(Chunk)
            .where(Chunk.tenant_id == self._ctx.tenant_id)
            .where(Chunk.doc_id == doc_id)
            .values(tombstoned=True)
            .returning(Chunk.id)
        )
        result = await self._session.execute(stmt)
        return len(result.fetchall())

    async def mark_indexed(self, chunk_id: uuid.UUID) -> None:
        """Set ``indexed_at`` to now for *chunk_id* within the context tenant."""
        from sqlalchemy.sql import func  # local import avoids circular dep

        stmt = (
            update(Chunk)
            .where(Chunk.tenant_id == self._ctx.tenant_id)
            .where(Chunk.id == chunk_id)
            .values(indexed_at=func.now())
        )
        await self._session.execute(stmt)
