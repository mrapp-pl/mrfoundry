"""Tests for the analysis records stored in ``project.json`` (schema version 2)."""

import json
import math
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    CorruptedProjectError,
    ModulusRecord,
    Project,
    load_project,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
ANALYZED_AT = datetime(2027, 1, 15, 10, 0, 0, 123456, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
NPZ_BYTES = b"PK\x05\x06" + bytes(18)
RESULTS_FILE = "results/distance_field_001.npz"
SHA256 = "0" * 63 + "a"


def _grid() -> dict[str, Any]:
    return {
        "kind": "voxel_grid",
        "origin_m": [-0.001, -0.001, -0.001],
        "spacing_m": [0.001, 0.001, 0.001],
        "shape": [12, 12, 12],
        "generation": {"spacing_mode": "auto", "thinnest_wall_m": 0.01, "warnings": []},
    }


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "1",
        "created_at": ANALYZED_AT,
        "input_model": AnalysisInputRef(
            path="input/cube.stl", sha256=SHA256, source_unit="mm", scale_to_m=1.0e-3
        ),
        "grid": _grid(),
        "spacing_m": (0.001, 0.001, 0.001),
        "max_distance_m": 0.005,
        "thinnest_wall_m": 0.0101,
        "thinnest_wall_source": "estimated",
        "voxels_across_thinnest_wall": 10.1,
        "min_voxels_across_wall": 4.0,
        "timings_s": {"grid_generation": 0.25, "distance_field": 0.01},
        "warnings": [
            AnalysisWarning(
                code="out_of_range",
                message="the thinnest wall gets 3 voxels; at least 4 are needed",
                quantity="voxels_across_wall",
                value=3.0,
                valid_min=4.0,
                valid_max=None,
                unit="1",
            )
        ],
        "results_file": RESULTS_FILE,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _project(*analyses: AnalysisRecord) -> Project:
    return Project(
        name="Cube",
        casting_model=CastingModelRef(path="input/cube.stl", original_units="mm", scale_to_m=1e-3),
        created_at=CREATED_AT,
        modified_at=ANALYZED_AT,
        analyses=list(analyses),
    )


def test_analysis_record_round_trips_through_a_project_file(tmp_path: Path) -> None:
    project = _project(_record(), _record(results_file=None, warnings=[]))
    path = tmp_path / "cube.mrcast"
    save_project(project, path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})

    loaded = load_project(path)

    assert loaded.project == project
    assert loaded.files[RESULTS_FILE] == NPZ_BYTES
    stored = loaded.project.analyses[0]
    assert stored.created_at == ANALYZED_AT
    assert stored.spacing_m == (0.001, 0.001, 0.001)
    assert stored.grid == _grid()
    assert stored.warnings[0].valid_max is None


def test_analyses_are_plain_json_in_project_json(tmp_path: Path) -> None:
    path = tmp_path / "cube.mrcast"
    save_project(_project(_record()), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})

    with zipfile.ZipFile(path) as archive:
        data = json.loads(archive.read("project.json"))

    entry = data["analyses"][0]
    assert entry["created_at"] == "2027-01-15T10:00:00.123456Z"
    assert entry["results_file"] == RESULTS_FILE
    assert entry["timings_s"] == {"grid_generation": 0.25, "distance_field": 0.01}
    assert entry["warnings"][0]["code"] == "out_of_range"


def test_the_thinnest_wall_uncertainty_is_stored(tmp_path: Path) -> None:
    path = tmp_path / "cube.mrcast"
    record = _record(thinnest_wall_uncertainty_m=0.002)
    save_project(_project(record), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})

    with zipfile.ZipFile(path) as archive:
        entry = json.loads(archive.read("project.json"))["analyses"][0]
    assert entry["thinnest_wall_uncertainty_m"] == 0.002
    assert load_project(path).project.analyses[0].thinnest_wall_uncertainty_m == 0.002


def test_an_analysis_stored_without_the_uncertainty_still_loads(tmp_path: Path) -> None:
    # Analyses stored before the uncertainty was recorded have no such entry.
    path = tmp_path / "cube.mrcast"
    save_project(_project(_record()), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})
    older = tmp_path / "older.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(older, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                for entry in document["analyses"]:
                    del entry["thinnest_wall_uncertainty_m"]
                data = json.dumps(document).encode("utf-8")
            out.writestr(info, data)

    record = load_project(older).project.analyses[0]

    assert record.thinnest_wall_uncertainty_m is None
    assert record.thinnest_wall_m == 0.0101


def _modulus(**overrides: Any) -> ModulusRecord:
    values: dict[str, Any] = {
        "method": "mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        "version": "1",
        "modulus_m": 0.001 / 0.06,
        "volume_m3": 0.001,
        "cooling_area_m2": 0.06,
        "reference_volume_m3": 0.001,
    }
    values.update(overrides)
    return ModulusRecord(**values)


def test_the_modulus_is_stored(tmp_path: Path) -> None:
    path = tmp_path / "cube.mrcast"
    record = _record(modulus=_modulus())
    save_project(_project(record), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})

    with zipfile.ZipFile(path) as archive:
        entry = json.loads(archive.read("project.json"))["analyses"][0]
    assert entry["modulus"]["modulus_m"] == pytest.approx(0.001 / 0.06)
    assert entry["modulus"]["region"] == "whole_casting"
    stored = load_project(path).project.analyses[0].modulus
    assert stored == record.modulus
    assert stored is not None
    assert stored.contact_area_m2 == 0.0


def test_an_analysis_stored_without_the_modulus_still_loads(tmp_path: Path) -> None:
    # Analyses stored before the modulus was computed have no "modulus" entry; the schema
    # version is unchanged, so no migration is involved.
    path = tmp_path / "cube.mrcast"
    save_project(_project(_record()), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})
    older = tmp_path / "older.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(older, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                for entry in document["analyses"]:
                    del entry["modulus"]
                data = json.dumps(document).encode("utf-8")
            out.writestr(info, data)

    loaded = load_project(older).project
    assert loaded.schema_version == CURRENT_SCHEMA_VERSION
    assert loaded.analyses[0].modulus is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("modulus_m", 0.0),
        ("modulus_m", math.inf),
        ("volume_m3", -1.0),
        ("cooling_area_m2", math.nan),
        ("region", "zone_1"),
        ("reference_volume_m3", 0.0),
    ],
)
def test_invalid_modulus_records_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _modulus(**{field: value})


def test_an_undefined_modulus_is_stored_as_none() -> None:
    assert _modulus(modulus_m=None, cooling_area_m2=0.0).modulus_m is None


def test_save_requires_the_results_file_of_an_analysis(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"results file .* is missing"):
        save_project(_project(_record()), tmp_path / "p.mrcast", {"input/cube.stl": STL_BYTES})


def test_load_reports_a_missing_results_file(tmp_path: Path) -> None:
    path = tmp_path / "p.mrcast"
    save_project(_project(_record()), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(tmp_path / "damaged.mrcast", "w") as out:
        for info in source.infolist():
            if info.filename != RESULTS_FILE:
                out.writestr(info, source.read(info))

    with pytest.raises(CorruptedProjectError, match=r"results file .* is missing"):
        load_project(tmp_path / "damaged.mrcast")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("created_at", datetime(2027, 1, 15, 11, 0, tzinfo=timezone(timedelta(hours=1)))),
        ("results_file", "input/field.npz"),
        ("results_file", "results/../x.npz"),
        ("spacing_m", (0.001, 0.0, 0.001)),
        ("max_distance_m", math.inf),
        ("timings_s", {"distance_field": -1.0}),
        ("thinnest_wall_source", "guessed"),
        ("thinnest_wall_uncertainty_m", -0.001),
        ("thinnest_wall_uncertainty_m", math.nan),
    ],
)
def test_invalid_analysis_records_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _record(**{field: value})


def test_analysis_input_must_be_under_input() -> None:
    with pytest.raises(ValidationError, match="analysis input model path"):
        AnalysisInputRef(path="cad/cube.stl", sha256=SHA256, source_unit="mm", scale_to_m=1e-3)


def test_warning_values_must_be_finite() -> None:
    with pytest.raises(ValidationError):
        AnalysisWarning(code="out_of_range", message="x", valid_max=math.inf)


@pytest.mark.parametrize("field", ["thinnest_wall_m", "voxels_across_thinnest_wall"])
@pytest.mark.parametrize("value", [0.0, -1.0, -3])
def test_a_wall_field_that_is_not_positive_is_rejected(field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        _record(**{field: value})


def test_the_wall_fields_may_be_unset() -> None:
    record = _record(
        thinnest_wall_m=None, thinnest_wall_source=None, voxels_across_thinnest_wall=None
    )

    assert record.thinnest_wall_m is None
    assert record.voxels_across_thinnest_wall is None


@pytest.mark.parametrize(
    ("field", "value"), [("thinnest_wall_m", -0.0101), ("voxels_across_thinnest_wall", 0.0)]
)
def test_a_stored_wall_field_that_is_not_positive_does_not_load(
    tmp_path: Path, field: str, value: float
) -> None:
    path = tmp_path / "cube.mrcast"
    save_project(_project(_record()), path, {"input/cube.stl": STL_BYTES, RESULTS_FILE: NPZ_BYTES})
    damaged = tmp_path / "damaged.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(damaged, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                document["analyses"][0][field] = value
                data = json.dumps(document).encode("utf-8")
            out.writestr(info, data)

    with pytest.raises(CorruptedProjectError, match=field):
        load_project(damaged)


def test_a_warning_range_with_the_ends_swapped_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"valid_min 5\.0 is greater than valid_max 1\.0"):
        AnalysisWarning(code="out_of_range", message="x", valid_min=5, valid_max=1)


@pytest.mark.parametrize(
    ("valid_min", "valid_max"),
    [(1.0, 1.0), (1.0, 5.0), (4.0, None), (None, 0.25), (None, None), (-2.0, -1.0)],
)
def test_a_warning_range_with_ordered_or_open_ends_is_accepted(
    valid_min: float | None, valid_max: float | None
) -> None:
    warning = AnalysisWarning(
        code="out_of_range", message="x", valid_min=valid_min, valid_max=valid_max
    )

    assert (warning.valid_min, warning.valid_max) == (valid_min, valid_max)


def test_modulus_is_older_than_a_newer_method_version() -> None:
    old = _modulus(version="1")
    assert old.is_older_than("2")
    assert not old.is_older_than("1")
    assert not _modulus(version="3").is_older_than("2")
    assert not _modulus(version="draft").is_older_than("2")


def test_modulus_is_newer_than_an_older_method_version() -> None:
    assert _modulus(version="3").is_newer_than("2")
    assert _modulus(version="10").is_newer_than("9")  # numbers, not text
    assert not _modulus(version="2").is_newer_than("2")
    assert not _modulus(version="1").is_newer_than("2")
    assert not _modulus(version="draft").is_newer_than("2")


def test_analysis_is_newer_than_an_older_version() -> None:
    assert _record(version="6").is_newer_than("5")
    assert _record(version="10").is_newer_than("9")  # numbers, not text
    assert _record(version="9" * 400).is_newer_than("5")
    assert not _record(version="5").is_newer_than("5")
    assert not _record(version="4").is_newer_than("5")
    for no_number in ("draft", "-1", "6.0", " 6", "6\n", "1_0", "9" * 5000):
        assert not _record(version=no_number).is_newer_than("5")


def test_analysis_is_older_than_a_newer_version() -> None:
    assert _record(version="4").is_older_than("5")
    assert _record(version="9").is_older_than("10")  # numbers, not text
    assert not _record(version="5").is_older_than("5")
    assert not _record(version="6").is_older_than("5")
    for no_number in ("draft", "-1", "4.0", " 4", "4\n", "-" + "9" * 400, "0" * 5000 + "4"):
        assert not _record(version=no_number).is_older_than("5")
