"""Length unit of the geometric context a STEP shape representation actually uses (#240).

A STEP length unit is assigned by the geometric representation context that a shape
representation references (``ADVANCED_BREP_SHAPE_REPRESENTATION('',(...),#345)`` in the files
:func:`write_step` produces). OCCT writes that context as one complex entity with a unit and an
uncertainty block::

    #345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3)
    GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#349)) GLOBAL_UNIT_ASSIGNED_CONTEXT
    ((#346,#347,#348)) REPRESENTATION_CONTEXT('Context #1',
      '3D Context with UNIT and UNCERTAINTY') );

The uncertainty block is optional; without it OCCT parses the context as a different class
(``StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext``) and still applies the
unit. Every STEP file here is a box written by :func:`write_step` and edited textually in
``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepReader, read_step_with_unit, write_step
from mrfoundry.geometry.surface_mesh import ImportWarningCode

BOX_M = (0.12, 0.08, 0.04)
# Bounding boxes are enlarged by the shape tolerance (1e-7 m measured on these boxes in mm).
EXTENT_RTOL = 1e-5

_MM_UNIT = "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"
# The context of the shape representation, as written by OCCT (one complex entity, 4 lines).
_CONTEXT_RE = re.compile(
    r"#345 = \( GEOMETRIC_REPRESENTATION_CONTEXT\(3\) *\n"
    r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#349\)\) GLOBAL_UNIT_ASSIGNED_CONTEXT\n"
    r"\(\(#346,#347,#348\)\) REPRESENTATION_CONTEXT\('Context #1',\n"
    r"  '3D Context with UNIT and UNCERTAINTY'\) \);\n"
)
_CONTEXT_WITHOUT_UNCERTAINTY = (
    "#345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT"
    "((#346,#347,#348)) REPRESENTATION_CONTEXT('Context #1','3D Context with UNIT') );\n"
)
_CONTEXT_WITHOUT_UNIT = (
    "#345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
    "REPRESENTATION_CONTEXT('Context #1','3D Context') );\n"
)
# A context that declares a unit but that no representation references.
_UNUSED_MM_CONTEXT = """\
#2001 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3)
GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#349)) GLOBAL_UNIT_ASSIGNED_CONTEXT
((#346,#347,#348)) REPRESENTATION_CONTEXT('Context #2','unused') );
"""
_UNUSED_INCH_CONTEXT = """\
#2001 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT
((#2002,#347,#348)) REPRESENTATION_CONTEXT('Context #2','unused') );
#2002 = ( CONVERSION_BASED_UNIT('INCH',#2003) LENGTH_UNIT() NAMED_UNIT(#2004) );
#2003 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#346);
#2004 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
"""
_INCH_UNIT = "#346 = ( CONVERSION_BASED_UNIT('INCH',#1002) LENGTH_UNIT() NAMED_UNIT(#1003) );"
_INCH_ENTITIES = """\
#1002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.0254),#1004);
#1003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
#1004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );
"""
_METRE_UNIT = "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );"


def _edited_box(
    tmp_path: Path,
    name: str,
    *,
    context: str | None = None,
    unit: str | None = None,
    extra: str = "",
) -> Path:
    """Write the box with :func:`write_step` and replace its context, unit or both."""
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    assert "ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15),#345);" in text
    if context is not None:
        text, count = _CONTEXT_RE.subn(context, text)
        assert count == 1
    if unit is not None:
        assert _MM_UNIT in text
        text = text.replace(_MM_UNIT, unit)
    assert "ENDSEC;\nEND-ISO" in text
    text = text.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO")
    path = tmp_path / name
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _extent(shape: TopoDS_Shape) -> tuple[float, float, float]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    low, high = box.CornerMin(), box.CornerMax()
    return (high.X() - low.X(), high.Y() - low.Y(), high.Z() - low.Z())


def _assert_extent(shape: TopoDS_Shape, scale: float) -> None:
    """The file coordinates are (120, 80, 40); ``scale`` is the file unit in millimeters.

    The OCCT bounding box is enlarged by the shape tolerance, hence the relative tolerance.
    """
    for got, size_m in zip(_extent(shape), BOX_M, strict=True):
        assert got == pytest.approx(size_m * scale, rel=EXTENT_RTOL)


def test_context_with_uncertainty_mm(tmp_path: Path) -> None:
    # Control: the context exactly as OCCT writes it.
    path = _edited_box(tmp_path, "with_uncertainty.step")
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.consistent) == ("mm", True, True)
    assert unit.scale_to_m == pytest.approx(0.001)
    _assert_extent(shape, 1.0)


@pytest.mark.parametrize(
    ("unit_entity", "extra", "name", "scale_mm"),
    [
        (None, "", "mm", 1.0),
        (_INCH_UNIT, _INCH_ENTITIES, "in", 25.4),
        (_METRE_UNIT, "", "m", 1000.0),
    ],
    ids=["mm", "inch", "metre"],
)
def test_context_without_uncertainty_declares_the_unit(
    tmp_path: Path, unit_entity: str | None, extra: str, name: str, scale_mm: float
) -> None:
    path = _edited_box(
        tmp_path,
        f"no_uncertainty_{name}.step",
        context=_CONTEXT_WITHOUT_UNCERTAINTY,
        unit=unit_entity,
        extra=extra,
    )
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.consistent) == (name, True, True)
    assert unit.scale_to_m == pytest.approx(scale_mm / 1000.0)
    _assert_extent(shape, scale_mm)


def test_step_reader_does_not_warn_for_a_context_without_uncertainty(tmp_path: Path) -> None:
    path = _edited_box(tmp_path, "no_uncertainty.step", context=_CONTEXT_WITHOUT_UNCERTAINTY)
    result = StepReader().read(path, None)
    codes = {warning.code for warning in result.warnings}
    assert ImportWarningCode.UNIT_UNKNOWN not in codes
    assert result.source_unit == "mm"
    assert tuple(result.mesh.extent_m) == pytest.approx(BOX_M, rel=EXTENT_RTOL)


def test_unit_of_an_unused_context_is_not_taken_for_the_geometry(tmp_path: Path) -> None:
    # The geometry's context has no unit; a second, unreferenced context declares mm.
    path = _edited_box(
        tmp_path, "unused_unit.step", context=_CONTEXT_WITHOUT_UNIT, extra=_UNUSED_MM_CONTEXT
    )
    shape, unit = read_step_with_unit(path)
    assert not unit.declared
    assert unit.scale_to_m == pytest.approx(0.001)
    # OCCT does not scale a context without a unit; millimeters are assumed.
    _assert_extent(shape, 1.0)


def test_step_reader_still_warns_when_only_an_unused_context_has_a_unit(tmp_path: Path) -> None:
    path = _edited_box(
        tmp_path, "unused_unit.step", context=_CONTEXT_WITHOUT_UNIT, extra=_UNUSED_MM_CONTEXT
    )
    result = StepReader().read(path, None)
    assert ImportWarningCode.UNIT_UNKNOWN in {warning.code for warning in result.warnings}
    assert tuple(result.mesh.extent_m) == pytest.approx(BOX_M, rel=EXTENT_RTOL)


def test_an_unused_context_in_another_unit_does_not_make_the_file_inconsistent(
    tmp_path: Path,
) -> None:
    path = _edited_box(
        tmp_path,
        "unused_inch.step",
        context=_CONTEXT_WITHOUT_UNCERTAINTY,
        extra=_UNUSED_INCH_CONTEXT,
    )
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.consistent) == ("mm", True, True)
    _assert_extent(shape, 1.0)


# A second shape representation (it holds only the box's placement #11) that references a
# context without a length unit, next to the box's own context with millimeters.
_SECOND_SHAPE_WITHOUT_UNIT = """\
#2006 = SHAPE_REPRESENTATION('',(#11),#2001);
#2001 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3)
REPRESENTATION_CONTEXT('Context #2','3D Context') );
"""


def test_shapes_with_and_without_a_unit_are_reported_as_partly_declared(tmp_path: Path) -> None:
    path = _edited_box(tmp_path, "partly.step", extra=_SECOND_SHAPE_WITHOUT_UNIT)
    shape, unit = read_step_with_unit(path)
    # Scaling is unchanged: the mm context is applied, the unit-less one is read as mm.
    assert (unit.name, unit.declared, unit.consistent) == ("mm", True, True)
    assert unit.partly_declared
    _assert_extent(shape, 1.0)


def test_step_reader_warns_when_only_some_shapes_declare_a_unit(tmp_path: Path) -> None:
    path = _edited_box(tmp_path, "partly.step", extra=_SECOND_SHAPE_WITHOUT_UNIT)
    result = StepReader().read(path, None)
    messages = [w.message for w in result.warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]
    assert len(messages) == 1
    assert "some parts only" in messages[0]
    assert tuple(result.mesh.extent_m) == pytest.approx(BOX_M, rel=EXTENT_RTOL)


def test_a_fully_declared_file_is_not_partly_declared(tmp_path: Path) -> None:
    _, unit = read_step_with_unit(_edited_box(tmp_path, "full.step"))
    assert not unit.partly_declared
