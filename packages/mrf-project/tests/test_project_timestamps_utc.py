"""``Project.created_at`` and ``modified_at`` are stored in UTC and ordered (#827).

A timestamp with another UTC offset is converted to the same instant in UTC, so an
older file that stored a local offset still loads. A project whose ``modified_at`` is
earlier than its ``created_at`` is refused.
"""

import json
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from mrfoundry.project import Project, load_project, modification_time, save_project

CREATED_LOCAL = "2026-12-10T12:00:00+02:00"
CREATED_UTC = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "offset", [timedelta(hours=2), -timedelta(hours=9, minutes=30), timedelta(hours=5, minutes=45)]
)
def test_an_offset_is_converted_to_utc(offset: timedelta) -> None:
    local = CREATED_UTC.astimezone(timezone(offset))
    project = Project(name="p", created_at=local, modified_at=local)
    for stamp in (project.created_at, project.modified_at):
        assert stamp == local
        assert stamp.utcoffset() == timedelta(0)
        assert stamp.tzinfo is UTC


def test_an_iso_string_with_an_offset_is_converted_to_utc() -> None:
    project = Project.model_validate(
        {"name": "p", "created_at": CREATED_LOCAL, "modified_at": "2026-12-10T13:00:00+02:00"}
    )
    assert project.created_at.isoformat() == "2026-12-10T10:00:00+00:00"
    assert project.modified_at.isoformat() == "2026-12-10T11:00:00+00:00"


def test_an_offset_survives_save_and_load_as_the_same_instant_in_utc(tmp_path: Path) -> None:
    local = CREATED_UTC.astimezone(timezone(timedelta(hours=2)))
    project = Project(name="p", created_at=local, modified_at=local + timedelta(hours=1))
    path = tmp_path / "p.mrcast"
    save_project(project, path, {})
    with zipfile.ZipFile(path) as archive:
        stored = json.loads(archive.read("project.json"))
    assert stored["created_at"] == "2026-12-10T10:00:00Z"
    assert stored["modified_at"] == "2026-12-10T11:00:00Z"
    loaded = load_project(path).project
    assert loaded == project
    assert loaded.created_at == local
    assert loaded.created_at.utcoffset() == timedelta(0)
    assert loaded.modified_at == local + timedelta(hours=1)


def test_an_older_file_with_a_local_offset_still_loads(tmp_path: Path) -> None:
    project = Project(name="p", created_at=CREATED_UTC, modified_at=CREATED_UTC)
    path = tmp_path / "p.mrcast"
    save_project(project, path, {})
    old = tmp_path / "old.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(old, "w") as out:
        for info in source.infolist():
            content = source.read(info)
            if info.filename == "project.json":
                data = json.loads(content)
                data["created_at"] = CREATED_LOCAL
                data["modified_at"] = "2026-12-10T14:30:00+02:00"
                content = json.dumps(data).encode("utf-8")
            out.writestr(info, content)
    loaded = load_project(old).project
    assert loaded.created_at == CREATED_UTC
    assert loaded.created_at.utcoffset() == timedelta(0)
    assert loaded.modified_at == datetime(2026, 12, 10, 12, 30, tzinfo=UTC)


@pytest.mark.parametrize("stamp", ["0001-01-01T00:00:00+02:00", "9999-12-31T23:59:59-02:00"])
def test_a_timestamp_outside_the_utc_range_is_a_validation_error(stamp: str) -> None:
    with pytest.raises(ValidationError, match="outside the range of dates in UTC"):
        Project.model_validate({"name": "p", "created_at": stamp, "modified_at": stamp})


def test_modified_at_before_created_at_is_refused() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Project.model_validate(
            {"name": "x", "created_at": CREATED_LOCAL, "modified_at": "2026-12-10T09:00:00+02:00"}
        )
    message = str(excinfo.value)
    assert "modified_at" in message
    assert "created_at" in message
    assert "earlier" in message


def test_modified_at_before_created_at_is_refused_across_offsets() -> None:
    # 11:00+02:00 (09:00 UTC) is earlier than 10:00+00:00, though its clock time is later.
    with pytest.raises(ValidationError, match=r"modified_at .* earlier than created_at"):
        Project(
            name="x",
            created_at=CREATED_UTC,
            modified_at=datetime(2026, 12, 10, 11, 0, tzinfo=timezone(timedelta(hours=2))),
        )


def test_equal_timestamps_are_accepted() -> None:
    local = CREATED_UTC.astimezone(timezone(timedelta(hours=2)))
    project = Project(name="x", created_at=local, modified_at=CREATED_UTC)
    assert project.created_at == project.modified_at == CREATED_UTC


def test_modified_at_one_microsecond_before_created_at_is_refused() -> None:
    with pytest.raises(ValidationError, match="earlier than created_at"):
        Project(
            name="x", created_at=CREATED_UTC, modified_at=CREATED_UTC - timedelta(microseconds=1)
        )


def test_save_refuses_modified_at_before_created_at(tmp_path: Path) -> None:
    # model_copy() skips the validators; the file it would write could not be loaded.
    project = Project(name="p", created_at=CREATED_UTC, modified_at=CREATED_UTC)
    skewed = project.model_copy(update={"modified_at": CREATED_UTC - timedelta(hours=1)})
    path = tmp_path / "p.mrcast"
    with pytest.raises(ValueError, match=r"modified_at .* earlier than created_at"):
        save_project(skewed, path, {})
    assert not path.exists()


def test_modification_time_is_now_in_utc() -> None:
    project = Project(name="p", created_at=CREATED_UTC, modified_at=CREATED_UTC)
    later = CREATED_UTC.astimezone(timezone(timedelta(hours=2))) + timedelta(hours=1)
    stamp = modification_time(project, later)
    assert stamp == later
    assert stamp.utcoffset() == timedelta(0)
    before = datetime.now(UTC)
    assert before <= modification_time(project) <= datetime.now(UTC)


def test_modification_time_is_not_earlier_than_created_at() -> None:
    # A project created on a computer whose clock ran ahead.
    project = Project(name="p", created_at=CREATED_UTC, modified_at=CREATED_UTC)
    assert modification_time(project, CREATED_UTC - timedelta(hours=3)) == CREATED_UTC
    future = Project(
        name="p",
        created_at=datetime(2999, 1, 1, tzinfo=UTC),
        modified_at=datetime(2999, 1, 1, tzinfo=UTC),
    )
    assert modification_time(future) == future.created_at
