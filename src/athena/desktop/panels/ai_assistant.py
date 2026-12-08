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
    """Right Assistant Panel: Context chips, conversation thread, citations, and approval card."""

    prompt_submitted = Signal(str)
    citation_clicked = Signal(int, str)
    approval_submitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RightAssistant")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header_row = QHBoxLayout()
        header = QLabel("Athena Assistant")
        header.setProperty("role", "sectionHeader")
        self._clear_btn = QPushButton("Clear")
        self._clear_btn.setProperty("variant", "ghost")
        header_row.addWidget(header, 1)
        header_row.addWidget(self._clear_btn)
        layout.addLayout(header_row)

        self._context_chip = QLabel("Context: No paper loaded")
        self._context_chip.setProperty("role", "badge")
        layout.addWidget(self._context_chip)

        self._transcript = QPlainTextEdit()
        self._transcript.setReadOnly(True)
        layout.addWidget(self._transcript, 1)

        self._citations_label = QLabel("CITATIONS")
        self._citations_label.setProperty("role", "eyebrow")
        self._citations_label.hide()
        layout.addWidget(self._citations_label)

        self._citations_row = QHBoxLayout()
        self._citations_row.setSpacing(6)
        layout.addLayout(self._citations_row)

        self._approval_widget = ApprovalWidget()
        self._approval_widget.approved.connect(self.approval_submitted.emit)
        self._approval_widget.rejected.connect(self.approval_submitted.emit)
        layout.addWidget(self._approval_widget)

        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self._prompt_input = QLineEdit()
        self._prompt_input.setPlaceholderText(
            "Ask about this paper, equation, or code..."
        )
        self._send_btn = QPushButton("Send")
        self._send_btn.setProperty("variant", "primary")
        input_row.addWidget(self._prompt_input, 1)
        input_row.addWidget(self._send_btn)
        layout.addLayout(input_row)

        self._send_btn.clicked.connect(self._on_submit)
        self._prompt_input.returnPressed.connect(self._on_submit)
        self._clear_btn.clicked.connect(self._transcript.clear)

    @property
    def approval_widget(self) -> ApprovalWidget:
        return self._approval_widget

    def set_context_label(self, text: str) -> None:
        self._context_chip.setText(f"Context: {text}")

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
            btn = QPushButton(f"p.{ref.page_number}: {ref.section[:22]}")
            btn.setProperty("variant", "chip")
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
