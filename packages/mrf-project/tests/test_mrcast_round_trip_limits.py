"""Values the models must reject because they would not survive a save and load (#753).

* A UTC offset that is not a whole number of minutes: JSON stores the offset as
  ``+HH:MM``, so its seconds and microseconds would be dropped and the stored instant
  would move without an error.
* An integer with more digits than ``sys.get_int_max_str_digits()``: pydantic writes it,
  but ``json.loads`` refuses it, so the saved file could not be opened. The check uses
  Python's default limit (``sys.int_info.default_max_str_digits``), whatever the
  current process has set.
"""

import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
MAX_DIGITS = sys.int_info.default_max_str_digits
TOO_LONG = 10**MAX_DIGITS  # MAX_DIGITS + 1 digits
LONGEST = 10 ** (MAX_DIGITS - 1)  # exactly MAX_DIGITS digits

SUB_MINUTE_OFFSETS = [
    timedelta(hours=1, seconds=30),
    timedelta(microseconds=5),
    -timedelta(hours=5, seconds=1),
    timedelta(minutes=19, seconds=32),  # Europe/Amsterdam before 1937
    -timedelta(microseconds=1),
]
WHOLE_MINUTE_OFFSETS = [
    timedelta(0),
    timedelta(hours=1),
    -timedelta(hours=9, minutes=30),
    timedelta(hours=5, minutes=45),
]


def _offset_id(offset: timedelta) -> str:
    return f"{offset.total_seconds():+}s"


def _analysis(grid: dict[str, Any]) -> AnalysisRecord:
    return AnalysisRecord(
        name="a",
        version="1",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="0" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid=grid,
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.0,
        min_voxels_across_wall=1.0,
    )


# --- timestamps --------------------------------------------------------------------------


@pytest.mark.parametrize("offset", SUB_MINUTE_OFFSETS, ids=_offset_id)
@pytest.mark.parametrize("field", ["created_at", "modified_at"])
def test_project_rejects_a_sub_minute_offset(offset: timedelta, field: str) -> None:
    times = {"created_at": NOW, "modified_at": NOW}
    times[field] = NOW.astimezone(timezone(offset))
    with pytest.raises(ValidationError, match="whole number of minutes"):
        Project.model_validate({"name": "p", **times})


@pytest.mark.parametrize("offset", SUB_MINUTE_OFFSETS, ids=_offset_id)
def test_provenance_step_rejects_a_sub_minute_offset(offset: timedelta) -> None:
    with pytest.raises(ValidationError, match="whole number of minutes"):
        ProvenanceStep(name="s", timestamp=NOW.astimezone(timezone(offset)))


@pytest.mark.parametrize("offset", WHOLE_MINUTE_OFFSETS, ids=_offset_id)
def test_whole_minute_offsets_round_trip_exactly(offset: timedelta, tmp_path: Path) -> None:
    stamp = NOW.astimezone(timezone(offset)) + timedelta(microseconds=123)
    project = Project(name="p", created_at=stamp, modified_at=stamp)
    provenance = Provenance(steps=[ProvenanceStep(name="s", timestamp=stamp)])
    path = tmp_path / "p.mrcast"
    save_project(project, path, {}, provenance=provenance)
    loaded = load_project(path)
    assert loaded.project == project
    assert loaded.provenance == provenance
    # The project stores its timestamps in UTC (#827); a provenance step keeps its offset.
    assert loaded.project.created_at == stamp
    assert loaded.project.created_at.utcoffset() == timedelta(0)
    assert loaded.provenance.steps[0].timestamp.utcoffset() == offset


# --- integers ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "grid",
    [
        {"a": TOO_LONG},
        {"a": -TOO_LONG},
        {"a": [1, [2, TOO_LONG]]},
        {"a": {"b": {"c": TOO_LONG}}},
        {"a": [{"b": -TOO_LONG}]},
    ],
    ids=["top", "negative", "nested-list", "nested-dict", "dict-in-list"],
)
def test_analysis_rejects_an_unreadable_integer_in_grid(grid: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="too many digits"):
        _analysis(grid)


@pytest.mark.parametrize("value", [TOO_LONG, -TOO_LONG], ids=["positive", "negative"])
def test_provenance_step_rejects_an_unreadable_integer_parameter(value: int) -> None:
    with pytest.raises(ValidationError, match="too many digits"):
        ProvenanceStep(name="s", timestamp=NOW, parameters={"a": value})


def test_the_check_does_not_follow_the_process_limit() -> None:
    # A process that disabled the limit must still not write a file that a process
    # with the default limit cannot open.
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    try:
        with pytest.raises(ValidationError, match="too many digits"):
            ProvenanceStep(name="s", timestamp=NOW, parameters={"a": TOO_LONG})
    finally:
        sys.set_int_max_str_digits(previous)


def test_the_longest_readable_integer_round_trips(tmp_path: Path) -> None:
    grid: dict[str, Any] = {"a": LONGEST, "b": [-LONGEST, {"c": LONGEST}], "d": True}
    project = Project(name="p", created_at=NOW, modified_at=NOW, analyses=[_analysis(grid)])
    provenance = Provenance(
        steps=[ProvenanceStep(name="s", timestamp=NOW, parameters={"a": -LONGEST})]
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {}, provenance=provenance)
    loaded = load_project(path)
    assert loaded.project == project
    assert loaded.provenance == provenance
