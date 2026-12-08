"""The 5 PySide6 workbench panels matching SDD Section 12.2."""

from athena.desktop.panels.ai_assistant import AiAssistantPanel
from athena.desktop.panels.code_editor import CodeEditorPanel
from athena.desktop.panels.execution_panel import ExecutionPanel
from athena.desktop.panels.pdf_reader import PdfReaderPanel
from athena.desktop.panels.project_explorer import ProjectExplorerPanel

__all__ = [
    "AiAssistantPanel",
    "CodeEditorPanel",
    "ExecutionPanel",
    "PdfReaderPanel",
    "ProjectExplorerPanel",
]
