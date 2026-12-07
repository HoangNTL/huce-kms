"""add document versioning and partial file_hash unique index

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-04 16:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7b8c9d0e1f2"
down_revision: str | Sequence[str] | None = "f6a7b8c9d0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("parent_document_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_documents_parent_document_id",
        "documents",
        "documents",
        ["parent_document_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_documents_parent_document_id",
        "documents",
        ["parent_document_id"],
        unique=False,
    )

    # Convert global unique index on file_hash to partial unique index for active (non-deleted) rows
    op.drop_index("ix_documents_file_hash", table_name="documents")
    op.create_index(
        "ix_documents_file_hash",
        "documents",
        ["file_hash"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_documents_file_hash", table_name="documents")
    op.create_index(
        "ix_documents_file_hash",
        "documents",
        ["file_hash"],
        unique=True,
    )

    op.drop_index("ix_documents_parent_document_id", table_name="documents")
    op.drop_constraint("fk_documents_parent_document_id", "documents", type_="foreignkey")
    op.drop_column("documents", "parent_document_id")
    op.drop_column("documents", "version")
