"""Demonstrate shortest paths in a weighted directed acyclic graph."""

from __future__ import annotations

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
        ax.text(x, y, f"{node}\nd={distances[node]}", ha="center", va="center", zorder=3)

    ax.set_title(f"Shortest paths from {SOURCE}")
    ax.set_xlim(-0.5, 3.8)
    ax.set_ylim(-1.7, 1.7)
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(output_path, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    """Compute and print distances, then save the example visualization."""
    distances = shortest_paths_dag(GRAPH, SOURCE)
    print(f"Shortest distances from {SOURCE}:")
    for node in GRAPH:
        print(f"  {node}: {distances[node]}")

    output_path = (
        Path(os.environ.get("ATHENA_WORKSPACE", "."))
        / "outputs"
        / "plots"
        / "dag_shortest_paths.png"
    )
    _draw_graph(distances, output_path)
    print(f"Saved plot to {output_path}")


if __name__ == "__main__":
    main()
