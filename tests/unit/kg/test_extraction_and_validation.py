from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
import pytest

from athena.kg.extraction import (
    EntityBatchOutput,
    RelationshipBatchOutput,
    StructuredEntityExtractor,
    StructuredRelationshipExtractor,
)
from athena.kg.schemas import (
    EntityType,
    ExtractedEntity,
    ExtractedRelationship,
    RelationshipType,
)
from athena.kg.validation import EvidenceValidator
from athena.research.models import DocumentChunk, PaperPage


class _FakeStructuredChatModel(BaseChatModel):
    """Minimal LangChain BaseChatModel stub supporting .with_structured_output()."""

    response_by_schema: dict[str, Any]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-structured-chat"

    def _generate(self, messages: list[Any], stop: Any = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    def with_structured_output(self, schema: type[Any], **kwargs: Any) -> Any:
        schema_name = schema.__name__

        async def _invoke(prompt_value: Any) -> Any:
            self.calls += 1
            return self.response_by_schema[schema_name]

        return RunnableLambda(_invoke)


@pytest.mark.anyio
async def test_structured_extractors_anchor_pages_and_skip_references() -> None:
    fake_llm = _FakeStructuredChatModel(
        response_by_schema={
            "EntityBatchOutput": EntityBatchOutput.model_validate(
                {
                    "entities": [
                        {
                            "canonical_name": "Retrieval-Augmented Generation",
                            "entity_type": "Concept",
                            "description": "Combines parametric seq2seq with dense retrieval.",
                            "aliases": ["RAG"],
                            "source_text": "RAG combines a pre-trained retriever with a seq2seq generator.",
                        },
                        {
                            "canonical_name": "FAISS",
                            "entity_type": "Technology",
                            "description": "Vector similarity search library.",
                            "aliases": [],
                            "source_text": "We use FAISS for maximum inner product search.",
                        },
                    ]
                }
            ),
            "RelationshipBatchOutput": RelationshipBatchOutput.model_validate(
                {
                    "relationships": [
                        {
                            "source_entity": "Retrieval-Augmented Generation",
                            "target_entity": "FAISS",
                            "relationship_type": "USES_METHOD",
                            "supporting_evidence": "We use FAISS for maximum inner product search.",
                            "confidence": 0.92,
                            "is_inferred": False,
                        }
                    ]
                }
            ),
        }
    )

    body_chunk = DocumentChunk(
        chunk_id="doc1:p2:0",
        document_id="doc1",
        page_number=2,
        section="2 Methods",
        text="RAG combines a pre-trained retriever with a seq2seq generator. We use FAISS for maximum inner product search.",
    )
    ref_chunk = DocumentChunk(
        chunk_id="doc1:p9:10",
        document_id="doc1",
        page_number=9,
        section="References",
        text="[1] Karpukhin et al. 2020.",
    )

    ent_extractor = StructuredEntityExtractor(fake_llm)
    entities = await ent_extractor.extract_from_chunks([body_chunk, ref_chunk], paper_title="RAG")
    assert fake_llm.calls == 1  # References chunk was skipped
    assert len(entities) == 2
    assert entities[0].source_page == 2
    assert entities[0].source_section == "2 Methods"

    rel_extractor = StructuredRelationshipExtractor(fake_llm)
    rels = await rel_extractor.extract_from_chunk(body_chunk, paper_title="RAG", entities=entities)
    assert len(rels) == 1
    assert rels[0].relationship_type == RelationshipType.USES_METHOD
    assert rels[0].page_number == 2


def test_evidence_validator_verifies_quotes_fixes_pages_and_rejects_hallucinations() -> None:
    pages = [
        PaperPage(
            page_number=1,
            text="Retrieval-\naugmented generation improves open-domain QA.",
        ),
        PaperPage(
            page_number=2,
            text="We evaluate RAG on Natural Questions and TriviaQA benchmarks.",
        ),
    ]
    entities = [
        ExtractedEntity(
            canonical_name="Retrieval-Augmented Generation",
            entity_type=EntityType.CONCEPT,
            aliases=["RAG"],
            source_text="Retrieval-augmented generation improves open-domain QA.",
            source_page=1,
            source_section="1 Introduction",
        ),
        ExtractedEntity(
            canonical_name="Natural Questions",
            entity_type=EntityType.BENCHMARK,
            source_text="We evaluate RAG on Natural Questions",
            source_page=2,
            source_section="3 Experiments",
        ),
    ]

    candidates = [
        # Valid, even with line-wrap hyphen and alias 'RAG'; page corrected from 1 -> 2
        ExtractedRelationship(
            source_entity="RAG",
            target_entity="Natural Questions",
            relationship_type=RelationshipType.EVALUATES_ON,
            supporting_evidence="We evaluate RAG on Natural Questions and TriviaQA benchmarks.",
            page_number=1,
            section="3 Experiments",
            confidence=0.9,
        ),
        # Hallucinated quote
        ExtractedRelationship(
            source_entity="RAG",
            target_entity="Natural Questions",
            relationship_type=RelationshipType.IMPROVES,
            supporting_evidence="RAG achieves 99.9% accuracy on ImageNet.",
            page_number=2,
            section="3 Experiments",
            confidence=0.88,
        ),
        # Unknown entity
        ExtractedRelationship(
            source_entity="RAG",
            target_entity="BM25",
            relationship_type=RelationshipType.COMPARES_WITH,
            supporting_evidence="We evaluate RAG on Natural Questions",
            page_number=2,
            section="3 Experiments",
            confidence=0.8,
        ),
        # Low confidence
        ExtractedRelationship(
            source_entity="RAG",
            target_entity="Natural Questions",
            relationship_type=RelationshipType.RELATED_TO,
            supporting_evidence="We evaluate RAG on Natural Questions",
            page_number=2,
            section="3 Experiments",
            confidence=0.2,
        ),
    ]

    validator = EvidenceValidator(min_confidence=0.45)
    result = validator.validate(candidates, entities=entities, pages=pages)

    assert len(result.validated) == 1
    assert result.validated[0].page_number == 2  # Auto-corrected to actual page
    assert len(result.rejected) == 3
    reasons = [r.reason for r in result.rejected]
    assert any("could not be verified" in r for r in reasons)
    assert any("not present in extracted entities" in r for r in reasons)
    assert any("below threshold" in r for r in reasons)
