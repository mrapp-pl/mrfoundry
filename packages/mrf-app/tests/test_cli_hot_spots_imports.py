"""``mrf`` loads VTK only for the commands that need it; ``hot-spots`` spaces like ``analyze``."""

from __future__ import annotations

import subprocess
import sys

from mrfoundry.app.cli_hot_spots import _spacing

_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli\n"
    "names = ('pyvista', 'vtk', 'vtkmodules')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def test_importing_the_cli_does_not_load_vtk() -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""


def test_the_modules_of_hot_spots_do_not_load_qt() -> None:
    probe = (
        "import sys\n"
        "import mrfoundry.app.cli_hot_spots\n"
        "import mrfoundry.app.feeding_zone_rows\n"  # imported when the command runs
        "import mrfoundry.app.position_text\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"


def test_cubic_spacing_is_one_number() -> None:
    assert _spacing((0.004, 0.004, 0.004)) == "4"


def test_non_cubic_spacing_uses_x_like_mrf_analyze() -> None:
    assert _spacing((0.004, 0.004, 0.0025)) == "4 x 4 x 2.5"
