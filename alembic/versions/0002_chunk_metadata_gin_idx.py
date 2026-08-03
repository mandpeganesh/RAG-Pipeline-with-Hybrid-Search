"""Add chunks.metadata JSONB column + GIN index.

Revision: 0002
Adds:
  - ``chunks.metadata`` JSONB column (nullable=False, default ``{}``) for
    arbitrary connector-specific attributes (page numbers, section paths, etc.)
    that need to be stored alongside but outside the fixed scalar columns.
  - ``ix_chunks_metadata_gin`` — GIN index on ``chunks.metadata`` enabling
    efficient PostgreSQL ``@>`` containment queries (e.g.,
    ``WHERE metadata @> '{"page": 5}'``).

Note: ``ix_chunks_duplicate_of`` (btree on ``chunks.duplicate_of``) was
already created in migration 0001 and is intentionally NOT re-created here.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers
revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 1. Add the metadata column with a safe default so existing rows are
    #    backfilled to an empty JSON object rather than requiring a NOT NULL
    #    violation workaround.
    op.add_column(
        "chunks",
        sa.Column(
            "metadata",
            JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )

    # 2. GIN index for fast containment / existence queries on JSONB.
    #    Uses the default ``jsonb_ops`` operator class which supports
    #    ``@>``, ``?``, ``?|``, and ``?&`` operators.
    op.create_index(
        "ix_chunks_metadata_gin",
        "chunks",
        ["metadata"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_metadata_gin", table_name="chunks")
    op.drop_column("chunks", "metadata")
