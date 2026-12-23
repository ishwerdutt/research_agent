from collections import defaultdict, deque
import hashlib
import html
from pathlib import Path
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from athena.core.harness.errors import ToolError
from athena.sandbox.workspace import resolve_workspace_path

DiagramDirection = Literal["LR", "TD", "TB", "RL"]
_NODE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SAFE_STEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class DiagramNode(BaseModel):
    """Node inside a structured architecture diagram."""

    node_id: str
    label: str
    group: str = ""

    @model_validator(mode="after")
    def _validate_node_id(self) -> "DiagramNode":
        if not _NODE_ID_RE.match(self.node_id):
            raise ValueError(
                f"node_id must match ^[A-Za-z_][A-Za-z0-9_]{{0,63}}$ (got {self.node_id!r})."
            )
        return self


class DiagramEdge(BaseModel):
    """Directed edge between two DiagramNodes."""

    source: str
    target: str
    label: str = ""


class ArchitectureDiagramSpec(BaseModel):
    """Structured Mermaid + SVG architecture diagram specification."""

    title: str = "Architecture Diagram"
    direction: DiagramDirection = "LR"
    nodes: list[DiagramNode] = Field(min_length=1)
    edges: list[DiagramEdge] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_graph(self) -> "ArchitectureDiagramSpec":
        seen: set[str] = set()
        for node in self.nodes:
            if node.node_id in seen:
                raise ValueError(f"Duplicate node_id '{node.node_id}'.")
            seen.add(node.node_id)
        for edge in self.edges:
            if edge.source not in seen:
                raise ValueError(f"Edge source '{edge.source}' is not a defined node_id.")
            if edge.target not in seen:
                raise ValueError(f"Edge target '{edge.target}' is not a defined node_id.")
        return self


class DiagramResult(BaseModel):
    """Metadata for saved .mmd and .svg diagram artifacts."""

    mmd_path: str
    svg_path: str | None = None
    mermaid_source: str
    size_bytes: int
    sha256: str


def _escape_mermaid_label(text: str) -> str:
    return text.replace('"', "'").replace("\n", " ").strip()


def build_mermaid_source(spec: ArchitectureDiagramSpec) -> str:
    """Build deterministic Mermaid flowchart source from ArchitectureDiagramSpec."""
    lines: list[str] = [f"flowchart {spec.direction}"]

    grouped: dict[str, list[DiagramNode]] = defaultdict(list)
    ungrouped: list[DiagramNode] = []
    for node in spec.nodes:
        if node.group.strip():
            grouped[node.group.strip()].append(node)
        else:
            ungrouped.append(node)

    for node in ungrouped:
        lines.append(f'    {node.node_id}["{_escape_mermaid_label(node.label)}"]')

    for idx, (group_name, members) in enumerate(grouped.items(), start=1):
        lines.append(f'    subgraph grp_{idx}["{_escape_mermaid_label(group_name)}"]')
        for node in members:
            lines.append(f'        {node.node_id}["{_escape_mermaid_label(node.label)}"]')
        lines.append("    end")

    for edge in spec.edges:
        if edge.label.strip():
            lines.append(
                f'    {edge.source} -->|"{_escape_mermaid_label(edge.label)}"| {edge.target}'
            )
        else:
            lines.append(f"    {edge.source} --> {edge.target}")

    return "\n".join(lines) + "\n"


def _compute_node_layers(spec: ArchitectureDiagramSpec) -> dict[str, int]:
    indegree: dict[str, int] = {n.node_id: 0 for n in spec.nodes}
    adj: dict[str, list[str]] = {n.node_id: [] for n in spec.nodes}
    for edge in spec.edges:
        adj[edge.source].append(edge.target)
        indegree[edge.target] += 1

    layers: dict[str, int] = {n.node_id: 0 for n in spec.nodes}
    queue = deque([nid for nid, deg in indegree.items() if deg == 0])
    visited_count = 0

    while queue:
        curr = queue.popleft()
        visited_count += 1
        for nxt in adj[curr]:
            layers[nxt] = max(layers[nxt], layers[curr] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if visited_count < len(spec.nodes):
        # Fallback ordering if cycles exist
        for idx, node in enumerate(spec.nodes):
            layers.setdefault(node.node_id, idx)

    return layers


def render_diagram_svg(spec: ArchitectureDiagramSpec) -> str:
    """Render a self-contained SVG diagram without external JS/browser dependencies."""
    layers = _compute_node_layers(spec)
    by_layer: dict[int, list[DiagramNode]] = defaultdict(list)
    for node in spec.nodes:
        by_layer[layers[node.node_id]].append(node)

    box_w, box_h = 170, 54
    gap_x, gap_y = 65, 36
    pad_x, pad_y = 32, 54
    horizontal = spec.direction in ("LR", "RL")

    positions: dict[str, tuple[int, int]] = {}
    max_x, max_y = 300, 180

    ordered_layers = sorted(by_layer.keys())
    if spec.direction == "RL":
        ordered_layers = list(reversed(ordered_layers))

    for layer_idx, layer_key in enumerate(ordered_layers):
        nodes_in_layer = by_layer[layer_key]
        for slot_idx, node in enumerate(nodes_in_layer):
            if horizontal:
                x = pad_x + layer_idx * (box_w + gap_x)
                y = pad_y + slot_idx * (box_h + gap_y)
            else:
                x = pad_x + slot_idx * (box_w + gap_x)
                y = pad_y + layer_idx * (box_h + gap_y)
            positions[node.node_id] = (x, y)
            max_x = max(max_x, x + box_w + pad_x)
            max_y = max(max_y, y + box_h + pad_x)

    svg_parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{max_x}" height="{max_y}" '
        f'viewBox="0 0 {max_x} {max_y}">',
        "<defs>",
        '  <marker id="arrow" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">',
        '    <polygon points="0 0, 10 3.5, 0 7" fill="#475569" />',
        "  </marker>",
        "</defs>",
        '<rect width="100%" height="100%" fill="#ffffff" />',
        f'<text x="{pad_x}" y="28" font-family="sans-serif" font-size="16" '
        f'font-weight="bold" fill="#0f172a">{html.escape(spec.title)}</text>',
    ]

    for edge in spec.edges:
        sx, sy = positions[edge.source]
        tx, ty = positions[edge.target]
        if horizontal:
            x1, y1 = sx + box_w, sy + box_h // 2
            x2, y2 = tx, ty + box_h // 2
        else:
            x1, y1 = sx + box_w // 2, sy + box_h
            x2, y2 = tx + box_w // 2, ty
        svg_parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
            'stroke="#475569" stroke-width="2" marker-end="url(#arrow)" />'
        )
        if edge.label.strip():
            mx, my = (x1 + x2) // 2, (y1 + y2) // 2 - 6
            svg_parts.append(
                f'<text x="{mx}" y="{my}" text-anchor="middle" font-family="sans-serif" '
                f'font-size="11" fill="#334155">{html.escape(edge.label)}</text>'
            )

    for node in spec.nodes:
        x, y = positions[node.node_id]
        svg_parts.append(
            f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="8" '
            'fill="#eff6ff" stroke="#2563eb" stroke-width="1.5" />'
        )
        raw_label = node.label
        if len(raw_label) > 22:
            raw_label = raw_label[:19] + "..."
        label = html.escape(raw_label)
        svg_parts.append(
            f'<text x="{x + box_w // 2}" y="{y + box_h // 2 + 5}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="12" fill="#1e293b">{label}</text>'
        )

    svg_parts.append("</svg>\n")
    return "\n".join(svg_parts)


def save_architecture_diagram(
    project_root: Path,
    spec: ArchitectureDiagramSpec,
    *,
    filename: str | None = None,
    generate_svg: bool = True,
) -> DiagramResult:
    """Persist Mermaid (.mmd) and optional SVG (.svg) diagram artifacts under outputs/diagrams/."""
    resolved_root = project_root.resolve()
    diagrams_dir = resolve_workspace_path(resolved_root, "outputs/diagrams")
    diagrams_dir.mkdir(parents=True, exist_ok=True)

    if filename is None:
        stem = f"diagram_{uuid4().hex[:8]}"
    else:
        stem = Path(Path(filename).name).stem
        if not _SAFE_STEM_RE.match(stem):
            raise ToolError(f"Invalid diagram filename {filename!r}.")

    mmd_source = build_mermaid_source(spec)
    mmd_path = resolve_workspace_path(diagrams_dir, f"{stem}.mmd")
    mmd_bytes = mmd_source.encode("utf-8")
    mmd_path.write_bytes(mmd_bytes)

    svg_rel: str | None = None
    if generate_svg:
        svg_path = resolve_workspace_path(diagrams_dir, f"{stem}.svg")
        svg_path.write_text(render_diagram_svg(spec), encoding="utf-8")
        svg_rel = svg_path.relative_to(resolved_root).as_posix()

    return DiagramResult(
        mmd_path=mmd_path.relative_to(resolved_root).as_posix(),
        svg_path=svg_rel,
        mermaid_source=mmd_source,
        size_bytes=len(mmd_bytes),
        sha256=hashlib.sha256(mmd_bytes).hexdigest(),
    )
