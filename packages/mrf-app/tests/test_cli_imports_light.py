"""Importing the CLI or the field panel does not load trimesh or SciPy.

The commands and actions that need them load them on first use.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

_PROBE = (
    "import importlib, sys\n"
    "importlib.import_module(sys.argv[1])\n"
    "names = ('trimesh', 'scipy')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


@pytest.mark.parametrize("module", ["mrfoundry.app.cli", "mrfoundry.app.field_panel"])
def test_importing_the_module_does_not_load_trimesh_or_scipy(module: str) -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE, module],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert run.stdout.strip() == ""
