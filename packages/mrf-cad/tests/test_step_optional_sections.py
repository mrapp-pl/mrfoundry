"""A STEP file with an ``ANCHOR`` or a ``REFERENCE`` section is not a damaged file (#2293).

The third edition of ISO 10303-21 allows both sections between the header and the data. OCCT's
parser records a syntax error for them. Every STEP file here is a fictitious part written by
:func:`write_step`, with sections added to its text in ``tmp_path``. No CAD files are committed.
"""

import os
import re
import sys
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import StepError, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.cad.step_entities import _instance_references
from mrfoundry.cad.step_sections import _outside_references, _without_optional_sections

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]

ANCHOR = "ANCHOR;\n<body>=#15;\nENDSEC;\n"
UNUSED_REFERENCE = "REFERENCE;\n#9001=<other.step#body>;\nENDSEC;\n"

READABLE_SECTIONS = {
    "anchor": ANCHOR,
    "empty-anchor": "ANCHOR;\nENDSEC;\n",
    "empty-reference": "REFERENCE;\nENDSEC;\n",
    "both-empty": "ANCHOR;\nENDSEC;\nREFERENCE;\nENDSEC;\n",
    "unused-reference": UNUSED_REFERENCE,
    "both": ANCHOR + UNUSED_REFERENCE,
    "one-line": "ANCHOR;<body>=#15;ENDSEC;REFERENCE;ENDSEC;",
    "comments": "/* ANCHOR; */ ANCHOR /* a */ ; /* ENDSEC; */\n<body>=#15;\nENDSEC ;\n/* it's */\n",
    "tags-and-lists": "ANCHOR;\n<a>=(#15,1.5,.DATA.,'ENDSEC; DATA;'){DATA:'it''s'};\nENDSEC;\n",
    "uri-characters": "REFERENCE;\n#9001=<it's/*;ENDSEC;DATA;#9002=>;\nENDSEC;\n",
    "nested-values": 'ANCHOR;\n<a>=((#15,@7),(-1.5E-3,"0F",<b.step#c>)) {a:$} {b:(1)};\nENDSEC;\n',
    "windows-line-breaks": ANCHOR.replace("\n", "\r\n"),
}


@pytest.fixture(scope="module")
def box_text(tmp_path_factory: pytest.TempPathFactory) -> str:
    source = tmp_path_factory.mktemp("box") / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    return source.read_text(encoding="latin-1")


def _with_sections(text: str, sections: str) -> str:
    assert text.count("\nDATA;\n") == 1
    return text.replace("\nDATA;\n", f"\n{sections}DATA;\n")


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("latin-1"))
    return path


def _error(path: Path, text: str) -> str:
    """The message with which ``text`` is refused, without the path at its end."""
    with pytest.raises(StepError) as caught:
        read_step(_write(path, text))
    return str(caught.value).removesuffix(f": {path}")


@pytest.mark.parametrize("sections", READABLE_SECTIONS.values(), ids=READABLE_SECTIONS.keys())
def test_a_file_with_optional_sections_reads(box_text: str, sections: str, tmp_path: Path) -> None:
    path = _write(tmp_path / "part.step", _with_sections(box_text, sections))
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


@pytest.mark.skipif(sys.platform != "linux", reason="needs a file name that is not UTF-8")
def test_a_file_occt_cannot_open_by_name_reads_too(box_text: str, tmp_path: Path) -> None:
    path = tmp_path / os.fsdecode(b"part-\xff.step")
    _write(path, _with_sections(box_text, ANCHOR))
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


def test_a_shape_that_needs_another_file_is_refused_with_that_reason(
    box_text: str, tmp_path: Path
) -> None:
    # The shell of the solid is in another file.
    text, count = re.subn(r"\n#16 = [^;]*;", "", box_text)
    assert count == 1
    message = _error(
        tmp_path / "part.step",
        _with_sections(
            text, "REFERENCE;\n#9001=<unused.step#a>;\n#16 = <shell.step#b>;\nENDSEC;\n"
        ),
    )
    assert message == (
        "STEP file needs entities from its REFERENCE section (1 found, first: "
        "#16=<shell.step#b>); the reader does not follow such references, which usually point to "
        "another file, so export the model as one file"
    )


def test_a_value_from_another_file_is_refused_with_that_reason(
    box_text: str, tmp_path: Path
) -> None:
    text = box_text.replace("(0.,0.,80.)", "(0.,0.,@7)")
    assert text != box_text
    message = _error(
        tmp_path / "part.step", _with_sections(text, "REFERENCE;\n@7=<sizes.step#h>;\nENDSEC;\n")
    )
    assert message.startswith("STEP file needs entities from its REFERENCE section (1 found, ")
    assert "first: @7=<sizes.step#h>)" in message


@pytest.mark.parametrize("sections", [ANCHOR, ANCHOR + UNUSED_REFERENCE])
def test_a_syntax_error_in_the_data_is_still_refused_with_its_line(
    box_text: str, sections: str, tmp_path: Path
) -> None:
    damaged = box_text.replace("(0.,0.,80.)", "(0.,0.,NaN)", 1)
    without = _error(tmp_path / "part.step", damaged)
    assert without.startswith("STEP file has syntax errors (")
    line = re.compile(r"(?<=Line )\d+")
    number = line.search(without)
    assert number is not None
    # The sections move the data down by their own lines, and nothing else in the message changes.
    moved = str(int(number.group()) + sections.count("\n"))
    message = _error(tmp_path / "part.step", _with_sections(damaged, sections))
    assert message == line.sub(moved, without)


def test_the_entity_positions_in_a_message_stay_right(box_text: str, tmp_path: Path) -> None:
    # A curve that is its own 3D curve: the cycle is found in the text, its types in OCCT's model.
    damaged = box_text.replace("SURFACE_CURVE('',#27,", "SURFACE_CURVE('',#26,", 1)
    assert damaged != box_text
    without = _error(tmp_path / "part.step", damaged)
    assert "reference cycle #26 (StepGeom_SurfaceCurve) -> #26 " in without
    assert _error(tmp_path / "part.step", _with_sections(damaged, UNUSED_REFERENCE)) == without


@pytest.mark.parametrize(
    "sections",
    [
        "ANCHOR;\n<body>=#15;\n",
        "REFERENCE;\n",
        "ANCHOR;\nENDSEC;\nREFERENCE;\n",
        "OTHER;\nENDSEC;\n",
    ],
)
def test_a_section_without_an_end_or_of_another_kind_is_still_refused(
    box_text: str, sections: str, tmp_path: Path
) -> None:
    message = _error(tmp_path / "part.step", _with_sections(box_text, sections))
    assert message.startswith(("STEP file has syntax errors (", "cannot parse STEP file"))


def test_only_the_sections_are_overwritten(box_text: str) -> None:
    plain = box_text.encode("latin-1")
    assert _without_optional_sections(plain) is plain
    data = _with_sections(box_text, ANCHOR + UNUSED_REFERENCE).encode("latin-1")
    content = _without_optional_sections(data)
    assert len(content) == len(data)
    assert content.count(b"\n") == data.count(b"\n")
    assert content.split() == plain.split()
    assert _instance_references(data) == _instance_references(plain)


@pytest.mark.parametrize(
    "sections",
    [
        "ANCHOR;\n<body=#15;\nENDSEC;\n",
        "REFERENCE;\n#9001=<a.step#b;\nENDSEC;\n",
        "ANCHOR;\n<body>='it;\nENDSEC;\n",
        "ANCHOR;\n<body>=#15; /* open\nENDSEC;\n",
        # The first data section itself, with the keyword of an optional section.
        "ANCHOR;\n#1=CARTESIAN_POINT('',(0.,0.,0.));\nENDSEC;\n",
        "REFERENCE;\n#1=CARTESIAN_POINT('',(0.,0.,0.));\nENDSEC;\n",
    ],
)
def test_a_damaged_section_does_not_take_a_data_section_with_it(
    box_text: str, sections: str, tmp_path: Path
) -> None:
    # OCCT reads one data section only. Without the first one the file would read without a
    # message, but a body would be missing. The characters in the comment end what is open.
    first = "DATA;\n/* -> ' */\n#9100=CARTESIAN_POINT('',(0.,0.,0.));\n/* */ENDSEC;\n"
    text = _with_sections(box_text, sections + first)
    assert _without_optional_sections(text.encode("latin-1")) == text.encode("latin-1")
    _error(tmp_path / "part.step", text)


@pytest.mark.parametrize(
    "text",
    [
        b"HEADER;\nENDSEC;\n" + b"/**/ " * 40_000 + b"OTHER;\n",
        b"HEADER;\n" + b"/* " * 40_000 + b"ENDSEC;\n",
        b"HEADER;\nENDSEC;\nANCHOR;\n" + b"/* " * 40_000 + b"ENDSEC;\n",
        b"HEADER;\nENDSEC;\nANCHOR;\n" + b"<" * 40_000 + b"ENDSEC;\n",
        b"HEADER;\nENDSEC;\nREFERENCE;\n" + b"#1=/*" * 40_000 + b"ENDSEC;\n",
    ],
    ids=["comments", "open-header", "open-anchor", "open-uri", "open-reference"],
)
def test_repeated_text_does_not_stall_the_reader(text: bytes) -> None:
    # A search that starts again at each repetition takes minutes or never ends.
    assert _without_optional_sections(text) is text
    assert _outside_references(text) == []


@pytest.mark.parametrize(
    ("data_section", "expected"),
    [
        ("#1=A(#5);", ["#5=<a#b>"]),
        ("#1=A(#5,#6,#5);", ["#5=<a#b>", "#6=<c>"]),
        ("#1=A(#55,'#5',/* #5 */$);", []),
        ("#1=A(#005);", ["#5=<a#b>"]),
        # The data defines the name too, so the file contradicts itself.
        ("#5 = B();", ["#5=<a#b>"]),
    ],
)
def test_outside_references(data_section: str, expected: list[str]) -> None:
    text = (
        "ISO-10303-21;\nHEADER;\nENDSEC;\nREFERENCE;\n/* #4=<x>; */\n#05 = <a#b>;\n#6=/**/<c>;\n"
        f"ENDSEC;\nDATA;\n{data_section}\nENDSEC;\nEND-ISO-10303-21;\n"
    )
    assert _outside_references(text.encode("ascii")) == expected
