from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from api.core.providers import (
    close_providers,
    get_embedding_manager,
    get_generation_manager,
    get_vector_store,
)
from api.main import app


class TestSharedProviders(unittest.TestCase):
    """Verify composition root singletons, FastAPI dependency_overrides, and zero stray instantiations."""

    def test_singletons_and_dependency_overrides(self):
        self.assertIs(get_vector_store(), get_vector_store())
        self.assertIs(get_embedding_manager(), get_embedding_manager())
        self.assertIs(get_generation_manager(), get_generation_manager())

        fake_embedder = MagicMock()
        fake_embedder.generate_embedding = AsyncMock(return_value=[0.1, 0.2, 0.3])
        fake_store = MagicMock()
        fake_store.search = AsyncMock(return_value=[])
        fake_gen = MagicMock()

        app.dependency_overrides[get_embedding_manager] = lambda: fake_embedder
        app.dependency_overrides[get_vector_store] = lambda: fake_store
        app.dependency_overrides[get_generation_manager] = lambda: fake_gen
        try:
            with TestClient(app) as client:
                resp = client.post("/api/v1/rag/search", json={"query": "học phí k68"})
            self.assertEqual(resp.status_code, 200)
            fake_embedder.generate_embedding.assert_awaited_once()
            fake_store.search.assert_awaited_once()
        finally:
            app.dependency_overrides.clear()

    def test_no_direct_provider_instantiation_outside_providers_module(self):
        src_root = Path(__file__).resolve().parent.parent / "src" / "api"
        allowed = (src_root / "core" / "providers.py").resolve()
        offenders: list[str] = []

        for py_file in src_root.rglob("*.py"):
            if py_file.resolve() == allowed:
                continue
            text = py_file.read_text(encoding="utf-8")
            for needle in ("QdrantVectorStore(", "EmbeddingManager(", "GenerationManager("):
                if needle in text:
                    offenders.append(f"{py_file.relative_to(src_root)}: {needle}")

        self.assertEqual(offenders, [], f"Direct provider instantiation found outside core/providers.py: {offenders}")


class TestCloseProviders(unittest.IsolatedAsyncioTestCase):
    async def test_close_providers_is_safe_when_unused(self):
        get_vector_store.cache_clear()
        await close_providers()
        self.assertEqual(get_vector_store.cache_info().currsize, 0)


if __name__ == "__main__":
    unittest.main()
