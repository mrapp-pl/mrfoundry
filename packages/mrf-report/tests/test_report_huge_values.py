"""A huge stored length, area or volume is shown as its SI value, never as ``inf`` (#1173).

The project format accepts any finite length, area and volume. Converting a value above about
1.8e305 m (1.8e304 m2, 1.8e302 m3) to mm, cm2 or cm3 overflows to infinity, so the report
shows the stored SI value with its SI unit instead. A huge stored duration is shown in exponent
notation instead of hundreds of digits (#1174).
"""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    ModulusRecord,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
# Finite values whose conversion to mm, cm2 and cm3 overflows a float. Test data only.
HUGE_LENGTH_M = 1e306
HUGE_AREA_M2 = 1e305
HUGE_VOLUME_M3 = 1e304
# A finite duration whose three-decimal text would be hundreds of digits long (#1174).
HUGE_DURATION_S = 1e300


def _project_file(tmp_path: Path) -> Path:
    modulus = ModulusRecord(
        method="volume_over_area",
        version="1",
        modulus_m=HUGE_LENGTH_M,
        volume_m3=HUGE_VOLUME_M3,
        cooling_area_m2=HUGE_AREA_M2,
        contact_area_m2=1.0e-3,
        unattributed_area_m2=2.0e-3,
        reference_volume_m3=HUGE_VOLUME_M3,
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(HUGE_LENGTH_M, 0.004, 0.004),
        max_distance_m=HUGE_LENGTH_M,
        thinnest_wall_m=HUGE_LENGTH_M,
        thinnest_wall_source="estimated",
        thinnest_wall_uncertainty_m=HUGE_LENGTH_M,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        modulus=modulus,
        timings_s={"distance_field": HUGE_DURATION_S, "mesh": 0.5},
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(
            path="input/part.stl",
            original_units="mm",
            scale_to_m=0.001,
            mold_orientation=MoldOrientation(up=(0.0, 0.0, 1.0)),
            parting_plane=PartingPlane(offset_m=-HUGE_LENGTH_M),
        ),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    path = tmp_path / "p.mrcast"
    save_project(
        project, path, {"input/part.stl": b"solid x\nendsolid x\n"}, provenance=Provenance()
    )
    return path


def _no_infinite_text(report: str) -> None:
    assert re.search(r"\b(inf|nan) (mm|cm2|cm3)\b", report) is None


def test_html_shows_huge_values_in_si(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path))
    _no_infinite_text(report)
    length = '<span data-si="1e+306 m" title="1e+306 m">1e+306 m</span>'
    assert f"<th>Voxel spacing (x, y, z)</th><td>{length} x " in report
    assert f"<th>Solidification modulus</th><td>{length}</td>" in report
    assert f"<th>Largest distance</th><td>{length}</td>" in report
    assert f"{length} ± {length} (estimated, " in report
    volume = '<span data-si="1e+304 m3" title="1e+304 m3">1e+304 m3</span>'
    assert f"<th>Modulus volume V</th><td>{volume}</td>" in report
    assert f"<th>Model volume (reference)</th><td>{volume}</td>" in report
    assert '<span data-si="1e+305 m2" title="1e+305 m2">1e+305 m2</span>' in report
    offset = '<span data-si="-1e+306 m" title="-1e+306 m">-1e+306 m</span>'
    assert f"flat, {offset} from the model origin" in report
    # Ordinary values in the same report are still converted.
    assert '<span data-si="0.004 m" title="0.004 m">4 mm</span>' in report


def test_print_shows_huge_values_in_si_once(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path), for_print=True)
    _no_infinite_text(report)
    assert "1e+306 m (1e+306 m)" not in report
    assert "1e+306 m ± 1e+306 m (estimated, " in report
    row = '<th width="35%" align="left">{}</th><td>{}</td>'
    spacing = "1e+306 m x 4 mm (0.004 m) x 4 mm (0.004 m)"
    assert row.format("Voxel spacing (x, y, z)", spacing) in report
    assert row.format("Largest distance", "1e+306 m") in report
    assert row.format("Solidification modulus", "1e+306 m") in report
    assert row.format("Modulus volume V", "1e+304 m3") in report
    assert row.format("Model volume (reference)", "1e+304 m3") in report
    assert "1e+305 m2</td>" in report
    assert "flat, -1e+306 m from the model origin" in report
    # Ordinary values in the same report are still converted, with the SI value after them.
    assert "4 mm (0.004 m)" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_no_infinite_number_is_shown(tmp_path: Path, for_print: bool) -> None:
    report = render_project_file(_project_file(tmp_path), for_print=for_print)
    assert re.search(r">\s*(inf|nan)\b|\b(inf|nan) \(", report) is None


def test_html_shows_a_huge_duration_in_exponent_notation(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path))
    huge = '<span data-si="1e+300 s" title="1e+300 s">1e+300 s</span>'
    ordinary = '<span data-si="0.5 s" title="0.5 s">0.500 s</span>'
    assert f"<th>Timings</th><td>distance_field {huge}, mesh {ordinary}</td>" in report


def test_print_shows_a_huge_duration_in_exponent_notation(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path), for_print=True)
    row = '<th width="35%" align="left">Timings</th><td>{}</td>'
    assert row.format("distance_field 1e+300 s, mesh 0.500 s (0.5 s)") in report
