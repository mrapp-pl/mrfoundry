"""Feeding zones of an opened project (mrfoundry.app.stored_feeding_zones)."""

from dataclasses import fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    max_radius_shortfall_m,
)
from mrfoundry.analysis.modulus import MODULUS_METHOD, MODULUS_METHOD_VERSION
from mrfoundry.app.feeding_zone_rows import MISSING, neck_rows, zone_rows
from mrfoundry.app.stored_feeding_zones import (
    ZONE_METHOD_MISMATCH_CODE,
    ZONE_MODULUS_MISMATCH_CODE,
    load_stored_feeding_zones,
)
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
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
from mrfoundry.workflow import (
    FeedingZone,
    FeedingZoneAnalysis,
    analyze_casting_model,
    analyze_hot_spots,
)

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
        "modulus_method": "test.modulus",
        "modulus_version": "1",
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
    assert stored.zone_rows() == zone_rows(stored.zones, (0.001, 0.001, 0.001))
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


@pytest.mark.parametrize(
    ("method", "version", "differs"),
    [
        (MODULUS_METHOD, MODULUS_METHOD_VERSION, False),
        (MODULUS_METHOD, "1", True),
        ("other.modulus", MODULUS_METHOD_VERSION, True),
    ],
)
def test_moduli_of_another_method_or_version_give_a_warning_of_their_own(
    tmp_path: Path, method: str, version: str, differs: bool
) -> None:
    stored = _stored_with(
        tmp_path,
        method=HOT_SPOT_METHOD,
        version=HOT_SPOT_METHOD_VERSION,
        modulus_method=method,
        modulus_version=version,
    )
    assert stored.method_mismatch is None
    mismatch = stored.modulus_mismatch
    assert (mismatch is not None) is differs
    if mismatch is not None:
        assert mismatch.code == ZONE_MODULUS_MISMATCH_CODE
        assert (mismatch.stored_method, mismatch.stored_version) == (method, version)
        assert (mismatch.current_method, mismatch.current_version) == (
            MODULUS_METHOD,
            MODULUS_METHOD_VERSION,
        )


def _record_of(result: FeedingZoneAnalysis, labels_file: str) -> FeedingZonesRecord:
    """The record of a result of a new analysis.

    The step that will store zones must leave ``max_radius_shortfall_m`` out where the panel
    does not show it (``FeedingZonePanel._radius_shortfall_m``).
    """
    return FeedingZonesRecord(
        method=HOT_SPOT_METHOD,
        version=HOT_SPOT_METHOD_VERSION,
        modulus_method=MODULUS_METHOD,
        modulus_version=MODULUS_METHOD_VERSION,
        min_prominence_m=result.min_prominence_m,
        max_radius_shortfall_m=max_radius_shortfall_m(result.hot_spots.field),
        hot_spots=[
            HotSpotRecord(
                zone=zone.zone,
                position_m=zone.position_m,
                index=zone.index,
                peak_index=spot.peak_index,
                core_centroid_m=spot.core_centroid_m,
                inscribed_radius_m=zone.inscribed_radius_m,
                prominence_m=zone.prominence_m,
                volume_m3=zone.volume_m3,
                modulus_m=zone.modulus_m,
                cooling_area_m2=zone.cooling_area_m2,
                contact_area_m2=zone.contact_area_m2,
                shape_factor=zone.shape_factor,
                warnings=list(zone.warnings),
                undecided_with=list(zone.undecided_with),
            )
            for zone, spot in zip(result.zones, result.hot_spots.hot_spots, strict=True)
        ],
        connections=[
            ZoneConnectionRecord(
                zone_a=neck.zone_a,
                zone_b=neck.zone_b,
                neck_radius_m=neck.neck_radius_m,
                neck_radius_uncertainty_m=neck.neck_radius_uncertainty_m,
                neck_radius_uncertainty_above_m=neck.neck_radius_uncertainty_above_m,
            )
            for neck in result.necks
        ],
        warnings=list(result.warnings),
        results_file=labels_file,
    )


def _dumbbell_zones(spacing_m: float) -> FeedingZoneAnalysis:
    """Two cubes joined by a thin bar: two zones with a neck."""
    boxes = boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
            ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04)),
            ((0.04, 0.015, 0.015), (0.08, 0.025, 0.025)),
        ]
    )
    mesh = SurfaceMesh(vertices_m=boxes.vertices, faces=boxes.faces)
    return analyze_hot_spots(analyze_casting_model(mesh, spacing_m=spacing_m), mesh)


def test_a_stored_result_reads_back_as_it_was_computed(tmp_path: Path) -> None:
    """A field that the analysis gains and the record lacks fails here, unless it is listed."""
    not_stored = {"thick_part"}
    result = _dumbbell_zones(0.004)
    # A zone with a warning about undecided metal, which this simple shape does not have.
    zones = (replace(result.zones[0], undecided_with=(2,)), *result.zones[1:])
    result = replace(result, zones=zones)
    grid = result.hot_spots.field.grid
    labels = zone_labels_npz(result.hot_spots.zones, len(result.zones))
    analysis = _analysis(
        feeding_zones=_record_of(result, LABELS_FILE),
        grid={"kind": "voxel_grid", "shape": list(grid.shape)},
        spacing_m=grid.spacing_m,
    )

    stored = load_stored_feeding_zones(_save(tmp_path, _project(analysis), **{LABELS_FILE: labels}))

    assert stored is not None
    assert len(result.zones) == 2
    for before, after in zip(result.zones, stored.zones, strict=True):
        for field in fields(FeedingZone):
            if field.name not in not_stored:
                assert getattr(after, field.name) == getattr(before, field.name), field.name
    assert stored.spacing_m == grid.spacing_m
    assert stored.necks == result.necks
    assert [neck.connection_shown for neck in stored.necks] == [False]
    assert stored.warnings == result.warnings
    assert stored.labels is not None
    assert np.array_equal(stored.labels, result.hot_spots.zones)
    assert stored.record.max_radius_shortfall_m == max_radius_shortfall_m(result.hot_spots.field)
    assert stored.zone_rows() == zone_rows(result.zones, grid.spacing_m)
    assert stored.neck_rows() == neck_rows(result.necks)
