import os
from pathlib import Path
import time
from typing import Any

# Run Qt cleanly in headless environments
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from pydantic import BaseModel
from PySide6.QtCore import QCoreApplication

from athena.core.messages import HarnessMessage, ModelResponse
from athena.desktop.app import create_application
from athena.desktop.services import AgentService
from athena.desktop.windows import AthenaMainWindow
from athena.graph import (
    CodeGenerationOutput,
    ImplementationPlan,
    ProposedFilePatch,
    SupervisorClassification,
)

_ATTENTION_IMPL = (
    "def scaled_dot_product_attention(q, k, v):\n"
    "    return [[1.0]], [[1.0]]\n"
)

_ATTENTION_TEST = (
    "import os\n"
    "from pathlib import Path\n"
    "import matplotlib\n"
    "matplotlib.use('Agg')\n"
    "import matplotlib.pyplot as plt\n"
    "from attention import scaled_dot_product_attention\n\n"
    "def test_attention_ui_slice():\n"
    "    out, w = scaled_dot_product_attention([[1.0]], [[1.0]], [[1.0]])\n"
    "    assert out == [[1.0]] and w == [[1.0]]\n"
    "    ws = Path(os.environ['ATHENA_WORKSPACE'])\n"
    "    p = ws / 'outputs' / 'plots' / 'attention_heatmap.png'\n"
    "    p.parent.mkdir(parents=True, exist_ok=True)\n"
    "    fig, ax = plt.subplots(figsize=(3, 2))\n"
    "    ax.imshow([[1.0]])\n"
    "    fig.savefig(p, format='png')\n"
    "    plt.close(fig)\n"
)


class _FakeUIModelClient:
    def __init__(self) -> None:
        self._responses: list[BaseModel] = [
            SupervisorClassification(route="coding", topic="Attention"),
            ImplementationPlan(summary="Implement attention", steps=["Write attention.py"]),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(path="source/attention.py", content=_ATTENTION_IMPL),
                    ProposedFilePatch(path="tests/test_attention.py", content=_ATTENTION_TEST, is_test=True),
                ]
            ),
        ]

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        raise AssertionError("Unexpected generate()")

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        item = self._responses.pop(0)
        assert isinstance(item, output_schema)
        return item


def _make_pdf(pdf_path: Path) -> Path:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "1 Introduction", fontsize=14)
    p2 = doc.new_page()
    p2.insert_text((72, 72), "3.2 Scaled Dot-Product Attention", fontsize=14)
    p2.insert_text((72, 100), "Attention(Q, K, V) = softmax(QK^T / sqrt(d_k))V", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def _process_events_until(predicate, timeout_seconds: float = 15.0) -> None:
    app = QCoreApplication.instance()
    assert app is not None
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for Qt worker condition.")


def test_desktop_workbench_five_panels_and_approval_flow(tmp_path: Path) -> None:
    app = create_application(["athena-test"])
    assert app is not None

    pdf_path = _make_pdf(tmp_path / "paper.pdf")
    service = AgentService(
        workspace_base_dir=tmp_path / "athena_workspace",
        model_client=_FakeUIModelClient(),
    )
    project = service.create_project("ui-slice", name="UI Slice")
    service.ingest_paper(project, pdf_path)

    window = AthenaMainWindow(service, initial_project_id="ui-slice")
    window.show()
    app.processEvents()
    try:
        # 1. PDF Reader loaded page 1 and can jump to cited page 2
        assert window.pdf_panel.page_count == 2
        assert window.pdf_panel.current_page == 1
        window.pdf_panel.jump_to_page(2, note="3.2 Scaled Dot-Product Attention")
        assert window.pdf_panel.current_page == 2

        # 2. Submit prompt via AI Assistant -> triggers QThread worker and approval card
        window.assistant_panel._prompt_input.setText(
            "Implement scaled dot-product attention from the paper and verify it."
        )
        window.assistant_panel._on_submit()

        _process_events_until(lambda: window.assistant_panel.approval_widget.isVisible())
        diff_text = window.code_panel._diff_view.toPlainText()
        assert "Proposed Patches" in diff_text
        assert "source/attention.py" in diff_text

        # 3. Approve via inline ApprovalWidget -> executes in bwrap & renders heatmap
        window.assistant_panel.approval_widget._approve_btn.click()

        _process_events_until(
            lambda: window.execution_panel._badge.text().startswith("PASSED"),
            timeout_seconds=20.0,
        )

        assert (project.outputs_dir / "plots" / "attention_heatmap.png").is_file()
        plot_pixmap = window.execution_panel._plot_label.pixmap()
        assert plot_pixmap is not None and not plot_pixmap.isNull()

        # 4. Open generated source file in Code Editor and verify contents
        window._on_open_file("source/attention.py")
        assert "def scaled_dot_product_attention" in window.code_panel.get_editor_text()
    finally:
        window.close()
        app.processEvents()
