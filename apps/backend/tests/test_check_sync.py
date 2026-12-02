"""Unit tests for T2: scripts/check_sync.py (PostgreSQL <-> Qdrant sync check)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from api.constants.enums import DocumentStatus
from scripts.check_sync import (
    OrphanVectorItem,
    collect_sync_report,
    fix_orphan_vectors,
    format_report_table,
)


def _mock_session_with_rows(rows: list[SimpleNamespace]) -> AsyncMock:
    result = MagicMock()
    result.all.return_value = rows
    session = AsyncMock()
    session.execute.return_value = result
    return session


def _mock_vector_store(
    points_count: int,
    scroll_pages: list[tuple[list[SimpleNamespace], str | None]],
    collection_name: str = "huce_kms_documents",
) -> MagicMock:
    client = AsyncMock()
    client.get_collection.return_value = SimpleNamespace(points_count=points_count)
    client.scroll.side_effect = scroll_pages

    store = MagicMock()
    store.collection_name = collection_name
    store.get_client.return_value = client
    store.delete_by_document_id = AsyncMock()
    return store


@pytest.mark.asyncio
async def test_collect_sync_report_in_sync_with_paginated_scroll() -> None:
    doc_a = uuid4()
    doc_b = uuid4()
    session = _mock_session_with_rows(
        [
            SimpleNamespace(
                id=doc_a,
                title="Quy chế đào tạo",
                status=DocumentStatus.INDEXED,
                chunk_count=2,
                actual_chunks=2,
            ),
            SimpleNamespace(
                id=doc_b,
                title="Quy định học phí",
                status=DocumentStatus.INDEXED,
                chunk_count=1,
                actual_chunks=1,
            ),
        ]
    )
    pages = [
        (
            [
                SimpleNamespace(payload={"document_id": str(doc_a)}),
                SimpleNamespace(payload={"document_id": str(doc_a)}),
            ],
            "cursor-page-2",
        ),
        (
            [SimpleNamespace(payload={"document_id": str(doc_b)})],
            None,
        ),
    ]
    store = _mock_vector_store(points_count=3, scroll_pages=pages)

    report = await collect_sync_report(session=session, vector_store=store, scroll_limit=2)

    assert report.in_sync is True
    assert report.db_active_documents == 2
    assert report.db_chunk_count == 3
    assert report.db_declared_chunk_sum == 3
    assert report.qdrant_points_count == 3
    assert report.missing_or_mismatched_docs == []
    assert report.orphan_qdrant_docs == []
    assert store.get_client().scroll.await_count == 2
    # Verify vectors are never fetched into RAM
    for call in store.get_client().scroll.await_args_list:
        assert call.kwargs["with_vectors"] is False
        assert call.kwargs["with_payload"] == ["document_id"]


@pytest.mark.asyncio
async def test_collect_sync_report_detects_missing_and_orphan_vectors() -> None:
    doc_missing = uuid4()
    doc_orphan = str(uuid4())
    session = _mock_session_with_rows(
        [
            SimpleNamespace(
                id=doc_missing,
                title="Tài liệu chưa có vector",
                status=DocumentStatus.INDEXED,
                chunk_count=4,
                actual_chunks=4,
            )
        ]
    )
    pages = [
        (
            [
                SimpleNamespace(payload={"document_id": doc_orphan}),
                SimpleNamespace(payload={"document_id": doc_orphan}),
            ],
            None,
        )
    ]
    store = _mock_vector_store(points_count=2, scroll_pages=pages)

    report = await collect_sync_report(session=session, vector_store=store)

    assert report.in_sync is False
    assert len(report.missing_or_mismatched_docs) == 1
    assert report.missing_or_mismatched_docs[0].document_id == str(doc_missing)
    assert report.missing_or_mismatched_docs[0].db_chunks == 4
    assert report.missing_or_mismatched_docs[0].qdrant_points == 0

    assert len(report.orphan_qdrant_docs) == 1
    assert report.orphan_qdrant_docs[0].document_id == doc_orphan
    assert report.orphan_qdrant_docs[0].qdrant_points == 2

    rendered = format_report_table(report)
    assert "DRIFT DETECTED" in rendered
    assert str(doc_missing) in rendered
    assert doc_orphan in rendered


@pytest.mark.asyncio
async def test_fix_orphan_vectors_requires_confirmation() -> None:
    store = _mock_vector_store(points_count=2, scroll_pages=[])
    orphans = [OrphanVectorItem(document_id=str(uuid4()), qdrant_points=2)]

    # Declining confirmation performs zero deletions
    deleted_declined = await fix_orphan_vectors(
        vector_store=store,
        orphans=orphans,
        auto_confirm=False,
        confirm_fn=lambda _: "n",
    )
    assert deleted_declined == 0
    store.delete_by_document_id.assert_not_awaited()

    # Confirming deletes only orphan document_id
    deleted_confirmed = await fix_orphan_vectors(
        vector_store=store,
        orphans=orphans,
        auto_confirm=False,
        confirm_fn=lambda _: "y",
    )
    assert deleted_confirmed == 1
    store.delete_by_document_id.assert_awaited_once_with(orphans[0].document_id)


@pytest.mark.asyncio
async def test_run_cli_uses_default_settings_collection_name(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise run_cli default settings branch (settings.QDRANT_COLLECTION_NAME)."""
    import scripts.check_sync as check_sync_mod

    session = _mock_session_with_rows([])
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=False)

    captured_collection: list[str] = []

    def _fake_vector_store(collection_name: str):
        captured_collection.append(collection_name)
        store = _mock_vector_store(points_count=0, scroll_pages=[([], None)], collection_name=collection_name)
        store.close = AsyncMock()
        return store

    monkeypatch.setattr(check_sync_mod, "async_session_factory", lambda: session_cm)
    monkeypatch.setattr(check_sync_mod, "QdrantVectorStore", _fake_vector_store)

    args = check_sync_mod.build_parser().parse_args(["--json"])
    exit_code = await check_sync_mod.run_cli(args)

    assert exit_code == 0
    assert captured_collection == [check_sync_mod.settings.QDRANT_COLLECTION_NAME]
    out = capsys.readouterr().out
    assert check_sync_mod.settings.QDRANT_COLLECTION_NAME in out
