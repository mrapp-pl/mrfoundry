"""The total computation time of a stored analysis in the CLI and the Distance panel.

Stage times near ``1e308`` (a hand-edited or damaged project) must not raise
``OverflowError``, a stored ``-0.0`` must not print as ``-0.000``, and the CLI and the app
show the same number of decimals.
"""

import argparse
import io
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import cli_analysis
from mrfoundry.app.time_text import SECONDS_DECIMALS, format_seconds, total_time_s
from mrfoundry.project import AnalysisInputRef, AnalysisRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

HUGE_S = 1e308
"""A finite stage time whose double overflows a float."""

# (stage times, total text)
CASES = [
    ({"a": 1.0, "b": 0.5}, "1.500"),
    ({"a": -0.0}, "0.000"),
    ({"a": -0.0, "b": -0.0}, "0.000"),
    ({"a": HUGE_S, "b": HUGE_S}, "inf"),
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
    ],
)
def test_format_seconds(seconds: float, text: str) -> None:
    assert format_seconds(seconds) == text


def test_cli_and_app_show_milliseconds() -> None:
    assert SECONDS_DECIMALS == 3


# -- the CLI ----------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["_run", "_analyze"])
@pytest.mark.parametrize(("timings_s", "total"), CASES)
def test_cli_prints_the_total_time(
    monkeypatch: pytest.MonkeyPatch, command: str, timings_s: dict[str, float], total: str
) -> None:
    record = _record(timings_s)
    monkeypatch.setattr(
        cli_analysis, "_run_analysis_step", lambda _args: (Path("p.mrcast"), record)
    )
    out, err = io.StringIO(), io.StringIO()
    assert getattr(cli_analysis, command)(argparse.Namespace(), out, err) == 0
    lines = out.getvalue().splitlines()
    assert f"total time: {total} s" in lines
    assert "-0.000" not in out.getvalue()


def test_cli_stage_times_of_negative_zero_have_no_minus_sign(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _record({"grid": -0.0, "edt": 0.25})
    monkeypatch.setattr(
        cli_analysis, "_run_analysis_step", lambda _args: (Path("p.mrcast"), record)
    )
    out = io.StringIO()
    cli_analysis._analyze(argparse.Namespace(), out, io.StringIO())
    assert "timings: grid 0.000 s, edt 0.250 s" in out.getvalue().splitlines()


# -- the Distance panel -----------------------------------------------------------------


@pytest.mark.gui
@pytest.mark.parametrize("point", [".", ","])
@pytest.mark.parametrize(("timings_s", "total"), CASES)
def test_field_panel_shows_the_total_time_like_the_cli(
    qapp: "QApplication", point: str, timings_s: dict[str, float], total: str
) -> None:
    import numpy as np

    from mrfoundry.analysis.edt_field import distance_field_m
    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.mesh import VoxelGrid

    record = _record(timings_s)
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    panel = FieldPanel()
    panel.decimal_point = lambda: point
    panel.set_result(ShownAnalysis.from_record(record, distance_field_m(grid)))
    lines = panel.info_text().splitlines()
    assert f"Computed in {total.replace('.', point)} s" in lines
