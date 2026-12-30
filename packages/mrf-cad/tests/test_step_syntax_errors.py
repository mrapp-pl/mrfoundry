"""STEP files with a syntax error inside an entity are rejected, not imported (#240).

OCCT's ``ReadFile`` returns ``IFSelect_RetDone`` even when it reports an incorrect syntax in an
entity; the entity is then dropped and the shape comes out wrong without a warning. Every STEP
file here is a box written by :func:`write_step` with one vertex coordinate replaced textually
in ``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.geometry.model_readers import ModelImportError

BOX_M = (0.1, 0.2, 0.3)
# A vertex of the box in the file (millimeters).
_POINT = "CARTESIAN_POINT('',(0.,0.,300.));"


def _box_with_coordinate(tmp_path: Path, coordinate: str) -> Path:
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    assert _POINT in text
    text = text.replace(_POINT, f"CARTESIAN_POINT('',(0.,0.,{coordinate}));", 1)
    path = tmp_path / "broken.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


# The variants reproduced in #240: not-a-number, infinity, a word and an empty field.
BAD_COORDINATES = ["NaN", "nan", "inf", "abc", "", "1.#QNAN"]


@pytest.mark.parametrize("coordinate", BAD_COORDINATES)
def test_entity_syntax_error_raises_step_error(tmp_path: Path, coordinate: str) -> None:
    path = _box_with_coordinate(tmp_path, coordinate)
    with pytest.raises(StepError, match=r"^STEP file has syntax errors"):
        read_step(path)


def test_step_reader_rejects_a_file_with_an_entity_syntax_error(tmp_path: Path) -> None:
    path = _box_with_coordinate(tmp_path, "NaN")
    with pytest.raises(ModelImportError, match=r"^STEP file has syntax errors"):
        StepReader().read(path, None)


def test_the_message_names_the_file_and_the_parser_report(tmp_path: Path) -> None:
    path = _box_with_coordinate(tmp_path, "NaN")
    with pytest.raises(StepError) as excinfo:
        read_step(path)
    message = str(excinfo.value)
    assert str(path) in message
    assert "Line " in message  # OCCT's parser report carries the line number


def test_the_unchanged_coordinate_still_reads(tmp_path: Path) -> None:
    # Control: the same file with the original coordinate.
    path = _box_with_coordinate(tmp_path, "300.")
    assert not read_step(path).IsNull()


def test_names_written_as_dollar_do_not_reject_the_file(tmp_path: Path) -> None:
    # OCCT records "$" instead of a quoted name as a fail, reads the name as an empty
    # string and the geometry completely; the check of damaged files (#705) ignores it.
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    dollar = text.replace("CARTESIAN_POINT('',", "CARTESIAN_POINT($,").replace(
        "ADVANCED_FACE('',", "ADVANCED_FACE($,"
    )
    assert dollar != text
    path = tmp_path / "dollar.step"
    path.write_text(dollar, encoding="latin-1", newline="")
    assert not read_step(path).IsNull()


@pytest.mark.parametrize("coordinates", ["0.,0.", "0.", ""])
def test_a_vertex_whose_point_is_not_3d_is_rejected(tmp_path: Path, coordinates: str) -> None:
    # Sound syntax, but OCCT crashes on it. OCCT counts two coordinates for each of these points.
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    assert _POINT in text
    path = tmp_path / "point.step"
    path.write_text(
        text.replace(_POINT, f"CARTESIAN_POINT('',({coordinates}));", 1), encoding="latin-1"
    )

    with pytest.raises(
        StepError,
        match=r"^STEP file has invalid geometry \(1 found, first: StepShape_VertexPoint \(entity "
        r"\d+ in the file\): the point is a CARTESIAN_POINT with fewer than 3 coordinates, not a "
        r"3D CARTESIAN_POINT\); OCCT cannot read it: ",
    ):
        read_step(path)


def test_a_vertex_whose_point_lies_on_a_curve_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    line = re.search(r"(#\d+) = LINE\(", text)
    assert line is not None
    text, count = re.subn(r"(VERTEX_POINT\('',)#\d+", r"\g<1>#9000", text, count=1)
    assert count == 1
    path = tmp_path / "point.step"
    point = f"#9000 = POINT_ON_CURVE('',{line[1]},0.);"
    path.write_text(
        text.replace("ENDSEC;\nEND-ISO", f"{point}\nENDSEC;\nEND-ISO"), encoding="latin-1"
    )

    with pytest.raises(
        StepError,
        match=r"^STEP file has invalid geometry \(1 found, first: StepShape_VertexPoint \(entity "
        r"\d+ in the file\): the point is a StepGeom_PointOnCurve, not a 3D CARTESIAN_POINT\); "
        r"OCCT cannot read it: ",
    ):
        read_step(path)


@pytest.mark.parametrize("end", ["start", "end"])
def test_an_edge_that_ends_in_a_vertex_without_a_point_is_rejected(
    tmp_path: Path, end: str
) -> None:
    # Sound syntax, but OCCT crashes on it: the parser accepts any VERTEX here.
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    ends = r"\g<1>#9000,\3" if end == "start" else r"\g<1>\2,#9000"
    text, count = re.subn(r"(EDGE_CURVE\('',)(#\d+),(#\d+)", ends, text, count=1)
    assert count == 1
    path = tmp_path / "vertex.step"
    path.write_text(
        text.replace("ENDSEC;\nEND-ISO", "#9000 = VERTEX('');\nENDSEC;\nEND-ISO"),
        encoding="latin-1",
    )

    with pytest.raises(
        StepError,
        match=rf"^STEP file has invalid geometry \(1 found, first: StepShape_EdgeCurve \(entity "
        rf"\d+ in the file\): the {end} vertex is a StepShape_Vertex, not a VERTEX_POINT\)",
    ):
        read_step(path)
