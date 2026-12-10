from pathlib import Path
from typing import Any, Sequence

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
import pymupdf
import pytest

from athena.kg.extraction import (
    EntityBatchOutput,
    RelationshipBatchOutput,
    StructuredEntityExtractor,
    StructuredRelationshipExtractor,
)
from athena.kg.parsing import DocumentIngestionLoader
from athena.kg.resolution import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationResolver,
    EntityResolver,
    ExistingEntityRecord,
)
from athena.kg.schemas import EntityType, KGEdge, KGNode, PaperNode, RelationshipType
from athena.kg.validation import EvidenceValidator
from athena.kg.workflow import IngestionDependencies, build_ingestion_graph
from athena.research.models import DocumentChunk


def _create_sample_pdf(path: Path) -> None:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text(
        (72, 72),
        "Retrieval-Augmented Generation\n"
        "Abstract\n"
        "We study RAG with FAISS lookup.\n\n"
        "1 Methods\n"
        "RAG uses FAISS for dense retrieval [1].\n\n"
        "References\n"
        "[1] Karpukhin et al. Dense Passage Retrieval. 2020.",
    )
    doc.save(str(path))
    doc.close()


class _WorkflowFakeLLM(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "workflow-fake-llm"

    def _generate(self, messages: list[Any], stop: Any = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    def with_structured_output(self, schema: type[Any], **kwargs: Any) -> Any:
        name = schema.__name__

        async def _invoke(_: Any) -> Any:
            if name == "EntityBatchOutput":
                return EntityBatchOutput.model_validate(
                    {
                        "entities": [
                            {
                                "canonical_name": "RAG",
                                "entity_type": "Concept",
                                "description": "Retrieval-Augmented Generation.",
                                "aliases": [],
                                "source_text": "RAG uses FAISS for dense retrieval",
                            },
                            {
                                "canonical_name": "FAISS",
                                "entity_type": "Technology",
                                "description": "Dense vector search.",
                                "aliases": [],
                                "source_text": "RAG uses FAISS for dense retrieval",
                            },
                        ]
                    }
                )
            if name == "RelationshipBatchOutput":
                return RelationshipBatchOutput.model_validate(
                    {
                        "relationships": [
                            {
                                "source_entity": "RAG",
                                "target_entity": "FAISS",
                                "relationship_type": "USES_METHOD",
                                "supporting_evidence": "RAG uses FAISS for dense retrieval",
                                "confidence": 0.91,
                                "is_inferred": False,
                            }
                        ]
                    }
                )
            raise ValueError(f"Unexpected schema {name}")

        return RunnableLambda(_invoke)


class _FakeCatalog:
    def __init__(self, vector_hits: dict[str, list[tuple[ExistingEntityRecord, float]]] | None = None):
        self._vector_hits = vector_hits or {}

    async def find_exact_or_alias(
        self, normalized_names: Sequence[str], entity_type: EntityType
    ) -> ExistingEntityRecord | None:
        return None

    async def search_similar_vectors(
        self, query_text: str, entity_type: EntityType, *, top_k: int = 5
    ) -> list[tuple[ExistingEntityRecord, float]]:
        for needle, hits in self._vector_hits.items():
            if needle in query_text.lower():
                return hits[:top_k]
        return []


class _FakePaperLookup:
    async def find_paper(self, *, doi: str | None, normalized_title: str) -> PaperNode | None:
        return None


class _RecordingPersister:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def persist_ingestion(
        self,
        *,
        document_id: str,
        paper_node: PaperNode,
        entities: Sequence[KGNode],
        edges: Sequence[KGEdge],
        cited_papers: Sequence[PaperNode],
        chunks: Sequence[DocumentChunk],
    ) -> str:
        self.calls.append(
            {
                "document_id": document_id,
                "paper_node": paper_node,
                "entities": list(entities),
                "edges": list(edges),
                "cited_papers": list(cited_papers),
                "chunks": list(chunks),
            }
        )
        return paper_node.id


def _build_deps(
    *,
    vector_hits: dict[str, list[tuple[ExistingEntityRecord, float]]] | None = None,
) -> tuple[IngestionDependencies, _RecordingPersister]:
    llm = _WorkflowFakeLLM()
    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404))
    )
    persister = _RecordingPersister()
    deps = IngestionDependencies(
        loader=DocumentIngestionLoader(use_grobid=False),
        entity_extractor=StructuredEntityExtractor(llm),
        relationship_extractor=StructuredRelationshipExtractor(llm),
        entity_resolver=EntityResolver(catalog=_FakeCatalog(vector_hits), llm=None),
        citation_resolver=CitationResolver(
            paper_lookup=_FakePaperLookup(),
            metadata_client=AcademicMetadataClient(http_client=http_client),
            purpose_classifier=CitationPurposeClassifier(llm=None),
        ),
        evidence_validator=EvidenceValidator(min_confidence=0.45),
        persister=persister,
    )
    return deps, persister


@pytest.mark.anyio
async def test_langgraph_ingestion_pipeline_streams_all_9_stages(tmp_path: Path) -> None:
    pdf_path = tmp_path / "paper.pdf"
    _create_sample_pdf(pdf_path)

    deps, persister = _build_deps()
    graph = build_ingestion_graph(deps, checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "job-1"}}

    observed_nodes: list[str] = []
    async for update in graph.astream(
        {"job_id": "job-1", "document_id": "doc-1", "file_path": str(pdf_path)},
        config=config,
        stream_mode="updates",
    ):
        observed_nodes.extend(update.keys())

    assert observed_nodes == [
        "document_loader",
        "metadata_extractor",
        "reference_extractor",
        "entity_extractor",
        "relationship_extractor",
        "entity_resolver",
        "citation_resolver",
        "evidence_validator",
        "graph_persister",
    ]

    assert len(persister.calls) == 1
    saved = persister.calls[0]
    assert saved["paper_node"].ingested is True
    assert len(saved["cited_papers"]) == 1
    assert saved["cited_papers"][0].ingested is False

    rel_types = {e.relationship_type for e in saved["edges"]}
    assert RelationshipType.USES_METHOD in rel_types
    assert RelationshipType.MENTIONS in rel_types
    assert RelationshipType.CITES in rel_types


@pytest.mark.anyio
async def test_langgraph_pipeline_interrupts_and_resumes_on_ambiguous_merge(tmp_path: Path) -> None:
    pdf_path = tmp_path / "paper_hitl.pdf"
    _create_sample_pdf(pdf_path)

    existing_rag = ExistingEntityRecord(
        id="neo4j-rag-canonical",
        entity_type=EntityType.CONCEPT,
        canonical_name="Retrieval-Augmented Generation",
        aliases=["RAG"],
    )
    deps, persister = _build_deps(vector_hits={"rag": [(existing_rag, 0.84)]})
    graph = build_ingestion_graph(deps, checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "job-hitl"}}

    first_run = await graph.ainvoke(
        {"job_id": "job-hitl", "document_id": "doc-hitl", "file_path": str(pdf_path)},
        config=config,
    )
    assert "__interrupt__" in first_run
    assert len(persister.calls) == 0  # Not persisted while awaiting human review

    interrupt_payload = first_run["__interrupt__"][0].value
    merge_id = interrupt_payload["pending_merges"][0]["merge_id"]

    resumed = await graph.ainvoke(
        Command(resume={merge_id: "approved_merge"}),
        config=config,
    )
    assert "human_merge_gate" in resumed["stage_history"]
    assert len(persister.calls) == 1

    # Verify the merged node ID was applied to all persisted USES_METHOD edges
    uses_edges = [
        e for e in persister.calls[0]["edges"] if e.relationship_type == RelationshipType.USES_METHOD
    ]
    assert len(uses_edges) == 1
    assert uses_edges[0].source_id == "neo4j-rag-canonical"
