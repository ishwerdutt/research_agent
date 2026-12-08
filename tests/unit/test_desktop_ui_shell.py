import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from athena.core.messages import HarnessMessage, ModelResponse
from athena.desktop.app import create_application
from athena.desktop.services import AgentService
from athena.desktop.theme import build_workbench_stylesheet, get_palette
from athena.desktop.windows import AthenaMainWindow


class _DummyClient:
    def generate(self, messages: list[HarnessMessage], tools=None, **kwargs):
        return ModelResponse(content="ok")

    def generate_structured(self, messages: list[HarnessMessage], output_schema, **kwargs):
        raise AssertionError("Not used")


def test_theme_palettes_and_stylesheets() -> None:
    light = get_palette("light")
    dark = get_palette("dark")
    assert light.surface == "#FAF9F7"
    assert dark.surface == "#111318"
    assert "#7C2D12" in build_workbench_stylesheet("light")
    assert "#111318" in build_workbench_stylesheet("dark")


def test_workbench_shell_tabs_toggles_theme_and_status(tmp_path: Path) -> None:
    app = create_application(["athena-ui-test"])
    assert app is not None

    service = AgentService(
        workspace_base_dir=tmp_path / "ws",
        model_client=_DummyClient(),
    )
    project = service.create_project("sparse-attention-bench", name="Sparse Attention")
    (project.source_dir / "attention.py").write_text("x = 1\n", encoding="utf-8")

    window = AthenaMainWindow(service, initial_project_id="sparse-attention-bench")
    window.show()
    app.processEvents()
    try:
        assert window._workspace_stack.currentIndex() == 0
        assert "sparse-attention-bench" in window._title_project_lbl.text()
        assert "Agent: Ready" in window._status_agent.text()

        window._set_workspace_mode("coding")
        assert window._workspace_stack.currentIndex() == 1
        assert window.code_panel.isVisible()
        assert not window.pdf_panel.isVisible()

        window._set_workspace_mode("split")
        assert window.code_panel.isVisible()
        assert window.pdf_panel.isVisible()

        window._toggle_sidebar_btn.click()
        assert not window.explorer_panel.isVisible()
        window._toggle_sidebar_btn.click()
        assert window.explorer_panel.isVisible()

        window._toggle_bottom_btn.click()
        assert not window.execution_panel.isVisible()
        window._toggle_bottom_btn.click()
        assert window.execution_panel.isVisible()

        window._toggle_assistant_btn.click()
        assert not window.assistant_panel.isVisible()
        window._toggle_assistant_btn.click()
        assert window.assistant_panel.isVisible()

        assert window._theme_mode == "light"
        window._theme_btn.click()
        assert window._theme_mode == "dark"
        assert window._theme_btn.text() == "Light Mode"

        window.explorer_panel._filter_input.setText("attention.py")
        app.processEvents()
        assert window.explorer_panel._tree.topLevelItem(0) is not None
    finally:
        window.close()
        app.processEvents()
