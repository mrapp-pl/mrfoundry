"""Tests of the solid that ``mrf import`` stores in ``cad/`` for a STEP model.

Projects are built in ``tmp_path`` from a generated STEP or STL model; no CAD files are
committed.
"""

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.ShapeBuild import ShapeBuild_ReShape
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.app import step_export
from mrfoundry.app.cli import build_registry, main
from mrfoundry.cad import (
    StepError,
    is_valid,
    make_box_with_cylinder,
    project_solids,
    read_cad_solid,
    read_step,
    volume_m3,
    write_step,
)
from mrfoundry.project import ArchiveTooLargeError, load_project
from mrfoundry.workflow import import_casting_model

REL_TOL = 1e-3
SOLID = make_box_with_cylinder()


def _step_model(tmp_path: Path) -> Path:
    model = tmp_path / "casting.step"
    write_step(SOLID, model)
    return model


def test_step_import_stores_the_solid_and_export_step_round_trips(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0
    assert "solid: cad/casting.step" in capsys.readouterr().out

    loaded = load_project(project)
    assert list(loaded.cad_files) == ["cad/casting.step"]
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.path in loaded.files  # the input/ model is kept
    assert [step.name for step in loaded.provenance.steps] == ["import"]

    output = tmp_path / "out.step"
    assert main(["export-step", str(project), str(output)]) == 0
    assert "validity check: passed" in capsys.readouterr().out
    assert math.isclose(volume_m3(read_step(output)), volume_m3(SOLID), rel_tol=REL_TOL)


def test_stl_import_stores_no_solid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    model = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=[0.12, 0.08, 0.04])
    vertices = (np.asarray(block.vertices) + np.array([0.06, 0.04, 0.02])) * 1000.0
    trimesh.Trimesh(vertices, block.faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"

    assert main(["import", str(model), "--unit", "mm", "-o", str(project)]) == 0

    assert "solid:" not in capsys.readouterr().out.replace(str(tmp_path), "")
    assert not load_project(project).cad_files
    assert main(["export-step", str(project), str(tmp_path / "out.step")]) == 1
    assert "no STEP solid" in capsys.readouterr().err


def test_force_import_replaces_the_project_and_its_solid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _step_model(tmp_path)
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    assert main(["import", str(model), "-o", str(project)]) == 1  # refused, no --force
    assert "already exists" in capsys.readouterr().err
    assert list(load_project(project).cad_files) == ["cad/casting.step"]

    assert main(["import", str(model), "-o", str(project), "--force"]) == 0

    assert "solid: cad/casting.step" in capsys.readouterr().out
    assert list(load_project(project).cad_files) == ["cad/casting.step"]


def test_step_import_survives_a_solid_that_cannot_be_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(loaded: object) -> object:
        raise StepError("boom")

    monkeypatch.setattr(step_export, "casting_model_to_cad", fail)
    project = tmp_path / "casting.mrcast"

    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0

    captured = capsys.readouterr()
    assert "warning: the project was created, but its solid could not be stored" in captured.err
    assert "boom" in captured.err
    assert "solid:" not in captured.out.replace(str(tmp_path), "")
    assert not load_project(project).cad_files


def _invalid_solid() -> TopoDS_Shape:
    """A box whose shell is missing one face: it fails ``BRepCheck_Analyzer``."""
    box = BRepPrimAPI_MakeBox(0.12, 0.08, 0.04).Shape()
    face = TopExp_Explorer(box, TopAbs_FACE).Current()
    reshape = ShapeBuild_ReShape()
    reshape.Remove(face)
    return reshape.Apply(box)


def test_step_import_of_a_solid_failing_the_validity_check_warns_and_export_step_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A STEP file whose solid fails BRepCheck after reading could not be generated: OCCT's
    # STEP reader heals the defects tried (moved vertex, removed or flipped face). So the
    # model file is valid and a real invalid shape is returned where the solid is read from
    # input/; the real write_step then raises InvalidShapeError.
    invalid = _invalid_solid()
    assert not is_valid(invalid)
    monkeypatch.setattr(
        project_solids, "shape_from_step_bytes", lambda content, **_options: invalid
    )
    # The shell of this solid is open, which the closed-solid check would refuse first.
    monkeypatch.setattr(project_solids, "is_closed_solid", lambda shape: True)
    project = tmp_path / "casting.mrcast"

    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0

    captured = capsys.readouterr()
    assert "warning: the project was created, but its solid could not be stored" in captured.err
    assert "invalid shape" in captured.err
    assert "solid:" not in captured.out.replace(str(tmp_path), "")
    assert not load_project(project).cad_files

    monkeypatch.undo()
    assert main(["export-step", str(project), str(tmp_path / "out.step")]) == 1
    err = capsys.readouterr().err
    assert "no STEP solid" in err
    assert "STL" not in err
    assert "warning" in err  # points to the warning of mrf import
    assert not (tmp_path / "out.step").exists()


@pytest.mark.parametrize("error", [ArchiveTooLargeError("archive too large"), OSError("disk full")])
def test_step_import_survives_a_project_that_cannot_be_saved_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(step_export, "save_project", fail)
    project = tmp_path / "casting.mrcast"

    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0

    captured = capsys.readouterr()
    assert "warning: the project was created, but its solid could not be stored" in captured.err
    assert str(error) in captured.err
    loaded = load_project(project)  # the first save is intact
    assert not loaded.cad_files
    assert loaded.project.casting_model is not None


# Unit handling: a box written by write_step (SI unit .MILLI.,.METRE.) is edited textually,
# replacing the length unit entity #346, as in packages/mrf-cad/tests/test_step_unit_naming.py.
BOX_M = (0.012, 0.008, 0.004)
_MM_UNIT = "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"
_INCH_UNIT = "#346 = ( CONVERSION_BASED_UNIT('INCH',#1002) LENGTH_UNIT() NAMED_UNIT(#1003) );"
_INCH_ENTITIES = """\
#1002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.0254),#1004);
#1003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
#1004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );
"""
# Without LENGTH_UNIT() the entity is no length unit: the file declares none.
_NO_LENGTH_UNIT = "#346 = ( NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"


def _step_with_unit(tmp_path: Path, unit_entity: str, extra: str = "") -> Path:
    """Write a box with :func:`write_step`, then swap its length unit entity ``#346``."""
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    assert _MM_UNIT in text
    text = text.replace(_MM_UNIT, unit_entity)
    assert "ENDSEC;\nEND-ISO" in text
    text = text.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO")
    path = tmp_path / "casting.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _extent_m(shape: TopoDS_Shape) -> tuple[float, float, float]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    low, high = box.CornerMin(), box.CornerMax()
    return (high.X() - low.X(), high.Y() - low.Y(), high.Z() - low.Z())


@pytest.mark.parametrize(
    ("unit_entity", "extra", "scale"),
    [
        pytest.param(_NO_LENGTH_UNIT, "", 1.0, id="undeclared-read-as-mm"),
        pytest.param(_INCH_UNIT, _INCH_ENTITIES, 25.4, id="inch"),
    ],
)
def test_stored_solid_has_the_extent_of_the_model_in_meters(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    unit_entity: str,
    extra: str,
    scale: float,
) -> None:
    # The file coordinates are (12, 8, 4); in inches the box is 25.4 times larger.
    model = _step_with_unit(tmp_path, unit_entity, extra)
    expected_m = tuple(size_m * scale for size_m in BOX_M)
    project = tmp_path / "casting.mrcast"

    assert main(["import", str(model), "-o", str(project)]) == 0
    assert "solid: cad/casting.step" in capsys.readouterr().out

    loaded = load_project(project)
    stored = read_cad_solid(loaded.files, "cad/casting.step")
    assert _extent_m(stored) == pytest.approx(expected_m, abs=1e-6)
    mesh_extent = import_casting_model(model, None, registry=build_registry()).mesh.extent_m
    assert _extent_m(stored) == pytest.approx(tuple(mesh_extent), abs=1e-6)
    assert math.isclose(volume_m3(stored), math.prod(expected_m), rel_tol=REL_TOL)


def _open_shell_step(tmp_path: Path) -> Path:
    """A STEP file of five faces of a box sewn into an open shell, valid for BRepCheck."""
    sewing = BRepBuilderAPI_Sewing(1.0e-6)
    faces = TopExp_Explorer(BRepPrimAPI_MakeBox(0.12, 0.08, 0.04).Shape(), TopAbs_FACE)
    faces.Next()  # leave the first face out
    while faces.More():
        sewing.Add(faces.Current())
        faces.Next()
    sewing.Perform()
    model = tmp_path / "shell.step"
    write_step(sewing.SewedShape(), model)
    # Premise: OCCT's reader does not repair the file into a solid.
    read_back = read_step(model)
    assert is_valid(read_back)
    assert read_back.ShapeType() == TopAbs_SHELL
    return model


def test_step_import_of_an_open_shell_stores_nothing_and_export_step_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "shell.mrcast"

    assert main(["import", str(_open_shell_step(tmp_path)), "-o", str(project)]) == 0

    captured = capsys.readouterr()
    assert "warning: the project was created, but its solid could not be stored" in captured.err
    assert "the STEP model is not a closed solid" in captured.err
    assert "solid:" not in captured.out.replace(str(tmp_path), "")
    assert not load_project(project).cad_files

    assert main(["export-step", str(project), str(tmp_path / "out.step")]) == 1
    err = capsys.readouterr().err
    assert "no STEP solid" in err
    assert "not a closed solid" in err
    assert not (tmp_path / "out.step").exists()
