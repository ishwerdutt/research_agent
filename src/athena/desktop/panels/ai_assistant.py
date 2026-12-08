from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from athena.core.events import AthenaEvent
from athena.desktop.widgets.approval_widget import ApprovalWidget
from athena.research import EvidenceReference


class AiAssistantPanel(QWidget):
    """Panel 3: Prompt submission, streaming status log, clickable citations, and approval card."""

    prompt_submitted = Signal(str)
    citation_clicked = Signal(int, str)
    approval_submitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        header = QLabel("AI Assistant")
        header.setStyleSheet("font-weight: bold; font-size: 13px;")
        layout.addWidget(header)

        self._transcript = QPlainTextEdit()
        self._transcript.setReadOnly(True)
        layout.addWidget(self._transcript, 1)

        self._citations_label = QLabel("Citations:")
        self._citations_label.hide()
        layout.addWidget(self._citations_label)

        self._citations_row = QHBoxLayout()
        layout.addLayout(self._citations_row)

        self._approval_widget = ApprovalWidget()
        self._approval_widget.approved.connect(self.approval_submitted.emit)
        self._approval_widget.rejected.connect(self.approval_submitted.emit)
        layout.addWidget(self._approval_widget)

        input_row = QHBoxLayout()
        self._prompt_input = QLineEdit()
        self._prompt_input.setPlaceholderText(
            "Ask Athena (e.g., Implement scaled dot-product attention and verify it)..."
        )
        self._send_btn = QPushButton("Send")
        input_row.addWidget(self._prompt_input, 1)
        input_row.addWidget(self._send_btn)
        layout.addLayout(input_row)

        self._send_btn.clicked.connect(self._on_submit)
        self._prompt_input.returnPressed.connect(self._on_submit)

    @property
    def approval_widget(self) -> ApprovalWidget:
        return self._approval_widget

    def set_busy(self, busy: bool) -> None:
        self._send_btn.setEnabled(not busy)
        self._prompt_input.setEnabled(not busy)

    def append_message(self, speaker: str, text: str) -> None:
        self._transcript.appendPlainText(f"[{speaker}] {text}\n")

    def append_event(self, event: AthenaEvent) -> None:
        self._transcript.appendPlainText(
            f"• {event.event_type.value} ({event.agent_name}): {event.payload}"
        )

    def show_approval(self, payload: dict[str, Any]) -> None:
        self._approval_widget.present(payload)

    def set_citations(self, citations: list[EvidenceReference]) -> None:
        while self._citations_row.count():
            item = self._citations_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not citations:
            self._citations_label.hide()
            return

        self._citations_label.show()
        for ref in citations[:4]:
            btn = QPushButton(f"p.{ref.page_number}: {ref.section[:24]}")
            btn.clicked.connect(
                lambda _checked=False, p=ref.page_number, s=ref.section: self.citation_clicked.emit(p, s)
            )
            self._citations_row.addWidget(btn)

    def _on_submit(self) -> None:
        text = self._prompt_input.text().strip()
        if not text:
            return
        self._prompt_input.clear()
        self.append_message("You", text)
        self.prompt_submitted.emit(text)
