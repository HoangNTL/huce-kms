import time
import unittest
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from api.core.exceptions import BadRequestException, EntityNotFoundException
from api.models.chat import ChatConversation, ChatMessage
from api.services.chat import ChatService, DEFAULT_CONVERSATION_TITLE, _TITLE_PREFIX_RE


class TestChatService(unittest.IsolatedAsyncioTestCase):
    """Unit tests for persistent ChatService business logic and ownership checks."""

    async def asyncTearDown(self):
        from api.core.database import engine
        await engine.dispose()

    async def test_append_turn_auto_titles_first_turn_and_preserves_later_title(self):
        user_id = uuid4()
        conv = ChatConversation(id=uuid4(), user_id=user_id, title=DEFAULT_CONVERSATION_TITLE)

        conv_repo = AsyncMock()
        conv_repo.get_by_id_for_user.return_value = conv
        conv_repo.touch.return_value = conv

        msg_repo = AsyncMock()
        msg_repo.create.side_effect = lambda m: m

        svc = ChatService(conversation_repo=conv_repo, message_repo=msg_repo)
        updated_conv, user_msg, ai_msg = await svc.append_turn(
            conversation_id=conv.id,
            user_id=user_id,
            user_content="Tiêu chuẩn xét học bổng khuyến khích học tập gồm những điều kiện gì?",
            assistant_content="Theo Điều 4 QĐ 1061...",
            citations=[{"title": "QĐ 1061", "page_number": 4}],
        )

        self.assertEqual(updated_conv.title, "Tiêu chuẩn xét học bổng khuyến khích học tập")
        self.assertEqual(user_msg.role, "user")
        self.assertEqual(ai_msg.role, "assistant")
        self.assertEqual(len(ai_msg.citations or []), 1)
        conv_repo.touch.assert_awaited_once_with(conv)

        # Second turn must NOT overwrite the existing conversation title
        await svc.append_turn(
            conversation_id=conv.id,
            user_id=user_id,
            user_content="Thế còn sinh viên năm nhất kỳ 1?",
            assistant_content="Tính theo tín chỉ tối đa mở...",
        )
        self.assertEqual(conv.title, "Tiêu chuẩn xét học bổng khuyến khích học tập")

        # Long query trims at word boundary, never mid-word
        long_title = ChatService.build_title_from_query(
            "Cho em hỏi thời gian và quy trình nộp đồ án tốt nghiệp khóa mới nhất được quy định thế nào?"
        )
        self.assertFalse(long_title.endswith(" t…"))
        self.assertLessEqual(len(long_title), 57)

    def test_build_title_from_query_prefix_stripping_cases(self):
        cases = [
            (
                "stacked_greeting_and_filler_1",
                "Xin chào, cho tôi hỏi về học bổng KKHT gồm những điều kiện gì?",
                "Học bổng KKHT",
            ),
            (
                "stacked_greeting_and_filler_2",
                "Xin chào, cho em hỏi điều kiện tốt nghiệp?",
                "Điều kiện tốt nghiệp",
            ),
            (
                "stacked_greeting_and_want_to_ask",
                "Chào bạn, mình muốn hỏi về học phí K68?",
                "Học phí K68",
            ),
            (
                "stacked_ad_oi_and_filler",
                "Ad ơi, cho hỏi về quy chế đào tạo tín chỉ?",
                "Quy chế đào tạo tín chỉ",
            ),
            (
                "greeting_only_fallback",
                "Xin chào",
                "Xin chào",
            ),
            (
                "greeting_only_with_punct_fallback",
                "Chào bạn!",
                "Chào bạn",
            ),
            (
                "no_prefix_unchanged",
                "Quy chế đánh giá điểm rèn luyện sinh viên",
                "Quy chế đánh giá điểm rèn luyện sinh viên",
            ),
            (
                "uppercase_stacked_prefix",
                "XIN CHÀO, CHO TÔI HỎI VỀ LỊCH THI HỌC KỲ 2?",
                "LỊCH THI HỌC KỲ 2",
            ),
        ]
        for label, raw_query, expected in cases:
            with self.subTest(case=label):
                self.assertEqual(ChatService.build_title_from_query(raw_query), expected)

        # Very long input trims cleanly at word boundary without exceeding max_len + ellipsis
        very_long = (
            "Xin chào, cho tôi hỏi về quy trình đăng ký xét tốt nghiệp đại học chính quy "
            "đối với sinh viên khóa K65 khoa Công nghệ thông tin tại trường Đại học Xây dựng Hà Nội"
        )
        long_result = ChatService.build_title_from_query(very_long, max_len=56)
        self.assertTrue(long_result.endswith("…"))
        self.assertLessEqual(len(long_result), 57)
        self.assertTrue(long_result.startswith("Quy trình đăng ký"))

    def test_title_prefix_regex_has_no_catastrophic_backtracking(self):
        pathological_inputs = [
            ("Xin chào, cho tôi hỏi về " * 2000) + "học phí K68",
            ("Xin chào" + "," * 5000 + " ") + "học bổng",
            ("chào bạn " * 3000) + "!!!",
        ]
        start = time.perf_counter()
        for text in pathological_inputs:
            _TITLE_PREFIX_RE.sub("", text)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 0.2, f"Regex took too long ({elapsed:.3f}s)")

    async def test_ownership_and_feedback_validation(self):
        owner_id = uuid4()
        other_user_id = uuid4()
        conv = ChatConversation(id=uuid4(), user_id=owner_id, title="Học phí")

        conv_repo = AsyncMock()
        conv_repo.get_by_id_for_user.return_value = None
        msg_repo = AsyncMock()
        svc = ChatService(conversation_repo=conv_repo, message_repo=msg_repo)

        with self.assertRaises(EntityNotFoundException):
            await svc.delete_conversation(conv.id, other_user_id)

        # Feedback on another user's message -> EntityNotFoundException
        other_msg = MagicMock(spec=ChatMessage, id=uuid4(), role="assistant", conversation=conv)
        msg_repo.get_by_id_with_conversation.return_value = other_msg
        with self.assertRaises(EntityNotFoundException):
            await svc.submit_feedback(other_msg.id, other_user_id, "like")

        # Feedback on a user message -> BadRequestException
        user_msg = MagicMock(spec=ChatMessage, id=uuid4(), role="user", conversation=conv)
        msg_repo.get_by_id_with_conversation.return_value = user_msg
        with self.assertRaises(BadRequestException):
            await svc.submit_feedback(user_msg.id, owner_id, "like")

        # Valid feedback on owner's assistant message -> saved
        assistant_msg = MagicMock(spec=ChatMessage, id=uuid4(), role="assistant", conversation=conv, feedback=None)
        msg_repo.get_by_id_with_conversation.return_value = assistant_msg
        msg_repo.update.return_value = assistant_msg
        saved = await svc.submit_feedback(assistant_msg.id, owner_id, "like")
        self.assertEqual(saved.feedback, "like")

    async def test_multi_turn_ordering_survives_feedback_update_in_postgres(self):
        """Regression test: assistant reply stays after user prompt even after feedback UPDATE."""
        from sqlalchemy import select
        from api.core.database import async_session_factory
        from api.models.user import User
        from api.repositories.chat import ChatConversationRepository, ChatMessageRepository

        async with async_session_factory() as session:
            user = (await session.execute(select(User).limit(1))).scalar_one_or_none()
            if user is None:
                self.skipTest("No seeded user in database")

            svc = ChatService(
                conversation_repo=ChatConversationRepository(session),
                message_repo=ChatMessageRepository(session),
            )
            conv = await svc.create_conversation(user_id=user.id, title="Ordering Regression Test")
            conv_id = conv.id
            await session.commit()

        try:
            async with async_session_factory() as session:
                svc = ChatService(
                    conversation_repo=ChatConversationRepository(session),
                    message_repo=ChatMessageRepository(session),
                )
                assistant_ids = []
                for idx in range(1, 4):
                    _, u_msg, a_msg = await svc.append_turn(
                        conversation_id=conv_id,
                        user_id=user.id,
                        user_content=f"Câu hỏi lượt {idx}",
                        assistant_content=f"Câu trả lời lượt {idx}",
                    )
                    self.assertGreater(a_msg.created_at, u_msg.created_at)
                    assistant_ids.append(a_msg.id)
                await session.commit()

            # Update feedback on all assistant messages (moves heap tuples in PostgreSQL)
            async with async_session_factory() as session:
                svc = ChatService(
                    conversation_repo=ChatConversationRepository(session),
                    message_repo=ChatMessageRepository(session),
                )
                for a_id in assistant_ids:
                    await svc.submit_feedback(a_id, user.id, "like")
                await session.commit()

            # Reload conversation and verify strict [user, assistant] order across all 3 turns
            async with async_session_factory() as session:
                svc = ChatService(
                    conversation_repo=ChatConversationRepository(session),
                    message_repo=ChatMessageRepository(session),
                )
                reloaded = await svc.get_conversation(conv_id, user.id)
                expected = [
                    ("user", "Câu hỏi lượt 1"),
                    ("assistant", "Câu trả lời lượt 1"),
                    ("user", "Câu hỏi lượt 2"),
                    ("assistant", "Câu trả lời lượt 2"),
                    ("user", "Câu hỏi lượt 3"),
                    ("assistant", "Câu trả lời lượt 3"),
                ]
                actual = [(m.role, m.content) for m in reloaded.messages]
                self.assertEqual(actual, expected)
        finally:
            async with async_session_factory() as cleanup_session:
                cleanup_svc = ChatService(
                    conversation_repo=ChatConversationRepository(cleanup_session),
                    message_repo=ChatMessageRepository(cleanup_session),
                )
                try:
                    await cleanup_svc.delete_conversation(conv_id, user.id)
                    await cleanup_session.commit()
                except EntityNotFoundException:
                    pass

    async def test_list_conversations_skips_chat_messages_and_delete_cascades(self):
        """Task 2: list_conversations issues 0 chat_messages queries; delete removes children via CASCADE."""
        from sqlalchemy import event, func, select
        from api.core.database import async_session_factory, engine
        from api.models.user import User
        from api.repositories.chat import ChatConversationRepository, ChatMessageRepository
        from api.schemas.chat import ConversationResponse

        async with async_session_factory() as session:
            user = (await session.execute(select(User).limit(1))).scalar_one_or_none()
            if user is None:
                self.skipTest("No seeded user in database")

            svc = ChatService(
                conversation_repo=ChatConversationRepository(session),
                message_repo=ChatMessageRepository(session),
            )
            conv = await svc.create_conversation(user_id=user.id, title="No-Load & Cascade Test")
            conv_id = conv.id
            await svc.append_turn(
                conversation_id=conv_id,
                user_id=user.id,
                user_content="Hỏi test cascade",
                assistant_content="Trả lời test cascade",
                citations=[{"title": "Doc 1", "page_number": 1}],
            )
            await session.commit()

        executed_sql: list[str] = []

        def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
            executed_sql.append(statement)

        try:
            event.listen(engine.sync_engine, "before_cursor_execute", _capture_sql)
            try:
                async with async_session_factory() as session:
                    svc = ChatService(
                        conversation_repo=ChatConversationRepository(session),
                        message_repo=ChatMessageRepository(session),
                    )
                    convs = await svc.list_conversations(user_id=user.id, limit=20)
                    # Validate response DTO serialization does not trigger lazy load
                    serialized = [ConversationResponse.model_validate(c) for c in convs]
                    self.assertTrue(any(c.id == conv_id for c in serialized))
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", _capture_sql)

            msg_queries = [s for s in executed_sql if "chat_messages" in s.lower()]
            self.assertEqual(msg_queries, [], f"Expected 0 chat_messages queries, got: {msg_queries}")

            # Delete conversation without loading children -> DB ON DELETE CASCADE removes messages
            async with async_session_factory() as session:
                svc = ChatService(
                    conversation_repo=ChatConversationRepository(session),
                    message_repo=ChatMessageRepository(session),
                )
                await svc.delete_conversation(conv_id, user.id)
                await session.commit()

            async with async_session_factory() as session:
                remaining = (
                    await session.execute(
                        select(func.count(ChatMessage.id)).where(ChatMessage.conversation_id == conv_id)
                    )
                ).scalar_one()
                self.assertEqual(remaining, 0)
        finally:
            async with async_session_factory() as cleanup_session:
                cleanup_svc = ChatService(
                    conversation_repo=ChatConversationRepository(cleanup_session),
                    message_repo=ChatMessageRepository(cleanup_session),
                )
                try:
                    await cleanup_svc.delete_conversation(conv_id, user.id)
                    await cleanup_session.commit()
                except EntityNotFoundException:
                    pass


if __name__ == "__main__":
    unittest.main()
