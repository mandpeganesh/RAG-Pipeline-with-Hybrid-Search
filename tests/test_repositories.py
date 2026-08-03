"""Unit tests for the repository layer — SQL and ChromaDB paths.

Covers:
* Happy-path CRUD operations (get, add, list, update).
* Cross-tenant isolation: proves that every query embeds a ``tenant_id``
  predicate so tenant A can never retrieve tenant B's rows / vectors.

These are pure unit tests (no external services).  The SQLAlchemy
``AsyncSession`` is mocked; the ChromaDB collection is replaced with a
``MagicMock``.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.context import RequestContext
from core.db.models import Chunk, Document, Job, Source
from core.db.repositories import (
    ChunkRepository,
    DocumentRepository,
    JobRepository,
    SourceRepository,
)
from core.vectorstore import ChromaRepository

# ---------------------------------------------------------------------------
# Constants / helpers
# ---------------------------------------------------------------------------

_TENANT_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
_TENANT_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
_DOC_ID = uuid.UUID("dddddddd-dddd-dddd-dddd-dddddddddddd")
_CHUNK_ID = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")
_SOURCE_ID = uuid.UUID("eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee")
_JOB_ID = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")


def _ctx(tenant_id: uuid.UUID) -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        user_id="test@example.com",
        scopes=frozenset({"admin"}),
    )


CTX_A = _ctx(_TENANT_A)
CTX_B = _ctx(_TENANT_B)


def _mock_session() -> AsyncMock:
    """Return a minimal AsyncSession mock."""
    session = AsyncMock()
    session.add = MagicMock()  # add() is synchronous
    return session


def _scalar_result(value: Any) -> AsyncMock:
    """Wrap *value* in a mock that simulates session.execute() result."""
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    result.scalars.return_value.all.return_value = value if value is not None else []
    result.fetchall.return_value = [("id1",)] if value else []
    return AsyncMock(return_value=result)


def _stmt_sql(stmt: Any) -> str:
    """Return a printable parameterised string of the statement's WHERE clause."""
    try:
        return str(stmt.whereclause)
    except AttributeError:
        return str(stmt)


def _tenant_param(stmt: Any) -> Any:
    """Extract the tenant_id bound-parameter value from a compiled statement.

    SQLAlchemy renders ``:tenant_id_1`` as the placeholder name regardless of
    the actual UUID value.  We must compile the statement and read the params
    dict to assert that different contexts bind different UUIDs.
    """
    compiled = stmt.compile()
    params = compiled.params
    # The parameter key is always 'tenant_id_1' (first occurrence of tenant_id).
    for key, value in params.items():
        if "tenant_id" in key:
            return value
    raise AssertionError(f"No tenant_id param found in statement params: {params}")


# ---------------------------------------------------------------------------
# ChunkRepository
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestChunkRepository:
    """Tests for ChunkRepository."""

    # ------------------------------------------------------------------
    # get()
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_returns_chunk_from_session(self) -> None:
        chunk = MagicMock(spec=Chunk)
        session = _mock_session()
        session.execute = _scalar_result(chunk)

        repo = ChunkRepository(session, CTX_A)
        result = await repo.get(_CHUNK_ID)

        assert result is chunk
        session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_includes_tenant_id_in_where_clause(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = ChunkRepository(session, CTX_A)
        await repo.get(_CHUNK_ID)

        stmt = session.execute.call_args[0][0]
        where_sql = _stmt_sql(stmt)
        assert "tenant_id" in where_sql, f"WHERE clause missing tenant_id: {where_sql}"

    @pytest.mark.asyncio
    async def test_get_cross_tenant_isolation(self) -> None:
        """Tenant A's context binds tenant A's UUID, tenant B's binds tenant B's."""
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo_a = ChunkRepository(session, CTX_A)
        await repo_a.get(_CHUNK_ID)
        stmt_a = session.execute.call_args[0][0]

        session.execute = _scalar_result(None)
        repo_b = ChunkRepository(session, CTX_B)
        await repo_b.get(_CHUNK_ID)
        stmt_b = session.execute.call_args[0][0]

        assert _tenant_param(stmt_a) == _TENANT_A
        assert _tenant_param(stmt_b) == _TENANT_B
        assert _tenant_param(stmt_a) != _tenant_param(stmt_b)

    @pytest.mark.asyncio
    async def test_get_returns_none_when_session_returns_none(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = ChunkRepository(session, CTX_A)
        assert await repo.get(_CHUNK_ID) is None

    # ------------------------------------------------------------------
    # list_for_document()
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_list_for_document_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo = ChunkRepository(session, CTX_A)
        await repo.list_for_document(_DOC_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_list_for_document_excludes_tombstoned_by_default(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo = ChunkRepository(session, CTX_A)
        await repo.list_for_document(_DOC_ID)

        stmt = session.execute.call_args[0][0]
        assert "tombstoned" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_list_for_document_cross_tenant_uses_different_predicate(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo_a = ChunkRepository(session, CTX_A)
        await repo_a.list_for_document(_DOC_ID)
        stmt_a = session.execute.call_args[0][0]

        session.execute = _scalar_result([])
        repo_b = ChunkRepository(session, CTX_B)
        await repo_b.list_for_document(_DOC_ID)
        stmt_b = session.execute.call_args[0][0]

        assert _tenant_param(stmt_a) == _TENANT_A
        assert _tenant_param(stmt_b) == _TENANT_B
        assert _tenant_param(stmt_a) != _tenant_param(stmt_b)

    # ------------------------------------------------------------------
    # add()
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_add_calls_session_add(self) -> None:
        session = _mock_session()
        chunk = MagicMock(spec=Chunk)

        repo = ChunkRepository(session, CTX_A)
        await repo.add(chunk)

        session.add.assert_called_once_with(chunk)

    # ------------------------------------------------------------------
    # tombstone_for_document()
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_tombstone_for_document_includes_tenant_id(self) -> None:
        session = _mock_session()
        mock_result = MagicMock()
        mock_result.fetchall.return_value = []
        session.execute = AsyncMock(return_value=mock_result)

        repo = ChunkRepository(session, CTX_A)
        await repo.tombstone_for_document(_DOC_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in str(stmt)

    # ------------------------------------------------------------------
    # get_by_content_hash()
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_by_content_hash_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = ChunkRepository(session, CTX_A)
        await repo.get_by_content_hash("abc123")

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)


# ---------------------------------------------------------------------------
# DocumentRepository
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestDocumentRepository:
    """Tests for DocumentRepository."""

    @pytest.mark.asyncio
    async def test_get_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = DocumentRepository(session, CTX_A)
        await repo.get(_DOC_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_get_cross_tenant_uses_different_predicate(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)
        repo_a = DocumentRepository(session, CTX_A)
        await repo_a.get(_DOC_ID)
        stmt_a = session.execute.call_args[0][0]

        session.execute = _scalar_result(None)
        repo_b = DocumentRepository(session, CTX_B)
        await repo_b.get(_DOC_ID)
        stmt_b = session.execute.call_args[0][0]

        assert _tenant_param(stmt_a) == _TENANT_A
        assert _tenant_param(stmt_b) == _TENANT_B
        assert _tenant_param(stmt_a) != _tenant_param(stmt_b)

    @pytest.mark.asyncio
    async def test_get_by_content_hash_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = DocumentRepository(session, CTX_A)
        await repo.get_by_content_hash("deadbeef")

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_list_for_source_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo = DocumentRepository(session, CTX_A)
        await repo.list_for_source(_SOURCE_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_add_calls_session_add(self) -> None:
        session = _mock_session()
        doc = MagicMock(spec=Document)

        repo = DocumentRepository(session, CTX_A)
        await repo.add(doc)

        session.add.assert_called_once_with(doc)


# ---------------------------------------------------------------------------
# SourceRepository
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSourceRepository:
    """Tests for SourceRepository."""

    @pytest.mark.asyncio
    async def test_get_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = SourceRepository(session, CTX_A)
        await repo.get(_SOURCE_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_get_cross_tenant_uses_different_predicate(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)
        repo_a = SourceRepository(session, CTX_A)
        await repo_a.get(_SOURCE_ID)
        stmt_a = session.execute.call_args[0][0]

        session.execute = _scalar_result(None)
        repo_b = SourceRepository(session, CTX_B)
        await repo_b.get(_SOURCE_ID)
        stmt_b = session.execute.call_args[0][0]

        assert _tenant_param(stmt_a) == _TENANT_A
        assert _tenant_param(stmt_b) == _TENANT_B
        assert _tenant_param(stmt_a) != _tenant_param(stmt_b)

    @pytest.mark.asyncio
    async def test_list_active_includes_tenant_id_and_is_active_filter(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo = SourceRepository(session, CTX_A)
        await repo.list_active()

        stmt = session.execute.call_args[0][0]
        where_sql = _stmt_sql(stmt)
        assert "tenant_id" in where_sql
        assert "is_active" in where_sql

    @pytest.mark.asyncio
    async def test_add_calls_session_add(self) -> None:
        session = _mock_session()
        source = MagicMock(spec=Source)

        repo = SourceRepository(session, CTX_A)
        await repo.add(source)

        session.add.assert_called_once_with(source)


# ---------------------------------------------------------------------------
# JobRepository
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestJobRepository:
    """Tests for JobRepository."""

    @pytest.mark.asyncio
    async def test_get_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = JobRepository(session, CTX_A)
        await repo.get(_JOB_ID)

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_get_cross_tenant_uses_different_predicate(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)
        repo_a = JobRepository(session, CTX_A)
        await repo_a.get(_JOB_ID)
        stmt_a = session.execute.call_args[0][0]

        session.execute = _scalar_result(None)
        repo_b = JobRepository(session, CTX_B)
        await repo_b.get(_JOB_ID)
        stmt_b = session.execute.call_args[0][0]

        assert _tenant_param(stmt_a) == _TENANT_A
        assert _tenant_param(stmt_b) == _TENANT_B
        assert _tenant_param(stmt_a) != _tenant_param(stmt_b)

    @pytest.mark.asyncio
    async def test_get_by_idempotency_key_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result(None)

        repo = JobRepository(session, CTX_A)
        await repo.get_by_idempotency_key("idem-key-abc")

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_list_recent_includes_tenant_id(self) -> None:
        session = _mock_session()
        session.execute = _scalar_result([])

        repo = JobRepository(session, CTX_A)
        await repo.list_recent()

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in _stmt_sql(stmt)

    @pytest.mark.asyncio
    async def test_update_status_includes_tenant_id(self) -> None:
        session = _mock_session()
        mock_result = MagicMock()
        session.execute = AsyncMock(return_value=mock_result)

        repo = JobRepository(session, CTX_A)
        await repo.update_status(_JOB_ID, "succeeded")

        stmt = session.execute.call_args[0][0]
        assert "tenant_id" in str(stmt)

    @pytest.mark.asyncio
    async def test_add_calls_session_add(self) -> None:
        session = _mock_session()
        job = MagicMock(spec=Job)

        repo = JobRepository(session, CTX_A)
        await repo.add(job)

        session.add.assert_called_once_with(job)


# ---------------------------------------------------------------------------
# ChromaRepository — vector-store path
# ---------------------------------------------------------------------------


def _make_chroma_repo(tenant_id: uuid.UUID) -> tuple[ChromaRepository, MagicMock]:
    """Return a ``ChromaRepository`` backed by a mock ChromaDB collection.

    Returns ``(repo, mock_collection)`` so callers can inspect calls.
    """
    ctx = _ctx(tenant_id)
    mock_client = MagicMock()
    mock_collection = MagicMock()
    mock_client.get_or_create_collection.return_value = mock_collection
    # Default empty query result
    mock_collection.query.return_value = {
        "ids": [[]],
        "distances": [[]],
        "metadatas": [[]],
        "documents": [[]],
    }
    mock_collection.get.return_value = {"ids": []}
    repo = ChromaRepository(mock_client, ctx)
    return repo, mock_collection


@pytest.mark.unit
class TestChromaRepository:
    """Tests for ChromaRepository — tenant isolation on every call."""

    # ------------------------------------------------------------------
    # query()
    # ------------------------------------------------------------------

    def test_query_injects_tenant_id_in_where(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        repo.query([0.1, 0.2, 0.3])

        _, kwargs = col.query.call_args
        where = kwargs["where"]
        assert where.get("tenant_id") == str(
            _TENANT_A
        ), f"query() where clause missing/wrong tenant_id: {where}"

    def test_query_cross_tenant_uses_different_where(self) -> None:
        repo_a, col_a = _make_chroma_repo(_TENANT_A)
        repo_b, col_b = _make_chroma_repo(_TENANT_B)

        repo_a.query([0.1, 0.2])
        repo_b.query([0.1, 0.2])

        where_a = col_a.query.call_args[1]["where"]
        where_b = col_b.query.call_args[1]["where"]

        assert where_a["tenant_id"] == str(_TENANT_A)
        assert where_b["tenant_id"] == str(_TENANT_B)
        assert where_a != where_b, "Tenant A and B share the same where clause — isolation broken"

    def test_query_tenant_b_cannot_see_tenant_a_data(self) -> None:
        """Simulate: collection contains only tenant A vectors, tenant B gets empty."""
        # Tenant A repo: collection returns one hit
        repo_a, col_a = _make_chroma_repo(_TENANT_A)
        col_a.query.return_value = {
            "ids": [[str(_CHUNK_ID)]],
            "distances": [[0.1]],
            "metadatas": [[{"tenant_id": str(_TENANT_A)}]],
            "documents": [["chunk text"]],
        }
        results_a = repo_a.query([0.0, 1.0])
        assert len(results_a) == 1
        assert results_a[0]["id"] == str(_CHUNK_ID)

        # Tenant B repo: collection correctly returns nothing (isolation enforced at DB level)
        repo_b, col_b = _make_chroma_repo(_TENANT_B)
        col_b.query.return_value = {
            "ids": [[]],
            "distances": [[]],
            "metadatas": [[]],
            "documents": [[]],
        }
        results_b = repo_b.query([0.0, 1.0])
        assert results_b == []

        # Confirm the WHERE clauses differ
        where_a = col_a.query.call_args[1]["where"]
        where_b = col_b.query.call_args[1]["where"]
        assert where_a["tenant_id"] != where_b["tenant_id"]

    def test_query_merges_extra_where_with_tenant_filter(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        extra = {"sensitivity": "public"}
        repo.query([0.1], where=extra)

        _, kwargs = col.query.call_args
        where = kwargs["where"]
        # Should be a $and filter combining tenant + extra
        assert "$and" in where, f"Expected $and compound filter, got: {where}"
        filters = where["$and"]
        tenant_filters = [f for f in filters if f.get("tenant_id") == str(_TENANT_A)]
        assert tenant_filters, "Tenant filter missing from $and clause"

    def test_query_returns_structured_results(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        col.query.return_value = {
            "ids": [[str(_CHUNK_ID)]],
            "distances": [[0.42]],
            "metadatas": [[{"tenant_id": str(_TENANT_A), "chunk_index": 0}]],
            "documents": [["hello world"]],
        }
        results = repo.query([0.1, 0.2])

        assert len(results) == 1
        r = results[0]
        assert r["id"] == str(_CHUNK_ID)
        assert r["distance"] == pytest.approx(0.42)
        assert r["document"] == "hello world"
        assert r["metadata"]["tenant_id"] == str(_TENANT_A)

    # ------------------------------------------------------------------
    # upsert()
    # ------------------------------------------------------------------

    def test_upsert_writes_tenant_id_into_metadata(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        repo.upsert(
            chunk_id=_CHUNK_ID,
            embedding=[0.1, 0.2],
            document="some text",
            metadata={"chunk_index": 0},
        )

        _, kwargs = col.upsert.call_args
        stored_meta = kwargs["metadatas"][0]
        assert stored_meta["tenant_id"] == str(_TENANT_A), (
            "upsert() must write tenant_id into metadata so the isolation "
            f"filter is always present. Got: {stored_meta}"
        )

    def test_upsert_overwrites_caller_tenant_id(self) -> None:
        """Caller cannot supply a fake tenant_id in metadata — repo overrides it."""
        repo, col = _make_chroma_repo(_TENANT_A)
        repo.upsert(
            chunk_id=_CHUNK_ID,
            embedding=[0.1, 0.2],
            document="text",
            metadata={"tenant_id": str(_TENANT_B)},  # attacker-controlled value
        )

        _, kwargs = col.upsert.call_args
        stored_meta = kwargs["metadatas"][0]
        assert stored_meta["tenant_id"] == str(
            _TENANT_A
        ), "upsert() must enforce ctx.tenant_id even when caller passes a different value"

    # ------------------------------------------------------------------
    # delete()
    # ------------------------------------------------------------------

    def test_delete_includes_tenant_where(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        repo.delete(_CHUNK_ID)

        _, kwargs = col.delete.call_args
        assert kwargs["where"]["tenant_id"] == str(_TENANT_A)

    def test_delete_cross_tenant_uses_different_where(self) -> None:
        repo_a, col_a = _make_chroma_repo(_TENANT_A)
        repo_b, col_b = _make_chroma_repo(_TENANT_B)

        repo_a.delete(_CHUNK_ID)
        repo_b.delete(_CHUNK_ID)

        where_a = col_a.delete.call_args[1]["where"]
        where_b = col_b.delete.call_args[1]["where"]
        assert where_a != where_b

    # ------------------------------------------------------------------
    # get_all_ids()
    # ------------------------------------------------------------------

    def test_get_all_ids_includes_tenant_where(self) -> None:
        repo, col = _make_chroma_repo(_TENANT_A)
        col.get.return_value = {"ids": [str(_CHUNK_ID)]}

        ids = repo.get_all_ids()

        _, kwargs = col.get.call_args
        assert kwargs["where"]["tenant_id"] == str(_TENANT_A)
        assert str(_CHUNK_ID) in ids

    def test_get_all_ids_cross_tenant_isolation(self) -> None:
        repo_a, col_a = _make_chroma_repo(_TENANT_A)
        repo_b, col_b = _make_chroma_repo(_TENANT_B)

        col_a.get.return_value = {"ids": [str(_CHUNK_ID)]}
        col_b.get.return_value = {"ids": []}  # Tenant B has no chunks

        ids_a = repo_a.get_all_ids()
        ids_b = repo_b.get_all_ids()

        assert str(_CHUNK_ID) in ids_a
        assert ids_b == []

        where_a = col_a.get.call_args[1]["where"]
        where_b = col_b.get.call_args[1]["where"]
        assert where_a["tenant_id"] != where_b["tenant_id"]
