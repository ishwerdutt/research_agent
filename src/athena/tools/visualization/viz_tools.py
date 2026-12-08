from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from athena.core.events import AthenaEvent, EventBus, EventType
from athena.tools.base import Permission, ToolDefinition
from athena.tools.registry import ToolRegistry
from athena.visualization.diagrams import (
    ArchitectureDiagramSpec,
    DiagramResult,
    save_architecture_diagram,
)
from athena.visualization.plotting import (
    PlotFormat,
    PlotResult,
    PlotSpec,
    render_attention_heatmap,
    render_plot,
)


class PlotDataInput(BaseModel):
    spec: PlotSpec = Field(description="Structured heatmap, line_curve, or comparison_bar spec.")
    filename: str | None = Field(
        default=None,
        description="Optional output filename stem inside outputs/plots/.",
    )
    output_format: PlotFormat = Field(default="png", description="Image format ('png' or 'svg').")


class GenerateDiagramInput(BaseModel):
    spec: ArchitectureDiagramSpec = Field(description="Structured node/edge Mermaid diagram spec.")
    filename: str | None = Field(
        default=None,
        description="Optional output filename stem inside outputs/diagrams/.",
    )
    generate_svg: bool = Field(
        default=True,
        description="Also render a standalone SVG file alongside the .mmd source.",
    )


class GenerateAttentionVizInput(BaseModel):
    weights: list[list[float]] = Field(
        min_length=1,
        description="2D attention weight matrix (queries x keys).",
    )
    query_tokens: list[str] = Field(default_factory=list, description="Optional query axis labels.")
    key_tokens: list[str] = Field(default_factory=list, description="Optional key axis labels.")
    title: str = Field(
        default="Scaled Dot-Product Attention Weights",
        description="Plot title.",
    )
    filename: str | None = Field(
        default=None,
        description="Optional output filename stem inside outputs/plots/.",
    )
    output_format: PlotFormat = Field(default="png", description="Image format ('png' or 'svg').")


def create_visualization_tools(
    workspace_root: Path,
    *,
    event_bus: EventBus | None = None,
) -> list[ToolDefinition]:
    """Create Day 9 safe plotting and architecture diagram tools."""
    resolved_root = workspace_root.resolve()

    def _emit_artifact(payload: dict[str, Any]) -> None:
        if event_bus is not None:
            event_bus.publish(
                AthenaEvent(
                    event_type=EventType.ARTIFACT_CREATED,
                    agent_name="visualization",
                    payload=payload,
                )
            )

    def plot_data(args: PlotDataInput) -> PlotResult:
        res = render_plot(
            resolved_root,
            args.spec,
            filename=args.filename,
            output_format=args.output_format,
        )
        _emit_artifact({"artifact_type": "plot", "path": res.path, "kind": res.kind})
        return res

    def generate_architecture_diagram(args: GenerateDiagramInput) -> DiagramResult:
        res = save_architecture_diagram(
            resolved_root,
            args.spec,
            filename=args.filename,
            generate_svg=args.generate_svg,
        )
        _emit_artifact(
            {
                "artifact_type": "diagram",
                "mmd_path": res.mmd_path,
                "svg_path": res.svg_path,
            }
        )
        return res

    def generate_attention_visualization(args: GenerateAttentionVizInput) -> PlotResult:
        res = render_attention_heatmap(
            resolved_root,
            weights=args.weights,
            query_tokens=args.query_tokens,
            key_tokens=args.key_tokens,
            title=args.title,
            filename=args.filename,
            output_format=args.output_format,
        )
        _emit_artifact({"artifact_type": "plot", "path": res.path, "kind": "attention_heatmap"})
        return res

    return [
        ToolDefinition(
            name="plot_data",
            description="Render a structured heatmap, line_curve, or comparison_bar plot to outputs/plots/.",
            input_schema=PlotDataInput,
            output_schema=PlotResult,
            handler=plot_data,
            permission=Permission.WRITE,
            requires_approval=False,
        ),
        ToolDefinition(
            name="generate_architecture_diagram",
            description="Generate a Mermaid (.mmd) and SVG (.svg) architecture diagram under outputs/diagrams/.",
            input_schema=GenerateDiagramInput,
            output_schema=DiagramResult,
            handler=generate_architecture_diagram,
            permission=Permission.WRITE,
            requires_approval=False,
        ),
        ToolDefinition(
            name="generate_attention_visualization",
            description="Render a scaled dot-product attention weight heatmap under outputs/plots/.",
            input_schema=GenerateAttentionVizInput,
            output_schema=PlotResult,
            handler=generate_attention_visualization,
            permission=Permission.WRITE,
            requires_approval=False,
        ),
    ]


def register_visualization_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    *,
    event_bus: EventBus | None = None,
) -> ToolRegistry:
    """Register Day 9 visualization tools onto an existing ToolRegistry."""
    for tool in create_visualization_tools(workspace_root, event_bus=event_bus):
        registry.register(tool)
    return registry
