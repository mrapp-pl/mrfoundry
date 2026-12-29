"""The total computation time of a stored analysis in the CLI and the Distance panel.

Stage times near ``1e308`` (a hand-edited or damaged project) must not raise
``OverflowError``, a stored ``-0.0`` must not print as ``-0.000``, a huge stored time such as
``1e300`` is shown in exponent notation as the report shows it, and the CLI and the app show
the same number of decimals.
"""

import argparse
import io
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import cli_analysis
from mrfoundry.app.time_text import SECONDS_DECIMALS, format_seconds, total_time_s
from mrfoundry.core.units import PLAIN_DECIMAL_MAX
from mrfoundry.project import AnalysisInputRef, AnalysisRecord
from mrfoundry.report.html import _seconds as report_seconds

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

HUGE_S = 1e308
"""A finite stage time whose double overflows a float."""

VERY_LARGE_S = 1e300
"""A finite stage time that fits in a float but is 305 characters as a three-decimal number."""

MILLISECOND_TIMINGS_S = {"grid": 1.25, "edt": 0.0067}
"""Stage times whose total, 1.2567 s, shows a different text at every precision up to 4."""

# (stage times, total text)
CASES = [
    ({"a": 1.0, "b": 0.5}, "1.500"),
    ({"a": -0.0}, "0.000"),
    ({"a": -0.0, "b": -0.0}, "0.000"),
    ({"a": HUGE_S, "b": HUGE_S}, "inf"),
    ({"distance_field": VERY_LARGE_S}, "1e+300"),
    ({"distance_field": 1.5 * VERY_LARGE_S}, "1.5e+300"),
]


def _record(timings_s: dict[str, float]) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=datetime(2026, 12, 16, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.01, 0.01, 0.01),
        max_distance_m=0.05,
        thinnest_wall_m=None,
        thinnest_wall_source=None,
        voxels_across_thinnest_wall=None,
        min_voxels_across_wall=4.0,
        timings_s=timings_s,
    )


# -- the helpers ------------------------------------------------------------------------


def test_total_time_is_the_exact_sum() -> None:
    assert total_time_s([0.1, 0.2, 0.3]) == math.fsum([0.1, 0.2, 0.3])
    assert total_time_s([]) == 0.0


def test_total_time_of_huge_times_is_inf_not_an_exception() -> None:
    assert total_time_s([HUGE_S, HUGE_S]) == math.inf
    assert total_time_s(iter([HUGE_S, HUGE_S, 1.0])) == math.inf


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (1.5, "1.500"),
        (0.0, "0.000"),
        (-0.0, "0.000"),
        (-0.0004, "0.000"),
        (-1.0, "-1.000"),
        (math.inf, "inf"),
        (math.nan, "nan"),
        (VERY_LARGE_S, "1e+300"),
        (-VERY_LARGE_S, "-1e+300"),
        (PLAIN_DECIMAL_MAX, "1e+15"),
        (999_999_999_999.5, "999999999999.500"),
    ],
)
def test_format_seconds(seconds: float, text: str) -> None:
    assert format_seconds(seconds) == text


@pytest.mark.parametrize(
    "seconds",
    [0.0, -0.0, 1.5, 1.2567, 999_999_999_999.5, PLAIN_DECIMAL_MAX, VERY_LARGE_S, HUGE_S],
)
def test_format_seconds_matches_the_report(seconds: float) -> None:
    assert format_seconds(seconds) == report_seconds(seconds)


def _cli_lines(monkeypatch: pytest.MonkeyPatch, command: str, record: AnalysisRecord) -> list[str]:
    """Return the output lines of the CLI ``command`` for the stored analysis ``record``."""
    monkeypatch.setattr(
        cli_analysis, "_run_analysis_step", lambda _args, _err: (Path("p.mrcast"), record, None)
    )
    out = io.StringIO()
    assert getattr(cli_analysis, command)(argparse.Namespace(), out, io.StringIO()) == 0
    return out.getvalue().splitlines()


def _panel_lines(record: AnalysisRecord, point: str) -> list[str]:
    """Return the info text lines of the Distance panel showing ``record``."""
    import numpy as np

    from mrfoundry.analysis.edt_field import distance_field_m
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.mesh import VoxelGrid

    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    panel = FieldPanel()
    panel.decimal_point = lambda: point
    panel.set_result(ShownAnalysis.from_record(record, distance_field_m(grid)))
    return panel.info_text().splitlines()


def _total_text(lines: list[str], pattern: str) -> str:
    """Return the one total time number in ``lines`` that matches ``pattern``."""
    matches = [m.group(1) for line in lines if (m := re.fullmatch(pattern, line))]
    assert len(matches) == 1, lines
    return matches[0]


# -- the CLI and the app together -------------------------------------------------------


@pytest.mark.gui
@pytest.mark.parametrize("point", [".", ","])
@pytest.mark.parametrize("command", ["_run", "_analyze"])
def test_cli_and_app_show_milliseconds(
    qapp: "QApplication", monkeypatch: pytest.MonkeyPatch, command: str, point: str
) -> None:
    assert SECONDS_DECIMALS == 3
    record = _record(MILLISECOND_TIMINGS_S)
    cli_total = _total_text(_cli_lines(monkeypatch, command, record), r"total time: (-?\d+\.\d+) s")
    app_total = _total_text(
        _panel_lines(record, point), rf"Computed in (-?\d+{re.escape(point)}\d+) s"
    )

    for text, sep in ((cli_total, "."), (app_total, point)):
        assert len(text.split(sep)[1]) == SECONDS_DECIMALS
    assert app_total.replace(point, ".") == cli_total
    assert cli_total == "1.257"


# -- the CLI ----------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["_run", "_analyze"])
@pytest.mark.parametrize(("timings_s", "total"), CASES)
def test_cli_prints_the_total_time(
    monkeypatch: pytest.MonkeyPatch, command: str, timings_s: dict[str, float], total: str
) -> None:
    lines = _cli_lines(monkeypatch, command, _record(timings_s))
    assert f"total time: {total} s" in lines
    assert not any("-0.000" in line for line in lines)


def test_cli_stage_times_of_negative_zero_have_no_minus_sign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _record({"grid": -0.0, "edt": 0.25})
    monkeypatch.setattr(
        cli_analysis, "_run_analysis_step", lambda _args, _err: (Path("p.mrcast"), record, None)
    )
    out = io.StringIO()
    cli_analysis._analyze(argparse.Namespace(), out, io.StringIO())
    assert "timings: grid 0.000 s, edt 0.250 s" in out.getvalue().splitlines()


def test_cli_stage_times_of_huge_values_are_short(monkeypatch: pytest.MonkeyPatch) -> None:
    record = _record({"grid": VERY_LARGE_S, "edt": 0.25})
    lines = _cli_lines(monkeypatch, "_analyze", record)
    assert "timings: grid 1e+300 s, edt 0.250 s" in lines
    assert "total time: 1e+300 s" in lines


# -- the Distance panel -----------------------------------------------------------------


@pytest.mark.gui
@pytest.mark.parametrize("point", [".", ","])
@pytest.mark.parametrize(("timings_s", "total"), CASES)
def test_field_panel_shows_the_total_time_like_the_cli(
    qapp: "QApplication", point: str, timings_s: dict[str, float], total: str
) -> None:
    lines = _panel_lines(_record(timings_s), point)
    assert f"Computed in {total.replace('.', point)} s" in lines
