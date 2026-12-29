"""The ``spacing:`` line of ``mrf analyze``, ``mrf run`` and ``mrf info`` (issue #1478).

The voxel spacing prints with the 4-significant-digit length format of the other lengths of
the output, and as one number when the three edges print the same, as the field panel and
``mrf hot-spots --convergence`` do. The decision is made on the printed texts: the stored
spacing is rounded to float32 per axis, so the edges of a cubic voxel can differ in the last
bits.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.app import cli, cli_analysis
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, Project, save_project

# A cubic voxel of 20/3 mm whose edges differ only in the last bits: the float32 value stored
# by `mrf analyze` for a 120 x 80 x 40 mm block (issue #1478), the exact double, and a value
# just above it.
_CUBIC_M = (0.006666666517655055, 0.006666666666666667, 0.006666667)
# An anisotropic voxel (a 120 x 80 x 40 mm block with --spacing-mm 3.3).
_ANISOTROPIC_M = (0.0032432432, 0.0032, 0.0030769231)

_CASES = [
    (_CUBIC_M, "spacing: 6.667 mm"),
    (_ANISOTROPIC_M, "spacing: 3.243 x 3.2 x 3.077 mm"),
]


def _record(spacing_m: tuple[float, float, float]) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/block.stl", sha256="0" * 64, source_unit="m", scale_to_m=1.0
        ),
        grid={"shape": [20, 14, 8]},
        spacing_m=spacing_m,
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=6.0,
        min_voxels_across_wall=4.0,
        warnings=[],
    )


def _spacing_lines(output: str) -> list[str]:
    return [line.strip() for line in output.splitlines() if line.strip().startswith("spacing:")]


@pytest.mark.parametrize(("spacing_m", "expected"), _CASES)
@pytest.mark.parametrize("command", ["analyze", "run"])
def test_analyze_and_run_print_the_spacing_with_four_digits(
    command: str,
    spacing_m: tuple[float, float, float],
    expected: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "block.mrcast"
    monkeypatch.setattr(
        cli_analysis, "_run_analysis_step", lambda args, err: (project, _record(spacing_m), None)
    )
    assert cli.main([command, str(project)]) == cli.EXIT_OK
    assert _spacing_lines(capsys.readouterr().out) == [expected]


@pytest.mark.parametrize(("spacing_m", "expected"), _CASES)
def test_info_prints_the_spacing_with_four_digits(
    spacing_m: tuple[float, float, float],
    expected: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "stored.mrcast"
    now = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
    project = Project(name="Stored", created_at=now, modified_at=now, analyses=[_record(spacing_m)])
    save_project(project, path, {})
    assert cli.main(["info", str(path)]) == cli.EXIT_OK
    assert _spacing_lines(capsys.readouterr().out) == [expected]
