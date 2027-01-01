"""The report shows the stored feeding zones record, and nothing without one."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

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
        version="5",
        modulus_method="mrfoundry.analysis.modulus.region_volume_over_cooling_area",
        modulus_version="21",
        min_prominence_m=0.002,
        max_radius_shortfall_m=0.0035,
        hot_spots=[first, second],
        connections=[
            ZoneConnectionRecord(
                zone_a=1,
                zone_b=2,
                neck_radius_m=0.004,
                neck_radius_uncertainty_m=0.0015,
                neck_radius_uncertainty_above_m=0.0025,
            )
        ],
        warnings=[_warning("record_warn", "record level warning")],
        results_file="results/feeding_zones_001.npz",
    )


def _report(tmp_path: Path, zones: FeedingZonesRecord | None, **options: Any) -> str:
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
    return render_project_file(path, **options)


def test_every_field_is_shown_as_stored(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    section = report[report.index(HEADING) : report.index("<h2>Assumptions")]
    for expected in (
        "mrfoundry.analysis.hot_spots.steepest_ascent_persistence v5",
        '<span data-si="0.002 m" title="0.002 m">2 mm</span>',  # min prominence
        "results/feeding_zones_001.npz",
        "region_volume_over_cooling_area v21",
        ">3.5 mm</span> (because of the voxel grid",
        ">10 mm</span>, <span",  # position
        ">30 mm</span></td>",
        "(1, 2, 3)",
        "(4, 5, 6)",
        ">11 mm</span>, <span",  # core centroid
        ">31 mm</span></td>",
        '<span data-si="0.012 m" title="0.012 m">12 mm</span>',  # inscribed radius
        '<span data-si="0.003 m" title="0.003 m">3 mm</span>',  # prominence
        '<span data-si="0.00025 m3" title="0.00025 m3">250 cm3</span>',  # volume
        '<span data-si="0.008 m" title="0.008 m">8 mm</span>',  # modulus
        '<span data-si="0.03 m2" title="0.03 m2">300 cm2</span>',  # cooling area
        '<span data-si="0.001 m2" title="0.001 m2">10 cm2</span>',  # contact area
        '<td><span data-si="1.5" title="1.5">1.5</span></td>',  # k
        "none (highest of its body)",
        "undefined",
        '<span data-si="0.004 m" title="0.004 m">4 mm</span>',  # neck radius
        ">1.5 mm</span>",  # its uncertainty
        ">2.5 mm</span>",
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
    assert report.index("Analysis 1:") < report.index(HEADING)
    assert report.index(HEADING) < report.index("<h2>Sources and validity ranges</h2>")
    assert report.rindex("<h2>") == report.index("<h2>Hashes</h2>")


def test_the_note_names_only_what_the_project_does_not_store(tmp_path: Path) -> None:
    missing = "hot spots, feeding zones, necks, feeding routes"
    assert missing in _report(tmp_path, None)
    report = _report(tmp_path, _record())
    assert missing not in report
    assert "holds only what the project stores: feeding routes, solidification times" in report


def test_the_warnings_of_the_zones_are_in_the_summary(tmp_path: Path) -> None:
    row = "<th>Warnings of all hot spots and feeding zones</th>"
    assert row not in _report(tmp_path, None)
    assert row + '<td><span data-si="1" title="1">1</span>' in _report(tmp_path, _record())


def test_both_methods_are_in_the_sources_table(tmp_path: Path) -> None:
    report = _report(tmp_path, _record())
    sources = report[report.index("<h2>Sources") :]
    for quantity, method in (
        ("Hot spots, feeding zones and necks", "steepest_ascent_persistence v5"),
        ("Moduli of the feeding zones", "region_volume_over_cooling_area v21"),
    ):
        row = sources[sources.index(f"<td>{quantity}</td>") :]
        assert row.index("TODO(source)") < row.index(method) < row.index("</tr>")


@pytest.mark.parametrize(
    ("current", "note"),
    [
        (None, None),
        ("21", None),
        ("22", "computed with an older modulus method (v21, current v22); run the analysis again"),
        ("20", "computed with a newer version of mrFOUNDRY (modulus method v21"),
    ],
)
def test_moduli_of_another_method_version_have_a_note(
    tmp_path: Path, current: str | None, note: str | None
) -> None:
    report = _report(tmp_path, _record(), current_modulus_version=current)
    section = report[report.index(f">{HEADING}") : report.index("<h2>Assumptions")]
    assert ("Modulus note" in section) is (note is not None)
    if note is not None:
        assert note in section


def test_unknown_bounds_and_an_unclear_neck_are_said(tmp_path: Path) -> None:
    unknown = ZoneConnectionRecord(zone_a=1, zone_b=2, neck_radius_m=0.004)
    unclear = unknown.model_copy(
        update={"neck_radius_uncertainty_m": 0.004, "neck_radius_uncertainty_above_m": 0.001}
    )
    no_connection = "the voxel grid cannot tell whether the zones are connected here"
    zones = _record().model_copy(update={"connections": [unknown], "max_radius_shortfall_m": None})
    report = _report(tmp_path, zones)
    assert (
        "<th>Largest sphere larger than the inscribed radius by up to</th><td>not known" in report
    )
    assert report.count("<td>not known</td>") == 3
    assert no_connection not in report
    assert no_connection in _report(
        tmp_path, _record().model_copy(update={"connections": [unclear]})
    )


@pytest.mark.parametrize(
    "quantity", ["modulus_unresolved_walls", "zone_block_modulus", "modulus_for_riser_unknown"]
)
def test_a_modulus_that_is_not_for_a_riser_says_so(tmp_path: Path, quantity: str) -> None:
    text = "(not for a riser: see the warnings)"
    zones = _record()
    assert text not in _report(tmp_path, zones)
    warning = _warning("low_confidence", "size the riser from 9 mm").model_copy(
        update={"quantity": quantity}
    )
    first = zones.hot_spots[0].model_copy(update={"warnings": [warning]})
    report = _report(tmp_path, zones.model_copy(update={"hot_spots": [first, zones.hot_spots[1]]}))
    assert report.count(f">8 mm</span> {text}") == 1


def test_stored_text_is_escaped(tmp_path: Path) -> None:
    hostile = "<script>alert(1)</script>\u202e"
    zones = _record().model_copy(
        update={
            "method": hostile,
            "version": hostile,
            "modulus_method": hostile,
            "modulus_version": hostile,
            "warnings": [_warning(hostile, hostile)],
        }
    )
    report = _report(tmp_path, zones)
    assert "<script>" not in report
    assert report.count("\u202e") == report.count("\u202c") > 0
    path_report = _report(tmp_path, _record().model_copy(update={"results_file": "results/&.npz"}))
    assert "results/&amp;.npz" in path_report


def test_the_print_variant_gives_the_stored_values_in_line(tmp_path: Path) -> None:
    report = _report(tmp_path, _record(), for_print=True)
    section = report[report.index(f">{HEADING}") : report.index("<h2>Assumptions")]
    assert "4 mm (0.004 m)" in section
    assert "data-si" not in section
    assert '<table cellpadding="4" cellspacing="0"><thead>' in section
