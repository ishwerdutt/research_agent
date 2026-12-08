"""Shortest paths in a directed acyclic graph."""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping
import heapq
import math


def shortest_paths_dag(
    graph: Mapping[Hashable, Iterable[tuple[Hashable, float]]],
    start: Hashable,
) -> dict[Hashable, float]:
    """Return shortest distances from *start* in a weighted DAG.

    The graph maps each node to an iterable of ``(neighbor, weight)`` pairs.
    Nodes that occur only as neighbors are included in the result. Unreachable
    nodes have distance ``math.inf``. Raises ``ValueError`` if the graph has a
    cycle.
    """
    adjacency: dict[Hashable, list[tuple[Hashable, float]]] = {}
    nodes = set(graph)
    indegree: dict[Hashable, int] = {node: 0 for node in nodes}

    for node, edges in graph.items():
        adjacency[node] = list(edges)
        for neighbor, _weight in adjacency[node]:
            nodes.add(neighbor)
            indegree.setdefault(neighbor, 0)
            indegree[neighbor] += 1

    for node in nodes:
        adjacency.setdefault(node, [])

    # A heap provides deterministic ordering when nodes of the same type are
    # comparable, without requiring nodes in general to be mutually orderable.
    ready = [(index, node) for index, node in enumerate(nodes) if indegree[node] == 0]
    heapq.heapify(ready)
    order: list[Hashable] = []
    sequence = len(ready)
    while ready:
        _index, node = heapq.heappop(ready)
        order.append(node)
        for neighbor, _weight in adjacency[node]:
            indegree[neighbor] -= 1
            if indegree[neighbor] == 0:
                heapq.heappush(ready, (sequence, neighbor))
                sequence += 1

    if len(order) != len(nodes):
        raise ValueError("graph contains a cycle; shortest_paths_dag requires a DAG")

    distances = {node: math.inf for node in nodes}
    distances[start] = 0
    # Include a start node that does not otherwise appear in the graph.
    if start not in adjacency:
        adjacency[start] = []
        order.append(start)

    for node in order:
        distance = distances.get(node, math.inf)
        if distance == math.inf:
            continue
        for neighbor, weight in adjacency.get(node, ()):
            candidate = distance + weight
            if candidate < distances.get(neighbor, math.inf):
                distances[neighbor] = candidate
    return distances


def format_distances(distances: Mapping[Hashable, float]) -> str:
    """Format a distance mapping as one ``node: distance`` entry per line."""
    return "\n".join(f"{node}: {distance}" for node, distance in distances.items())
