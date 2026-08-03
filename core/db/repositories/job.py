"""JobRepository — tenant-scoped async access to the ``jobs`` table."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select, update

from core.db.models import Job
from core.db.repositories.base import BaseRepository


class JobRepository(BaseRepository):
    """All methods automatically scope queries to ``ctx.tenant_id``."""

    async def get(self, job_id: uuid.UUID) -> Job | None:
        """Return a job owned by the context tenant, or ``None``."""
        stmt = select(Job).where(Job.tenant_id == self._ctx.tenant_id).where(Job.id == job_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_idempotency_key(self, key: str) -> Job | None:
        """Return a job matching *key* for the context tenant, or ``None``.

        Used by the API to de-duplicate ingest requests within 24 hours.
        """
        stmt = (
            select(Job)
            .where(Job.tenant_id == self._ctx.tenant_id)
            .where(Job.idempotency_key == key)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_recent(self, limit: int = 20) -> Sequence[Job]:
        """Return the most recent *limit* jobs for the context tenant."""
        stmt = (
            select(Job)
            .where(Job.tenant_id == self._ctx.tenant_id)
            .order_by(Job.created_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def add(self, job: Job) -> None:
        """Persist a new job row (caller must flush/commit the session)."""
        self._session.add(job)

    async def update_status(
        self,
        job_id: uuid.UUID,
        status: str,
        *,
        documents_processed: int | None = None,
        chunks_indexed: int | None = None,
        errors: int | None = None,
        error_detail: str | None = None,
    ) -> None:
        """Update the status (and optional counters) of a job.

        Only the context tenant's jobs can be updated.
        """
        values: dict[str, object] = {"status": status}
        if documents_processed is not None:
            values["documents_processed"] = documents_processed
        if chunks_indexed is not None:
            values["chunks_indexed"] = chunks_indexed
        if errors is not None:
            values["errors"] = errors
        if error_detail is not None:
            values["error_detail"] = error_detail

        stmt = (
            update(Job)
            .where(Job.tenant_id == self._ctx.tenant_id)
            .where(Job.id == job_id)
            .values(**values)
        )
        await self._session.execute(stmt)
