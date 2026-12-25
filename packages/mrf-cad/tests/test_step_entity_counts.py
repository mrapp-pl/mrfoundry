"""STEP files whose text and OCCT's model can have a different number of entities (#2657).

The searches for lost solids pair the k-th entity in the text with entity k of OCCT's model. When
the counts differ they find nothing. Here each file has a solid that OCCT leaves out, so it must
be refused whatever else is in it. A file written twice has equal counts, but each entity gets its
references twice.

The parts are fictitious boxes written by :func:`write_step`, with entities added to the text in
``tmp_path``. No CAD files are committed.
"""

import re
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import StepError, read_step, write_step

BOX_M = (0.06, 0.05, 0.08)

_END = "ENDSEC;\nEND-ISO-10303-21;\n"
_POINT = "CARTESIAN_POINT('',(1.,2.,3.));"

_AXES = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
"""


def _with(text: str, entities: str) -> str:
    assert text.count(_END) == 1
    return text.replace(_END, f"{entities}\n{_END}")


def _box(tmp_path: Path) -> tuple[str, str, str]:
    """The text of a box, its shape representation and the context of that."""
    source = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    found = re.search(r"(#\d+) = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\([^)]*\),(#\d+)\)", text)
    assert found is not None, "write_step changed the layout this test edits"
    return text, found[1], found[2]


def _solid_behind_two_relationships(tmp_path: Path) -> str:
    """Found by ``distant_solids`` in the graph of ``step_shape_graph``."""
    text, box, context = _box(tmp_path)
    shell = re.search(r"(#\d+) = CLOSED_SHELL\(", text)
    assert shell is not None
    return _with(
        text,
        f"{_AXES}#9100 = MANIFOLD_SOLID_BREP('',{shell[1]});\n"
        f"#9200 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#9000,#9100),{context});\n"
        f"#9201 = SHAPE_REPRESENTATION('',(#9000),{context});\n"
        f"#9300 = SHAPE_REPRESENTATION_RELATIONSHIP('','',{box},#9201);\n"
        "#9301 = SHAPE_REPRESENTATION_RELATIONSHIP('','',#9201,#9200);",
    )


def _with_item(tmp_path: Path, solid: str) -> str:
    text, box, _context = _box(tmp_path)
    start = f"{box} = ADVANCED_BREP_SHAPE_REPRESENTATION('',("
    assert text.count(start) == 1
    return _with(text.replace(start, f"{start}#9100,"), f"{_AXES}#9100 = {solid};")


def _solid_without_an_occt_class(tmp_path: Path) -> str:
    """Found by ``_unresolved_solids`` in ``step_dropped_solids``."""
    return _with_item(tmp_path, "ELLIPSOID('',#9000,3.,4.,5.)")


def _block(tmp_path: Path) -> str:
    """Found by ``_dropped_solids`` without the text."""
    return _with_item(tmp_path, "BLOCK('',#9000,40.,40.,40.)")


# What each file gets in addition. OCCT does not count an entity ``#0``, and stops at the end mark.
_ADDITIONS: dict[str, Callable[[str], str]] = {
    "nothing": lambda text: text,
    "zero-first": lambda text: text.replace("\nDATA;\n", f"\nDATA;\n#0 = {_POINT}\n", 1),
    "zero-last": lambda text: _with(text, f"#0 = {_POINT}"),
    # OCCT reads this as ``#0`` too, but not on Windows, where the solid is found.
    "zero-as-2-to-the-32": lambda text: _with(text, f"#4294967296 = {_POINT}"),
    "entity-after-the-end": lambda text: f"{text}#9900 = {_POINT}\n",
    "file-written-twice": lambda text: text + text,
    # OCCT's parser reports each of these.
    "number-used-twice": lambda text: _with(text, f"#9900 = {_POINT}\n#9900 = {_POINT}"),
    "empty-complex-entity": lambda text: _with(text, "#9900 = ();"),
    "entity-without-a-type": lambda text: _with(text, "#9900 = #9000;"),
    "form-feed-before-the-type": lambda text: _with(text, f"#9900 = \f{_POINT}"),
    "entity-in-the-header": lambda text: text.replace("ENDSEC;", f"#9900 = {_POINT}\nENDSEC;", 1),
}

_PARTS = {
    "relationships": _solid_behind_two_relationships,
    "no-class": _solid_without_an_occt_class,
    "block": _block,
}

# Read without the solid and without a message. The PR that corrects this removes them.
_READ_WITHOUT_THE_SOLID = {
    ("relationships", "zero-first"),
    ("relationships", "zero-last"),
    ("relationships", "entity-after-the-end"),
    ("relationships", "file-written-twice"),
    ("no-class", "zero-first"),
    ("no-class", "zero-last"),
    ("no-class", "entity-after-the-end"),
    # OCCT also damages the entity before ``#0``, here the block.
    ("block", "zero-last"),
}
if sys.platform != "win32":
    _READ_WITHOUT_THE_SOLID |= {(part, "zero-as-2-to-the-32") for part in _PARTS}


def _cases() -> list[object]:
    known = pytest.mark.xfail(
        strict=True, raises=pytest.fail.Exception, reason="read without a solid (#2731)"
    )
    return [
        pytest.param(
            part,
            addition,
            marks=[known] if (part, addition) in _READ_WITHOUT_THE_SOLID else [],
            id=f"{part}-{addition}",
        )
        for part in _PARTS
        for addition in _ADDITIONS
    ]


@pytest.mark.parametrize(("part", "addition"), _cases())
def test_a_file_with_a_lost_solid_is_refused_whatever_else_it_holds(
    part: str, addition: str, tmp_path: Path
) -> None:
    text = _PARTS[part](tmp_path)
    changed = _ADDITIONS[addition](text)
    assert (changed == text) is (addition == "nothing")
    path = tmp_path / "part.step"
    path.write_text(changed, encoding="latin-1", newline="")

    # Not a reader process that failed, which is a StepError too.
    with pytest.raises(StepError, match=r"^STEP file has "):
        read_step(path)
