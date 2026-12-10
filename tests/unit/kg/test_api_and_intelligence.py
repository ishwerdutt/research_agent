from pathlib import Path
from typing import Any

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
import pymupdf
import pytest

from athena.kg.config import KGConfig
from athena.kg.extraction import EntityBatchOutput, RelationshipBatchOutput
from athena.kg.intelligence import ContextualExplainer
from athena.kg.resolution import CitationPurposeVerdict
from athena.kg.schemas import CitationPurpose, EntityType, KGNode, PaperNode
from athena.kg.storage.repositories import InMemoryKGStore


def _make_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Retrieval-Augmented Generation\n"
        "Abstract\n"
        "We study RAG with FAISS lookup.\n\n"
        "1 Methods\n"
        "RAG uses FAISS for dense retrieval [1].\n\n"
        "References\n"
        "[1] Karpukhin et al. Dense Passage Retrieval. 2020.",
    )
    data = doc.tobytes()
    doc.close()
    return data


class _ApiFakeLLM(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "api-fake-llm"

    def _generate(
        self,
        messages: list[Any],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="RAG uses FAISS for dense retrieval [Retrieval-Augmented Generation, p. 1]."
                    )
                )
            ]
        )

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
                                "description": "Dense vector similarity search.",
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
                                "confidence": 0.94,
                                "is_inferred": False,
                            }
                        ]
                    }
                )
            if name == "CitationPurposeVerdict":
                return CitationPurposeVerdict(
                    purpose=CitationPurpose.METHODOLOGY,
                    confidence=0.88,
                    rationale="Uses DPR method.",
                )
            raise ValueError(f"Unexpected schema: {name}")

        return RunnableLambda(_invoke)


@pytest.mark.anyio
async def test_contextual_explainer_separates_facts_and_reports_stub_uncertainty() -> None:
    store = InMemoryKGStore()
    stub_paper = PaperNode(
        id="paper-stub",
        canonical_name="DPR",
        title="Dense Passage Retrieval",
        ingested=False,
    )
    store.nodes[stub_paper.id] = stub_paper

    explainer = ContextualExplainer(graph_port=store, passage_port=store, llm=None)
    result = await explainer.explain("paper-stub", question="What metrics did DPR achieve?")
    assert result is not None
    assert result.generated_explanation is None
    assert any("not been ingested yet" in note for note in result.uncertainty_notes)
    assert any("LLM synthesis is not configured" in note for note in result.uncertainty_notes)


@pytest.mark.anyio
async def test_fastapi_upload_graph_explore_explain_and_hitl_resume(tmp_path: Path) -> None:
    fastapi = pytest.importorskip("fastapi")
    assert fastapi is not None

    from athena.api.dependencies import AppContainer
    from athena.api.main import create_app

    store = InMemoryKGStore()
    # Seed an ambiguous Technology node with high Jaccard overlap ('Dense vector search' vs 'Dense vector similarity search')
    existing_faiss = KGNode(
        id="node-faiss-existing",
        entity_type=EntityType.TECHNOLOGY,
        canonical_name="FAISS",
        description="Dense vector similarity search library",
    )
    store.nodes[existing_faiss.id] = existing_faiss

    cfg = KGConfig(use_grobid=False, pdf_storage_dir=tmp_path / "pdfs")
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(404)))
    container = AppContainer(
        kg_config=cfg,
        store=store,
        llm=_ApiFakeLLM(),
        pdf_dir=tmp_path / "pdfs",
        http_client=mock_http,
    )
    app = create_app(container)

    pdf_bytes = _make_pdf_bytes()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/health")
        assert health.status_code == 200

        # Upload PDF -> creates background job
        up = await client.post(
            "/api/v1/papers/upload",
            files={"file": ("rag.pdf", pdf_bytes, "application/pdf")},
        )
        assert up.status_code == 202
        up_data = up.json()
        doc_id = up_data["document_id"]
        job_id = up_data["job_id"]
        assert up_data["deduplicated"] is False

        # Duplicate SHA-256 upload deduplicates immediately
        dup = await client.post(
            "/api/v1/papers/upload",
            files={"file": ("rag_copy.pdf", pdf_bytes, "application/pdf")},
        )
        assert dup.status_code == 202
        assert dup.json()["deduplicated"] is True
        assert dup.json()["document_id"] == doc_id

        await container.worker.wait_for_job(job_id)

        job_resp = await client.get(f"/api/v1/jobs/{job_id}")
        assert job_resp.status_code == 200
        assert job_resp.json()["status"] == "completed"

        # Graph neighborhood & search
        nb = await client.get("/api/v1/graph/neighborhood", params={"paper_id": doc_id, "limit": 20})
        assert nb.status_code == 200
        nb_data = nb.json()
        assert len(nb_data["nodes"]) >= 3
        assert len(nb_data["edges"]) >= 2

        search = await client.get("/api/v1/graph/search", params={"q": "RAG"})
        assert search.status_code == 200
        rag_nodes = search.json()
        assert rag_nodes
        rag_id = rag_nodes[0]["id"]

        # Expand node
        exp = await client.post("/api/v1/graph/expand", json={"node_id": rag_id, "limit": 10})
        assert exp.status_code == 200
        assert len(exp.json()["edges"]) >= 1

        # Path between RAG and FAISS
        path_resp = await client.get(
            "/api/v1/graph/path",
            params={"source_id": rag_id, "target_id": "node-faiss-existing"},
        )
        assert path_resp.status_code == 200
        assert len(path_resp.json()["edges"]) >= 1

        # Contextual Intelligence explain
        explain = await client.post(
            f"/api/v1/entities/{rag_id}/explain",
            json={"question": "How does RAG use FAISS?", "paper_id": doc_id},
        )
        assert explain.status_code == 200
        exp_data = explain.json()
        assert len(exp_data["extracted_facts"]) >= 1
        assert len(exp_data["passages"]) >= 1
        assert "FAISS" in exp_data["generated_explanation"]

        # Paper citations & highlights
        cits = await client.get(f"/api/v1/papers/{doc_id}/citations")
        assert cits.status_code == 200
        assert len(cits.json()["citations"]) == 1
        assert cits.json()["citations"][0]["ingested"] is False

        hls = await client.get(f"/api/v1/papers/{doc_id}/highlights")
        assert hls.status_code == 200
        assert len(hls.json()["highlights"]) >= 1

        pdf_resp = await client.get(f"/api/v1/papers/{doc_id}/pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
