import hashlib
from pathlib import Path
import re
from typing import Annotated, Literal
from uuid import uuid4

import matplotlib

# Always enforce headless Agg backend before importing pyplot (SDD Principle 1).
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pydantic import BaseModel, Field, model_validator

from athena.core.harness.errors import ToolError
from athena.sandbox.workspace import resolve_workspace_path

PlotFormat = Literal["png", "svg"]
_SAFE_STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _sanitize_filename(filename: str | None, *, default_prefix: str, ext: str) -> str:
    if filename is None:
        return f"{default_prefix}_{uuid4().hex[:8]}.{ext}"
    raw_name = Path(filename).name
    stem = Path(raw_name).stem
    if not _SAFE_STEM_RE.match(stem):
        raise ToolError(f"Invalid plot filename {filename!r}.")
    return f"{stem}.{ext}"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class HeatmapPlotSpec(BaseModel):
    """Structured specification for a 2D heatmap plot."""

    kind: Literal["heatmap"] = "heatmap"
    title: str = "Heatmap"
    matrix: list[list[float]] = Field(min_length=1)
    x_labels: list[str] = Field(default_factory=list)
    y_labels: list[str] = Field(default_factory=list)
    x_title: str = ""
    y_title: str = ""
    cmap: str = "viridis"
    annotate: bool = False

    @model_validator(mode="after")
    def _validate_rectangular(self) -> "HeatmapPlotSpec":
        cols = len(self.matrix[0])
        if cols == 0:
            raise ValueError("Heatmap matrix must have at least one column.")
        for idx, row in enumerate(self.matrix):
            if len(row) != cols:
                raise ValueError(
                    f"Heatmap matrix row {idx} has length {len(row)}, expected {cols}."
                )
        if self.x_labels and len(self.x_labels) != cols:
            raise ValueError(
                f"x_labels length ({len(self.x_labels)}) must match columns ({cols})."
            )
        if self.y_labels and len(self.y_labels) != len(self.matrix):
            raise ValueError(
                f"y_labels length ({len(self.y_labels)}) must match rows ({len(self.matrix)})."
            )
        return self


class LineSeries(BaseModel):
    """Single data series inside a LineCurvePlotSpec."""

    label: str
    y: list[float] = Field(min_length=1)
    x: list[float] | None = None

    @model_validator(mode="after")
    def _validate_xy(self) -> "LineSeries":
        if self.x is not None and len(self.x) != len(self.y):
            raise ValueError(
                f"Series '{self.label}' x length ({len(self.x)}) != y length ({len(self.y)})."
            )
        return self


class LineCurvePlotSpec(BaseModel):
    """Structured specification for one or more 1D line curves."""

    kind: Literal["line_curve"] = "line_curve"
    title: str = "Line Curve"
    series: list[LineSeries] = Field(min_length=1)
    x_title: str = "Step"
    y_title: str = "Value"
    grid: bool = True


class ComparisonBarPlotSpec(BaseModel):
    """Structured specification for a categorical comparison bar chart."""

    kind: Literal["comparison_bar"] = "comparison_bar"
    title: str = "Comparison"
    categories: list[str] = Field(min_length=1)
    values: list[float] = Field(min_length=1)
    x_title: str = ""
    y_title: str = "Value"

    @model_validator(mode="after")
    def _validate_lengths(self) -> "ComparisonBarPlotSpec":
        if len(self.categories) != len(self.values):
            raise ValueError(
                f"categories ({len(self.categories)}) and values ({len(self.values)}) must match."
            )
        return self


PlotSpec = Annotated[
    HeatmapPlotSpec | LineCurvePlotSpec | ComparisonBarPlotSpec,
    Field(discriminator="kind"),
]


class PlotResult(BaseModel):
    """Metadata for a safely rendered plot artifact under outputs/plots/."""

    path: str
    format: PlotFormat
    kind: str
    size_bytes: int
    sha256: str


def render_plot(
    project_root: Path,
    spec: PlotSpec,
    *,
    filename: str | None = None,
    output_format: PlotFormat = "png",
) -> PlotResult:
    """Render a validated PlotSpec via matplotlib Agg backend into outputs/plots/."""
    resolved_root = project_root.resolve()
    plots_dir = resolve_workspace_path(resolved_root, "outputs/plots")
    plots_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_filename(filename, default_prefix=spec.kind, ext=output_format)
    out_path = resolve_workspace_path(plots_dir, safe_name)

    fig, ax = plt.subplots(figsize=(6.4, 4.4), dpi=140)
    try:
        if isinstance(spec, HeatmapPlotSpec):
            _draw_heatmap(fig, ax, spec)
        elif isinstance(spec, LineCurvePlotSpec):
            _draw_line_curve(ax, spec)
        elif isinstance(spec, ComparisonBarPlotSpec):
            _draw_comparison_bar(ax, spec)
        else:
            raise ToolError(f"Unsupported plot spec kind: {type(spec).__name__}")

        fig.tight_layout()
        fig.savefig(out_path, format=output_format)
    finally:
        plt.close(fig)

    raw_bytes = out_path.read_bytes()
    rel_path = out_path.relative_to(resolved_root).as_posix()
    return PlotResult(
        path=rel_path,
        format=output_format,
        kind=spec.kind,
        size_bytes=len(raw_bytes),
        sha256=_sha256_bytes(raw_bytes),
    )


def render_attention_heatmap(
    project_root: Path,
    *,
    weights: list[list[float]],
    query_tokens: list[str] | None = None,
    key_tokens: list[str] | None = None,
    title: str = "Scaled Dot-Product Attention Weights",
    filename: str | None = None,
    output_format: PlotFormat = "png",
) -> PlotResult:
    """Render an attention weight matrix heatmap into outputs/plots/."""
    spec = HeatmapPlotSpec(
        title=title,
        matrix=weights,
        x_labels=key_tokens or [],
        y_labels=query_tokens or [],
        x_title="Keys",
        y_title="Queries",
        cmap="viridis",
        annotate=len(weights) <= 8 and len(weights[0]) <= 8,
    )
    return render_plot(
        project_root,
        spec,
        filename=filename or "attention_heatmap",
        output_format=output_format,
    )


def _draw_heatmap(fig: plt.Figure, ax: plt.Axes, spec: HeatmapPlotSpec) -> None:
    arr = np.asarray(spec.matrix, dtype=float)
    im = ax.imshow(arr, cmap=spec.cmap, aspect="auto")
    fig.colorbar(im, ax=ax)
    ax.set_title(spec.title)
    if spec.x_title:
        ax.set_xlabel(spec.x_title)
    if spec.y_title:
        ax.set_ylabel(spec.y_title)
    if spec.x_labels:
        ax.set_xticks(range(len(spec.x_labels)))
        ax.set_xticklabels(spec.x_labels, rotation=35, ha="right")
    if spec.y_labels:
        ax.set_yticks(range(len(spec.y_labels)))
        ax.set_yticklabels(spec.y_labels)
    if spec.annotate:
        mid = float(np.nanmean(arr))
        for r in range(arr.shape[0]):
            for c in range(arr.shape[1]):
                val = arr[r, c]
                color = "white" if val < mid else "black"
                ax.text(c, r, f"{val:.2f}", ha="center", va="center", color=color, fontsize=8)


def _draw_line_curve(ax: plt.Axes, spec: LineCurvePlotSpec) -> None:
    for item in spec.series:
        x_vals = item.x if item.x is not None else list(range(len(item.y)))
        ax.plot(x_vals, item.y, marker="o", markersize=3, label=item.label)
    ax.set_title(spec.title)
    ax.set_xlabel(spec.x_title)
    ax.set_ylabel(spec.y_title)
    if spec.grid:
        ax.grid(True, linestyle="--", alpha=0.4)
    if len(spec.series) > 1 or any(s.label for s in spec.series):
        ax.legend()


def _draw_comparison_bar(ax: plt.Axes, spec: ComparisonBarPlotSpec) -> None:
    x_pos = np.arange(len(spec.categories))
    ax.bar(x_pos, spec.values, color="#3b82f6")
    ax.set_xticks(x_pos)
    ax.set_xticklabels(spec.categories, rotation=25, ha="right")
    ax.set_title(spec.title)
    if spec.x_title:
        ax.set_xlabel(spec.x_title)
    ax.set_ylabel(spec.y_title)
    ax.grid(True, axis="y", linestyle="--", alpha=0.4)
