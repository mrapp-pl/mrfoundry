"""STEP files whose text has other entities than the model OCCT reads (#2731).

OCCT stops at ``END-ISO-10303-21;``, does not count an entity ``#0``, and misses the end of a
string that a comment follows. The search for the solids OCCT leaves out compares the text with
the model, and it found nothing when the two did not agree, so a solid was missing without a
message. Every STEP file here is a fictitious box written by :func:`write_step`, with entities
added to its text in ``tmp_path``. No CAD files are committed.
"""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.cad.step_entities import _checked_references, _instance_references
from mrfoundry.geometry.model_readers import ModelImportError

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]

END = "END-ISO-10303-21;"
BREP = "ADVANCED_BREP_SHAPE_REPRESENTATION"
SRR = "SHAPE_REPRESENTATION_RELATIONSHIP"

_AXES = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
"""


def _point(name: str) -> str:
    return f"{name} = CARTESIAN_POINT('',(1.,2.,3.));\n"


def _found(pattern: str, text: str) -> re.Match[str]:
    match = re.search(pattern, text)
    assert match is not None, "OCCT changed the layout this test edits"
    return match


def _first(text: str, entities: str) -> str:
    """``text`` with ``entities`` at the start of its data section."""
    assert text.count("\nDATA;\n") == 1
    return text.replace("\nDATA;\n", f"\nDATA;\n{entities}")


def _last(text: str, entities: str) -> str:
    """``text`` with ``entities`` at the end of its data section."""
    end = f"ENDSEC;\n{END}"
    assert text.count(end) == 1
    return text.replace(end, f"{entities}{end}")


@pytest.fixture(scope="module")
def box_text(tmp_path_factory: pytest.TempPathFactory) -> str:
    source = tmp_path_factory.mktemp("box") / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    return source.read_text(encoding="latin-1")


def _with_item(text: str, item: str) -> str:
    """``text`` with entity #9100 as one more item of the representation of the box."""
    found = _found(rf"{BREP}\('',\(#\d+,#\d+", text)
    return _last(text.replace(found[0], f"{found[0]},#9100"), f"{_AXES}#9100 = {item};\n")


def _behind_a_chain(text: str) -> str:
    """``text`` with a second solid that two relationships in a row tie to the box."""
    found = _found(rf"(#\d+) = {BREP}\('',\([^)]*\),(#\d+)\)", text)
    shell = _found(r"(#\d+) = CLOSED_SHELL\(", text)[1]
    return _last(
        text,
        f"{_AXES}#9100 = MANIFOLD_SOLID_BREP('',{shell});\n"
        f"#9200 = {BREP}('',(#9000,#9100),{found[2]});\n"
        f"#9201 = SHAPE_REPRESENTATION('',(#9000),{found[2]});\n"
        f"#9300 = {SRR}('','',{found[1]},#9201);\n#9301 = {SRR}('','',#9201,#9200);\n",
    )


def _unresolved(text: str) -> str:
    face = _found(r"(#\d+) = ADVANCED_FACE\(", text)[1]
    return _with_item(text, f"THICKENED_FACE_SOLID('',{face},2.,0.)")


def _block(text: str) -> str:
    return _with_item(text, "BLOCK('',#9000,40.,40.,40.)")


# The box with a second solid that OCCT leaves out.
_LOST_SOLIDS: dict[str, Callable[[str], str]] = {
    "chain": _behind_a_chain,
    "unresolved": _unresolved,
    "block": _block,
}

# What made the text of the file and the model of OCCT disagree.
_ADDITIONS: dict[str, Callable[[str], str]] = {
    "nothing": lambda text: text,
    "zero-last": lambda text: _last(text, _point("#0")),
    "zero-first": lambda text: _first(text, _point("#0")),
    "wraps-to-zero": lambda text: _last(text, _point("#4294967296")),
    "entity-after-end": lambda text: text + _point("#9500"),
    "file-twice": lambda text: text + text,
    "comment-after-string": lambda text: _last(
        text, _point("#9500").replace("''", "'a'/* b */") + _point("#9501")
    ),
}


@pytest.mark.parametrize("addition", _ADDITIONS.values(), ids=_ADDITIONS.keys())
@pytest.mark.parametrize("lost_solid", _LOST_SOLIDS.values(), ids=_LOST_SOLIDS.keys())
def test_a_lost_solid_is_refused(
    box_text: str,
    lost_solid: Callable[[str], str],
    addition: Callable[[str], str],
    tmp_path: Path,
) -> None:
    path = tmp_path / "part.step"
    path.write_text(addition(lost_solid(box_text)), encoding="latin-1")
    with pytest.raises(StepError, match=r"the geometry (would|could) be incomplete"):
        read_step(path)


def test_a_lost_solid_behind_a_name_that_wraps_is_refused(box_text: str, tmp_path: Path) -> None:
    # OCCT takes #4294976497 for #9201, so the counts agree and the chain has a gap in the text.
    text = _behind_a_chain(box_text).replace("#9201", f"#{2**32 + 9201}", 1)
    path = tmp_path / "part.step"
    path.write_text(text, encoding="latin-1")
    with pytest.raises(StepError, match=r"entity names OCCT cannot use \(1 found, first: #42949"):
        read_step(path)


@pytest.mark.parametrize(
    "change",
    [
        lambda text: text + _point("#9500"),
        lambda text: text + text,
        lambda text: text.replace(END, END.lower()) + _point("#9500"),
        lambda text: text + "it's /* " + _point("#9500"),
        lambda text: _last(text, _point("#9500").replace("''", f"'{END}'") + _point("#9501")),
        lambda text: _last(text, f"/* {END} */\n{_point('#9500')}"),
        lambda text: _last(text, _point("#9500").replace("''", "'it's'") + _point("#9501")),
        lambda text: _last(text, _point("#9500").replace("''", "'a; #7 = b'")),
        lambda text: _last(text, _point("#2147483647")),
    ],
    ids=[
        "entity-after-end",
        "file-twice",
        "end-in-lower-case",
        "open-text-after-end",
        "end-in-a-string",
        "end-in-a-comment",
        "apostrophe-not-doubled",
        "entity-in-a-string",
        "largest-name",
    ],
)
def test_a_file_that_is_complete_for_occt_reads(
    box_text: str, change: Callable[[str], str], tmp_path: Path
) -> None:
    path = tmp_path / "part.step"
    path.write_text(change(box_text), encoding="latin-1")
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


def test_an_entity_zero_is_refused_with_that_reason(box_text: str, tmp_path: Path) -> None:
    path = tmp_path / "part.step"
    path.write_text(_last(box_text, _point("#0")), encoding="latin-1")
    with pytest.raises(StepError) as caught:
        read_step(path)
    assert str(caught.value) == (
        "STEP file has entity names OCCT cannot use (1 found, first: #0); names go from #1 to "
        "#2147483647, and the geometry could be incomplete, so export the model again from CAD: "
        f"{path}"
    )
    with pytest.raises(ModelImportError, match="entity names OCCT cannot use"):
        StepReader().read(path, None)


def test_a_different_number_of_entities_is_refused_with_both_numbers(
    box_text: str, tmp_path: Path
) -> None:
    count = len(_instance_references(box_text.encode("latin-1")))
    path = tmp_path / "part.step"
    path.write_text(_ADDITIONS["comment-after-string"](box_text), encoding="latin-1")
    with pytest.raises(StepError) as caught:
        read_step(path)
    assert str(caught.value) == (
        f"STEP file has {count + 2} entities, but OCCT read {count + 1}; the geometry could be "
        f"incomplete, so export the model again from CAD: {path}"
    )


def test_checked_references_are_those_of_the_text(tmp_path: Path) -> None:
    path = tmp_path / "part.step"
    path.write_bytes(b"#5 = A(#7);\n#7 = B();\n")
    assert _checked_references(path, 2) == {5: [7], 7: []}
    with pytest.raises(StepError, match="has 2 entities, but OCCT read 3"):
        _checked_references(path, 3)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"#1=A(#2);\n#2=B();\nEND-ISO-10303-21;\n#1=A(#2);\n#3=C();", {1: [2], 2: []}),
        (b"#1=A();\nend-iso;\n#3=C();", {1: []}),
        (b"#1=A('END-ISO-10303-21;',#2);\n#2=B();", {1: [2], 2: []}),
        (b"/* END-ISO-10303-21; */#2=B();", {2: []}),
        (b"#1=A('it's; END-ISO;' ,#2);\n#2=B('');", {1: [2], 2: []}),
        # OCCT misses the end of the first string, and #2 becomes a part of it.
        (b"#1=A('a'/**/,#3);\n#2=B('b');\n#3=C(#1);", {1: [], 3: [1], 2: []}),
    ],
)
def test_references_end_where_occt_stops(data: bytes, expected: dict[int, list[int]]) -> None:
    references = _instance_references(data)
    assert references == expected
    assert list(references) == list(expected)


@pytest.mark.parametrize("text", [b"'", b"'a' ", b"';#5=", b"/* ", b"END-ISO-"])
def test_repeated_text_does_not_stall_the_scan(text: bytes) -> None:
    # A search that starts again at each repetition takes minutes.
    assert _instance_references(b"#5=A(" + text * 40_000) == {5: []}
