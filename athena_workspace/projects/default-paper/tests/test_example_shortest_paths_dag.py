from pathlib import Path

from example_shortest_paths_dag import GRAPH, SOURCE, _draw_graph, main
from shortest_paths_dag import shortest_paths_dag


def test_shortest_distances_for_example_graph():
    assert shortest_paths_dag(GRAPH, SOURCE) == {
        "A": 0,
        "B": 3,
        "C": 6,
        "D": 8,
        "E": 7,
    }


def test_main_prints_distances_and_creates_png(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ATHENA_WORKSPACE", str(tmp_path))

    main()

    output = capsys.readouterr().out
    assert "Shortest distances from A:" in output
    assert "  A: 0" in output
    assert "  B: 3" in output
    assert "  C: 6" in output
    assert "  D: 8" in output
    assert "  E: 7" in output

    image = tmp_path / "outputs" / "plots" / "dag_shortest_paths.png"
    assert image.is_file()
    assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_draw_graph_creates_parent_directories(tmp_path):
    distances = shortest_paths_dag(GRAPH, SOURCE)
    image = tmp_path / "nested" / "dag.png"

    _draw_graph(distances, image)

    assert image.is_file()
    assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
