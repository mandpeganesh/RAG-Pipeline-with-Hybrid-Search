"""Base repository providing the tenant-scoped async session pattern.

Every concrete repository subclass receives an ``AsyncSession`` at
construction time and uses ``_ctx`` to enforce ``tenant_id`` isolation on
every query.  Direct callers must *never* build raw SQL outside this layer
(see task 2.4 for the lint guard).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from core.context import RequestContext


class BaseRepository:
    """Async SQLAlchemy repository base.

    Args:
        session: The SQLAlchemy async session for this unit-of-work.
        ctx:     The request context carrying ``tenant_id`` used to scope
                 every query automatically.
    """

    def __init__(self, session: AsyncSession, ctx: RequestContext) -> None:
        self._session = session
        self._ctx = ctx
