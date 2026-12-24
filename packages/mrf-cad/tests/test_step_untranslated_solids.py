"""A STEP file with a solid of a type OCCT does not translate is rejected (#2267).

OCCT leaves out such a solid, for example the CSG primitive ``BLOCK`` or an
``EXTRUDED_AREA_SOLID``, without a message, so the shape came out incomplete. Every STEP file
here is a fictitious part written by :func:`write_step`, with entities added to its text in
``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.geometry.model_readers import ModelImportError

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]

UNTRANSLATED = (
    r"^STEP file has solids of a type OCCT does not translate \({count} found, first: "
    r"{kind} \(entity \d+ in the file\)\); the geometry would be incomplete: "
)

# Geometry the added entities use, in the units of the file (millimeters).
_HELPERS = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
#9004 = CARTESIAN_POINT('',(210.,0.,0.));
#9005 = AXIS1_PLACEMENT('',#9001,#9003);
#9006 = PLANE('',#9000);
#9007 = CIRCLE('',#9000,10.);
#9008 = CURVE_BOUNDED_SURFACE('',#9006,(#9009),.F.);
#9009 = OUTER_BOUNDARY_CURVE('',(#9010),.F.);
#9010 = COMPOSITE_CURVE_SEGMENT(.CONTINUOUS.,.T.,#9011);
#9011 = TRIMMED_CURVE('',#9007,(PARAMETER_VALUE(0.)),(PARAMETER_VALUE(6.2)),.T.,.PARAMETER.);
"""

_BLOCK = "#9100 = BLOCK('',#9000,40.,40.,40.);"


def _box_text(tmp_path: Path) -> str:
    source = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    return source.read_text(encoding="latin-1")


def _assembly_text(tmp_path: Path) -> str:
    """Two different boxes, each a component of an assembly."""
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m, width_m in ((0.5, BOX_M[0]), (5.0, 2 * BOX_M[0])):
        move = gp_Trsf()
        move.SetTranslation(gp_Vec(x_m, 0.0, 0.0))
        box = BRepPrimAPI_MakeBox(width_m, *BOX_M[1:]).Shape()
        builder.Add(compound, box.Moved(TopLoc_Location(move)))
    source = tmp_path / "assembly.step"
    write_step(compound, source)
    return source.read_text(encoding="latin-1")


def _with_item(text: str, item: str, *, replace_solid: bool = False) -> str:
    """``text`` with ``item`` added to the items of its first B-rep representation.

    With ``replace_solid`` it takes the place of the solid there.
    """
    changed, count = re.subn(
        r"(ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#\d+)(,#\d+)\)",
        lambda match: f"{match[1]}{'' if replace_solid else match[2]},{item})",
        text,
        count=1,
    )
    assert count == 1, "write_step changed the layout this test edits"
    return changed


def _write(tmp_path: Path, text: str, entities: str = "") -> Path:
    end = "ENDSEC;\nEND-ISO"
    assert text.count(end) == 1
    path = tmp_path / "part.step"
    path.write_text(text.replace(end, f"{_HELPERS}{entities}\n{end}"), encoding="latin-1")
    return path


def _instance(text: str, kind: str) -> str:
    """The instance name of the first ``kind`` entity in ``text``."""
    match = re.search(rf"(#\d+) = {kind}\(", text)
    assert match is not None
    return match[1]


def _representation(text: str, items: str, kind: str = "SHAPE_REPRESENTATION") -> str:
    """Entity #9200, a representation with ``items`` in the context of the box."""
    context = re.search(r"ADVANCED_BREP_SHAPE_REPRESENTATION\('',\([^)]*\),(#\d+)\)", text)
    assert context is not None
    return f"#9200 = {kind}('',({items}),{context[1]});"


def _assert_rejected(path: Path, kind: str, count: int = 1) -> None:
    pattern = UNTRANSLATED.replace("{count}", str(count)).replace("{kind}", kind)
    with pytest.raises(StepError, match=pattern) as caught:
        read_step(path)
    assert str(caught.value).endswith(str(path))


def _assert_reads(path: Path, volume: float = BOX_VOLUME_M3) -> None:
    assert volume_m3(read_step(path)) == pytest.approx(volume, rel=VOLUME_RTOL)


# Solids of a type OCCT has a class for. {face} and {solid} are entities of the box.
_RESOLVED = {
    "BLOCK": "BLOCK('',#9000,40.,40.,40.)",
    "SPHERE": "SPHERE('',20.,#9001)",
    "TORUS": "TORUS('',#9005,20.,5.)",
    "RIGHT_CIRCULAR_CYLINDER": "RIGHT_CIRCULAR_CYLINDER('',#9005,20.,5.)",
    "RIGHT_CIRCULAR_CONE": "RIGHT_CIRCULAR_CONE('',#9005,20.,5.,0.1)",
    "RIGHT_ANGULAR_WEDGE": "RIGHT_ANGULAR_WEDGE('',#9000,40.,40.,40.,10.)",
    "EXTRUDED_AREA_SOLID": "EXTRUDED_AREA_SOLID('',#9008,#9002,40.)",
    "REVOLVED_AREA_SOLID": "REVOLVED_AREA_SOLID('',#9008,#9005,3.)",
    "EXTRUDED_FACE_SOLID": "EXTRUDED_FACE_SOLID('',{face},#9002,40.)",
    "REVOLVED_FACE_SOLID": "REVOLVED_FACE_SOLID('',{face},#9005,3.)",
    "SOLID_REPLICA": "SOLID_REPLICA('',{solid},#9101)",
    "HALF_SPACE_SOLID": "HALF_SPACE_SOLID('',#9006,.T.)",
    "BOOLEAN_RESULT": "BOOLEAN_RESULT('',.UNION.,{solid},{solid})",
    # A CSG_SOLID of primitives is rejected before: OCCT reports a syntax error for it.
    "CSG_SOLID": "CSG_SOLID('',#9102)",
}

# Solids of a type OCCT has no class for, or written as a complex entity.
_UNRESOLVED = {
    "SWEPT_DISK_SOLID": "SWEPT_DISK_SOLID('',#9007,3.,$,0.,1.)",
    "ELLIPSOID": "ELLIPSOID('',#9000,3.,4.,5.)",
    "BLOCK": "(BLOCK(#9000,40.,40.,40.)GEOMETRIC_REPRESENTATION_ITEM()REPRESENTATION_ITEM(''))",
    "EXTRUDED_AREA_SOLID": (
        "(EXTRUDED_AREA_SOLID(#9002,40.)GEOMETRIC_REPRESENTATION_ITEM()"
        "REPRESENTATION_ITEM('')SOLID_MODEL()SWEPT_AREA_SOLID(#9008))"
    ),
}


@pytest.mark.parametrize(("kind", "solid"), [*_RESOLVED.items(), *_UNRESOLVED.items()])
def test_a_solid_occt_does_not_translate_is_rejected(tmp_path: Path, kind: str, solid: str) -> None:
    text = _box_text(tmp_path)
    solid_of_box = _instance(text, "MANIFOLD_SOLID_BREP")
    solid = solid.format(face=_instance(text, "ADVANCED_FACE"), solid=solid_of_box)
    operands = (
        "#9101 = CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',$,$,#9004,$,$);\n"
        f"#9102 = BOOLEAN_RESULT('',.UNION.,{solid_of_box},{solid_of_box});"
    )
    path = _write(tmp_path, _with_item(text, "#9100"), f"#9100 = {solid};\n{operands}")
    _assert_rejected(path, kind)


def test_each_solid_is_counted_once(tmp_path: Path) -> None:
    entities = f"{_BLOCK}\n#9101 = SPHERE('',20.,#9001);"
    text = _with_item(_box_text(tmp_path), "#9100,#9101,#9100")
    _assert_rejected(_write(tmp_path, text, entities), "BLOCK", count=2)


def test_the_step_reader_reports_the_solid_as_an_import_error(tmp_path: Path) -> None:
    path = _write(tmp_path, _with_item(_box_text(tmp_path), "#9100"), _BLOCK)
    with pytest.raises(ModelImportError, match="solids of a type OCCT does not translate"):
        StepReader().read(path, None)


def test_a_solid_placed_through_a_mapped_item_is_rejected(tmp_path: Path) -> None:
    text = _box_text(tmp_path)
    entities = (
        f"{_BLOCK}\n{_representation(text, '#9000,#9100')}\n"
        "#9300 = MAPPED_ITEM('',#9301,#9000);\n#9301 = REPRESENTATION_MAP(#9000,#9200);"
    )
    _assert_rejected(_write(tmp_path, _with_item(text, "#9300"), entities), "BLOCK")


@pytest.mark.parametrize("pair", ["{box},#9200", "#9200,{box}"])
def test_a_solid_in_a_related_representation_is_rejected(tmp_path: Path, pair: str) -> None:
    text = _box_text(tmp_path)
    pair = pair.format(box=_instance(text, "ADVANCED_BREP_SHAPE_REPRESENTATION"))
    entities = (
        f"{_BLOCK}\n{_representation(text, '#9000,#9100')}\n"
        f"#9300 = SHAPE_REPRESENTATION_RELATIONSHIP('','',{pair});"
    )
    _assert_rejected(_write(tmp_path, text, entities), "BLOCK")


@pytest.mark.parametrize("replace_solid", [False, True])
def test_a_solid_in_a_component_of_an_assembly_is_rejected(
    tmp_path: Path, replace_solid: bool
) -> None:
    text = _with_item(_assembly_text(tmp_path), "#9100", replace_solid=replace_solid)
    _assert_rejected(_write(tmp_path, text, _BLOCK), "BLOCK")


@pytest.mark.parametrize("solid", ["#9100", "#9101"])
def test_a_solid_two_relationships_away_is_rejected_for_the_relationship(
    tmp_path: Path, solid: str
) -> None:
    # The box is related to #9201, and only that one to the representation with the extra solid.
    # OCCT takes one step only, so the reason is not the type of the solid (#2301).
    text = _box_text(tmp_path)
    box = _instance(text, "ADVANCED_BREP_SHAPE_REPRESENTATION")
    extra = _representation(text, f"#9000,{solid}")
    middle = _representation(text, "#9000").replace("#9200 =", "#9201 =")
    entities = (
        f"{_BLOCK}\n#9101 = MANIFOLD_SOLID_BREP('',{_instance(text, 'CLOSED_SHELL')});\n"
        f"{extra}\n{middle}\n"
        f"#9300 = SHAPE_REPRESENTATION_RELATIONSHIP('','',{box},#9201);\n"
        "#9301 = SHAPE_REPRESENTATION_RELATIONSHIP('','',#9201,#9200);"
    )
    with pytest.raises(StepError, match=r"behind entities .* first: SHAPE_REPRESENTATION_RELA"):
        read_step(_write(tmp_path, text, entities))


def test_many_unresolved_items_do_not_slow_the_read_down(tmp_path: Path) -> None:
    # 8000 such items took 47 s when each one searched the whole item list again.
    names = [f"#{number}" for number in range(10000, 18000)]
    entities = "\n".join(f"{name} = POINT_PATH('',$,(#9001,#9004));" for name in names)
    path = _write(tmp_path, _with_item(_box_text(tmp_path), ",".join(names)), entities)
    assert volume_m3(read_step(path, timeout_s=20.0)) == pytest.approx(
        BOX_VOLUME_M3, rel=VOLUME_RTOL
    )


def test_an_assembly_of_solids_occt_translates_reads(tmp_path: Path) -> None:
    _assert_reads(_write(tmp_path, _assembly_text(tmp_path)), 3 * BOX_VOLUME_M3)


@pytest.mark.parametrize("kind", ["SHAPE_REPRESENTATION", "DRAUGHTING_MODEL"])
def test_a_solid_no_product_uses_does_not_reject_the_file(tmp_path: Path, kind: str) -> None:
    text = _box_text(tmp_path)
    entities = f"{_BLOCK}\n{_representation(text, '#9000,#9100', kind)}"
    _assert_reads(_write(tmp_path, text, entities))


def test_a_solid_of_a_feature_does_not_reject_the_file(tmp_path: Path) -> None:
    # The block describes a SHAPE_ASPECT, such as a pocket, and not the part.
    text = _box_text(tmp_path)
    entities = (
        f"{_BLOCK}\n{_representation(text, '#9000,#9100')}\n"
        f"#9300 = SHAPE_ASPECT('','',{_instance(text, 'PRODUCT_DEFINITION_SHAPE')},.T.);\n"
        "#9301 = PROPERTY_DEFINITION('','',#9300);\n"
        "#9302 = SHAPE_DEFINITION_REPRESENTATION(#9301,#9200);"
    )
    _assert_reads(_write(tmp_path, text, entities))


def test_a_solid_outside_every_representation_does_not_reject_the_file(tmp_path: Path) -> None:
    _assert_reads(_write(tmp_path, _box_text(tmp_path), _BLOCK))


@pytest.mark.parametrize(
    "item",
    [
        "CARTESIAN_POINT('',(1.,1.,1.))",
        "AXIS2_PLACEMENT_3D('',#9001,#9002,#9003)",
        "CIRCLE('',#9000,3.)",
        "POLYLINE('',(#9001,#9004))",
        "PLANE('',#9000)",
        "GEOMETRIC_CURVE_SET('',(#9007))",
        "ANNOTATION_OCCURRENCE('',(),#9007)",
        "DESCRIPTIVE_REPRESENTATION_ITEM('a','b')",
        # OCCT has no class for these two and does not resolve them, as with a SWEPT_DISK_SOLID.
        "POINT_PATH('',$,(#9001,#9004))",
        "(CIRCLE(3.)CONIC(#9000)CURVE()GEOMETRIC_REPRESENTATION_ITEM()REPRESENTATION_ITEM(''))",
    ],
)
def test_an_item_that_is_no_solid_does_not_reject_the_file(tmp_path: Path, item: str) -> None:
    _assert_reads(_write(tmp_path, _with_item(_box_text(tmp_path), "#9100"), f"#9100 = {item};"))


@pytest.mark.parametrize("kind", ["MANIFOLD_SOLID_BREP", "FACETED_BREP"])
def test_a_second_solid_occt_translates_is_read(tmp_path: Path, kind: str) -> None:
    text = _box_text(tmp_path)
    solid = f"#9100 = {kind}('',{_instance(text, 'CLOSED_SHELL')});"
    _assert_reads(_write(tmp_path, _with_item(text, "#9100"), solid), 2 * BOX_VOLUME_M3)
