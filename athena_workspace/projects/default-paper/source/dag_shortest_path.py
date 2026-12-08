"""Shortest paths in directed acyclic graphs.

Graphs are represented as mappings from nodes to iterables of ``(neighbor,
weight)`` pairs. Nodes that appear only as neighbors are treated as having no
outgoing edges.
"""

from collections.abc import Hashable, Iterable, Mapping
from typing import TypeVar

Node = TypeVar("Node", bound=Hashable)
Weight = TypeVar("Weight", int, float)


def _topological_order(graph: Mapping[Node, Iterable[tuple[Node, Weight]]]) -> list[Node]:
    """Return a topological ordering, raising ValueError if the graph has a cycle."""
    nodes = set(graph)
    adjacency: dict[Node, list[tuple[Node, Weight]]] = {}
    for node, edges in graph.items():
        adjacency[node] = list(edges)
        nodes.update(neighbor for neighbor, _ in adjacency[node])

    state: dict[Node, int] = {}
    order: list[Node] = []

    def visit(node: Node) -> None:
        marker = state.get(node, 0)
        if marker == 1:
            raise ValueError("shortest paths require a directed acyclic graph")
        if marker == 2:
            return
        state[node] = 1
        for neighbor, _ in adjacency.get(node, ()):
            visit(neighbor)
        state[node] = 2
        order.append(node)

    for node in nodes:
        visit(node)
    order.reverse()
    return order


def _shortest_paths(
    graph: Mapping[Node, Iterable[tuple[Node, Weight]]], source: Node
) -> tuple[dict[Node, Weight | int], dict[Node, Node]]:
    """Compute source distances and predecessors in topological order."""
    adjacency = {node: list(edges) for node, edges in graph.items()}
    order = _topological_order(adjacency)
    if source not in order:
        order.append(source)

    distances: dict[Node, Weight | int] = {source: 0}
    predecessors: dict[Node, Node] = {}
    for node in order:
        if node not in distances:
            continue
        for neighbor, weight in adjacency.get(node, ()):
            candidate = distances[node] + weight
            if neighbor not in distances or candidate < distances[neighbor]:
                distances[neighbor] = candidate
                predecessors[neighbor] = node
    return distances, predecessors


def shortest_distances(
    graph: Mapping[Node, Iterable[tuple[Node, Weight]]], source: Node
) -> dict[Node, Weight | int]:
    """Return shortest distances from ``source`` to all reachable nodes.

    Negative edge weights are supported because the graph must be a DAG.
    """
    distances, _ = _shortest_paths(graph, source)
    return distances


def shortest_path(
    graph: Mapping[Node, Iterable[tuple[Node, Weight]]], source: Node, destination: Node
) -> tuple[Weight | int | None, list[Node]]:
    """Return ``(distance, path)`` from source to destination.

    An unreachable destination returns ``(None, [])``.
    """
    distances, predecessors = _shortest_paths(graph, source)
    if destination not in distances:
        return None, []

    path = [destination]
    while path[-1] != source:
        path.append(predecessors[path[-1]])
    path.reverse()
    return distances[destination], path


if __name__ == "__main__":
    example = {
        "A": [("B", 2), ("C", 1)],
        "B": [("D", 5)],
        "C": [("B", 1)],
        "D": [],
    }
    distance, path = shortest_path(example, "A", "D")
    print(f"Shortest distance: {distance}; path: {' -> '.join(path)}")
