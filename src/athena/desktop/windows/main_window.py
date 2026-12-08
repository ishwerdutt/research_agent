from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from athena.core.events import AthenaEvent
from athena.desktop.panels import (
    AiAssistantPanel,
    CodeEditorPanel,
    ExecutionPanel,
    PdfReaderPanel,
    ProjectExplorerPanel,
)
from athena.desktop.services.agent_service import AgentService, ServiceTurnResult
from athena.desktop.theme import build_workbench_stylesheet, get_palette
from athena.desktop.workers import AgentWorker, EventBusBridge
from athena.sandbox import ProjectWorkspace, build_unified_diff


class AthenaMainWindow(QMainWindow):
    """5-panel PySide6 Research Intelligence Workbench backed by AgentService."""

    def __init__(
        self,
        service: AgentService,
        *,
        initial_project_id: str = "default-paper",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Athena — Research Intelligence Workbench")
        self.resize(1460, 900)

        self._service = service
        self._theme_mode: str = "light"
        self._active_project: ProjectWorkspace = self._ensure_initial_project(initial_project_id)
        self._active_thread_id: str | None = None
        self._active_worker: AgentWorker | None = None

        self._explorer = ProjectExplorerPanel()
        self._pdf_reader = PdfReaderPanel()
        self._code_editor = CodeEditorPanel()
        self._assistant = AiAssistantPanel()
        self._execution = ExecutionPanel()

        self._ws_tab_buttons: dict[str, QPushButton] = {}
        self._build_layout()
        self._connect_signals()
        self._bind_shortcuts()
        self._apply_theme("light")

        self._event_bridge = EventBusBridge(self._service.event_bus, self)
        self._event_bridge.event_received.connect(self._on_event_received)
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
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_title_bar())

        center_column = QWidget()
        center_layout = QVBoxLayout(center_column)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)
        center_layout.addWidget(self._build_workspace_tabs())

        self._workspace_stack = QStackedWidget()
        self._workspace_stack.addWidget(self._build_research_home())

        self._split_workspace = QSplitter(Qt.Orientation.Horizontal)
        self._split_workspace.addWidget(self._pdf_reader)
        self._split_workspace.addWidget(self._code_editor)
        self._split_workspace.setSizes([520, 520])
        self._workspace_stack.addWidget(self._split_workspace)

        self._center_vertical_splitter = QSplitter(Qt.Orientation.Vertical)
        self._center_vertical_splitter.addWidget(self._workspace_stack)
        self._center_vertical_splitter.addWidget(self._execution)
        self._center_vertical_splitter.setSizes([600, 220])
        center_layout.addWidget(self._center_vertical_splitter, 1)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(self._explorer)
        main_splitter.addWidget(center_column)
        main_splitter.addWidget(self._assistant)
        main_splitter.setSizes([250, 860, 350])
        self._explorer.setMinimumWidth(210)
        self._assistant.setMinimumWidth(290)

        root_layout.addWidget(main_splitter, 1)
        root_layout.addWidget(self._build_status_bar())
        self.setCentralWidget(root)

    def _build_title_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(40)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 12, 0)
        layout.setSpacing(8)

        brand = QLabel("Athena")
        brand.setProperty("role", "sectionHeader")
        slash = QLabel("/")
        slash.setProperty("role", "muted")
        self._title_project_lbl = QLabel(self._active_project.project_id)
        self._title_project_lbl.setProperty("role", "mono")

        layout.addWidget(brand)
        layout.addWidget(slash)
        layout.addWidget(self._title_project_lbl)
        layout.addStretch(1)

        quick_hint = QLabel("Ctrl+K Filter")
        quick_hint.setProperty("role", "badge")
        layout.addWidget(quick_hint)

        self._theme_btn = QPushButton("Dark Mode")
        self._theme_btn.setProperty("variant", "ghost")
        layout.addWidget(self._theme_btn)

        self._toggle_sidebar_btn = QPushButton("Sidebar")
        self._toggle_sidebar_btn.setProperty("variant", "ghost")
        self._toggle_bottom_btn = QPushButton("Execution")
        self._toggle_bottom_btn.setProperty("variant", "ghost")
        self._toggle_assistant_btn = QPushButton("Assistant")
        self._toggle_assistant_btn.setProperty("variant", "ghost")
        layout.addWidget(self._toggle_sidebar_btn)
        layout.addWidget(self._toggle_bottom_btn)
        layout.addWidget(self._toggle_assistant_btn)
        return bar

    def _build_workspace_tabs(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("WorkspaceTabBar")
        bar.setFixedHeight(34)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(4)

        for key, label in (
            ("home", "Research Home"),
            ("split", "Research Workspace"),
            ("paper", "Paper Reader"),
            ("coding", "Coding Workspace"),
        ):
            btn = QPushButton(label)
            btn.setProperty("variant", "wsTab")
            btn.clicked.connect(lambda _checked=False, k=key: self._set_workspace_mode(k))
            layout.addWidget(btn)
            self._ws_tab_buttons[key] = btn

        layout.addStretch(1)
        return bar

    def _build_research_home(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(20)

        hero_row = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(4)
        title = QLabel("Research Home")
        title.setProperty("role", "pageTitle")
        subtitle = QLabel(
            "Resume an active paper, inspect verified experiments, or open a project workspace."
        )
        subtitle.setProperty("role", "muted")
        hero_text.addWidget(title)
        hero_text.addWidget(subtitle)
        hero_row.addLayout(hero_text, 1)

        home_new_btn = QPushButton("New Project")
        home_new_btn.setProperty("variant", "primary")
        home_new_btn.clicked.connect(self._explorer._on_new_project)
        home_import_btn = QPushButton("Import Paper")
        home_import_btn.clicked.connect(self._explorer._on_import_pdf)
        hero_row.addWidget(home_new_btn)
        hero_row.addWidget(home_import_btn)
        layout.addLayout(hero_row)

        reading_hdr = QLabel("Continue Reading")
        reading_hdr.setProperty("role", "sectionHeader")
        layout.addWidget(reading_hdr)

        reading_card = QFrame()
        reading_card.setObjectName("Card")
        reading_layout = QHBoxLayout(reading_card)
        reading_layout.setContentsMargins(16, 14, 16, 14)
        reading_info = QVBoxLayout()
        reading_info.setSpacing(4)
        self._home_paper_title = QLabel("No paper loaded in this project")
        self._home_paper_title.setProperty("role", "sectionHeader")
        self._home_paper_meta = QLabel("Import a PDF to enable cited reading and implementation.")
        self._home_paper_meta.setProperty("role", "muted")
        reading_info.addWidget(self._home_paper_title)
        reading_info.addWidget(self._home_paper_meta)
        reading_layout.addLayout(reading_info, 1)

        open_reader_btn = QPushButton("Open Paper Reader")
        open_reader_btn.clicked.connect(lambda: self._set_workspace_mode("split"))
        reading_layout.addWidget(open_reader_btn)
        layout.addWidget(reading_card)

        grid_row = QHBoxLayout()
        grid_row.setSpacing(16)

        proj_col = QVBoxLayout()
        proj_col.setSpacing(8)
        proj_hdr = QLabel("Recent Research Projects")
        proj_hdr.setProperty("role", "sectionHeader")
        proj_col.addWidget(proj_hdr)

        self._home_projects_card = QFrame()
        self._home_projects_card.setObjectName("Card")
        self._home_projects_layout = QVBoxLayout(self._home_projects_card)
        self._home_projects_layout.setContentsMargins(12, 12, 12, 12)
        self._home_projects_layout.setSpacing(6)
        proj_col.addWidget(self._home_projects_card)
        proj_col.addStretch(1)

        summary_col = QVBoxLayout()
        summary_col.setSpacing(8)
        summary_hdr = QLabel("Active Workspace Overview")
        summary_hdr.setProperty("role", "sectionHeader")
        summary_col.addWidget(summary_hdr)

        overview_card = QFrame()
        overview_card.setObjectName("Card")
        overview_layout = QVBoxLayout(overview_card)
        overview_layout.setContentsMargins(16, 14, 16, 14)
        overview_layout.setSpacing(8)
        self._home_overview_lbl = QLabel("")
        self._home_overview_lbl.setProperty("role", "muted")
        self._home_overview_lbl.setWordWrap(True)
        overview_layout.addWidget(self._home_overview_lbl)

        open_code_btn = QPushButton("Open Coding Workspace")
        open_code_btn.clicked.connect(lambda: self._set_workspace_mode("coding"))
        overview_layout.addWidget(open_code_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        summary_col.addWidget(overview_card)
        summary_col.addStretch(1)

        grid_row.addLayout(proj_col, 1)
        grid_row.addLayout(summary_col, 1)
        layout.addLayout(grid_row)
        layout.addStretch(1)

        scroll.setWidget(container)
        return scroll

    def _build_status_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(28)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(10)

        self._status_left = QLabel("Project: default-paper  ·  Sandbox: bwrap")
        self._status_left.setProperty("role", "mono")
        self._status_model = QLabel("")
        self._status_model.setProperty("role", "mono")
        self._status_agent = QLabel("● Agent: Ready")
        self._status_agent.setProperty("role", "mono")

        layout.addWidget(self._status_left, 1)
        layout.addWidget(self._status_model)
        layout.addWidget(self._status_agent)
        return bar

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

        self._theme_btn.clicked.connect(self._toggle_theme)
        self._toggle_sidebar_btn.clicked.connect(
            lambda: self._toggle_panel(self._explorer, self._toggle_sidebar_btn)
        )
        self._toggle_bottom_btn.clicked.connect(
            lambda: self._toggle_panel(self._execution, self._toggle_bottom_btn)
        )
        self._toggle_assistant_btn.clicked.connect(
            lambda: self._toggle_panel(self._assistant, self._toggle_assistant_btn)
        )

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+B"), self).activated.connect(
            lambda: self._toggle_panel(self._explorer, self._toggle_sidebar_btn)
        )
        QShortcut(QKeySequence("Ctrl+J"), self).activated.connect(
            lambda: self._toggle_panel(self._execution, self._toggle_bottom_btn)
        )
        QShortcut(QKeySequence("Ctrl+L"), self).activated.connect(
            lambda: self._toggle_panel(self._assistant, self._toggle_assistant_btn)
        )
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(
            self._focus_sidebar_filter
        )

    def _focus_sidebar_filter(self) -> None:
        if not self._explorer.isVisible():
            self._explorer.show()
        self._explorer._filter_input.setFocus()

    def _toggle_panel(self, widget: QWidget, button: QPushButton) -> None:
        visible = not widget.isVisible()
        widget.setVisible(visible)
        button.setProperty("checked", "false" if visible else "true")
        button.style().polish(button)

    def _toggle_theme(self) -> None:
        next_mode = "dark" if self._theme_mode == "light" else "light"
        self._apply_theme(next_mode)

    def _apply_theme(self, mode: str) -> None:
        self._theme_mode = mode
        self.setStyleSheet(build_workbench_stylesheet(mode))
        self._theme_btn.setText("Light Mode" if mode == "dark" else "Dark Mode")
        palette = get_palette(mode)
        self._status_agent.setStyleSheet(
            f"color: {palette.success}; font-family: 'Geist Mono', monospace; font-size: 12px;"
        )

    def _set_workspace_mode(self, mode: str) -> None:
        for key, btn in self._ws_tab_buttons.items():
            btn.setProperty("active", "true" if key == mode else "false")
            btn.style().polish(btn)

        if mode == "home":
            self._workspace_stack.setCurrentIndex(0)
            return

        self._workspace_stack.setCurrentIndex(1)
        if mode == "paper":
            self._pdf_reader.show()
            self._code_editor.hide()
            self._split_workspace.setSizes([1, 0])
        elif mode == "coding":
            self._pdf_reader.hide()
            self._code_editor.show()
            self._split_workspace.setSizes([0, 1])
        else:
            self._pdf_reader.show()
            self._code_editor.show()
            self._split_workspace.setSizes([520, 520])

    def _refresh_projects(self, active_id: str) -> None:
        projects = self._service.list_projects()
        self._explorer.set_projects(projects, active_id=active_id)
        self._refresh_home_projects(projects, active_id)

    def _refresh_home_projects(self, projects: list[ProjectWorkspace], active_id: str) -> None:
        while self._home_projects_layout.count():
            item = self._home_projects_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for proj in projects[:6]:
            prefix = "● " if proj.project_id == active_id else "○ "
            btn = QPushButton(f"{prefix}{proj.project_id}")
            btn.setProperty("variant", "ghost")
            btn.clicked.connect(
                lambda _checked=False, pid=proj.project_id: self._on_project_selected(pid)
            )
            self._home_projects_layout.addWidget(btn)

    def _activate_project(self, project: ProjectWorkspace) -> None:
        self._active_project = project
        self._active_thread_id = None
        self._title_project_lbl.setText(project.project_id)
        self._explorer.load_workspace_tree(project)

        pdfs = sorted(project.paper_dir.glob("*.pdf"))
        if pdfs:
            self._service.get_paper_index(project)
            self._pdf_reader.load_pdf(pdfs[0])
            self._assistant.set_context_label(pdfs[0].name)
            self._home_paper_title.setText(pdfs[0].name)
            self._home_paper_meta.setText(f"{self._pdf_reader.page_count} pages indexed · ready for citations")
            self._set_workspace_mode("split")
        else:
            self._assistant.set_context_label(project.project_id)
            self._home_paper_title.setText("No paper loaded in this project")
            self._home_paper_meta.setText("Import a PDF to enable cited reading and implementation.")
            self._set_workspace_mode("home")

        self._update_status_bar()
        self._update_home_overview(project)

    def _update_home_overview(self, project: ProjectWorkspace) -> None:
        src_count = len(list(project.source_dir.glob("*.py"))) if project.source_dir.is_dir() else 0
        test_count = len(list(project.tests_dir.glob("*.py"))) if project.tests_dir.is_dir() else 0
        plot_dir = project.outputs_dir / "plots"
        plot_count = len(list(plot_dir.glob("*"))) if plot_dir.is_dir() else 0
        self._home_overview_lbl.setText(
            f"Project: {project.project_id}\n"
            f"Source modules: {src_count}   ·   Unit tests: {test_count}   ·   Plots: {plot_count}"
        )

    def _update_status_bar(self, *, busy: bool = False) -> None:
        paper_name = self._pdf_reader.pdf_name or "None"
        self._status_left.setText(
            f"Project: {self._active_project.project_id}  ·  Paper: {paper_name}  ·  Sandbox: bwrap"
        )
        cfg = self._service.config
        self._status_model.setText(f"Model: {cfg.model_name} ({cfg.api_mode})")
        palette = get_palette(self._theme_mode)
        color = palette.warning if busy else palette.success
        label = "● Agent: Running..." if busy else "● Agent: Ready"
        self._status_agent.setText(label)
        self._status_agent.setStyleSheet(
            f"color: {color}; font-family: 'Geist Mono', monospace; font-size: 12px;"
        )

    def _on_project_selected(self, project_id: str) -> None:
        project = self._service.load_project(project_id)
        self._activate_project(project)
        self._refresh_projects(project.project_id)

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
        self._assistant.set_context_label(paper.filename)
        self._assistant.append_message("System", f"Loaded paper '{paper.title}' ({paper.page_count} pages).")
        self._home_paper_title.setText(paper.filename)
        self._home_paper_meta.setText(f"{paper.page_count} pages indexed · ready for citations")
        self._set_workspace_mode("split")
        self._update_status_bar()

    def _on_open_file(self, rel_path: str) -> None:
        try:
            target = self._active_project.resolve_path(rel_path)
            if target.suffix.lower() == ".pdf":
                self._pdf_reader.load_pdf(target)
                self._set_workspace_mode("split")
                return
            content = target.read_text(encoding="utf-8")
            self._code_editor.open_file(rel_path, content)
            self._set_workspace_mode("split")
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
        self._set_workspace_mode("split")

    def _on_prompt_submitted(self, prompt: str) -> None:
        self._launch_worker(prompt=prompt)

    def _on_approval_submitted(self, decision: Any) -> None:
        if not self._active_thread_id:
            return
        self._launch_worker(resume_value=decision, thread_id=self._active_thread_id)

    def _on_event_received(self, event: AthenaEvent) -> None:
        self._assistant.append_event(event)
        self._execution.append_event(event)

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
        self._update_status_bar(busy=True)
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
        self._update_status_bar(busy=False)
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

        self._execution.set_artifacts(result.artifacts)
        for artifact in reversed(result.artifacts):
            rel = str(artifact.get("path", ""))
            if Path(rel).suffix.lower() in {".png", ".svg"}:
                try:
                    self._execution.show_plot(self._active_project.resolve_path(rel))
                    break
                except Exception:
                    pass

        self._explorer.load_workspace_tree(self._active_project)
        self._update_home_overview(self._active_project)

    def _on_worker_error(self, message: str) -> None:
        self._assistant.set_busy(False)
        self._update_status_bar(busy=False)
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
        self._set_workspace_mode("split")

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.wait(2000)
        self._event_bridge.stop()
        self._pdf_reader.close_document()
        super().closeEvent(event)
