"""A fail of an annotation or a drawing text does not reject a sound STEP part (#2289).

OCCT records a syntactic fail for an entity that refers to a type it has no class for. It derives
callouts, texts and fill areas of drawings from the same class as curves and surfaces, so such a
fail looked like damaged geometry. Every STEP file here is a fictitious part written by
:func:`write_step`, with entities added to its text in ``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.STEPControl import STEPControl_Reader
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.cad.step_damage import _parsed_model, _shape_item_fails

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]

SYNTAX_ERROR = r"^STEP file has syntax errors \(\d+ reported by the parser, first: {first} "

# Sound geometry the added entities use, in the units of the file (millimeters). ``CLOTHOID`` is
# a curve OCCT has no class for.
_HELPERS = """\
#9500=CARTESIAN_POINT('',(0.,0.,0.));
#9501=DIRECTION('',(1.,0.,0.));
#9503=DIRECTION('',(0.,0.,1.));
#9504=AXIS2_PLACEMENT_3D('',#9500,#9503,#9501);
#9505=CARTESIAN_POINT('',(20.,0.,0.));
#9506=POLYLINE('',(#9500,#9505));
#9507=CLOTHOID('',#9504,10.);
#9508=PRESENTATION_STYLE_ASSIGNMENT((NULL_STYLE(.NULL.)));
#9509=ANNOTATION_CURVE_OCCURRENCE('',(#9508),#9506);
#9510=DRAUGHTING_PRE_DEFINED_TEXT_FONT('ISO 3098-1 font A');
"""

_CALLOUT = """\
#9600=DRAUGHTING_CALLOUT('',(#9601));
#9601=LEADER_CURVE('',(#9508),#9506);
"""
_TEXT = "#9600=TEXT_LITERAL('','A',#9504,'left',.RIGHT.,#9510);\n"
# A line whose direction OCCT does not resolve; it crashes when it translates such a line.
_BAD_LINE = "#9610=LINE('',#9500,#9611);\n#9611=VECTOR('',#9507,1.);\n"
_CURVE_SET = "#9600=GEOMETRIC_CURVE_SET('',(#9610));\n" + _BAD_LINE

_DRAWING = "#9700=DRAUGHTING_MODEL('',(#9600),#{context});\n"
_CONSTRUCTION = "#9700=CONSTRUCTIVE_GEOMETRY_REPRESENTATION('',(#9600),#{context});\n"

ANNOTATIONS = {
    "callout-leader-curve": _CALLOUT + _DRAWING,
    "callout-dimension-curve": _CALLOUT.replace("LEADER", "DIMENSION") + _DRAWING,
    "callout-projection-curve": _CALLOUT.replace("LEADER", "PROJECTION") + _DRAWING,
    "callout-symbol": "#9600=DRAUGHTING_CALLOUT('',(#9601));\n"
    "#9601=ANNOTATION_SYMBOL_OCCURRENCE('',(#9508),#9504);\n" + _DRAWING,
    "callout-terminator": "#9600=DRAUGHTING_CALLOUT('',(#9601));\n"
    "#9601=LEADER_TERMINATOR('',(#9508),#9504,#9509);\n" + _DRAWING,
    "text-pre-defined-font": _TEXT + _DRAWING,
    "text-font": _TEXT.replace("#9510", "#9601") + "#9601=TEXT_FONT('','','');\n" + _DRAWING,
    "composite-text": _TEXT.replace("#9600", "#9601")
    + "#9600=COMPOSITE_TEXT('',(#9601,#9602));\n"
    + _TEXT.replace("#9600", "#9602")
    + _DRAWING,
    "fill-area": "#9600=ANNOTATION_FILL_AREA('',(#9601));\n"
    "#9601=(BOUNDED_CURVE()COMPOSITE_CURVE((#9602),.F.)CURVE()"
    "GEOMETRIC_REPRESENTATION_ITEM()REPRESENTATION_ITEM(''));\n"
    "#9602=COMPOSITE_CURVE_SEGMENT(.CONTINUOUS.,.T.,#9506);\n" + _DRAWING,
    "construction-curve-set": "#9600=GEOMETRIC_CURVE_SET('',(#9507));\n" + _CONSTRUCTION,
    "construction-trimmed-curve": "#9600=TRIMMED_CURVE('',#9507,(PARAMETER_VALUE(0.)),"
    "(PARAMETER_VALUE(1.)),.T.,.PARAMETER.);\n" + _CONSTRUCTION,
    # OCCT crashes on this set in a shape representation, see below, but not here.
    "construction-line": _CURVE_SET + _CONSTRUCTION,
}


def _box_text(tmp_path: Path) -> str:
    source = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    return source.read_text(encoding="latin-1")


def _write(tmp_path: Path, text: str, entities: str) -> Path:
    """Write ``text`` with ``entities`` added; ``{context}`` in them is its geometric context."""
    context = re.search(r"ADVANCED_BREP_SHAPE_REPRESENTATION\('',\([^)]*\),#(\d+)\)", text)
    assert context is not None
    end = "ENDSEC;\nEND-ISO"
    assert text.count(end) == 1
    added = _HELPERS + entities.replace("{context}", context[1])
    path = tmp_path / "changed.step"
    path.write_text(text.replace(end, added + end), encoding="latin-1", newline="")
    return path


def _replaced(text: str, pattern: str, replacement: str) -> str:
    """``text`` with the first match of ``pattern`` replaced."""
    changed, count = re.subn(pattern, replacement, text, count=1)
    assert count == 1, "write_step changed the layout this test edits"
    return changed


def _with_item(text: str) -> str:
    """``text`` with ``#9800`` added to the items of its shape representation."""
    return _replaced(text, r"(ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#\d+,#\d+)\)", r"\1,#9800)")


@pytest.mark.parametrize("entities", ANNOTATIONS.values(), ids=ANNOTATIONS.keys())
def test_an_annotation_occt_does_not_know_does_not_reject_the_part(
    tmp_path: Path, entities: str
) -> None:
    path = _write(tmp_path, _box_text(tmp_path), entities)
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


@pytest.mark.parametrize(
    "representation",
    [
        "SYMBOL_REPRESENTATION('',(#9600),#{context})",
        "DRAUGHTING_MODEL('',(#9600),#{context})",
    ],
)
def test_a_callout_behind_a_mapped_item_does_not_reject_the_part(
    tmp_path: Path, representation: str
) -> None:
    # OCCT has no class for the first of these representations.
    mapped = (
        f"#9700={representation};\n#9701=REPRESENTATION_MAP(#9504,#9700);\n"
        "#9800=MAPPED_ITEM('',#9701,#9504);\n"
    )
    path = _write(tmp_path, _with_item(_box_text(tmp_path)), _CALLOUT + mapped)
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


def test_step_reader_reads_a_part_with_a_callout(tmp_path: Path) -> None:
    path = _write(tmp_path, _box_text(tmp_path), _CALLOUT + _DRAWING)
    assert StepReader().read(path, None).mesh.triangles_m.size > 0


def test_a_block_next_to_a_callout_is_named(tmp_path: Path) -> None:
    text = _with_item(_box_text(tmp_path))
    path = _write(tmp_path, text, _CALLOUT + _DRAWING + "#9800=BLOCK('',#9504,40.,40.,40.);\n")
    with pytest.raises(StepError, match=r"does not translate \(1 found, first: BLOCK "):
        read_step(path)


# Damage of the box itself, next to a callout: (pattern, replacement, entity named).
DAMAGE = {
    "solid": (r"(MANIFOLD_SOLID_BREP\('',)#\d+", r"\1#9506", "StepShape_ManifoldSolidBrep"),
    "shell": (r"(CLOSED_SHELL\('',\()#\d+", r"\1#9506", "StepShape_ClosedShell"),
    "face": (r"(ADVANCED_FACE\('',\([^)]*\),)#\d+", r"\1#9506", "StepShape_AdvancedFace"),
    "surface": (r"(PLANE\('',)#\d+", r"\1#9506", "StepGeom_Plane"),
    "vector": (r"(VECTOR\('',)#\d+", r"\1#9506", "StepGeom_Vector"),
}


@pytest.mark.parametrize(("pattern", "replacement", "named"), DAMAGE.values(), ids=DAMAGE.keys())
def test_a_damaged_body_next_to_a_callout_is_rejected(
    tmp_path: Path, pattern: str, replacement: str, named: str
) -> None:
    text = _replaced(_box_text(tmp_path), pattern, replacement)
    path = _write(tmp_path, text, _CALLOUT + _DRAWING)
    # The callout comes after the box in the file; it is not counted.
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first=named)) as excinfo:
        read_step(path)
    assert "(1 reported" in str(excinfo.value)


def test_a_damaged_placement_of_a_component_is_rejected(tmp_path: Path) -> None:
    # No face is built from the placement, but the component would be in the wrong position.
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m, width_m in ((0.5, BOX_M[0]), (5.0, 2 * BOX_M[0])):
        move = gp_Trsf()
        move.SetTranslation(gp_Vec(x_m, 0.0, 0.0))
        box = BRepPrimAPI_MakeBox(width_m, *BOX_M[1:]).Shape()
        builder.Add(compound, box.Moved(TopLoc_Location(move)))
    source = tmp_path / "assembly.step"
    write_step(compound, source)
    text = source.read_text(encoding="latin-1")
    transformation = re.search(r"ITEM_DEFINED_TRANSFORMATION\('','',#\d+,#(\d+)\)", text)
    assert transformation is not None
    text = _replaced(
        text, rf"(#{transformation[1]} = AXIS2_PLACEMENT_3D\('',#\d+,)#\d+", r"\1#9506"
    )
    path = _write(tmp_path, text, "")
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first="StepGeom_Axis2Placement3d")):
        read_step(path)


def test_a_damaged_target_of_a_mapped_item_is_rejected(tmp_path: Path) -> None:
    entities = (
        "#9600=SHAPE_REPRESENTATION('',(#9504),#{context});\n"
        "#9601=REPRESENTATION_MAP(#9504,#9600);\n#9800=MAPPED_ITEM('',#9601,#9602);\n"
        "#9602=AXIS2_PLACEMENT_3D('',#9500,#9506,#9501);\n"
    )
    path = _write(tmp_path, _with_item(_box_text(tmp_path)), entities)
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first="StepGeom_Axis2Placement3d")):
        read_step(path)


def test_no_fail_is_left_out_when_the_text_does_not_match_the_model(tmp_path: Path) -> None:
    path = _write(tmp_path, _box_text(tmp_path), _CALLOUT + _DRAWING)
    model = _parsed_model(STEPControl_Reader(), path)
    assert model is not None
    assert _shape_item_fails(model, path) == []
    other = tmp_path / "box.step"  # without the added entities
    (fail,) = _shape_item_fails(model, other)
    assert fail.startswith("StepVisual_DraughtingCallout ")


def test_a_damaged_transformation_operator_is_rejected(tmp_path: Path) -> None:
    # The relationship refers to the operator directly, without ITEM_DEFINED_TRANSFORMATION.
    entities = (
        "#9600=SHAPE_REPRESENTATION('',(#9504),#{context});\n"
        "#9601=CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9506,$,#9500,1.,$);\n"
        "#9602=(REPRESENTATION_RELATIONSHIP('','',#9600,#9600)"
        "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#9601)"
        "SHAPE_REPRESENTATION_RELATIONSHIP());\n"
    )
    path = _write(tmp_path, _box_text(tmp_path), entities)
    first = "StepGeom_CartesianTransformationOperator3d"
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first=first)):
        read_step(path)


# Bodies that are no B-rep solid, each damaged: (entities, entity named). ``#9800`` is an item of
# the shape representation of the part.
_TRIANGLE = "'',#9507,3,((0.,0.,1.))"
OTHER_BODIES = {
    "surface-model": (
        "#9800=SHELL_BASED_SURFACE_MODEL('',(#9801));\n#9801=OPEN_SHELL('',(#9507));\n",
        "StepShape_OpenShell",
    ),
    "block": ("#9800=BLOCK('',#9507,40.,40.,40.);\n", "StepShape_Block"),
    "tessellated-solid": (
        "#9800=TESSELLATED_SOLID('',(#9507),$);\n",
        "StepVisual_TessellatedSolid",
    ),
    "tessellated-shell": (
        "#9800=TESSELLATED_SHELL('',(#9507),$);\n",
        "StepVisual_TessellatedShell",
    ),
    "tessellated-face": (
        f"#9800=TRIANGULATED_FACE({_TRIANGLE},$,(),((1,2,3)));\n",
        "StepVisual_TriangulatedFace",
    ),
    "surface-set": (
        f"#9800=COMPLEX_TRIANGULATED_SURFACE_SET({_TRIANGLE},(),((1,2,3)),());\n",
        "StepVisual_ComplexTriangulatedSurfaceSet",
    ),
}


@pytest.mark.parametrize(("entities", "named"), OTHER_BODIES.values(), ids=OTHER_BODIES.keys())
def test_a_damaged_body_that_is_no_brep_solid_is_rejected(
    tmp_path: Path, entities: str, named: str
) -> None:
    path = _write(tmp_path, _with_item(_box_text(tmp_path)), entities)
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first=named)):
        read_step(path)


@pytest.mark.parametrize("name", list(OTHER_BODIES)[:1] + list(OTHER_BODIES)[2:5])
def test_a_damaged_body_outside_the_shape_representation_is_rejected(
    tmp_path: Path, name: str
) -> None:
    # A damaged link can leave a body of the model without a representation.
    entities, named = OTHER_BODIES[name]
    path = _write(tmp_path, _box_text(tmp_path), entities)
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first=named)):
        read_step(path)


# Geometry OCCT translates although it is no solid. ``#9650`` is the representation of the part.
TRANSLATED = {
    "curve-set": _CURVE_SET + "#9650=SHAPE_REPRESENTATION('',(#9600),#{context});\n",
    "wireframe": "#9600=EDGE_BASED_WIREFRAME_MODEL('',(#9601));\n"
    "#9601=CONNECTED_EDGE_SET('',(#9602));\n"
    "#9602=EDGE_CURVE('',#9603,#9604,#9610,.T.);\n"
    "#9603=VERTEX_POINT('',#9500);\n#9604=VERTEX_POINT('',#9505);\n"
    + _BAD_LINE
    + "#9650=SHAPE_REPRESENTATION('',(#9600),#{context});\n",
    "mapped-curve-set": _CURVE_SET
    + "#9651=SHAPE_REPRESENTATION('',(#9600),#{context});\n"
    + "#9652=REPRESENTATION_MAP(#9504,#9651);\n#9653=MAPPED_ITEM('',#9652,#9504);\n"
    + "#9650=SHAPE_REPRESENTATION('',(#9653),#{context});\n",
}


@pytest.mark.parametrize("entities", TRANSLATED.values(), ids=TRANSLATED.keys())
def test_damaged_geometry_occt_translates_is_rejected(tmp_path: Path, entities: str) -> None:
    # OCCT crashes on these files (#705), so they must not reach the transfer.
    text = _box_text(tmp_path)
    brep = re.search(r"#(\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION", text)
    assert brep is not None
    tie = f"#9660=SHAPE_REPRESENTATION_RELATIONSHIP('','',#{brep[1]},#9650);\n"
    path = _write(tmp_path, text, entities + tie)
    with pytest.raises(StepError, match=SYNTAX_ERROR.format(first="StepGeom_Vector")):
        read_step(path)
