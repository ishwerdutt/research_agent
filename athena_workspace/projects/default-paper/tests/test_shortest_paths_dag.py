from shortest_paths_dag import shortest_paths_dag


def test_example_graph_shortest_distances():
    graph = {
        "A": {"B": 3, "C": 6},
        "B": {"C": 3, "D": 5},
        "C": {"D": 2, "E": 1},
        "D": {"E": 2},
        "E": {},
    }

    assert shortest_paths_dag(graph, "A") == {
        "A": 0,
        "B": 3,
        "C": 6,
        "D": 8,
        "E": 7,
    }
