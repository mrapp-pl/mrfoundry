"""Feeding zones of an opened project (mrfoundry.app.stored_feeding_zones)."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.hot_spots import HOT_SPOT_METHOD, HOT_SPOT_METHOD_VERSION
from mrfoundry.app.feeding_zone_rows import MISSING, neck_rows, zone_rows
from mrfoundry.app.stored_feeding_zones import ZONE_METHOD_MISMATCH_CODE, load_stored_feeding_zones
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    CorruptedProjectError,
    FeedingZonesRecord,
    HotSpotRecord,
    LoadedProject,
    Project,
    ZoneConnectionRecord,
    load_project,
    save_project,
)
from mrfoundry.project.feeding_zones import zone_labels_npz

NOW = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/bracket.stl"
FIELD_FILE = "results/distance_field_001.npz"
LABELS_FILE = "results/feeding_zones_001.npz"
SHAPE = (4, 3, 2)


def _warning() -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="test warning",
        quantity="voxels_across_inscribed_radius",
        value=2.0,
        valid_min=4.0,
        unit="1",
    )


def _spot(zone: int, **overrides: Any) -> HotSpotRecord:
    values: dict[str, Any] = {
        "zone": zone,
        "position_m": (0.0015 * zone, 0.001, 0.0005),
        "index": (zone, 1, 0),
        "peak_index": (zone, 1, 0),
        "core_centroid_m": (0.002 * zone, 0.001, 0.0006),
        "inscribed_radius_m": 0.002 / zone,
        "prominence_m": None if zone == 1 else 0.0002,
        "volume_m3": 1.2e-8,
        "modulus_m": 0.0004 if zone == 1 else None,
        "cooling_area_m2": 3.0e-5,
        "contact_area_m2": 6.0e-6,
        "shape_factor": 5.0 if zone == 1 else None,
        "warnings": [_warning()] if zone == 2 else [],
    }
    values.update(overrides)
    return HotSpotRecord(**values)


def _zones(**overrides: Any) -> FeedingZonesRecord:
    values: dict[str, Any] = {
        "method": "test.method",
        "version": "1",
        "min_prominence_m": 0.0001,
        "hot_spots": [_spot(1), _spot(2)],
        "connections": [ZoneConnectionRecord(zone_a=1, zone_b=2, neck_radius_m=0.0008)],
        "warnings": [_warning()],
        "results_file": LABELS_FILE,
    }
    values.update(overrides)
    return FeedingZonesRecord(**values)


def _analysis(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "1",
        "created_at": NOW,
        "input_model": AnalysisInputRef(
            path=MODEL_PATH, sha256="0" * 63 + "a", source_unit="mm", scale_to_m=1.0e-3
        ),
        "grid": {"kind": "voxel_grid", "shape": list(SHAPE), "spacing_m": [0.001] * 3},
        "spacing_m": (0.001, 0.001, 0.001),
        "max_distance_m": 0.002,
        "min_voxels_across_wall": 4.0,
        "results_file": FIELD_FILE,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _project(*analyses: AnalysisRecord) -> Project:
    return Project(
        name="Bracket",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=1e-3),
        created_at=NOW,
        modified_at=NOW,
        analyses=list(analyses),
    )


def _labels() -> np.ndarray:
    labels = np.zeros(SHAPE, dtype=np.int32)
    labels[1:3, :, :] = 1
    labels[3, :, :] = 2
    return labels


def _save(tmp_path: Path, project: Project, **extra: bytes) -> LoadedProject:
    files = {MODEL_PATH: b"solid x\nendsolid x\n", FIELD_FILE: b"PK\x05\x06" + bytes(18), **extra}
    path = tmp_path / "p.mrcast"
    save_project(project, path, files)
    return load_project(path)


def test_reopened_project_gives_the_stored_zones(tmp_path: Path) -> None:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones())),
        **{LABELS_FILE: zone_labels_npz(_labels(), 2)},
    )
    stored = load_stored_feeding_zones(loaded)
    assert stored is not None
    assert stored.zone_count == 2
    assert stored.labels is not None
    assert stored.labels.dtype == np.uint8
    assert np.array_equal(stored.labels, _labels())
    assert [zone.zone for zone in stored.zones] == [1, 2]
    assert stored.zones[0].position_m == (0.0015, 0.001, 0.0005)
    assert stored.zones[0].prominence_m is None
    assert stored.zones[1].modulus_m is None
    assert stored.zones[1].shape_factor is None
    assert len(stored.zones[1].warnings) == 1
    assert [(n.zone_a, n.zone_b, n.neck_radius_m) for n in stored.necks] == [(1, 2, 0.0008)]
    assert len(stored.warnings) == 1


def test_rows_come_from_the_stored_values(tmp_path: Path) -> None:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones())),
        **{LABELS_FILE: zone_labels_npz(_labels(), 2)},
    )
    stored = load_stored_feeding_zones(loaded)
    assert stored is not None
    # the same texts as from the workflow types built by hand from the same numbers
    assert stored.zone_rows() == zone_rows(stored.zones)
    rows = stored.zone_rows(",")
    assert rows[0].zone == "1"
    assert rows[0].position_mm == ("1,5", "1", "0,5")
    assert rows[0].modulus_mm == "0,4"
    assert rows[0].prominence_mm == MISSING
    assert rows[1].modulus_mm == MISSING
    assert rows[1].shape_factor == MISSING
    assert rows[1].warning_count == "1"
    assert stored.neck_rows() == neck_rows(stored.necks)
    assert stored.neck_rows()[0].cells() == ("1", "2", "0.8")


def test_markers_come_from_the_stored_values(tmp_path: Path) -> None:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones())),
        **{LABELS_FILE: zone_labels_npz(_labels(), 2)},
    )
    stored = load_stored_feeding_zones(loaded)
    assert stored is not None
    markers = stored.hot_spot_markers()
    assert len(markers) == 2
    assert markers.label_texts == ["1", "2"]
    assert markers.markers[0].center_m == (0.0015, 0.001, 0.0005)
    assert markers.markers[0].radius_m == 0.002
    assert markers.markers[1].radius_m == 0.001
    assert markers.markers[0].core_centroid_m is None
    assert markers.core_points_m.shape == (0, 3)
    with_cores = stored.hot_spot_markers(include_cores=True)
    assert with_cores.markers[1].core_centroid_m == (0.004, 0.001, 0.0006)
    assert with_cores.core_points_m.shape == (2, 3)


def test_analysis_can_be_chosen_by_index_or_record(tmp_path: Path) -> None:
    plain = _analysis()
    with_zones = _analysis(feeding_zones=_zones())
    loaded = _save(
        tmp_path, _project(plain, with_zones), **{LABELS_FILE: zone_labels_npz(_labels(), 2)}
    )
    assert load_stored_feeding_zones(loaded, 0) is None
    by_index = load_stored_feeding_zones(loaded, 1)
    by_record = load_stored_feeding_zones(loaded, loaded.project.analyses[1])
    assert by_index is not None
    assert by_record is not None
    assert by_index.zone_count == by_record.zone_count == 2
    # the default is the last analysis
    assert load_stored_feeding_zones(loaded) is not None
    with pytest.raises(IndexError):
        load_stored_feeding_zones(loaded, 2)


def test_analysis_without_zones_and_project_without_analysis(tmp_path: Path) -> None:
    # a project that stores no feeding zones (as every project of schema version 3)
    assert load_stored_feeding_zones(_save(tmp_path, _project(_analysis()))) is None
    assert load_stored_feeding_zones(_save(tmp_path, _project())) is None


def test_record_without_a_label_file_still_gives_the_zones(tmp_path: Path) -> None:
    loaded = _save(tmp_path, _project(_analysis(feeding_zones=_zones(results_file=None))))
    stored = load_stored_feeding_zones(loaded)
    assert stored is not None
    assert stored.labels is None
    assert stored.zone_count == 2


def test_missing_label_file_is_an_error_naming_the_file(tmp_path: Path) -> None:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones())),
        **{LABELS_FILE: zone_labels_npz(_labels(), 2)},
    )
    files = {name: data for name, data in loaded.files.items() if name != LABELS_FILE}
    with pytest.raises(CorruptedProjectError, match=r"feeding_zones_001.npz"):
        load_stored_feeding_zones(replace(loaded, files=files))


def test_corrupted_label_file_is_an_error_naming_the_file(tmp_path: Path) -> None:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones())),
        **{LABELS_FILE: b"not an npz"},
    )
    with pytest.raises(CorruptedProjectError, match=r"feeding_zones_001.npz"):
        load_stored_feeding_zones(loaded)


def _stored_with(tmp_path: Path, **overrides: Any) -> Any:
    loaded = _save(
        tmp_path,
        _project(_analysis(feeding_zones=_zones(**overrides))),
        **{LABELS_FILE: zone_labels_npz(_labels(), 2)},
    )
    stored = load_stored_feeding_zones(loaded)
    assert stored is not None
    return stored


def test_other_method_version_gives_a_warning_and_keeps_the_stored_zones(
    tmp_path: Path,
) -> None:
    stored = _stored_with(tmp_path, method=HOT_SPOT_METHOD, version="1")
    mismatch = stored.method_mismatch
    assert mismatch is not None
    assert mismatch.code == ZONE_METHOD_MISMATCH_CODE
    assert (mismatch.stored_method, mismatch.stored_version) == (HOT_SPOT_METHOD, "1")
    assert (mismatch.current_method, mismatch.current_version) == (
        HOT_SPOT_METHOD,
        HOT_SPOT_METHOD_VERSION,
    )
    assert [zone.zone for zone in stored.zones] == [1, 2]


def test_other_method_name_gives_a_warning(tmp_path: Path) -> None:
    stored = _stored_with(tmp_path, method="other.method", version=HOT_SPOT_METHOD_VERSION)
    assert stored.method_mismatch is not None
    assert stored.method_mismatch.stored_method == "other.method"


def test_current_method_version_gives_no_warning(tmp_path: Path) -> None:
    stored = _stored_with(tmp_path, method=HOT_SPOT_METHOD, version=HOT_SPOT_METHOD_VERSION)
    assert stored.method_mismatch is None
