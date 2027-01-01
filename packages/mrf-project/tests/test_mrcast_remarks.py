"""Caster remarks in ``Project`` (schema 4) and their migration from schema 3."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    CasterRemark,
    Project,
    Provenance,
    RawDocuments,
    load_project,
    migrate_v3_to_v4,
    save_project,
)

NOW = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)


def test_remarks_default_to_none_and_round_trip_polish_text(tmp_path: Path) -> None:
    assert Project(name="p", created_at=NOW, modified_at=NOW).remarks == ()
    text = "Źle: wlew zażółć gęślą jaźń - sprawdzić"
    project = Project(
        name="p",
        created_at=NOW,
        modified_at=NOW,
        remarks=(CasterRemark(text=text, created_at=NOW),),
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {}, provenance=Provenance())
    assert load_project(path).project == project


@pytest.mark.parametrize("text", ["", "   \n"])
def test_blank_remark_is_rejected(text: str) -> None:
    with pytest.raises(ValidationError):
        CasterRemark(text=text, created_at=NOW)


def test_remark_time_must_be_utc() -> None:
    plus_one = datetime(2027, 1, 1, tzinfo=timezone(timedelta(hours=1)))
    with pytest.raises(ValidationError):
        CasterRemark(text="x", created_at=plus_one)
    with pytest.raises(ValidationError):
        CasterRemark(text="x", created_at=datetime(2027, 1, 1))


def test_migration_v3_to_v4_sets_no_remarks_and_keeps_existing_ones() -> None:
    original = RawDocuments(project={"name": "p", "analyses": []}, provenance={})
    migrated = migrate_v3_to_v4(original)
    assert migrated.project["remarks"] == []
    assert "remarks" not in original.project
    kept = [{"text": "x", "created_at": "2027-01-15T09:30:00Z"}]
    again = migrate_v3_to_v4(RawDocuments(project={"remarks": kept}, provenance={}))
    assert again.project["remarks"] == kept
