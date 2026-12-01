"""Rate limiting, concurrent stream guards, and trusted-proxy client IP resolution.

NOTE: The default in-memory backends enforce limits **per process**. In multi-worker
deployments (e.g. `uvicorn --workers N`), the effective limit scales with the number of
workers. Implement `RateLimiterBackend` and `ConcurrencyGuardBackend` against Redis to
share quotas across workers without changing route handlers.
"""

from __future__ import annotations

import ipaddress
import logging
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

logger = logging.getLogger("huce_kms.rate_limit")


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

    async def acquire(
        self,
        key: str,
        max_concurrent: int,
        ttl_seconds: float | None = None,
    ) -> bool: ...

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
    """Per-process concurrent-stream slot counter with lease TTL and bounded key storage.

    Each acquired slot carries a monotonic lease expiry (`ttl_seconds`) so even an
    unexpectedly leaked slot expires automatically. Because state lives in process
    memory, multi-worker deployments multiply the effective cap by the worker count.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        default_ttl_seconds: float | None = None,
    ) -> None:
        self._clock = clock
        self._default_ttl = default_ttl_seconds
        self._leases: dict[str, deque[float]] = {}

    def _evict_expired(self, key: str, now: float) -> deque[float] | None:
        leases = self._leases.get(key)
        if leases is None:
            return None
        while leases and leases[0] <= now:
            leases.popleft()
        if not leases:
            self._leases.pop(key, None)
            return None
        return leases

    async def acquire(
        self,
        key: str,
        max_concurrent: int,
        ttl_seconds: float | None = None,
    ) -> bool:
        now = self._clock()
        leases = self._evict_expired(key, now)
        if leases is not None and len(leases) >= max_concurrent:
            return False
        effective_ttl = (
            ttl_seconds
            if ttl_seconds is not None
            else (
                self._default_ttl
                if self._default_ttl is not None
                else float(settings.RAG_STREAM_SLOT_MAX_SECONDS)
            )
        )
        if leases is None:
            leases = deque()
            self._leases[key] = leases
        leases.append(now + max(1.0, effective_ttl))
        return True

    async def release(self, key: str) -> None:
        now = self._clock()
        leases = self._evict_expired(key, now)
        if leases is None:
            return
        leases.popleft()
        if not leases:
            self._leases.pop(key, None)

    def active_count(self, key: str) -> int:
        leases = self._evict_expired(key, self._clock())
        return len(leases) if leases is not None else 0

    def clear(self) -> None:
        """Reset all active slot leases (intended for tests)."""
        self._leases.clear()


def normalize_ip(raw_ip: str) -> str:
    """Normalize an IP string, unwrapping IPv4-mapped IPv6 (::ffff:a.b.c.d -> a.b.c.d)."""
    candidate = raw_ip.strip()
    if not candidate:
        return "unknown"
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return candidate
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return str(addr)


def normalize_ip_for_rate_limit(raw_ip: str) -> str:
    """Normalize client IP for rate-limit bucketing (IPv4 exact, IPv6 grouped by /64 prefix)."""
    canonical = normalize_ip(raw_ip)
    try:
        addr = ipaddress.ip_address(canonical)
    except ValueError:
        return canonical
    if isinstance(addr, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


def _is_trusted_proxy(peer_ip: str, trusted_proxies: Sequence[str]) -> bool:
    if not peer_ip or not trusted_proxies:
        return False
    try:
        peer_addr = ipaddress.ip_address(normalize_ip(peer_ip))
    except ValueError:
        return False

    for entry in trusted_proxies:
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            network = ipaddress.ip_network(candidate, strict=False)
        except ValueError:
            logger.warning("Ignoring malformed TRUSTED_PROXIES entry: %r", candidate)
            continue
        if peer_addr.version == network.version and peer_addr in network:
            return True
    return False


def get_client_ip(request: Request, trusted_proxies: Sequence[str] | None = None) -> str:
    """Resolve real client IP, honoring X-Forwarded-For right-to-left only from trusted proxies."""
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
                    return normalize_ip(hop)

    return normalize_ip(peer_host) if peer_host else "unknown"


def resolve_rate_limit_identity(
    request: Request,
    current_user: CurrentUser | None,
) -> tuple[str, bool]:
    """Return `(rate_limit_key, is_authenticated)` for user-ID or guest-IP keying."""
    if current_user is not None:
        return f"user:{current_user.id}", True
    return f"ip:{normalize_ip_for_rate_limit(get_client_ip(request))}", False


@lru_cache(maxsize=1)
def get_rag_rate_limiter() -> InMemorySlidingWindowRateLimiter:
    """Return process-wide singleton RAG rate limiter."""
    return InMemorySlidingWindowRateLimiter()


@lru_cache(maxsize=1)
def get_rag_concurrency_guard() -> InMemoryConcurrencyGuard:
    """Return process-wide singleton RAG concurrent-stream guard."""
    return InMemoryConcurrencyGuard()
