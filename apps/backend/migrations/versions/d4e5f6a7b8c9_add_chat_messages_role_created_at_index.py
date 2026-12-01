"""add_chat_messages_role_created_at_index

Revision ID: d4e5f6a7b8c9
Revises: 0c4ea8f0cd1c
Create Date: 2026-12-01 17:01:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: str | Sequence[str] | None = "0c4ea8f0cd1c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add composite index on chat_messages (role, created_at) for dashboard range aggregations."""
    op.create_index(
        "ix_chat_messages_role_created_at",
        "chat_messages",
        ["role", "created_at"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    """Drop composite index on chat_messages (role, created_at)."""
    op.drop_index(
        "ix_chat_messages_role_created_at",
        table_name="chat_messages",
        if_exists=True,
    )
