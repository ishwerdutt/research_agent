from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class ExecutionPanel(QWidget):
    """Panel 5: Test pass/fail badge, stdout/stderr logs, and rendered PNG/SVG plot viewer."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        header_row = QHBoxLayout()
        header = QLabel("Execution & Visualization")
        header.setStyleSheet("font-weight: bold; font-size: 13px;")
        self._badge = QLabel("IDLE")
        self._badge.setStyleSheet(
            "padding: 2px 8px; border-radius: 4px; background: #e2e8f0; font-weight: bold;"
        )
        header_row.addWidget(header, 1)
        header_row.addWidget(self._badge)
        layout.addLayout(header_row)

        self._tabs = QTabWidget()

        self._output_log = QPlainTextEdit()
        self._output_log.setReadOnly(True)
        self._tabs.addTab(self._output_log, "Test Output")

        self._plot_scroll = QScrollArea()
        self._plot_scroll.setWidgetResizable(True)
        self._plot_label = QLabel("No plot rendered yet.")
        self._plot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._plot_scroll.setWidget(self._plot_label)
        self._tabs.addTab(self._plot_scroll, "Plot / Diagram")

        layout.addWidget(self._tabs, 1)

    def show_verification_report(self, report: dict[str, Any]) -> None:
        passed = bool(report.get("passed", False))
        passed_cnt = report.get("passed_count", 0)
        total = report.get("total", 0)
        if passed:
            self._badge.setText(f"PASSED ({passed_cnt}/{total})")
            self._badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 4px; background: #16a34a; "
                "color: white; font-weight: bold;"
            )
        else:
            self._badge.setText(f"FAILED ({passed_cnt}/{total})")
            self._badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 4px; background: #dc2626; "
                "color: white; font-weight: bold;"
            )

        output = str(report.get("output", ""))
        error = str(report.get("error") or "")
        combined = output if not error else f"{output}\n\nERROR:\n{error}".strip()
        self._output_log.setPlainText(combined)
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
