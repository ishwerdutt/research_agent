import math

import pytest

from dag_shortest_path import format_distances, shortest_paths_dag


def test_shortest_paths_dag_handles_negative_edges_and_unreachable_nodes():
    graph = {
        "start": [("middle", 2), ("finish", 8)],
        "middle": [("finish", -3)],
        "finish": [],
        "unreachable": [],
    }

    distances = shortest_paths_dag(graph, "start")

    assert distances["start"] == 0
    assert distances["middle"] == 2
    assert distances["finish"] == -1
    assert math.isinf(distances["unreachable"])


def test_shortest_paths_dag_rejects_cycles():
    with pytest.raises(ValueError, match="cycle"):
        shortest_paths_dag({"a": [("b", 1)], "b": [("a", 1)]}, "a")


def test_format_distances_returns_lines():
    assert format_distances({"a": 0, "b": 3}) == "a: 0\nb: 3"
