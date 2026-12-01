import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from api.constants.enums import UserRole
from api.core.database import async_session_factory, engine
from api.core.dependencies import CurrentUser, get_optional_current_user
from api.core.rate_limit import (
    InMemoryConcurrencyGuard,
    InMemorySlidingWindowRateLimiter,
    get_rag_concurrency_guard,
    get_rag_rate_limiter,
)
from api.main import app
from api.models.chat import ChatConversation
from api.schemas.rag import SearchResultItem
from api.services.ai.schemas.ai import StreamToken
from api.services.rag.service import RAGService
from api.v1.routes.rag import get_rag_service


@pytest.fixture(autouse=True)
def _reset_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _make_rag_service(stream_fn) -> RAGService:
    fake_retriever = AsyncMock()
    fake_retriever.search.return_value = [
        SearchResultItem(
            id=str(uuid4()),
            document_id=uuid4(),
            title="Quy chế đào tạo HUCE",
            chunk_index=0,
            content="Điều 4: Sinh viên phải tích lũy đủ số tín chỉ quy định.",
            score=0.92,
            page_number=1,
            metadata={},
        )
    ]
    fake_retriever.expand_adjacent_chunks.side_effect = lambda chunks: chunks

    fake_gen = MagicMock()
    fake_gen.generate_stream = stream_fn

    return RAGService(
        embedder=MagicMock(),
        vector_store=MagicMock(),
        generation_manager=fake_gen,
        retriever=fake_retriever,
        enable_adjacent_expansion=False,
    )


async def test_rag_stream_mid_stream_disconnect_persists_nothing_and_complete_persists_one_pair():
    async with async_session_factory() as s:
        user_row = (
            await s.execute(text("SELECT id, username, email FROM users LIMIT 1"))
        ).first()
        if not user_row:
            pytest.skip("No user row available in PostgreSQL for persistence test")
        user_id, username, email = user_row

        conv = ChatConversation(id=uuid4(), user_id=user_id, title="Đoạn chat mới")
        s.add(conv)
        await s.commit()
        conv_id = conv.id

        initial_conv_count = (
            await s.execute(text("SELECT COUNT(*) FROM chat_conversations"))
        ).scalar_one()

    current_user = CurrentUser(
        id=user_id,
        username=username,
        email=email,
        role=UserRole.USER,
        is_active=True,
    )

    try:
        # 1. Mid-stream disconnect -> persists ZERO messages and ZERO new conversations
        first_chunk_sent = asyncio.Event()
        never_finish = asyncio.Event()

        async def hanging_gen_stream(req) -> AsyncGenerator[StreamToken, None]:
            first_chunk_sent.set()
            yield StreamToken(content="Theo quy định ", provider="mock", model="mock")
            await never_finish.wait()
            yield StreamToken(content="không bao giờ tới.", provider="mock", model="mock")

        rag_svc_hang = _make_rag_service(hanging_gen_stream)
        app.dependency_overrides[get_rag_service] = lambda: rag_svc_hang
        app.dependency_overrides[get_rag_rate_limiter] = lambda: InMemorySlidingWindowRateLimiter()
        app.dependency_overrides[get_rag_concurrency_guard] = lambda: InMemoryConcurrencyGuard()
        app.dependency_overrides[get_optional_current_user] = lambda: current_user

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            async def consume_hanging() -> None:
                async with client.stream(
                    "POST",
                    "/api/v1/rag/stream",
                    json={"query": "Điều kiện tốt nghiệp là gì?", "conversation_id": str(conv_id)},
                ) as resp:
                    async for _ in resp.aiter_text():
                        pass

            task = asyncio.create_task(consume_hanging())
            await asyncio.wait_for(first_chunk_sent.wait(), timeout=2.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        async with async_session_factory() as s:
            msg_count_after_cancel = (
                await s.execute(
                    text("SELECT COUNT(*) FROM chat_messages WHERE conversation_id = :cid"),
                    {"cid": conv_id},
                )
            ).scalar_one()
            conv_count_after_cancel = (
                await s.execute(text("SELECT COUNT(*) FROM chat_conversations"))
            ).scalar_one()

        assert msg_count_after_cancel == 0
        assert conv_count_after_cancel == initial_conv_count

        # 2. Normal completion -> persists exactly one (user, assistant) pair
        async def completing_gen_stream(req) -> AsyncGenerator[StreamToken, None]:
            yield StreamToken(content="Sinh viên cần tích lũy đủ tín chỉ [1].", provider="mock", model="mock")

        rag_svc_ok = _make_rag_service(completing_gen_stream)
        app.dependency_overrides[get_rag_service] = lambda: rag_svc_ok

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post(
                "/api/v1/rag/stream",
                json={"query": "Điều kiện tốt nghiệp là gì?", "conversation_id": str(conv_id)},
            )
            assert res.status_code == 200
            assert "data: [DONE]" in res.text

        async with async_session_factory() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT role, content FROM chat_messages "
                        "WHERE conversation_id = :cid ORDER BY created_at ASC"
                    ),
                    {"cid": conv_id},
                )
            ).all()

        assert len(rows) == 2
        assert rows[0][0] == "user"
        assert rows[0][1] == "Điều kiện tốt nghiệp là gì?"
        assert rows[1][0] == "assistant"
        assert "tín chỉ" in rows[1][1]
    finally:
        async with async_session_factory() as s:
            await s.execute(
                text("DELETE FROM chat_conversations WHERE id = :cid"),
                {"cid": conv_id},
            )
            await s.commit()
        await engine.dispose()


async def test_append_turn_deleted_conversation_fk_raises_clean_404_without_leaking_sql():
    from sqlalchemy.exc import IntegrityError

    from api.core.exceptions import EntityNotFoundException
    from api.services.chat import ChatService

    conv_id = uuid4()
    user_id = uuid4()

    # Case A: conversation already gone before lookup
    conv_repo_missing = AsyncMock()
    conv_repo_missing.get_by_id_for_user.return_value = None
    svc_missing = ChatService(conversation_repo=conv_repo_missing, message_repo=AsyncMock())
    with pytest.raises(EntityNotFoundException) as exc_missing:
        await svc_missing.append_turn(
            conversation_id=conv_id,
            user_id=user_id,
            user_content="Hỏi",
            assistant_content="Đáp",
        )
    assert exc_missing.value.status_code == 404

    # Case B: conversation deleted concurrently -> FK IntegrityError mapped to clean 404
    conv_repo_race = AsyncMock()
    conv_repo_race.get_by_id_for_user.return_value = ChatConversation(
        id=conv_id, user_id=user_id, title="Đoạn chat mới"
    )
    msg_repo_race = AsyncMock()
    msg_repo_race.create.side_effect = IntegrityError(
        "INSERT INTO chat_messages ...",
        {},
        Exception("violates foreign key constraint chat_messages_conversation_id_fkey"),
    )
    svc_race = ChatService(conversation_repo=conv_repo_race, message_repo=msg_repo_race)
    with pytest.raises(EntityNotFoundException) as exc_race:
        await svc_race.append_turn(
            conversation_id=conv_id,
            user_id=user_id,
            user_content="Hỏi",
            assistant_content="Đáp",
        )
    assert exc_race.value.status_code == 404
    assert "foreign key" not in exc_race.value.message.lower()

    # Case C: RAGService._persist_chat_turn on non-existent conversation returns None cleanly
    saved = await RAGService._persist_chat_turn(
        conversation_id=uuid4(),
        user_id=user_id,
        user_content="Hỏi",
        assistant_content="Đáp",
        sources=[],
    )
    assert saved is None
    await engine.dispose()
