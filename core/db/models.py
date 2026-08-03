"""SQLAlchemy ORM models for the RAG pipeline.

All tables mirror the Alembic migrations (0001_initial_schema + 0002_chunk_metadata_gin_idx)
exactly.  No embedding column is present — vectors live in ChromaDB.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from core.db.base import Base

# ---------------------------------------------------------------------------
# Tenant
# ---------------------------------------------------------------------------


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    sources: Mapped[list[Source]] = relationship(
        "Source", back_populates="tenant", passive_deletes=True
    )
    documents: Mapped[list[Document]] = relationship(
        "Document", back_populates="tenant", passive_deletes=True
    )
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk", back_populates="tenant", passive_deletes=True
    )
    jobs: Mapped[list[Job]] = relationship("Job", back_populates="tenant", passive_deletes=True)
    audit_logs: Mapped[list[AuditLog]] = relationship(
        "AuditLog", back_populates="tenant", passive_deletes=True
    )
    budgets: Mapped[list[TenantBudget]] = relationship(
        "TenantBudget", back_populates="tenant", passive_deletes=True
    )
    dedup_decisions: Mapped[list[DedupDecision]] = relationship(
        "DedupDecision", back_populates="tenant", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"<Tenant id={self.id} slug={self.slug!r}>"


# ---------------------------------------------------------------------------
# Source
# ---------------------------------------------------------------------------


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    connector_type: Mapped[str] = mapped_column(Text, nullable=False)
    connector_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, server_default="{}"
    )
    chunking_strategy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="recursive_by_headers"
    )
    dedup_threshold: Mapped[float] = mapped_column(Float, nullable=False, server_default="0.95")
    embedding_model: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="text-embedding-3-small"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="sources")
    documents: Mapped[list[Document]] = relationship(
        "Document", back_populates="source", passive_deletes=True
    )
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk", back_populates="source", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"<Source id={self.id} name={self.name!r} connector={self.connector_type!r}>"


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    mime_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    raw_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="documents")
    source: Mapped[Source] = relationship("Source", back_populates="documents")
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk", back_populates="document", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"<Document id={self.id} title={self.title!r}>"


# ---------------------------------------------------------------------------
# Chunk  (metadata only — no embedding column; vectors live in ChromaDB)
# ---------------------------------------------------------------------------


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        # Composite index used by retrieval filters (per-tenant non-tombstoned queries).
        Index("ix_chunks_tenant_tombstoned", "tenant_id", "tombstoned"),
        # GIN index for efficient JSONB containment / existence queries on chunk metadata.
        Index("ix_chunks_metadata_gin", "metadata", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    chunking_strategy: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # "public" | "internal" | "restricted"
    sensitivity: Mapped[str] = mapped_column(Text, nullable=False, server_default="internal")
    tombstoned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # Near-duplicate linkage — null when this chunk is NOT a duplicate.
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chunks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    dedup_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Arbitrary connector-specific metadata (page numbers, section paths, …).
    # Python name avoids clashing with DeclarativeBase.metadata; DB column is "metadata".
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB(astext_type=Text()), nullable=False, server_default="{}"
    )
    # Populated once the chunk has been written to both ChromaDB and BM25.
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="chunks")
    document: Mapped[Document] = relationship("Document", back_populates="chunks")
    source: Mapped[Source] = relationship("Source", back_populates="chunks")
    # Self-referential: the chunk this one is a near-duplicate of.
    original: Mapped[Chunk | None] = relationship(
        "Chunk", remote_side="Chunk.id", foreign_keys=[duplicate_of]
    )

    def __repr__(self) -> str:
        return f"<Chunk id={self.id} doc_id={self.doc_id} index={self.chunk_index}>"


# ---------------------------------------------------------------------------
# Job
# ---------------------------------------------------------------------------


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        # Unique index (not constraint) to match the migration DDL.
        Index("ix_jobs_idempotency_key", "idempotency_key", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    celery_task_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "queued" | "running" | "succeeded" | "failed" | "partial"
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    documents_processed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    chunks_indexed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    errors: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="jobs")

    def __repr__(self) -> str:
        return f"<Job id={self.id} status={self.status!r}>"


# ---------------------------------------------------------------------------
# AuditLog  (append-only; question text is NEVER stored — only its hash)
# ---------------------------------------------------------------------------


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "query" | "ingest" | "delete" | "admin"
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    question_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Renamed to avoid clashing with DeclarativeBase.metadata; column stays "metadata".
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="audit_logs")

    def __repr__(self) -> str:
        return f"<AuditLog id={self.id} event={self.event_type!r} tenant={self.tenant_id}>"


# ---------------------------------------------------------------------------
# TenantBudget  (monthly token usage + cap)
# ---------------------------------------------------------------------------


class TenantBudget(Base):
    __tablename__ = "tenant_budgets"
    __table_args__ = (UniqueConstraint("tenant_id", "year_month", name="uq_tenant_budgets_month"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    year_month: Mapped[str] = mapped_column(Text, nullable=False)  # "2026-08"
    tokens_used: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    budget_limit: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="5000000")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="budgets")

    def __repr__(self) -> str:
        return f"<TenantBudget tenant={self.tenant_id} month={self.year_month!r} used={self.tokens_used}>"


# ---------------------------------------------------------------------------
# QueryEmbeddingCache  (TTL cache for query embeddings — 1h default)
# ---------------------------------------------------------------------------


class QueryEmbeddingCache(Base):
    __tablename__ = "query_embedding_cache"

    text_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    # Stored as a JSON array of floats.
    embedding: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )

    def __repr__(self) -> str:
        return f"<QueryEmbeddingCache hash={self.text_hash[:8]}… model={self.model!r}>"


# ---------------------------------------------------------------------------
# DedupDecision  (every near-dup check result, positive or negative)
# ---------------------------------------------------------------------------


class DedupDecision(Base):
    __tablename__ = "dedup_decisions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    nearest_chunk_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    cosine_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_used: Mapped[float] = mapped_column(Float, nullable=False)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="dedup_decisions")

    def __repr__(self) -> str:
        return f"<DedupDecision id={self.id} is_duplicate={self.is_duplicate} score={self.cosine_score}>"
