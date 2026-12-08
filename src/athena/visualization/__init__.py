"""Headless visualization engine: safe matplotlib plots and Mermaid/SVG diagrams."""

from athena.visualization.diagrams import (
    ArchitectureDiagramSpec,
    DiagramDirection,
    DiagramEdge,
    DiagramNode,
    DiagramResult,
    build_mermaid_source,
    render_diagram_svg,
    save_architecture_diagram,
)
from athena.visualization.plotting import (
    ComparisonBarPlotSpec,
    HeatmapPlotSpec,
    LineCurvePlotSpec,
    LineSeries,
    PlotFormat,
    PlotResult,
    PlotSpec,
    render_attention_heatmap,
    render_plot,
)

__all__ = [
    "ArchitectureDiagramSpec",
    "ComparisonBarPlotSpec",
    "DiagramDirection",
    "DiagramEdge",
    "DiagramNode",
    "DiagramResult",
    "HeatmapPlotSpec",
    "LineCurvePlotSpec",
    "LineSeries",
    "PlotFormat",
    "PlotResult",
    "PlotSpec",
    "build_mermaid_source",
    "render_attention_heatmap",
    "render_diagram_svg",
    "render_plot",
    "save_architecture_diagram",
]
