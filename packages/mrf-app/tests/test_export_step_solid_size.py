"""STEP export refuses a stored solid that is not as large as the STEP model today (#2906).

Before #352 a STEP file whose unit context has no uncertainty was read 1000 times too small, and
the solid stored under ``cad/`` had that size. The projects here are built in ``tmp_path`` from
generated STEP files, with the solid that version would have stored; no CAD files are committed.
"""

import dataclasses
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert, BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shell

from mrfoundry.app import step_export
from mrfoundry.app.cli import main
from mrfoundry.cad import (
    ShapeSignature,
    StepError,
    add_cad_solid,
    area_m2,
    read_step,
    volume_m3,
    write_step,
)
from mrfoundry.project import load_project, save_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

BOX_M = (0.1016, 0.2032, 0.3048)
OLD_SCALE = 0.001
"""Size of the solid an old version stored, as a fraction of the right size."""
INCH_BOX_SCALE = 25.4
"""The box in inches has the coordinates of the box in millimeters, so it is this much larger."""
SIZE_RTOL = 1e-6

_WRONG_SIZE = "does not have the size of the STEP model it was made from"
_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_WINDOW_TEXT = (
    "The solid stored in the project does not have the size of its STEP model. An earlier version "
    "of mrFOUNDRY may have stored it in the wrong size, or another program may have changed the "
    "project file. Create a new project from the STEP file, check the size of the model there and "
    "export the solid again. See the details."
)


def _scaled(shape: Any, factor: float) -> Any:
    transformation = gp_Trsf()
    transformation.SetScale(gp_Pnt(0.0, 0.0, 0.0), factor)
    return BRepBuilderAPI_Transform(shape, transformation, True).Shape()


def _turned_cylinder() -> Any:
    transformation = gp_Trsf()
    transformation.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 2.0, 3.0)), 0.7)
    cylinder = BRepPrimAPI_MakeCylinder(0.03, 0.11).Shape()
    return BRepBuilderAPI_Transform(cylinder, transformation, True).Shape()


def _import(model: Path) -> Path:
    project = model.with_suffix(".mrcast")
    assert main(["import", str(model), "-o", str(project)]) == 0
    return project


def _store_solid(project: Path, solid: Any) -> None:
    """Replace the solid made from the model, as if an old version had stored ``solid``."""
    loaded = load_project(project)
    (name,) = loaded.cad_files
    files = {path: content for path, content in loaded.files.items() if path != name}
    save_project(
        loaded.project, project, add_cad_solid(files, name, solid), provenance=loaded.provenance
    )


def _model_without_uncertainty(tmp_path: Path, *, inches: bool = False) -> Path:
    """The box as a STEP file that a version before #352 read 1000 times too small."""
    model = tmp_path / "casting.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), model)
    text = model.read_text(encoding="latin-1")
    text, count = re.subn(r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)", "", text)
    assert count == 1, "write_step changed the layout this test edits"
    if inches:
        text, count = re.subn(
            r"= \( LENGTH_UNIT\(\) NAMED_UNIT\(\*\) SI_UNIT\(\.MILLI\.,\.METRE\.\) \);",
            "= ( CONVERSION_BASED_UNIT('INCH',#9002) LENGTH_UNIT() NAMED_UNIT(#9003) );",
            text,
        )
        assert count, "write_step changed the layout this test edits"
        end = "ENDSEC;\nEND-ISO"
        assert text.count(end) == 1
        text = text.replace(
            end,
            "#9002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#9004);\n"
            "#9003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
            f"#9004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n{end}",
        )
    model.write_text(text, encoding="latin-1", newline="")
    return model


def _old_project(tmp_path: Path, *, inches: bool = False) -> Path:
    """A project as a version before #352 stored it, with a solid 1000 times too small.

    That version stored millimeters as the unit of the model in inches too.
    """
    project = _import(_model_without_uncertainty(tmp_path, inches=inches))
    scale = OLD_SCALE * (INCH_BOX_SCALE if inches else 1.0)
    _store_solid(project, _scaled(BRepPrimAPI_MakeBox(*BOX_M).Shape(), scale))
    if inches:
        loaded = load_project(project)
        reference = loaded.project.casting_model
        assert reference is not None
        assert reference.original_units == "in"
        old = reference.model_copy(update={"original_units": "mm", "scale_to_m": 0.001})
        save_project(
            loaded.project.model_copy(update={"casting_model": old}),
            project,
            loaded.files,
            provenance=loaded.provenance,
        )
    return project


@pytest.mark.parametrize("inches", [False, True], ids=["mm", "inch"])
@pytest.mark.parametrize("force", [False, True], ids=["new", "force"])
def test_a_solid_stored_1000_times_too_small_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], inches: bool, force: bool
) -> None:
    project = _old_project(tmp_path, inches=inches)
    before = project.read_bytes()
    output = tmp_path / "out.step"
    if force:
        output.write_bytes(b"keep me")
    capsys.readouterr()

    arguments = ["export-step", str(project), "-o", str(output)]
    assert main([*arguments, *(["--force"] if force else [])]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    number = r"([\d.]+)"
    # The volumes that version 980798d5 stored for the same two files.
    stored = r"0\.103117773" if inches else r"0\.00000629263258"
    match = re.fullmatch(
        r"error: the solid 'cad/casting\.step' does not have the size of the STEP model it was "
        rf"made from: volume {stored} cm3 and area {number} cm2, but the model as "
        rf"read today has {number} cm3 and {number} cm2; an earlier version may have stored the "
        r"solid in the wrong size; nothing was written; create a new project from the STEP file\n",
        captured.err,
    )
    assert match, captured.err
    x_m, y_m, z_m = BOX_M
    model_scale = INCH_BOX_SCALE if inches else 1.0
    stored_scale = model_scale * OLD_SCALE
    volume_cm3 = x_m * y_m * z_m * 1e6
    area_cm2 = 2.0 * (x_m * y_m + y_m * z_m + z_m * x_m) * 1e4
    assert [float(text) for text in match.groups()] == pytest.approx(
        [area_cm2 * stored_scale**2, volume_cm3 * model_scale**3, area_cm2 * model_scale**2],
        rel=SIZE_RTOL,
    )
    assert project.read_bytes() == before
    if force:
        assert output.read_bytes() == b"keep me"
    else:
        assert not output.exists()


def test_a_new_analysis_does_not_make_the_solid_exportable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _old_project(tmp_path)
    assert main(["analyze", str(project)]) == 0

    assert main(["export-step", str(project), "-o", str(tmp_path / "out.step")]) == 1
    assert _WRONG_SIZE in capsys.readouterr().err


def test_a_new_project_from_the_same_step_file_is_exported(tmp_path: Path) -> None:
    """What the message says to do."""
    project = _import(_model_without_uncertainty(tmp_path))
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), "-o", str(output)]) == 0

    expected_m3 = BOX_M[0] * BOX_M[1] * BOX_M[2]
    assert volume_m3(read_step(output)) == pytest.approx(expected_m3, rel=SIZE_RTOL)


def test_the_size_is_reported_before_the_validity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tiny solid may be invalid for its size alone; "repair the model" would be wrong advice."""
    project = _old_project(tmp_path)
    monkeypatch.setattr(step_export, "is_valid", lambda _shape: False)

    with pytest.raises(step_export.StoredSolidSizeError) as caught:
        step_export.export_project_solid(project, tmp_path / "out.step")
    assert isinstance(caught.value, StepError)


CURVED: dict[str, Callable[[], Any]] = {
    "ball": lambda: BRepPrimAPI_MakeSphere(0.05).Shape(),
    "turned-cylinder": _turned_cylinder,
    "torus": lambda: BRepPrimAPI_MakeTorus(0.06, 0.013).Shape(),
    "nurbs-ball": lambda: BRepBuilderAPI_NurbsConvert(BRepPrimAPI_MakeSphere(0.05).Shape()).Shape(),
}


@pytest.mark.parametrize("make", CURVED.values(), ids=CURVED.keys())
def test_a_curved_solid_of_the_right_size_is_exported(
    tmp_path: Path, make: Callable[[], Any]
) -> None:
    """The size is that of the exact solids: a surface mesh would differ by its tolerance."""
    model = tmp_path / "curved.step"
    write_step(make(), model)
    project = _import(model)
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), "-o", str(output)]) == 0

    assert volume_m3(read_step(output)) == pytest.approx(volume_m3(make()), rel=SIZE_RTOL)


@pytest.mark.parametrize("factor", [0.999, 1.001])
def test_a_solid_of_a_slightly_different_size_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], factor: float
) -> None:
    model = tmp_path / "ball.step"
    write_step(BRepPrimAPI_MakeSphere(0.05).Shape(), model)
    project = _import(model)
    _store_solid(project, BRepPrimAPI_MakeSphere(0.05 * factor).Shape())

    assert main(["export-step", str(project), "-o", str(tmp_path / "out.step")]) == 1
    assert _WRONG_SIZE in capsys.readouterr().err


_MODEL = ShapeSignature(
    volume_m3=0.002, area_m2=0.1, solids=1, shells=1, faces=6, edges=12, vertices=8
)


@pytest.mark.parametrize("field", ["volume_m3", "area_m2"])
@pytest.mark.parametrize(("deviation", "refused"), [(0.0, False), (5e-7, False), (2e-6, True)])
def test_volume_and_area_are_each_compared_within_the_read_back_tolerance(
    field: str, deviation: float, refused: bool
) -> None:
    changed = {field: getattr(_MODEL, field) * (1.0 + deviation)}
    stored = dataclasses.replace(_MODEL, **changed)

    if refused:
        with pytest.raises(step_export.StoredSolidSizeError, match=_WRONG_SIZE):
            step_export._require_model_size("cad/part.step", stored, _MODEL)
    else:
        step_export._require_model_size("cad/part.step", stored, _MODEL)


def test_the_volume_of_a_model_without_a_solid_is_not_compared() -> None:
    """It is rounding noise for a flat shell; these two volumes were seen for one shell."""
    model = dataclasses.replace(_MODEL, solids=0, volume_m3=-9.8151e-19)
    stored = dataclasses.replace(model, volume_m3=-9.8162e-19)

    step_export._require_model_size("cad/part.step", stored, model)
    with pytest.raises(step_export.StoredSolidSizeError, match=_WRONG_SIZE):
        step_export._require_model_size(
            "cad/part.step", dataclasses.replace(stored, area_m2=1e-7), model
        )


def _open_shell(scale: float) -> Any:
    """One turned flat face in a shell: OCCT gives it a volume of rounding noise, not of zero."""
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 2.0, 3.0)), 0.7)
    box = BRepPrimAPI_MakeBox(gp_Pnt(0.01, 0.02, 0.03), 0.06, 0.04, 0.02).Shape()
    turned = BRepBuilderAPI_Transform(_scaled(box, scale), turn, True).Shape()
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    builder.Add(shell, TopExp_Explorer(turned, TopAbs_FACE).Current())
    return shell


@pytest.mark.parametrize(("scale", "code"), [(1.0, 0), (OLD_SCALE, 1)], ids=["same", "small"])
def test_an_open_shell_is_compared_by_its_area(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scale: float, code: int
) -> None:
    """``mrf import`` stores no open shell today, but a project can hold one."""
    model = tmp_path / "shell.step"
    write_step(_open_shell(1.0), model)
    project = _import(model)
    loaded = load_project(project)
    assert not loaded.cad_files
    files = add_cad_solid(loaded.files, "cad/shell.step", _open_shell(scale))
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), "-o", str(output)]) == code

    assert output.exists() == (code == 0)
    assert (_WRONG_SIZE in capsys.readouterr().err) == (code == 1)
    if code == 0:
        assert area_m2(read_step(output)) == pytest.approx(area_m2(_open_shell(1.0)), rel=SIZE_RTOL)


def test_a_solid_with_another_name_is_not_compared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _old_project(tmp_path)
    loaded = load_project(project)
    riser = BRepPrimAPI_MakeCylinder(0.02, 0.05).Shape()
    files = add_cad_solid(loaded.files, "cad/riser.step", riser)
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    arguments = ["export-step", str(project), "-o", str(tmp_path / "out.step"), "--solid"]

    assert main([*arguments, "casting.step"]) == 1
    assert _WRONG_SIZE in capsys.readouterr().err
    assert main([*arguments, "riser.step"]) == 0


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    _finish_job(created, qapp)
    created.set_language("en")
    dispose_window(qapp, created)


def _finish_job(window: "MainWindow", qapp: "QApplication") -> None:
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    qapp.processEvents()


@pytest.mark.gui
def test_the_window_refuses_the_solid_and_says_what_to_do(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    assert window.open_project(_old_project(tmp_path))
    _finish_job(window, qapp)
    assert shown == []
    output = tmp_path / "out.step"

    for language in ("en", "pl"):
        window.set_language(language)
        assert window.export_step(output)
        _finish_job(window, qapp)

    (title, english, details), (_, polish, polish_details) = shown
    assert title == "Cannot export STEP"
    assert english == f"The STEP file out.step could not be written:\n{_WINDOW_TEXT}"
    assert "Utwórz nowy projekt z pliku STEP" in polish
    assert details.startswith("StoredSolidSizeError: the solid 'cad/casting.step' does not have")
    assert polish_details == details
    assert not output.exists()
