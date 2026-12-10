from typing import Any

from athena.kg.schemas import EntityType, KGEdge, KGNode, PaperNode, RelationshipType

NEO4J_SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE CONSTRAINT entity_id_unique IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT paper_doi_unique IF NOT EXISTS FOR (p:Paper) REQUIRE p.doi IS UNIQUE",
    "CREATE INDEX entity_canonical_name IF NOT EXISTS FOR (e:Entity) ON (e.canonical_name)",
    (
        "CREATE FULLTEXT INDEX entity_search_idx IF NOT EXISTS "
        "FOR (e:Entity) ON EACH [e.canonical_name, e.aliases, e.description]"
    ),
)

_ALLOWED_NODE_LABELS = {t.value for t in EntityType}
_ALLOWED_REL_TYPES = {r.value for r in RelationshipType}


def build_upsert_node_cypher(entity_type: EntityType) -> str:
    """Return an idempotent Cypher MERGE query for a validated EntityType label."""
    label = entity_type.value
    if label not in _ALLOWED_NODE_LABELS:
        raise ValueError(f"Unsupported entity label: {label}")
    paper_set = ""
    if entity_type == EntityType.PAPER:
        paper_set = """,
        e.document_id = $document_id,
        e.doi = $doi,
        e.title = $title,
        e.publication_year = $publication_year,
        e.ingested = $ingested"""
    return f"""
    MERGE (e:Entity {{id: $id}})
    SET e:{label},
        e.entity_type = $entity_type,
        e.canonical_name = $canonical_name,
        e.description = $description,
        e.aliases = $aliases,
        e.metadata_json = $metadata_json,
        e.created_at = coalesce(e.created_at, datetime($created_at)),
        e.updated_at = datetime($updated_at){paper_set}
    RETURN e.id AS id
    """.strip()


def build_upsert_edge_cypher(relationship_type: RelationshipType) -> str:
    """Return an idempotent Cypher MERGE query for a validated RelationshipType."""
    rel = relationship_type.value
    if rel not in _ALLOWED_REL_TYPES:
        raise ValueError(f"Unsupported relationship type: {rel}")
    return f"""
    MATCH (src:Entity {{id: $source_id}})
    MATCH (dst:Entity {{id: $target_id}})
    MERGE (src)-[r:{rel} {{id: $id}}]->(dst)
    SET r.relationship_type = $relationship_type,
        r.source_document_id = $source_document_id,
        r.supporting_evidence = $supporting_evidence,
        r.page_number = $page_number,
        r.section = $section,
        r.confidence = $confidence,
        r.is_inferred = $is_inferred,
        r.extraction_method = $extraction_method,
        r.citation_purpose = $citation_purpose,
        r.citation_marker = $citation_marker,
        r.created_at = coalesce(r.created_at, datetime($created_at))
    RETURN r.id AS id
    """.strip()


class Neo4jStorage:
    """Async Neo4j driver wrapper for schema setup, node/edge persistence, and health checks."""

    def __init__(self, uri: str, user: str, password: str) -> None:
        self._uri = uri
        self._user = user
        self._password = password
        self._driver: Any = None

    def _ensure_driver(self) -> Any:
        if self._driver is None:
            from neo4j import AsyncGraphDatabase

            self._driver = AsyncGraphDatabase.driver(
                self._uri, auth=(self._user, self._password)
            )
        return self._driver

    async def initialize_schema(self) -> None:
        """Apply constraints and fulltext indexes idempotently."""
        driver = self._ensure_driver()
        async with driver.session() as session:
            for statement in NEO4J_SCHEMA_STATEMENTS:
                await session.run(statement)

    async def health_check(self) -> bool:
        """Verify Neo4j connectivity via driver.verify_connectivity()."""
        driver = self._ensure_driver()
        await driver.verify_connectivity()
        return True

    async def upsert_node(self, node: KGNode) -> str:
        """Persist or update a KGNode (or PaperNode) idempotently."""
        import json

        driver = self._ensure_driver()
        cypher = build_upsert_node_cypher(node.entity_type)
        metadata = dict(node.metadata)
        if isinstance(node, PaperNode):
            metadata.update(
                {
                    "document_id": node.document_id,
                    "doi": node.doi,
                    "arxiv_id": node.arxiv_id,
                    "semantic_scholar_id": node.semantic_scholar_id,
                    "title": node.title,
                    "abstract": node.abstract,
                    "publication_year": node.publication_year,
                    "venue": node.venue,
                    "ingested": node.ingested,
                    "key_contributions": node.key_contributions,
                }
            )
        params: dict[str, Any] = {
            "id": node.id,
            "entity_type": node.entity_type.value,
            "canonical_name": node.canonical_name,
            "description": node.description,
            "aliases": node.aliases,
            "metadata_json": json.dumps(metadata),
            "created_at": node.created_at.isoformat(),
            "updated_at": node.updated_at.isoformat(),
        }
        if isinstance(node, PaperNode):
            params.update(
                {
                    "document_id": node.document_id,
                    "doi": node.doi,
                    "title": node.title,
                    "publication_year": node.publication_year,
                    "ingested": node.ingested,
                }
            )
        elif node.entity_type == EntityType.PAPER:
            params.update(
                {
                    "document_id": metadata.get("document_id"),
                    "doi": metadata.get("doi"),
                    "title": metadata.get("title", node.canonical_name),
                    "publication_year": metadata.get("publication_year"),
                    "ingested": bool(metadata.get("ingested", False)),
                }
            )
        async with driver.session() as session:
            result = await session.run(cypher, params)
            record = await result.single()
            return str(record["id"])

    async def upsert_edge(self, edge: KGEdge) -> str:
        """Persist a validated KGEdge with mandatory evidence metadata."""
        driver = self._ensure_driver()
        cypher = build_upsert_edge_cypher(edge.relationship_type)
        params = {
            "id": edge.id,
            "source_id": edge.source_id,
            "target_id": edge.target_id,
            "relationship_type": edge.relationship_type.value,
            "source_document_id": edge.source_document_id,
            "supporting_evidence": edge.supporting_evidence,
            "page_number": edge.page_number,
            "section": edge.section,
            "confidence": edge.confidence,
            "is_inferred": edge.is_inferred,
            "extraction_method": edge.extraction_method,
            "citation_purpose": edge.citation_purpose.value if edge.citation_purpose else None,
            "citation_marker": edge.citation_marker,
            "created_at": edge.created_at.isoformat(),
        }
        async with driver.session() as session:
            result = await session.run(cypher, params)
            record = await result.single()
            return str(record["id"])

    async def close(self) -> None:
        """Close the Neo4j async driver."""
        if self._driver is not None:
            await self._driver.close()
            self._driver = None
