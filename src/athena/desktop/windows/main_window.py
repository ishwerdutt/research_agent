from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMainWindow, QMessageBox, QSplitter

from athena.desktop.panels import (
    AiAssistantPanel,
    CodeEditorPanel,
    ExecutionPanel,
    PdfReaderPanel,
    ProjectExplorerPanel,
)
from athena.desktop.services.agent_service import AgentService, ServiceTurnResult
from athena.desktop.workers import AgentWorker, EventBusBridge
from athena.sandbox import ProjectWorkspace, build_unified_diff


class AthenaMainWindow(QMainWindow):
    """5-panel PySide6 research workbench wired to AgentService via QThread workers."""

    def __init__(
        self,
        service: AgentService,
        *,
        initial_project_id: str = "default-paper",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Athena v2.0 — Agentic Research Workbench")
        self.resize(1440, 880)

        self._service = service
        self._active_project: ProjectWorkspace = self._ensure_initial_project(initial_project_id)
        self._active_thread_id: str | None = None
        self._active_worker: AgentWorker | None = None

        self._explorer = ProjectExplorerPanel()
        self._pdf_reader = PdfReaderPanel()
        self._code_editor = CodeEditorPanel()
        self._assistant = AiAssistantPanel()
        self._execution = ExecutionPanel()

        self._build_layout()
        self._connect_signals()

        self._event_bridge = EventBusBridge(self._service.event_bus, self)
        self._event_bridge.event_received.connect(self._assistant.append_event)
        self._event_bridge.start()

        self._refresh_projects(self._active_project.project_id)
        self._activate_project(self._active_project)

    @property
    def explorer_panel(self) -> ProjectExplorerPanel:
        return self._explorer

    @property
    def pdf_panel(self) -> PdfReaderPanel:
        return self._pdf_reader

    @property
    def code_panel(self) -> CodeEditorPanel:
        return self._code_editor

    @property
    def assistant_panel(self) -> AiAssistantPanel:
        return self._assistant

    @property
    def execution_panel(self) -> ExecutionPanel:
        return self._execution

    def _ensure_initial_project(self, project_id: str) -> ProjectWorkspace:
        projects = self._service.list_projects()
        if projects:
            return projects[0]
        return self._service.create_project(project_id, name=project_id)

    def _build_layout(self) -> None:
        center_splitter = QSplitter(Qt.Orientation.Vertical)
        center_splitter.addWidget(self._pdf_reader)
        center_splitter.addWidget(self._code_editor)
        center_splitter.setSizes([420, 420])

        right_splitter = QSplitter(Qt.Orientation.Vertical)
        right_splitter.addWidget(self._assistant)
        right_splitter.addWidget(self._execution)
        right_splitter.setSizes([500, 340])

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(self._explorer)
        main_splitter.addWidget(center_splitter)
        main_splitter.addWidget(right_splitter)
        main_splitter.setSizes([250, 650, 540])

        self.setCentralWidget(main_splitter)

    def _connect_signals(self) -> None:
        self._explorer.project_selected.connect(self._on_project_selected)
        self._explorer.project_create_requested.connect(self._on_create_project)
        self._explorer.pdf_import_requested.connect(self._on_import_pdf)
        self._explorer.file_activated.connect(self._on_open_file)
        self._explorer.artifact_activated.connect(self._on_open_artifact)

        self._code_editor.file_saved.connect(self._on_save_file)
        self._assistant.prompt_submitted.connect(self._on_prompt_submitted)
        self._assistant.approval_submitted.connect(self._on_approval_submitted)
        self._assistant.citation_clicked.connect(self._on_citation_clicked)

    def _refresh_projects(self, active_id: str) -> None:
        self._explorer.set_projects(self._service.list_projects(), active_id=active_id)

    def _activate_project(self, project: ProjectWorkspace) -> None:
        self._active_project = project
        self._active_thread_id = None
        self._explorer.load_workspace_tree(project)
        pdfs = sorted(project.paper_dir.glob("*.pdf"))
        if pdfs:
            self._service.get_paper_index(project)
            self._pdf_reader.load_pdf(pdfs[0])

    def _on_project_selected(self, project_id: str) -> None:
        project = self._service.load_project(project_id)
        self._activate_project(project)

    def _on_create_project(self, project_id: str) -> None:
        try:
            project = self._service.create_project(project_id, name=project_id, exist_ok=True)
        except Exception as exc:
            QMessageBox.warning(self, "Invalid Project", str(exc))
            return
        self._refresh_projects(project.project_id)
        self._activate_project(project)

    def _on_import_pdf(self, pdf_path: str) -> None:
        try:
            paper = self._service.ingest_paper(self._active_project, pdf_path)
        except Exception as exc:
            QMessageBox.warning(self, "PDF Import Failed", str(exc))
            return
        self._explorer.load_workspace_tree(self._active_project)
        self._pdf_reader.load_pdf(paper.source_path)
        self._assistant.append_message("System", f"Loaded paper '{paper.title}' ({paper.page_count} pages).")

    def _on_open_file(self, rel_path: str) -> None:
        try:
            target = self._active_project.resolve_path(rel_path)
            if target.suffix.lower() == ".pdf":
                self._pdf_reader.load_pdf(target)
                return
            content = target.read_text(encoding="utf-8")
            self._code_editor.open_file(rel_path, content)
        except Exception as exc:
            self._assistant.append_message("Error", f"Could not open {rel_path}: {exc}")

    def _on_open_artifact(self, rel_path: str) -> None:
        try:
            target = self._active_project.resolve_path(rel_path)
            self._execution.show_plot(target)
        except Exception as exc:
            self._assistant.append_message("Error", f"Could not display {rel_path}: {exc}")

    def _on_save_file(self, rel_path: str, content: str) -> None:
        try:
            target = self._active_project.resolve_path(rel_path)
            target.write_text(content, encoding="utf-8")
            self._assistant.append_message("System", f"Saved {rel_path}.")
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))

    def _on_citation_clicked(self, page_number: int, section: str) -> None:
        self._pdf_reader.jump_to_page(page_number, note=section)

    def _on_prompt_submitted(self, prompt: str) -> None:
        self._launch_worker(prompt=prompt)

    def _on_approval_submitted(self, decision: Any) -> None:
        if not self._active_thread_id:
            return
        self._launch_worker(resume_value=decision, thread_id=self._active_thread_id)

    def _launch_worker(
        self,
        *,
        prompt: str | None = None,
        resume_value: Any = None,
        thread_id: str | None = None,
    ) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            return
        self._assistant.set_busy(True)
        worker = AgentWorker(
            self._service,
            self._active_project,
            prompt=prompt,
            resume_value=resume_value,
            thread_id=thread_id,
            parent=self,
        )
        worker.result_ready.connect(self._on_worker_result)
        worker.error_occurred.connect(self._on_worker_error)
        self._active_worker = worker
        worker.start()

    def _on_worker_result(self, result: ServiceTurnResult) -> None:
        self._assistant.set_busy(False)
        self._active_thread_id = result.thread_id
        self._assistant.set_citations(result.citations)

        if result.status in ("awaiting_approval", "awaiting_answer") and result.interrupt_payload:
            self._show_proposed_diffs(result.interrupt_payload)
            self._assistant.show_approval(result.interrupt_payload)
            return

        if result.answer:
            self._assistant.append_message("Athena", result.answer)
        if result.error:
            self._assistant.append_message("Error", result.error)
        if result.verification_report:
            self._execution.show_verification_report(result.verification_report)

        for artifact in reversed(result.artifacts):
            rel = str(artifact.get("path", ""))
            if Path(rel).suffix.lower() in {".png", ".svg"}:
                try:
                    self._execution.show_plot(self._active_project.resolve_path(rel))
                    break
                except Exception:
                    pass

        self._explorer.load_workspace_tree(self._active_project)

    def _on_worker_error(self, message: str) -> None:
        self._assistant.set_busy(False)
        self._assistant.append_message("Error", message)

    def _show_proposed_diffs(self, payload: dict[str, Any]) -> None:
        proposed_files = payload.get("proposed_files") or []
        if not proposed_files:
            return
        diff_chunks: list[str] = []
        for entry in proposed_files:
            rel_path = str(entry.get("path", ""))
            new_text = str(entry.get("content", ""))
            try:
                disk_path = self._active_project.resolve_path(rel_path)
                old_text = disk_path.read_text(encoding="utf-8") if disk_path.is_file() else ""
            except Exception:
                old_text = ""
            diff_chunks.append(build_unified_diff(rel_path, old_text, new_text))
        self._code_editor.show_diff("\n".join(diff_chunks), title="Proposed Patches")

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.wait(2000)
        self._event_bridge.stop()
        self._pdf_reader.close_document()
        super().closeEvent(event)
