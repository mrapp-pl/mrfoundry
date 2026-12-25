"""Bodies and assemblies whose representation context has no units (#2295).

OCCT dropped the component of an assembly without a message when it did not resolve the context
of the component, for example the complex entity ``( GEOMETRIC_REPRESENTATION_CONTEXT(3)
REPRESENTATION_CONTEXT(...) )``. It read the positions in such an assembly as meters.

Every file is written by :func:`write_step` in ``tmp_path`` and edited there as text. The
part is fictitious: a 60 mm cube at the origin and a 40 mm cube at x = 100 mm.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone
from OCP.gp import gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import StepReader, read_step, read_step_with_unit, write_step
from mrfoundry.geometry.surface_mesh import ImportWarningCode

RTOL = 1e-6
# The volume and the x coordinate of the center of mass of each cube, in SI units.
LARGE = (0.06**3, 0.03)
SMALL = (0.04**3, 0.12)
# The same cubes with their own numbers read as meters. The small one is placed 100 mm away.
LARGE_IN_METERS = (60.0**3, 30.0)
SMALL_IN_METERS = (40.0**3, 20.1)

# The contexts of the file in file order.
ROOT, LARGE_BODY, SMALL_BODY = 0, 1, 2

_CONTEXT_3D = re.compile(r"= \( GEOMETRIC_REPRESENTATION_CONTEXT\(3\)[^;]*;")
_FORMS = {
    "complex": "= ( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
    "REPRESENTATION_CONTEXT('Context #1','3D Context') );",
    "simple": "= GEOMETRIC_REPRESENTATION_CONTEXT('Context #1','3D Context',3);",
}
# The context keeps its angle units and loses the length unit. OCCT reads it as meters.
_NO_LENGTH = "no length"
_ALL_FORMS = pytest.mark.parametrize("form", [*_FORMS, _NO_LENGTH])


def _without_units(text: str, contexts: set[int], form: str) -> str:
    """Replace the 3D contexts with these positions in the file by one without a length unit."""
    found = list(_CONTEXT_3D.finditer(text))
    assert contexts <= set(range(len(found)))
    for position in sorted(contexts, reverse=True):
        match = found[position]
        if form == _NO_LENGTH:
            new, count = re.subn(r"\(\s*\(#\d+,(#\d+,#\d+)\)\)", r"((\1))", match[0])
            assert count == 1
        else:
            new = _FORMS[form]
        text = text[: match.start()] + new + text[match.end() :]
    return text


def _written(tmp_path: Path, shape: TopoDS_Shape) -> str:
    source = tmp_path / "source.step"
    write_step(shape, source)
    return source.read_text(encoding="latin-1")


def _saved(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "part.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _two_bodies(tmp_path: Path, contexts: set[int], form: str = "complex") -> Path:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, BRepPrimAPI_MakeBox(0.06, 0.06, 0.06).Shape())
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(0.1, 0.0, 0.0))
    small = BRepPrimAPI_MakeBox(0.04, 0.04, 0.04).Shape()
    builder.Add(compound, BRepBuilderAPI_Transform(small, shift).Shape())
    text = _written(tmp_path, compound)
    assert len(_CONTEXT_3D.findall(text)) == 3
    return _saved(tmp_path, _without_units(text, contexts, form))


def _solids(shape: TopoDS_Shape) -> list[tuple[float, float]]:
    """The volume and the x coordinate of the center of mass of each solid."""
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_ShapeEnum.TopAbs_SOLID)
    while explorer.More():
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(explorer.Current(), properties)
        found.append((properties.Mass(), properties.CentreOfMass().X()))
        explorer.Next()
    return found


def _assert_solids(shape: TopoDS_Shape, *expected: tuple[float, float]) -> None:
    solids = _solids(shape)
    assert len(solids) == len(expected)
    for solid, wanted in zip(solids, expected, strict=True):
        assert solid == pytest.approx(wanted, rel=RTOL)


def _unit_messages(path: Path) -> list[str]:
    warnings = StepReader().read(path, None).warnings
    return [w.message for w in warnings if w.code == ImportWarningCode.UNIT_UNKNOWN]


def test_a_file_with_units_in_every_context_reads_without_a_warning(tmp_path: Path) -> None:
    path = _two_bodies(tmp_path, set())
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, LARGE, SMALL)
    assert (unit.name, unit.declared, unit.partly_declared) == ("mm", True, False)
    assert not unit.partly_in_meters
    assert _unit_messages(path) == []


@_ALL_FORMS
@pytest.mark.parametrize(
    ("contexts", "expected"),
    [
        ({LARGE_BODY}, (LARGE_IN_METERS, SMALL)),
        ({SMALL_BODY}, (LARGE, SMALL_IN_METERS)),
        ({LARGE_BODY, SMALL_BODY}, (LARGE_IN_METERS, SMALL_IN_METERS)),
    ],
    ids=["large", "small", "both"],
)
def test_a_body_without_units_is_read_as_meters_with_a_warning(
    tmp_path: Path, form: str, contexts: set[int], expected: tuple[tuple[float, float], ...]
) -> None:
    path = _two_bodies(tmp_path, contexts, form)
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, *expected)
    assert unit.partly_declared
    assert unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "read as meters" in message


@_ALL_FORMS
@pytest.mark.parametrize(("unit_name", "scale"), [(None, 1.0), ("in", 25.4)])
def test_an_assembly_without_any_unit_is_read_in_the_assumed_unit(
    tmp_path: Path, form: str, unit_name: str | None, scale: float
) -> None:
    path = _two_bodies(tmp_path, {ROOT, LARGE_BODY, SMALL_BODY}, form)
    shape, unit = read_step_with_unit(path, assumed_unit=unit_name)
    _assert_solids(shape, *((v * scale**3, x * scale) for v, x in (LARGE, SMALL)))
    assert (unit.name, unit.declared) == (unit_name or "mm", False)
    assert not unit.partly_in_meters


def _assert_read_in_the_unit_of_the_parts(path: Path) -> None:
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, LARGE, SMALL)
    assert unit.partly_declared
    assert not unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "some parts only" in message
    assert "meters" not in message
    assert "'mm' is reported" in message


@pytest.mark.parametrize("form", _FORMS)
def test_an_assembly_root_without_units_keeps_the_positions_of_its_parts(
    tmp_path: Path, form: str
) -> None:
    # Before, the small cube was 100 m away, or the warning said "read as meters" wrongly.
    _assert_read_in_the_unit_of_the_parts(_two_bodies(tmp_path, {ROOT}, form))


@pytest.mark.parametrize("form", _FORMS)
def test_a_point_in_an_assembly_root_without_units_changes_nothing(
    tmp_path: Path, form: str
) -> None:
    path = _two_bodies(tmp_path, {ROOT}, form)
    text = path.read_text(encoding="latin-1")
    root = "SHAPE_REPRESENTATION('',(#11,#15,#19),"
    assert text.count(root) == 1
    text = text.replace(root, "SHAPE_REPRESENTATION('',(#11,#15,#19,#9001),")
    text = text.replace(
        "ENDSEC;\nEND-ISO", "#9001 = CARTESIAN_POINT('',(1.,2.,3.));\nENDSEC;\nEND-ISO"
    )
    _assert_read_in_the_unit_of_the_parts(_saved(tmp_path, text))


def test_positions_read_as_meters_get_the_warning_about_meters(tmp_path: Path) -> None:
    path = _two_bodies(tmp_path, {ROOT}, _NO_LENGTH)
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, LARGE, (SMALL[0], 100.02))
    assert unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "read as meters" in message


@pytest.mark.parametrize("form", _FORMS)
def test_a_position_is_in_meters_when_neither_end_of_the_placement_has_a_unit(
    tmp_path: Path, form: str
) -> None:
    # The placement names a representation of the small cube that holds only its origin and has
    # no unit; the representation with its solid is related to it and is in millimeters.
    text = _two_bodies(tmp_path, {ROOT}, form).read_text(encoding="latin-1")
    text, count = re.subn(
        r"#385 = (ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#11,#386\),#716\);)",
        r"#9001 = \1\n#385 = SHAPE_REPRESENTATION('',(#11),#9002);\n"
        rf"#9002 {_FORMS[form]}\n"
        r"#9003 = SHAPE_REPRESENTATION_RELATIONSHIP('','',#385,#9001);",
        text,
    )
    assert count == 1
    path = _saved(tmp_path, text)
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, LARGE, (SMALL[0], 100.02))
    assert unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "read as meters" in message


def _mapped_body(tmp_path: Path, form: str, extra: str = "") -> Path:
    """The 60 mm cube without units, placed at x = 100 mm by a representation in millimeters."""
    text = _written(tmp_path, BRepPrimAPI_MakeBox(0.06, 0.06, 0.06).Shape())
    text, count = re.subn(
        r"#(\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#11,(#\d+)\),(#\d+)\);",
        r"#\1 = SHAPE_REPRESENTATION('',(#11,#9001),\3);\n"
        r"#9001 = MAPPED_ITEM('',#9002,#9003);\n"
        r"#9002 = REPRESENTATION_MAP(#11,#9005);\n"
        r"#9003 = AXIS2_PLACEMENT_3D('',#9004,#13,#14);\n"
        r"#9004 = CARTESIAN_POINT('',(100.,0.,0.));\n"
        r"#9005 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,\2),#9006);\n"
        rf"#9006 {_FORMS[form]}",
        text,
    )
    assert count == 1
    return _saved(tmp_path, text.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO"))


@pytest.mark.parametrize("form", _FORMS)
def test_a_mapped_body_without_units_is_read_in_the_unit_of_the_shape_that_places_it(
    tmp_path: Path, form: str
) -> None:
    path = _mapped_body(tmp_path, form)
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, (LARGE[0], 0.13))
    assert unit.partly_declared
    assert not unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "meters" not in message


def _nested(path: Path, levels: int, context: str = "#9006", extra: str = "") -> Path:
    """The file of :func:`_mapped_body` with more representations between the cube and the outer
    one, each with a mapped item of the one before."""
    entities, inner = "", "#9005"
    for level in range(levels):
        item, source, shape = (9100 + 10 * level + part for part in range(3))
        entities += (
            f"#{item} = MAPPED_ITEM('',#{source},#11);\n"
            f"#{source} = REPRESENTATION_MAP(#11,{inner});\n"
            f"#{shape} = SHAPE_REPRESENTATION('',(#11,#{item}),{context});\n"
        )
        inner = f"#{shape}"
    text = path.read_text(encoding="latin-1")
    source_of_outer = "#9002 = REPRESENTATION_MAP(#11,#9005);"
    assert text.count(source_of_outer) == 1
    text = text.replace(source_of_outer, f"#9002 = REPRESENTATION_MAP(#11,{inner});")
    return _with_entities(_saved(path.parent, text), entities + extra)


@pytest.mark.parametrize("levels", [1, 3])
@pytest.mark.parametrize("form", _FORMS)
def test_a_body_mapped_through_shapes_without_units_is_read_in_the_unit_of_the_outer_one(
    tmp_path: Path, form: str, levels: int
) -> None:
    shape, unit = read_step_with_unit(_nested(_mapped_body(tmp_path, form), levels))
    _assert_solids(shape, (LARGE[0], 0.13))
    assert unit.partly_declared
    assert not unit.partly_in_meters


@pytest.mark.parametrize("form", _FORMS)
def test_a_body_mapped_on_two_ways_without_units_is_read_in_the_unit_of_the_outer_shape(
    tmp_path: Path, form: str
) -> None:
    """The two ways, #9102 and #9201, meet at #9205, which has no unit either."""
    path = _nested(
        _mapped_body(tmp_path, form),
        1,
        extra="#9200 = MAPPED_ITEM('',#9101,#9003);\n"
        "#9201 = SHAPE_REPRESENTATION('',(#11,#9200),#9006);\n"
        "#9202 = REPRESENTATION_MAP(#11,#9201);\n"
        "#9203 = MAPPED_ITEM('',#9202,#11);\n"
        "#9204 = MAPPED_ITEM('',#9206,#11);\n"
        "#9205 = SHAPE_REPRESENTATION('',(#11,#9203,#9204),#9006);\n"
        "#9206 = REPRESENTATION_MAP(#11,#9102);\n",
    )
    text = path.read_text(encoding="latin-1")
    source_of_outer = "#9002 = REPRESENTATION_MAP(#11,#9102);"
    assert text.count(source_of_outer) == 1
    text = text.replace(source_of_outer, "#9002 = REPRESENTATION_MAP(#11,#9205);")
    path = _saved(tmp_path, text)

    shape, unit = read_step_with_unit(path)

    _assert_solids(shape, (LARGE[0], 0.23), (LARGE[0], 0.13))
    assert not unit.partly_in_meters


@pytest.mark.parametrize("form", _FORMS)
def test_a_body_mapped_through_a_shape_with_units_but_no_length_is_in_meters(
    tmp_path: Path, form: str
) -> None:
    path = _mapped_body(tmp_path, form)
    contexts = _CONTEXT_3D.findall(path.read_text(encoding="latin-1"))
    (context,) = (found for found in contexts if "UNIT" in found)
    no_length = _without_units(f"#9300 {context}\n", {0}, _NO_LENGTH)
    _assert_warns_about_meters(
        _nested(path, 1, context="#9300", extra=no_length), (LARGE_IN_METERS[0], 30.1)
    )


@pytest.mark.parametrize("form", _FORMS)
def test_an_unused_representation_does_not_change_the_unit_of_a_mapped_body(
    tmp_path: Path, form: str
) -> None:
    unused = (
        "#9010 = SHAPE_REPRESENTATION('',(#11,#9004,#9011),#9012);\n"
        "#9011 = MAPPED_ITEM('',#9002,#9003);\n"
        f"#9012 {_FORMS[form]}\n"
    )
    path = _mapped_body(tmp_path, form, unused)
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, (LARGE[0], 0.13))
    assert not unit.partly_in_meters


def _with_entities(path: Path, entities: str) -> Path:
    text = path.read_text(encoding="latin-1")
    assert text.count("ENDSEC;\nEND-ISO") == 1
    return _saved(path.parent, text.replace("ENDSEC;\nEND-ISO", entities + "ENDSEC;\nEND-ISO"))


def _assert_warns_about_meters(path: Path, *expected: tuple[float, float]) -> None:
    shape, unit = read_step_with_unit(path)
    _assert_solids(shape, *expected)
    assert unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "read as meters" in message


@pytest.mark.parametrize("form", _FORMS)
def test_a_component_without_units_that_is_mapped_too_is_read_as_meters(
    tmp_path: Path, form: str
) -> None:
    # OCCT builds the body once, as the component, and places that one again.
    path = _two_bodies(tmp_path, {LARGE_BODY}, form)
    text = path.read_text(encoding="latin-1")
    root = "SHAPE_REPRESENTATION('',(#11,#15,#19),"
    assert text.count(root) == 1
    _saved(tmp_path, text.replace(root, "SHAPE_REPRESENTATION('',(#11,#15,#19,#9001),"))
    path = _with_entities(
        path, "#9001 = MAPPED_ITEM('',#9002,#19);\n#9002 = REPRESENTATION_MAP(#11,#36);\n"
    )
    shape, unit = read_step_with_unit(path)
    assert sorted(volume for volume, _x in _solids(shape)) == pytest.approx(
        [SMALL[0], LARGE_IN_METERS[0], LARGE_IN_METERS[0]], rel=RTOL
    )
    assert unit.partly_in_meters
    (message,) = _unit_messages(path)
    assert "read as meters" in message


@pytest.mark.parametrize("form", _FORMS)
def test_a_body_mapped_into_a_component_without_units_is_read_as_meters(
    tmp_path: Path, form: str
) -> None:
    text = _two_bodies(tmp_path, {LARGE_BODY}, form).read_text(encoding="latin-1")
    # The first body is the large one. Its representation gets the solid through a mapped item.
    text, count = re.subn(
        r"#(\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#11,(#\d+)\),(#\d+)\);",
        r"#\1 = SHAPE_REPRESENTATION('',(#11,#9001),\3);\n"
        r"#9001 = MAPPED_ITEM('',#9002,#11);\n"
        r"#9002 = REPRESENTATION_MAP(#11,#9003);\n"
        r"#9003 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,\2),\3);",
        text,
        count=1,
    )
    assert count == 1
    _assert_warns_about_meters(_saved(tmp_path, text), LARGE_IN_METERS, SMALL)


_OPERATOR = (
    "#9050 = CARTESIAN_TRANSFORMATION_OPERATOR_3D('','',$,#9051,#9052,#9053,1.,#9054);\n"
    "#9051 = DIRECTION('',(1.,0.,0.));\n#9052 = DIRECTION('',(0.,1.,0.));\n"
    "#9053 = CARTESIAN_POINT('',(100.,0.,0.));\n#9054 = DIRECTION('',(0.,0.,1.));\n"
)


@pytest.mark.parametrize("form", _FORMS)
def test_a_position_given_by_an_operator_without_units_is_in_meters(
    tmp_path: Path, form: str
) -> None:
    path = _two_bodies(tmp_path, {ROOT}, form)
    text = path.read_text(encoding="latin-1")
    placement = "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#723)"
    assert text.count(placement) == 1
    _saved(tmp_path, text.replace(placement, placement.replace("#723", "#9050")))
    _assert_warns_about_meters(_with_entities(path, _OPERATOR), LARGE, (SMALL[0], 100.02))


@pytest.mark.parametrize("form", _FORMS)
def test_a_mapped_body_placed_by_an_operator_without_units_is_in_meters(
    tmp_path: Path, form: str
) -> None:
    # The body is in millimeters here, and the representation that places it has no unit.
    text = _mapped_body(tmp_path, "simple").read_text(encoding="latin-1")
    (context,) = _CONTEXT_3D.findall(text)
    text = text.replace(context, _FORMS[form]).replace(
        f"#9006 {_FORMS['simple']}", f"#9006 {context}"
    )
    text = text.replace("MAPPED_ITEM('',#9002,#9003)", "MAPPED_ITEM('',#9002,#9050)")
    _assert_warns_about_meters(
        _with_entities(_saved(tmp_path, text), _OPERATOR), (LARGE[0], 100.03)
    )


@pytest.mark.parametrize("form", _FORMS)
def test_an_unused_representation_of_a_used_body_is_not_read_as_meters(
    tmp_path: Path, form: str
) -> None:
    path = _with_entities(
        _two_bodies(tmp_path, set()),
        f"#9001 = SHAPE_REPRESENTATION('',(#11,#37),#9002);\n#9002 {_FORMS[form]}\n",
    )
    _assert_read_in_the_unit_of_the_parts(path)


@pytest.mark.parametrize("form", _FORMS)
def test_a_cone_without_units_keeps_its_angle(tmp_path: Path, form: str) -> None:
    # The angle of a cone is a number in the file too: without a unit it is in radians.
    cone = BRepPrimAPI_MakeCone(0.05, 0.02, 0.06).Shape()
    path = _saved(tmp_path, _without_units(_written(tmp_path, cone), {0}, form))
    _assert_solids(read_step(path), *_solids(cone))
