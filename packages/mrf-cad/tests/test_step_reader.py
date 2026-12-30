"""Tests for tessellation and the STEP reader of the surface mesh registry.

All STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

from pathlib import Path

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeVertex
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import (
    StepReader,
    TessellationError,
    make_box_with_cylinder,
    read_step_with_unit,
    register_step_reader,
    tessellate,
    volume_m3,
    write_step,
)
from mrfoundry.cad import step_reader as step_reader_module
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReader,
)
from mrfoundry.geometry.surface_mesh import ImportWarningCode
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

BOX_M = (0.12, 0.08, 0.04)
# OCCT writes coordinates with limited precision and pads bounding boxes slightly.
SIZE_RTOL = 1e-6

# OCCT names of the units for ``write.step.unit`` and the matching mrFOUNDRY unit.
OCCT_UNITS = {"mm": "MM", "cm": "CM", "m": "M", "in": "INCH"}


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BOX_M).Shape()


def _write_step_in(shape: TopoDS_Shape, path: Path, occt_unit: str) -> Path:
    """Write ``shape`` (in meters) to a STEP file declaring ``occt_unit``."""
    saved = Interface_Static.CVal_s("write.step.unit")
    try:
        Interface_Static.SetCVal_s("write.step.unit", occt_unit)
        writer = STEPControl_Writer()
        writer.Model().SetLocalLengthUnit(1000.0)  # the shape is in meters
        writer.Transfer(shape, STEPControl_AsIs)
        writer.Write(str(path))
    finally:
        Interface_Static.SetCVal_s("write.step.unit", saved)
    return path


def test_tessellate_box_returns_its_corners_in_meters() -> None:
    triangles = tessellate(_box(), 1e-4, 0.5)
    assert triangles.faces.shape == (12, 3)
    np.testing.assert_allclose(triangles.vertices_m.min(axis=0), 0.0, atol=1e-12)
    np.testing.assert_allclose(triangles.vertices_m.max(axis=0), BOX_M, rtol=1e-12)


@pytest.mark.parametrize(
    ("linear_m", "angular_rad"), [(0.0, 0.5), (1e-4, -1.0), (float("nan"), 0.5)]
)
def test_tessellate_rejects_bad_deflections(linear_m: float, angular_rad: float) -> None:
    with pytest.raises(ValueError, match="positive and finite"):
        tessellate(_box(), linear_m, angular_rad)


@pytest.mark.parametrize(("linear_m", "angular_rad"), [(True, 0.5), (1e-4, True), (False, 0.5)])
def test_tessellate_rejects_bool_deflections(linear_m: float, angular_rad: float) -> None:
    # ``bool`` is an ``int``, so ``True`` would otherwise pass as a deflection of 1.
    with pytest.raises(ValueError, match="not a bool"):
        tessellate(_box(), linear_m, angular_rad)


@pytest.mark.parametrize("unit", list(OCCT_UNITS))
def test_read_step_with_unit_reports_the_declared_unit(tmp_path: Path, unit: str) -> None:
    path = _write_step_in(_box(), tmp_path / f"box_{unit}.step", OCCT_UNITS[unit])
    _, declared = read_step_with_unit(path)
    assert declared.name == unit
    assert declared.declared
    assert declared.consistent


@pytest.mark.parametrize("unit", list(OCCT_UNITS))
def test_step_reader_imports_correct_si_size(tmp_path: Path, unit: str) -> None:
    path = _write_step_in(_box(), tmp_path / f"box_{unit}.stp", OCCT_UNITS[unit])

    result = StepReader().read(path, None)

    assert result.reader == "step"
    assert result.source_unit == unit
    assert result.warnings == ()
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, rtol=SIZE_RTOL)
    assert result.mesh.is_watertight
    assert result.mesh.volume_m3 == pytest.approx(float(np.prod(BOX_M)), rel=SIZE_RTOL)


def test_curved_solid_tessellates_watertight_and_close_to_exact_volume(tmp_path: Path) -> None:
    shape = make_box_with_cylinder()
    path = tmp_path / "casting.step"
    write_step(shape, path)

    result = StepReader().read(path, "mm")

    assert result.source_unit == "mm"
    assert result.warnings == ()
    assert result.mesh.is_watertight
    # Chords cut off a little of each curved face; 0.1 % deflection keeps it small.
    assert result.mesh.volume_m3 == pytest.approx(volume_m3(shape), rel=1e-2)
    assert result.parameters["linear_deflection_m"] == pytest.approx(
        1e-3 * result.mesh.diagonal_m, rel=1e-3
    )


def test_requested_unit_differing_from_the_file_is_ignored_with_warning(tmp_path: Path) -> None:
    path = _write_step_in(_box(), tmp_path / "box.step", "MM")
    result = StepReader().read(path, "in")
    assert result.source_unit == "mm"
    assert {warning.code for warning in result.warnings} == {ImportWarningCode.UNIT_IGNORED}
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, rtol=SIZE_RTOL)


def test_registry_with_step_reader(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader()])
    register_step_reader(registry)
    assert {".stl", ".step", ".stp"} <= registry.suffixes
    assert isinstance(registry.reader_for("PART.STEP"), StepReader)
    assert isinstance(StepReader(), SurfaceMeshReader)
    with pytest.raises(ValueError, match="already have a reader"):
        register_step_reader(registry)


def test_step_reader_is_not_published_as_an_entry_point() -> None:
    from importlib import metadata

    # ADR 0008: readers are registered by the composition root, never discovered.
    assert not metadata.entry_points(group="mrfoundry.geometry.readers")


def test_garbage_step_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.step"
    path.write_text("not a step file\n", encoding="ascii")
    with pytest.raises(ModelImportError):
        StepReader().read(path, None)


def test_workflow_imports_step_and_stores_it_in_a_project(tmp_path: Path) -> None:
    model = _write_step_in(_box(), tmp_path / "box.step", "CM")
    registry = ReaderRegistry([StlReader(), StepReader()])

    result = import_casting_model(model, registry=registry)
    create_project_from_import(result, tmp_path / "box.mrcast")
    loaded = load_project(tmp_path / "box.mrcast")
    again = import_casting_model_from_project(loaded, registry)

    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == "cm"
    assert loaded.project.casting_model.scale_to_m == pytest.approx(0.01)
    np.testing.assert_allclose(again.mesh.extent_m, BOX_M, rtol=SIZE_RTOL)
    np.testing.assert_array_equal(again.mesh.vertices_m, result.mesh.vertices_m)
    assert result.mesh.source_unit == "cm"
    assert result.mesh.provenance == result.provenance


# --- Models below about 0.1 mm (#242, finding 4) -------------------------------------------


def test_tessellate_wraps_an_occt_exception() -> None:
    # OCCT rejects a deflection below its tolerance with Standard_NumericError.
    with pytest.raises(TessellationError, match="Standard_NumericError"):
        tessellate(_box(), 1e-9, 0.5)


@pytest.mark.parametrize(
    "edge_m",
    [
        # A 50 mm cube drawn in meters (0.05) in a file that declares millimeters.
        5e-5,
        1e-5,
    ],
)
def test_step_reader_reports_a_model_below_0_1_mm_as_implausible(
    tmp_path: Path, edge_m: float
) -> None:
    path = _write_step_in(
        BRepPrimAPI_MakeBox(edge_m, edge_m, edge_m).Shape(), tmp_path / "tiny.step", "MM"
    )
    result = StepReader().read(path, None)
    assert result.source_unit == "mm"
    assert ImportWarningCode.IMPLAUSIBLE_SIZE in {w.code for w in result.warnings}
    np.testing.assert_allclose(result.mesh.extent_m, [edge_m] * 3, rtol=SIZE_RTOL)
    assert result.mesh.is_watertight
    # The relative tolerance would be below OCCT's smallest one, which is used instead.
    linear_deflection_m = result.parameters["linear_deflection_m"]
    assert isinstance(linear_deflection_m, float)
    assert linear_deflection_m > 1e-3 * result.mesh.diagonal_m


def test_step_reader_rejects_a_vertex_only_file_with_model_import_error(tmp_path: Path) -> None:
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(0.01, 0.02, 0.03)).Shape()
    path = _write_step_in(vertex, tmp_path / "vertex.step", "MM")
    with pytest.raises(ModelImportError, match="cannot tessellate") as caught:
        StepReader().read(path, None)
    # The message points at the size, since a unit mix-up is the likely cause.
    assert str(caught.value).endswith(
        " mm when read in 'mm', outside the plausible range 1 mm to 10000 mm; check the length "
        "unit of the file)"
    )


def test_step_reader_rejects_geometry_collapsed_below_the_occt_tolerance(
    tmp_path: Path,
) -> None:
    # A 1 x 2 x 3 m box in a millimeter file with every coordinate scaled from E+03 to E-12:
    # a valid file whose model (1e-15 m to 3e-15 m) collapses below the OCCT tolerance, so
    # OCCT gives an open bounding box with corners at its "infinite" value (#1200).
    source = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape(), source)
    text = source.read_text(encoding="ascii")
    assert "E+03" in text
    path = tmp_path / "collapsed.step"
    path.write_text(text.replace("E+03", "E-12"), encoding="ascii")
    with pytest.raises(ModelImportError, match="is degenerate") as caught:
        StepReader().read(path, None)
    message = str(caught.value)
    assert "collapsed below the OCCT tolerance or unbounded" in message
    assert "check the length unit of the file and the model in CAD" in message
    # No size is given: the box corners are not the model's size.
    assert "diagonal" not in message
    assert "e+100" not in message


def test_step_reader_measures_only_the_faces_so_an_infinite_line_does_not_open_the_box(
    tmp_path: Path,
) -> None:
    # An infinite construction line next to a solid opens the bounding box of the whole
    # shape, but only the faces are tessellated, so the solid keeps its real size.
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, _box())
    builder.Add(compound, BRepBuilderAPI_MakeEdge(gp_Lin(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0))).Edge())
    path = tmp_path / "box_and_line.step"
    write_step(compound, path)
    result = StepReader().read(path, None)
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, rtol=SIZE_RTOL)
    assert result.mesh.is_watertight


class _HugeBox(Bnd_Box):  # type: ignore[misc]  # OCP has no type stubs
    """A closed bounding box whose corners are so far apart that the diagonal overflows."""

    def CornerMin(self) -> gp_Pnt:
        return gp_Pnt(-1.5e308, -1.5e308, -1.5e308)

    def CornerMax(self) -> gp_Pnt:
        return gp_Pnt(1.5e308, 1.5e308, 1.5e308)


def test_step_reader_rejects_a_bounding_box_diagonal_that_is_not_finite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_step_in(_box(), tmp_path / "box.step", "MM")
    monkeypatch.setattr(step_reader_module, "Bnd_Box", _HugeBox)
    with pytest.raises(ModelImportError, match="is degenerate") as caught:
        StepReader().read(path, None)
    assert "diagonal" not in str(caught.value)
