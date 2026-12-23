from dataclasses import dataclass, field
from pathlib import Path
import shutil
import threading
from typing import Any, Literal
from uuid import uuid4

from langgraph.types import Command

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness.dispatcher import ToolDispatcher
from athena.core.harness.errors import ToolError
from athena.core.harness.model_client import ModelClient, OpenAIModelClient
from athena.graph import build_supervisor_graph
from athena.memory import EvidenceRecord, EvidenceStore
from athena.research import EvidenceReference, PaperIndex, ResearchPaper
from athena.sandbox import ArtifactCollector, ProjectWorkspace, ProjectWorkspaceManager
from athena.sandbox.result import ExecutionResult
from athena.tools import ToolRegistry
from athena.tools.execution import register_execution_tools
from athena.tools.kg import register_kg_tools
from athena.tools.paper import register_paper_tools
from athena.tools.visualization import register_visualization_tools
from athena.tools.workspace import register_workspace_tools
from athena.verification import VerificationReport, build_verification_report

ServiceTurnStatus = Literal[
    "completed",
    "awaiting_approval",
    "awaiting_answer",
    "failed",
]


@dataclass
class ServiceTurnResult:
    """Normalized response returned by AgentService for GUI or headless callers."""

    thread_id: str
    run_id: str
    status: ServiceTurnStatus
    route: str = "general"
    answer: str = ""
    interrupt_payload: dict[str, Any] | None = None
    verification_report: dict[str, Any] | None = None
    evidence_record: EvidenceRecord | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    citations: list[EvidenceReference] = field(default_factory=list)
    traces: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class AgentService:
    """GUI-agnostic application service orchestrating projects, papers, LangGraph, and bwrap."""

    def __init__(
        self,
        *,
        workspace_base_dir: str | Path = "athena_workspace",
        model_client: ModelClient | None = None,
        config: AthenaConfig | None = None,
        event_bus: EventBus | None = None,
        kg_bridge: Any = None,
    ) -> None:
        self._config = config or AthenaConfig()
        self._custom_model_client = model_client
        self._model_client = model_client or OpenAIModelClient(self._config)
        self._event_bus = event_bus or EventBus()
        self._workspace_manager = ProjectWorkspaceManager(base_dir=workspace_base_dir)
        self._paper_indexes: dict[str, PaperIndex] = {}
        self._compiled_graphs: dict[str, tuple[Any, Any]] = {}
        self._graph_lock = threading.Lock()
        self._kg_bridge: Any = kg_bridge

    def get_kg_bridge(self) -> Any:
        """Lazily construct and return the shared EngineKGBridge for this workspace."""
        if self._kg_bridge is None:
            from athena.engine.kg_bridge import EngineKGBridge

            self._kg_bridge = EngineKGBridge(
                workspace_base_dir=self._workspace_manager.base_dir,
                athena_config=self._config,
                event_bus=self._event_bus,
            )
        return self._kg_bridge

    @property
    def config(self) -> AthenaConfig:
        return self._config

    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    @property
    def workspace_manager(self) -> ProjectWorkspaceManager:
        return self._workspace_manager

    def create_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        paper_title: str = "",
        paper_filename: str = "",
        exist_ok: bool = True,
    ) -> ProjectWorkspace:
        return self._workspace_manager.create_project(
            project_id,
            name=name,
            paper_title=paper_title,
            paper_filename=paper_filename,
            exist_ok=exist_ok,
        )

    def load_project(self, project_id: str) -> ProjectWorkspace:
        return self._workspace_manager.load_project(project_id)

    def list_projects(self) -> list[ProjectWorkspace]:
        return self._workspace_manager.list_projects()

    def get_paper_index(self, project: ProjectWorkspace) -> PaperIndex:
        index = self._paper_indexes.get(project.project_id)
        if index is not None:
            return index
        index = PaperIndex()
        if project.paper_dir.is_dir():
            for pdf in sorted(project.paper_dir.glob("*.pdf")):
                index.ingest_pdf(pdf)
        self._paper_indexes[project.project_id] = index
        return index

    def ingest_paper(
        self,
        project: ProjectWorkspace,
        pdf_path: str | Path,
        *,
        document_id: str | None = None,
    ) -> ResearchPaper:
        src = Path(pdf_path).resolve()
        if not src.is_file():
            raise ToolError(f"PDF file not found: '{src}'.")
        dest = project.resolve_path(Path("paper") / src.name)
        if src != dest:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        index = self.get_paper_index(project)
        try:
            paper = index.ingest_pdf(dest, document_id=document_id)
        except Exception:
            if src != dest and dest.exists():
                dest.unlink(missing_ok=True)
            raise
        # Invalidate cached compiled graph and close its SQLite checkpointer handle.
        self._evict_cached_graph(project.root)
        return paper

    def _evict_cached_graph(self, project_root: Path) -> None:
        key = str(project_root.resolve())
        with self._graph_lock:
            entry = self._compiled_graphs.pop(key, None)
        if entry is not None:
            graph, _ = entry
            saver = getattr(graph, "checkpointer", None)
            conn = getattr(saver, "conn", None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _collect_workspace_tree(self, project: ProjectWorkspace, limit: int = 80) -> list[str]:
        rels: list[str] = []
        root = project.root.resolve()
        for sub in ("paper", "source", "tests", "experiments", "outputs"):
            subdir = root / sub
            if not subdir.is_dir():
                continue
            for entry in sorted(subdir.rglob("*"), key=lambda p: p.as_posix()):
                if not entry.is_file():
                    continue
                name = entry.name
                if name.startswith(".") or "__pycache__" in entry.parts:
                    continue
                if any(part.startswith("execution_") for part in entry.parts):
                    continue
                if name.endswith((".sqlite", ".sqlite-wal", ".sqlite-shm")):
                    continue
                rels.append(entry.relative_to(root).as_posix())
                if len(rels) >= limit:
                    return rels
        return rels

    def start_task(
        self,
        project: ProjectWorkspace,
        user_input: str,
        *,
        thread_id: str | None = None,
        max_repairs: int = 2,
        mode_hint: str | None = None,
        active_file: str | None = None,
        extra_context: str | None = None,
    ) -> ServiceTurnResult:
        """Start a new supervisor workflow turn on a project workspace."""
        active_thread_id = thread_id or uuid4().hex
        run_id = uuid4().hex
        paper_index = self.get_paper_index(project)

        citations = paper_index.search(user_input, top_k=4) if paper_index.list_papers() else []
        paper_excerpts = [
            f"[{ref.section}, p.{ref.page_number}] {ref.excerpt}"
            for ref in citations
        ]
        if active_file:
            paper_excerpts.insert(0, f"[Active UI file: {active_file}]")
        if extra_context:
            paper_excerpts.insert(0, extra_context)

        route_map = {
            "research": "learning",
            "research mode": "learning",
            "learning": "learning",
            "coding": "coding",
            "coding mode": "coding",
            "knowledge": "general",
            "knowledge mode": "general",
            "general": "general",
        }
        mapped_route = route_map.get((mode_hint or "").strip().lower(), "")

        graph = self._compile_project_graph(project, paper_index)
        artifact_baseline = ArtifactCollector().snapshot(project.root)
        # Reset per-turn fields so reusing thread_id never inherits stale errors, routes,
        # budgets, approvals, repair counts, or prior verification reports.
        initial_state: dict[str, Any] = {
            "user_input": user_input,
            "run_id": run_id,
            "thread_id": active_thread_id,
            "project_id": project.project_id,
            "workspace_root": str(project.root),
            "workspace_tree": self._collect_workspace_tree(project),
            "paper_excerpts": paper_excerpts,
            "citations": [ref.model_dump(mode="json") for ref in citations],
            "max_repairs": max_repairs,
            "route": mapped_route or "",
            "error": None,
            "answer": "",
            "budget": {},
            "repair_count": 0,
            "verification_report": None,
            "approved_call_ids": [],
            "approval_decision": None,
            "pending_approval": None,
            "proposed_files": [],
            "implementation_plan": "",
        }
        raw_state = graph.invoke(
            initial_state,
            config={"configurable": {"thread_id": active_thread_id}},
        )
        return self._to_turn_result(
            project=project,
            thread_id=active_thread_id,
            run_id=run_id,
            raw_state=raw_state,
            citations=citations,
            artifact_baseline=artifact_baseline,
        )

    def resume_task(
        self,
        project: ProjectWorkspace,
        resume_value: Any,
        *,
        thread_id: str,
    ) -> ServiceTurnResult:
        """Resume a paused LangGraph interrupt() (approval or comprehension question)."""
        paper_index = self.get_paper_index(project)
        graph = self._compile_project_graph(project, paper_index)
        artifact_baseline = ArtifactCollector().snapshot(project.root)
        raw_state = graph.invoke(
            Command(resume=resume_value),
            config={"configurable": {"thread_id": thread_id}},
        )
        raw_citations = raw_state.get("citations") or []
        citations = [EvidenceReference.model_validate(c) for c in raw_citations]
        return self._to_turn_result(
            project=project,
            thread_id=thread_id,
            run_id=str(raw_state.get("run_id") or uuid4().hex),
            raw_state=raw_state,
            citations=citations,
            artifact_baseline=artifact_baseline,
        )

    def _compile_project_graph(
        self,
        project: ProjectWorkspace,
        paper_index: PaperIndex,
    ):
        cache_key = str(project.root.resolve())
        with self._graph_lock:
            cached = self._compiled_graphs.get(cache_key)
            if cached is not None and cached[1] == self._config:
                return cached[0]

        registry = ToolRegistry()
        register_workspace_tools(registry, project.root)
        register_execution_tools(registry, project.root)
        register_paper_tools(registry, paper_index)
        register_visualization_tools(registry, project.root, event_bus=self._event_bus)
        register_kg_tools(
            registry,
            self.get_kg_bridge,
            project_id=project.project_id,
            paper_dir=project.paper_dir,
            paper_index=paper_index,
        )

        dispatcher = ToolDispatcher(registry=registry)
        db_path = project.outputs_dir / "checkpoints.sqlite"
        graph = build_supervisor_graph(
            model_client=self._custom_model_client,
            dispatcher=dispatcher,
            registry=registry,
            config=self._config,
            event_bus=self._event_bus,
            sqlite_path=db_path,
        )
        with self._graph_lock:
            old = self._compiled_graphs.get(cache_key)
            self._compiled_graphs[cache_key] = (graph, self._config)
        if old is not None:
            conn = getattr(getattr(old[0], "checkpointer", None), "conn", None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        return graph

    def _to_turn_result(
        self,
        *,
        project: ProjectWorkspace,
        thread_id: str,
        run_id: str,
        raw_state: dict[str, Any],
        citations: list[EvidenceReference],
        artifact_baseline: dict[str, tuple[int, int]] | None = None,
    ) -> ServiceTurnResult:
        interrupts = raw_state.get("__interrupt__")
        if interrupts:
            payload = dict(interrupts[0].value)
            status: ServiceTurnStatus = (
                "awaiting_approval"
                if payload.get("type") == "coding_execution_approval"
                else "awaiting_answer"
            )
            if status == "awaiting_approval":
                self._event_bus.publish(
                    AthenaEvent(
                        event_type=EventType.APPROVAL_REQUIRED,
                        run_id=run_id,
                        agent_name="coding",
                        payload=payload,
                    )
                )
            return ServiceTurnResult(
                thread_id=thread_id,
                run_id=run_id,
                status=status,
                route=str(raw_state.get("route", "general")),
                answer=str(raw_state.get("answer", "")),
                interrupt_payload=payload,
                citations=citations,
                traces=list(raw_state.get("traces") or []),
            )

        ver_report = raw_state.get("verification_report")
        artifacts = list(raw_state.get("artifacts") or [])
        # Collect only artifacts created or modified during this turn (never empty baseline {}).
        collected_disk = (
            ArtifactCollector().collect(project.root, artifact_baseline)
            if artifact_baseline is not None
            else []
        )
        existing_paths = {a.get("path") for a in artifacts if isinstance(a, dict)}
        for item in collected_disk:
            if not item.path.startswith("outputs/execution_") and item.path not in existing_paths:
                artifacts.append(item.model_dump(mode="json"))

        evidence_record: EvidenceRecord | None = None
        if ver_report is not None:
            evidence_record = self._persist_verification_evidence(
                project=project,
                run_id=run_id,
                ver_report=ver_report,
                collected_artifacts=collected_disk,
            )

        error = raw_state.get("error")
        status = "failed" if error else "completed"
        return ServiceTurnResult(
            thread_id=thread_id,
            run_id=run_id,
            status=status,
            route=str(raw_state.get("route", "general")),
            answer=str(raw_state.get("answer", "")),
            verification_report=ver_report,
            evidence_record=evidence_record,
            artifacts=artifacts,
            citations=citations,
            traces=list(raw_state.get("traces") or []),
            error=error,
        )

    @staticmethod
    def _persist_verification_evidence(
        *,
        project: ProjectWorkspace,
        run_id: str,
        ver_report: dict[str, Any],
        collected_artifacts: list[Any],
    ) -> EvidenceRecord:
        exec_id = f"{run_id[:16]}_{uuid4().hex[:6]}"
        execution = ExecutionResult(
            execution_id=exec_id,
            exit_code=0 if ver_report.get("passed") else 1,
            stdout=str(ver_report.get("output", "")),
            stderr=str(ver_report.get("error") or ""),
            command=["pytest"],
            artifacts=[
                a for a in collected_artifacts if not a.path.startswith("outputs/execution_")
            ],
        )
        report: VerificationReport = build_verification_report(execution)
        report = report.model_copy(
            update={
                "success": bool(ver_report.get("passed", False)),
                "total": int(ver_report.get("total", report.total)),
                "passed": int(ver_report.get("passed_count", report.passed)),
                "failed": int(ver_report.get("failed_count", report.failed)),
            }
        )
        store = EvidenceStore(project.outputs_dir / "evidence.sqlite")
        return store.save(
            project.root,
            execution,
            project_id=project.project_id,
            report=report,
        )
