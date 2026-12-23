from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest

from athena.api.dependencies import AppContainer
from athena.api.main import create_app
from athena.core.messages import HarnessMessage, ModelResponse
from athena.desktop.services import AgentService
from athena.kg.config import KGConfig
from athena.kg.storage.repositories import InMemoryKGStore


class _DummyModelClient:
    def generate(self, messages: list[HarnessMessage], tools: Any = None, **kwargs: Any) -> ModelResponse:
        return ModelResponse(content="Web assistant response ok.")

    def generate_structured(self, messages: list[HarnessMessage], output_schema: Any, **kwargs: Any) -> Any:
        from athena.graph.routing import SupervisorClassification

        if output_schema.__name__ == "SupervisorClassification":
            return SupervisorClassification(route="general", topic="general")
        raise AssertionError(f"Unexpected schema {output_schema}")


class _DummyLLM:
    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        from langchain_core.runnables import RunnableLambda

        return RunnableLambda(lambda _: None)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        from langchain_core.messages import AIMessage

        return AIMessage(content="ok")


def _make_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Flash Attention Summary\n\n"
        "1 Introduction\n"
        "IO-aware exact attention reduces HBM memory reads dramatically.\n",
    )
    data = doc.tobytes()
    doc.close()
    return data


@pytest.mark.anyio
async def test_workbench_api_projects_files_papers_executions_and_assistant(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    service = AgentService(
        workspace_base_dir=ws_dir,
        model_client=_DummyModelClient(),
    )
    container = AppContainer(
        kg_config=KGConfig(use_grobid=False, pdf_storage_dir=tmp_path / "pdfs"),
        store=InMemoryKGStore(),
        llm=_DummyLLM(),  # type: ignore[arg-type]
        pdf_dir=tmp_path / "pdfs",
        workspace_base_dir=ws_dir,
        agent_service=service,
    )
    app = create_app(container)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        status = await client.get("/api/v1/workbench/status")
        assert status.status_code == 200
        assert status.json()["backend"] == "fastapi"

        # Create & list project
        created = await client.post(
            "/api/v1/workbench/projects",
            json={"project_id": "web-demo", "name": "Web Demo"},
        )
        assert created.status_code == 201
        assert created.json()["project"]["project_id"] == "web-demo"

        listed = await client.get("/api/v1/workbench/projects")
        assert listed.status_code == 200
        assert len(listed.json()["projects"]) == 1

        # Write & read file, block path traversal
        put_res = await client.put(
            "/api/v1/workbench/projects/web-demo/files/content",
            json={"path": "source/hello.py", "content": "def greet():\n    return 'hi'\n"},
        )
        assert put_res.status_code == 200

        get_res = await client.get(
            "/api/v1/workbench/projects/web-demo/files/content",
            params={"path": "source/hello.py"},
        )
        assert get_res.status_code == 200
        assert "return 'hi'" in get_res.json()["content"]

        escape = await client.get(
            "/api/v1/workbench/projects/web-demo/files/content",
            params={"path": "../escape.py"},
        )
        assert escape.status_code == 403

        # Unified diff preview
        diff_res = await client.post(
            "/api/v1/workbench/projects/web-demo/assistant/diff",
            json={"path": "source/hello.py", "proposed_content": "def greet():\n    return 'hello'\n"},
        )
        assert diff_res.status_code == 200
        assert diff_res.json()["additions"] == 1
        assert diff_res.json()["deletions"] == 1
        assert "+    return 'hello'" in diff_res.json()["diff"]

        # Upload & search paper + serve PDF
        up = await client.post(
            "/api/v1/workbench/projects/web-demo/papers/upload",
            files={"file": ("flash.pdf", _make_pdf_bytes(), "application/pdf")},
        )
        assert up.status_code == 201
        doc_id = up.json()["paper"]["document_id"]

        search = await client.post(
            "/api/v1/workbench/projects/web-demo/papers/search",
            json={"query": "HBM memory reads", "top_k": 3},
        )
        assert search.status_code == 200
        assert len(search.json()["citations"]) >= 1

        pdf_resp = await client.get(
            f"/api/v1/workbench/projects/web-demo/papers/{doc_id}/pdf"
        )
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"

        # Execution bundle detail
        exec_dir = ws_dir / "projects" / "web-demo" / "outputs" / "execution_exec-1"
        exec_dir.mkdir(parents=True)
        (exec_dir / "stdout.log").write_text("1 passed\n", encoding="utf-8")
        (exec_dir / "stderr.log").write_text("", encoding="utf-8")
        (exec_dir / "execution.json").write_text('{"exit_code": 0}', encoding="utf-8")

        detail = await client.get("/api/v1/workbench/projects/web-demo/executions/exec-1")
        assert detail.status_code == 200
        assert "1 passed" in detail.json()["stdout"]
        assert detail.json()["execution"]["exit_code"] == 0

        # Assistant turn
        turn = await client.post(
            "/api/v1/workbench/projects/web-demo/assistant/start",
            json={"user_input": "Explain this paper"},
        )
        assert turn.status_code == 200
        assert "Web assistant response ok." in turn.json()["turn"]["answer"]

        # Guardrails: block writes to read-only paper/ and project.toml / sqlite
        for forbidden_path in ("paper/evil.pdf", "project.toml", "outputs/evidence.sqlite"):
            bad_write = await client.put(
                "/api/v1/workbench/projects/web-demo/files/content",
                json={"path": forbidden_path, "content": "nope"},
            )
            assert bad_write.status_code == 403

        # Guardrails: reject invalid PDF magic bytes
        bad_pdf = await client.post(
            "/api/v1/workbench/projects/web-demo/papers/upload",
            files={"file": ("fake.pdf", b"not a real pdf", "application/pdf")},
        )
        assert bad_pdf.status_code == 400

        # Guardrails: raw active file (svg/html) gets nosniff + attachment disposition
        svg_path = ws_dir / "projects" / "web-demo" / "outputs" / "diagram.svg"
        svg_path.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        raw_svg = await client.get(
            "/api/v1/workbench/projects/web-demo/files/raw",
            params={"path": "outputs/diagram.svg"},
        )
        assert raw_svg.status_code == 200
        assert raw_svg.headers.get("x-content-type-options") == "nosniff"
        assert "attachment" in raw_svg.headers.get("content-disposition", "")

        # CORS: explicit origins allowed, arbitrary origin not reflected with credentials
        cors_ok = await client.options(
            "/api/v1/workbench/status",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert cors_ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
        cors_bad = await client.options(
            "/api/v1/workbench/status",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert cors_bad.headers.get("access-control-allow-origin") is None


@pytest.mark.anyio
async def test_snapshot_atomicity_worker_sse_and_agent_graph_cache(tmp_path: Path) -> None:
    import json

    from athena.kg.schemas import EntityType, KGNode
    from athena.kg.storage.snapshot import load_kg_snapshot, save_kg_snapshot

    # Atomic snapshot save & resilient load (skips malformed entries)
    store = InMemoryKGStore()
    node = KGNode(id="n1", entity_type=EntityType.CONCEPT, canonical_name="Attention")
    store.nodes[node.id] = node
    snap = tmp_path / "kg_store.json"
    save_kg_snapshot(store, snap)

    raw = json.loads(snap.read_text(encoding="utf-8"))
    raw["nodes"].append({"bad": "record"})
    snap.write_text(json.dumps(raw), encoding="utf-8")

    reloaded = InMemoryKGStore()
    skipped = load_kg_snapshot(reloaded, snap)
    assert skipped == 1
    assert "n1" in reloaded.nodes

    # Late SSE subscribe on an interrupted job returns awaiting_review immediately
    ws_dir = tmp_path / "ws"
    service = AgentService(workspace_base_dir=ws_dir, model_client=_DummyModelClient())
    container = AppContainer(
        kg_config=KGConfig(use_grobid=False),
        store=reloaded,
        llm=_DummyLLM(),  # type: ignore[arg-type]
        workspace_base_dir=ws_dir,
        agent_service=service,
    )
    container.store.jobs["job-int"] = {
        "job_id": "job-int",
        "document_id": "doc-1",
        "status": "interrupted",
        "current_stage": "human_merge_gate",
        "progress_pct": 80,
        "error_message": None,
        "pending_merge_ids": ["m1"],
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    frames = [frame async for frame in container.worker.subscribe("job-int")]
    assert len(frames) == 1
    assert '"event": "awaiting_review"' in frames[0]

    # Duplicate / missing-checkpoint merge review returns 409
    container.store.pending_merges["m1"] = {
        "id": "m1",
        "job_id": "job-int",
        "decision": "pending",
    }
    app = create_app(container)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post(
            "/api/v1/reviews/merges/m1/decide",
            json={"decision": "approved_merge"},
        )
        assert res.status_code == 409
        dup = await client.post(
            "/api/v1/reviews/merges/m1/decide",
            json={"decision": "rejected_new_entity"},
        )
        assert dup.status_code == 409

    # AgentService caches compiled graph across turns and invalidates on paper ingest
    project = service.create_project("cache-proj")
    idx = service.get_paper_index(project)
    g1 = service._compile_project_graph(project, idx)
    g2 = service._compile_project_graph(project, idx)
    assert g1 is g2
    tmp_pdf = tmp_path / "sample.pdf"
    tmp_pdf.write_bytes(_make_pdf_bytes())
    service.ingest_paper(project, tmp_pdf)
    g3 = service._compile_project_graph(project, service.get_paper_index(project))
    assert g3 is not g1


@pytest.mark.anyio
async def test_honest_status_bm25_mode_hint_and_project_kg_sync(tmp_path: Path) -> None:
    from athena.research.models import DocumentChunk

    ws_dir = tmp_path / "ws"
    service = AgentService(workspace_base_dir=ws_dir, model_client=_DummyModelClient())
    store = InMemoryKGStore()
    store.documents["d1"] = {"id": "d1", "title": "BM25 Test"}
    store.chunks_by_doc["d1"] = [
        DocumentChunk(
            chunk_id="c1",
            document_id="d1",
            page_number=1,
            section="Intro",
            text="common " * 40 + "attention",
            token_count=41,
        ),
        DocumentChunk(
            chunk_id="c2",
            document_id="d1",
            page_number=2,
            section="Method",
            text="sparseflash attention kernel optimizes memory bandwidth",
            token_count=6,
        ),
    ]
    hits = await store.search_passages("sparseflash attention", top_k=2)
    assert len(hits) == 2
    assert hits[0].page_number == 2
    assert hits[0].score > hits[1].score

    container = AppContainer(
        kg_config=KGConfig(use_grobid=False, pdf_storage_dir=tmp_path / "pdfs"),
        store=store,
        llm=_DummyLLM(),  # type: ignore[arg-type]
        pdf_dir=tmp_path / "pdfs",
        workspace_base_dir=ws_dir,
        agent_service=service,
    )
    app = create_app(container)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        st = (await client.get("/api/v1/workbench/status")).json()
        assert st["storage"]["kg_storage"] == "in_memory_json"
        assert st["storage"]["semantic_embeddings"] is False
        assert st["services"]["grobid_reachable"] is False

        await client.post(
            "/api/v1/workbench/projects",
            json={"project_id": "sync-demo", "name": "Sync Demo"},
        )
        up = await client.post(
            "/api/v1/workbench/projects/sync-demo/papers/upload",
            files={"file": ("flash.pdf", _make_pdf_bytes(), "application/pdf")},
        )
        doc_id = up.json()["paper"]["document_id"]

        sync_res = await client.post(
            f"/api/v1/workbench/projects/sync-demo/papers/{doc_id}/ingest-kg"
        )
        assert sync_res.status_code == 202
        assert sync_res.json()["deduplicated"] is False

        sync_dup = await client.post(
            f"/api/v1/workbench/projects/sync-demo/papers/{doc_id}/ingest-kg"
        )
        assert sync_dup.status_code == 202
        assert sync_dup.json()["deduplicated"] is True

        # Mode hint bypasses classification and routes directly
        turn = await client.post(
            "/api/v1/workbench/projects/sync-demo/assistant/start",
            json={
                "user_input": "Hello",
                "mode_hint": "Knowledge Mode",
                "active_file": "source/foo.py",
            },
        )
        assert turn.status_code == 200
        assert turn.json()["turn"]["route"] == "general"
