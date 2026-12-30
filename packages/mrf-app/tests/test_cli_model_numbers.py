"""``mrf import`` and ``mrf info`` print the size, area and volume of the Casting model panel.

The panel is asked for its text in English; its lines must be the lines of the command, but for
the typographic signs (multiplication sign, superscripts) and the wording of the notes about the
volume. The model files are generated in ``tmp_path`` (no CAD files are committed).
"""

import importlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PySide6.QtWidgets import QApplication

from mrfoundry.app import cli
from mrfoundry.app import touching_faces as touching_faces_module
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.workflow import import_casting_model

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
models = importlib.import_module("self_crossing_models")

_BOX_MM = (10.0, 20.0, 30.0)
_BODIES_NOTE = "surface area: not available (separate bodies touch or overlap)"
_NOT_CHECKED_NOTE = "surface area: not available (could not check whether separate bodies touch)"
_NO_VOLUME_NOTE = "volume: not available (see the warnings)"


def _box() -> trimesh.Trimesh:
    box = trimesh.creation.box(extents=_BOX_MM)
    assert isinstance(box, trimesh.Trimesh)
    return box


def _two_boxes(shift_mm: float, along_face_mm: float = 0.0) -> trimesh.Trimesh:
    second = _box()
    second.apply_translation((shift_mm, along_face_mm, along_face_mm))
    both = trimesh.util.concatenate([_box(), second])
    assert isinstance(both, trimesh.Trimesh)
    return both


def _turned(mesh: trimesh.Trimesh, count: int) -> trimesh.Trimesh:
    """``mesh`` with its first ``count`` triangles reversed; a box has 12."""
    faces = np.array(mesh.faces)
    faces[:count] = faces[:count, ::-1]
    return trimesh.Trimesh(mesh.vertices, faces, process=False)


def _open_box() -> trimesh.Trimesh:
    """The box without the two triangles of one 10 x 20 mm face."""
    box = _box()
    keep = np.asarray(box.face_normals)[:, 2] < 0.5
    return trimesh.Trimesh(box.vertices, box.faces[keep], process=False)


def _large_cylinder() -> trimesh.Trimesh:
    """Dimensions of more digits than are shown, and a volume above 9999 cm3."""
    cylinder = trimesh.creation.cylinder(radius=234.567, height=1234.567, sections=48)
    assert isinstance(cylinder, trimesh.Trimesh)
    return cylinder


def _printed(capsys: pytest.CaptureFixture[str], *args: str) -> list[str]:
    """The size, area and volume lines that ``mrf`` prints."""
    assert cli.main(list(args)) == cli.EXIT_OK
    starts = ("size: ", "surface area: ", "volume: ")
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith(starts)]


def _shown(model: Path) -> dict[str, str]:
    """The lines of the panel, by their name, with the signs that the command prints."""
    panel = ModelPanel()
    try:
        panel.set_result(import_casting_model(model, "mm", registry=build_reader_registry()))
        text = panel.info_text()
    finally:
        panel.deleteLater()
    for sign, ascii_sign in (("\N{MULTIPLICATION SIGN}", "x"), ("²", "2"), ("³", "3")):
        text = text.replace(sign, ascii_sign)
    lines = [line[0].lower() + line[1:] for line in text.splitlines()]
    return {line.partition(":")[0]: line for line in lines}


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        pytest.param(
            _box,
            ["size: 10 x 20 x 30 mm", "surface area: 22 cm2", "volume: 6 cm3"],
            id="sound",
        ),
        pytest.param(_large_cylinder, None, id="many digits"),
        pytest.param(
            lambda: _two_boxes(15.0),
            ["size: 25 x 20 x 30 mm", "surface area: 44 cm2", "volume: 12 cm3"],
            id="apart",
        ),
        pytest.param(
            lambda: _two_boxes(5.0),
            ["size: 15 x 20 x 30 mm", _BODIES_NOTE, "volume: not available (see the warnings)"],
            id="overlapping",
        ),
        pytest.param(
            lambda: _two_boxes(10.0),
            ["size: 20 x 20 x 30 mm", _BODIES_NOTE, "volume: 12 cm3"],
            id="touching",
        ),
        pytest.param(
            lambda: _turned(_two_boxes(5.0), 6),
            ["size: 15 x 20 x 30 mm", _NOT_CHECKED_NOTE, _NO_VOLUME_NOTE],
            id="overlapping, inconsistent orientation",
        ),
        pytest.param(
            # Off center: with wrong normals, boxes that share the edges of a face are not
            # watertight.
            lambda: _turned(_two_boxes(10.0, 5.0), 6),
            ["size: 20 x 25 x 35 mm", _NOT_CHECKED_NOTE, _NO_VOLUME_NOTE],
            id="touching, inconsistent orientation",
        ),
        pytest.param(
            lambda: _turned(_two_boxes(10.0, 5.0), 12),
            ["size: 20 x 25 x 35 mm", _NOT_CHECKED_NOTE, _NO_VOLUME_NOTE],
            id="touching, one inverted",
        ),
        pytest.param(
            lambda: _turned(_two_boxes(15.0), 6),
            ["size: 25 x 20 x 30 mm", "surface area: 44 cm2", _NO_VOLUME_NOTE],
            id="apart, inconsistent orientation",
        ),
        pytest.param(
            lambda: _turned(_two_boxes(15.0), 12),
            ["size: 25 x 20 x 30 mm", "surface area: 44 cm2", _NO_VOLUME_NOTE],
            id="apart, one inverted",
        ),
        pytest.param(
            lambda: _turned(_box(), 6),
            ["size: 10 x 20 x 30 mm", "surface area: 22 cm2", _NO_VOLUME_NOTE],
            id="one body, inconsistent orientation",
        ),
        pytest.param(
            lambda: _turned(_box(), 12),
            ["size: 10 x 20 x 30 mm", "surface area: 22 cm2", _NO_VOLUME_NOTE],
            id="one body, inverted",
        ),
        pytest.param(
            _open_box, ["size: 10 x 20 x 30 mm", "surface area: 20 cm2"], id="open surface"
        ),
    ],
)
def test_the_command_prints_the_numbers_of_the_window(
    qapp: QApplication,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    build: Callable[[], trimesh.Trimesh],
    expected: list[str] | None,
) -> None:
    model, project = tmp_path / "model.stl", tmp_path / "model.mrcast"
    build().export(model, file_type="stl")

    printed = _printed(capsys, "import", str(model), "--unit", "mm", "-o", str(project))

    assert _printed(capsys, "info", str(project)) == printed
    if expected is not None:
        assert printed == expected
    shown = _shown(model)
    assert printed[:2] == [shown["size"], shown["surface area"]]
    if len(printed) == 2:
        assert shown["volume"] == "volume: not available (the surface is not watertight)"
    elif "not available" in printed[2]:
        assert shown["volume"] == "volume: not available (see the import warnings)"
    else:
        assert printed[2] == shown["volume"]


def test_the_area_of_a_surface_that_runs_through_itself_is_withheld(
    qapp: QApplication, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = tmp_path / "model.stl"
    models.square_bar(models.LOOP_MM).export(model, file_type="stl")
    printed = _printed(
        capsys, "import", str(model), "--unit", "mm", "-o", str(tmp_path / "model.mrcast")
    )
    assert printed[1:] == [
        "surface area: not available (the surface runs through itself)",
        "volume: not available (see the warnings)",
    ]
    assert printed[1] == _shown(model)["surface area"]


def test_the_area_is_withheld_when_the_check_for_touching_bodies_stopped(
    qapp: QApplication,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(touching_faces_module, "_BASE_WORK_LIMIT", 0)
    monkeypatch.setattr(touching_faces_module, "_WORK_PER_TRIANGLE", 0)
    model = tmp_path / "model.stl"
    _two_boxes(10.0).export(model, file_type="stl")
    printed = _printed(
        capsys, "import", str(model), "--unit", "mm", "-o", str(tmp_path / "model.mrcast")
    )
    assert printed[1] == (
        "surface area: not available (could not check whether separate bodies touch)"
    )
    assert printed[1] == _shown(model)["surface area"]


def test_a_side_that_is_a_rounding_residue_is_zero_as_in_the_window(
    qapp: QApplication, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corners_mm = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 20.0, 1e-11), (0.0, 20.0, 0.0)]
    sheet = trimesh.Trimesh(corners_mm, [(0, 1, 2), (0, 2, 3)], process=False)
    model = tmp_path / "model.stl"
    sheet.export(model, file_type="stl")
    printed = _printed(
        capsys, "import", str(model), "--unit", "mm", "-o", str(tmp_path / "model.mrcast")
    )
    assert printed == ["size: 10 x 20 x 0 mm", "surface area: 2 cm2"]
    assert printed[0] == _shown(model)["size"]


def test_the_import_command_does_not_load_qt(tmp_path: Path) -> None:
    model = tmp_path / "model.stl"
    _box().export(model, file_type="stl")
    code = (
        "import sys\n"
        "from mrfoundry.app import cli\n"
        "assert cli.main(sys.argv[1:]) == 0\n"
        "names = ('PySide6', 'shiboken6', 'pyvista', 'vtkmodules')\n"
        "print('loaded:', [name for name in names if name in sys.modules])\n"
    )
    command = ["import", str(model), "--unit", "mm", "-o", str(tmp_path / "model.mrcast")]
    run = subprocess.run(
        [sys.executable, "-c", code, *command],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert run.stdout.splitlines()[-1] == "loaded: []"
