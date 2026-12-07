"""add managed crawl sources and scheduled session linkage

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-12-05 17:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3f4a5b6c7d8"
down_revision: str | Sequence[str] | None = "d2e3f4a5b6c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crawl_sources",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=False),
        sa.Column("normalized_url", sa.String(length=1000), nullable=False),
        sa.Column("crawl_depth", sa.Integer(), server_default="1", nullable=False),
        sa.Column("schedule_cron", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("last_crawled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_session_id", sa.String(length=50), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_sources")),
        sa.UniqueConstraint("normalized_url", name=op.f("uq_crawl_sources_normalized_url")),
    )
    op.create_index("ix_crawl_sources_is_active", "crawl_sources", ["is_active"])
    op.create_index(
        "ix_crawl_sources_active_next_run",
        "crawl_sources",
        ["is_active", "next_run_at"],
    )
    op.add_column("crawl_sessions", sa.Column("crawl_source_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_crawl_sessions_crawl_source_id",
        "crawl_sessions",
        "crawl_sources",
        ["crawl_source_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_crawl_sessions_crawl_source_id", "crawl_sessions", ["crawl_source_id"])


def downgrade() -> None:
    op.drop_index("ix_crawl_sessions_crawl_source_id", table_name="crawl_sessions")
    op.drop_constraint("fk_crawl_sessions_crawl_source_id", "crawl_sessions", type_="foreignkey")
    op.drop_column("crawl_sessions", "crawl_source_id")
    op.drop_index("ix_crawl_sources_active_next_run", table_name="crawl_sources")
    op.drop_index("ix_crawl_sources_is_active", table_name="crawl_sources")
    op.drop_table("crawl_sources")
