import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
import logging
import time
from typing import TypeVar

from api.core.config import settings
from api.services.ai.fallback.cooldown_tracker import cooldown_tracker
from api.services.ai.interfaces.embedding import BaseEmbeddingProvider
from api.services.ai.providers.embedding.gemini import GeminiEmbeddingProvider
from api.services.ai.providers.embedding.rest import (
    JinaEmbeddingProvider,
    VoyageEmbeddingProvider,
)
from api.services.ai.schemas.ai import (
    AIErrorType,
    AIProviderError,
    EmbeddingResult,
)

logger = logging.getLogger("huce_kms.ai.embedding_manager")

_T = TypeVar("_T")
_RETRYABLE_ERROR_TYPES = frozenset(
    {
        AIErrorType.RATE_LIMIT_429,
        AIErrorType.SERVER_ERROR_5XX,
        AIErrorType.TIMEOUT,
    }
)


class EmbeddingManager:
    """
    Manages vector embeddings with strict Vector Space governance.

    Architectural Rule:
    Vector space cannot be dynamically switched during queries or indexing
    without corrupting Qdrant similarity scores. Therefore, EmbeddingManager
    enforces a Canonical Single-Model space, backed by resilient exponential
    backoff, retry-delay inspection, and circuit-breaker monitoring.
    """

    def __init__(
        self,
        active_provider: BaseEmbeddingProvider | None = None,
        canonical_provider_name: str | None = None,
        expected_dimension: int = settings.VECTOR_DIMENSION,
        max_retries: int = 5,
        cache_enabled: bool = settings.QUERY_EMBEDDING_CACHE_ENABLED,
        cache_max_size: int = settings.QUERY_EMBEDDING_CACHE_MAX_SIZE,
        cache_ttl_seconds: float = settings.QUERY_EMBEDDING_CACHE_TTL_SECONDS,
    ):
        self.expected_dimension = expected_dimension
        self.max_retries = max_retries
        self._cache_enabled = bool(cache_enabled)
        self._cache_max_size = max(1, int(cache_max_size))
        self._cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._query_cache: OrderedDict[tuple[str, str], tuple[float, list[float]]] = OrderedDict()
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.canonical_name = (
            canonical_provider_name
            or getattr(settings, "EMBEDDING_PROVIDER", "gemini")
        ).lower().strip()

        # Registry of available embedding adapters
        self._providers: dict[str, BaseEmbeddingProvider] = {
            "gemini": GeminiEmbeddingProvider(dimension=self.expected_dimension),
            "voyage": VoyageEmbeddingProvider(dimension=self.expected_dimension),
            "jina": JinaEmbeddingProvider(dimension=self.expected_dimension),
        }

        if active_provider:
            self._active_provider = active_provider
            self._providers[active_provider.provider_name] = active_provider
        else:
            if self.canonical_name not in self._providers:
                raise ValueError(
                    f"Unknown canonical embedding provider '{self.canonical_name}'. "
                    f"Available: {list(self._providers.keys())}"
                )
            self._active_provider = self._providers[self.canonical_name]

        # Enforce vector space compatibility
        self._validate_dimension(self._active_provider)

    def _validate_dimension(self, provider: BaseEmbeddingProvider) -> None:
        """Ensure provider vector dimension strictly matches Qdrant collection settings."""
        if provider.dimension != self.expected_dimension:
            raise ValueError(
                f"[VECTOR SPACE MISMATCH] Active provider '{provider.provider_name}' "
                f"dimension ({provider.dimension}) does not match configured Qdrant collection "
                f"dimension ({self.expected_dimension}). Cannot safely index or query vector DB."
            )

    @property
    def active_provider(self) -> BaseEmbeddingProvider:
        return self._active_provider

    @property
    def dimension(self) -> int:
        return self.expected_dimension

    @property
    def model(self) -> str:
        return self._active_provider.model_name

    def register_provider(self, provider: BaseEmbeddingProvider) -> None:
        """Register a custom or test embedding provider."""
        self._providers[provider.provider_name] = provider

    def set_canonical_provider(self, provider_name: str) -> None:
        """Switch canonical provider (caution: requires re-indexing Qdrant)."""
        name = provider_name.lower().strip()
        if name not in self._providers:
            raise ValueError(f"Provider '{name}' not found in registered providers.")
        new_provider = self._providers[name]
        self._validate_dimension(new_provider)
        self._active_provider = new_provider
        self.canonical_name = name
        logger.info("Canonical embedding provider switched to '%s'", name)

    def _ensure_provider_ready(self) -> BaseEmbeddingProvider:
        """Validate availability and cooldown state for the active embedding provider."""
        provider = self._active_provider
        name = provider.provider_name

        if not provider.is_available():
            raise AIProviderError(
                provider=name,
                error_type=AIErrorType.AUTH_ERROR_401,
                message=f"Embedding provider '{name}' is not configured with an API key.",
            )

        if cooldown_tracker.is_in_cooldown(name):
            remaining = cooldown_tracker.get_remaining_cooldown(name)
            raise AIProviderError(
                provider=name,
                error_type=AIErrorType.QUOTA_EXHAUSTED,
                message=f"Embedding provider '{name}' is in cooldown ({remaining:.0f}s left).",
            )

        return provider

    async def _run_with_retry(
        self,
        operation: Callable[[], Awaitable[_T]],
        *,
        provider_name: str,
        context_label: str,
        base_backoff_seconds: float,
    ) -> _T:
        """Run an embedding call, retrying transient 429/5xx/timeout errors with backoff."""
        attempts = max(1, self.max_retries)
        for attempt in range(attempts):
            try:
                return await operation()
            except AIProviderError as pie:
                if pie.error_type in _RETRYABLE_ERROR_TYPES and attempt < attempts - 1:
                    wait_time = pie.retry_after or ((attempt + 1) * base_backoff_seconds)
                    logger.warning(
                        "Embedding %s transient error (%s) on '%s'. Retrying in %.1fs (attempt %d/%d)...",
                        context_label,
                        pie.error_type.value,
                        provider_name,
                        wait_time,
                        attempt + 1,
                        attempts,
                    )
                    await asyncio.sleep(wait_time)
                    continue

                if pie.error_type == AIErrorType.QUOTA_EXHAUSTED:
                    cooldown_tracker.set_cooldown(
                        provider_name, duration_seconds=900, reason="Quota exhausted"
                    )
                raise

        raise AssertionError("Unreachable: _run_with_retry always returns or raises")

    @staticmethod
    def _normalize_query_key(query: str) -> str:
        """Normalize query for cache lookup: strip, collapse spaces, casefold while preserving diacritics."""
        return " ".join(query.strip().split()).casefold()

    def get_cache_stats(self) -> dict[str, int | float]:
        """Return query embedding cache hit/miss counters and hit rate."""
        total = self.cache_hits + self.cache_misses
        return {
            "hits": self.cache_hits,
            "misses": self.cache_misses,
            "size": len(self._query_cache),
            "hit_rate": round(self.cache_hits / total, 4) if total else 0.0,
        }

    def clear_query_cache(self) -> None:
        """Clear in-memory query embedding cache and reset hit/miss counters."""
        self._query_cache.clear()
        self.cache_hits = 0
        self.cache_misses = 0

    async def embed_query(self, query: str) -> list[float]:
        """Generate embedding vector for a single search query with resilience and optional LRU+TTL cache."""
        provider = self._ensure_provider_ready()
        cache_key = (provider.model_name, self._normalize_query_key(query))

        if self._cache_enabled and self._cache_ttl_seconds > 0:
            cached = self._query_cache.get(cache_key)
            if cached is not None:
                ts, vec = cached
                if (time.monotonic() - ts) < self._cache_ttl_seconds:
                    self._query_cache.move_to_end(cache_key)
                    self.cache_hits += 1
                    logger.debug(
                        "Query embedding cache HIT (model=%s, hits=%d, misses=%d)",
                        provider.model_name,
                        self.cache_hits,
                        self.cache_misses,
                    )
                    return list(vec)
                self._query_cache.pop(cache_key, None)
            self.cache_misses += 1

        async def _op() -> list[float]:
            vec = await provider.embed_query(query)
            if len(vec) != self.expected_dimension:
                raise ValueError(
                    f"Embedding vector dimension {len(vec)} != expected {self.expected_dimension}"
                )
            return vec

        result_vec = await self._run_with_retry(
            _op,
            provider_name=provider.provider_name,
            context_label="query",
            base_backoff_seconds=3.0,
        )

        if self._cache_enabled and self._cache_ttl_seconds > 0:
            self._query_cache[cache_key] = (time.monotonic(), list(result_vec))
            self._query_cache.move_to_end(cache_key)
            while len(self._query_cache) > self._cache_max_size:
                self._query_cache.popitem(last=False)

        return list(result_vec)

    async def embed_texts(
        self,
        texts: Sequence[str],
        batch_size: int = 10,
        pause_between_batches: float = 1.0,
    ) -> EmbeddingResult:
        """
        Embed document chunks in paced batches with automatic retry on transient errors.
        """
        if not texts:
            return EmbeddingResult(
                embeddings=[],
                provider=self.canonical_name,
                model=self._active_provider.model_name,
                dimension=self.expected_dimension,
            )

        provider = self._ensure_provider_ready()
        name = provider.provider_name
        all_embeddings: list[list[float]] = []
        total_batches = (len(texts) + batch_size - 1) // batch_size

        for b_idx in range(0, len(texts), batch_size):
            batch = list(texts[b_idx : b_idx + batch_size])
            current_batch_num = (b_idx // batch_size) + 1

            # Pacing delay between batches to respect RPM
            if b_idx > 0 and pause_between_batches > 0:
                await asyncio.sleep(pause_between_batches)

            async def _op(current_batch: list[str] = batch) -> list[list[float]]:
                result = await provider.embed_texts(
                    current_batch, batch_size=len(current_batch)
                )
                for emb in result.embeddings:
                    if len(emb) != self.expected_dimension:
                        raise ValueError(
                            f"Vector dimension {len(emb)} != expected {self.expected_dimension}"
                        )
                return result.embeddings

            batch_embeddings = await self._run_with_retry(
                _op,
                provider_name=name,
                context_label=f"batch {current_batch_num}/{total_batches}",
                base_backoff_seconds=5.0,
            )
            all_embeddings.extend(batch_embeddings)

        return EmbeddingResult(
            embeddings=all_embeddings,
            provider=name,
            model=provider.model_name,
            dimension=self.expected_dimension,
        )

    # Backward compatibility with GeminiEmbeddingService methods
    async def generate_embedding(self, text: str) -> list[float]:
        """Backward-compatible alias for embed_query."""
        return await self.embed_query(text)

    async def generate_embeddings_batch(
        self,
        texts: Sequence[str],
        batch_size: int = 10,
        pause_between_batches: float = 1.0,
    ) -> list[list[float]]:
        """Backward-compatible alias for embed_texts returning raw float lists."""
        res = await self.embed_texts(
            texts=texts,
            batch_size=batch_size,
            pause_between_batches=pause_between_batches,
        )
        return res.embeddings
