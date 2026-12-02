"""Unit tests for T3: scripts/housekeeping.py (dry-run safety, protections, path guard, logs report)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from api.constants.enums import CrawlSessionStatus
from scripts.housekeeping import (
    inspect_logs_dir,
    is_safe_child_dir,
    run_housekeeping,
)


def _make_mock_session(
    *,
    matched_tokens: int,
    session_rows: list[SimpleNamespace],
    item_rows: list[SimpleNamespace],
) -> AsyncMock:
    session = AsyncMock()
    count_res = MagicMock()
    count_res.scalar_one.return_value = matched_tokens

    sessions_res = MagicMock()
    sessions_res.all.return_value = session_rows

    items_res = MagicMock()
    items_res.all.return_value = item_rows

    delete_res = MagicMock()
    delete_res.rowcount = matched_tokens

    # Order of execute() calls in run_housekeeping:
    # dry-run: 1) count refresh_tokens, 2) select crawl_sessions, 3) select crawl_session_items
    # apply  : 1) count refresh_tokens, 2) delete refresh_tokens, 3) select crawl_sessions, 4) select crawl_session_items
    def _side_effect(*_args, **_kwargs):
        return side_effects.pop(0)

    side_effects: list[Any] = [count_res]
    session._side_effects = side_effects  # helper reference for test setup
    session.execute.side_effect = _side_effect
    session.commit = AsyncMock()
    return session


def _setup_crawl_fixture(tmp_path: Path):
    now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    old_time = now - timedelta(days=20)
    recent_time = now - timedelta(days=2)

    crawler_dir = tmp_path / "crawled"
    queue_dir = crawler_dir / "crawl-queue"
    queue_dir.mkdir(parents=True)
    (queue_dir / "approved.json").write_text("[]", encoding="utf-8")

    # 1. Eligible old ingested session + page
    old_sess_id = uuid4()
    old_sess_dir = crawler_dir / "sessions" / "2026-11-01_100000"
    old_sess_dir.mkdir(parents=True)
    (old_sess_dir / "session.json").write_text("{}", encoding="utf-8")

    old_page_dir = crawler_dir / "pages" / "hash_old_ingested"
    old_page_dir.mkdir(parents=True)
    (old_page_dir / "content.md").write_text("# Old doc", encoding="utf-8")

    # 2. Protected IN_PROGRESS session (even if old)
    active_sess_id = uuid4()
    active_sess_dir = crawler_dir / "sessions" / "2026-11-02_100000"
    active_sess_dir.mkdir(parents=True)
    (active_sess_dir / "session.json").write_text("{}", encoding="utf-8")

    active_page_dir = crawler_dir / "pages" / "hash_active"
    active_page_dir.mkdir(parents=True)
    (active_page_dir / "content.md").write_text("# Active doc", encoding="utf-8")

    # 3. Protected un-ingested old session
    uningested_sess_id = uuid4()
    uningested_sess_dir = crawler_dir / "sessions" / "2026-11-03_100000"
    uningested_sess_dir.mkdir(parents=True)
    (uningested_sess_dir / "session.json").write_text("{}", encoding="utf-8")

    # 4. Protected recent ingested session
    recent_sess_id = uuid4()
    recent_sess_dir = crawler_dir / "sessions" / "2026-11-30_100000"
    recent_sess_dir.mkdir(parents=True)
    (recent_sess_dir / "session.json").write_text("{}", encoding="utf-8")

    session_rows = [
        SimpleNamespace(
            id=old_sess_id,
            session_id_str="2026-11-01_100000",
            status=CrawlSessionStatus.COMPLETED,
            started_at=old_time,
            completed_at=old_time,
        ),
        SimpleNamespace(
            id=active_sess_id,
            session_id_str="2026-11-02_100000",
            status=CrawlSessionStatus.IN_PROGRESS,
            started_at=old_time,
            completed_at=None,
        ),
        SimpleNamespace(
            id=uningested_sess_id,
            session_id_str="2026-11-03_100000",
            status=CrawlSessionStatus.COMPLETED,
            started_at=old_time,
            completed_at=old_time,
        ),
        SimpleNamespace(
            id=recent_sess_id,
            session_id_str="2026-11-30_100000",
            status=CrawlSessionStatus.COMPLETED,
            started_at=recent_time,
            completed_at=recent_time,
        ),
    ]
    item_rows = [
        SimpleNamespace(
            session_id=old_sess_id,
            page_hash="hash_old_ingested",
            is_ingested=True,
            ingested_at=old_time,
            updated_at=old_time,
        ),
        SimpleNamespace(
            session_id=active_sess_id,
            page_hash="hash_active",
            is_ingested=True,
            ingested_at=old_time,
            updated_at=old_time,
        ),
        SimpleNamespace(
            session_id=uningested_sess_id,
            page_hash="hash_uningested",
            is_ingested=False,
            ingested_at=None,
            updated_at=old_time,
        ),
        SimpleNamespace(
            session_id=recent_sess_id,
            page_hash="hash_recent",
            is_ingested=True,
            ingested_at=recent_time,
            updated_at=recent_time,
        ),
    ]

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "app.log").write_text("active log line\n", encoding="utf-8")
    (logs_dir / "app.log.1").write_text("rotated log 1\n", encoding="utf-8")
    (logs_dir / "app.log.2.gz").write_bytes(b"gzdata")

    return {
        "now": now,
        "crawler_dir": crawler_dir,
        "logs_dir": logs_dir,
        "queue_dir": queue_dir,
        "old_sess_dir": old_sess_dir,
        "old_page_dir": old_page_dir,
        "active_sess_dir": active_sess_dir,
        "active_page_dir": active_page_dir,
        "uningested_sess_dir": uningested_sess_dir,
        "recent_sess_dir": recent_sess_dir,
        "session_rows": session_rows,
        "item_rows": item_rows,
    }


@pytest.mark.asyncio
async def test_housekeeping_dry_run_deletes_nothing_and_reports_accurately(tmp_path: Path) -> None:
    fx = _setup_crawl_fixture(tmp_path)
    session = _make_mock_session(
        matched_tokens=5,
        session_rows=fx["session_rows"],
        item_rows=fx["item_rows"],
    )
    sessions_res = MagicMock()
    sessions_res.all.return_value = fx["session_rows"]
    items_res = MagicMock()
    items_res.all.return_value = fx["item_rows"]
    session._side_effects.extend([sessions_res, items_res])

    report = await run_housekeeping(
        session=session,
        apply=False,
        token_grace_days=7,
        crawl_days=14,
        crawler_data_dir=fx["crawler_dir"],
        logs_dir=fx["logs_dir"],
        now=fx["now"],
    )

    assert report.mode == "dry-run"
    assert report.refresh_tokens_matched == 5
    assert report.refresh_tokens_deleted == 0
    assert len(report.crawl_dirs_matched) == 2  # old_sess_dir + old_page_dir
    assert report.crawl_dirs_deleted == 0
    # Nothing deleted on disk in dry-run
    assert fx["old_sess_dir"].exists()
    assert fx["old_page_dir"].exists()
    assert fx["queue_dir"].exists()
    # Logs reported read-only
    assert report.logs.exists is True
    assert report.logs.total_files == 3
    assert report.logs.rotated_files == 2
    assert (fx["logs_dir"] / "app.log.1").exists()


@pytest.mark.asyncio
async def test_housekeeping_apply_deletes_only_eligible_and_protects_queue_and_active(
    tmp_path: Path,
) -> None:
    fx = _setup_crawl_fixture(tmp_path)
    session = _make_mock_session(
        matched_tokens=4,
        session_rows=fx["session_rows"],
        item_rows=fx["item_rows"],
    )
    del_res = MagicMock()
    del_res.rowcount = 4
    sessions_res = MagicMock()
    sessions_res.all.return_value = fx["session_rows"]
    items_res = MagicMock()
    items_res.all.return_value = fx["item_rows"]
    session._side_effects.extend([del_res, sessions_res, items_res])

    report = await run_housekeeping(
        session=session,
        apply=True,
        token_grace_days=7,
        crawl_days=14,
        crawler_data_dir=fx["crawler_dir"],
        logs_dir=fx["logs_dir"],
        now=fx["now"],
    )

    assert report.mode == "apply"
    assert report.refresh_tokens_deleted == 4
    assert report.crawl_dirs_deleted == 2
    session.commit.assert_awaited_once()

    # Eligible old ingested dirs removed
    assert not fx["old_sess_dir"].exists()
    assert not fx["old_page_dir"].exists()

    # Protected dirs untouched
    assert fx["queue_dir"].exists()
    assert (fx["queue_dir"] / "approved.json").exists()
    assert fx["active_sess_dir"].exists()
    assert fx["active_page_dir"].exists()
    assert fx["uningested_sess_dir"].exists()
    assert fx["recent_sess_dir"].exists()
    # Logs untouched
    assert (fx["logs_dir"] / "app.log").exists()
    assert (fx["logs_dir"] / "app.log.1").exists()


def test_is_safe_child_dir_blocks_traversal_and_crawl_queue(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    queue = root / "crawl-queue"
    queue.mkdir()
    valid = root / "2026-11-01_100000"
    valid.mkdir()

    assert is_safe_child_dir(root, "../outside") is None
    assert is_safe_child_dir(root, "crawl-queue") is None
    assert is_safe_child_dir(root, ".") is None
    assert is_safe_child_dir(root, "..") is None
    assert is_safe_child_dir(root, "nested/sub") is None
    assert is_safe_child_dir(root, "2026-11-01_100000") == valid.resolve()


def test_inspect_logs_dir_handles_missing_directory(tmp_path: Path) -> None:
    report = inspect_logs_dir(tmp_path / "does_not_exist")
    assert report.exists is False
    assert report.total_files == 0
    assert report.rotated_files == 0


@pytest.mark.asyncio
async def test_run_housekeeping_default_paths_without_passing_logs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensure the default branch (logs_dir=None, crawler_data_dir=None) resolves without AttributeError."""
    import scripts.housekeeping as housekeeping_mod

    fake_crawler_dir = tmp_path / "crawled"
    fake_crawler_dir.mkdir()
    fake_logs_dir = tmp_path / "logs"
    fake_logs_dir.mkdir()
    (fake_logs_dir / "app.log").write_text("ok\n", encoding="utf-8")

    monkeypatch.setattr(housekeeping_mod.settings, "CRAWLER_DATA_DIR", fake_crawler_dir)
    monkeypatch.setattr(housekeeping_mod, "LOGS_DIR", fake_logs_dir)

    session = _make_mock_session(matched_tokens=0, session_rows=[], item_rows=[])
    sessions_res = MagicMock()
    sessions_res.all.return_value = []
    items_res = MagicMock()
    items_res.all.return_value = []
    session._side_effects.extend([sessions_res, items_res])

    # Explicitly omit crawler_data_dir and logs_dir to exercise the default branch
    report = await run_housekeeping(session=session, apply=False)

    assert report.mode == "dry-run"
    assert report.logs.exists is True
    assert report.logs.logs_dir == str(fake_logs_dir.resolve())
    assert report.logs.total_files == 1
