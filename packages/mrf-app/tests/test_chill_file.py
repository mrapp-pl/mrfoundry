"""The JSON file with the chills. The sizes and the material IDs are test values."""

import json
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.chill_file import (
    ChillFileError,
    chill_file_text,
    read_chill_file,
    write_chill_file,
)
from mrfoundry.app.chill_record import BlockChill, Chills, CylinderChill

_THIRD = 1 / 3
_BLOCK = BlockChill(
    name="płytka",
    material_id="fake_iron",
    contact_m=(0.1, _THIRD, 0.0),
    out=(0.0, 0.0, 1.0),
    length_m=0.06,
    width_m=0.04,
    thickness_m=0.02,
    turn_rad=0.1,
)
_CYLINDER = CylinderChill(
    name="pin",
    material_id="fake_iron",
    contact_m=(0.0, 0.0, 0.0),
    out=(0.0, 1.0, 2.0),
    diameter_m=0.03,
    length_m=0.05,
)
_CHILLS = Chills(chills=(_BLOCK, _CYLINDER))


def test_a_written_file_gives_equal_chills(tmp_path: Path) -> None:
    path = tmp_path / "chills.json"
    write_chill_file(path, _CHILLS)
    assert read_chill_file(path) == _CHILLS
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format_version"] == 1
    assert [chill["shape"] for chill in data["chills"]] == ["block", "cylinder"]
    assert data["chills"][0]["contact_m"][1] == _THIRD


def _changed(**changes: Any) -> str:
    return json.dumps(json.loads(chill_file_text(_CHILLS)) | changes)


def _with(**changes: Any) -> str:
    return _changed(chills=[json.loads(_BLOCK.model_dump_json()) | changes])


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"\xff\xfe", "not UTF-8"),
        (_changed()[:-20], "not valid JSON"),
        ("[" * 100_000, "not valid JSON"),
        ("[]", "no format_version"),
        ("{}", "no format_version"),
        (_changed(format_version=2), "format version 2.*newer program"),
        (_changed(format_version=True), "not a version number"),
        (_changed(format_version="1"), "not a version number"),
        (_changed(format_version=0), "not a version number"),
        (_with(shape="cone"), r"chills\.0"),
        (_with(shape="cylinder"), r"diameter_m: Field required"),
        (_with(material_id=" "), r"material_id"),
        (_with(name=""), r"name"),
        (_with(length_m="60"), r"length_m"),
        (_with(length_m=float("nan")), r"length_m"),
        (_with(contact_m=[0.0, 0.0]), r"contact_m"),
        (_changed(sprue=None), "sprue"),
        ('{"format_version": 1}', "holds no chill"),
    ],
)
def test_a_damaged_or_newer_file_is_refused(
    tmp_path: Path, content: str | bytes, reason: str
) -> None:
    path = tmp_path / "chills.json"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    with pytest.raises(ChillFileError, match=reason):
        read_chill_file(path)


def test_a_file_that_is_not_there_is_named(tmp_path: Path) -> None:
    for path in (tmp_path / "none.json", tmp_path, tmp_path / "a\0b"):
        with pytest.raises(ChillFileError, match="cannot read file"):
            read_chill_file(path)


def test_a_failed_write_leaves_the_file(tmp_path: Path) -> None:
    path = tmp_path / "chills.json"
    path.write_text("before", encoding="utf-8")
    with pytest.raises(ChillFileError, match="no chill"):
        write_chill_file(path, Chills())
    assert path.read_text(encoding="utf-8") == "before"
    with pytest.raises(ChillFileError, match="cannot write file"):
        write_chill_file(tmp_path / "none" / "chills.json", _CHILLS)
