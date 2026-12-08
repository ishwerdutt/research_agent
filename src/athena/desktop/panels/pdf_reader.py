from pathlib import Path

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class PdfReaderPanel(QWidget):
    """Panel 2: PyMuPDF pixmap page viewer with page navigation and citation jump."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._doc: pymupdf.Document | None = None
        self._pdf_path: Path | None = None
        self._current_page: int = 1
        self._page_count: int = 0

        layout = QVBoxLayout(self)

        nav_row = QHBoxLayout()
        self._title = QLabel("PDF Reader")
        self._title.setStyleSheet("font-weight: bold; font-size: 13px;")
        self._prev_btn = QPushButton("Prev")
        self._next_btn = QPushButton("Next")
        self._page_spin = QSpinBox()
        self._page_spin.setMinimum(1)
        self._page_spin.setMaximum(1)
        self._page_total_lbl = QLabel("/ 0")
        nav_row.addWidget(self._title, 1)
        nav_row.addWidget(self._prev_btn)
        nav_row.addWidget(self._page_spin)
        nav_row.addWidget(self._page_total_lbl)
        nav_row.addWidget(self._next_btn)
        layout.addLayout(nav_row)

        self._citation_banner = QLabel("")
        self._citation_banner.setStyleSheet("color: #1d4ed8; font-size: 11px;")
        self._citation_banner.hide()
        layout.addWidget(self._citation_banner)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._image_label = QLabel("No PDF loaded.")
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._scroll.setWidget(self._image_label)
        layout.addWidget(self._scroll, 1)

        self._prev_btn.clicked.connect(lambda: self.jump_to_page(self._current_page - 1))
        self._next_btn.clicked.connect(lambda: self.jump_to_page(self._current_page + 1))
        self._page_spin.valueChanged.connect(self.jump_to_page)

    @property
    def current_page(self) -> int:
        return self._current_page

    @property
    def page_count(self) -> int:
        return self._page_count

    def load_pdf(self, pdf_path: str | Path) -> None:
        path = Path(pdf_path)
        if self._doc is not None:
            self._doc.close()
            self._doc = None
        self._pdf_path = path
        if not path.is_file():
            self._page_count = 0
            self._image_label.setText(f"PDF not found: {path}")
            return

        self._doc = pymupdf.open(str(path))
        self._page_count = len(self._doc)
        self._title.setText(f"PDF: {path.name}")
        self._page_spin.blockSignals(True)
        self._page_spin.setMaximum(max(1, self._page_count))
        self._page_spin.setValue(1)
        self._page_spin.blockSignals(False)
        self._page_total_lbl.setText(f"/ {self._page_count}")
        self._citation_banner.hide()
        if self._page_count > 0:
            self._render_page(1)

    def jump_to_page(self, page_number: int, *, note: str = "") -> None:
        if self._doc is None or self._page_count == 0:
            return
        clamped = max(1, min(page_number, self._page_count))
        self._render_page(clamped)
        if note:
            self._citation_banner.setText(f"Jumped to page {clamped}: {note}")
            self._citation_banner.show()

    def _render_page(self, page_number: int) -> None:
        assert self._doc is not None
        self._current_page = page_number
        self._page_spin.blockSignals(True)
        self._page_spin.setValue(page_number)
        self._page_spin.blockSignals(False)

        page = self._doc[page_number - 1]
        pix = page.get_pixmap(dpi=130, alpha=False)
        qimg = QImage(
            pix.samples,
            pix.width,
            pix.height,
            pix.stride,
            QImage.Format.Format_RGB888,
        ).copy()
        self._image_label.setPixmap(QPixmap.fromImage(qimg))

    def close_document(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None
