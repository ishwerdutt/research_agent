from typing import Any, Literal

from pydantic import BaseModel, Field

from athena.core.events import AthenaEvent
from athena.desktop.services.agent_service import ServiceTurnResult
from athena.research import ResearchPaper
from athena.sandbox import ProjectWorkspace

ENGINE_PROTOCOL_VERSION = "0.1.0"

EngineMethod = Literal[
    "ping",
    "list_projects",
    "create_project",
    "load_project",
    "ingest_paper",
    "list_papers",
    "search_papers",
    "list_executions",
    "start_task",
    "resume_task",
    "kg_ingest_paper",
    "kg_neighborhood",
    "kg_expand_node",
    "kg_search",
    "kg_find_path",
    "kg_explain_entity",
    "kg_list_merges",
    "kg_decide_merge",
    "kg_paper_highlights",
    "kg_paper_citations",
    "shutdown",
]


class EngineRequest(BaseModel):
    """Inbound NDJSON command frame sent by a host process (e.g., Rust/Tauri)."""

    id: str = Field(min_length=1)
    method: EngineMethod
    params: dict[str, Any] = Field(default_factory=dict)


class EngineError(BaseModel):
    """Structured error payload returned when an engine request fails."""

    code: str
    message: str


class EngineResponse(BaseModel):
    """Outbound NDJSON response frame matching an EngineRequest id."""

    type: Literal["response"] = "response"
    id: str
    method: str
    ok: bool
    result: dict[str, Any] | None = None
    error: EngineError | None = None


class EngineReadyFrame(BaseModel):
    """Handshake frame emitted once when the stdio server starts listening."""

    type: Literal["ready"] = "ready"
    version: str = ENGINE_PROTOCOL_VERSION
    workspace_base_dir: str
    model_name: str = ""
    api_mode: str = ""


class EngineEventFrame(BaseModel):
    """Real-time EventBus frame forwarded to the host while tasks run."""

    type: Literal["event"] = "event"
    event: dict[str, Any]


def serialize_project(project: ProjectWorkspace) -> dict[str, Any]:
    """Serialize a ProjectWorkspace into JSON-safe primitives."""
    return {
        "project_id": project.project_id,
        "root": str(project.root),
        "metadata": project.metadata.model_dump(mode="json"),
    }


def serialize_paper(paper: ResearchPaper) -> dict[str, Any]:
    """Serialize a ResearchPaper summary without duplicating full page blobs."""
    return {
        "document_id": paper.document_id,
        "title": paper.title,
        "authors": list(paper.authors),
        "source_path": paper.source_path,
        "sha256": paper.sha256,
        "page_count": paper.page_count,
        "metadata": dict(paper.metadata),
        "sections": [section.model_dump(mode="json") for section in paper.sections],
    }


def serialize_event(event: AthenaEvent) -> dict[str, Any]:
    """Serialize an AthenaEvent into a JSON-ready dictionary."""
    return event.model_dump(mode="json")


def serialize_turn_result(result: ServiceTurnResult) -> dict[str, Any]:
    """Serialize a ServiceTurnResult dataclass into JSON-safe primitives."""
    return {
        "thread_id": result.thread_id,
        "run_id": result.run_id,
        "status": result.status,
        "route": result.route,
        "answer": result.answer,
        "interrupt_payload": result.interrupt_payload,
        "verification_report": result.verification_report,
        "evidence_record": (
            result.evidence_record.model_dump(mode="json")
            if result.evidence_record is not None
            else None
        ),
        "artifacts": list(result.artifacts),
        "citations": [ref.model_dump(mode="json") for ref in result.citations],
        "traces": list(result.traces),
        "error": result.error,
    }
