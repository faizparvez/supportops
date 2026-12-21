"""documents, chunks and jobs, with pgvector, forced RLS and the app role's grants.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from supportops.db.types import Vector

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "supportops_app"
TENANT_TABLES = ("documents", "chunks", "jobs")
EMBEDDING_DIMENSION = 384  # bge-small-en-v1.5; a copy, so the migration never changes with code

# Same constant as 0002: NULL and '' both mean "no tenant", so no rows and no inserts (R6).
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def uuid_pk() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), nullable=False)


def created_now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    """Create the extension and tables, then lock them down before granting the app role."""
    # Owner-run on Neon; in CI the superuser has already created it, so this is a no-op (R1).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "documents",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("filename", sa.String(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        # Kept only until the document is indexed or failed, then set to NULL.
        sa.Column("content", sa.LargeBinary(), nullable=True),
        sa.Column("content_sha256", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        created_now("created_at"),
        created_now("updated_at"),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_documents_tenant"),
        # Target of the composite foreign keys on chunks and jobs (R3).
        sa.UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id_id"),
        # No ON DELETE: admins are never deleted. MATCH SIMPLE skips the check for NULL.
        sa.ForeignKeyConstraint(
            ["tenant_id", "uploaded_by"],
            ["users.tenant_id", "users.id"],
            name="fk_documents_uploaded_by",
        ),
        sa.CheckConstraint("source_type IN ('md', 'pdf')", name=op.f("ck_documents_source_type")),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'indexed', 'failed')",
            name=op.f("ck_documents_status"),
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_documents_size_bytes")),
    )
    op.create_index(
        "ix_documents_tenant_created", "documents", ["tenant_id", sa.text("created_at DESC")]
    )

    op.create_table(
        "chunks",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIMENSION), nullable=False),
        sa.Column("embedding_model", sa.String(), nullable=False),
        # Computed by Postgres from the text, for full-text search in M3's hybrid retrieval.
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
        sa.Column(
            "metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        created_now("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_chunks"),
        # Foreign-key checks bypass RLS, so the tenant has to be part of the key itself (R3).
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_chunks_document",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_chunks_document_ordinal"),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_chunks_ordinal")),
    )
    op.create_index("ix_chunks_tenant_document", "chunks", ["tenant_id", "document_id"])
    op.create_index(
        "ix_chunks_embedding_hnsw",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")

    op.create_table(
        "jobs",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(), server_default=sa.text("'ingest_document'"), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("locked_by", sa.String(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        created_now("run_after"),
        sa.Column("last_error", sa.String(), nullable=True),
        created_now("created_at"),
        created_now("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_jobs_document",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("type IN ('ingest_document')", name=op.f("ck_jobs_type")),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'done', 'failed')", name=op.f("ck_jobs_status")
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_attempts")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_jobs_max_attempts")),
    )
    op.create_index("ix_jobs_claim", "jobs", ["tenant_id", "status", "run_after", "created_at"])
    op.create_index("ix_jobs_tenant_document", "jobs", ["tenant_id", "document_id"])
    # At most one queued or processing job per document, whatever the code does.
    op.create_index(
        "uq_jobs_one_active",
        "jobs",
        ["tenant_id", "document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'processing')"),
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Without FORCE, the table owner would skip the policy.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            f" USING (tenant_id = {CURRENT_TENANT})"
            f" WITH CHECK (tenant_id = {CURRENT_TENANT})"
        )

    # No TRUNCATE: it ignores RLS.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TENANT_TABLES)} TO {APP_ROLE}")


def downgrade() -> None:
    """Drop the tables, children first. The vector extension stays (R1)."""
    for table in ("jobs", "chunks", "documents"):
        op.drop_table(table)
