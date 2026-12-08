"""Entry names that are too long, unencodable, or reserved are rejected (issue #243 item 10)."""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    CastingModelRef,
    Project,
    UnsafeArchiveError,
    load_project,
    save_project,
)
from mrfoundry.project.paths import MAX_MEMBER_NAME_BYTES, validate_member_name

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
PREFIX = "input/"


def _name_of_utf8_size(size: int, char: str = "a") -> str:
    width = len(char.encode("utf-8"))
    count, rest = divmod(size - len(PREFIX), width)
    assert rest == 0
    return PREFIX + char * count


def test_name_at_the_limit_is_accepted_and_one_byte_more_is_rejected() -> None:
    validate_member_name(_name_of_utf8_size(MAX_MEMBER_NAME_BYTES))
    with pytest.raises(UnsafeArchiveError, match="bytes in UTF-8"):
        validate_member_name(_name_of_utf8_size(MAX_MEMBER_NAME_BYTES + 1))


def test_length_is_counted_in_bytes_not_characters() -> None:
    # 2-byte characters: well under 65 535 characters but over 65 535 bytes.
    name = _name_of_utf8_size(MAX_MEMBER_NAME_BYTES + 1, "é")
    assert len(name) < MAX_MEMBER_NAME_BYTES
    with pytest.raises(UnsafeArchiveError, match="bytes in UTF-8"):
        validate_member_name(name)


@pytest.mark.parametrize("name", ["input/a\ud800.stl", "input/\udfffx.stl", "\ud800"])
def test_lone_surrogates_are_rejected(name: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="cannot be encoded"):
        validate_member_name(name)


@pytest.mark.parametrize("char", ["\x01", "\t", "\n", "\r", "\x1f"])
def test_control_characters_are_rejected(char: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="control character"):
        validate_member_name(f"input/a{char}b.stl")


@pytest.mark.parametrize(
    "name",
    [
        "input/CON",
        "input/con.stl",
        "cad/Nul.step",
        "input/NUL.tar.gz",
        "results/aux",
        "input/PRN.stl",
        "input/COM1.stl",
        "input/com9",
        "input/LPT1.stl",
        "input/lpt9.txt",
        "input/COM¹.stl",
        "input/LPT³",
        "input/CON /x.stl",
        "input/CON/x.stl",
        "CON/",
    ],
)
def test_windows_reserved_device_names_are_rejected(name: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="reserved device"):
        validate_member_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "input/part.stl",
        "input/console.stl",
        "input/CONX.stl",
        "input/COM10.stl",
        "input/COM.stl",
        "input/LPT.stl",
        "input/my.con",
        "input/a.nul",
        "input/é中.stl",
        "cad/solid_001.step",
        "results/feeding_zones_001.npz",
        "results/sub dir/part.stl",
        "input/",
    ],
)
def test_names_the_app_writes_and_similar_ones_are_accepted(name: str) -> None:
    validate_member_name(name)


def _project() -> Project:
    return Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/a.stl", original_units="mm", scale_to_m=1.0e-3),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


@pytest.mark.parametrize(
    "bad_name",
    [
        _name_of_utf8_size(MAX_MEMBER_NAME_BYTES + 1),
        "input/a\ud800.stl",
        "input/NUL.stl",
        "input/a\x01.stl",
    ],
)
def test_save_rejects_bad_names_and_keeps_the_existing_file(tmp_path: Path, bad_name: str) -> None:
    path = tmp_path / "bracket.mrcast"
    files = {"input/a.stl": b"solid\nendsolid\n"}
    save_project(_project(), path, files)
    before = path.read_bytes()

    with pytest.raises(UnsafeArchiveError):
        save_project(_project(), path, {**files, bad_name: b"x"})

    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


def test_save_of_a_bad_name_creates_no_file(tmp_path: Path) -> None:
    path = tmp_path / "new.mrcast"
    with pytest.raises(UnsafeArchiveError):
        save_project(_project(), path, {"input/a.stl": b"x", "input/CON.stl": b"x"})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", ["input/NUL.stl", "input/a\x01b.stl"])
def test_crafted_mrcast_with_a_bad_name_is_rejected_on_load(tmp_path: Path, name: str) -> None:
    project = {
        "schema_version": 1,
        "name": "Crafted",
        "units": "SI",
        "casting_model": None,
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
    }
    path = tmp_path / "crafted.mrcast"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", "{}")
        archive.writestr(name, b"solid evil")

    with pytest.raises(UnsafeArchiveError):
        load_project(path)
    assert [p.name for p in tmp_path.iterdir()] == ["crafted.mrcast"]
