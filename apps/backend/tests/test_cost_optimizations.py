import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from api.schemas.rag import SearchResultItem
from api.services.ai.managers.embedding_manager import EmbeddingManager
from api.services.rag.service import RAGService


class _FakeEmbeddingProvider:
    def __init__(self, model_name: str = "gemini-embedding-001", dimension: int = 4):
        self.provider_name = f"fake_{model_name}"
        self.model_name = model_name
        self.dimension = dimension
        self.embed_query = AsyncMock(return_value=[0.1, 0.2, 0.3, 0.4])

    def is_available(self) -> bool:
        return True


class TestCostOptimizations(unittest.IsolatedAsyncioTestCase):
    """Unit tests for Phase 3: Query Embedding LRU+TTL Cache & Opt-in Dynamic Context Pruning."""

    async def test_query_embedding_cache_hit_normalization_copy_and_diacritics(self):
        provider = _FakeEmbeddingProvider()
        mgr = EmbeddingManager(
            active_provider=provider,
            expected_dimension=4,
            cache_enabled=True,
            cache_max_size=16,
            cache_ttl_seconds=60.0,
        )

        v1 = await mgr.embed_query("  Học phí   2026-2027 ")
        v2 = await mgr.embed_query("học phí 2026-2027")
        self.assertEqual(provider.embed_query.await_count, 1)
        self.assertEqual(v1, v2)

        # Mutating returned vector must NOT mutate cached entry
        v1[0] = 999.0
        v3 = await mgr.embed_query("HỌC PHÍ 2026-2027")
        self.assertEqual(v3[0], 0.1)
        self.assertEqual(provider.embed_query.await_count, 1)

        # Vietnamese diacritics MUST be preserved ("hoc phi" != "học phí")
        await mgr.embed_query("hoc phi 2026-2027")
        self.assertEqual(provider.embed_query.await_count, 2)

        stats = mgr.get_cache_stats()
        self.assertEqual(stats["hits"], 2)
        self.assertEqual(stats["misses"], 2)
        self.assertEqual(stats["hit_rate"], 0.5)

    async def test_query_embedding_cache_model_isolation_and_ttl_expiry(self):
        p1 = _FakeEmbeddingProvider(model_name="model-a")
        p2 = _FakeEmbeddingProvider(model_name="model-b")
        p2.embed_query = AsyncMock(return_value=[0.5, 0.6, 0.7, 0.8])

        mgr = EmbeddingManager(
            active_provider=p1,
            expected_dimension=4,
            cache_enabled=True,
            cache_max_size=8,
            cache_ttl_seconds=10.0,
        )
        mgr.register_provider(p2)

        with patch("api.services.ai.managers.embedding_manager.time.monotonic", side_effect=[100.0, 105.0, 115.0, 115.0]):
            await mgr.embed_query("lịch thi")
            self.assertEqual(p1.embed_query.await_count, 1)

            # Different model -> miss even with same normalized query
            mgr.set_canonical_provider(p2.provider_name)
            vec_b = await mgr.embed_query("lịch thi")
            self.assertEqual(vec_b, [0.5, 0.6, 0.7, 0.8])
            self.assertEqual(p2.embed_query.await_count, 1)

            # Expired TTL (115.0 - 100.0 = 15.0 >= 10.0) -> miss on model-a
            mgr.set_canonical_provider(p1.provider_name)
            await mgr.embed_query("lịch thi")
            self.assertEqual(p1.embed_query.await_count, 2)

    def test_dynamic_context_pruning_default_off_and_adjacent_protection(self):
        doc_a = uuid4()
        doc_b = uuid4()
        chunks = [
            SearchResultItem(id="1", document_id=doc_a, title="A", page_number=1, chunk_index=5, score=0.90, content="top1"),
            SearchResultItem(id="2", document_id=doc_b, title="B", page_number=1, chunk_index=0, score=0.82, content="top2"),
            SearchResultItem(id="3", document_id=doc_b, title="B", page_number=2, chunk_index=1, score=0.75, content="top3"),
            # Weak score (< 0.90 * 0.80 = 0.72), but adjacent to top1 in same doc -> MUST BE KEPT
            SearchResultItem(id="4", document_id=doc_a, title="A", page_number=1, chunk_index=6, score=0.55, content="adj"),
            # Weak score and unrelated doc -> PRUNED when enabled
            SearchResultItem(id="5", document_id=doc_b, title="B", page_number=5, chunk_index=9, score=0.50, content="noise"),
        ]

        # Default config is OFF -> all 5 preserved
        self.assertEqual(len(RAGService.prune_context_chunks(chunks)), 5)

        # Enabled: keeps top 3 + adjacent chunk #4, prunes weak unrelated #5
        pruned = RAGService.prune_context_chunks(chunks, enabled=True, score_ratio=0.80, min_chunks=3)
        self.assertEqual([c.id for c in pruned], ["1", "2", "3", "4"])


if __name__ == "__main__":
    unittest.main()
