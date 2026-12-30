"""Error paths and edge cases of the CAD package.

OCCT failures that no real input provokes on demand (a failed boolean union, a mesher
that returns no triangulation, a writer that refuses a shape) are simulated by replacing
the OCP class used by the module under test. Everything else uses real shapes and files
generated in ``tmp_path``; no CAD files are committed.
"""

import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone, IFSelect_RetFail
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    StepError,
    StepLengthUnit,
    StepReader,
    TessellationError,
    casting_model_to_cad,
    make_box_with_cylinder,
    read_cad_solid,
    read_step_with_unit,
    tessellate,
    volume_m3,
    write_step,
)
from mrfoundry.cad import solids as solids_module
from mrfoundry.cad import step_io as step_io_module
from mrfoundry.cad import step_read as step_read_module
from mrfoundry.cad import step_reader as step_reader_module
from mrfoundry.cad import tessellation as tessellation_module
from mrfoundry.cad.step_read import StepFindings
from mrfoundry.geometry.model_readers import ModelImportError
from mrfoundry.geometry.surface_mesh import ImportWarningCode
from mrfoundry.project import CastingModelRef, Project, load_project, save_project

BOX_M = (0.12, 0.08, 0.04)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]
MM_UNIT = StepLengthUnit(name="mm", scale_to_m=1e-3, declared=True, consistent=True)


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BOX_M).Shape()


def _write_step_in_unit(shape: TopoDS_Shape, path: Path, occt_unit: str) -> Path:
    """Write ``shape`` (in meters) to a STEP file declaring the OCCT unit ``occt_unit``."""
    saved = Interface_Static.CVal_s("write.step.unit")
    try:
        Interface_Static.SetCVal_s("write.step.unit", occt_unit)
        writer = STEPControl_Writer()
        writer.Model().SetLocalLengthUnit(1000.0)  # the shape is in meters
        writer.Transfer(shape, STEPControl_AsIs)
        assert writer.Write(str(path)) == IFSelect_RetDone
    finally:
        Interface_Static.SetCVal_s("write.step.unit", saved)
    return path


# --- tessellation -----------------------------------------------------------------------


def test_tessellate_rejects_an_empty_shape() -> None:
    with pytest.raises(ValueError, match="empty shape"):
        tessellate(TopoDS_Shape(), 1e-3, 0.5)


def test_tessellate_rejects_a_shape_without_faces() -> None:
    edge = BRepBuilderAPI_MakeEdge(gp_Pnt(0.0, 0.0, 0.0), gp_Pnt(1.0, 0.0, 0.0)).Shape()
    with pytest.raises(TessellationError, match="no faces"):
        tessellate(edge, 1e-3, 0.5)


@pytest.mark.parametrize(
    ("linear", "angular"),
    [
        pytest.param(10**400, 0.5, id="huge-int-linear"),
        pytest.param(-(10**400), 0.5, id="huge-negative-int-linear"),
        pytest.param(1e-3, 10**400, id="huge-int-angular"),
    ],
)
def test_tessellate_rejects_an_int_deflection_beyond_the_float_range(
    linear: float, angular: float
) -> None:
    # ``math.isfinite`` raises ``OverflowError`` for such an ``int``.
    with pytest.raises(ValueError, match="must be positive and finite"):
        tessellate(make_box_with_cylinder(), linear, angular)


def test_tessellate_reports_a_failed_mesher(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingMesher:
        def __init__(self, *args: object) -> None:
            pass

        def IsDone(self) -> bool:
            return False

    monkeypatch.setattr(tessellation_module, "BRepMesh_IncrementalMesh", FailingMesher)
    with pytest.raises(TessellationError, match="meshing failed"):
        tessellate(_box(), 1e-3, 0.5)


def test_tessellate_reports_a_face_without_triangulation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tessellation_module,
        "BRep_Tool",
        SimpleNamespace(Triangulation_s=lambda *_: None, IsClosed_s=lambda *_: False),
    )
    with pytest.raises(TessellationError, match="no triangles for 6 of the 6 faces"):
        tessellate(_box(), 1e-3, 0.5)


# --- solids ------------------------------------------------------------------------------


def test_failed_boolean_union_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingFuse:
        def __init__(self, *args: object) -> None:
            pass

        def IsDone(self) -> bool:
            return False

    monkeypatch.setattr(solids_module, "BRepAlgoAPI_Fuse", FailingFuse)
    with pytest.raises(RuntimeError, match="boolean union failed"):
        make_box_with_cylinder()


# --- step_io -----------------------------------------------------------------------------


def test_writer_that_cannot_translate_a_shape_restores_its_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RefusingWriter(STEPControl_Writer):  # type: ignore[misc]
        # A real writer: creating one initializes the OCCT parameters write_step sets.
        def Transfer(self, *args: object) -> Any:
            return IFSelect_RetFail

    monkeypatch.setattr(step_io_module, "STEPControl_Writer", RefusingWriter)
    STEPControl_Writer()  # the OCCT parameters exist only once a writer was created
    schema_before = Interface_Static.CVal_s("write.step.schema")
    unit_before = Interface_Static.CVal_s("write.step.unit")

    with pytest.raises(StepError, match="cannot translate shape to STEP AP242"):
        write_step(_box(), tmp_path / "refused.step", "AP242")

    # Neither the target nor the temporary file remain, and the process-wide OCCT
    # parameters are back to their values.
    assert list(tmp_path.iterdir()) == []
    assert Interface_Static.CVal_s("write.step.schema") == schema_before
    assert Interface_Static.CVal_s("write.step.unit") == unit_before


def test_reader_that_returns_a_null_shape_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NullShapeReader:
        def ReadFile(self, _path: str) -> Any:
            return IFSelect_RetDone

        def ReadStream(self, _name: str, _stream: object) -> Any:
            return IFSelect_RetDone

        def SetSystemLengthUnit(self, _unit: float) -> None:
            pass

        def TransferRoots(self) -> int:
            return 1

        def NbShapes(self) -> int:
            return 1

        def OneShape(self) -> TopoDS_Shape:
            return TopoDS_Shape()

    path = tmp_path / "null.step"
    path.write_text("ISO-10303-21;\n", encoding="ascii")
    monkeypatch.setattr(step_read_module, "STEPControl_Reader", NullShapeReader)
    # The fake reader has no work session for the check of damaged files (#705).
    monkeypatch.setattr(step_read_module, "_reject_damaged_files", lambda _reader, _path: None)
    monkeypatch.setattr(step_read_module, "_declared_length_unit", lambda _reader: MM_UNIT)
    # The body of read_step_with_unit, in this process: the fakes do not reach the separate
    # reader process (#830).
    with pytest.raises(StepError, match="empty shape"):
        step_read_module._read_step_in_process(path, None)


# --- StepReader --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("relative", "angular"),
    [
        (0.0, 0.5),
        (-1e-3, 0.5),
        (math.nan, 0.5),
        (math.inf, 0.5),
        (1e-3, 0.0),
        (1e-3, -0.5),
        (1e-3, math.nan),
        (1e-3, math.inf),
        # An ``int`` beyond the ``float`` range must not raise ``OverflowError``.
        pytest.param(10**400, 0.5, id="huge-int-relative"),
        pytest.param(-(10**400), 0.5, id="huge-negative-int-relative"),
        pytest.param(1e-3, 10**400, id="huge-int-angular"),
    ],
)
def test_step_reader_rejects_bad_deflection_settings(relative: float, angular: float) -> None:
    with pytest.raises(ValueError, match="positive and finite"):
        StepReader(relative_linear_deflection=relative, angular_deflection_rad=angular)


@pytest.mark.parametrize(("relative", "angular"), [(True, 0.5), (1e-3, True), (False, 0.5)])
def test_step_reader_rejects_bool_deflection_settings(relative: float, angular: float) -> None:
    # ``bool`` is an ``int``, so ``True`` would otherwise pass as a deflection of 1.
    with pytest.raises(ValueError, match="not a bool"):
        StepReader(relative_linear_deflection=relative, angular_deflection_rad=angular)


def test_step_reader_warns_that_an_unknown_requested_unit_was_ignored(tmp_path: Path) -> None:
    path = _write_step_in_unit(_box(), tmp_path / "box.step", "MM")

    result = StepReader().read(path, "furlong")

    assert result.source_unit == "mm"
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.UNIT_IGNORED]
    assert "'furlong'" in result.warnings[0].message
    # The file wins: the size is the box size, not scaled by the requested unit.
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, rtol=1e-6)


def test_step_reader_reports_a_file_that_does_not_exist(tmp_path: Path) -> None:
    with pytest.raises(ModelImportError, match="STEP file not found"):
        StepReader().read(tmp_path / "missing.step", None)


@pytest.mark.parametrize("error", [TessellationError("boom"), ValueError("bad mesh")])
def test_step_reader_wraps_tessellation_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    path = _write_step_in_unit(_box(), tmp_path / "box.step", "MM")

    def failing(*_args: object) -> None:
        raise error

    monkeypatch.setattr(step_reader_module, "tessellate", failing)
    with pytest.raises(ModelImportError, match=r"cannot tessellate .*box\.step: "):
        StepReader().read(path, None)


def test_step_reader_rejects_a_shape_with_an_empty_bounding_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_step_in_unit(_box(), tmp_path / "box.step", "MM")
    monkeypatch.setattr(
        step_reader_module,
        "_read_step_with_findings",
        lambda _path, _unit: (TopoDS_Shape(), MM_UNIT, StepFindings()),
    )
    with pytest.raises(ModelImportError, match="empty bounding box"):
        StepReader().read(path, None)


# --- casting model unit handling in the project ------------------------------------------


@pytest.mark.parametrize("occt_unit", ["INCH", "CM", "M"])
def test_cad_export_uses_the_unit_of_the_step_file_not_the_one_in_the_project(
    tmp_path: Path, occt_unit: str
) -> None:
    # The project claims millimeters, the file declares another unit: the file wins, as in
    # the STEP import, so the stored solid keeps the true size.
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    step_path = _write_step_in_unit(_box(), tmp_path / f"box_{occt_unit}.stp", occt_unit)
    stamp = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
    project = Project(name="units", casting_model=model, created_at=stamp, modified_at=stamp)
    path = tmp_path / "units.mrcast"
    save_project(project, path, {model.path: step_path.read_bytes()})

    name, files = casting_model_to_cad(load_project(path))

    assert volume_m3(read_cad_solid(files, name)) == pytest.approx(BOX_VOLUME_M3, rel=1e-6)
    # The stored file is in millimeters, whatever unit the model file declared.
    stored = tmp_path / "stored.step"
    stored.write_bytes(files[name])
    assert read_step_with_unit(stored)[1].name == "mm"
