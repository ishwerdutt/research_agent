from pydantic import ValidationError
import pytest

from athena.kg.schemas import (
    CitationPurpose,
    ContextualExplanation,
    EntityType,
    EvidencePassage,
    ExtractedEntity,
    ExtractedRelationship,
    KGEdge,
    KGNode,
    PaperNode,
    RelationshipType,
)


def test_required_entity_and_relationship_enums() -> None:
    assert {e.value for e in EntityType} == {
        "Paper",
        "Concept",
        "Method",
        "Algorithm",
        "Researcher",
        "Dataset",
        "Institution",
        "Technology",
        "Benchmark",
    }
    assert {r.value for r in RelationshipType} == {
        "MENTIONS",
        "CITES",
        "AUTHORED_BY",
        "USES_METHOD",
        "INTRODUCES",
        "EXTENDS",
        "IMPROVES",
        "COMPARES_WITH",
        "EVALUATES_ON",
        "RELATED_TO",
        "DEFINED_IN",
        "CRITIQUES",
    }
    assert len(CitationPurpose) == 6


def test_kg_node_normalizes_name_and_dedupes_aliases() -> None:
    node = KGNode(
        entity_type=EntityType.CONCEPT,
        canonical_name="  Retrieval-Augmented   Generation ",
        aliases=["RAG", "rag", "  Retrieval Augmented Generation  ", ""],
    )
    assert node.canonical_name == "Retrieval-Augmented Generation"
    assert node.aliases == ["RAG", "Retrieval Augmented Generation"]


def test_paper_node_tracks_ingested_status_distinct_from_stub() -> None:
    stub = PaperNode(
        canonical_name="Dense Passage Retrieval",
        title="Dense Passage Retrieval for Open-Domain Question Answering",
        doi="10.18653/v1/2020.emnlp-main.550",
        ingested=False,
    )
    assert stub.entity_type == EntityType.PAPER
    assert stub.ingested is False

    # Backfills title from canonical_name if omitted (e.g., extracted Paper entity or legacy snapshot)
    backfilled = PaperNode.model_validate(
        {"entity_type": "Paper", "canonical_name": "Attention Is All You Need"}
    )
    assert backfilled.title == "Attention Is All You Need"


def test_kg_edge_enforces_evidence_and_provenance() -> None:
    edge = KGEdge(
        source_id="paper-1",
        target_id="paper-2",
        relationship_type=RelationshipType.CITES,
        source_document_id="doc-1",
        supporting_evidence="We build upon DPR (Karpukhin et al., 2020) for dense indexing.",
        page_number=2,
        section="2.1 Retriever",
        confidence=0.95,
        is_inferred=False,
        extraction_method="llm_structured_v1",
        citation_purpose=CitationPurpose.EXTENSION,
        citation_marker="(Karpukhin et al., 2020)",
    )
    assert edge.citation_purpose == CitationPurpose.EXTENSION

    with pytest.raises(ValidationError, match="supporting_evidence"):
        KGEdge(
            source_id="a",
            target_id="b",
            relationship_type=RelationshipType.MENTIONS,
            source_document_id="doc-1",
            supporting_evidence="   ",
            confidence=0.8,
            extraction_method="llm",
        )

    with pytest.raises(ValidationError, match="Self-referential"):
        KGEdge(
            source_id="a",
            target_id="a",
            relationship_type=RelationshipType.RELATED_TO,
            source_document_id="doc-1",
            supporting_evidence="Valid quote",
            confidence=0.8,
            extraction_method="llm",
        )

    with pytest.raises(ValidationError, match="citation_purpose"):
        KGEdge(
            source_id="a",
            target_id="b",
            relationship_type=RelationshipType.USES_METHOD,
            source_document_id="doc-1",
            supporting_evidence="Valid quote",
            confidence=0.8,
            extraction_method="llm",
            citation_purpose=CitationPurpose.METHODOLOGY,
        )


def test_extraction_and_contextual_explanation_models() -> None:
    ent = ExtractedEntity(
        canonical_name="FAISS",
        entity_type=EntityType.TECHNOLOGY,
        source_text="Maximum inner product search is accelerated with FAISS.",
        source_page=4,
        source_section="3 Experiments",
    )
    rel = ExtractedRelationship(
        source_entity="RAG",
        target_entity="FAISS",
        relationship_type=RelationshipType.USES_METHOD,
        supporting_evidence="RAG uses FAISS for sub-linear MIPS lookup.",
        page_number=4,
        section="3 Experiments",
        confidence=0.9,
    )
    expl = ContextualExplanation(
        entity_id="ent-1",
        canonical_name=ent.canonical_name,
        entity_type=ent.entity_type,
        extracted_facts=[{"predicate": rel.relationship_type.value, "evidence": rel.supporting_evidence}],
        passages=[
            EvidencePassage(
                document_id="doc-1",
                paper_title="RAG",
                page_number=4,
                section="3 Experiments",
                excerpt=ent.source_text,
                score=0.92,
            )
        ],
        generated_explanation=None,
        uncertainty_notes=["No benchmark latency metrics found in indexed corpus."],
    )
    assert expl.generated_explanation is None
    assert len(expl.uncertainty_notes) == 1
