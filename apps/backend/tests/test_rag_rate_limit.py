import asyncio
import logging
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from api.constants.enums import UserRole
from api.core.config import Settings, settings
from api.core.dependencies import CurrentUser, get_optional_current_user
from api.core.rate_limit import (
    InMemoryConcurrencyGuard,
    InMemorySlidingWindowRateLimiter,
    get_client_ip,
    get_rag_concurrency_guard,
    get_rag_rate_limiter,
    normalize_ip,
    normalize_ip_for_rate_limit,
    resolve_rate_limit_identity,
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


def test_settings_trusted_proxies_from_real_env(monkeypatch: pytest.MonkeyPatch):
    # 1. CSV format matching .env.example
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1,::1,172.18.0.0/16")
    s_csv = Settings(_env_file=None)
    assert s_csv.TRUSTED_PROXIES == ["127.0.0.1", "::1", "172.18.0.0/16"]

    # 2. Empty string -> no trusted proxies
    monkeypatch.setenv("TRUSTED_PROXIES", "")
    s_empty = Settings(_env_file=None)
    assert s_empty.TRUSTED_PROXIES == []

    # 3. Unset -> defaults
    monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
    s_default = Settings(_env_file=None)
    assert s_default.TRUSTED_PROXIES == ["127.0.0.1", "::1"]


def test_trusted_proxies_cidr_ipv4_ipv6_and_malformed_warning(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.WARNING):
        parsed = Settings.parse_trusted_proxies("10.0.0.0/8, fd00::/8, bad-cidr-entry, 999.0.0.1/24")

    assert parsed == ["10.0.0.0/8", "fd00::/8"]
    assert any("bad-cidr-entry" in rec.message for rec in caplog.records)
    assert any("999.0.0.1/24" in rec.message for rec in caplog.records)

    # IPv4 CIDR match
    req_v4 = _make_request("10.24.5.9", xff="198.51.100.42")
    assert get_client_ip(req_v4, trusted_proxies=parsed) == "198.51.100.42"

    # IPv6 CIDR match
    req_v6 = _make_request("fd00::1234", xff="2001:db8::55")
    assert get_client_ip(req_v6, trusted_proxies=parsed) == "2001:db8::55"

    # Malformed runtime entry is ignored with warning and does not crash
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        req_direct = _make_request("203.0.113.7", xff="198.51.100.1")
        assert get_client_ip(req_direct, trusted_proxies=["not-valid-ip"]) == "203.0.113.7"
    assert any("not-valid-ip" in rec.message for rec in caplog.records)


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


async def test_rag_stream_mid_stream_cancel_releases_concurrency_slot(
    monkeypatch: pytest.MonkeyPatch,
):
    limiter = InMemorySlidingWindowRateLimiter()
    guard = InMemoryConcurrencyGuard()
    first_chunk_sent = asyncio.Event()
    never_finish = asyncio.Event()

    async def hanging_stream(**kwargs) -> AsyncGenerator[str, None]:
        first_chunk_sent.set()
        yield 'data: {"type": "token", "content": "chunk-1"}\n\n'
        await never_finish.wait()
        yield "data: [DONE]\n\n"

    mock_service = MagicMock()
    mock_service.stream_query = hanging_stream

    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_STREAM", 10)
    monkeypatch.setattr(settings, "RAG_MAX_CONCURRENT_STREAMS_GUEST", 1)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_rag_concurrency_guard] = lambda: guard
    app.dependency_overrides[get_optional_current_user] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def open_and_hang() -> None:
            async with client.stream("POST", "/api/v1/rag/stream", json={"query": "cancel me"}) as resp:
                async for _ in resp.aiter_text():
                    pass

        stream_task = asyncio.create_task(open_and_hang())
        await asyncio.wait_for(first_chunk_sent.wait(), timeout=2.0)
        assert guard.active_count("rag:stream:ip:127.0.0.1") == 1

        # Simulate client disconnect / mid-stream cancellation
        stream_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stream_task

        # Slot must be released immediately after cancellation
        assert guard.active_count("rag:stream:ip:127.0.0.1") == 0

        # Subsequent stream can acquire the slot again
        async def quick_stream(**kwargs) -> AsyncGenerator[str, None]:
            yield "data: [DONE]\n\n"

        mock_service.stream_query = quick_stream
        res = await client.post("/api/v1/rag/stream", json={"query": "after cancel"})
        assert res.status_code == 200
        assert guard.active_count("rag:stream:ip:127.0.0.1") == 0


async def test_rag_stream_exception_after_acquire_releases_slot(monkeypatch: pytest.MonkeyPatch):
    from api.v1.routes import rag as rag_route

    limiter = InMemorySlidingWindowRateLimiter()
    guard = InMemoryConcurrencyGuard()
    mock_service = MagicMock()

    def _boom_response(*args, **kwargs):
        raise RuntimeError("response construction failed")

    monkeypatch.setattr(rag_route, "_GuardedStreamingResponse", _boom_response)
    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_STREAM", 10)
    monkeypatch.setattr(settings, "RAG_MAX_CONCURRENT_STREAMS_GUEST", 1)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_rag_concurrency_guard] = lambda: guard
    app.dependency_overrides[get_optional_current_user] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with pytest.raises(RuntimeError, match="response construction failed"):
            await client.post("/api/v1/rag/stream", json={"query": "trigger gap"})

    assert guard.active_count("rag:stream:ip:127.0.0.1") == 0


async def test_concurrency_guard_lease_ttl_expires_leaked_slot():
    clock = FakeClock()
    guard = InMemoryConcurrencyGuard(clock=clock, default_ttl_seconds=300.0)

    assert await guard.acquire("k1", max_concurrent=1, ttl_seconds=60.0) is True
    assert await guard.acquire("k1", max_concurrent=1, ttl_seconds=60.0) is False
    assert guard.active_count("k1") == 1

    # Advance past lease TTL without ever calling release()
    clock.advance(61.0)
    assert guard.active_count("k1") == 0
    assert await guard.acquire("k1", max_concurrent=1, ttl_seconds=60.0) is True


async def test_stream_cancellation_propagates_to_provider_without_fallback():
    from api.services.ai.interfaces.generation import BaseGenerationProvider
    from api.services.ai.managers.generation_manager import GenerationManager
    from api.services.ai.schemas.ai import (
        GenerationRequest,
        GenerationResult,
        StreamToken,
    )

    class FakeCancellableProvider(BaseGenerationProvider):
        provider_name = "fake_primary"

        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.was_cancelled = False

        def is_available(self) -> bool:
            return True

        async def generate(self, request: GenerationRequest) -> GenerationResult:
            raise NotImplementedError

        async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamToken, None]:
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.was_cancelled = True
                raise
            yield StreamToken(content="unreachable", provider=self.provider_name, model="fake")

    class FakeFallbackProvider(BaseGenerationProvider):
        provider_name = "fake_fallback"

        def __init__(self) -> None:
            self.was_called = False

        def is_available(self) -> bool:
            return True

        async def generate(self, request: GenerationRequest) -> GenerationResult:
            raise NotImplementedError

        async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamToken, None]:
            self.was_called = True
            yield StreamToken(content="fallback", provider=self.provider_name, model="fake")

    primary = FakeCancellableProvider()
    fallback = FakeFallbackProvider()
    manager = GenerationManager(
        providers=[primary, fallback],
        provider_order=["fake_primary", "fake_fallback"],
    )

    async def consume() -> None:
        async for _ in manager.generate_stream(GenerationRequest(prompt="test")):
            pass

    task = asyncio.create_task(consume())
    await asyncio.wait_for(primary.started.wait(), timeout=2.0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert primary.was_cancelled is True
    assert fallback.was_called is False


async def test_rag_rate_limit_429_includes_cors_and_exposed_retry_after(
    monkeypatch: pytest.MonkeyPatch,
):
    limiter = InMemorySlidingWindowRateLimiter()
    mock_service = AsyncMock()
    mock_service.search.return_value = []

    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_WINDOW_SECONDS", 60)
    monkeypatch.setattr(settings, "RAG_RATE_LIMIT_GUEST_SEARCH", 1)

    app.dependency_overrides[get_rag_service] = lambda: mock_service
    app.dependency_overrides[get_rag_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_optional_current_user] = lambda: None

    origin = "http://localhost:3000"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post(
            "/api/v1/rag/search",
            json={"query": "hoc bong"},
            headers={"Origin": origin},
        )
        r2 = await client.post(
            "/api/v1/rag/search",
            json={"query": "hoc bong"},
            headers={"Origin": origin},
        )

    assert r1.status_code == 200
    assert r2.status_code == 429
    assert r2.headers.get("access-control-allow-origin") == origin
    exposed = [h.strip().lower() for h in r2.headers.get("access-control-expose-headers", "").split(",")]
    assert "retry-after" in exposed
    assert int(r2.headers["retry-after"]) >= 1


def test_ip_normalization_ipv4_mapped_ipv6_prefix_and_xff_right_to_left():
    # (a) IPv4-mapped IPv6 unwraps to IPv4
    assert normalize_ip("::ffff:203.0.113.10") == "203.0.113.10"
    assert normalize_ip_for_rate_limit("::ffff:203.0.113.10") == "203.0.113.10"
    req_mapped = _make_request("::ffff:203.0.113.10")
    assert get_client_ip(req_mapped, trusted_proxies=["127.0.0.1"]) == "203.0.113.10"

    # (b) IPv6 clients are bucketed by /64 prefix
    req_v6_a = _make_request("2001:db8:1:2::1")
    req_v6_b = _make_request("2001:db8:1:2::dead:beef")
    key_a, auth_a = resolve_rate_limit_identity(req_v6_a, None)
    key_b, auth_b = resolve_rate_limit_identity(req_v6_b, None)
    assert auth_a is False and auth_b is False
    assert key_a == "ip:2001:db8:1:2::/64"
    assert key_b == "ip:2001:db8:1:2::/64"

    # (c) X-Forwarded-For walked right-to-left: spoofed leftmost IP is never returned
    req_spoof = _make_request("127.0.0.1", xff="1.2.3.4, 198.51.100.77, 10.0.0.5")
    assert (
        get_client_ip(req_spoof, trusted_proxies=["127.0.0.1", "10.0.0.0/8"])
        == "198.51.100.77"
    )
