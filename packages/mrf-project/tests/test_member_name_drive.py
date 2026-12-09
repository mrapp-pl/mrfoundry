"""Entry names with a drive letter or colon anywhere are rejected (issue #243 item 3)."""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

import pytest

from mrfoundry.project import UnsafeArchiveError, load_project
from mrfoundry.project.paths import (
    validate_cad_file_name,
    validate_data_file_name,
    validate_member_name,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)

REJECTED = [
    "input/D:evil.stl",
    "input/D:/evil.stl",
    "cad/a:b.step",
    "cad/sub/C:x.step",
    "results/a.npz:stream",
    "C:evil.stl",
    "C:/evil.stl",
    "input/c:",
    "input/:x.stl",
    "//server/share/evil.stl",
    "input//server/share/evil.stl",
    "\\\\server\\share\\evil.stl",
    "input\\D:evil.stl",
    "input\\evil.stl",
    "D:\\evil.stl",
]
ACCEPTED = ["input/part.stl", "cad/a_b-1.step", "results/feeding_zones_001.npz", "input/"]


@pytest.mark.parametrize("name", REJECTED)
def test_unsafe_member_names_are_rejected(name: str) -> None:
    with pytest.raises(UnsafeArchiveError):
        validate_member_name(name)


@pytest.mark.parametrize("name", ACCEPTED)
def test_valid_member_names_are_accepted(name: str) -> None:
    validate_member_name(name)


def test_data_and_cad_validators_reject_colon() -> None:
    with pytest.raises(UnsafeArchiveError):
        validate_data_file_name("input/D:evil.stl")
    with pytest.raises(UnsafeArchiveError):
        validate_cad_file_name("cad/a:b.step")
    validate_cad_file_name("cad/a.step")


def test_last_component_is_drive_relative_on_windows() -> None:
    # The attack: the last component of ``input/D:evil.stl`` is a drive-relative path,
    # so joining it to a temporary directory escapes that directory on Windows.
    last = "D:evil.stl"  # last component of "input/D:evil.stl", as model_import takes it
    assert PureWindowsPath("tmp") / last == PureWindowsPath(last)
    assert PureWindowsPath(last).drive == "D:"


@pytest.mark.parametrize("name", ["input/D:evil.stl", "cad/a:b.step"])
def test_crafted_mrcast_is_rejected_on_load(tmp_path: Path, name: str) -> None:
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

    with pytest.raises(UnsafeArchiveError, match="colon"):
        load_project(path)
    assert [p.name for p in tmp_path.iterdir()] == ["crafted.mrcast"]
