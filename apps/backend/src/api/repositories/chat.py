from collections.abc import Sequence
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.models.chat import ChatConversation, ChatMessage
from api.repositories.base import BaseRepository


class ChatConversationRepository(BaseRepository[ChatConversation]):
    """Data access layer for ChatConversation entities."""

    def __init__(self, session: AsyncSession):
        super().__init__(ChatConversation, session)

    async def list_by_user(
        self,
        user_id: UUID,
        limit: int = 20,
    ) -> Sequence[ChatConversation]:
        stmt = (
            select(ChatConversation)
            .where(ChatConversation.user_id == user_id)
            .order_by(ChatConversation.updated_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_by_id_for_user(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        load_messages: bool = True,
    ) -> ChatConversation | None:
        stmt = select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == user_id,
        )
        if load_messages:
            stmt = stmt.options(selectinload(ChatConversation.messages))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def touch(self, conversation: ChatConversation) -> ChatConversation:
        conversation.updated_at = datetime.now(timezone.utc)
        self.session.add(conversation)
        await self.session.flush()
        return conversation


class ChatMessageRepository(BaseRepository[ChatMessage]):
    """Data access layer for ChatMessage entities."""

    def __init__(self, session: AsyncSession):
        super().__init__(ChatMessage, session)

    async def get_by_id_with_conversation(self, message_id: UUID) -> ChatMessage | None:
        stmt = (
            select(ChatMessage)
            .options(selectinload(ChatMessage.conversation))
            .where(ChatMessage.id == message_id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_recent_by_conversation(
        self,
        conversation_id: UUID,
        limit: int = 6,
    ) -> list[ChatMessage]:
        stmt = (
            select(ChatMessage)
            .where(ChatMessage.conversation_id == conversation_id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        rows = list(result.scalars().all())
        rows.reverse()
        return rows
