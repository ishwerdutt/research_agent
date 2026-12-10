from typing import Sequence

from pydantic import BaseModel, Field

from athena.kg.resolution.normalizer import normalize_entity_name
from athena.kg.schemas import CitationPurpose, KGEdge, KGNode, PaperNode


class PrecisionRecallF1(BaseModel):
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    f1: float = Field(ge=0.0, le=1.0)
    matched: int = 0
    predicted_count: int = 0
    expected_count: int = 0


class GraphConsistencyReport(BaseModel):
    is_consistent: bool
    dangling_edges: int = 0
    self_loops: int = 0
    missing_evidence_edges: int = 0
    duplicate_paper_dois: int = 0


class KGEvaluationReport(BaseModel):
    entity_metrics: PrecisionRecallF1
    relationship_metrics: PrecisionRecallF1
    citation_resolution_accuracy: float = Field(ge=0.0, le=1.0)
    citation_purpose_accuracy: float = Field(ge=0.0, le=1.0)
    duplicate_detection_accuracy: float = Field(ge=0.0, le=1.0)
    evidence_attribution_rate: float = Field(ge=0.0, le=1.0)
    retrieval_mrr: float = Field(ge=0.0, le=1.0)
    consistency: GraphConsistencyReport
    avg_latency_ms: float = Field(ge=0.0)
    total_tokens: int = Field(ge=0)


def _prf1(matched: int, predicted: int, expected: int) -> PrecisionRecallF1:
    precision = matched / predicted if predicted else (1.0 if expected == 0 else 0.0)
    recall = matched / expected if expected else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return PrecisionRecallF1(
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        matched=matched,
        predicted_count=predicted,
        expected_count=expected,
    )


def evaluate_entities(
    predicted: Sequence[tuple[str, str]],
    expected: Sequence[tuple[str, str]],
) -> PrecisionRecallF1:
    """Compare (entity_type, canonical_name) sets using normalized names."""
    pred_set = {(etype, normalize_entity_name(name)) for etype, name in predicted}
    exp_set = {(etype, normalize_entity_name(name)) for etype, name in expected}
    return _prf1(len(pred_set & exp_set), len(pred_set), len(exp_set))


def evaluate_relationships(
    predicted: Sequence[tuple[str, str, str]],
    expected: Sequence[tuple[str, str, str]],
) -> PrecisionRecallF1:
    """Compare (source_name, relationship_type, target_name) triples."""
    pred_set = {
        (normalize_entity_name(s), rel, normalize_entity_name(t))
        for s, rel, t in predicted
    }
    exp_set = {
        (normalize_entity_name(s), rel, normalize_entity_name(t))
        for s, rel, t in expected
    }
    return _prf1(len(pred_set & exp_set), len(pred_set), len(exp_set))


def evaluate_citations(
    predicted: Sequence[tuple[str, CitationPurpose]],
    expected: Sequence[tuple[str, CitationPurpose]],
) -> tuple[float, float]:
    """Return (citation_identity_accuracy, citation_purpose_accuracy)."""
    if not expected:
        return 1.0, 1.0
    pred_map = {normalize_entity_name(title): purpose for title, purpose in predicted}
    id_hits = 0
    purpose_hits = 0
    for title, exp_purpose in expected:
        key = normalize_entity_name(title)
        if key in pred_map:
            id_hits += 1
            if pred_map[key] == exp_purpose:
                purpose_hits += 1
    return round(id_hits / len(expected), 4), round(purpose_hits / len(expected), 4)


def evaluate_graph_consistency(
    nodes: dict[str, KGNode], edges: Sequence[KGEdge]
) -> GraphConsistencyReport:
    """Check referential integrity, non-blank evidence, no self-loops, and unique DOIs."""
    dangling = 0
    self_loops = 0
    missing_evidence = 0
    for e in edges:
        if e.source_id not in nodes or e.target_id not in nodes:
            dangling += 1
        if e.source_id == e.target_id:
            self_loops += 1
        if not e.supporting_evidence.strip():
            missing_evidence += 1

    seen_dois: set[str] = set()
    dup_dois = 0
    for n in nodes.values():
        if isinstance(n, PaperNode) and n.doi:
            low = n.doi.lower()
            if low in seen_dois:
                dup_dois += 1
            seen_dois.add(low)

    is_consistent = (dangling + self_loops + missing_evidence + dup_dois) == 0
    return GraphConsistencyReport(
        is_consistent=is_consistent,
        dangling_edges=dangling,
        self_loops=self_loops,
        missing_evidence_edges=missing_evidence,
        duplicate_paper_dois=dup_dois,
    )


def evaluate_retrieval_mrr(
    ranked_results_per_query: Sequence[tuple[Sequence[tuple[str, int]], tuple[str, int]]]
) -> float:
    """Compute Mean Reciprocal Rank over ([(doc_id, page), ...], (expected_doc, expected_page))."""
    if not ranked_results_per_query:
        return 1.0
    reciprocal_sum = 0.0
    for ranked, target in ranked_results_per_query:
        for idx, item in enumerate(ranked, start=1):
            if item == target:
                reciprocal_sum += 1.0 / idx
                break
    return round(reciprocal_sum / len(ranked_results_per_query), 4)
