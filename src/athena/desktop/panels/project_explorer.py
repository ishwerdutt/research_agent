from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from athena.sandbox import ProjectWorkspace


class ProjectExplorerPanel(QWidget):
    """Left Sidebar: Create/switch projects, filter files, import PDFs, and browse workspace."""

    project_selected = Signal(str)
    project_create_requested = Signal(str)
    pdf_import_requested = Signal(str)
    file_activated = Signal(str)
    artifact_activated = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("LeftSidebar")
        self._project_root: Path | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._new_btn = QPushButton("+ New Research Project")
        self._new_btn.setProperty("variant", "primary")
        layout.addWidget(self._new_btn)

        self._filter_input = QLineEdit()
        self._filter_input.setPlaceholderText("Filter projects & files...")
        self._filter_input.setClearButtonEnabled(True)
        layout.addWidget(self._filter_input)

        proj_label = QLabel("ACTIVE PROJECT")
        proj_label.setProperty("role", "eyebrow")
        layout.addWidget(proj_label)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self._project_combo = QComboBox()
        self._pdf_btn = QPushButton("Import PDF")
        top_row.addWidget(self._project_combo, 1)
        top_row.addWidget(self._pdf_btn)
        layout.addLayout(top_row)

        files_label = QLabel("WORKSPACE & ARTIFACTS")
        files_label.setProperty("role", "eyebrow")
        layout.addWidget(files_label)

        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        layout.addWidget(self._tree, 1)

        self._project_combo.currentTextChanged.connect(self._on_combo_changed)
        self._new_btn.clicked.connect(self._on_new_project)
        self._pdf_btn.clicked.connect(self._on_import_pdf)
        self._filter_input.textChanged.connect(self._apply_filter)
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
            if rel.parts[0] == "outputs" and len(rel.parts) > 1 and rel.parts[1].startswith("execution_"):
                continue
            top_group = rel.parts[0] if len(rel.parts) > 1 else "root"
            if top_group not in groups:
                group_item = QTreeWidgetItem([top_group])
                root_item.addChild(group_item)
                groups[top_group] = group_item
            child = QTreeWidgetItem([rel.name if len(rel.parts) > 1 else rel.as_posix()])
            child.setToolTip(0, rel.as_posix())
            child.setData(0, Qt.ItemDataRole.UserRole, rel.as_posix())
            groups[top_group].addChild(child)

        root_item.setExpanded(True)
        for grp in groups.values():
            grp.setExpanded(True)
        self._apply_filter(self._filter_input.text())

    def _apply_filter(self, query: str) -> None:
        q = query.strip().lower()
        root = self._tree.topLevelItem(0)
        if root is None:
            return
        for i in range(root.childCount()):
            grp = root.child(i)
            any_visible = False
            for j in range(grp.childCount()):
                child = grp.child(j)
                rel = str(child.data(0, Qt.ItemDataRole.UserRole) or child.text(0)).lower()
                hidden = bool(q and q not in rel)
                child.setHidden(hidden)
                if not hidden:
                    any_visible = True
            grp.setHidden(bool(q and not any_visible))

    def _on_combo_changed(self, project_id: str) -> None:
        if project_id:
            self.project_selected.emit(project_id)

    def _on_new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "New Research Project", "Project ID (slug):")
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
