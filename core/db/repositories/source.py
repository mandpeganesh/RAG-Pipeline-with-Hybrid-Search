"""SourceRepository — tenant-scoped async access to the ``sources`` table."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select

from core.db.models import Source
from core.db.repositories.base import BaseRepository


class SourceRepository(BaseRepository):
    """All methods automatically scope queries to ``ctx.tenant_id``."""

    async def get(self, source_id: uuid.UUID) -> Source | None:
        """Return an active source owned by the context tenant, or ``None``."""
        stmt = (
            select(Source)
            .where(Source.tenant_id == self._ctx.tenant_id)
            .where(Source.id == source_id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_active(self) -> Sequence[Source]:
        """Return all active sources for the context tenant."""
        stmt = (
            select(Source)
            .where(Source.tenant_id == self._ctx.tenant_id)
            .where(Source.is_active.is_(True))
            .order_by(Source.name)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def add(self, source: Source) -> None:
        """Persist a new source row (caller must flush/commit the session)."""
        self._session.add(source)
