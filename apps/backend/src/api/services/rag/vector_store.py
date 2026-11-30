import logging
from typing import Any
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from api.core.config import settings

logger = logging.getLogger("huce_kms.rag.vector_store")


class QdrantVectorStore:
    """Manages document chunk vector indexing and retrieval via Qdrant."""

    def __init__(
        self,
        collection_name: str = settings.QDRANT_COLLECTION_NAME,
        vector_dimension: int = settings.VECTOR_DIMENSION,
    ):
        self.collection_name = collection_name
        self.vector_dimension = vector_dimension
        self._client: AsyncQdrantClient | None = None

    def get_client(self) -> AsyncQdrantClient:
        """Get or initialize AsyncQdrantClient instance."""
        if self._client is None:
            api_key = settings.QDRANT_API_KEY if settings.QDRANT_API_KEY else None
            self._client = AsyncQdrantClient(
                url=f"http://{settings.QDRANT_HOST}:{settings.QDRANT_PORT}",
                api_key=api_key,
                https=False,
                check_compatibility=False,
            )
        return self._client

    async def ensure_collection(self) -> None:
        """Verify that the target collection exists, or create it with Cosine distance."""
        client = self.get_client()
        collections_response = await client.get_collections()
        existing = [c.name for c in collections_response.collections]

        if self.collection_name not in existing:
            await client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.vector_dimension,
                    distance=Distance.COSINE,
                ),
            )
            logger.info("Created Qdrant collection: '%s' (dim=%d)", self.collection_name, self.vector_dimension)

    async def upsert_chunks(
        self,
        chunks: list[dict[str, Any]],
        embeddings: list[list[float]],
    ) -> None:
        """Upsert a batch of chunk vectors and metadata payloads into Qdrant."""
        if not chunks or not embeddings:
            return

        await self.ensure_collection()
        client = self.get_client()

        points = [
            PointStruct(
                id=str(chunk["id"]),
                vector=vector,
                payload={
                    "document_id": str(chunk["document_id"]),
                    "title": chunk.get("title", ""),
                    "category_id": str(chunk["category_id"]) if chunk.get("category_id") else None,
                    "chunk_index": chunk["chunk_index"],
                    "page_number": chunk.get("page_start", chunk.get("page_number", 1)),
                    "page_start": chunk.get("page_start", chunk.get("page_number", 1)),
                    "page_end": chunk.get("page_end", chunk.get("page_number", 1)),
                    "context": chunk.get("context", ""),
                    "metadata": chunk.get("metadata", {}),
                    "is_deprecated": bool(chunk.get("is_deprecated", (chunk.get("metadata") or {}).get("is_deprecated", False))),
                    "content_hash": chunk.get("content_hash"),
                    "content": chunk["content"],
                },
            )
            for chunk, vector in zip(chunks, embeddings, strict=True)
        ]

        await client.upsert(
            collection_name=self.collection_name,
            points=points,
        )
        logger.info("Upserted %d points to Qdrant collection '%s'", len(points), self.collection_name)

    async def delete_by_document_id(self, document_id: Any) -> None:
        """Delete all points associated with a specific document."""
        await self.ensure_collection()
        client = self.get_client()

        await client.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="document_id",
                        match=MatchValue(value=str(document_id)),
                    )
                ]
            ),
        )
        logger.info("Deleted Qdrant points for document_id=%s", document_id)

    async def update_payload_by_document_id(
        self, document_id: Any, payload: dict[str, Any]
    ) -> None:
        """Update metadata payload of all chunks belonging to a document without re-embedding."""
        if not payload:
            return

        # Ensure UUID fields in payload are converted to string for Qdrant compatibility
        sanitized_payload = {
            k: str(v) if hasattr(v, "hex") else v for k, v in payload.items()
        }

        await self.ensure_collection()
        client = self.get_client()

        await client.set_payload(
            collection_name=self.collection_name,
            payload=sanitized_payload,
            points=Filter(
                must=[
                    FieldCondition(
                        key="document_id",
                        match=MatchValue(value=str(document_id)),
                    )
                ]
            ),
        )
        logger.info(
            "Updated Qdrant payload for document_id=%s: %s",
            document_id,
            list(payload.keys()),
        )

    async def update_metadata_by_document_id(
        self,
        document_id: Any,
        metadata_updates: dict[str, Any] | None = None,
        delete_keys: list[str] | None = None,
    ) -> None:
        """Update or delete nested `metadata.<key>` fields in Qdrant without overwriting other payload keys."""
        if not metadata_updates and not delete_keys:
            return

        await self.ensure_collection()
        client = self.get_client()
        doc_filter = Filter(
            must=[
                FieldCondition(
                    key="document_id",
                    match=MatchValue(value=str(document_id)),
                )
            ]
        )

        if metadata_updates:
            sanitized = {
                k: str(v) if hasattr(v, "hex") else v for k, v in metadata_updates.items()
            }
            await client.set_payload(
                collection_name=self.collection_name,
                payload=sanitized,
                points=doc_filter,
                key="metadata",
            )

        if delete_keys:
            nested_keys = [f"metadata.{k}" for k in delete_keys]
            await client.delete_payload(
                collection_name=self.collection_name,
                keys=nested_keys,
                points=doc_filter,
            )

        logger.info(
            "Synced Qdrant nested metadata for document_id=%s (set=%s, delete=%s)",
            document_id,
            list((metadata_updates or {}).keys()),
            list(delete_keys or []),
        )

    async def get_vectors_by_document_id(self, document_id: Any) -> dict[str, list[float]]:
        """Fetch existing {content_hash: vector} pairs for a document to avoid re-embedding unchanged chunks."""
        await self.ensure_collection()
        client = self.get_client()
        doc_filter = Filter(
            must=[
                FieldCondition(
                    key="document_id",
                    match=MatchValue(value=str(document_id)),
                )
            ]
        )

        reusable: dict[str, list[float]] = {}
        offset: Any = None
        while True:
            records, next_offset = await client.scroll(
                collection_name=self.collection_name,
                scroll_filter=doc_filter,
                limit=500,
                offset=offset,
                with_payload=["content_hash"],
                with_vectors=True,
            )
            for rec in records:
                payload = rec.payload or {}
                c_hash = payload.get("content_hash")
                vec = rec.vector
                if (
                    isinstance(c_hash, str)
                    and c_hash
                    and isinstance(vec, list)
                    and len(vec) == self.vector_dimension
                ):
                    reusable[c_hash] = vec
            if next_offset is None or not records:
                break
            offset = next_offset
        return reusable

    async def search(
        self,
        query_vector: list[float],
        limit: int = 5,
        category_id: Any | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Search similar document chunks by vector similarity and optional metadata filters."""
        await self.ensure_collection()
        client = self.get_client()

        must_conditions: list[FieldCondition] = []
        if category_id is not None:
            must_conditions.append(
                FieldCondition(
                    key="category_id",
                    match=MatchValue(value=str(category_id)),
                )
            )
        if metadata_filters:
            for meta_key, meta_val in metadata_filters.items():
                if meta_val is not None:
                    must_conditions.append(
                        FieldCondition(
                            key=f"metadata.{meta_key}",
                            match=MatchValue(value=meta_val),
                        )
                    )

        query_filter = Filter(must=must_conditions) if must_conditions else None

        results = await client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
        )

        scored_points = []
        for pt in results.points:
            scored_points.append({
                "id": str(pt.id),
                "score": pt.score,
                "payload": pt.payload or {},
            })

        return scored_points

    async def close(self) -> None:
        """Close Qdrant client connection if open."""
        if self._client is not None:
            await self._client.close()
            self._client = None
