from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from athena.core.events import AthenaEvent


class ExecutionPanel(QWidget):
    """Bottom Execution Panel: Test results, plots, logs, artifacts, and agent activity."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("BottomPanel")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header_row = QHBoxLayout()
        header = QLabel("Execution & Verification")
        header.setProperty("role", "sectionHeader")
        self._badge = QLabel("IDLE")
        self._badge.setProperty("role", "badge")
        header_row.addWidget(header, 1)
        header_row.addWidget(self._badge)
        layout.addLayout(header_row)

        mono = QFont("Geist Mono")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(10)

        self._tabs = QTabWidget()

        self._output_log = QPlainTextEdit()
        self._output_log.setReadOnly(True)
        self._output_log.setFont(mono)
        self._tabs.addTab(self._output_log, "Test Output")

        self._plot_scroll = QScrollArea()
        self._plot_scroll.setWidgetResizable(True)
        self._plot_label = QLabel("No plot or diagram rendered yet.")
        self._plot_label.setProperty("role", "muted")
        self._plot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._plot_scroll.setWidget(self._plot_label)
        self._tabs.addTab(self._plot_scroll, "Plot / Diagram")

        self._exec_log = QPlainTextEdit()
        self._exec_log.setReadOnly(True)
        self._exec_log.setFont(mono)
        self._tabs.addTab(self._exec_log, "Execution Logs")

        self._artifacts_log = QPlainTextEdit()
        self._artifacts_log.setReadOnly(True)
        self._artifacts_log.setFont(mono)
        self._tabs.addTab(self._artifacts_log, "Artifacts")

        self._activity_log = QPlainTextEdit()
        self._activity_log.setReadOnly(True)
        self._activity_log.setFont(mono)
        self._tabs.addTab(self._activity_log, "Agent Activity")

        layout.addWidget(self._tabs, 1)

    def show_verification_report(self, report: dict[str, Any]) -> None:
        passed = bool(report.get("passed", False))
        passed_cnt = report.get("passed_count", 0)
        total = report.get("total", 0)
        if passed:
            self._badge.setText(f"PASSED ({passed_cnt}/{total})")
            self._badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 4px; background: #147236; "
                "color: #FFFFFF; font-weight: bold;"
            )
        else:
            self._badge.setText(f"FAILED ({passed_cnt}/{total})")
            self._badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 4px; background: #BA1A1A; "
                "color: #FFFFFF; font-weight: bold;"
            )

        output = str(report.get("output", ""))
        error = str(report.get("error") or "")
        combined = output if not error else f"{output}\n\nERROR:\n{error}".strip()
        self._output_log.setPlainText(combined)
        self._exec_log.appendPlainText(
            f"[Verification] status={'PASSED' if passed else 'FAILED'} "
            f"({passed_cnt}/{total})"
        )
        self._tabs.setCurrentIndex(0)

    def show_plot(self, image_path: str | Path) -> None:
        path = Path(image_path)
        if not path.is_file():
            self._plot_label.setText(f"Plot file not found: {path}")
            return
        pix = QPixmap(str(path))
        if pix.isNull():
            self._plot_label.setText(f"Unable to render image: {path.name}")
            return
        self._plot_label.setPixmap(pix)
        self._tabs.setCurrentIndex(1)

    def set_artifacts(self, artifacts: list[dict[str, Any]]) -> None:
        if not artifacts:
            self._artifacts_log.setPlainText("No artifacts recorded yet.")
            return
        lines = [
            f"• {a.get('path', '')} ({a.get('artifact_type', a.get('type', 'file'))})"
            for a in artifacts
            if isinstance(a, dict)
        ]
        self._artifacts_log.setPlainText("\n".join(lines))

    def append_event(self, event: AthenaEvent) -> None:
        self._activity_log.appendPlainText(
            f"• [{event.agent_name}] {event.event_type.value}: {event.payload}"
        )
