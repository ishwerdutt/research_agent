from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class ApprovalWidget(QFrame):
    """Inline approval/question card rendered inside the AI Assistant panel."""

    approved = Signal(object)
    rejected = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("ApprovalWidget")

        self._mode: str = "coding_execution_approval"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self._title = QLabel("Approval Required")
        self._title.setProperty("role", "sectionHeader")
        layout.addWidget(self._title)

        self._details = QPlainTextEdit()
        self._details.setReadOnly(True)
        self._details.setMaximumHeight(130)
        layout.addWidget(self._details)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Optional rejection reason or comprehension answer...")
        layout.addWidget(self._input)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._approve_btn = QPushButton("Approve & Run")
        self._approve_btn.setStyleSheet(
            "background-color: #147236; color: #FFFFFF; border-color: #147236; font-weight: 600;"
        )
        self._reject_btn = QPushButton("Reject")
        self._reject_btn.setStyleSheet(
            "background-color: #BA1A1A; color: #FFFFFF; border-color: #BA1A1A; font-weight: 600;"
        )
        btn_row.addWidget(self._approve_btn)
        btn_row.addWidget(self._reject_btn)
        layout.addLayout(btn_row)

        self._approve_btn.clicked.connect(self._on_approve)
        self._reject_btn.clicked.connect(self._on_reject)
        self.hide()

    def present(self, payload: dict[str, Any]) -> None:
        """Populate and reveal the card for an interrupt payload."""
        self._mode = str(payload.get("type", "coding_execution_approval"))
        self._input.clear()

        if self._mode == "comprehension_question":
            concept = payload.get("concept", "")
            question = payload.get("question", "")
            self._title.setText(f"Comprehension Check: {concept}")
            self._details.setPlainText(str(question))
            self._input.setPlaceholderText("Type your answer (or 'skip')...")
            self._approve_btn.setText("Submit Answer")
            self._reject_btn.setText("Skip")
        else:
            plan = payload.get("implementation_plan", "")
            files = payload.get("proposed_files") or []
            file_lines = "\n".join(f"• {f.get('path', '')}" for f in files)
            self._title.setText("Approve Code Patches & Sandbox Execution")
            self._details.setPlainText(f"{plan}\n\nProposed files:\n{file_lines}".strip())
            self._input.setPlaceholderText("Optional rejection reason...")
            self._approve_btn.setText("Approve & Run")
            self._reject_btn.setText("Reject")

        self.show()

    def _on_approve(self) -> None:
        self.hide()
        if self._mode == "comprehension_question":
            answer = self._input.text().strip() or "skip"
            self.approved.emit(answer)
        else:
            self.approved.emit({"approved": True, "reason": "Approved by user"})

    def _on_reject(self) -> None:
        self.hide()
        if self._mode == "comprehension_question":
            self.rejected.emit("skip")
        else:
            reason = self._input.text().strip() or "Rejected by user"
            self.rejected.emit({"approved": False, "reason": reason})
