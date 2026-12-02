"""Unit tests for T4: stuck document & interrupted crawl session recovery with active-task guard."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from api.constants.enums import CrawlSessionStatus, DocumentStatus
from api.core.config import settings
from api.repositories.crawl_session import CrawlSessionRepository
from api.repositories.document import STUCK_DOCUMENT_ERROR_MESSAGE, DocumentRepository
from api.services import document_worker
from api.services.crawler.task_manager import crawl_task_manager


def _make_select_and_update_session(
    *,
    select_scalars: list | None = None,
    select_rows: list | None = None,
    update_rowcount: int = 0,
) -> AsyncMock:
    session = AsyncMock()
    select_res = MagicMock()
    if select_scalars is not None:
        scalars_mock = MagicMock()
        scalars_mock.all.return_value = select_scalars
        select_res.scalars.return_value = scalars_mock
    if select_rows is not None:
        select_res.all.return_value = select_rows

    update_res = MagicMock()
    update_res.rowcount = update_rowcount

    session.execute.side_effect = [select_res, update_res]
    session.commit = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_recover_stuck_documents_marks_stale_failed_and_skips_live_task() -> None:
    stale_doc_id = uuid4()
    live_doc_id = uuid4()

    # Register a real running asyncio.Task for live_doc_id in document_worker
    stop_event = asyncio.Event()

    async def _running_worker() -> None:
        await stop_event.wait()

    live_task = asyncio.create_task(_running_worker())
    document_worker._background_indexing_tasks[live_doc_id] = live_task
    try:
        assert document_worker.is_document_indexing_active(live_doc_id) is True
        assert document_worker.is_document_indexing_active(stale_doc_id) is False

        session = _make_select_and_update_session(
            select_scalars=[stale_doc_id, live_doc_id],
            update_rowcount=1,
        )

        recovered = await DocumentRepository.recover_interrupted_documents(
            stuck_minutes=30,
            now=datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC),
            session=session,
        )

        assert recovered == 1
        assert session.execute.await_count == 2

        # Verify UPDATE statement only targets stale_doc_id and sets exact error_message
        update_stmt = session.execute.await_args_list[1].args[0]
        compiled = update_stmt.compile()
        params = compiled.params
        assert params["status"] == DocumentStatus.FAILED
        assert params["error_message"] == STUCK_DOCUMENT_ERROR_MESSAGE
        assert "Interrupted/timeout, cần re-index" == params["error_message"]
        # Ensure live_doc_id is NOT in the IN(...) parameter
        in_values = [v for k, v in params.items() if k.startswith("id")]
        assert any(stale_doc_id in v if isinstance(v, (list, tuple, set)) else v == stale_doc_id for v in in_values)
        assert not any(live_doc_id in v if isinstance(v, (list, tuple, set)) else v == live_doc_id for v in in_values)
    finally:
        stop_event.set()
        await live_task
        document_worker._background_indexing_tasks.pop(live_doc_id, None)


@pytest.mark.asyncio
async def test_recover_stuck_documents_all_active_skips_update() -> None:
    live_doc_id = uuid4()
    session = _make_select_and_update_session(
        select_scalars=[live_doc_id],
        update_rowcount=0,
    )

    recovered = await DocumentRepository.recover_interrupted_documents(
        stuck_minutes=30,
        active_document_ids={live_doc_id},
        session=session,
    )

    assert recovered == 0
    # Only SELECT ran; UPDATE was never executed because the sole candidate is active
    assert session.execute.await_count == 1


@pytest.mark.asyncio
async def test_recover_interrupted_sessions_marks_dead_and_skips_live_task() -> None:
    dead_uuid = uuid4()
    live_uuid = uuid4()
    dead_str = "2026-12-01_100000"
    live_str = "2026-12-02_115000"

    stop_event = asyncio.Event()

    async def _running_crawler() -> None:
        await stop_event.wait()

    live_task = asyncio.create_task(_running_crawler())
    crawl_task_manager.register(live_str, live_task)
    try:
        assert crawl_task_manager.is_active(live_str) is True
        assert crawl_task_manager.is_active(dead_str) is False

        session = _make_select_and_update_session(
            select_rows=[(dead_uuid, dead_str), (live_uuid, live_str)],
            update_rowcount=1,
        )

        recovered = await CrawlSessionRepository.recover_interrupted_sessions(
            now=datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC),
            session=session,
        )

        assert recovered == 1
        assert session.execute.await_count == 2
        update_stmt = session.execute.await_args_list[1].args[0]
        params = update_stmt.compile().params
        assert params["status"] == CrawlSessionStatus.INTERRUPTED
        in_values = [v for k, v in params.items() if k.startswith("id")]
        assert any(dead_uuid in v if isinstance(v, (list, tuple, set)) else v == dead_uuid for v in in_values)
        assert not any(live_uuid in v if isinstance(v, (list, tuple, set)) else v == live_uuid for v in in_values)
    finally:
        stop_event.set()
        await live_task
        crawl_task_manager.clear(live_str)


@pytest.mark.asyncio
async def test_recovery_is_idempotent_and_backward_compatible_with_lifespan() -> None:
    assert settings.STUCK_MINUTES == 30

    # Mock async_session_factory for zero-arg calls (exact lifespan.py call signature)
    empty_doc_session = _make_select_and_update_session(select_scalars=[], update_rowcount=0)
    empty_crawl_session = _make_select_and_update_session(select_rows=[], update_rowcount=0)

    doc_cm = MagicMock()
    doc_cm.__aenter__ = AsyncMock(return_value=empty_doc_session)
    doc_cm.__aexit__ = AsyncMock(return_value=False)

    crawl_cm = MagicMock()
    crawl_cm.__aenter__ = AsyncMock(return_value=empty_crawl_session)
    crawl_cm.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("api.repositories.document.async_session_factory", return_value=doc_cm),
        patch("api.repositories.crawl_session.async_session_factory", return_value=crawl_cm),
    ):
        docs_recovered = await DocumentRepository.recover_interrupted_documents()
        sessions_recovered = await CrawlSessionRepository.recover_interrupted_sessions()

    assert docs_recovered == 0
    assert sessions_recovered == 0
    # Second run / empty DB does not issue UPDATE
    assert empty_doc_session.execute.await_count == 1
    assert empty_crawl_session.execute.await_count == 1
