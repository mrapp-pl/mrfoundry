"""M0 acceptance suite: every M0 acceptance criterion on the T0 solids, on the default path.

Each test runs one check of ``tools/m0_acceptance_report.py`` on one T0 solid and asserts
that the measurement passes. The known gaps listed in ``PENDING_DECISIONS`` of the tool are
strict xfails, so a gap that closes fails here until the list is updated. Every test is
marked ``acceptance``. The whole suite takes a few seconds, so it runs in the default check
(``-m "not slow"``); the nightly job runs it again and prints the report.

Run only this suite with ``uv run pytest -m acceptance`` (see ``docs/m0-acceptance.md``).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "m0_acceptance_report.py"

pytestmark = pytest.mark.acceptance


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m0_acceptance_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def _cases(criterion: str) -> list[Any]:
    """The T0 solids as parameters, with a strict xfail on the known gaps of ``criterion``."""
    params = []
    for name in tool.T0_NAMES:
        reason = tool.PENDING_DECISIONS.get((criterion, name))
        extra = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
        params.append(pytest.param(name, id=name, marks=extra))
    return params


def _assert_passed(check: Any) -> None:
    assert check.passed, f"{check.criterion} {check.case}: {check.measured}"


@pytest.mark.parametrize("name", _cases("1-stl"))
def test_m0_1_stl_import_of_t0_solids(name: str, tmp_path: Path) -> None:
    _assert_passed(tool.check_stl_import(name, tmp_path))


@pytest.mark.parametrize("name", _cases("1-step"))
def test_m0_1_step_import_of_t0_solids_from_mrf_cad(name: str, tmp_path: Path) -> None:
    _assert_passed(tool.check_step_import(name, tmp_path))


@pytest.mark.parametrize("name", _cases("2"))
def test_m0_2_max_distance_equals_the_radius_of_the_mesh(name: str) -> None:
    _assert_passed(tool.check_radius(name))


@pytest.mark.parametrize("name", _cases("3"))
def test_m0_3_modulus_matches_v_over_a(name: str) -> None:
    _assert_passed(tool.check_modulus(name))


@pytest.mark.parametrize("name", _cases("4"))
def test_m0_4_default_grid_has_at_least_4_voxels_across_the_thinnest_wall(name: str) -> None:
    _assert_passed(tool.check_wall_resolution(name))


@pytest.mark.parametrize("name", _cases("4-warning"))
def test_m0_4_fewer_than_4_voxels_across_the_wall_warns(name: str) -> None:
    _assert_passed(tool.check_resolution_warning(name))


@pytest.mark.parametrize("name", _cases("5-default"))
def test_m0_5_convergence_h_vs_h_over_2_on_the_default_path(name: str) -> None:
    _assert_passed(tool.check_convergence_default(name))


@pytest.mark.parametrize("name", _cases("5-controlled"))
def test_m0_5_convergence_h_vs_h_over_2_with_controlled_placement(name: str) -> None:
    _assert_passed(tool.check_convergence_controlled(name))


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_m0_6_analysis_time_is_measured(name: str) -> None:
    check = tool.check_timing(name)
    assert check.passed is None
    assert check.status is tool.Status.MEASURED
    stages = (
        "grid_generation_s",
        "distance_field_s",
        "inscribed_radius_s",
        "hot_spot_check_s",
        "modulus_s",
        "total_s",
    )
    assert all(check.details[stage] >= 0.0 for stage in stages)
    assert check.details["total_s"] == pytest.approx(
        sum(check.details[stage] for stage in stages[:-1])
    )


@pytest.mark.parametrize("voxels_across", tool.FINE_VOXELS_ACROSS_WALL)
@pytest.mark.parametrize("name", tool.FINE_RADIUS_SOLIDS)
def test_m0_2_other_grids_of_the_t_and_x_junctions_are_measured(
    name: str, voxels_across: int
) -> None:
    check = tool.check_radius_fine(name, voxels_across)
    assert check.criterion == tool.fine_radius_criterion(voxels_across)
    assert check.criterion in tool.CRITERIA
    assert check.passed is None
    assert check.status is tool.Status.MEASURED
    assert not check.is_failure
    assert check.details["voxels_across"] == pytest.approx(voxels_across)
    error = check.details["error_voxels"]
    assert check.details["margin_voxels"] == pytest.approx(
        tool.RADIUS_TOLERANCE_VOXELS - abs(error)
    )
    assert f"{error:+.5f} voxel" in check.measured
    assert f"margin {check.details['margin_voxels']:+.5f} voxel" in check.measured


def test_the_other_grids_are_the_t_and_x_junctions_at_5_and_7_voxels() -> None:
    assert tool.FINE_RADIUS_SOLIDS == ("t_junction", "x_junction")
    assert tool.FINE_VOXELS_ACROSS_WALL == (5, 7)


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_m0_2_rows_print_the_margin_to_the_tolerance(name: str) -> None:
    check = tool.check_radius(name)
    margin = check.details["margin_voxels"]
    assert margin == pytest.approx(
        tool.RADIUS_TOLERANCE_VOXELS - abs(check.details["error_voxels"])
    )
    assert f"margin {margin:+.5f} voxel" in check.measured


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_m0_3_rows_print_the_margin_to_the_tolerance(name: str) -> None:
    check = tool.check_modulus(name)
    d = check.details
    h = tool.default_analysis(name).analysis.grid.max_spacing_m
    assert d["tolerance_m"] == pytest.approx(min(tool.MODULUS_RTOL_T0 * d["exact_m"], h))
    assert d["margin_m"] == pytest.approx(d["tolerance_m"] - abs(d["modulus_m"] - d["exact_m"]))
    # The margin only reports the criterion: without warnings, a positive margin is a pass.
    warnings = tool.default_analysis(name).modulus.warnings
    assert check.passed is (d["margin_m"] >= 0.0 and not warnings)
    assert "margin " in check.measured


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_m0_5_modulus_at_half_spacing_is_measured_on_the_default_path(name: str) -> None:
    check = tool.check_modulus_half_spacing(name)
    assert check.passed is None
    assert check.status is tool.Status.MEASURED
    d = check.details
    study = tool.default_study(name)
    assert d["fine_spacing_m"] == study.fine.grid.max_spacing_m
    assert d["fine_spacing_m"] == pytest.approx(study.coarse.grid.max_spacing_m / 2)
    assert d["coarse_modulus_m"] == tool.default_analysis(name).modulus.modulus_m
    assert d["fine_modulus_m"] is not None
    assert d["fine_modulus_m"] > 0.0


def test_m0_5_modulus_at_half_spacing_matches_the_default_path_on_that_grid() -> None:
    """On an isotropic grid the h/2 modulus equals ``analyze_casting_model`` at h/2."""
    from mrfoundry.workflow import analyze_casting_model

    name = "l_junction"
    check = tool.check_modulus_half_spacing(name)
    direct = analyze_casting_model(tool.t0_case(name).solid.mesh, check.details["fine_spacing_m"])
    assert direct.analysis.grid.shape == tool.default_study(name).fine.grid.shape
    assert check.details["fine_modulus_m"] == pytest.approx(direct.modulus.modulus_m)


def test_every_pending_decision_names_a_known_check_and_solid() -> None:
    for criterion, name in tool.PENDING_DECISIONS:
        assert criterion in tool.CRITERIA
        assert name in tool.T0_NAMES


def test_no_criterion_waits_for_a_decision() -> None:
    """The gaps of issue #91 are closed: the radius is searched between the voxel centers and the
    volume is summed from the volume fractions (ADR 0015)."""
    assert tool.PENDING_DECISIONS == {}


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_the_volume_is_that_of_the_mesh_on_both_default_grids(name: str) -> None:
    volume = tool.default_study(name).volume
    assert volume.reference == tool.t0_case(name).solid.mesh.volume_m3
    assert volume.coarse_error <= 1e-12
    assert volume.fine_error is not None
    assert volume.fine_error <= 1e-12


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_the_radius_is_that_of_the_mesh_on_both_default_grids(name: str) -> None:
    """ADR 0015, test 1b: within the tolerance of the search, wherever the voxel centers lie."""
    radius_m = tool.t0_case(name).inscribed_radius_m
    study = tool.default_study(name)
    for level in (study.coarse, study.fine):
        error_m = level.max_distance_m - radius_m
        tolerance_m = tool.RADIUS_TOLERANCE_VOXELS * level.grid.max_spacing_m
        assert -tolerance_m <= error_m <= 1e-12
        assert level.inscribed is not None
        assert level.inscribed.within_tolerance
        # The largest value at a voxel center is not above it, up to the float32 rounding.
        assert level.sampled_max_distance_m <= radius_m * (1.0 + 1e-6)


@pytest.mark.parametrize(
    ("passed", "pending", "status", "failure"),
    [
        (True, False, "PASS", False),
        (False, False, "FAIL", True),
        (False, True, "PENDING", False),
        (True, True, "UNEXPECTED_PASS", True),
        (None, False, "MEASURED", False),
    ],
)
def test_status_of_a_check(
    monkeypatch: pytest.MonkeyPatch,
    passed: bool | None,
    pending: bool,
    status: str,
    failure: bool,
) -> None:
    if pending:
        monkeypatch.setitem(tool.PENDING_DECISIONS, ("3", "cube"), "issue #1: a gap")
    check = tool.Check(criterion="3", case="cube", passed=passed, measured="", required="")
    assert check.status is tool.Status[status]
    assert check.is_failure is failure


def _fake_check(criterion: str, case: str, passed: bool | None) -> Callable[..., Any]:
    def run(*_: Any) -> Any:
        details = {"import_s": 0.0} if criterion.startswith("1") else {}
        return tool.Check(criterion, case, passed, "m", "r", details)

    return run


def test_report_lists_pending_decisions_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    gap = ("5-default", "x_junction")
    monkeypatch.setitem(tool.PENDING_DECISIONS, gap, "issue #1: a gap")
    monkeypatch.setattr(tool, "check_convergence_default", _fake_check(*gap, False))
    out = tmp_path / "m0.md"
    status = tool.main(["--solids", "x_junction", "--out", str(out)])
    text = capsys.readouterr().out
    assert status == 0
    assert out.read_text(encoding="utf-8").strip() in text
    assert "| criterion | T0 solid | status | measured | required |" in text
    assert "| 5 convergence h vs h/2 (default path) | x_junction | pending decision |" in text
    assert "| 2 max distance = r +- 0.001 voxel | x_junction | pass |" in text
    assert "### Pending decisions" in text
    assert "issue #1: a gap" in text
    assert "### Analysis time" in text
    assert "FAIL" not in text


def test_report_prints_the_measured_rows(capsys: pytest.CaptureFixture[str]) -> None:
    assert tool.main(["--solids", "x_junction"]) == 0
    text = capsys.readouterr().out
    for n in tool.FINE_VOXELS_ACROSS_WALL:
        assert f"| 2 max distance at {n} voxels across the wall | x_junction | measured |" in text
    assert "| 5 modulus at h/2 (default path) | x_junction | measured |" in text
    assert "| 2 max distance = r +- 0.001 voxel | x_junction | pass | " in text
    assert "| 3 modulus = V/A | x_junction | pass | " in text
    assert "FAIL" not in text


def test_other_grid_rows_only_for_the_t_and_x_junctions(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert tool.main(["--solids", "cube"]) == 0
    assert "voxels across the wall |" not in capsys.readouterr().out


def test_report_exits_nonzero_on_a_real_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "check_modulus", _fake_check("3", "cube", False))
    status = tool.main(["--solids", "cube"])
    captured = capsys.readouterr()
    assert status == 1
    assert "| 3 modulus = V/A | cube | **FAIL** |" in captured.out
    assert "M0 acceptance failed: 3 cube" in captured.err


def test_stdout_of_a_run_is_the_report_alone(tmp_path: Path) -> None:
    """OCCT log lines and progress lines stay off stdout: every stdout line is a report line.

    The tool runs in a child process, so output that OCCT writes straight to file
    descriptor 1 (which ``capsys`` would not see) lands in the captured stdout too.
    """
    out = tmp_path / "m0.md"
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--solids", "cube", "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr
    report_lines = out.read_text(encoding="utf-8").splitlines()
    stray = [line for line in proc.stdout.splitlines() if line not in report_lines]
    assert stray == [], f"stdout lines outside the report: {stray}"
    assert proc.stdout == out.read_text(encoding="utf-8")
    assert "importing cube ..." in proc.stderr.splitlines()
