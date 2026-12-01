import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from api.constants.enums import UserRole
from api.core.config import settings
from api.core.dependencies import CurrentUser, get_optional_current_user
from api.core.rate_limit import (
    InMemoryConcurrencyGuard,
    InMemorySlidingWindowRateLimiter,
    get_client_ip,
    get_rag_concurrency_guard,
    get_rag_rate_limiter,
)
from api.main import app
from api.schemas.rag import RAGQueryResponse
from api.v1.routes.rag import get_rag_service


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_request(peer_ip: str, xff: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/rag/query",
        "headers": headers,
        "client": (peer_ip, 12345),
    }
    return Request(scope)


def _make_user() -> CurrentUser:
    return CurrentUser(
        id=uuid4(),
        username="student_huce",
        email="student@huce.edu.vn",
        full_name="Student HUCE",
        role=UserRole.USER,
        is_active=True,
    )


@pytest.fixture(autouse=True)
def _reset_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def test_get_client_ip_respects_trusted_proxies_only():
    # Direct untrusted peer cannot spoof X-Forwarded-For
    req_untrusted = _make_request("203.0.113.50", xff="198.51.100.1")
    assert get_client_ip(req_untrusted, trusted_proxies=["127.0.0.1"]) == "203.0.113.50"

    # Trusted proxy peer honors right-most non-trusted hop in X-Forwarded-For
    req_trusted = _make_request("127.0.0.1", xff="198.51.100.99, 10.0.0.5")
    assert get_client_ip(req_trusted, trusted_proxies=["127.0.0.1", "10.0.0.0/8"]) == "198.51.100.99"


async def test_sliding_window_rate_limiter_resets_and_evicts_stale_keys():
    clock = FakeClock()
    limiter = InMemorySlidingWindowRateLimiter(clock=clock, cleanup_interval_seconds=30.0)

    d1 = await limiter.check("k1", limit=2, window_seconds=10)
    d2 = await limiter.check("k1", limit=2, window_seconds=10)
    d3 = await limiter.check("k1", limit=2, window_seconds=10)

    assert d1.allowed is True
    assert d2.allowed is True
    assert d3.allowed is False
    assert d3.retry_after_seconds == 10

    # After window elapses, limit resets
    clock.advance(10.5)
    d4 = await limiter.check("k1", limit=2, window_seconds=10)
    assert d4.allowed is True

    # Stale keys are evicted on periodic cleanup
    clock.advance(40.0)
    await limiter.check("k2", limit=2, window_seconds=10)
    assert limiter.tracked_key_count == 1


async def test_rag_query_rate_limit_429_and_window_reset(monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    limiter = InMemorySlidingWindowRateLimiter(clock=clock)
    mock_service = AsyncMock()
    mock_service.query.return_value = RAGQueryResponse(
        query="hoc bong",
        answer="Theo quy dinh...",
        sources=[],
        total_sources=0,
    )

    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_WINDOW_SECONDS", 60)
    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_QUERY", 2)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_optional_current_user] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post("/api/v1/rag/query", json={"query": "hoc bong"})
        r2 = await client.post("/api/v1/rag/query", json={"query": "hoc bong"})
        r3 = await client.post("/api/v1/rag/query", json={"query": "hoc bong"})

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert "retry-after" in r3.headers
        assert int(r3.headers["retry-after"]) >= 1
        assert r3.json()["code"] == "RATE_LIMIT_EXCEEDED"

        # Advance past window -> resets cleanly
        clock.advance(61.0)
        r4 = await client.post("/api/v1/rag/query", json={"query": "hoc bong"})
        assert r4.status_code == 200


async def test_rag_search_authenticated_user_gets_higher_quota(monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    limiter = InMemorySlidingWindowRateLimiter(clock=clock)
    mock_service = AsyncMock()
    mock_service.search.return_value = []
    user = _make_user()

    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_WINDOW_SECONDS", 60)
    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_SEARCH", 1)
    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_USER_SEARCH", 3)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_optional_current_user] = lambda: user

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        statuses = [
            (await client.post("/api/v1/rag/search", json={"query": "quy che"})).status_code
            for _ in range(4)
        ]

    assert statuses == [200, 200, 200, 429]


async def test_rag_stream_concurrent_cap_and_slot_release_on_error(monkeypatch: pytest.MonkeyPatch):
    limiter = InMemorySlidingWindowRateLimiter()
    guard = InMemoryConcurrencyGuard()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_stream(**kwargs) -> AsyncGenerator[str, None]:
        started.set()
        yield 'data: {"type": "token", "content": "hi"}\n\n'
        await release.wait()
        yield "data: [DONE]\n\n"

    async def failing_stream(**kwargs) -> AsyncGenerator[str, None]:
        yield 'data: {"type": "token", "content": "partial"}\n\n'
        raise RuntimeError("boom")

    mock_service = MagicMock()
    mock_service.stream_query = slow_stream

    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_STREAM", 10)
    monkeypatch.setattr(settings, "RAG_MAX_CONCURRENT_STREAMS_GUEST", 1)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_rag_concurrency_guard] = lambda: guard
    app.dependency_overrides[get_optional_current_user] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def consume_first() -> int:
            async with client.stream("POST", "/api/v1/rag/stream", json={"query": "test"}) as resp:
                async for _ in resp.aiter_text():
                    pass
                return resp.status_code

        task = asyncio.create_task(consume_first())
        await asyncio.wait_for(started.wait(), timeout=2.0)

        # Second concurrent stream from same guest IP must get 429
        r_concurrent = await client.post("/api/v1/rag/stream", json={"query": "test 2"})
        assert r_concurrent.status_code == 429
        assert "retry-after" in r_concurrent.headers

        # Finish first stream -> slot released
        release.set()
        assert await task == 200
        assert guard.active_count("rag:stream:ip:127.0.0.1") == 0

        # Error mid-stream must also release slot in finally
        mock_service.stream_query = failing_stream
        with pytest.raises(RuntimeError, match="boom"):
            await client.post("/api/v1/rag/stream", json={"query": "test fail"})
        assert guard.active_count("rag:stream:ip:127.0.0.1") == 0
