"""A warning value outside its valid range never reads as a range end (#1413).

The value and the range ends of a warning are rounded to six significant digits. A value just
outside the range rounded to the end it crosses (``3.999999`` read ``4`` in ``[4, +inf]``); the
report now shows more digits when the rounded numbers would be equal.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _report(tmp_path: Path, warning: AnalysisWarning, *, for_print: bool) -> str:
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
        thinnest_wall_m=None,
        thinnest_wall_source=None,
        voxels_across_thinnest_wall=None,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=[warning],
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    path = tmp_path / "p.mrcast"
    save_project(
        project, path, {"input/part.stl": b"solid x\nendsolid x\n"}, provenance=Provenance()
    )
    return render_project_file(path, for_print=for_print)


def _warning(value: float, valid_min: float | None, valid_max: float | None) -> AnalysisWarning:
    return AnalysisWarning(
        code="c",
        message="m",
        quantity="voxels_across_thinnest_wall",
        value=value,
        valid_min=valid_min,
        valid_max=valid_max,
        unit="1",
    )


@pytest.mark.parametrize("for_print", [False, True])
def test_a_value_just_below_the_minimum_does_not_read_as_the_minimum(
    tmp_path: Path, for_print: bool
) -> None:
    report = _report(tmp_path, _warning(3.999999, 4.0, None), for_print=for_print)
    assert "quantity voxels_across_thinnest_wall; value 3.999999; valid range [4, +inf]" in report
    assert "value 4;" not in report


@pytest.mark.parametrize("for_print", [False, True])
def test_a_value_just_above_the_maximum_does_not_read_as_the_maximum(
    tmp_path: Path, for_print: bool
) -> None:
    report = _report(tmp_path, _warning(1.0000000000000002, 0.5, 1.0), for_print=for_print)
    assert "value 1.0000000000000002; valid range [0.5, 1]" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_both_ends_get_the_same_digits_as_the_value(tmp_path: Path, for_print: bool) -> None:
    # Six and seven digits read every number "4"; eight tell the value from both ends.
    report = _report(tmp_path, _warning(4.0000004, 3.9999996, 4.0000001), for_print=for_print)
    assert "value 4; valid range" not in report
    assert "value 4.0000004; valid range [3.9999996, 4.0000001]" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_a_value_far_from_the_ends_keeps_six_digits(tmp_path: Path, for_print: bool) -> None:
    report = _report(tmp_path, _warning(2.123456789, 4.0, None), for_print=for_print)
    assert "value 2.12346; valid range [4, +inf]" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_the_most_digits_show_the_stored_numbers(tmp_path: Path, for_print: bool) -> None:
    # 17 digits are needed here; 0.3 is shown as stored, not as 0.29999999999999999.
    report = _report(tmp_path, _warning(0.30000000000000004, None, 0.3), for_print=for_print)
    assert "value 0.30000000000000004; valid range [-inf, 0.3]" in report


@pytest.mark.parametrize("for_print", [False, True])
@pytest.mark.parametrize(
    ("value", "valid_min", "expected"),
    [
        # The rounded value is written plainly and the end in exponent notation (or the other
        # way round), so their texts differ although they are the same number.
        (999999999999999.0, 1e15, "value 999999999999999; valid range [1e+15, +inf]"),
        (9.999999999999999e-16, 1e-15, "value 9.999999999999999e-16; valid range ["),
    ],
)
def test_a_value_does_not_read_as_an_end_written_in_another_notation(
    tmp_path: Path, for_print: bool, value: float, valid_min: float, expected: str
) -> None:
    report = _report(tmp_path, _warning(value, valid_min, None), for_print=for_print)
    assert expected in report
    assert "value 1e-15;" not in report
    assert "value 1000000000000000;" not in report
