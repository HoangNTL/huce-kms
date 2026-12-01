"""Process-wide lazily initialized AI & Vector Store provider singletons (composition root)."""

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from api.services.ai.managers.embedding_manager import EmbeddingManager
    from api.services.ai.managers.generation_manager import GenerationManager
    from api.services.rag.vector_store import QdrantVectorStore


@lru_cache(maxsize=1)
def get_generation_manager() -> "GenerationManager":
    """Return process-wide singleton GenerationManager."""
    from api.services.ai.managers.generation_manager import GenerationManager

    return GenerationManager()


@lru_cache(maxsize=1)
def get_embedding_manager() -> "EmbeddingManager":
    """Return process-wide singleton EmbeddingManager (shares query LRU+TTL cache)."""
    from api.services.ai.managers.embedding_manager import EmbeddingManager

    return EmbeddingManager()


@lru_cache(maxsize=1)
def get_vector_store() -> "QdrantVectorStore":
    """Return process-wide singleton QdrantVectorStore."""
    from api.services.rag.vector_store import QdrantVectorStore

    return QdrantVectorStore()


async def close_providers() -> None:
    """Close shared provider clients during application shutdown."""
    if get_vector_store.cache_info().currsize > 0:
        await get_vector_store().close()
