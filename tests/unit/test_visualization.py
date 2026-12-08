from pathlib import Path
import sys

import matplotlib
import pytest
from pydantic import ValidationError

from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness import PolicyContext, ToolDispatcher, ToolError
from athena.core.messages import ToolCallRequest
from athena.sandbox import ProjectWorkspaceManager
from athena.tools import ToolRegistry
from athena.tools.visualization import register_visualization_tools
from athena.visualization import (
    ArchitectureDiagramSpec,
    ComparisonBarPlotSpec,
    DiagramEdge,
    DiagramNode,
    HeatmapPlotSpec,
    LineCurvePlotSpec,
    LineSeries,
    build_mermaid_source,
    render_attention_heatmap,
    render_plot,
    save_architecture_diagram,
)


def test_plotting_specs_render_png_and_svg_safely_with_agg(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("viz-plots")

    assert matplotlib.get_backend().lower() == "agg"

    heatmap_res = render_plot(
        ws.root,
        HeatmapPlotSpec(
            title="Similarity",
            matrix=[[0.8, 0.2], [0.1, 0.9]],
            x_labels=["k1", "k2"],
            y_labels=["q1", "q2"],
            annotate=True,
        ),
        filename="sim_matrix",
        output_format="png",
    )
    assert heatmap_res.path == "outputs/plots/sim_matrix.png"
    assert (ws.root / heatmap_res.path).read_bytes().startswith(b"\x89PNG")

    line_res = render_plot(
        ws.root,
        LineCurvePlotSpec(
            title="Loss Curve",
            series=[LineSeries(label="train", y=[1.2, 0.6, 0.25])],
        ),
        filename="loss",
        output_format="svg",
    )
    assert line_res.path == "outputs/plots/loss.svg"
    assert "<svg" in (ws.root / line_res.path).read_text(encoding="utf-8")

    bar_res = render_plot(
        ws.root,
        ComparisonBarPlotSpec(
            title="BLEU Comparison",
            categories=["LSTM", "Transformer"],
            values=[24.6, 28.4],
        ),
        filename="bleu",
    )
    assert bar_res.path == "outputs/plots/bleu.png"
    assert (ws.root / bar_res.path).is_file()

    attn_res = render_attention_heatmap(
        ws.root,
        weights=[[0.7, 0.3], [0.2, 0.8]],
        query_tokens=["The", "cat"],
        key_tokens=["The", "cat"],
    )
    assert attn_res.path == "outputs/plots/attention_heatmap.png"
    assert (ws.root / attn_res.path).is_file()


def test_plot_spec_and_filename_validation() -> None:
    with pytest.raises(ValidationError):
        HeatmapPlotSpec(matrix=[[1.0, 2.0], [3.0]])

    with pytest.raises(ValidationError):
        ComparisonBarPlotSpec(categories=["A", "B"], values=[1.0])

    with pytest.raises(ToolError, match="Invalid plot filename"):
        render_plot(
            Path("."),
            ComparisonBarPlotSpec(categories=["A"], values=[1.0]),
            filename="../bad!",
        )


def test_diagram_builder_generates_mermaid_and_svg(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("viz-diagrams")

    spec = ArchitectureDiagramSpec(
        title="Transformer Block",
        direction="LR",
        nodes=[
            DiagramNode(node_id="input", label="Input Embeddings", group="Encoder"),
            DiagramNode(node_id="attn", label="Multi-Head Attention", group="Encoder"),
            DiagramNode(node_id="ffn", label="Feed Forward"),
        ],
        edges=[
            DiagramEdge(source="input", target="attn", label="Q, K, V"),
            DiagramEdge(source="attn", target="ffn"),
        ],
    )
    mmd = build_mermaid_source(spec)
    assert "flowchart LR" in mmd
    assert "subgraph grp_1" in mmd
    assert 'input -->|"Q, K, V"| attn' in mmd

    result = save_architecture_diagram(ws.root, spec, filename="transformer_block")
    assert result.mmd_path == "outputs/diagrams/transformer_block.mmd"
    assert result.svg_path == "outputs/diagrams/transformer_block.svg"
    assert (ws.root / result.mmd_path).is_file()
    svg_text = (ws.root / result.svg_path).read_text(encoding="utf-8")
    assert "<svg" in svg_text
    assert "Multi-Head Attention" in svg_text

    with pytest.raises(ValidationError):
        ArchitectureDiagramSpec(
            nodes=[DiagramNode(node_id="a", label="A")],
            edges=[DiagramEdge(source="a", target="missing")],
        )


def test_visualization_tools_dispatch_and_emit_artifact_events(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("viz-tools")
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)

    registry = register_visualization_tools(ToolRegistry(), ws.root, event_bus=bus)
    dispatcher = ToolDispatcher(registry=registry)
    ctx = PolicyContext(workspace_root=ws.root)

    plot_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="v1",
            name="plot_data",
            arguments={
                "spec": {
                    "kind": "line_curve",
                    "title": "Accuracy",
                    "series": [{"label": "val", "y": [0.5, 0.8, 0.92]}],
                },
                "filename": "acc",
            },
        ),
        ctx,
    )
    assert plot_res.success is True
    assert plot_res.output.path == "outputs/plots/acc.png"

    attn_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="v2",
            name="generate_attention_visualization",
            arguments={
                "weights": [[0.9, 0.1], [0.4, 0.6]],
                "query_tokens": ["q0", "q1"],
                "key_tokens": ["k0", "k1"],
            },
        ),
        ctx,
    )
    assert attn_res.success is True
    assert (ws.root / attn_res.output.path).is_file()

    diag_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="v3",
            name="generate_architecture_diagram",
            arguments={
                "spec": {
                    "title": "Pipeline",
                    "nodes": [
                        {"node_id": "a", "label": "Paper"},
                        {"node_id": "b", "label": "Sandbox"},
                    ],
                    "edges": [{"source": "a", "target": "b"}],
                },
                "filename": "pipeline",
            },
        ),
        ctx,
    )
    assert diag_res.success is True
    assert (ws.root / diag_res.output.mmd_path).is_file()
    assert (ws.root / diag_res.output.svg_path).is_file()

    assert len(events) == 3
    assert all(e.event_type == EventType.ARTIFACT_CREATED for e in events)
