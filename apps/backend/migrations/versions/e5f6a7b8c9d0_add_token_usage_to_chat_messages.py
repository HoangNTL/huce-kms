"""add_token_usage_to_chat_messages

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-02 11:14:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5f6a7b8c9d0"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add nullable LLM provider, model, prompt_tokens, and completion_tokens columns to chat_messages."""
    op.add_column("chat_messages", sa.Column("provider", sa.String(length=50), nullable=True))
    op.add_column("chat_messages", sa.Column("model", sa.String(length=100), nullable=True))
    op.add_column("chat_messages", sa.Column("prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("chat_messages", sa.Column("completion_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Remove token usage and provider/model columns from chat_messages."""
    op.drop_column("chat_messages", "completion_tokens")
    op.drop_column("chat_messages", "prompt_tokens")
    op.drop_column("chat_messages", "model")
    op.drop_column("chat_messages", "provider")
