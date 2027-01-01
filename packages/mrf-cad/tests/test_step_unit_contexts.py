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
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from mrfoundry.cad import (
    StepError,
    StepReader,
    casting_model_to_cad,
    read_cad_solid,
    read_step_with_unit,
    write_step,
)
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.geometry.surface_mesh import ImportWarningCode
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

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
    # The mm context is applied; the unit-less one is not converted (its numbers are taken
    # as meters), but it holds only a placement, so the box keeps its millimeter extent.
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


# Two bodies in one file, each in its own representation and context (OCCT writes it so for a
# compound): a 10 mm cube and a 20 mm cube. The context of the second can then be edited.
_MASS_UNIT = "#3001 = ( MASS_UNIT() NAMED_UNIT(*) SI_UNIT(.KILO.,.GRAM.) );\n"
_BODY_CONTEXT_RE = re.compile(
    r"#(?P<ctx>\d+) = \( GEOMETRIC_REPRESENTATION_CONTEXT\(3\)[^;]*?GLOBAL_UNIT_ASSIGNED_CONTEXT"
    r"\s*\(\s*\(#(?P<length>\d+),#\d+,#\d+\)\)[^;]*;\n"
)
BODY_RTOL = 1e-3  # the cubes are small: the tolerance enlargement is 2e-5 relative
_SECOND_BODY_MM = 20.0


def _two_bodies(
    tmp_path: Path, name: str, *, no_unit: bool = False, mass: bool = False, centi: bool = False
) -> Path:
    """Write two cubes and edit the context of the second one (the last 3D context)."""
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, BRepPrimAPI_MakeBox(0.01, 0.01, 0.01).Shape())
    moved = BRepBuilderAPI_Transform(BRepPrimAPI_MakeBox(0.02, 0.02, 0.02).Shape(), _shift_m(0.5))
    builder.Add(compound, moved.Shape())
    source = tmp_path / "two_source.step"
    write_step(compound, source)
    text = source.read_text(encoding="latin-1")
    last = list(_BODY_CONTEXT_RE.finditer(text))[-1]
    context = last.group(0)
    if no_unit:
        # The context keeps its angle units and loses the length unit.
        context, count = re.subn(r"\(\(#\d+,(#\d+,#\d+)\)\)", r"((\1))", context)
        assert count == 1
    if mass:
        context = re.sub(r"\(\(#(\d+),#(\d+),#(\d+)\)\)", r"((#\1,#\2,#\3,#3001))", context)
        text = text.replace("ENDSEC;\nEND-ISO", _MASS_UNIT + "ENDSEC;\nEND-ISO")
    text = text[: last.start()] + context + text[last.end() :]
    if centi:
        unit_re = re.compile(
            rf"(#{last['length']} = \( LENGTH_UNIT\(\) NAMED_UNIT\(\*\) SI_UNIT\()\.MILLI\."
        )
        text, count = unit_re.subn(r"\1.CENTI.", text)
        assert count == 1
    path = tmp_path / name
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _shift_m(x_mm: float) -> gp_Trsf:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(x_mm, 0.0, 0.0))
    return trsf


def _body_sizes(shape: TopoDS_Shape) -> list[float]:
    """The largest bounding-box edge of every solid, smallest first (meters)."""
    sizes = []
    explorer = TopExp_Explorer(shape, TopAbs_ShapeEnum.TopAbs_SOLID)
    while explorer.More():
        sizes.append(max(_extent(explorer.Current())))
        explorer.Next()
    return sorted(sizes)


def test_the_two_bodies_control_file_is_read_in_millimeters(tmp_path: Path) -> None:
    shape, unit = read_step_with_unit(_two_bodies(tmp_path, "control.step"))
    assert (unit.declared, unit.consistent, unit.partly_declared) == (True, True, False)
    assert _body_sizes(shape) == pytest.approx([0.01, 0.02], rel=BODY_RTOL)


def test_a_body_without_a_unit_is_read_as_meters_not_millimeters(tmp_path: Path) -> None:
    # The warning says "read as meters"; this measures it on real geometry: the 20 mm cube
    # of the unit-less context is 20 m long, the other body keeps its 10 mm.
    shape, unit = read_step_with_unit(_two_bodies(tmp_path, "no_unit.step", no_unit=True))
    assert unit.partly_declared
    assert _body_sizes(shape) == pytest.approx([0.01, _SECOND_BODY_MM], rel=BODY_RTOL)


def test_step_reader_message_for_parts_without_a_unit_says_meters(tmp_path: Path) -> None:
    result = StepReader().read(_two_bodies(tmp_path, "no_unit.step", no_unit=True), None)
    (message,) = [w.message for w in result.warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]
    assert message.startswith("the model file declares a length unit for some parts only; ")
    assert "read as meters" in message
    assert "millimeters" not in message


def test_an_extra_unit_in_one_context_is_not_an_undeclared_context(tmp_path: Path) -> None:
    # A mass unit makes ComputeFactors return a non-zero status, but the length is applied.
    path = _two_bodies(tmp_path, "mm_mass.step", mass=True)
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.consistent, unit.partly_declared) == (
        "mm",
        True,
        True,
        False,
    )
    assert _body_sizes(shape) == pytest.approx([0.01, 0.02], rel=BODY_RTOL)
    result = StepReader().read(path, None)
    assert ImportWarningCode.UNIT_UNKNOWN not in {w.code for w in result.warnings}


def test_a_centimeter_context_with_a_mass_unit_is_reported_as_a_different_unit(
    tmp_path: Path,
) -> None:
    path = _two_bodies(tmp_path, "cm_mass.step", mass=True, centi=True)
    shape, unit = read_step_with_unit(path)
    assert unit.declared
    assert not unit.consistent
    assert not unit.partly_declared
    assert _body_sizes(shape) == pytest.approx([0.01, 0.2], rel=BODY_RTOL)
    result = StepReader().read(path, None)
    messages = [w.message for w in result.warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]
    assert len(messages) == 1
    assert "different length units" in messages[0]


def test_step_reader_reports_both_problems_when_units_are_partly_declared_and_differ(
    tmp_path: Path,
) -> None:
    # Three bodies: mm, cm and no unit.
    path = _two_bodies(tmp_path, "cm_only.step", centi=True)
    text = path.read_text(encoding="latin-1")
    text = text.replace("ENDSEC;\nEND-ISO", _SECOND_SHAPE_WITHOUT_UNIT + "ENDSEC;\nEND-ISO")
    path.write_text(text, encoding="latin-1", newline="")
    result = StepReader().read(path, None)
    messages = [w.message for w in result.warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]
    assert len(messages) == 2
    assert any("some parts only" in m for m in messages)
    assert any("different length units" in m for m in messages)


def test_a_single_context_in_centimeters_with_a_mass_unit_keeps_its_scale(tmp_path: Path) -> None:
    # Before the fix the unit was taken as undeclared and the shape was scaled twice (0.0005 m
    # instead of 0.5 m for a 50 cm part).
    centi = "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.CENTI.,.METRE.) );"
    with_mass = (
        "#345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT"
        "((#346,#347,#348,#3001)) REPRESENTATION_CONTEXT('Context #1','3D Context with UNIT') );\n"
    )
    path = _edited_box(
        tmp_path, "cm_mass_single.step", context=with_mass, unit=centi, extra=_MASS_UNIT
    )
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.consistent, unit.partly_declared) == (
        "cm",
        True,
        True,
        False,
    )
    assert unit.scale_to_m == pytest.approx(0.01)
    _assert_extent(shape, 10.0)
    result = StepReader().read(path, None)
    assert ImportWarningCode.UNIT_UNKNOWN not in {w.code for w in result.warnings}
    assert tuple(result.mesh.extent_m) == pytest.approx(
        tuple(size * 10.0 for size in BOX_M), rel=EXTENT_RTOL
    )


# --- A conversion-based length unit with an invalid factor (#1198) ------------------------

# OCCT computes these factors (LengthDone() is True) and applies them in the transfer, so the
# unit is not undeclared: before the fix the shape was scaled a second time with the assumed
# unit (-25.4: 1000 times smaller than OCCT's result) or collapsed (0) without an error.
_BAD_FACTOR_UNIT = "#346 = ( CONVERSION_BASED_UNIT('BAD',#1002) LENGTH_UNIT() NAMED_UNIT(#1003) );"
_BAD_FACTOR_ENTITIES = """\
#1002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE({factor}),#1004);
#1003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
#1004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );
"""
_BAD_FACTORS = pytest.mark.parametrize("factor", ["-25.4", "0."], ids=["negative", "zero"])


def _box_with_factor(tmp_path: Path, factor: str) -> Path:
    return _edited_box(
        tmp_path,
        "bad_factor.step",
        unit=_BAD_FACTOR_UNIT,
        extra=_BAD_FACTOR_ENTITIES.format(factor=factor),
    )


def test_a_conversion_based_unit_with_a_positive_factor_is_read(tmp_path: Path) -> None:
    # Control for the files below: the same entities with the inch factor.
    path = _box_with_factor(tmp_path, "25.4")
    shape, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared) == ("in", True)
    _assert_extent(shape, 25.4)


@_BAD_FACTORS
@pytest.mark.parametrize("assumed_unit", [None, "mm", "in"])
def test_read_step_with_unit_rejects_a_length_unit_with_an_invalid_factor(
    tmp_path: Path, factor: str, assumed_unit: str | None
) -> None:
    path = _box_with_factor(tmp_path, factor)
    with pytest.raises(StepError, match="invalid conversion factor") as raised:
        read_step_with_unit(path, assumed_unit=assumed_unit)
    assert str(path) in str(raised.value)
    assert "length unit" in str(raised.value)


@_BAD_FACTORS
def test_step_reader_rejects_a_length_unit_with_an_invalid_factor(
    tmp_path: Path, factor: str
) -> None:
    path = _box_with_factor(tmp_path, factor)
    with pytest.raises(ModelImportError, match="invalid conversion factor"):
        StepReader().read(path, "mm")


# --- A unit requested for a file that declares none (#242, finding 6) ---------------------

_MM_PER_UNIT = {"mm": 1.0, "in": 25.4, "m": 1000.0}


@pytest.mark.parametrize("requested", ["in", "m"])
def test_read_step_with_unit_uses_the_assumed_unit_when_none_is_declared(
    tmp_path: Path, requested: str
) -> None:
    path = _edited_box(tmp_path, "no_unit.step", context=_CONTEXT_WITHOUT_UNIT)
    shape, unit = read_step_with_unit(path, assumed_unit=requested)
    assert (unit.name, unit.declared) == (requested, False)
    assert unit.scale_to_m == pytest.approx(_MM_PER_UNIT[requested] / 1000.0)
    _assert_extent(shape, _MM_PER_UNIT[requested])


def test_read_step_with_unit_ignores_the_assumed_unit_when_one_is_declared(
    tmp_path: Path,
) -> None:
    shape, unit = read_step_with_unit(_edited_box(tmp_path, "mm.step"), assumed_unit="in")
    assert (unit.name, unit.declared) == ("mm", True)
    _assert_extent(shape, 1.0)


@pytest.mark.parametrize("requested", ["in", "m"])
def test_step_reader_reads_a_file_without_a_unit_in_the_requested_unit(
    tmp_path: Path, requested: str
) -> None:
    path = _edited_box(tmp_path, "no_unit.step", context=_CONTEXT_WITHOUT_UNIT)
    result = StepReader().read(path, requested)
    assert result.source_unit == requested
    assert result.scale_to_m == pytest.approx(_MM_PER_UNIT[requested] / 1000.0)
    assert tuple(result.mesh.extent_m) == pytest.approx(
        tuple(size * _MM_PER_UNIT[requested] for size in BOX_M), rel=EXTENT_RTOL
    )
    unit_warnings = [
        w
        for w in result.warnings
        if w.code in {ImportWarningCode.UNIT_UNKNOWN, ImportWarningCode.UNIT_IGNORED}
    ]
    # Only the note that the file has no unit; nothing says the requested unit was ignored.
    assert [w.code for w in unit_warnings] == [ImportWarningCode.UNIT_UNKNOWN]
    assert f"the requested unit '{requested}' was used" in unit_warnings[0].message
    assert "millimeters" not in unit_warnings[0].message


@pytest.mark.parametrize("requested", ["in", "m", None])
def test_a_project_from_a_file_without_a_unit_is_read_again_in_the_same_unit(
    tmp_path: Path, requested: str | None
) -> None:
    # Reopening the project must not fall back to millimeters for a unit given at import.
    path = _edited_box(tmp_path, "no_unit.step", context=_CONTEXT_WITHOUT_UNIT)
    registry = ReaderRegistry([StepReader()])
    result = import_casting_model(path, requested, registry=registry)
    create_project_from_import(result, tmp_path / "no_unit.mrcast")
    loaded = load_project(tmp_path / "no_unit.mrcast")
    again = import_casting_model_from_project(loaded, registry)
    expected_unit = requested or "mm"
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == expected_unit
    assert again.source_unit == expected_unit
    # The second read says who chose the unit in the words of the import.
    assert again.warnings == result.warnings
    assert tuple(again.mesh.extent_m) == pytest.approx(
        tuple(size * _MM_PER_UNIT[expected_unit] for size in BOX_M), rel=EXTENT_RTOL
    )
    # The solid stored in cad/ has the size of the imported surface, too.
    name, files = casting_model_to_cad(loaded)
    _assert_extent(read_cad_solid(files, name), _MM_PER_UNIT[expected_unit])


def test_step_reader_still_assumes_millimeters_without_a_requested_unit(tmp_path: Path) -> None:
    path = _edited_box(tmp_path, "no_unit.step", context=_CONTEXT_WITHOUT_UNIT)
    result = StepReader().read(path, None)
    assert result.source_unit == "mm"
    (warning,) = result.warnings
    assert warning.code == ImportWarningCode.UNIT_UNKNOWN
    assert "millimeters were assumed" in warning.message
    assert tuple(result.mesh.extent_m) == pytest.approx(BOX_M, rel=EXTENT_RTOL)


def test_step_reader_rejects_an_unknown_requested_unit_for_a_file_without_a_unit(
    tmp_path: Path,
) -> None:
    path = _edited_box(tmp_path, "no_unit.step", context=_CONTEXT_WITHOUT_UNIT)
    with pytest.raises(ModelImportError, match="unknown length unit 'foot'"):
        StepReader().read(path, "foot")


# --- XCAF assembly with one part's unit entity lacking LENGTH_UNIT (#242, finding 5) -------

# The review's case: an assembly of a 100 mm cube and a 50 x 60 x 70 mm box placed at
# x = 300 mm, written by the XCAF writer; each part has its own context and length unit.
_ASSEMBLY_PARTS_MM = ((100.0, 100.0, 100.0), (50.0, 60.0, 70.0))
_ASSEMBLY_OFFSET_MM = 300.0
_ASSEMBLY_UNIT_RE = re.compile(
    r"^(#\d+ = \( )LENGTH_UNIT\(\) (NAMED_UNIT\(\*\) SI_UNIT\(\.MILLI\.,\.METRE\.\) \);)$",
    re.MULTILINE,
)


def _write_assembly(tmp_path: Path) -> Path:
    application = XCAFApp_Application.GetApplication_s()
    document = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    application.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), document)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    labels = [
        shape_tool.AddShape(BRepPrimAPI_MakeBox(*size).Shape(), False)
        for size in _ASSEMBLY_PARTS_MM
    ]
    assembly = shape_tool.NewShape()
    shape_tool.AddComponent(assembly, labels[0], TopLoc_Location(gp_Trsf()))
    shape_tool.AddComponent(assembly, labels[1], TopLoc_Location(_shift_m(_ASSEMBLY_OFFSET_MM)))
    shape_tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    assert writer.Transfer(document, STEPControl_AsIs)
    path = tmp_path / "assembly.step"
    writer.Write(str(path))
    return path


def _assembly_with_a_part_unit_without_length_unit(tmp_path: Path, part: int) -> Path:
    """Write the assembly and remove ``LENGTH_UNIT()`` from the unit entity of ``part``."""
    text = _write_assembly(tmp_path).read_text(encoding="latin-1")
    # One unit entity for the assembly, then one per part in the order the parts were added.
    matches = list(_ASSEMBLY_UNIT_RE.finditer(text))
    assert len(matches) == 1 + len(_ASSEMBLY_PARTS_MM)
    target = matches[1 + part]
    text = text[: target.start()] + target.expand(r"\1\2") + text[target.end() :]
    path = tmp_path / f"assembly_part{part}.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


def test_the_assembly_control_file_has_no_warning(tmp_path: Path) -> None:
    result = StepReader().read(_write_assembly(tmp_path), None)
    assert result.warnings == ()
    assert result.source_unit == "mm"


@pytest.mark.parametrize("part", [0, 1])
def test_assembly_part_with_a_unit_entity_without_length_unit_warns(
    tmp_path: Path, part: int
) -> None:
    # #359 already covers this case: the part's context has no usable length unit, so the
    # file is partly declared and the reader gives the unit_unknown warning. The scaling of
    # that part is not changed here (it is read as meters, see the warning text).
    path = _assembly_with_a_part_unit_without_length_unit(tmp_path, part)
    _, unit = read_step_with_unit(path)
    assert (unit.name, unit.declared, unit.partly_declared) == ("mm", True, True)
    result = StepReader().read(path, None)
    messages = [w.message for w in result.warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]
    assert len(messages) == 1
    assert "some parts only" in messages[0]
