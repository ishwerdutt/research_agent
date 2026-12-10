"""Evaluation metrics and golden-corpus benchmark runner for Athena KG."""

from athena.kg.evaluation.metrics import (
    GraphConsistencyReport,
    KGEvaluationReport,
    PrecisionRecallF1,
    evaluate_citations,
    evaluate_entities,
    evaluate_graph_consistency,
    evaluate_relationships,
    evaluate_retrieval_mrr,
)
from athena.kg.evaluation.runner import run_golden_evaluation

__all__ = [
    "GraphConsistencyReport",
    "KGEvaluationReport",
    "PrecisionRecallF1",
    "evaluate_citations",
    "evaluate_entities",
    "evaluate_graph_consistency",
    "evaluate_relationships",
    "evaluate_retrieval_mrr",
    "run_golden_evaluation",
]
