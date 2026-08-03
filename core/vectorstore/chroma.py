"""ChromaRepository — tenant-scoped wrapper around the ChromaDB HTTP client.

Every method auto-injects ``where={"tenant_id": str(ctx.tenant_id)}`` so
that a tenant can never accidentally read another tenant's vectors.

The collection name is fixed to ``"rag_chunks"`` — a single collection
holds all tenants' embeddings, discriminated by the ``tenant_id`` metadata
field.  This avoids the per-tenant collection explosion at scale while
keeping ChromaDB''s metadata filtering for isolation.

Direct use of the raw ``chromadb`` client outside this module is forbidden
by the lint contract in task 2.4.
"""

from __future__ import annotations

import uuid
from typing import Any

import chromadb
import chromadb.api
from chromadb.api.types import IncludeEnum

from core.context import RequestContext

# Type aliases for ChromaDB result structures.
_WhereFilter = dict[str, Any]
# Chromadb embeddings are Sequence[float]; we accept a plain list[float]
# for a single embedding and wrap it before calling the library.
_EmbeddingList = list[float]

COLLECTION_NAME = "rag_chunks"

# IncludeEnum values used in every query — defined once for reuse.
_QUERY_INCLUDES: list[IncludeEnum] = [
    IncludeEnum.metadatas,
    IncludeEnum.documents,
    IncludeEnum.distances,
]


class ChromaRepository:
    """Tenant-scoped facade over a ChromaDB ``Collection``.

    Args:
        client: An already-configured ``chromadb.api.ClientAPI`` instance
                (returned by ``chromadb.HttpClient(...)``).
        ctx:    The request context; ``ctx.tenant_id`` is injected into
                every query''s ``where`` filter automatically.
    """

    def __init__(self, client: chromadb.api.ClientAPI, ctx: RequestContext) -> None:
        self._ctx = ctx
        self._collection: chromadb.Collection = client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _tenant_where(self, extra: _WhereFilter | None = None) -> _WhereFilter:
        """Build a ChromaDB ``where`` dict that scopes to the context tenant.

        If *extra* is provided, the two filters are combined with ``$and``.
        """
        tenant_filter: _WhereFilter = {"tenant_id": str(self._ctx.tenant_id)}
        if not extra:
            return tenant_filter
        return {"$and": [tenant_filter, extra]}

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def upsert(
        self,
        chunk_id: uuid.UUID,
        embedding: _EmbeddingList,
        document: str,
        metadata: dict[str, Any],
    ) -> None:
        """Upsert a single chunk into the collection.

        ``tenant_id`` is always written into *metadata* regardless of what
        the caller passes, ensuring the isolation filter is always present.
        """
        safe_meta = {**metadata, "tenant_id": str(self._ctx.tenant_id)}
        self._collection.upsert(
            ids=[str(chunk_id)],
            embeddings=[embedding],  # type: ignore
            documents=[document],
            metadatas=[safe_meta],
        )

    def delete(self, chunk_id: uuid.UUID) -> None:
        """Delete a chunk by ID, scoped to the context tenant."""
        self._collection.delete(
            ids=[str(chunk_id)],
            where=self._tenant_where(),
        )

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def query(
        self,
        query_embedding: _EmbeddingList,
        top_k: int = 50,
        where: _WhereFilter | None = None,
    ) -> list[dict[str, Any]]:
        """Query the collection for the *top_k* nearest neighbours.

        Args:
            query_embedding: The query vector.
            top_k:           Maximum number of results to return.
            where:           Optional additional ChromaDB metadata filter.
                             The tenant isolation filter is always merged in.

        Returns:
            List of dicts, each with keys ``id``, ``distance``, ``metadata``,
            and ``document``.
        """
        results = self._collection.query(
            query_embeddings=[query_embedding],  # type: ignore
            n_results=top_k,
            where=self._tenant_where(where),
            include=_QUERY_INCLUDES,
        )

        ids: list[str] = (results.get("ids") or [[]])[0]
        distances: list[float] = (results.get("distances") or [[]])[0]
        raw_metas: list[Any] = (results.get("metadatas") or [[]])[0]
        documents: list[str] = (results.get("documents") or [[]])[0]

        return [
            {
                "id": chunk_id,
                "distance": dist,
                "metadata": meta,
                "document": doc,
            }
            for chunk_id, dist, meta, doc in zip(ids, distances, raw_metas, documents, strict=False)
        ]

    def get_all_ids(self) -> list[str]:
        """Return all chunk IDs owned by the context tenant.

        Used by the ``IndexReconciler`` (task 5.4) to detect drift between
        ChromaDB and the BM25 snapshot.
        """
        results = self._collection.get(
            where=self._tenant_where(),
            include=[],
        )
        return list(results.get("ids") or [])
