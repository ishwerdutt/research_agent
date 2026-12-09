"""Demonstrate shortest paths in a weighted directed acyclic graph.

Run from the repository root with ``python source/example_shortest_paths_dag.py``.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from shortest_paths_dag import shortest_paths_dag

# Each node maps to its outgoing neighbors and edge weights.
GRAPH = {
    "A": {"B": 3, "C": 6},
    "B": {"C": 3, "D": 5},
    "C": {"D": 2, "E": 1},
    "D": {"E": 2},
    "E": {},
}
SOURCE = "A"

# Coordinates are chosen to keep the directed edges and their labels legible.
POSITIONS = {
    "A": (0.0, 0.0),
    "B": (1.0, 1.0),
    "C": (1.0, -1.0),
    "D": (2.2, 0.0),
    "E": (3.3, 0.0),
}


def _draw_graph(distances: dict[str, float], output_path: Path) -> None:
    """Draw the weighted DAG with its shortest distances and save as PNG."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(8, 4.5))

    for node, neighbors in GRAPH.items():
        x1, y1 = POSITIONS[node]
        for neighbor, weight in neighbors.items():
            x2, y2 = POSITIONS[neighbor]
            ax.annotate(
                "",
                xy=(x2, y2),
                xytext=(x1, y1),
                arrowprops={
                    "arrowstyle": "->",
                    "color": "#555555",
                    "lw": 1.5,
                    "shrinkA": 18,
                    "shrinkB": 18,
                },
                zorder=1,
            )
            midpoint = ((x1 + x2) / 2, (y1 + y2) / 2)
            ax.text(
                midpoint[0],
                midpoint[1] + 0.12,
                str(weight),
                ha="center",
                va="center",
                fontsize=9,
                bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none"},
            )

    for node, (x, y) in POSITIONS.items():
        ax.scatter(x, y, s=900, color="#d9eaf7", edgecolors="#2b6f9c", zorder=2)
        distance = distances[node]
        label = "∞" if math.isinf(distance) else f"{distance:g}"
        ax.text(x, y, f"{node}\nd={label}", ha="center", va="center", zorder=3)

    ax.set_title(f"Shortest distances from {SOURCE} (edge weights shown)")
    ax.set_xlim(-0.55, 3.8)
    ax.set_ylim(-1.65, 1.65)
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)


def _print_processing_trace() -> None:
    """Show Kahn topological processing and the algorithm's relaxations."""
    indegree = {node: 0 for node in GRAPH}
    for neighbors in GRAPH.values():
        for neighbor in neighbors:
            indegree[neighbor] += 1

    # Keep the demonstration order stable and easy to follow.
    ready = [node for node in GRAPH if indegree[node] == 0]
    distances = {node: math.inf for node in GRAPH}
    distances[SOURCE] = 0
    print("Topological processing and distance updates:")
    while ready:
        node = ready.pop(0)
        print(f"  Process {node}: distance = {distances[node]:g}")
        for neighbor, weight in GRAPH[node].items():
            old_distance = distances[neighbor]
            candidate = distances[node] + weight
            if candidate < old_distance:
                distances[neighbor] = candidate
                old_text = "∞" if math.isinf(old_distance) else f"{old_distance:g}"
                print(
                    f"    Update {neighbor}: {old_text} -> {candidate:g} "
                    f"via {node} (edge weight {weight})"
                )
            indegree[neighbor] -= 1
            if indegree[neighbor] == 0:
                ready.append(neighbor)


def main() -> dict[str, float]:
    """Run the example, print its results, and save its graph visualization."""
    print("Weighted directed acyclic graph (node: outgoing neighbor, weight):")
    for node, neighbors in GRAPH.items():
        print(f"  {node}: {neighbors}")

    _print_processing_trace()
    distances = shortest_paths_dag(GRAPH, SOURCE)
    print(f"\nFinal shortest distances from {SOURCE}:")
    for node in GRAPH:
        print(f"  {node}: {distances[node]:g}")
    print("Each value is the minimum total edge weight from the source.")

    output_path = (
        Path(os.environ.get("ATHENA_WORKSPACE", "."))
        / "outputs"
        / "plots"
        / "dag_shortest_paths.png"
    )
    _draw_graph(distances, output_path)
    print(f"\nGraph visualization saved to: {output_path}")
    return distances


if __name__ == "__main__":
    main()
