import json
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
import pytest

from athena.kg.evaluation import (
    evaluate_entities,
    evaluate_graph_consistency,
    evaluate_retrieval_mrr,
    run_golden_evaluation,
)
from athena.kg.extraction import EntityBatchOutput, RelationshipBatchOutput
from athena.kg.schemas import EntityType, KGEdge, KGNode, RelationshipType

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "papers" / "golden_rag_corpus.json"


class _CorpusFixtureLLM(BaseChatModel):
    """Deterministic fixture LLM returning chunk-anchored entities/relationships + token accounting."""

    tokens_used: int = 0

    @property
    def _llm_type(self) -> str:
        return "corpus-fixture-llm"

    def _generate(
        self,
        messages: list[Any],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    def with_structured_output(self, schema: type[Any], **kwargs: Any) -> Any:
        schema_name = schema.__name__

        async def _invoke(prompt_val: Any) -> Any:
            text = str(prompt_val)
            self.tokens_used += max(40, len(text.split()))
            if schema_name == "EntityBatchOutput":
                if "BM25 is a sparse lexical ranking function" in text:
                    return EntityBatchOutput.model_validate(
                        {
                            "entities": [
                                {
                                    "canonical_name": "BM25",
                                    "entity_type": "Method",
                                    "source_text": "BM25 is a sparse lexical ranking function",
                                },
                                {
                                    "canonical_name": "TREC",
                                    "entity_type": "Benchmark",
                                    "source_text": "We evaluate BM25 on TREC.",
                                },
                            ]
                        }
                    )
                if "dual-encoder with FAISS" in text:
                    return EntityBatchOutput.model_validate(
                        {
                            "entities": [
                                {
                                    "canonical_name": "Dense Passage Retrieval",
                                    "entity_type": "Method",
                                    "aliases": ["DPR"],
                                    "source_text": "Dense Passage Retrieval (DPR) uses a dual-encoder with FAISS",
                                },
                                {
                                    "canonical_name": "FAISS",
                                    "entity_type": "Technology",
                                    "source_text": "uses a dual-encoder with FAISS for sub-linear MIPS search.",
                                },
                                {
                                    "canonical_name": "BM25",
                                    "entity_type": "Method",
                                    "source_text": "DPR outperforms BM25 [1] on Natural Questions.",
                                },
                                {
                                    "canonical_name": "Natural Questions",
                                    "entity_type": "Benchmark",
                                    "source_text": "DPR outperforms BM25 [1] on Natural Questions.",
                                },
                            ]
                        }
                    )
                if "Retrieval-Augmented Generation (RAG) builds upon" in text:
                    return EntityBatchOutput.model_validate(
                        {
                            "entities": [
                                {
                                    "canonical_name": "Retrieval-Augmented Generation",
                                    "entity_type": "Concept",
                                    "aliases": ["RAG"],
                                    "source_text": "Retrieval-Augmented Generation (RAG) builds upon Dense Passage Retrieval",
                                },
                                {
                                    "canonical_name": "DPR",
                                    "entity_type": "Method",
                                    "source_text": "builds upon Dense Passage Retrieval [1]",
                                },
                                {
                                    "canonical_name": "FAISS",
                                    "entity_type": "Technology",
                                    "source_text": "uses FAISS for dense lookup.",
                                },
                                {
                                    "canonical_name": "Natural Questions",
                                    "entity_type": "Benchmark",
                                    "source_text": "We evaluate RAG on Natural Questions.",
                                },
                            ]
                        }
                    )
                return EntityBatchOutput(entities=[])

            if schema_name == "RelationshipBatchOutput":
                if "BM25 is a sparse lexical ranking function" in text:
                    return RelationshipBatchOutput.model_validate(
                        {
                            "relationships": [
                                {
                                    "source_entity": "BM25",
                                    "target_entity": "TREC",
                                    "relationship_type": "EVALUATES_ON",
                                    "supporting_evidence": "We evaluate BM25 on TREC.",
                                    "confidence": 0.92,
                                    "is_inferred": False,
                                }
                            ]
                        }
                    )
                if "dual-encoder with FAISS" in text:
                    return RelationshipBatchOutput.model_validate(
                        {
                            "relationships": [
                                {
                                    "source_entity": "Dense Passage Retrieval",
                                    "target_entity": "FAISS",
                                    "relationship_type": "USES_METHOD",
                                    "supporting_evidence": "Dense Passage Retrieval (DPR) uses a dual-encoder with FAISS for sub-linear MIPS search.",
                                    "confidence": 0.94,
                                    "is_inferred": False,
                                },
                                {
                                    "source_entity": "Dense Passage Retrieval",
                                    "target_entity": "BM25",
                                    "relationship_type": "COMPARES_WITH",
                                    "supporting_evidence": "DPR outperforms BM25 [1] on Natural Questions.",
                                    "confidence": 0.9,
                                    "is_inferred": False,
                                },
                                {
                                    "source_entity": "Dense Passage Retrieval",
                                    "target_entity": "Natural Questions",
                                    "relationship_type": "EVALUATES_ON",
                                    "supporting_evidence": "DPR outperforms BM25 [1] on Natural Questions.",
                                    "confidence": 0.91,
                                    "is_inferred": False,
                                },
                            ]
                        }
                    )
                if "Retrieval-Augmented Generation (RAG) builds upon" in text:
                    return RelationshipBatchOutput.model_validate(
                        {
                            "relationships": [
                                {
                                    "source_entity": "Retrieval-Augmented Generation",
                                    "target_entity": "DPR",
                                    "relationship_type": "EXTENDS",
                                    "supporting_evidence": "Retrieval-Augmented Generation (RAG) builds upon Dense Passage Retrieval [1]",
                                    "confidence": 0.93,
                                    "is_inferred": False,
                                },
                                {
                                    "source_entity": "Retrieval-Augmented Generation",
                                    "target_entity": "FAISS",
                                    "relationship_type": "USES_METHOD",
                                    "supporting_evidence": "uses FAISS for dense lookup.",
                                    "confidence": 0.92,
                                    "is_inferred": False,
                                },
                                {
                                    "source_entity": "Retrieval-Augmented Generation",
                                    "target_entity": "Natural Questions",
                                    "relationship_type": "EVALUATES_ON",
                                    "supporting_evidence": "We evaluate RAG on Natural Questions.",
                                    "confidence": 0.95,
                                    "is_inferred": False,
                                },
                            ]
                        }
                    )
                return RelationshipBatchOutput(relationships=[])

            raise ValueError(f"Unexpected schema {schema_name}")

        return RunnableLambda(_invoke)


def test_metric_helpers_precision_recall_consistency_and_mrr() -> None:
    prf = evaluate_entities(
        [("Concept", "RAG"), ("Technology", "FAISS"), ("Concept", "Noise")],
        [("Concept", "rag"), ("Technology", "FAISS")],
    )
    assert prf.precision == round(2 / 3, 4)
    assert prf.recall == 1.0

    mrr = evaluate_retrieval_mrr(
        [
            ([("doc1", 1), ("doc2", 1)], ("doc1", 1)),
            ([("doc1", 1), ("doc2", 2)], ("doc2", 2)),
        ]
    )
    assert mrr == 0.75

    nodes = {"a": KGNode(id="a", entity_type=EntityType.CONCEPT, canonical_name="A")}
    bad_edge = KGEdge(
        source_id="a",
        target_id="missing",
        relationship_type=RelationshipType.RELATED_TO,
        source_document_id="doc1",
        supporting_evidence="A relates to B",
        confidence=0.8,
        extraction_method="test",
    )
    report = evaluate_graph_consistency(nodes, [bad_edge])
    assert report.is_consistent is False
    assert report.dangling_edges == 1


@pytest.mark.anyio
async def test_golden_3_paper_rag_corpus_evaluation(tmp_path: Path) -> None:
    corpus = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    llm = _CorpusFixtureLLM()

    report = await run_golden_evaluation(
        corpus,
        llm=llm,
        work_dir=tmp_path,
        token_counter=lambda: llm.tokens_used,
    )

    assert report.entity_metrics.precision >= 0.9
    assert report.entity_metrics.recall >= 0.9
    assert report.relationship_metrics.precision >= 0.9
    assert report.relationship_metrics.recall >= 0.9
    assert report.citation_resolution_accuracy == 1.0
    assert report.citation_purpose_accuracy == 1.0
    assert report.duplicate_detection_accuracy == 1.0
    assert report.evidence_attribution_rate == 1.0
    assert report.retrieval_mrr >= 0.8
    assert report.consistency.is_consistent is True
    assert report.avg_latency_ms >= 0.0
    assert report.total_tokens > 0
