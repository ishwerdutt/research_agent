import subprocess
import sys

from athena.kg.schemas import EntityType, RelationshipType
from athena.kg.storage import (
    NEO4J_SCHEMA_STATEMENTS,
    POSTGRES_DDL_STATEMENTS,
    QDRANT_COLLECTION_SPECS,
    build_upsert_edge_cypher,
    build_upsert_node_cypher,
)


def test_postgres_ddl_covers_all_required_tables() -> None:
    joined = "\n".join(POSTGRES_DDL_STATEMENTS)
    for table in (
        "collections",
        "documents",
        "document_collections",
        "ingestion_jobs",
        "ingestion_events",
        "pending_entity_merges",
        "external_metadata_cache",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in joined


def test_neo4j_schema_and_cypher_builders() -> None:
    joined = "\n".join(NEO4J_SCHEMA_STATEMENTS)
    assert "entity_id_unique" in joined
    assert "paper_doi_unique" in joined
    assert "entity_search_idx" in joined

    paper_cypher = build_upsert_node_cypher(EntityType.PAPER)
    assert "SET e:Paper" in paper_cypher
    assert "e.ingested = $ingested" in paper_cypher
    assert "e.doi = $doi" in paper_cypher

    concept_cypher = build_upsert_node_cypher(EntityType.CONCEPT)
    assert "SET e:Concept" in concept_cypher
    assert "e.ingested" not in concept_cypher

    cites_cypher = build_upsert_edge_cypher(RelationshipType.CITES)
    assert "MERGE (src)-[r:CITES {id: $id}]->(dst)" in cites_cypher
    assert "r.supporting_evidence = $supporting_evidence" in cites_cypher
    assert "r.citation_purpose = $citation_purpose" in cites_cypher


def test_qdrant_collection_specs() -> None:
    by_name = {spec.name: spec for spec in QDRANT_COLLECTION_SPECS}
    assert set(by_name) == {"paper_chunks", "entity_aliases"}
    chunk_fields = {name for name, _ in by_name["paper_chunks"].payload_indexes}
    assert {"document_id", "neo4j_paper_id", "page_number", "section"} == chunk_fields


def test_kg_package_never_imports_pyside6() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, athena.kg, athena.kg.storage; "
            "assert not any(m.startswith('PySide6') for m in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
