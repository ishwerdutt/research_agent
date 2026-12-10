from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QdrantCollectionSpec:
    """Declarative specification for a Qdrant vector collection."""

    name: str
    distance: str = "Cosine"
    payload_indexes: tuple[tuple[str, str], ...] = ()


QDRANT_COLLECTION_SPECS: tuple[QdrantCollectionSpec, ...] = (
    QdrantCollectionSpec(
        name="paper_chunks",
        distance="Cosine",
        payload_indexes=(
            ("document_id", "keyword"),
            ("neo4j_paper_id", "keyword"),
            ("page_number", "integer"),
            ("section", "keyword"),
        ),
    ),
    QdrantCollectionSpec(
        name="entity_aliases",
        distance="Cosine",
        payload_indexes=(
            ("neo4j_entity_id", "keyword"),
            ("entity_type", "keyword"),
        ),
    ),
)


class QdrantStorage:
    """Async Qdrant client wrapper for chunk and entity-alias vector collections."""

    def __init__(self, url: str, vector_size: int) -> None:
        if vector_size <= 0:
            raise ValueError("vector_size must be positive")
        self._url = url
        self._vector_size = vector_size
        self._client: Any = None

    def _ensure_client(self) -> Any:
        if self._client is None:
            from qdrant_client import AsyncQdrantClient

            self._client = AsyncQdrantClient(url=self._url)
        return self._client

    async def initialize_schema(self) -> None:
        """Create missing Qdrant collections and payload indexes idempotently."""
        from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

        client = self._ensure_client()
        existing = {col.name for col in (await client.get_collections()).collections}

        schema_type_map = {
            "keyword": PayloadSchemaType.KEYWORD,
            "integer": PayloadSchemaType.INTEGER,
        }

        for spec in QDRANT_COLLECTION_SPECS:
            if spec.name not in existing:
                await client.create_collection(
                    collection_name=spec.name,
                    vectors_config=VectorParams(
                        size=self._vector_size,
                        distance=Distance.COSINE,
                    ),
                )
            for field_name, field_type in spec.payload_indexes:
                await client.create_payload_index(
                    collection_name=spec.name,
                    field_name=field_name,
                    field_schema=schema_type_map[field_type],
                )

    async def health_check(self) -> bool:
        """Verify Qdrant responds to collection listing."""
        client = self._ensure_client()
        await client.get_collections()
        return True

    async def close(self) -> None:
        """Close the async Qdrant client."""
        if self._client is not None:
            await self._client.close()
            self._client = None
