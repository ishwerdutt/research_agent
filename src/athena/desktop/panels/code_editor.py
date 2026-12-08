from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class CodeEditorPanel(QWidget):
    """Panel 4: Source code editor with Save action and unified diff preview tab."""

    file_saved = Signal(str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current_rel_path: str = ""

        layout = QVBoxLayout(self)

        top_row = QHBoxLayout()
        self._file_label = QLabel("Code Editor (no file open)")
        self._file_label.setStyleSheet("font-weight: bold; font-size: 13px;")
        self._save_btn = QPushButton("Save")
        self._save_btn.setEnabled(False)
        top_row.addWidget(self._file_label, 1)
        top_row.addWidget(self._save_btn)
        layout.addLayout(top_row)

        mono = QFont("Monospace")
        mono.setStyleHint(QFont.StyleHint.TypeWriter)

        self._tabs = QTabWidget()
        self._editor = QPlainTextEdit()
        self._editor.setFont(mono)
        self._diff_view = QPlainTextEdit()
        self._diff_view.setFont(mono)
        self._diff_view.setReadOnly(True)

        self._tabs.addTab(self._editor, "Editor")
        self._tabs.addTab(self._diff_view, "Diff Preview")
        layout.addWidget(self._tabs, 1)

        self._save_btn.clicked.connect(self._on_save)

    def open_file(self, rel_path: str, content: str) -> None:
        self._current_rel_path = rel_path
        self._file_label.setText(f"Code: {rel_path}")
        self._editor.setPlainText(content)
        self._save_btn.setEnabled(True)
        self._tabs.setCurrentIndex(0)

    def show_diff(self, diff_text: str, *, title: str = "Proposed Changes") -> None:
        self._diff_view.setPlainText(f"=== {title} ===\n{diff_text}")
        self._tabs.setCurrentIndex(1)

    def get_editor_text(self) -> str:
        return self._editor.toPlainText()

    def _on_save(self) -> None:
        if not self._current_rel_path:
            return
        self.file_saved.emit(self._current_rel_path, self._editor.toPlainText())
