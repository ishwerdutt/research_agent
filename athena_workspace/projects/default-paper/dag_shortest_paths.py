"""Shortest paths from a source vertex in a directed acyclic graph."""

from collections.abc import Iterable
import heapq


def shortest_paths_dag(
    num_vertices: int,
    edges: Iterable[tuple[int, int, int]],
    source: int,
) -> list[int]:
    """Return shortest distances from ``source`` in a weighted DAG.

    Vertices are numbered from 0 to ``num_vertices - 1``. Unreachable
    vertices have distance -1. Raises ``ValueError`` for invalid vertices,
    negative vertex counts, or graphs that contain a directed cycle.
    """
    if num_vertices < 0:
        raise ValueError("num_vertices must be non-negative")
    if not 0 <= source < num_vertices:
        raise ValueError("source is outside the graph")

    adjacency: list[list[tuple[int, int]]] = [[] for _ in range(num_vertices)]
    indegree = [0] * num_vertices
    for edge in edges:
        try:
            start, end, weight = edge
        except (TypeError, ValueError) as exc:
            raise ValueError("each edge must contain start, end, and weight") from exc
        if not (0 <= start < num_vertices and 0 <= end < num_vertices):
            raise ValueError("edge endpoint is outside the graph")
        adjacency[start].append((end, weight))
        indegree[end] += 1

    # A heap makes the topological ordering deterministic without changing
    # the asymptotic complexity beyond the ordering step.
    ready = [vertex for vertex, degree in enumerate(indegree) if degree == 0]
    heapq.heapify(ready)
    order: list[int] = []
    while ready:
        vertex = heapq.heappop(ready)
        order.append(vertex)
        for neighbor, _ in adjacency[vertex]:
            indegree[neighbor] -= 1
            if indegree[neighbor] == 0:
                heapq.heappush(ready, neighbor)

    if len(order) != num_vertices:
        raise ValueError("graph must be acyclic")

    infinity = float("inf")
    distances: list[int | float] = [infinity] * num_vertices
    distances[source] = 0
    for vertex in order:
        if distances[vertex] == infinity:
            continue
        for neighbor, weight in adjacency[vertex]:
            candidate = distances[vertex] + weight
            if candidate < distances[neighbor]:
                distances[neighbor] = candidate

    return [-1 if distance == infinity else int(distance) for distance in distances]


def format_distances(distances: Iterable[int]) -> str:
    """Format distances as a single space-separated output line."""
    return " ".join(str(distance) for distance in distances)
