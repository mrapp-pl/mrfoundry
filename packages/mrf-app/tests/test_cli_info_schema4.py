"""``mrf info`` shows the stored feeding zones and the caster remarks (schema version 4)."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import cli
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CasterRemark,
    FeedingZonesRecord,
    HotSpotRecord,
    Project,
    ZoneConnectionRecord,
    save_project,
)

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)
FIELD_FILE = "results/distance_field_001.npz"
METHOD = "mrfoundry.analysis.hot_spots.steepest_ascent_persistence"


def _hot_spot(zone: int) -> HotSpotRecord:
    return HotSpotRecord(
        zone=zone,
        position_m=(0.0015, 0.001, 0.0005),
        index=(1, 1, 0),
        peak_index=(1, 1, 0),
        core_centroid_m=(0.0015, 0.001, 0.0005),
        inscribed_radius_m=0.001,
        prominence_m=None if zone == 1 else 0.0002,
        volume_m3=1.2e-8,
        modulus_m=0.0004,
        cooling_area_m2=3.0e-5,
        contact_area_m2=6.0e-6,
        shape_factor=2.5,
    )


def _record(zones: FeedingZonesRecord | None) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="1",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/bracket.stl", sha256="0" * 63 + "a", source_unit="mm", scale_to_m=1.0e-3
        ),
        grid={"kind": "voxel_grid", "shape": [4, 3, 2], "spacing_m": [0.001] * 3},
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.001,
        min_voxels_across_wall=4.0,
        results_file=FIELD_FILE,
        feeding_zones=zones,
    )


def _save(tmp_path: Path, **project_fields: Any) -> Path:
    project = Project(name="Bracket", created_at=NOW, modified_at=NOW, **project_fields)
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, {FIELD_FILE: b"PK\x05\x06" + bytes(18)})
    return path


def test_zones_and_remarks_are_counted(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    zones = FeedingZonesRecord(
        method=METHOD,
        version="5",
        modulus_method="mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        modulus_version="21",
        min_prominence_m=0.0017,
        hot_spots=[_hot_spot(1), _hot_spot(2)],
        connections=[ZoneConnectionRecord(zone_a=1, zone_b=2, neck_radius_m=0.0008)],
        warnings=[AnalysisWarning(code="out_of_range", message=text) for text in ("a", "b")],
        results_file=None,
    )
    remarks = (
        CasterRemark(text="Pour at 1420 C", created_at=NOW),
        CasterRemark(text="Line one\nLine two", created_at=NOW),
    )
    path = _save(tmp_path, analyses=[_record(zones)], remarks=remarks)
    before = path.read_bytes()
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert f"  feeding zones: 2 ({METHOD} v5, 1 neck, 2 warnings)\n" in out
    assert "remarks: 2\n" in out
    assert "  remark 1 (2027-01-15T10:00:00+00:00): Pour at 1420 C\n" in out
    assert "  remark 2 (2027-01-15T10:00:00+00:00): Line one\n    Line two\n" in out
    assert out.index("feeding zones:") < out.index("remarks: 2") < out.index("workflow step 1")
    assert path.read_bytes() == before  # nothing is written


def test_without_zones_and_remarks_no_new_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _save(tmp_path, analyses=[_record(None)])
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "feeding zones" not in out
    assert "remark" not in out
