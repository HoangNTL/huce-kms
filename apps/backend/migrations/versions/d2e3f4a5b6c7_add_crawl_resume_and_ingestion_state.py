"""persist crawl request data and background ingestion state

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-12-06 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2e3f4a5b6c7"
down_revision: str | Sequence[str] | None = "c1d2e3f4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crawl_sessions",
        sa.Column("crawl_options", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column("crawl_sessions", sa.Column("resumed_from_id", sa.Uuid(), nullable=True))
    op.add_column(
        "crawl_sessions",
        sa.Column(
            "ingestion_status",
            sa.String(length=20),
            server_default="not_requested",
            nullable=False,
        ),
    )
    op.add_column(
        "crawl_sessions",
        sa.Column("ingestion_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "crawl_sessions",
        sa.Column("ingestion_completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("crawl_sessions", sa.Column("ingestion_error", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_crawl_sessions_resumed_from_id",
        "crawl_sessions",
        "crawl_sessions",
        ["resumed_from_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_crawl_sessions_resumed_from_id", "crawl_sessions", ["resumed_from_id"])
    op.create_index("ix_crawl_sessions_ingestion_status", "crawl_sessions", ["ingestion_status"])


def downgrade() -> None:
    op.drop_index("ix_crawl_sessions_ingestion_status", table_name="crawl_sessions")
    op.drop_index("ix_crawl_sessions_resumed_from_id", table_name="crawl_sessions")
    op.drop_constraint("fk_crawl_sessions_resumed_from_id", "crawl_sessions", type_="foreignkey")
    op.drop_column("crawl_sessions", "ingestion_error")
    op.drop_column("crawl_sessions", "ingestion_completed_at")
    op.drop_column("crawl_sessions", "ingestion_started_at")
    op.drop_column("crawl_sessions", "ingestion_status")
    op.drop_column("crawl_sessions", "resumed_from_id")
    op.drop_column("crawl_sessions", "crawl_options")
