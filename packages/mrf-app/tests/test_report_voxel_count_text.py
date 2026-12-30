"""The report shows the voxels across the thinnest wall with the digits of the ``mrf`` command.

``mrf-report`` must not import ``mrf-app``, so the rounding exists in both; this compares them.
A count of 999.92 against a minimum of 1000 read "999.9" in the report and "999.92" in the
command (issue #2316).
"""

import math
import random
from datetime import UTC, datetime

import pytest

from mrfoundry.app.wall_text import voxels_across_significant_text, voxels_across_wall_text
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning
from mrfoundry.report.html import _voxel_count

_MINIMUMS = (0.004, 0.3, 1.0, 4.0, 10.0, 99.0, 100.0, 128.0, 500.0, 1000.0, 1234.5, 1e6)


def _record(voxels: float, minimum: float, *, flagged: bool) -> AnalysisRecord:
    warning = AnalysisWarning(
        code="out_of_range",
        message="too few voxels across the thinnest wall",
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=voxels,
        valid_min=minimum,
        unit="1",
    )
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.003, 0.003, 0.003),
        max_distance_m=0.02,
        thinnest_wall_m=0.012,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=voxels,
        min_voxels_across_wall=minimum,
        warnings=[warning] if flagged else [],
    )


def _texts(voxels: float, minimum: float, *, flagged: bool) -> tuple[str, str]:
    """The count in the report and in the ``mrf`` command."""
    record = _record(voxels, minimum, flagged=flagged)
    command = voxels_across_significant_text(voxels, minimum, record.warnings)
    return _voxel_count(voxels, record), command


@pytest.mark.parametrize(
    ("voxels", "minimum", "flagged", "shown"),
    [
        (999.92, 1000.0, True, "999.92"),
        (999.6, 1000.0, True, "999.60"),
        (127.72, 128.0, True, "127.72"),
        (3.996, 4.0, True, "3.996"),
        (3.5, 4.0, True, "3.5"),
        (999.92, 1000.0, False, "1000"),
        (10.0, 4.0, False, "10"),
    ],
)
def test_the_report_shows_the_voxel_count_of_the_command(
    voxels: float, minimum: float, flagged: bool, shown: str
) -> None:
    assert _texts(voxels, minimum, flagged=flagged) == (shown, shown)


@pytest.mark.parametrize("flagged", [True, False])
def test_the_two_roundings_of_the_voxel_count_agree(flagged: bool) -> None:
    rng = random.Random(2316)
    pairs = [
        (minimum * (1.0 - 10.0 ** rng.uniform(-14.0, 0.0)), minimum)
        for minimum in _MINIMUMS
        for _ in range(100)
    ]
    # One ulp below the minimum, the minimum itself, and a count above it.
    pairs += [(math.nextafter(minimum, 0.0), minimum) for minimum in _MINIMUMS]
    pairs += [(minimum * factor, minimum) for minimum in _MINIMUMS for factor in (1.0, 2.6)]
    for voxels, minimum in pairs:
        report, command = _texts(voxels, minimum, flagged=flagged)
        assert report == command, (voxels, minimum)
        if flagged and voxels < minimum:
            assert float(report) < minimum, (voxels, minimum)


@pytest.mark.parametrize(
    ("voxels", "flagged", "report", "panel"),
    [(10.0, False, "10", "10.0"), (3.5, True, "3.5", "3.50"), (3.996, True, "3.996", "3.996")],
)
def test_the_info_line_of_the_app_differs_on_purpose(
    voxels: float, flagged: bool, report: str, panel: str
) -> None:
    record = _record(voxels, 4.0, flagged=flagged)
    assert _voxel_count(voxels, record) == report
    assert voxels_across_wall_text(voxels, 4.0, record.warnings) == panel
