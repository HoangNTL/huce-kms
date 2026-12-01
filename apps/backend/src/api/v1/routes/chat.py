from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from api.core.dependencies import CurrentUserDep, DatabaseDep
from api.repositories.chat import ChatConversationRepository, ChatMessageRepository
from api.schemas.chat import (
    ChatMessageResponse,
    ConversationCreate,
    ConversationDetailResponse,
    ConversationResponse,
    MessageFeedbackRequest,
)
from api.schemas.common import BaseResponse
from api.services.chat import ChatService

router = APIRouter()


def get_chat_service(db: DatabaseDep) -> ChatService:
    return ChatService(
        conversation_repo=ChatConversationRepository(db),
        message_repo=ChatMessageRepository(db),
    )


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]


@router.get(
    "/conversations",
    response_model=BaseResponse[list[ConversationResponse]],
    status_code=status.HTTP_200_OK,
    summary="List recent chat conversations for the authenticated user",
)
async def list_conversations(
    current_user: CurrentUserDep,
    service: ChatServiceDep,
    limit: int = Query(default=20, ge=1, le=50),
):
    conversations = await service.list_conversations(user_id=current_user.id, limit=limit)
    return BaseResponse(
        code="CONVERSATIONS_FETCHED",
        message="Conversations retrieved successfully.",
        data=[ConversationResponse.model_validate(c) for c in conversations],
    )


@router.post(
    "/conversations",
    response_model=BaseResponse[ConversationResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new chat conversation",
)
async def create_conversation(
    payload: ConversationCreate,
    current_user: CurrentUserDep,
    service: ChatServiceDep,
):
    conv = await service.create_conversation(user_id=current_user.id, title=payload.title)
    return BaseResponse(
        code="CONVERSATION_CREATED",
        message="Conversation created successfully.",
        data=ConversationResponse.model_validate(conv),
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=BaseResponse[ConversationDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Get conversation details with full message history",
)
async def get_conversation(
    conversation_id: UUID,
    current_user: CurrentUserDep,
    service: ChatServiceDep,
):
    conv = await service.get_conversation(conversation_id=conversation_id, user_id=current_user.id)
    return BaseResponse(
        code="CONVERSATION_FETCHED",
        message="Conversation retrieved successfully.",
        data=ConversationDetailResponse.model_validate(conv),
    )


@router.delete(
    "/conversations/{conversation_id}",
    response_model=BaseResponse[dict[str, bool]],
    status_code=status.HTTP_200_OK,
    summary="Delete a chat conversation and all its messages",
)
async def delete_conversation(
    conversation_id: UUID,
    current_user: CurrentUserDep,
    service: ChatServiceDep,
):
    await service.delete_conversation(conversation_id=conversation_id, user_id=current_user.id)
    return BaseResponse(
        code="CONVERSATION_DELETED",
        message="Conversation deleted successfully.",
        data={"success": True},
    )


@router.post(
    "/messages/{message_id}/feedback",
    response_model=BaseResponse[ChatMessageResponse],
    status_code=status.HTTP_200_OK,
    summary="Submit or clear like/dislike feedback for an assistant message",
)
async def submit_message_feedback(
    message_id: UUID,
    payload: MessageFeedbackRequest,
    current_user: CurrentUserDep,
    service: ChatServiceDep,
):
    msg = await service.submit_feedback(
        message_id=message_id,
        user_id=current_user.id,
        feedback=payload.feedback,
    )
    return BaseResponse(
        code="FEEDBACK_SAVED",
        message="Feedback saved successfully.",
        data=ChatMessageResponse.model_validate(msg),
    )
