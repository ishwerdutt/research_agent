from collections.abc import Mapping
from math import inf
from typing import Hashable, TypeVar


Node = TypeVar("Node", bound=Hashable)


def shortest_paths_dag(graph: Mapping[Node, Mapping[Node, float]], source: Node) -> dict[Node, float]:
    """Return shortest distances from ``source`` in a weighted DAG.

    ``graph`` is an adjacency mapping: each node maps to its outgoing
    neighbors and edge weights. Nodes with no outgoing edges may be omitted.
    The graph must be acyclic; edge weights may be negative.
    """
    nodes = set(graph)
    for neighbors in graph.values():
        nodes.update(neighbors)

    if source not in nodes:
        raise ValueError(f"source node {source!r} is not in the graph")

    indegree = {node: 0 for node in nodes}
    for neighbors in graph.values():
        for neighbor in neighbors:
            indegree[neighbor] += 1

    ready = [node for node in nodes if indegree[node] == 0]
    topological_order = []
    while ready:
        node = ready.pop()
        topological_order.append(node)
        for neighbor in graph.get(node, {}):
            indegree[neighbor] -= 1
            if indegree[neighbor] == 0:
                ready.append(neighbor)

    if len(topological_order) != len(nodes):
        raise ValueError("graph must be acyclic")

    distances = {node: inf for node in nodes}
    distances[source] = 0
    for node in topological_order:
        if distances[node] == inf:
            continue
        for neighbor, weight in graph.get(node, {}).items():
            candidate = distances[node] + weight
            if candidate < distances[neighbor]:
                distances[neighbor] = candidate

    return distances
