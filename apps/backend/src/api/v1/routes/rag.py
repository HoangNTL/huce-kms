from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from api.core.config import settings
from api.core.dependencies import OptionalCurrentUserDep
from api.core.exceptions import TooManyRequestsException
from api.core.providers import (
    get_embedding_manager,
    get_generation_manager,
    get_vector_store,
)
from api.core.rate_limit import (
    ConcurrencyGuardBackend,
    RateLimiterBackend,
    get_rag_concurrency_guard,
    get_rag_rate_limiter,
    resolve_rate_limit_identity,
)
from api.schemas.common import BaseResponse
from api.schemas.rag import (
    RAGQueryRequest,
    RAGQueryResponse,
    SearchRequest,
    SearchResponse,
)
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.ai.managers.generation_manager import GenerationManager
from api.services.rag.service import RAGService
from api.services.rag.vector_store import QdrantVectorStore

router = APIRouter()


def get_rag_service(
    embedder: Annotated[EmbeddingManager, Depends(get_embedding_manager)],
    generation_manager: Annotated[GenerationManager, Depends(get_generation_manager)],
    vector_store: Annotated[QdrantVectorStore, Depends(get_vector_store)],
) -> RAGService:
    return RAGService(
        embedder=embedder,
        vector_store=vector_store,
        generation_manager=generation_manager,
    )


RAGServiceDep = Annotated[RAGService, Depends(get_rag_service)]
RateLimiterDep = Annotated[RateLimiterBackend, Depends(get_rag_rate_limiter)]
ConcurrencyGuardDep = Annotated[ConcurrencyGuardBackend, Depends(get_rag_concurrency_guard)]


async def _enforce_rag_rate_limit(
    *,
    request: Request,
    current_user: OptionalCurrentUserDep,
    rate_limiter: RateLimiterBackend,
    endpoint: str,
    guest_limit: int,
    user_limit: int,
) -> tuple[str, bool]:
    identity, is_authenticated = resolve_rate_limit_identity(request, current_user)
    limit = user_limit if is_authenticated else guest_limit
    decision = await rate_limiter.check(
        key=f"rag:{endpoint}:{identity}",
        limit=limit,
        window_seconds=settings.RAG_RATE_LIMIT_WINDOW_SECONDS,
    )
    if not decision.allowed:
        raise TooManyRequestsException(
            message="Bạn đã gửi quá nhiều yêu cầu. Vui lòng thử lại sau.",
            retry_after=decision.retry_after_seconds,
            details={"endpoint": endpoint, "limit": decision.limit},
        )
    return identity, is_authenticated


@router.post(
    "/search",
    response_model=BaseResponse[SearchResponse],
    status_code=status.HTTP_200_OK,
    summary="Perform semantic vector search for document chunks",
)
async def search_documents(
    request: Request,
    payload: SearchRequest,
    service: RAGServiceDep,
    rate_limiter: RateLimiterDep,
    current_user: OptionalCurrentUserDep = None,
):
    await _enforce_rag_rate_limit(
        request=request,
        current_user=current_user,
        rate_limiter=rate_limiter,
        endpoint="search",
        guest_limit=settings.RAG_RATE_LIMIT_GUEST_SEARCH,
        user_limit=settings.RAG_RATE_LIMIT_USER_SEARCH,
    )
    results = await service.search(
        query=payload.query,
        category_id=payload.category_id,
        top_k=payload.top_k,
        score_threshold=payload.score_threshold,
    )
    return BaseResponse(
        code="SEARCH_SUCCESS",
        message="Semantic search completed successfully.",
        data=SearchResponse(
            query=payload.query,
            results=results,
            total=len(results),
        ),
    )


@router.post(
    "/query",
    response_model=BaseResponse[RAGQueryResponse],
    status_code=status.HTTP_200_OK,
    summary="Ask a question and receive context-grounded AI answer with citations",
)
async def query_rag(
    request: Request,
    payload: RAGQueryRequest,
    service: RAGServiceDep,
    rate_limiter: RateLimiterDep,
    current_user: OptionalCurrentUserDep = None,
):
    await _enforce_rag_rate_limit(
        request=request,
        current_user=current_user,
        rate_limiter=rate_limiter,
        endpoint="query",
        guest_limit=settings.RAG_RATE_LIMIT_GUEST_QUERY,
        user_limit=settings.RAG_RATE_LIMIT_USER_QUERY,
    )
    result = await service.query(
        query=payload.query,
        category_id=payload.category_id,
        top_k=payload.top_k,
        temperature=payload.temperature,
        history=payload.history,
    )
    return BaseResponse(
        code="QUERY_ANSWERED",
        message="Query processed successfully.",
        data=result,
    )


class _GuardedStreamingResponse(StreamingResponse):
    """StreamingResponse that guarantees async cleanup even on mid-stream disconnect/cancel."""

    def __init__(
        self,
        content: AsyncGenerator[str, None],
        *,
        on_close: Callable[[], Awaitable[None]],
        media_type: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(content, media_type=media_type, headers=headers)
        self._on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._on_close()


@router.post(
    "/stream",
    status_code=status.HTTP_200_OK,
    summary="Stream RAG query response in real-time via Server-Sent Events (SSE)",
)
async def stream_rag(
    request: Request,
    payload: RAGQueryRequest,
    service: RAGServiceDep,
    rate_limiter: RateLimiterDep,
    concurrency_guard: ConcurrencyGuardDep,
    current_user: OptionalCurrentUserDep = None,
):
    identity, is_authenticated = await _enforce_rag_rate_limit(
        request=request,
        current_user=current_user,
        rate_limiter=rate_limiter,
        endpoint="stream",
        guest_limit=settings.RAG_RATE_LIMIT_GUEST_STREAM,
        user_limit=settings.RAG_RATE_LIMIT_USER_STREAM,
    )

    max_streams = (
        settings.RAG_MAX_CONCURRENT_STREAMS_USER
        if is_authenticated
        else settings.RAG_MAX_CONCURRENT_STREAMS_GUEST
    )
    stream_key = f"rag:stream:{identity}"
    acquired = await concurrency_guard.acquire(
        stream_key,
        max_streams,
        ttl_seconds=float(settings.RAG_STREAM_SLOT_MAX_SECONDS),
    )
    if not acquired:
        raise TooManyRequestsException(
            message="Bạn đang có quá nhiều phiên trả lời đồng thời. Vui lòng đợi phiên hiện tại hoàn tất.",
            retry_after=5,
            details={"endpoint": "stream", "max_concurrent": max_streams},
        )

    released = False

    async def release_slot_once() -> None:
        nonlocal released
        if not released:
            released = True
            await concurrency_guard.release(stream_key)

    async def guarded_stream() -> AsyncGenerator[str, None]:
        try:
            async for chunk in service.stream_query(
                query=payload.query,
                category_id=payload.category_id,
                top_k=payload.top_k,
                temperature=payload.temperature,
                history=payload.history,
                conversation_id=payload.conversation_id,
                user_id=current_user.id if current_user else None,
            ):
                yield chunk
        finally:
            with anyio.CancelScope(shield=True):
                await release_slot_once()

    try:
        return _GuardedStreamingResponse(
            guarded_stream(),
            on_close=release_slot_once,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    except BaseException:
        with anyio.CancelScope(shield=True):
            await release_slot_once()
        raise
