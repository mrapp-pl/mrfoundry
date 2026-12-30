"""The touching-face test imports neither Qt nor PyVista, and the job modules no widgets.

``background_jobs`` runs its jobs in a ``QThread``, so it loads ``PySide6.QtCore``.
"""

import subprocess
import sys

import pytest

_PROBE = (
    "import importlib, sys\nimportlib.import_module(sys.argv[1])\nprint('\\n'.join(sys.modules))\n"
)


def _loaded_by(module: str) -> set[str]:
    """The modules a new interpreter holds after it imported ``module``."""
    run = subprocess.run(
        [sys.executable, "-c", _PROBE, module],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    loaded = set(run.stdout.split())
    assert module in loaded
    return loaded


def test_the_touching_face_test_loads_neither_qt_nor_pyvista() -> None:
    packages = {name.partition(".")[0] for name in _loaded_by("mrfoundry.app.touching_faces")}
    assert packages.isdisjoint({"PySide6", "shiboken6", "pyvista", "pyvistaqt", "vtkmodules"})


@pytest.mark.parametrize("module", ["background_jobs", "feeding_zone_job"])
def test_a_job_module_does_not_load_the_model_panel(module: str) -> None:
    loaded = _loaded_by(f"mrfoundry.app.{module}")
    assert "mrfoundry.app.model_panel" not in loaded
    assert "PySide6.QtWidgets" not in loaded
    # Its error is one of those that ``JobWorker`` knows by name.
    assert "mrfoundry.app.toml_table" not in loaded


def test_the_background_jobs_do_not_load_pyvista() -> None:
    packages = {name.partition(".")[0] for name in _loaded_by("mrfoundry.app.background_jobs")}
    assert packages.isdisjoint({"pyvista", "pyvistaqt", "vtkmodules"})
