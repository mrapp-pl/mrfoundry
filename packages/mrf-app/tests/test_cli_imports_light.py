"""Importing the CLI does not load trimesh or SciPy; the commands that need them load them."""

from __future__ import annotations

import subprocess
import sys

_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli\n"
    "names = ('trimesh', 'scipy')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def test_importing_the_cli_does_not_load_trimesh_or_scipy() -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""
