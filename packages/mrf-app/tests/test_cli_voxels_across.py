"""``mrf analyze`` and ``mrf info`` never show a voxel count below the minimum as the minimum.

A count of 3.996 voxels across the thinnest wall against a minimum of 4 would round to "4"
with three significant digits and read "4 voxels across; at least 4 needed", although the
grid is too coarse. The CLI uses the rule of the desktop app (:mod:`mrfoundry.app.wall_text`).
"""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.app import cli, cli_analysis
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, Project, save_project

_MINIMUM = 4.0

_QT_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli\n"
    "names = ('PySide6', 'shiboken6')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def _record(voxels: float) -> AnalysisRecord:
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
    )


def _analyze_output(
    voxels: float,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> str:
    project = tmp_path / "block.mrcast"
    monkeypatch.setattr(cli_analysis, "_run_analysis_step", lambda args: (project, _record(voxels)))
    assert cli.main(["analyze", str(project)]) == cli.EXIT_OK
    return capsys.readouterr().out


def _info_output(voxels: float, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> str:
    path = tmp_path / "stored.mrcast"
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    project = Project(name="Stored", created_at=now, modified_at=now, analyses=[_record(voxels)])
    save_project(project, path, {})
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    return capsys.readouterr().out


_CASES = [
    # Below the minimum: decimals are added until the count reads as below it.
    (3.996, "3.996 voxels across; at least 4 needed"),
    (3.9996, "3.9996 voxels across; at least 4 needed"),
    # Three significant digits that already read below the minimum are kept.
    (3.5, "3.5 voxels across; at least 4 needed"),
    (0.0034, "0.0034 voxels across; at least 4 needed"),
    # At or above the minimum: three significant digits, as before.
    (4.0, "4 voxels across; at least 4 needed"),
    (6.25, "6.25 voxels across; at least 4 needed"),
    (4.0004, "4 voxels across; at least 4 needed"),
]


@pytest.mark.parametrize(("voxels", "expected"), _CASES)
def test_analyze_never_shows_a_count_below_the_minimum_as_the_minimum(
    voxels: float,
    expected: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _analyze_output(voxels, tmp_path, monkeypatch, capsys)
    assert f"thinnest wall: 11.6 mm (given, {expected})" in out


@pytest.mark.parametrize(("voxels", "expected"), _CASES)
def test_info_never_shows_a_count_below_the_minimum_as_the_minimum(
    voxels: float, expected: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _info_output(voxels, tmp_path, capsys)
    assert f"  thinnest wall: 11.6 mm (given, {expected})" in out


def test_importing_the_cli_does_not_load_qt() -> None:
    """The shared voxel-count text lives in a Qt-free module, so ``mrf`` still starts without Qt."""
    run = subprocess.run(
        [sys.executable, "-c", _QT_PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""
