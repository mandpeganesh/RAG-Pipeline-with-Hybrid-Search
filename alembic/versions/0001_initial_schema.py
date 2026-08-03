"""Initial schema baseline.

Revision: 0001
Creates: tenants, sources, documents, chunks (metadata only — no embedding column),
         jobs, audit_log, tenant_budgets, query_embedding_cache, dedup_decisions.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # tenants
    # ------------------------------------------------------------------
    op.create_table(
        "tenants",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )

    # ------------------------------------------------------------------
    # sources — one ingest source per tenant (a SharePoint library, S3
    # prefix, Git repo, etc.)
    # ------------------------------------------------------------------
    op.create_table(
        "sources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("connector_type", sa.Text(), nullable=False),
        sa.Column("connector_config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "chunking_strategy",
            sa.Text(),
            nullable=False,
            server_default="recursive_by_headers",
        ),
        sa.Column("dedup_threshold", sa.Float(), nullable=False, server_default="0.95"),
        sa.Column(
            "embedding_model",
            sa.Text(),
            nullable=False,
            server_default="text-embedding-3-small",
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sources_tenant_id", "sources", ["tenant_id"])

    # ------------------------------------------------------------------
    # documents — one row per ingested file / page
    # ------------------------------------------------------------------
    op.create_table(
        "documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("raw_object_key", sa.Text(), nullable=True),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_documents_tenant_id", "documents", ["tenant_id"])
    op.create_index("ix_documents_source_id", "documents", ["source_id"])
    op.create_index("ix_documents_content_hash", "documents", ["content_hash"])

    # ------------------------------------------------------------------
    # chunks — metadata only; the embedding vector lives in ChromaDB.
    # ------------------------------------------------------------------
    op.create_table(
        "chunks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("doc_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section_heading", sa.Text(), nullable=True),
        sa.Column("chunking_strategy", sa.Text(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        # "public" | "internal" | "restricted"
        sa.Column("sensitivity", sa.Text(), nullable=False, server_default="internal"),
        sa.Column("tombstoned", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("content_hash", sa.Text(), nullable=False),
        # Near-duplicate linkage — null when the chunk is NOT a duplicate.
        sa.Column("duplicate_of", sa.UUID(), nullable=True),
        sa.Column("dedup_score", sa.Float(), nullable=True),
        # Populated once the chunk has been successfully written to both stores.
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["doc_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        # Self-referential FK — duplicate_of points to another chunk in the same tenant.
        sa.ForeignKeyConstraint(["duplicate_of"], ["chunks.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chunks_tenant_id", "chunks", ["tenant_id"])
    op.create_index("ix_chunks_doc_id", "chunks", ["doc_id"])
    op.create_index("ix_chunks_duplicate_of", "chunks", ["duplicate_of"])
    op.create_index(
        "ix_chunks_tenant_tombstoned", "chunks", ["tenant_id", "tombstoned"]
    )

    # ------------------------------------------------------------------
    # jobs — tracks async ingestion work items
    # ------------------------------------------------------------------
    op.create_table(
        "jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=True),
        sa.Column("celery_task_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        # "queued" | "running" | "succeeded" | "failed" | "partial"
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("documents_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunks_indexed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_id"], ["sources.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_jobs_tenant_id", "jobs", ["tenant_id"])
    op.create_index("ix_jobs_idempotency_key", "jobs", ["idempotency_key"], unique=True)

    # ------------------------------------------------------------------
    # audit_log — immutable append-only log; question text is NEVER stored.
    # ------------------------------------------------------------------
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=True),
        # "query" | "ingest" | "delete" | "admin"
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("question_hash", sa.Text(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("trace_id", sa.Text(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_log_tenant_id", "audit_log", ["tenant_id"])
    op.create_index("ix_audit_log_created_at", "audit_log", ["created_at"])

    # ------------------------------------------------------------------
    # tenant_budgets — monthly token consumption tracking
    # ------------------------------------------------------------------
    op.create_table(
        "tenant_budgets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("year_month", sa.Text(), nullable=False),  # "2026-08"
        sa.Column("tokens_used", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "budget_limit", sa.BigInteger(), nullable=False, server_default="5000000"
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "year_month", name="uq_tenant_budgets_month"),
    )
    op.create_index("ix_tenant_budgets_tenant_id", "tenant_budgets", ["tenant_id"])

    # ------------------------------------------------------------------
    # query_embedding_cache — 1h TTL cache keyed by sha256 of query text
    # ------------------------------------------------------------------
    op.create_table(
        "query_embedding_cache",
        sa.Column("text_hash", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        # Embedding stored as a JSON array of floats.
        sa.Column("embedding", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("text_hash", "model"),
    )
    op.create_index(
        "ix_query_embedding_cache_expires_at",
        "query_embedding_cache",
        ["expires_at"],
    )

    # ------------------------------------------------------------------
    # dedup_decisions — every near-dup check result (positive or negative)
    # ------------------------------------------------------------------
    op.create_table(
        "dedup_decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("candidate_chunk_id", sa.UUID(), nullable=False),
        sa.Column("nearest_chunk_id", sa.UUID(), nullable=True),
        sa.Column("cosine_score", sa.Float(), nullable=True),
        sa.Column("threshold_used", sa.Float(), nullable=False),
        sa.Column("is_duplicate", sa.Boolean(), nullable=False),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_dedup_decisions_tenant_id", "dedup_decisions", ["tenant_id"]
    )
    op.create_index(
        "ix_dedup_decisions_candidate_chunk_id",
        "dedup_decisions",
        ["candidate_chunk_id"],
    )


def downgrade() -> None:
    op.drop_table("dedup_decisions")
    op.drop_table("query_embedding_cache")
    op.drop_table("tenant_budgets")
    op.drop_table("audit_log")
    op.drop_table("jobs")
    op.drop_table("chunks")
    op.drop_table("documents")
    op.drop_table("sources")
    op.drop_table("tenants")
