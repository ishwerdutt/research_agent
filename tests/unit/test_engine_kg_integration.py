import io
import json
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
import pymupdf

from athena.config import AthenaConfig
from athena.desktop.services.agent_service import AgentService
from athena.engine.kg_bridge import EngineKGBridge
from athena.engine.stdio_server import EngineServer
from athena.kg.config import KGConfig
from athena.kg.extraction import EntityBatchOutput, RelationshipBatchOutput
from athena.kg.resolution import CitationPurposeVerdict
from athena.kg.schemas import CitationPurpose


class _EngineFakeLLM(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "engine-fake-llm"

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
                    message=AIMessage(content="RAG uses FAISS [RAG Paper, p. 1].")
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
                                "description": "Vector search library.",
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
                                "confidence": 0.93,
                                "is_inferred": False,
                            }
                        ]
                    }
                )
            if name == "CitationPurposeVerdict":
                return CitationPurposeVerdict(
                    purpose=CitationPurpose.METHODOLOGY, confidence=0.9, rationale="Method"
                )
            raise ValueError(f"Unexpected schema {name}")

        return RunnableLambda(_invoke)


def _create_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (54, 54),
        "Retrieval-Augmented Generation\n"
        "1 Methods\n"
        "RAG uses FAISS for dense retrieval [1].\n\n"
        "References\n"
        "[1] Karpukhin et al. Dense Passage Retrieval. 2020.",
    )
    doc.save(str(path))
    doc.close()


def test_engine_server_kg_rpc_and_persistence_across_restart(tmp_path: Path) -> None:
    service = AgentService(workspace_base_dir=tmp_path / "ws")
    project = service.create_project("demo", name="Demo")
    pdf_path = project.paper_dir / "rag.pdf"
    _create_pdf(pdf_path)
    bridge = EngineKGBridge(
        workspace_base_dir=service.workspace_manager.base_dir,
        athena_config=AthenaConfig(),
        kg_config=KGConfig(use_grobid=False),
        event_bus=service.event_bus,
        llm=_EngineFakeLLM(),
    )

    requests = [
        {
            "id": "1",
            "method": "kg_ingest_paper",
            "params": {"project_id": "demo", "pdf_path": str(pdf_path), "document_id": "doc-1"},
        },
        {"id": "2", "method": "kg_neighborhood", "params": {"paper_id": "doc-1"}},
        {"id": "3", "method": "kg_search", "params": {"query": "RAG"}},
        {"id": "4", "method": "kg_paper_highlights", "params": {"document_id": "doc-1"}},
        {"id": "5", "method": "kg_paper_citations", "params": {"document_id": "doc-1"}},
        {"id": "6", "method": "shutdown", "params": {}},
    ]
    in_stream = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    out_stream = io.StringIO()

    server = EngineServer(
        service,
        input_stream=in_stream,
        output_stream=out_stream,
        emit_ready=False,
        kg_bridge=bridge,
    )
    exit_code = server.serve()
    assert exit_code == 0

    frames = [json.loads(line) for line in out_stream.getvalue().splitlines() if line.strip()]
    responses = {f["id"]: f for f in frames if f.get("type") == "response"}
    assert responses["1"]["ok"] is True
    assert responses["1"]["result"]["status"] == "indexed"
    assert len(responses["2"]["result"]["nodes"]) >= 3
    rag_id = responses["3"]["result"]["nodes"][0]["id"]
    assert len(responses["4"]["result"]["highlights"]) >= 1
    assert len(responses["5"]["result"]["citations"]) == 1

    # Simulate desktop app restart: reload snapshot from kg_store.json
    restarted_bridge = EngineKGBridge(
        workspace_base_dir=service.workspace_manager.base_dir,
        athena_config=AthenaConfig(),
        kg_config=KGConfig(use_grobid=False),
        llm=_EngineFakeLLM(),
    )
    explained = restarted_bridge.explain_entity(
        {"entity_id": rag_id, "question": "How does RAG work?", "synthesize": True}
    )
    assert "FAISS" in explained["explanation"]["generated_explanation"]
    assert len(explained["explanation"]["extracted_facts"]) >= 1


def test_chatbot_agent_service_registers_and_runs_kg_tools(tmp_path: Path) -> None:
    from athena.core.harness.dispatcher import ToolDispatcher
    from athena.core.harness.policy import PolicyContext
    from athena.core.messages import ToolCallRequest
    from athena.tools import ToolRegistry
    from athena.tools.kg import register_kg_tools

    service = AgentService(workspace_base_dir=tmp_path / "ws")
    project = service.create_project("demo", name="Demo")
    pdf_path = project.paper_dir / "rag.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    _create_pdf(pdf_path)
    bridge = EngineKGBridge(
        workspace_base_dir=service.workspace_manager.base_dir,
        athena_config=AthenaConfig(),
        kg_config=KGConfig(use_grobid=False),
        event_bus=service.event_bus,
        llm=_EngineFakeLLM(),
    )
    service._kg_bridge = bridge

    registry = ToolRegistry()
    register_kg_tools(
        registry,
        service.get_kg_bridge,
        project_id=project.project_id,
        paper_dir=project.paper_dir,
    )
    dispatcher = ToolDispatcher(registry=registry)
    ctx = PolicyContext(workspace_root=project.root)

    built = dispatcher.dispatch(
        ToolCallRequest(call_id="kg-1", name="build_paper_knowledge_graph", arguments={}),
        context=ctx,
    )
    assert built.output.status == "indexed"  # type: ignore[union-attr]
    assert built.output.node_count >= 3  # type: ignore[union-attr]

    searched = dispatcher.dispatch(
        ToolCallRequest(
            call_id="kg-2",
            name="search_knowledge_graph",
            arguments={"query": "RAG"},
        ),
        context=ctx,
    )
    assert searched.output.total >= 1  # type: ignore[union-attr]
    rag_id = searched.output.nodes[0]["id"]  # type: ignore[union-attr]

    explained = dispatcher.dispatch(
        ToolCallRequest(
            call_id="kg-3",
            name="explain_knowledge_graph_entity",
            arguments={"entity_id": rag_id},
        ),
        context=ctx,
    )
    assert len(explained.output.explanation["extracted_facts"]) >= 1  # type: ignore[union-attr]
