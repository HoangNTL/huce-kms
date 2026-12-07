"""add database-backed crawl queue and enforce one active crawl session

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-05 16:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8c9d0e1f2a3"
down_revision: str | Sequence[str] | None = "a7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "crawl_queue_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("batch_key", sa.String(length=100), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=False),
        sa.Column("normalized_url", sa.String(length=1000), nullable=False),
        sa.Column("url_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("published_at", sa.String(length=100), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("thumbnail_url", sa.String(length=1000), nullable=True),
        sa.Column("status", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_queue_items")),
    )
    op.create_index(
        "uq_crawl_queue_items_url_hash",
        "crawl_queue_items",
        ["url_hash"],
        unique=True,
    )
    op.create_index(
        "ix_crawl_queue_items_status",
        "crawl_queue_items",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_crawl_queue_items_batch_status",
        "crawl_queue_items",
        ["batch_key", "status"],
        unique=False,
    )
    op.create_index(
        "ix_crawl_queue_items_discovered_at",
        "crawl_queue_items",
        ["discovered_at"],
        unique=False,
    )

    op.execute(
        sa.text(
            """
            WITH ranked_active_sessions AS (
                SELECT id, row_number() OVER (
                    ORDER BY started_at DESC NULLS LAST, created_at DESC, id DESC
                ) AS position
                FROM crawl_sessions
                WHERE status IN (0, 1)
            )
            UPDATE crawl_sessions AS sessions
            SET status = 5,
                completed_at = now(),
                error_message = 'Recovered as interrupted while enforcing single active crawl session.'
            FROM ranked_active_sessions AS ranked
            WHERE sessions.id = ranked.id AND ranked.position > 1
            """
        )
    )
    op.create_index(
        "uq_crawl_sessions_single_active",
        "crawl_sessions",
        [sa.text("(1)")],
        unique=True,
        postgresql_where=sa.text("status IN (0, 1)"),
    )


def downgrade() -> None:
    op.drop_index("uq_crawl_sessions_single_active", table_name="crawl_sessions")
    op.drop_table("crawl_queue_items")
