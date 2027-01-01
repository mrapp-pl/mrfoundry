"""Tests for the feeding zones of an analysis (schema version 4) and their zone label file."""

import io
import json
import math
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import ValidationError

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    DEFAULT_MIGRATIONS,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    CorruptedProjectError,
    FeedingZonesRecord,
    HotSpotRecord,
    Project,
    RawDocuments,
    ZoneConnectionRecord,
    load_project,
    migrate_v3_to_v4,
    save_project,
)
from mrfoundry.project.feeding_zones import (
    ZONE_LABELS_ARRAY,
    next_zone_labels_file,
    read_zone_labels,
    zone_label_dtype,
    zone_labels_npz,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
ANALYZED_AT = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)
MODEL_PATH = "input/bracket.stl"
STL_BYTES = b"solid bracket\nendsolid bracket\n"
FIELD_FILE = "results/distance_field_001.npz"
FIELD_BYTES = b"PK\x05\x06" + bytes(18)
LABELS_FILE = "results/feeding_zones_001.npz"
SHAPE = (4, 3, 2)
SHA256 = "0" * 63 + "a"


def _grid() -> dict[str, Any]:
    return {"kind": "voxel_grid", "shape": list(SHAPE), "spacing_m": [0.001] * 3}


def _labels() -> NDArray[np.int32]:
    labels = np.zeros(SHAPE, dtype=np.int32)
    labels[1:3, :, :] = 1
    labels[3, :, :] = 2
    return labels


def _warning() -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="the hot spot gets 2 voxels across; at least 4 are needed",
        quantity="voxels_across_inscribed_radius",
        value=2.0,
        valid_min=4.0,
        unit="1",
    )


def _hot_spot(zone: int = 1, **overrides: Any) -> HotSpotRecord:
    values: dict[str, Any] = {
        "zone": zone,
        "position_m": (0.0015, 0.001, 0.0005),
        "index": (1, 1, 0),
        "peak_index": (1, 1, 0),
        "core_centroid_m": (0.0015, 0.001, 0.0005),
        "inscribed_radius_m": 0.001,
        "prominence_m": None if zone == 1 else 0.0002,
        "volume_m3": 1.2e-8,
        "modulus_m": 0.0004,
        "cooling_area_m2": 3.0e-5,
        "contact_area_m2": 6.0e-6,
        "shape_factor": 2.5,
        "warnings": [_warning()],
    }
    values.update(overrides)
    return HotSpotRecord(**values)


def _zones(**overrides: Any) -> FeedingZonesRecord:
    values: dict[str, Any] = {
        "method": "mrfoundry.analysis.hot_spots.steepest_ascent_persistence",
        "version": "2",
        "modulus_method": "mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        "modulus_version": "21",
        "min_prominence_m": 0.0017,
        "max_radius_shortfall_m": 0.0009,
        "hot_spots": [_hot_spot(1), _hot_spot(2)],
        "connections": [
            ZoneConnectionRecord(
                zone_a=1,
                zone_b=2,
                neck_radius_m=0.0008,
                neck_radius_uncertainty_m=0.0008,
                neck_radius_uncertainty_above_m=0.0009,
            )
        ],
        "warnings": [_warning()],
        "results_file": LABELS_FILE,
    }
    values.update(overrides)
    return FeedingZonesRecord(**values)


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "1",
        "created_at": ANALYZED_AT,
        "input_model": AnalysisInputRef(
            path=MODEL_PATH, sha256=SHA256, source_unit="mm", scale_to_m=1.0e-3
        ),
        "grid": _grid(),
        "spacing_m": (0.001, 0.001, 0.001),
        "max_distance_m": 0.001,
        "min_voxels_across_wall": 4.0,
        "results_file": FIELD_FILE,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _project(*analyses: AnalysisRecord) -> Project:
    return Project(
        name="Bracket",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=1e-3),
        created_at=CREATED_AT,
        modified_at=ANALYZED_AT,
        analyses=list(analyses),
    )


def _files(**extra: bytes) -> dict[str, bytes]:
    return {MODEL_PATH: STL_BYTES, FIELD_FILE: FIELD_BYTES, **extra}


def _npz(**arrays: NDArray[Any]) -> bytes:
    buffer = io.BytesIO()
    np.savez_compressed(buffer, allow_pickle=False, **arrays)
    return buffer.getvalue()


# --- round trip -------------------------------------------------------------------------


def test_an_analysis_with_feeding_zones_round_trips(tmp_path: Path) -> None:
    record = _record(feeding_zones=_zones())
    project = _project(record)
    path = tmp_path / "zones.mrcast"
    save_project(project, path, _files(**{LABELS_FILE: zone_labels_npz(_labels(), 2)}))

    loaded = load_project(path)

    assert loaded.project == project
    stored = loaded.project.analyses[0].feeding_zones
    assert stored is not None
    assert stored.zone_count == 2
    assert stored.hot_spots[0].prominence_m is None
    assert stored.connections[0].neck_radius_m == 0.0008
    labels = read_zone_labels(loaded.files, loaded.project.analyses[0])
    assert labels.dtype == np.uint8
    np.testing.assert_array_equal(labels, _labels())
    assert not labels.flags.writeable


def test_an_analysis_without_feeding_zones_round_trips(tmp_path: Path) -> None:
    project = _project(_record())
    path = tmp_path / "plain.mrcast"
    save_project(project, path, _files())

    with zipfile.ZipFile(path) as archive:
        entry = json.loads(archive.read("project.json"))["analyses"][0]
    assert entry["feeding_zones"] is None
    loaded = load_project(path)
    assert loaded.project == project
    with pytest.raises(ValueError, match="no zone label file"):
        read_zone_labels(loaded.files, loaded.project.analyses[0])


def test_feeding_zones_without_a_label_file_round_trip(tmp_path: Path) -> None:
    project = _project(_record(feeding_zones=_zones(results_file=None)))
    path = tmp_path / "no-labels.mrcast"
    save_project(project, path, _files())

    loaded = load_project(path)

    assert loaded.project == project
    with pytest.raises(ValueError, match="no zone label file"):
        read_zone_labels(loaded.files, loaded.project.analyses[0])


def test_feeding_zones_are_plain_json(tmp_path: Path) -> None:
    path = tmp_path / "zones.mrcast"
    labels = zone_labels_npz(_labels(), 2)
    save_project(_project(_record(feeding_zones=_zones())), path, _files(**{LABELS_FILE: labels}))

    with zipfile.ZipFile(path) as archive:
        zones = json.loads(archive.read("project.json"))["analyses"][0]["feeding_zones"]

    assert zones["results_file"] == LABELS_FILE
    assert zones["hot_spots"][1]["index"] == [1, 1, 0]
    assert zones["hot_spots"][1]["warnings"][0]["code"] == "out_of_range"
    assert zones["hot_spots"][1]["undecided_with"] == []
    assert zones["modulus_version"] == "21"
    assert zones["max_radius_shortfall_m"] == 0.0009
    assert zones["connections"] == [
        {
            "zone_a": 1,
            "zone_b": 2,
            "neck_radius_m": 0.0008,
            "neck_radius_uncertainty_m": 0.0008,
            "neck_radius_uncertainty_above_m": 0.0009,
        }
    ]


def test_save_requires_the_zone_label_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=rf"results file '{LABELS_FILE}' .* is missing"):
        save_project(_project(_record(feeding_zones=_zones())), tmp_path / "p.mrcast", _files())


def test_load_reports_a_missing_zone_label_file(tmp_path: Path) -> None:
    path = tmp_path / "p.mrcast"
    labels = zone_labels_npz(_labels(), 2)
    save_project(_project(_record(feeding_zones=_zones())), path, _files(**{LABELS_FILE: labels}))
    damaged = tmp_path / "damaged.mrcast"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(damaged, "w") as out:
        for info in source.infolist():
            if info.filename != LABELS_FILE:
                out.writestr(info, source.read(info))

    with pytest.raises(CorruptedProjectError, match=rf"results file '{LABELS_FILE}' .* missing"):
        load_project(damaged)


# --- the record -------------------------------------------------------------------------


def test_zones_must_be_numbered_from_one_in_order() -> None:
    with pytest.raises(ValidationError, match=r"must be 1, 2, ... in order"):
        _zones(hot_spots=[_hot_spot(2), _hot_spot(1)], connections=[])
    with pytest.raises(ValidationError, match=r"must be 1, 2, ... in order"):
        _zones(hot_spots=[_hot_spot(1), _hot_spot(3)], connections=[])


def test_a_connection_must_refer_to_existing_zones() -> None:
    with pytest.raises(ValidationError, match="beyond the 2 hot spots"):
        _zones(connections=[ZoneConnectionRecord(zone_a=1, zone_b=3, neck_radius_m=0.001)])
    with pytest.raises(ValidationError, match="zone_a must be smaller"):
        ZoneConnectionRecord(zone_a=2, zone_b=2, neck_radius_m=0.001)


def test_a_zone_can_be_undecided_only_with_other_existing_zones() -> None:
    record = _zones(hot_spots=[_hot_spot(1, undecided_with=[2]), _hot_spot(2)])
    assert record.hot_spots[0].undecided_with == [2]
    for others in ([1], [3], [2, 3]):
        with pytest.raises(ValidationError, match="zone 1 can be undecided only with other zones"):
            _zones(hot_spots=[_hot_spot(1, undecided_with=others), _hot_spot(2)])


def test_bounds_that_are_not_known_are_null() -> None:
    neck = ZoneConnectionRecord(zone_a=1, zone_b=2, neck_radius_m=0.001)
    assert neck.neck_radius_uncertainty_m is None
    assert neck.neck_radius_uncertainty_above_m is None
    values = _zones().model_dump()
    del values["max_radius_shortfall_m"]
    assert FeedingZonesRecord.model_validate(values).max_radius_shortfall_m is None


@pytest.mark.parametrize("field", ["modulus_method", "modulus_version"])
def test_the_method_of_the_zone_moduli_is_required(field: str) -> None:
    values = _zones().model_dump()
    del values[field]
    with pytest.raises(ValidationError, match=field):
        FeedingZonesRecord.model_validate(values)


@pytest.mark.parametrize(
    ("current", "older", "newer"),
    [("22", True, False), ("21", False, False), ("9", False, True), ("x", False, False)],
)
def test_the_version_of_the_zone_moduli_is_compared(current: str, older: bool, newer: bool) -> None:
    record = _zones(modulus_version="21")
    assert record.has_older_moduli_than(current) is older
    assert record.has_newer_moduli_than(current) is newer


def test_no_zones_is_a_valid_record() -> None:
    record = _zones(hot_spots=[], connections=[], results_file=None)
    assert record.zone_count == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("zone", 0),
        ("index", (-1, 0, 0)),
        ("inscribed_radius_m", 0.0),
        ("prominence_m", -0.001),
        ("volume_m3", math.nan),
        ("modulus_m", 0.0),
        ("cooling_area_m2", -1.0),
        ("shape_factor", math.inf),
        ("position_m", (0.0, math.nan, 0.0)),
        ("undecided_with", [0]),
    ],
)
def test_invalid_hot_spots_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _hot_spot(**{"zone": 1, field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("method", ""),
        ("modulus_version", ""),
        ("min_prominence_m", -0.001),
        ("max_radius_shortfall_m", -0.001),
        ("results_file", "input/feeding_zones_001.npz"),
        ("results_file", "results/../feeding_zones_001.npz"),
    ],
)
def test_invalid_feeding_zone_records_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _zones(**{field: value})


# --- the zone label file ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone_count", "dtype"),
    [
        (0, np.uint8),
        (255, np.uint8),
        (256, np.uint16),
        (65_535, np.uint16),
        (65_536, np.uint32),
        (2**32, np.uint64),
    ],
)
def test_labels_use_the_smallest_unsigned_type(zone_count: int, dtype: type) -> None:
    assert zone_label_dtype(zone_count) == np.dtype(dtype)


def test_a_negative_zone_count_has_no_label_type() -> None:
    with pytest.raises(ValueError, match="must not be negative"):
        zone_label_dtype(-1)


def test_the_label_file_is_reproducible_and_holds_one_array() -> None:
    first = zone_labels_npz(_labels(), 2)
    assert first == zone_labels_npz(_labels().astype(np.int64), 2)
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        assert archive.namelist() == [f"{ZONE_LABELS_ARRAY}.npy"]
        assert archive.infolist()[0].date_time == (1980, 1, 1, 0, 0, 0)


def test_many_zones_are_stored_in_a_wider_type(tmp_path: Path) -> None:
    labels = np.zeros(SHAPE, dtype=np.int32)
    labels.flat[:] = np.arange(labels.size)
    labels[0, 0, 0] = 300
    spots = [_hot_spot(zone) for zone in range(1, 301)]
    record = _record(feeding_zones=_zones(hot_spots=spots, connections=[]))

    stored = read_zone_labels({LABELS_FILE: zone_labels_npz(labels, 300)}, record)

    assert stored.dtype == np.uint16
    np.testing.assert_array_equal(stored, labels)


@pytest.mark.parametrize(
    ("labels", "zone_count", "message"),
    [
        (np.zeros((4, 3), dtype=np.int32), 2, "three-dimensional"),
        (np.zeros(SHAPE, dtype=np.float32), 2, "must be integers"),
        (np.full(SHAPE, -1, dtype=np.int32), 2, "between 0 and the number of zones 2"),
        (np.full(SHAPE, 3, dtype=np.int32), 2, "between 0 and the number of zones 2"),
    ],
)
def test_bad_labels_are_not_written(labels: NDArray[Any], zone_count: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        zone_labels_npz(labels, zone_count)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not a zip", "cannot be read"),
        (_npz(labels=np.zeros(SHAPE, dtype=np.uint8)), "has no 'zones' array"),
        (_npz(zones=np.zeros((4, 3, 3), dtype=np.uint8)), r"shape \(4, 3, 3\).*\(4, 3, 2\)"),
        (_npz(zones=np.zeros(SHAPE, dtype=np.int32)), "int32 labels; an unsigned"),
        (_npz(zones=np.zeros(SHAPE, dtype=np.float32)), "float32 labels; an unsigned"),
        (_npz(zones=np.full(SHAPE, 3, dtype=np.uint8)), "label 3, but the analysis has 2"),
    ],
)
def test_bad_label_files_are_rejected(content: bytes, message: str) -> None:
    record = _record(feeding_zones=_zones())
    with pytest.raises(CorruptedProjectError, match=message):
        read_zone_labels({LABELS_FILE: content}, record)


def test_a_missing_label_file_is_reported() -> None:
    with pytest.raises(CorruptedProjectError, match="is missing from the project"):
        read_zone_labels({}, _record(feeding_zones=_zones()))


def test_labels_need_the_grid_shape_of_the_analysis() -> None:
    record = _record(grid={"kind": "voxel_grid"}, feeding_zones=_zones())
    with pytest.raises(CorruptedProjectError, match="records no valid shape"):
        read_zone_labels({LABELS_FILE: zone_labels_npz(_labels(), 2)}, record)


def test_label_file_names_count_up() -> None:
    assert next_zone_labels_file({}) == LABELS_FILE
    assert next_zone_labels_file({LABELS_FILE: b""}) == "results/feeding_zones_002.npz"


# --- migration --------------------------------------------------------------------------


def _v3_analysis() -> dict[str, Any]:
    """An analysis entry as schema version 3 wrote it (no feeding_zones)."""
    entry: dict[str, Any] = json.loads(_record().model_dump_json())
    del entry["feeding_zones"]
    return entry


def _v3_project() -> dict[str, Any]:
    return {
        "schema_version": 3,
        "name": "Bracket",
        "units": "SI",
        "casting_model": {
            "path": MODEL_PATH,
            "original_units": "mm",
            "scale_to_m": 1.0e-3,
            "mold_orientation": {"up": [0.0, 0.0, 1.0]},
            "parting_plane": {"offset_m": 0.01},
        },
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
        "analyses": [_v3_analysis(), _v3_analysis()],
    }


def _v2_project() -> dict[str, Any]:
    project = _v3_project()
    project["schema_version"] = 2
    del project["casting_model"]["mold_orientation"]
    del project["casting_model"]["parting_plane"]
    return project


def _write(path: Path, project: dict[str, Any]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", "{}")
        archive.writestr(MODEL_PATH, STL_BYTES)
        archive.writestr(FIELD_FILE, FIELD_BYTES)
    return path


def test_migrate_v3_to_v4_adds_no_feeding_zones_to_every_analysis() -> None:
    original = RawDocuments(project=_v3_project(), provenance={"steps": []})

    migrated = DEFAULT_MIGRATIONS.migrate(original, 3, 4)

    expected = _v3_project()
    expected["schema_version"] = 4
    expected["remarks"] = []
    for entry in expected["analyses"]:
        entry["feeding_zones"] = None
    assert migrated.project == expected
    assert migrated.provenance == {"steps": []}
    assert all("feeding_zones" not in entry for entry in original.project["analyses"])


def test_migrate_v3_to_v4_keeps_existing_feeding_zones() -> None:
    project = _v3_project()
    project["analyses"][0]["feeding_zones"] = {"method": "kept"}

    migrated = migrate_v3_to_v4(RawDocuments(project=project, provenance={}))

    assert migrated.project["analyses"][0]["feeding_zones"] == {"method": "kept"}
    assert migrated.project["analyses"][1]["feeding_zones"] is None


def test_migrate_v3_to_v4_without_analyses() -> None:
    project = {"schema_version": 3, "name": "Empty"}
    migrated = migrate_v3_to_v4(RawDocuments(project=project, provenance={}))
    assert migrated.project == {**project, "remarks": []}


@pytest.mark.parametrize("make", [_v2_project, _v3_project], ids=["v2", "v3"])
def test_older_projects_with_analyses_still_load(tmp_path: Path, make: Any) -> None:
    loaded = load_project(_write(tmp_path / "old.mrcast", make()))

    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION == 4
    assert len(loaded.project.analyses) == 2
    assert all(analysis.feeding_zones is None for analysis in loaded.project.analyses)
    assert loaded.project.analyses[0] == _record()


def test_a_migrated_project_saves_as_version_4(tmp_path: Path) -> None:
    loaded = load_project(_write(tmp_path / "v3.mrcast", _v3_project()))
    path = tmp_path / "v4.mrcast"

    save_project(loaded.project, path, loaded.files)

    with zipfile.ZipFile(path) as archive:
        data = json.loads(archive.read("project.json"))
    assert data["schema_version"] == 4
    assert data["analyses"][0]["feeding_zones"] is None
