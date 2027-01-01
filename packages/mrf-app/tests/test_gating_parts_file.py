"""The JSON file with the parts of a gating system. The sizes are test values."""

import json
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.gating_part_record import FilterPart, GatingParts, IngatePart, SpruePart
from mrfoundry.app.gating_parts_file import (
    GatingPartsFileError,
    gating_parts_file_text,
    read_gating_parts_file,
    write_gating_parts_file,
)

_THIRD = 1 / 3
_INGATE = IngatePart(
    runner_point_m=(0.0, 0.0, 0.0),
    casting_point_m=(0.0, _THIRD, 0.0),
    runner_overlap_m=0.004,
    casting_overlap_m=0.002,
    up=(0.0, 0.0, 1.0),
    width_m=0.03,
    height_m=0.008,
    draft_angle_rad=0.1,
)
_PARTS = GatingParts(
    sprue=SpruePart(
        top_d_m=_THIRD, bottom_d_m=0.03, height_m=0.2, bottom_m=(0.1, 0.2, 0.3), axis=(0, 1, 2)
    ),
    ingates=(_INGATE, _INGATE.model_copy(update={"width_m": 0.04})),
    filter=FilterPart(
        face_width_m=0.05,
        face_height_m=0.04,
        thickness_m=0.02,
        center_m=(0.05, 0.0, 0.01),
        direction=(1.0, 0.0, 0.0),
        up=(0.0, 0.0, 1.0),
    ),
)


def test_a_written_file_gives_equal_parts(tmp_path: Path) -> None:
    path = tmp_path / "parts.json"
    write_gating_parts_file(path, _PARTS)
    assert read_gating_parts_file(path) == _PARTS
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format_version"] == 1
    assert data["runner"] is None
    assert data["sprue"]["top_d_m"] == _THIRD


def _changed(**changes: Any) -> str:
    return json.dumps(json.loads(gating_parts_file_text(_PARTS)) | changes)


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
        (_changed(sprue={"top_d_m": 0.04}), r"sprue\.bottom_d_m: Field required"),
        (_changed(sleeve=1), "sleeve"),
        (gating_parts_file_text(_PARTS).replace("0.004", "NaN"), r"ingates\.0\.runner_overlap_m"),
        (gating_parts_file_text(_PARTS).replace("0.004", '"4"'), r"ingates\.0\.runner_overlap_m"),
        ('{"format_version": 1}', "holds no part"),
    ],
)
def test_a_damaged_or_newer_file_is_refused(
    tmp_path: Path, content: str | bytes, reason: str
) -> None:
    path = tmp_path / "parts.json"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    with pytest.raises(GatingPartsFileError, match=reason):
        read_gating_parts_file(path)


def test_a_file_that_is_not_there_is_named(tmp_path: Path) -> None:
    for path in (tmp_path / "none.json", tmp_path, tmp_path / "a\0b"):
        with pytest.raises(GatingPartsFileError, match="cannot read file"):
            read_gating_parts_file(path)


def test_a_failed_write_leaves_the_file(tmp_path: Path) -> None:
    path = tmp_path / "parts.json"
    path.write_text("before", encoding="utf-8")
    with pytest.raises(GatingPartsFileError, match="no part"):
        write_gating_parts_file(path, GatingParts())
    assert path.read_text(encoding="utf-8") == "before"
    with pytest.raises(GatingPartsFileError, match="cannot write file"):
        write_gating_parts_file(tmp_path / "none" / "parts.json", _PARTS)
