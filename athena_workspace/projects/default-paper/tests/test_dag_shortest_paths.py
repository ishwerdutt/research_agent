import pytest

from dag_shortest_paths import format_distances, shortest_paths_dag


def test_basic_shortest_path_and_output_format():
    edges = [(0, 1, 4), (0, 2, 1), (2, 1, 2), (1, 3, 1), (2, 3, 5)]

    distances = shortest_paths_dag(4, edges, 0)

    assert distances == [0, 3, 1, 4]
    assert format_distances(distances) == "0 3 1 4"


def test_negative_edge_weights_are_supported():
    edges = [(0, 1, 3), (0, 2, 5), (1, 2, -4), (2, 3, 2)]

    assert shortest_paths_dag(4, edges, 0) == [0, 3, -1, 1]


def test_unreachable_vertices_are_reported_as_minus_one():
    edges = [(0, 1, 7), (2, 3, 1)]

    assert shortest_paths_dag(4, edges, 0) == [0, 7, -1, -1]


def test_rejects_invalid_source_and_edge_endpoints():
    with pytest.raises(ValueError):
        shortest_paths_dag(3, [], 3)
    with pytest.raises(ValueError):
        shortest_paths_dag(3, [(0, 3, 2)], 0)


def test_rejects_cycles():
    with pytest.raises(ValueError, match="acyclic"):
        shortest_paths_dag(2, [(0, 1, 1), (1, 0, 1)], 0)
