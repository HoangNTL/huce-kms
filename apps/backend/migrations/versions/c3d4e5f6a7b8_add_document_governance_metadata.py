"""add_document_governance_metadata

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-30 14:38:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "documents" not in insp.get_table_names():
        return

    existing_cols = {col["name"] for col in insp.get_columns("documents")}
    existing_indexes = {idx["name"] for idx in insp.get_indexes("documents")}

    if "is_deprecated" not in existing_cols:
        op.add_column(
            "documents",
            sa.Column(
                "is_deprecated",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
        )

    if "doc_number" not in existing_cols:
        op.add_column(
            "documents",
            sa.Column("doc_number", sa.String(length=100), nullable=True),
        )

    if "issued_date" not in existing_cols:
        op.add_column(
            "documents",
            sa.Column("issued_date", sa.String(length=32), nullable=True),
        )

    idx_dep = op.f("ix_documents_is_deprecated")
    if idx_dep not in existing_indexes:
        op.create_index(idx_dep, "documents", ["is_deprecated"], unique=False)

    idx_doc_num = op.f("ix_documents_doc_number")
    if idx_doc_num not in existing_indexes:
        op.create_index(idx_doc_num, "documents", ["doc_number"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "documents" not in insp.get_table_names():
        return

    existing_cols = {col["name"] for col in insp.get_columns("documents")}
    existing_indexes = {idx["name"] for idx in insp.get_indexes("documents")}

    for idx_name in (op.f("ix_documents_doc_number"), op.f("ix_documents_is_deprecated")):
        if idx_name in existing_indexes:
            op.drop_index(idx_name, table_name="documents")

    for col_name in ("issued_date", "doc_number", "is_deprecated"):
        if col_name in existing_cols:
            op.drop_column("documents", col_name)
