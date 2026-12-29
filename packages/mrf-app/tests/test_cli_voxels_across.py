"""``mrf analyze`` and ``mrf info`` never show a flagged voxel count as the minimum.

A count of 3.996 voxels across the thinnest wall against a minimum of 4 would round to "4"
with three significant digits and read "4 voxels across; at least 4 needed", although the
grid is too coarse. The CLI uses the rule of the desktop app (:mod:`mrfoundry.app.wall_text`).

The extra decimals belong to a count the analysis flags as too few. A given wall gets exactly
the minimum across it; the layout rounding may leave a hair less (3.9999999), which the check
accepts, so such a count reads "4", not "3.9999999" (issue #962).
"""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.app import cli, cli_analysis
from mrfoundry.app.wall_text import voxels_across_significant_text, voxels_across_wall_text
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    Project,
    save_project,
)

_MINIMUM = 4.0

_QT_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli\n"
    "names = ('PySide6', 'shiboken6')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def _too_few(voxels: float) -> AnalysisWarning:
    """The warning of an analysis whose count failed the voxel-count check."""
    return AnalysisWarning(
        code="out_of_range",
        message=f"only {voxels:.2f} voxels across the thinnest wall",
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=voxels,
        valid_min=_MINIMUM,
        unit="1",
    )


def _record(voxels: float, flagged: bool) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.0029, 0.0029, 0.0029),
        max_distance_m=0.02,
        thinnest_wall_m=0.0116,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=voxels,
        min_voxels_across_wall=_MINIMUM,
        warnings=[_too_few(voxels)] if flagged else [],
    )


def _analyze_output(
    voxels: float,
    flagged: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> str:
    project = tmp_path / "block.mrcast"
    monkeypatch.setattr(
        cli_analysis,
        "_run_analysis_step",
        lambda args, err: (project, _record(voxels, flagged), None),
    )
    assert cli.main(["analyze", str(project)]) == cli.EXIT_OK
    return capsys.readouterr().out


def _info_output(
    voxels: float, flagged: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> str:
    path = tmp_path / "stored.mrcast"
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    project = Project(
        name="Stored", created_at=now, modified_at=now, analyses=[_record(voxels, flagged)]
    )
    save_project(project, path, {})
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    return capsys.readouterr().out


_CASES = [
    # Flagged as below the minimum: decimals are added until the count reads as below it.
    (3.996, True, "3.996 voxels across; at least 4 needed"),
    (3.9999, True, "3.9999 voxels across; at least 4 needed"),
    (3.9999999996, True, "3.9999999996 voxels across; at least 4 needed"),
    (3.9999999999999996, True, "3.9999999999999996 voxels across; at least 4 needed"),
    # Three significant digits that already read below the minimum are kept.
    (3.5, True, "3.5 voxels across; at least 4 needed"),
    (0.0034, True, "0.0034 voxels across; at least 4 needed"),
    # Passed the check (no warning): three significant digits, also a hair below the minimum.
    (3.9999999, False, "4 voxels across; at least 4 needed"),
    (3.9999999996, False, "4 voxels across; at least 4 needed"),
    (3.9999999999999996, False, "4 voxels across; at least 4 needed"),
    (4.0, False, "4 voxels across; at least 4 needed"),
    (6.25, False, "6.25 voxels across; at least 4 needed"),
    (4.0004, False, "4 voxels across; at least 4 needed"),
]


@pytest.mark.parametrize(("voxels", "flagged", "expected"), _CASES)
def test_analyze_never_shows_a_flagged_count_as_the_minimum(
    voxels: float,
    flagged: bool,
    expected: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _analyze_output(voxels, flagged, tmp_path, monkeypatch, capsys)
    assert f"thinnest wall: 11.6 mm (given, {expected})" in out


@pytest.mark.parametrize(("voxels", "flagged", "expected"), _CASES)
def test_info_never_shows_a_flagged_count_as_the_minimum(
    voxels: float,
    flagged: bool,
    expected: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _info_output(voxels, flagged, tmp_path, capsys)
    assert f"  thinnest wall: 11.6 mm (given, {expected})" in out


@pytest.mark.parametrize(("voxels", "flagged", "expected"), _CASES)
def test_the_shared_text_is_the_count_of_the_line(
    voxels: float, flagged: bool, expected: str
) -> None:
    warnings = [_too_few(voxels)] if flagged else []
    text = voxels_across_significant_text(voxels, _MINIMUM, warnings)
    assert f"{text} voxels across; at least 4 needed" == expected


@pytest.mark.parametrize(
    ("voxels", "command", "panel"),
    [(4.0, "4", "4.0"), (6.25, "6.25", "6.2"), (10.0, "10", "10.0"), (123.4, "123", "123.4")],
)
def test_the_command_and_the_panel_round_a_count_differently(
    voxels: float, command: str, panel: str
) -> None:
    """Why there are two functions: three significant digits here, one decimal in the panel."""
    assert voxels_across_significant_text(voxels, _MINIMUM, []) == command
    assert voxels_across_wall_text(voxels, _MINIMUM, []) == panel


def test_importing_the_cli_does_not_load_qt() -> None:
    """The shared voxel-count text lives in a Qt-free module, so ``mrf`` still starts without Qt."""
    run = subprocess.run(
        [sys.executable, "-c", _QT_PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""
