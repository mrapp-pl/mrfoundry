"""A stored ``-0.0`` is shown as ``0`` in converted and rounded numbers (#1410).

The project format accepts ``-0.0`` where a value must be non-negative (``-0.0 >= 0``) and in
warning values and ranges. The shown text drops the sign; ``data-si``, the tooltip and the
print parentheses keep the exact stored value.
"""

import re
from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    ModulusRecord,
    MoldOrientation,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _project_file(tmp_path: Path) -> Path:
    modulus = ModulusRecord(
        method="volume_over_area",
        version="1",
        modulus_m=0.002,
        volume_m3=-0.0,
        cooling_area_m2=-0.0,
        contact_area_m2=-0.0,
        unattributed_area_m2=-0.0,
        reference_volume_m3=1.0e-6,
    )
    warning = AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity="q_m",
        value=-0.0,
        valid_min=-0.0,
        valid_max=1.0,
        unit="m",
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=-0.0,
        thinnest_wall_m=0.008,
        thinnest_wall_source="estimated",
        thinnest_wall_uncertainty_m=-0.0,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        modulus=modulus,
        warnings=[warning],
        timings_s={"mesh": -0.0},
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(
            path="input/part.stl",
            original_units="mm",
            scale_to_m=0.001,
            mold_orientation=MoldOrientation(up=(0.0, 0.0, 1.0)),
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


def _no_shown_negative_zero(report: str) -> None:
    # A shown number "-0", "-0.0" or "-0.000" followed by a unit or a range separator. The
    # stored value in data-si, the tooltip (after a quote) and print parentheses is not shown.
    shown = r'(?<![("\w.])-0(\.0+)?( (mm|cm2|cm3|s|m)\b|[,\]])'
    assert re.search(shown, report) is None
    assert "valid range [-0" not in report


def test_html_shows_negative_zero_as_zero(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path))
    _no_shown_negative_zero(report)
    assert '<span data-si="-0.0 m" title="-0.0 m">0 mm</span>' in report
    assert '<span data-si="-0.0 m2" title="-0.0 m2">0 cm2</span>' in report
    assert '<span data-si="-0.0 m3" title="-0.0 m3">0 cm3</span>' in report
    assert '<span data-si="-0.0 s" title="-0.0 s">0.000 s</span>' in report
    assert "quantity q_m; value 0 m; valid range [0, 1] m" in report


def test_print_shows_negative_zero_as_zero(tmp_path: Path) -> None:
    report = render_project_file(_project_file(tmp_path), for_print=True)
    _no_shown_negative_zero(report)
    assert "0 mm (-0.0 m)" in report
    assert "0 cm2 (-0.0 m2)" in report
    assert "0 cm3 (-0.0 m3)" in report
    assert "0.000 s (-0.0 s)" in report
    assert "quantity q_m; value 0 m; valid range [0, 1] m" in report
