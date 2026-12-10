from pathlib import Path
import time
from typing import Any

import httpx
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import MemorySaver
import pymupdf

from athena.kg.evaluation.metrics import (
    KGEvaluationReport,
    evaluate_citations,
    evaluate_entities,
    evaluate_graph_consistency,
    evaluate_relationships,
    evaluate_retrieval_mrr,
)
from athena.kg.extraction import (
    StructuredEntityExtractor,
    StructuredRelationshipExtractor,
)
from athena.kg.parsing import DocumentIngestionLoader
from athena.kg.resolution import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationResolver,
    EntityResolver,
)
from athena.kg.schemas import CitationPurpose, EntityType, RelationshipType
from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.validation import EvidenceValidator
from athena.kg.workflow import IngestionDependencies, build_ingestion_graph


def _render_paper_pdf(dest: Path, title: str, pages_text: list[str]) -> None:
    doc = pymupdf.open()
    for content in pages_text:
        page = doc.new_page()
        rect = pymupdf.Rect(54, 54, page.rect.width - 54, page.rect.height - 54)
        page.insert_textbox(rect, content, fontsize=11)
    doc.save(str(dest))
    doc.close()


async def run_golden_evaluation(
    corpus: dict[str, Any],
    *,
    llm: BaseChatModel,
    work_dir: Path,
    token_counter: Any | None = None,
) -> KGEvaluationReport:
    """Run full LangGraph ingestion + retrieval evaluation on a golden corpus JSON."""
    store = InMemoryKGStore()
    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404))
    )
    deps = IngestionDependencies(
        loader=DocumentIngestionLoader(use_grobid=False),
        entity_extractor=StructuredEntityExtractor(llm),
        relationship_extractor=StructuredRelationshipExtractor(llm),
        entity_resolver=EntityResolver(catalog=store, llm=None),
        citation_resolver=CitationResolver(
            paper_lookup=store,
            metadata_client=AcademicMetadataClient(cache=store, http_client=http_client),
            purpose_classifier=CitationPurposeClassifier(llm=None),
        ),
        evidence_validator=EvidenceValidator(min_confidence=0.45),
        persister=store,
    )
    graph = build_ingestion_graph(deps, checkpointer=MemorySaver())

    latencies_ms: list[float] = []
    expected_entities: list[tuple[str, str]] = []
    expected_relationships: list[tuple[str, str, str]] = []
    expected_citations: list[tuple[str, CitationPurpose]] = []
    total_validated = 0
    total_extracted_rels = 0

    for idx, paper_spec in enumerate(corpus["papers"]):
        pdf_path = work_dir / f"{paper_spec['document_id']}.pdf"
        _render_paper_pdf(pdf_path, paper_spec["title"], paper_spec["pages"])
        store.documents[paper_spec["document_id"]] = {
            "id": paper_spec["document_id"],
            "title": paper_spec["title"],
            "ingest_status": "processing",
        }

        t0 = time.perf_counter()
        final_state = await graph.ainvoke(
            {
                "job_id": f"eval-job-{idx}",
                "document_id": paper_spec["document_id"],
                "file_path": str(pdf_path),
            },
            config={"configurable": {"thread_id": f"eval-thread-{idx}"}},
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        total_extracted_rels += len(final_state.get("extracted_relationships", []))
        total_validated += len(final_state.get("validated_relationships", []))

        for etype, ename in paper_spec["expected_entities"]:
            expected_entities.append((etype, ename))
        for src, rel, dst in paper_spec["expected_relationships"]:
            expected_relationships.append((src, rel, dst))
        for ctitle, cpurpose in paper_spec["expected_citations"]:
            expected_citations.append((ctitle, CitationPurpose(cpurpose)))

    await http_client.aclose()

    predicted_entities = [
        (n.entity_type.value, n.canonical_name)
        for n in store.nodes.values()
        if n.entity_type not in {EntityType.PAPER, EntityType.RESEARCHER}
    ]
    predicted_relationships = [
        (
            store.nodes[e.source_id].canonical_name,
            e.relationship_type.value,
            store.nodes[e.target_id].canonical_name,
        )
        for e in store.edges.values()
        if e.relationship_type
        not in {
            RelationshipType.MENTIONS,
            RelationshipType.AUTHORED_BY,
            RelationshipType.CITES,
        }
    ]
    predicted_citations = [
        (store.nodes[e.target_id].canonical_name, e.citation_purpose)
        for e in store.edges.values()
        if e.relationship_type == RelationshipType.CITES and e.citation_purpose is not None
    ]

    # Duplicate detection check: each expected canonical name pair should resolve to 1 node
    expected_canonical_groups = corpus.get("expected_merged_groups", [])
    dedup_hits = 0
    for group in expected_canonical_groups:
        matching_ids = {
            n.id
            for n in store.nodes.values()
            if n.canonical_name.lower() in {g.lower() for g in group}
            or any(a.lower() in {g.lower() for g in group} for a in n.aliases)
        }
        if len(matching_ids) == 1:
            dedup_hits += 1
    dedup_acc = (
        round(dedup_hits / len(expected_canonical_groups), 4)
        if expected_canonical_groups
        else 1.0
    )

    # Retrieval MRR over golden queries
    ranked_queries = []
    for q_spec in corpus.get("retrieval_queries", []):
        passages = await store.search_passages(q_spec["query"], top_k=5)
        ranked_queries.append(
            (
                [(p.document_id, p.page_number) for p in passages],
                (q_spec["expected_document_id"], int(q_spec["expected_page"])),
            )
        )

    cit_id_acc, cit_purpose_acc = evaluate_citations(
        predicted_citations, expected_citations
    )
    consistency = evaluate_graph_consistency(store.nodes, list(store.edges.values()))
    evidence_rate = (
        round(total_validated / total_extracted_rels, 4)
        if total_extracted_rels
        else 1.0
    )

    return KGEvaluationReport(
        entity_metrics=evaluate_entities(predicted_entities, expected_entities),
        relationship_metrics=evaluate_relationships(
            predicted_relationships, expected_relationships
        ),
        citation_resolution_accuracy=cit_id_acc,
        citation_purpose_accuracy=cit_purpose_acc,
        duplicate_detection_accuracy=dedup_acc,
        evidence_attribution_rate=evidence_rate,
        retrieval_mrr=evaluate_retrieval_mrr(ranked_queries),
        consistency=consistency,
        avg_latency_ms=round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
        total_tokens=int(token_counter()) if token_counter is not None else 0,
    )
