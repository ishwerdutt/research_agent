import subprocess
import sys


def test_non_ui_packages_never_import_pyside6() -> None:
    """Verify SDD Principle 1 in an isolated Python process independent of test collection."""
    code = (
        "import sys\n"
        "import athena.core\n"
        "import athena.core.events\n"
        "import athena.core.harness\n"
        "import athena.graph\n"
        "import athena.tools\n"
        "import athena.tools.workspace\n"
        "import athena.tools.execution\n"
        "import athena.tools.paper\n"
        "import athena.tools.kg\n"
        "import athena.tools.visualization\n"
        "import athena.sandbox\n"
        "import athena.research\n"
        "import athena.verification\n"
        "import athena.memory\n"
        "import athena.visualization\n"
        "import athena.desktop.services\n"
        "import athena.engine\n"
        "assert not any(m.startswith('PySide6') for m in sys.modules), "
        "'PySide6 imported by non-UI module!'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
