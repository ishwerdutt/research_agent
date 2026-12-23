"""Shared atomic JSON snapshot persistence and ingestion dependency wiring for InMemoryKGStore."""

import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any

from athena.kg.config import KGConfig
from athena.kg.extraction import (
    StructuredEntityExtractor,
    StructuredRelationshipExtractor,
)
from athena.kg.parsing import DocumentIngestionLoader, GrobidClient
from athena.kg.resolution import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationResolver,
    EntityResolver,
)
from athena.kg.schemas import KGEdge, KGNode, PaperNode
from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.validation import EvidenceValidator
from athena.kg.workflow import IngestionDependencies
from athena.research.models import DocumentChunk

logger = logging.getLogger(__name__)


def load_kg_snapshot(store: InMemoryKGStore, snapshot_path: Path) -> int:
    """Load persisted JSON snapshot into store, logging and skipping malformed records.

    Returns the number of skipped/invalid records.
    """
    if not snapshot_path.is_file():
        return 0
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read KG snapshot %s: %s", snapshot_path, exc)
        return 1
    if not isinstance(data, dict):
        logger.warning("KG snapshot %s root is not a JSON object; ignoring.", snapshot_path)
        return 1

    skipped = 0
    raw_nodes = data.get("nodes")
    if isinstance(raw_nodes, list):
        for raw_node in raw_nodes:
            try:
                if raw_node.get("entity_type") == "Paper":
                    if not str(raw_node.get("title") or "").strip():
                        raw_node = {
                            **raw_node,
                            "title": raw_node.get("canonical_name") or "Untitled Paper",
                        }
                    node: KGNode = PaperNode.model_validate(raw_node)
                else:
                    node = KGNode.model_validate(raw_node)
                store.nodes[node.id] = node
            except Exception as exc:
                skipped += 1
                logger.warning("Skipping invalid node in KG snapshot %s: %s", snapshot_path, exc)

    raw_edges = data.get("edges")
    if isinstance(raw_edges, list):
        for raw_edge in raw_edges:
            try:
                edge = KGEdge.model_validate(raw_edge)
                if edge.source_id not in store.nodes or edge.target_id not in store.nodes:
                    skipped += 1
                    logger.warning(
                        "Skipping dangling edge %s in KG snapshot %s", edge.id, snapshot_path
                    )
                    continue
                store.edges[edge.id] = edge
            except Exception as exc:
                skipped += 1
                logger.warning("Skipping invalid edge in KG snapshot %s: %s", snapshot_path, exc)

    raw_docs = data.get("documents", {})
    if isinstance(raw_docs, dict):
        store.documents = dict(raw_docs)
    raw_merges = data.get("pending_merges", {})
    if isinstance(raw_merges, dict):
        store.pending_merges = dict(raw_merges)
    raw_cache = data.get("metadata_cache", {})
    if isinstance(raw_cache, dict):
        store.metadata_cache = dict(raw_cache)

    raw_chunks_by_doc = data.get("chunks_by_doc", {})
    if isinstance(raw_chunks_by_doc, dict):
        for doc_id, raw_chunks in raw_chunks_by_doc.items():
            if not isinstance(raw_chunks, list):
                continue
            parsed_chunks: list[DocumentChunk] = []
            for raw_chunk in raw_chunks:
                try:
                    parsed_chunks.append(DocumentChunk.model_validate(raw_chunk))
                except Exception as exc:
                    skipped += 1
                    logger.warning(
                        "Skipping invalid chunk for doc %s in KG snapshot %s: %s",
                        doc_id,
                        snapshot_path,
                        exc,
                    )
            store.chunks_by_doc[doc_id] = parsed_chunks

    return skipped


def build_snapshot_payload(store: InMemoryKGStore) -> dict[str, Any]:
    """Capture a JSON-serializable snapshot payload on the owning thread."""
    return {
        "schema_version": 2,
        "nodes": [n.model_dump(mode="json") for n in store.nodes.values()],
        "edges": [e.model_dump(mode="json") for e in store.edges.values()],
        "documents": dict(store.documents),
        "chunks_by_doc": {
            doc_id: [c.model_dump(mode="json") for c in chunks]
            for doc_id, chunks in store.chunks_by_doc.items()
        },
        "pending_merges": dict(store.pending_merges),
        "metadata_cache": dict(store.metadata_cache),
    }


def write_snapshot_payload(payload: dict[str, Any], snapshot_path: Path) -> None:
    """Atomically write a pre-captured snapshot payload via temp file + os.replace()."""
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload)
    fd, tmp_name = tempfile.mkstemp(
        dir=snapshot_path.parent,
        prefix=f".{snapshot_path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, snapshot_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_kg_snapshot(store: InMemoryKGStore, snapshot_path: Path) -> None:
    """Atomically persist InMemoryKGStore state to JSON via temp file + os.replace()."""
    write_snapshot_payload(build_snapshot_payload(store), snapshot_path)


def build_ingestion_dependencies(
    *,
    store: InMemoryKGStore,
    kg_config: KGConfig,
    llm: Any,
    http_client: object | None = None,
    on_chunk_progress: Any | None = None,
) -> IngestionDependencies:
    """Construct the shared IngestionDependencies bundle for API and Engine KG pipelines."""
    grobid = GrobidClient(kg_config.grobid_url) if kg_config.use_grobid else None
    loader = DocumentIngestionLoader(
        grobid_client=grobid, use_grobid=kg_config.use_grobid
    )
    return IngestionDependencies(
        loader=loader,
        entity_extractor=StructuredEntityExtractor(llm),
        relationship_extractor=StructuredRelationshipExtractor(llm),
        entity_resolver=EntityResolver(catalog=store, llm=llm),
        citation_resolver=CitationResolver(
            paper_lookup=store,
            metadata_client=AcademicMetadataClient(
                s2_api_key=kg_config.semantic_scholar_api_key,
                crossref_mailto=kg_config.crossref_mailto,
                cache=store,
                http_client=http_client,  # type: ignore[arg-type]
            ),
            purpose_classifier=CitationPurposeClassifier(llm=llm),
        ),
        evidence_validator=EvidenceValidator(),
        persister=store,
        max_chunks=kg_config.max_chunks,
        on_chunk_progress=on_chunk_progress,
    )
