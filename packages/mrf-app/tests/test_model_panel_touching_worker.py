"""The touching-face test of the model panel runs in the import jobs, not on the GUI thread.

``check_touching_faces`` takes seconds for a million triangles (#1867). The tests drive the main
window with small models and record the thread of every call, so they need no clock. The model
files are generated in ``tmp_path`` (no CAD files are committed).
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from mrfoundry.app import touching_faces as touching_faces_module
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.geometry import SurfaceMesh

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (10.0, 20.0, 30.0)
_WITHHELD = "Surface area: not available (separate bodies touch or overlap)"
_AREAS = {"one body": "Surface area: 22 cm²", "touching bodies": _WITHHELD}


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    yield created
    dispose_window(qapp, created)


@pytest.fixture
def on_gui_thread(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """One entry per call of ``check_touching_faces``: whether it ran on the GUI thread."""
    calls: list[bool] = []
    original = touching_faces_module.check_touching_faces

    def recorded(mesh: SurfaceMesh) -> touching_faces_module.TouchingFaces:
        calls.append(threading.current_thread() is threading.main_thread())
        return original(mesh)

    monkeypatch.setattr(touching_faces_module, "check_touching_faces", recorded)
    return calls


def _model(path: Path, case: str) -> Path:
    """A 10 x 20 x 30 mm box, or two of them side by side that share a face."""
    parts = [trimesh.creation.box(extents=_BOX_MM)]
    if case == "touching bodies":
        parts.append(trimesh.creation.box(extents=_BOX_MM))
        parts[1].apply_translation((_BOX_MM[0], 0.0, 0.0))
    joined = trimesh.util.concatenate(parts)
    assert isinstance(joined, trimesh.Trimesh)
    joined.export(path, file_type="stl")
    return path


def _finish_job(window: MainWindow) -> None:
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


@pytest.mark.parametrize("case", list(_AREAS))
def test_load_model_tests_for_touching_faces_on_the_worker(
    window: MainWindow, on_gui_thread: list[bool], tmp_path: Path, case: str
) -> None:
    assert window.load_model(_model(tmp_path / "part.stl", case), "mm")
    _finish_job(window)
    assert _AREAS[case] in window.model_panel.info_text()
    window.set_language("pl")  # writes the texts again; the answer is still only read
    window.set_language("en")
    assert on_gui_thread == [False]


@pytest.mark.parametrize("case", list(_AREAS))
def test_create_and_open_project_test_for_touching_faces_on_the_worker(
    window: MainWindow, on_gui_thread: list[bool], tmp_path: Path, case: str
) -> None:
    project = tmp_path / "part.mrcast"
    assert window.create_project(_model(tmp_path / "part.stl", case), "mm", project)
    _finish_job(window)
    assert window.project_path == project
    assert _AREAS[case] in window.model_panel.info_text()
    assert on_gui_thread == [False]

    assert window.open_project(project)
    _finish_job(window)
    assert _AREAS[case] in window.model_panel.info_text()
    assert on_gui_thread == [False, False]
