from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

from athena.desktop.services.agent_service import AgentService
from athena.desktop.windows.main_window import AthenaMainWindow


def create_application(argv: list[str] | None = None) -> QApplication:
    """Create or return the active QApplication instance."""
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication(argv if argv is not None else sys.argv)


def launch_desktop_app(
    *,
    workspace_base_dir: str | Path = "athena_workspace",
    argv: list[str] | None = None,
) -> int:
    """Launch the Athena v2.0 PySide6 desktop workbench."""
    app = create_application(argv)
    service = AgentService(workspace_base_dir=workspace_base_dir)
    window = AthenaMainWindow(service)
    window.show()
    return app.exec()
