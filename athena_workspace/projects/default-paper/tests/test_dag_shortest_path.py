from dag_shortest_path import shortest_distances, shortest_path


def test_direct_path():
    graph = {"A": [("B", 4)], "B": []}

    assert shortest_path(graph, "A", "B") == (4, ["A", "B"])
    assert shortest_distances(graph, "A") == {"A": 0, "B": 4}


def test_multi_edge_shortest_path():
    graph = {
        "A": [("B", 2), ("C", 1)],
        "B": [("D", 5)],
        "C": [("B", 1), ("D", 8)],
        "D": [],
    }

    distance, path = shortest_path(graph, "A", "D")

    assert distance == 7
    assert path == ["A", "C", "B", "D"]
    assert sum(
        weight
        for start, end in zip(path, path[1:])
        for neighbor, weight in graph.get(start, [])
        if neighbor == end
    ) == distance


def test_unreachable_destination():
    graph = {"A": [("B", 2)], "B": [], "C": []}

    assert shortest_path(graph, "A", "C") == (None, [])


def test_negative_edge_weights():
    graph = {
        "A": [("B", 3), ("C", 5)],
        "B": [("C", -4)],
        "C": [],
    }

    assert shortest_path(graph, "A", "C") == (-1, ["A", "B", "C"])
    assert shortest_distances(graph, "A")["C"] == -1
