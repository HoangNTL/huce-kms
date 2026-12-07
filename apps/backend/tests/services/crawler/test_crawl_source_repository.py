from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from api.models.crawl_source import CrawlSource
from api.repositories.crawl_source import CrawlSourceRepository


@pytest.mark.asyncio
async def test_due_source_claim_is_leased_and_uses_skip_locked() -> None:
    source = CrawlSource(
        name="HUCE",
        url="https://huce.edu.vn",
        normalized_url="https://huce.edu.vn",
        schedule_cron="* * * * *",
        is_active=True,
    )
    result = MagicMock()
    result.scalar_one_or_none.return_value = source
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.flush = AsyncMock()
    repository = CrawlSourceRepository(session)
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    claimed = await repository.claim_next_due(now=now, lease_seconds=60)

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert claimed is source
    assert source.claimed_until == now + timedelta(seconds=60)
    assert source.claim_token is not None
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "next_run_at" in sql
    session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_expired_worker_cannot_extend_a_new_claim() -> None:
    result = MagicMock(rowcount=0)
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    repository = CrawlSourceRepository(session)

    renewed = await repository.extend_schedule_claim(
        uuid4(),
        uuid4(),
        now=datetime(2026, 12, 5, 12, 0, tzinfo=UTC),
        lease_seconds=60,
    )

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert renewed is False
    assert "claim_token" in sql
