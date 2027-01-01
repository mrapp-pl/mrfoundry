"""The Part 21 reference scan that finds reference cycles before OCCT reads a file (#705).

OCCT recurses without end on an entity that references itself through its geometry, for
example an ``ORIENTED_EDGE`` that is its own edge element, and the interpreter dies of a stack
overflow. ``read_step`` finds such cycles in the text of the file first. The STEP files here
are a box written by :func:`write_step` to ``tmp_path``; no CAD files are committed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GProp import GProp_GProps
from OCP.STEPControl import STEPControl_Reader

from mrfoundry.cad import read_step, write_step
from mrfoundry.cad.step_damage import _parsed_model, _reference_cycle, _shape_reference_cycle
from mrfoundry.cad.step_entities import _instance_references

BOX_M = (0.1, 0.2, 0.3)


def _any(cycle: list[int]) -> bool:
    return True


def test_references_are_listed_per_instance_in_file_order() -> None:
    data = b"DATA;\n#5 = A('',#7,(#8,#9));\n#7 = B(#8);\n#8 = C();\n#9=D(#5);\nENDSEC;\n"
    assert _instance_references(data) == {5: [7, 8, 9], 7: [8], 8: [], 9: [5]}


def test_a_hash_inside_a_string_or_a_comment_is_no_reference() -> None:
    data = b"#1 = A('#2; it''s #3',/* #4; */#5);\n#5 = B('''#6''');\n"
    assert _instance_references(data) == {1: [5], 5: []}


def test_a_complex_instance_lists_the_references_of_all_its_parts() -> None:
    data = b"#1 = ( A(#2) B(#3) );\n#2 = C();\n#3 = D();\n"
    assert _instance_references(data) == {1: [2, 3], 2: [], 3: []}


def test_a_self_reference_is_a_cycle() -> None:
    assert _reference_cycle({1: [2], 2: [2]}, _any) == [2, 2]


def test_a_longer_cycle_is_found_with_its_members_in_order() -> None:
    assert _reference_cycle({1: [2], 2: [3], 3: [4], 4: [2]}, _any) == [2, 3, 4, 2]


def test_shared_entities_without_a_cycle_are_no_cycle() -> None:
    # A diamond: #4 is reached twice, which is sharing, not a cycle.
    assert _reference_cycle({1: [2, 3], 2: [4], 3: [4], 4: []}, _any) is None


def test_references_to_unknown_instances_are_ignored() -> None:
    assert _reference_cycle({1: [99]}, _any) is None


def test_an_unwanted_cycle_does_not_hide_a_wanted_one() -> None:
    references = {1: [1, 2], 2: [3], 3: [2]}
    assert _reference_cycle(references, lambda cycle: 2 in cycle) == [2, 3, 2]


def test_a_long_chain_does_not_exhaust_the_recursion_limit() -> None:
    length = 10 * sys.getrecursionlimit()
    references = {name: [name + 1] for name in range(1, length)}
    references[length] = [1]
    cycle = _reference_cycle(references, _any)
    assert cycle is not None
    assert len(cycle) == length + 1


def _box_file(tmp_path: Path) -> Path:
    path = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), path)
    return path


def test_the_box_has_no_reference_cycle(tmp_path: Path) -> None:
    references = _instance_references(_box_file(tmp_path).read_bytes())
    assert references
    assert _reference_cycle(references, _any) is None


def test_a_cycle_outside_the_geometry_does_not_reject_the_file(tmp_path: Path) -> None:
    # A cycle between two entities that are not geometry (an extra pair of descriptive
    # representation items): OCCT does not follow it when it builds the shape.
    path = _box_file(tmp_path)
    text = path.read_text(encoding="latin-1")
    extra = (
        "#9001 = DESCRIPTIVE_REPRESENTATION_ITEM('a',#9002);\n"
        "#9002 = DESCRIPTIVE_REPRESENTATION_ITEM('b',#9001);\n"
    )
    text = text.replace("ENDSEC;\nEND-ISO-10303-21;", extra + "ENDSEC;\nEND-ISO-10303-21;")
    assert extra in text
    path.write_text(text, encoding="latin-1", newline="")
    assert _reference_cycle(_instance_references(path.read_bytes()), _any) is not None
    assert not read_step(path).IsNull()


def test_a_self_referencing_curve_is_reported_with_its_entity_type(tmp_path: Path) -> None:
    # The surface curve #264 becomes its own 3D curve. The cycle is checked on the parsed
    # model only, without read_step, so a regression cannot crash pytest here; the full read
    # of this input runs in a worker in test_step_fuzz.py.
    path = _box_file(tmp_path)
    text = path.read_text(encoding="latin-1")
    curve = "#264 = SURFACE_CURVE('',#265,"
    assert curve in text
    path.write_text(text.replace(curve, "#264 = SURFACE_CURVE('',#264,", 1), "latin-1")
    model = _parsed_model(STEPControl_Reader(), path)
    assert model is not None
    assert _shape_reference_cycle(path, model) == (
        "reference cycle #264 (StepGeom_SurfaceCurve) -> #264 (StepGeom_SurfaceCurve)"
    )


# A property as in the file of #3089: the REPRESENTATION lists itself as its item.
# In the box file, #4 is the PRODUCT_DEFINITION_SHAPE, #10 the shape representation, #11 its
# placement and #345 its context.
DENSITY = "#9001 = REPRESENTATION('density',(#9001),#345);\n"
PROPERTY = (
    "#9002 = PROPERTY_DEFINITION('density','',#4);\n"
    "#9003 = PROPERTY_DEFINITION_REPRESENTATION(#9002,#9001);\n"
)
DENSITY_CYCLE = "reference cycle #9001 (StepRepr_Representation) -> #9001 (StepRepr_Representation)"


def _box_with(tmp_path: Path, extra: str, replace: tuple[str, str] | None = None) -> Path:
    """The box file with the entities ``extra`` at its end and one text replaced."""
    path = _box_file(tmp_path)
    text = path.read_text(encoding="latin-1")
    for entity in (
        "#4 = PRODUCT_DEFINITION_SHAPE(",
        "#10 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15),#345);",
        "#11 = AXIS2_PLACEMENT_3D(",
        "#345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3)",
    ):
        assert entity in text
    if replace is not None:
        assert text.count(replace[0]) == 1
        text = text.replace(*replace)
    end = "ENDSEC;\nEND-ISO-10303-21;"
    assert text.count(end) == 1
    path.write_text(text.replace(end, extra + end), encoding="latin-1", newline="")
    return path


def _cycle_of(path: Path) -> str | None:
    """The cycle found on the parsed model only, so a regression cannot crash pytest."""
    model = _parsed_model(STEPControl_Reader(), path)
    assert model is not None
    return _shape_reference_cycle(path, model)


def test_a_property_that_lists_itself_does_not_reject_the_file(tmp_path: Path) -> None:
    path = _box_with(tmp_path, DENSITY + PROPERTY)
    assert _reference_cycle(_instance_references(path.read_bytes()), _any) == [9001, 9001]
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(read_step(path), properties)
    assert properties.Mass() == pytest.approx(BOX_M[0] * BOX_M[1] * BOX_M[2], rel=1e-9)


@pytest.mark.parametrize(
    ("extra", "replace", "cycle"),
    [
        pytest.param(
            "",
            ("SURFACE_CURVE('',#265,", "SURFACE_CURVE('',#264,"),
            "reference cycle #264 (StepGeom_SurfaceCurve) -> #264 (StepGeom_SurfaceCurve)",
            id="surface-curve",
        ),
        pytest.param(
            "#9010 = ORIENTED_EDGE('',*,*,#9010,.T.);\n",
            None,
            "reference cycle #9010 (StepShape_OrientedEdge) -> #9010 (StepShape_OrientedEdge)",
            id="oriented-edge",
        ),
        pytest.param(
            "#9010 = REPRESENTATION_MAP(#11,#10);\n#9011 = MAPPED_ITEM('',#9010,#11);\n",
            ("(#11,#15),#345)", "(#11,#15,#9011),#345)"),
            "reference cycle #10 (StepShape_AdvancedBrepShapeRepresentation) -> "
            "#9011 (StepRepr_MappedItem) -> #9010 (StepRepr_RepresentationMap) -> "
            "#10 (StepShape_AdvancedBrepShapeRepresentation)",
            id="mapped-item",
        ),
    ],
)
@pytest.mark.parametrize("density_first", [True, False])
def test_a_property_that_lists_itself_does_not_hide_a_cycle_occt_crashes_on(
    tmp_path: Path, extra: str, replace: tuple[str, str] | None, cycle: str, density_first: bool
) -> None:
    path = _box_with(tmp_path, extra + PROPERTY + ("" if density_first else DENSITY), replace)
    if density_first:
        text = path.read_text(encoding="latin-1")
        assert text.count("DATA;\n") == 1
        text = text.replace("DATA;\n", "DATA;\n" + DENSITY)
        path.write_text(text, encoding="latin-1", newline="")
    assert _cycle_of(path) == cycle


def test_a_second_cycle_through_the_same_property_is_still_found(tmp_path: Path) -> None:
    density = "#9001 = REPRESENTATION('density',(#9001,#9004),#345);\n"
    back = "#9004 = PROPERTY_DEFINITION_REPRESENTATION(#9002,#9001);\n"
    cycle = _cycle_of(_box_with(tmp_path, density + PROPERTY + back))
    assert cycle is not None
    assert "#9004" in cycle


@pytest.mark.parametrize(
    "user",
    [
        "#9004 = SHAPE_DEFINITION_REPRESENTATION(#4,#9001);\n",
        "#9004 = SHAPE_REPRESENTATION_RELATIONSHIP('','',#10,#9001);\n",
        "#9004 = REPRESENTATION_MAP(#11,#9001);\n",
    ],
    ids=["shape-definition", "relationship", "map"],
)
def test_a_representation_a_shape_uses_may_not_list_itself(tmp_path: Path, user: str) -> None:
    assert _cycle_of(_box_with(tmp_path, DENSITY + PROPERTY + user)) == DENSITY_CYCLE


@pytest.mark.parametrize(
    "entity",
    [
        "#9001 = SHAPE_REPRESENTATION('',(#9001),#345);\n",
        "#9001 = REPRESENTATION('density',(),#9001);\n",
        "#9001 = REPRESENTATION('density',(#9001),#9001);\n",
    ],
    ids=["shape-representation", "context", "item-and-context"],
)
def test_other_representations_that_refer_to_themselves_are_refused(
    tmp_path: Path, entity: str
) -> None:
    cycle = _cycle_of(_box_with(tmp_path, entity + PROPERTY))
    assert cycle is not None
    assert cycle.startswith("reference cycle #9001 ")
