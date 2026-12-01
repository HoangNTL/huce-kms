"""Rate limiting, concurrent stream guards, and trusted-proxy client IP resolution.

NOTE: The default in-memory backends enforce limits **per process**. In multi-worker
deployments (e.g. `uvicorn --workers N`), the effective limit scales with the number of
workers. Implement `RateLimiterBackend` and `ConcurrencyGuardBackend` against Redis to
share quotas across workers without changing route handlers.
"""

from __future__ import annotations

import ipaddress
import math
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from fastapi import Request

from api.core.config import settings
from api.core.dependencies import CurrentUser


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Result of a single rate-limit evaluation."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int


class RateLimiterBackend(Protocol):
    """Protocol for pluggable rate-limiter backends (in-memory or Redis)."""

    async def check(self, key: str, limit: int, window_seconds: int) -> RateLimitDecision: ...


class ConcurrencyGuardBackend(Protocol):
    """Protocol for pluggable concurrent-stream slot guards (in-memory or Redis)."""

    async def acquire(self, key: str, max_concurrent: int) -> bool: ...

    async def release(self, key: str) -> None: ...


class InMemorySlidingWindowRateLimiter:
    """Per-process sliding-window rate limiter with periodic stale-key eviction.

    Because state lives in process memory, multi-worker deployments multiply the
    effective quota by the worker count.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        cleanup_interval_seconds: float = 60.0,
    ) -> None:
        self._clock = clock
        self._cleanup_interval = cleanup_interval_seconds
        self._last_cleanup = clock()
        self._buckets: dict[str, tuple[deque[float], int]] = {}

    async def check(self, key: str, limit: int, window_seconds: int) -> RateLimitDecision:
        now = self._clock()
        self._maybe_cleanup(now)

        cutoff = now - window_seconds
        entry = self._buckets.get(key)
        if entry is None:
            timestamps: deque[float] = deque()
        else:
            timestamps = entry[0]
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

        if len(timestamps) >= limit:
            oldest = timestamps[0]
            retry_after = max(1, math.ceil((oldest + window_seconds) - now))
            self._buckets[key] = (timestamps, window_seconds)
            return RateLimitDecision(
                allowed=False,
                limit=limit,
                remaining=0,
                retry_after_seconds=retry_after,
            )

        timestamps.append(now)
        self._buckets[key] = (timestamps, window_seconds)
        return RateLimitDecision(
            allowed=True,
            limit=limit,
            remaining=max(0, limit - len(timestamps)),
            retry_after_seconds=0,
        )

    def _maybe_cleanup(self, now: float) -> None:
        if now - self._last_cleanup < self._cleanup_interval:
            return
        self._last_cleanup = now
        stale_keys = [
            key
            for key, (timestamps, window_seconds) in self._buckets.items()
            if not timestamps or timestamps[-1] <= now - window_seconds
        ]
        for key in stale_keys:
            del self._buckets[key]

    def clear(self) -> None:
        """Reset all tracked buckets (intended for tests)."""
        self._buckets.clear()
        self._last_cleanup = self._clock()

    @property
    def tracked_key_count(self) -> int:
        return len(self._buckets)


class InMemoryConcurrencyGuard:
    """Per-process concurrent-stream slot counter with bounded key storage.

    Because state lives in process memory, multi-worker deployments multiply the
    effective concurrent-stream cap by the worker count.
    """

    def __init__(self) -> None:
        self._active: dict[str, int] = {}

    async def acquire(self, key: str, max_concurrent: int) -> bool:
        current = self._active.get(key, 0)
        if current >= max_concurrent:
            return False
        self._active[key] = current + 1
        return True

    async def release(self, key: str) -> None:
        current = self._active.get(key, 0)
        if current <= 1:
            self._active.pop(key, None)
        else:
            self._active[key] = current - 1

    def active_count(self, key: str) -> int:
        return self._active.get(key, 0)

    def clear(self) -> None:
        """Reset all active slot counts (intended for tests)."""
        self._active.clear()


def _is_trusted_proxy(peer_ip: str, trusted_proxies: Sequence[str]) -> bool:
    if not peer_ip or not trusted_proxies:
        return False
    try:
        peer_addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return peer_ip in trusted_proxies

    for entry in trusted_proxies:
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            if "/" in candidate:
                if peer_addr in ipaddress.ip_network(candidate, strict=False):
                    return True
            elif peer_addr == ipaddress.ip_address(candidate):
                return True
        except ValueError:
            if peer_ip == candidate:
                return True
    return False


def get_client_ip(request: Request, trusted_proxies: Sequence[str] | None = None) -> str:
    """Resolve real client IP, honoring X-Forwarded-For only from trusted proxies."""
    peer_host = request.client.host if request.client and request.client.host else ""
    proxies = settings.TRUSTED_PROXIES if trusted_proxies is None else trusted_proxies
    if isinstance(proxies, str):
        proxies = [p.strip() for p in proxies.split(",") if p.strip()]

    if peer_host and _is_trusted_proxy(peer_host, proxies):
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            # Walk right-to-left skipping trusted proxies to prevent client-spoofed left entries
            hops = [hop.strip() for hop in xff.split(",") if hop.strip()]
            for hop in reversed(hops):
                if not _is_trusted_proxy(hop, proxies):
                    return hop
            if hops:
                return hops[0]

    return peer_host or "unknown"


def resolve_rate_limit_identity(
    request: Request,
    current_user: CurrentUser | None,
) -> tuple[str, bool]:
    """Return `(rate_limit_key, is_authenticated)` for user-ID or guest-IP keying."""
    if current_user is not None:
        return f"user:{current_user.id}", True
    return f"ip:{get_client_ip(request)}", False


@lru_cache(maxsize=1)
def get_rag_rate_limiter() -> InMemorySlidingWindowRateLimiter:
    """Return process-wide singleton RAG rate limiter."""
    return InMemorySlidingWindowRateLimiter()


@lru_cache(maxsize=1)
def get_rag_concurrency_guard() -> InMemoryConcurrencyGuard:
    """Return process-wide singleton RAG concurrent-stream guard."""
    return InMemoryConcurrencyGuard()
