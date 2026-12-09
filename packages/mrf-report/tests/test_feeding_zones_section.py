"""The report shows the stored feeding zones record, and nothing without one."""

from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    FeedingZonesRecord,
    HotSpotRecord,
    Project,
    Provenance,
    ZoneConnectionRecord,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
HEADING = "Hot spots and feeding zones"


def _warning(code: str, message: str) -> AnalysisWarning:
    return AnalysisWarning(
        code=code, message=message, quantity="prominence", value=0.001, unit="m", valid_min=0.002
    )


def _record() -> FeedingZonesRecord:
    first = HotSpotRecord(
        zone=1,
        position_m=(0.01, 0.02, 0.03),
        index=(1, 2, 3),
        peak_index=(4, 5, 6),
        core_centroid_m=(0.011, 0.021, 0.031),
        inscribed_radius_m=0.012,
        prominence_m=None,
        volume_m3=2.5e-4,
        modulus_m=0.008,
        cooling_area_m2=3.0e-2,
        contact_area_m2=1.0e-3,
        shape_factor=1.5,
    )
    second = HotSpotRecord(
        zone=2,
        position_m=(0.05, 0.06, 0.07),
        index=(7, 8, 9),
        peak_index=(10, 11, 12),
        core_centroid_m=(0.05, 0.06, 0.07),
        inscribed_radius_m=0.006,
        prominence_m=0.003,
        volume_m3=5.0e-5,
        modulus_m=None,
        cooling_area_m2=1.0e-2,
        warnings=[_warning("zone_two_warn", "zone two modulus is undefined")],
    )
    return FeedingZonesRecord(
        method="mrfoundry.analysis.hot_spots.steepest_ascent_persistence",
        version="2",
        min_prominence_m=0.002,
        hot_spots=[first, second],
        connections=[ZoneConnectionRecord(zone_a=1, zone_b=2, neck_radius_m=0.004)],
        warnings=[_warning("record_warn", "record level warning")],
        results_file="results/feeding_zones_001.npz",
    )


def _report(tmp_path: Path, zones: FeedingZonesRecord | None) -> str:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        min_voxels_across_wall=4.0,
        feeding_zones=zones,
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    files = {"input/part.stl": b"solid x\nendsolid x\n"}
    if zones is not None and zones.results_file is not None:
        files[zones.results_file] = b"labels"
    path = tmp_path / "p.mrcast"
    save_project(project, path, files, provenance=Provenance())
    return render_project_file(path)


def test_every_field_is_shown_as_stored(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    section = report[report.index(HEADING) : report.index("<h2>Assumptions")]
    for expected in (
        "mrfoundry.analysis.hot_spots.steepest_ascent_persistence v2",
        '<span data-si="0.002 m" title="0.002 m">2 mm</span>',  # min prominence
        "results/feeding_zones_001.npz",
        "10, 20, 30 mm",  # position
        "(1, 2, 3)",
        "(4, 5, 6)",
        "11, 21, 31 mm",  # core centroid
        '<span data-si="0.012 m" title="0.012 m">12 mm</span>',  # inscribed radius
        '<span data-si="0.003 m" title="0.003 m">3 mm</span>',  # prominence
        '<span data-si="0.00025 m3" title="0.00025 m3">250 cm3</span>',  # volume
        '<span data-si="0.008 m" title="0.008 m">8 mm</span>',  # modulus
        '<span data-si="0.03 m2" title="0.03 m2">300 cm2</span>',  # cooling area
        '<span data-si="0.001 m2" title="0.001 m2">10 cm2</span>',  # contact area
        "<td>1.5</td>",  # k
        "none (highest of its body)",
        "undefined",
        '<span data-si="0.004 m" title="0.004 m">4 mm</span>',  # neck radius
    ):
        assert expected in section


def test_labels_and_limits_are_stated(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    assert "(geometric method)" in report
    assert "Corner overheating, cores and chills are not modeled." in report
    assert "k (comparison only)" in report
    assert "for comparison only, not a classification" in report
    assert "TODO(source)" in report


def test_warnings_use_the_warning_block_form(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    assert "<strong>record_warn</strong>: record level warning" in report
    assert "<strong>zone_two_warn</strong>: zone two modulus is undefined" in report
    assert "Warnings of zone 2" in report
    assert "Warnings of zone 1" not in report
    assert "quantity prominence; value 0.001 m; valid range [0.002, +inf] m" in report


def test_no_record_gives_no_section(tmp_path: Path) -> None:
    report = _report(tmp_path, None)
    assert HEADING not in report
    assert "feeding-zones" not in report


def test_section_comes_before_the_closing_sections(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    assert report.index(HEADING) < report.index("<h2>Sources and validity ranges</h2>")
    assert report.rindex("<h2>") == report.index("<h2>Hashes</h2>")
