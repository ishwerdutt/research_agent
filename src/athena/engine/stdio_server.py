import json
from pathlib import Path
import queue
import sys
import threading
from typing import Any, TextIO

from pydantic import ValidationError

from athena.core.events import AthenaEvent
from athena.core.harness.errors import AthenaError
from athena.desktop.services.agent_service import AgentService
from athena.engine.kg_bridge import EngineKGBridge
from athena.memory import EvidenceStore
from athena.engine.protocol import (
    ENGINE_PROTOCOL_VERSION,
    EngineError,
    EngineEventFrame,
    EngineReadyFrame,
    EngineRequest,
    EngineResponse,
    serialize_event,
    serialize_paper,
    serialize_project,
    serialize_turn_result,
)


class EngineServer:
    """Line-delimited JSON (NDJSON) server wrapping AgentService and EventBus."""

    def __init__(
        self,
        service: AgentService,
        *,
        input_stream: TextIO | None = None,
        output_stream: TextIO | None = None,
        emit_ready: bool = True,
        kg_bridge: EngineKGBridge | None = None,
    ) -> None:
        self._service = service
        self._input = input_stream if input_stream is not None else sys.stdin
        self._output = output_stream if output_stream is not None else sys.stdout
        self._emit_ready = emit_ready
        self._write_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._sub_id: str | None = None
        self._event_queue: queue.Queue[AthenaEvent] | None = None
        self._event_thread: threading.Thread | None = None
        self._kg = kg_bridge

    def _get_kg(self) -> EngineKGBridge:
        if self._kg is not None:
            return self._kg
        return self._service.get_kg_bridge()

    def serve(self) -> int:
        """Process NDJSON requests until EOF or shutdown, streaming EventBus events."""
        self._start_event_forwarder()
        try:
            if self._emit_ready:
                ready = EngineReadyFrame(
                    workspace_base_dir=str(self._service.workspace_manager.base_dir),
                    model_name=self._service.config.model_name,
                    api_mode=self._service.config.api_mode,
                )
                self._write_frame(ready.model_dump(mode="json"))

            for raw_line in self._input:
                line = raw_line.strip()
                if not line:
                    continue
                should_stop = self._handle_line(line)
                if should_stop:
                    break
            return 0
        finally:
            self._stop_event_forwarder()

    def _start_event_forwarder(self) -> None:
        self._stop_event.clear()
        self._sub_id, self._event_queue = self._service.event_bus.subscribe_queue()
        self._event_thread = threading.Thread(
            target=self._drain_events_loop,
            name="athena-engine-events",
            daemon=True,
        )
        self._event_thread.start()

    def _stop_event_forwarder(self) -> None:
        self._drain_pending_events()
        self._stop_event.set()
        if self._sub_id is not None:
            self._service.event_bus.unsubscribe(self._sub_id)
            self._sub_id = None
        if self._event_thread is not None:
            self._event_thread.join(timeout=2.0)
            self._event_thread = None

    def _drain_events_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._event_queue is None:
                return
            try:
                event = self._event_queue.get(timeout=0.05)
            except queue.Empty:
                continue
            self._emit_event(event)

    def _drain_pending_events(self) -> None:
        if self._event_queue is None:
            return
        while True:
            try:
                event = self._event_queue.get_nowait()
            except queue.Empty:
                break
            self._emit_event(event)

    def _emit_event(self, event: AthenaEvent) -> None:
        frame = EngineEventFrame(event=serialize_event(event))
        self._write_frame(frame.model_dump(mode="json"))

    def _write_frame(self, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        with self._write_lock:
            self._output.write(encoded + "\n")
            self._output.flush()

    def _handle_line(self, line: str) -> bool:
        req_id = "unknown"
        method = "unknown"
        try:
            raw = json.loads(line)
            if isinstance(raw, dict):
                if isinstance(raw.get("id"), str) and raw["id"]:
                    req_id = raw["id"]
                if isinstance(raw.get("method"), str) and raw["method"]:
                    method = raw["method"]
            req = EngineRequest.model_validate(raw)
        except (json.JSONDecodeError, ValidationError) as exc:
            response = EngineResponse(
                id=req_id,
                method=method,
                ok=False,
                error=EngineError(code="invalid_request", message=str(exc)),
            )
            self._write_frame(response.model_dump(mode="json"))
            return False

        try:
            result, should_stop = self._dispatch(req)
            # Flush queued lifecycle events before sending the terminal turn response.
            self._drain_pending_events()
            response = EngineResponse(
                id=req.id,
                method=req.method,
                ok=True,
                result=result,
            )
            self._write_frame(response.model_dump(mode="json"))
            return should_stop
        except AthenaError as exc:
            self._drain_pending_events()
            response = EngineResponse(
                id=req.id,
                method=req.method,
                ok=False,
                error=EngineError(code=type(exc).__name__, message=str(exc)),
            )
            self._write_frame(response.model_dump(mode="json"))
            return False
        except (ValueError, KeyError, TypeError) as exc:
            self._drain_pending_events()
            response = EngineResponse(
                id=req.id,
                method=req.method,
                ok=False,
                error=EngineError(code="invalid_params", message=str(exc)),
            )
            self._write_frame(response.model_dump(mode="json"))
            return False
        except Exception as exc:
            self._drain_pending_events()
            response = EngineResponse(
                id=req.id,
                method=req.method,
                ok=False,
                error=EngineError(code="internal_error", message=str(exc)),
            )
            self._write_frame(response.model_dump(mode="json"))
            return False

    def _dispatch(self, req: EngineRequest) -> tuple[dict[str, Any], bool]:
        params = req.params
        method = req.method

        if method == "ping":
            return {
                "version": ENGINE_PROTOCOL_VERSION,
                "model_name": self._service.config.model_name,
                "api_mode": self._service.config.api_mode,
            }, False

        if method == "shutdown":
            return {"shutting_down": True}, True

        if method == "list_projects":
            projects = self._service.list_projects()
            return {"projects": [serialize_project(p) for p in projects]}, False

        if method == "create_project":
            project_id = _require_str(params, "project_id")
            project = self._service.create_project(
                project_id,
                name=params.get("name"),
                paper_title=str(params.get("paper_title") or ""),
                paper_filename=str(params.get("paper_filename") or ""),
                exist_ok=bool(params.get("exist_ok", True)),
            )
            return {"project": serialize_project(project)}, False

        if method == "load_project":
            project_id = _require_str(params, "project_id")
            project = self._service.load_project(project_id)
            return {"project": serialize_project(project)}, False

        if method == "ingest_paper":
            project_id = _require_str(params, "project_id")
            pdf_path = _require_str(params, "pdf_path")
            project = self._service.load_project(project_id)
            paper = self._service.ingest_paper(
                project,
                Path(pdf_path),
                document_id=params.get("document_id"),
            )
            return {"paper": serialize_paper(paper)}, False

        if method == "list_papers":
            project_id = _require_str(params, "project_id")
            project = self._service.load_project(project_id)
            index = self._service.get_paper_index(project)
            return {"papers": [serialize_paper(p) for p in index.list_papers()]}, False

        if method == "search_papers":
            project_id = _require_str(params, "project_id")
            query = _require_str(params, "query")
            top_k = int(params.get("top_k", 6))
            project = self._service.load_project(project_id)
            index = self._service.get_paper_index(project)
            refs = index.search(query, top_k=top_k) if index.list_papers() else []
            return {"citations": [r.model_dump(mode="json") for r in refs]}, False

        if method == "list_executions":
            project_id = _require_str(params, "project_id")
            limit = int(params.get("limit", 30))
            project = self._service.load_project(project_id)
            db_path = project.outputs_dir / "evidence.sqlite"
            if not db_path.is_file():
                return {"executions": []}, False
            store = EvidenceStore(db_path)
            records = store.list_executions(project_id=project.project_id, limit=limit)
            return {"executions": [r.model_dump(mode="json") for r in records]}, False

        if method == "start_task":
            project_id = _require_str(params, "project_id")
            user_input = _require_str(params, "user_input")
            project = self._service.load_project(project_id)
            result = self._service.start_task(
                project,
                user_input,
                thread_id=params.get("thread_id"),
                max_repairs=int(params.get("max_repairs", 2)),
            )
            return {"turn": serialize_turn_result(result)}, False

        if method == "resume_task":
            project_id = _require_str(params, "project_id")
            thread_id = _require_str(params, "thread_id")
            if "resume_value" not in params:
                raise KeyError("Missing required parameter 'resume_value'.")
            project = self._service.load_project(project_id)
            result = self._service.resume_task(
                project,
                params["resume_value"],
                thread_id=thread_id,
            )
            return {"turn": serialize_turn_result(result)}, False

        if method == "kg_ingest_paper":
            project_id = _require_str(params, "project_id")
            pdf_path = _require_str(params, "pdf_path")
            project = self._service.load_project(project_id)
            resolved_pdf = Path(pdf_path).resolve()
            ws_root = self._service.workspace_manager.base_dir.resolve()
            if not (
                resolved_pdf.is_relative_to(project.root.resolve())
                or resolved_pdf.is_relative_to(ws_root)
            ):
                raise PermissionError(
                    f"PDF path '{pdf_path}' escapes project and workspace directories."
                )
            return self._get_kg().ingest_paper(
                project_id=project_id,
                pdf_path=str(resolved_pdf),
                document_id=params.get("document_id"),
            ), False

        if method == "kg_neighborhood":
            return self._get_kg().neighborhood(params), False

        if method == "kg_expand_node":
            _require_str(params, "node_id")
            return self._get_kg().expand_node(params), False

        if method == "kg_search":
            return self._get_kg().search(params), False

        if method == "kg_find_path":
            _require_str(params, "source_id")
            _require_str(params, "target_id")
            return self._get_kg().find_path(params), False

        if method == "kg_explain_entity":
            _require_str(params, "entity_id")
            return self._get_kg().explain_entity(params), False

        if method == "kg_list_merges":
            return self._get_kg().list_merges(), False

        if method == "kg_decide_merge":
            merge_id = _require_str(params, "merge_id")
            decision = _require_str(params, "decision")
            return self._get_kg().decide_merge(merge_id=merge_id, decision=decision), False

        if method == "kg_paper_highlights":
            document_id = _require_str(params, "document_id")
            return self._get_kg().paper_highlights(document_id), False

        if method == "kg_paper_citations":
            document_id = _require_str(params, "document_id")
            return self._get_kg().paper_citations(document_id), False

        raise ValueError(f"Unsupported engine method: {method!r}")


def _require_str(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Parameter '{key}' must be a non-empty string.")
    return value
