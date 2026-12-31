"""The JSON file of the risers. Every size is a test value, not an engineering value."""

import json
from pathlib import Path

import pytest

from mrfoundry.app.riser_file import (
    RiserFileError,
    read_riser_file,
    riser_file_text,
    write_riser_file,
)
from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec

_PLAIN = RiserSpec(
    id="riser_1",
    kind="open",
    dimensions=RiserDimensions(body_d_m=0.1 + 0.2, body_h_m=0.12, neck=None),
    placement=RiserPlacement(base_m=(0.1, -0.05, 0.0), axis=(0.0, 0.0, 1.0)),
)
_FULL = RiserSpec(
    id="riser_2",
    kind="blind",
    dimensions=RiserDimensions(body_d_m=0.05, body_h_m=0.07, neck=RiserNeck(d_m=0.03, h_m=0.01)),
    placement=RiserPlacement(base_m=(1 / 3, 0.0, 0.1), axis=(0.6, 0.0, 0.8)),
    sleeve_id="sleeve_a",
    sources=(SourceRef(bibtex_key="Fixture2000", page="12, tab. ą"),),
)


def _record() -> dict[str, object]:
    record: dict[str, object] = json.loads(riser_file_text([_PLAIN]))[0]
    return record


def test_a_written_file_reads_back_as_equal_records(tmp_path: Path) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_PLAIN, _FULL])
    assert read_riser_file(path) == (_PLAIN, _FULL)


def test_the_file_is_a_list_of_records_in_meters(tmp_path: Path) -> None:
    path = tmp_path / "risers.json"
    write_riser_file(path, [_FULL])
    [record] = json.loads(path.read_text(encoding="utf-8"))
    assert record["dimensions"] == {
        "body_d_m": 0.05,
        "body_h_m": 0.07,
        "neck": {"d_m": 0.03, "h_m": 0.01},
    }
    assert RiserSpec.model_validate(record) == _FULL


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"{", "not valid JSON"),
        (b"\xff", "not UTF-8 text"),
        (b"[" * 200_000, "not valid JSON"),
        (b"{}", "must hold a JSON list"),
        (b"[]", "holds no riser"),
        (b"[1]", "riser 1: "),
    ],
)
def test_a_file_that_is_no_list_of_risers_is_refused(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    path = tmp_path / "risers.json"
    path.write_bytes(content)
    with pytest.raises(RiserFileError, match=reason) as caught:
        read_riser_file(path)
    assert str(path) not in caught.value.message


@pytest.mark.parametrize("value", ["-0.1", "0", "NaN", "Infinity", '"0.1"', "true"])
def test_a_wrong_record_is_named_with_its_field(tmp_path: Path, value: str) -> None:
    path = tmp_path / "risers.json"
    good = json.dumps(_record())
    path.write_text(f"[{good}, {good.replace('0.12', value)}]", encoding="utf-8")
    with pytest.raises(RiserFileError, match=r"riser 2: dimensions\.body_h_m: "):
        read_riser_file(path)


def test_files_that_cannot_be_read_or_written_give_a_reason(tmp_path: Path) -> None:
    with pytest.raises(RiserFileError, match="cannot read file"):
        read_riser_file(tmp_path / "missing.json")
    with pytest.raises(RiserFileError, match="cannot write file"):
        write_riser_file(tmp_path / "missing" / "risers.json", [_PLAIN])
    with pytest.raises(RiserFileError, match="no riser"):
        write_riser_file(tmp_path / "risers.json", [])
    assert list(tmp_path.iterdir()) == []
