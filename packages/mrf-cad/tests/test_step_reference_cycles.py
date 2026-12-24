"""The Part 21 reference scan that finds reference cycles before OCCT reads a file (#705).

OCCT recurses without end on an entity that references itself through its geometry, for
example an ``ORIENTED_EDGE`` that is its own edge element, and the interpreter dies of a stack
overflow. ``read_step`` finds such cycles in the text of the file first. The STEP files here
are a box written by :func:`write_step` to ``tmp_path``; no CAD files are committed.
"""

from __future__ import annotations

import sys
from pathlib import Path

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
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
