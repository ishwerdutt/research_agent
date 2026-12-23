import asyncio
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, interrupt

from athena.kg.extraction import is_extractable_chunk
from athena.kg.resolution import PendingMergeItem, ResolvedEntity, normalize_entity_name
from athena.kg.schemas import (
    EntityType,
    ExtractedEntity,
    KGEdge,
    KGNode,
    PaperNode,
    RelationshipType,
)
from athena.kg.workflow.state import IngestionDependencies, IngestionState


def route_after_entity_resolution(state: IngestionState) -> str:
    """Route to human_merge_gate if any ambiguous entity merges require approval."""
    if state.get("pending_merges"):
        return "human_merge_gate"
    return "citation_resolver"


def _dedupe_edges(edges: list[KGEdge]) -> list[KGEdge]:
    """Deduplicate identical provenance-scoped edges produced across overlapping chunks."""
    seen: set[tuple[str, str, RelationshipType, int | None, str]] = set()
    unique: list[KGEdge] = []
    for edge in edges:
        key = (
            edge.source_id,
            edge.target_id,
            edge.relationship_type,
            edge.page_number,
            edge.supporting_evidence,
        )
        if key not in seen:
            seen.add(key)
            unique.append(edge)
    return unique


def _apply_merge_decisions(
    resolved_entities: list[ResolvedEntity],
    pending_merges: list[PendingMergeItem],
    name_to_entity_id: dict[str, str],
    decisions: dict[str, str],
) -> tuple[list[ResolvedEntity], dict[str, str]]:
    """Apply HITL merge decisions onto provisional entities and name->ID mappings."""
    merge_by_name = {m.candidate_name.strip().lower(): m for m in pending_merges}
    updated_entities: list[ResolvedEntity] = []
    updated_map = dict(name_to_entity_id)

    for entity in resolved_entities:
        pending = merge_by_name.get(entity.canonical_name.strip().lower())
        if pending is None:
            updated_entities.append(entity)
            continue

        decision = decisions.get(pending.merge_id, "rejected_new_entity")
        if decision == "approved_merge":
            old_id = entity.entity_id
            new_id = pending.target_neo4j_id
            updated = entity.model_copy(
                update={
                    "entity_id": new_id,
                    "canonical_name": pending.target_canonical_name,
                    "aliases": list(dict.fromkeys([*entity.aliases, entity.canonical_name])),
                    "action": "merge_existing",
                }
            )
            updated_entities.append(updated)
            for k, v in list(updated_map.items()):
                if v == old_id:
                    updated_map[k] = new_id
        else:
            updated_entities.append(entity)

    return updated_entities, updated_map


def build_ingestion_graph(
    deps: IngestionDependencies,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
) -> Any:
    """Construct and compile the 9-stage LangGraph document ingestion workflow."""
    retry_policy = RetryPolicy(max_attempts=3, backoff_factor=2.0)

    async def document_loader(state: IngestionState) -> dict[str, Any]:
        bundle = await deps.loader.load(
            state["file_path"], document_id=state["document_id"]
        )
        chunks = list(bundle.chunks)
        warnings = list(bundle.parser_warnings)
        if deps.max_chunks is not None and len(chunks) > deps.max_chunks:
            warnings.append(
                f"LLM extraction capped at max_chunks={deps.max_chunks} (all {len(chunks)} chunks kept for BM25 retrieval)."
            )
        return {
            "sha256": bundle.paper.sha256,
            "pages": bundle.paper.pages,
            "sections": bundle.paper.sections,
            "chunks": chunks,
            "paper_metadata": bundle.metadata,
            "raw_references": bundle.references,
            "inline_contexts": bundle.citation_contexts,
            "parser_warnings": warnings,
            "stage_history": [*state.get("stage_history", []), "document_loader"],
        }

    async def metadata_extractor(state: IngestionState) -> dict[str, Any]:
        meta = state.get("paper_metadata")
        if meta is None:
            raise ValueError("paper_metadata missing after document_loader")
        cleaned_title = " ".join(meta.title.split())
        cleaned_authors = [" ".join(a.split()) for a in meta.authors if a.strip()]
        updated = meta.model_copy(
            update={"title": cleaned_title, "authors": cleaned_authors}
        )
        return {
            "paper_metadata": updated,
            "stage_history": [*state.get("stage_history", []), "metadata_extractor"],
        }

    async def reference_extractor(state: IngestionState) -> dict[str, Any]:
        refs = state.get("raw_references", [])
        contexts = state.get("inline_contexts", [])
        return {
            "raw_references": refs,
            "inline_contexts": contexts,
            "stage_history": [*state.get("stage_history", []), "reference_extractor"],
        }

    async def entity_extractor(state: IngestionState) -> dict[str, Any]:
        meta = state["paper_metadata"]
        title = meta.title if meta else "Untitled Paper"
        job_id = str(state.get("job_id") or "")

        async def _progress(done: int, total: int) -> None:
            if deps.on_chunk_progress is not None and job_id:
                await deps.on_chunk_progress(job_id, "entity_extractor", done, total)

        extract_chunks = [c for c in state.get("chunks", []) if is_extractable_chunk(c)]
        if deps.max_chunks is not None:
            extract_chunks = extract_chunks[: deps.max_chunks]
        entities = await deps.entity_extractor.extract_from_chunks(
            extract_chunks,
            paper_title=title,
            on_progress=_progress if deps.on_chunk_progress is not None else None,
        )
        return {
            "extracted_entities": entities,
            "stage_history": [*state.get("stage_history", []), "entity_extractor"],
        }

    async def relationship_extractor(state: IngestionState) -> dict[str, Any]:
        meta = state["paper_metadata"]
        title = meta.title if meta else "Untitled Paper"
        job_id = str(state.get("job_id") or "")
        entities = state.get("extracted_entities", [])
        chunks = state.get("chunks", [])
        total = len(chunks)
        completed = 0
        semaphore = asyncio.Semaphore(6)

        async def _extract_chunk_rels(chunk: Any) -> list[Any]:
            nonlocal completed
            rels: list[Any] = []
            if is_extractable_chunk(chunk):
                chunk_entities = [
                    e
                    for e in entities
                    if e.source_page == chunk.page_number and e.source_section == chunk.section
                ]
                if len(chunk_entities) >= 2:
                    async with semaphore:
                        rels = await deps.relationship_extractor.extract_from_chunk(
                            chunk, paper_title=title, entities=chunk_entities
                        )
            completed += 1
            if deps.on_chunk_progress is not None and job_id:
                await deps.on_chunk_progress(job_id, "relationship_extractor", completed, total)
            return rels

        batches = await asyncio.gather(*(_extract_chunk_rels(chunk) for chunk in chunks))
        relationships = [rel for batch in batches for rel in batch]

        return {
            "extracted_relationships": relationships,
            "stage_history": [*state.get("stage_history", []), "relationship_extractor"],
        }

    async def entity_resolver(state: IngestionState) -> dict[str, Any]:
        entities = state.get("extracted_entities", [])
        page_texts = [p.text for p in state.get("pages", [])]
        resolution = await deps.entity_resolver.resolve_batch(
            entities, document_texts=page_texts
        )
        return {
            "resolved_entities": resolution.resolved_entities,
            "pending_merges": resolution.pending_merges,
            "name_to_entity_id": resolution.name_to_entity_id,
            "stage_history": [*state.get("stage_history", []), "entity_resolver"],
        }

    async def human_merge_gate(state: IngestionState) -> dict[str, Any]:
        pending = state.get("pending_merges", [])
        payload = {
            "job_id": state.get("job_id"),
            "document_id": state["document_id"],
            "pending_merges": [m.model_dump(mode="json") for m in pending],
        }
        decisions_raw = interrupt(payload)
        decisions = decisions_raw if isinstance(decisions_raw, dict) else {}
        updated_entities, updated_map = _apply_merge_decisions(
            state.get("resolved_entities", []),
            pending,
            state.get("name_to_entity_id", {}),
            decisions,
        )
        return {
            "merge_decisions": decisions,
            "resolved_entities": updated_entities,
            "name_to_entity_id": updated_map,
            "pending_merges": [],
            "stage_history": [*state.get("stage_history", []), "human_merge_gate"],
        }

    async def citation_resolver(state: IngestionState) -> dict[str, Any]:
        meta = state["paper_metadata"]
        title = meta.title if meta else "Untitled Paper"
        resolved = await deps.citation_resolver.resolve_citations(
            citing_title=title,
            references=state.get("raw_references", []),
            inline_contexts=state.get("inline_contexts", []),
        )
        return {
            "resolved_citations": resolved,
            "stage_history": [*state.get("stage_history", []), "citation_resolver"],
        }

    async def evidence_validator(state: IngestionState) -> dict[str, Any]:
        # Build lookup including resolved aliases so validator recognizes merged entities
        validation_entities: list[ExtractedEntity] = list(state.get("extracted_entities", []))
        for res_ent in state.get("resolved_entities", []):
            validation_entities.append(
                ExtractedEntity(
                    canonical_name=res_ent.canonical_name,
                    entity_type=res_ent.entity_type,
                    aliases=res_ent.aliases,
                    source_text=res_ent.source_text,
                    source_page=res_ent.source_page,
                    source_section=res_ent.source_section,
                )
            )
        result = deps.evidence_validator.validate(
            state.get("extracted_relationships", []),
            entities=validation_entities,
            pages=state.get("pages", []),
        )
        return {
            "validated_relationships": result.validated,
            "rejected_relationships": result.rejected,
            "stage_history": [*state.get("stage_history", []), "evidence_validator"],
        }

    async def graph_persister(state: IngestionState) -> dict[str, Any]:
        meta = state["paper_metadata"]
        assert meta is not None
        doc_id = state["document_id"]
        paper_node_id = state.get("persisted_paper_id") or f"paper:{doc_id}"

        paper_node = PaperNode(
            id=paper_node_id,
            document_id=doc_id,
            canonical_name=meta.title,
            title=meta.title,
            abstract=meta.abstract,
            doi=meta.doi,
            publication_year=meta.publication_year,
            venue=meta.venue,
            ingested=True,
            metadata={"authors": meta.authors, "sha256": state.get("sha256", "")},
        )

        # Build KGNodes (or PaperNodes for extracted Paper entities), merging self-mentions into paper_node_id
        active_title_norm = normalize_entity_name(meta.title)
        self_paper_entity_ids: set[str] = set()
        entity_nodes: dict[str, KGNode] = {}
        for res in state.get("resolved_entities", []):
            if (
                res.entity_type == EntityType.PAPER
                and normalize_entity_name(res.canonical_name) == active_title_norm
            ):
                self_paper_entity_ids.add(res.entity_id)
                continue
            if res.entity_type == EntityType.PAPER:
                entity_nodes[res.entity_id] = PaperNode(
                    id=res.entity_id,
                    canonical_name=res.canonical_name,
                    title=res.canonical_name,
                    description=res.description,
                    aliases=res.aliases,
                    ingested=False,
                )
            else:
                entity_nodes[res.entity_id] = KGNode(
                    id=res.entity_id,
                    entity_type=res.entity_type,
                    canonical_name=res.canonical_name,
                    description=res.description,
                    aliases=res.aliases,
                )

        edges: list[KGEdge] = []
        for author_name in meta.authors:
            author_id = f"researcher:{normalize_entity_name(author_name).replace(' ', '_')}"
            entity_nodes.setdefault(
                author_id,
                KGNode(
                    id=author_id,
                    entity_type=EntityType.RESEARCHER,
                    canonical_name=author_name,
                ),
            )
            edges.append(
                KGEdge(
                    id=str(uuid4()),
                    source_id=paper_node_id,
                    target_id=author_id,
                    relationship_type=RelationshipType.AUTHORED_BY,
                    source_document_id=doc_id,
                    supporting_evidence=f"Listed author on paper '{meta.title}': {author_name}",
                    page_number=1,
                    section="Header",
                    confidence=1.0,
                    is_inferred=False,
                    extraction_method=meta.extraction_source,
                )
            )

        # Map validated semantic relationships onto resolved entity IDs
        name_map = state.get("name_to_entity_id", {})
        for rel in state.get("validated_relationships", []):
            src_id = name_map.get(rel.source_entity.strip().lower())
            dst_id = name_map.get(rel.target_entity.strip().lower())
            if src_id in self_paper_entity_ids:
                src_id = paper_node_id
            if dst_id in self_paper_entity_ids:
                dst_id = paper_node_id
            if not src_id or not dst_id or src_id == dst_id:
                continue
            edges.append(
                KGEdge(
                    id=str(uuid4()),
                    source_id=src_id,
                    target_id=dst_id,
                    relationship_type=rel.relationship_type,
                    source_document_id=doc_id,
                    supporting_evidence=rel.supporting_evidence,
                    page_number=rel.page_number,
                    section=rel.section,
                    confidence=rel.confidence,
                    is_inferred=rel.is_inferred,
                    extraction_method="llm_structured_v1",
                )
            )

        # Ground each extracted entity back to its source paper via MENTIONS
        for res in state.get("resolved_entities", []):
            if res.entity_id in self_paper_entity_ids:
                continue
            edges.append(
                KGEdge(
                    id=str(uuid4()),
                    source_id=paper_node_id,
                    target_id=res.entity_id,
                    relationship_type=RelationshipType.MENTIONS,
                    source_document_id=doc_id,
                    supporting_evidence=res.source_text,
                    page_number=res.source_page,
                    section=res.source_section,
                    confidence=1.0,
                    is_inferred=False,
                    extraction_method="llm_structured_v1",
                )
            )

        # Cited papers + CITES edges
        cited_papers: dict[str, PaperNode] = {}
        for cit in state.get("resolved_citations", []):
            cited_papers[cit.target_paper.id] = cit.target_paper
            edges.append(
                KGEdge(
                    id=str(uuid4()),
                    source_id=paper_node_id,
                    target_id=cit.target_paper.id,
                    relationship_type=RelationshipType.CITES,
                    source_document_id=doc_id,
                    supporting_evidence=cit.supporting_evidence,
                    page_number=cit.page_number,
                    section=cit.section,
                    confidence=cit.confidence,
                    is_inferred=False,
                    extraction_method="citation_resolver_v1",
                    citation_purpose=cit.citation_purpose,
                    citation_marker=cit.citation_marker,
                )
            )

        persisted_id = await deps.persister.persist_ingestion(
            document_id=doc_id,
            paper_node=paper_node,
            entities=list(entity_nodes.values()),
            edges=_dedupe_edges(edges),
            cited_papers=list(cited_papers.values()),
            chunks=state.get("chunks", []),
        )
        return {
            "persisted_paper_id": persisted_id,
            "stage_history": [*state.get("stage_history", []), "graph_persister"],
        }

    builder = StateGraph(IngestionState)
    builder.add_node("document_loader", document_loader, retry_policy=retry_policy)
    builder.add_node("metadata_extractor", metadata_extractor)
    builder.add_node("reference_extractor", reference_extractor)
    builder.add_node("entity_extractor", entity_extractor, retry_policy=retry_policy)
    builder.add_node("relationship_extractor", relationship_extractor, retry_policy=retry_policy)
    builder.add_node("entity_resolver", entity_resolver)
    builder.add_node("human_merge_gate", human_merge_gate)
    builder.add_node("citation_resolver", citation_resolver, retry_policy=retry_policy)
    builder.add_node("evidence_validator", evidence_validator)
    builder.add_node("graph_persister", graph_persister)

    builder.add_edge(START, "document_loader")
    builder.add_edge("document_loader", "metadata_extractor")
    builder.add_edge("metadata_extractor", "reference_extractor")
    builder.add_edge("reference_extractor", "entity_extractor")
    builder.add_edge("entity_extractor", "relationship_extractor")
    builder.add_edge("relationship_extractor", "entity_resolver")
    builder.add_conditional_edges(
        "entity_resolver",
        route_after_entity_resolution,
        {
            "human_merge_gate": "human_merge_gate",
            "citation_resolver": "citation_resolver",
        },
    )
    builder.add_edge("human_merge_gate", "citation_resolver")
    builder.add_edge("citation_resolver", "evidence_validator")
    builder.add_edge("evidence_validator", "graph_persister")
    builder.add_edge("graph_persister", END)

    return builder.compile(checkpointer=checkpointer)
