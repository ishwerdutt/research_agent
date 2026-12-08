from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from athena.sandbox import ProjectWorkspace


class ProjectExplorerPanel(QWidget):
    """Panel 1: Switch/create paper projects, import PDFs, and open files or artifacts."""

    project_selected = Signal(str)
    project_create_requested = Signal(str)
    pdf_import_requested = Signal(str)
    file_activated = Signal(str)
    artifact_activated = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._project_root: Path | None = None

        layout = QVBoxLayout(self)
        header = QLabel("Project Explorer")
        header.setStyleSheet("font-weight: bold; font-size: 13px;")
        layout.addWidget(header)

        top_row = QHBoxLayout()
        self._project_combo = QComboBox()
        self._new_btn = QPushButton("New")
        self._pdf_btn = QPushButton("Import PDF")
        top_row.addWidget(self._project_combo, 1)
        top_row.addWidget(self._new_btn)
        top_row.addWidget(self._pdf_btn)
        layout.addLayout(top_row)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Workspace Files & Artifacts"])
        layout.addWidget(self._tree, 1)

        self._project_combo.currentTextChanged.connect(self._on_combo_changed)
        self._new_btn.clicked.connect(self._on_new_project)
        self._pdf_btn.clicked.connect(self._on_import_pdf)
        self._tree.itemActivated.connect(self._on_item_activated)
        self._tree.itemClicked.connect(self._on_item_activated)

    def set_projects(self, projects: list[ProjectWorkspace], active_id: str | None = None) -> None:
        self._project_combo.blockSignals(True)
        self._project_combo.clear()
        for proj in projects:
            self._project_combo.addItem(proj.project_id)
        if active_id:
            idx = self._project_combo.findText(active_id)
            if idx >= 0:
                self._project_combo.setCurrentIndex(idx)
        self._project_combo.blockSignals(False)

    def load_workspace_tree(self, project: ProjectWorkspace) -> None:
        self._project_root = project.root
        self._tree.clear()
        root_item = QTreeWidgetItem([project.project_id])
        self._tree.addTopLevelItem(root_item)

        if not project.root.is_dir():
            return

        groups: dict[str, QTreeWidgetItem] = {}
        for entry in sorted(project.root.rglob("*"), key=lambda p: p.as_posix()):
            if not entry.is_file():
                continue
            rel = entry.relative_to(project.root)
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            top_group = rel.parts[0] if len(rel.parts) > 1 else "root"
            if top_group not in groups:
                group_item = QTreeWidgetItem([top_group])
                root_item.addChild(group_item)
                groups[top_group] = group_item
            child = QTreeWidgetItem([rel.as_posix()])
            child.setData(0, Qt.ItemDataRole.UserRole, rel.as_posix())
            groups[top_group].addChild(child)

        root_item.setExpanded(True)
        for grp in groups.values():
            grp.setExpanded(True)

    def _on_combo_changed(self, project_id: str) -> None:
        if project_id:
            self.project_selected.emit(project_id)

    def _on_new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "New Paper Project", "Project ID (slug):")
        if ok and name.strip():
            self.project_create_requested.emit(name.strip())

    def _on_import_pdf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Research Paper PDF",
            "",
            "PDF Files (*.pdf)",
        )
        if path:
            self.pdf_import_requested.emit(path)

    def _on_item_activated(self, item: QTreeWidgetItem) -> None:
        rel_path = item.data(0, Qt.ItemDataRole.UserRole)
        if not rel_path:
            return
        suffix = Path(rel_path).suffix.lower()
        if suffix in {".png", ".svg", ".jpg", ".jpeg"}:
            self.artifact_activated.emit(rel_path)
        else:
            self.file_activated.emit(rel_path)
