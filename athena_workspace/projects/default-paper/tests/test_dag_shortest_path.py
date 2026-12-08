import math

import pytest

from dag_shortest_path import dag_shortest_paths, shortest_paths


def test_basic_paths():
    graph = {
        "A": {"B": 3, "C": 6},
        "B": {"C": 2, "D": 4},
        "C": {"D": 1},
        "D": {},
    }

    assert shortest_paths(graph, "A") == {
        "A": 0,
        "B": 3,
        "C": 5,
        "D": 6,
    }


def test_negative_edge_weights_are_supported():
    graph = {
        "s": [("a", 4), ("b", 5)],
        "a": [("b", -2), ("t", 4)],
        "b": [("t", 3)],
        "t": [],
    }

    assert dag_shortest_paths(graph, "s") == {
        "s": 0,
        "a": 4,
        "b": 2,
        "t": 5,
    }


def test_unreachable_vertices_have_infinite_distance():
    graph = {"s": {"a": 2}, "a": {}, "isolated": {}}

    distances = shortest_paths(graph, "s")

    assert distances["s"] == 0
    assert distances["a"] == 2
    assert math.isinf(distances["isolated"])


def test_cycle_raises_value_error():
    graph = {"a": {"b": 1}, "b": {"c": 1}, "c": {"a": 1}}

    with pytest.raises(ValueError, match="cyclic"):
        shortest_paths(graph, "a")


def test_missing_source_raises_key_error():
    with pytest.raises(KeyError, match="source"):
        shortest_paths({"a": {}}, "missing")


def test_non_numeric_edge_weight_raises_value_error():
    with pytest.raises(ValueError, match="real number"):
        shortest_paths({"a": {"b": "heavy"}}, "a")
