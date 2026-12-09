from pathlib import Path

from example_shortest_paths_dag import main


def test_main_reports_expected_distances_and_saves_visualization(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ATHENA_WORKSPACE", str(tmp_path))

    distances = main()

    output = capsys.readouterr().out
    assert "Topological processing and distance updates:" in output
    assert "Final shortest distances from A:" in output
    assert "A: 0" in output
    assert "B: 3" in output
    assert "C: 6" in output
    assert "D: 8" in output
    assert "E: 7" in output
    assert "Graph visualization saved to:" in output
    assert distances == {"A": 0, "B": 3, "C": 6, "D": 8, "E": 7}

    image_path = Path(tmp_path) / "outputs" / "plots" / "dag_shortest_paths.png"
    assert image_path.is_file()
    assert image_path.stat().st_size > 0
