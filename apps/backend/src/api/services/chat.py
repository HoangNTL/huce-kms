from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from api.core.exceptions import BadRequestException, EntityNotFoundException
from api.models.chat import ChatConversation, ChatMessage
from api.repositories.chat import ChatConversationRepository, ChatMessageRepository
from api.schemas.rag import ChatHistoryMessage

logger = logging.getLogger("huce_kms.services.chat")

DEFAULT_CONVERSATION_TITLE = "Đoạn chat mới"

_TITLE_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:"
    r"xin\s+chào"
    r"|chào\s+(?:bạn|ad|bot)"
    r"|(?:ad|bạn)\s+ơi"
    r"|cho\s+(?:tôi|em|mình)\s+hỏi"
    r"|cho\s+hỏi"
    r"|(?:tôi|em|mình)\s+muốn\s+hỏi"
    r"|xin\s+hỏi"
    r"|hỏi\s+về"
    r"|về"
    r")\b"
    r"(?:[,:!?-]+\s*|\s+|$)"
    r")+",
    re.IGNORECASE,
)
_TITLE_SUFFIX_RE = re.compile(
    r"\s*(?:được\s+quy\s+định\s+(?:như\s+)?thế\s+nào|"
    r"gồm\s+(?:những|các)\s+(?:điều\s+kiện|bước|yêu\s+cầu|gì)\s*(?:gì|nào)?|"
    r"có\s+(?:những\s+)?(?:điều\s+kiện|yêu\s+cầu)\s+(?:gì|nào)|"
    r"diễn\s+ra\s+khi\s+nào|như\s+thế\s+nào|thế\s+nào|là\s+gì|là\s+bao\s+nhiêu|"
    r"bao\s+nhiêu|ở\s+đâu|khi\s+nào|vậy\s*(?:ạ|ad)?|ạ|nhỉ|nhé)\s*[?.!…]*$",
    re.IGNORECASE,
)


class ChatService:
    """Business logic for managing persistent user chat conversations, messages, and feedback."""

    def __init__(
        self,
        conversation_repo: ChatConversationRepository,
        message_repo: ChatMessageRepository,
    ):
        self.conversation_repo = conversation_repo
        self.message_repo = message_repo

    @staticmethod
    def build_title_from_query(query: str, max_len: int = 56) -> str:
        """Build a clean, concise title from the first question without mid-word truncation."""
        clean = " ".join((query or "").strip().split())
        if not clean:
            return DEFAULT_CONVERSATION_TITLE

        # Strip conversational prefixes/question suffixes while keeping core topic intact
        stripped = _TITLE_PREFIX_RE.sub("", clean).strip(" ,:-?")
        stripped = _TITLE_SUFFIX_RE.sub("", stripped).strip(" ,:-?.!")
        candidate = stripped if len(stripped) >= 8 else clean.rstrip("?.! ")

        if candidate:
            candidate = candidate[0].upper() + candidate[1:]

        if len(candidate) <= max_len:
            return candidate

        cut = candidate[:max_len].rsplit(" ", 1)[0].rstrip(" ,:-")
        return f"{cut or candidate[:max_len]}…"

    async def list_conversations(
        self,
        user_id: UUID,
        limit: int = 20,
    ) -> list[ChatConversation]:
        items = await self.conversation_repo.list_by_user(user_id=user_id, limit=limit)
        return list(items)

    async def get_conversation(
        self,
        conversation_id: UUID,
        user_id: UUID,
    ) -> ChatConversation:
        conv = await self.conversation_repo.get_by_id_for_user(conversation_id, user_id)
        if not conv:
            raise EntityNotFoundException(entity_name="ChatConversation", entity_id=conversation_id)
        return conv

    async def create_conversation(
        self,
        user_id: UUID,
        title: str | None = None,
    ) -> ChatConversation:
        resolved_title = (title or "").strip()[:200] or DEFAULT_CONVERSATION_TITLE
        conv = ChatConversation(user_id=user_id, title=resolved_title)
        return await self.conversation_repo.create(conv)

    async def delete_conversation(
        self,
        conversation_id: UUID,
        user_id: UUID,
    ) -> None:
        conv = await self.conversation_repo.get_by_id_for_user(
            conversation_id, user_id, load_messages=False
        )
        if not conv:
            raise EntityNotFoundException(entity_name="ChatConversation", entity_id=conversation_id)
        await self.conversation_repo.delete(conv)

    async def submit_feedback(
        self,
        message_id: UUID,
        user_id: UUID,
        feedback: str | None,
    ) -> ChatMessage:
        msg = await self.message_repo.get_by_id_with_conversation(message_id)
        if not msg or not msg.conversation or msg.conversation.user_id != user_id:
            raise EntityNotFoundException(entity_name="ChatMessage", entity_id=message_id)
        if msg.role != "assistant":
            raise BadRequestException(message="Chỉ có thể đánh giá câu trả lời của trợ lý AI.")
        msg.feedback = feedback
        return await self.message_repo.update(msg)

    async def get_recent_history(
        self,
        conversation_id: UUID,
        user_id: UUID,
        limit: int = 6,
    ) -> list[ChatHistoryMessage]:
        conv = await self.conversation_repo.get_by_id_for_user(conversation_id, user_id)
        if not conv:
            return []
        recent = await self.message_repo.list_recent_by_conversation(conversation_id, limit=limit)
        return [
            ChatHistoryMessage(
                role="user" if m.role == "user" else "assistant",
                content=m.content[:2000],
            )
            for m in recent
            if m.content and m.content.strip()
        ]

    async def append_turn(
        self,
        *,
        conversation_id: UUID,
        user_id: UUID,
        user_content: str,
        assistant_content: str,
        citations: list[dict[str, Any]] | None = None,
        provider: str | None = None,
        model: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> tuple[ChatConversation, ChatMessage, ChatMessage]:
        """Persist a user+assistant turn into an owned conversation and auto-title on first turn."""
        conv = await self.get_conversation(conversation_id, user_id)

        # Guarantee assistant_msg.created_at > user_msg.created_at even within a single DB transaction
        user_ts = datetime.now(timezone.utc)
        assistant_ts = user_ts + timedelta(microseconds=1)

        try:
            user_msg = await self.message_repo.create(
                ChatMessage(
                    conversation_id=conv.id,
                    role="user",
                    content=user_content,
                    created_at=user_ts,
                    updated_at=user_ts,
                )
            )
            assistant_msg = await self.message_repo.create(
                ChatMessage(
                    conversation_id=conv.id,
                    role="assistant",
                    content=assistant_content,
                    citations=citations or [],
                    provider=provider,
                    model=model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    created_at=assistant_ts,
                    updated_at=assistant_ts,
                )
            )

            if conv.title == DEFAULT_CONVERSATION_TITLE:
                conv.title = self.build_title_from_query(user_content)
            await self.conversation_repo.touch(conv)
        except IntegrityError as exc:
            logger.warning(
                "Conversation %s was deleted concurrently while persisting chat turn",
                conversation_id,
                exc_info=True,
            )
            raise EntityNotFoundException(
                entity_name="ChatConversation",
                entity_id=conversation_id,
            ) from exc
        return conv, user_msg, assistant_msg
