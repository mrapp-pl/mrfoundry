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
def test_m0_2_edt_max_equals_inscribed_radius_within_half_voxel(name: str) -> None:
    _assert_passed(tool.check_edt_max(name))


@pytest.mark.parametrize("name", _cases("3"))
def test_m0_3_modulus_matches_v_over_a(name: str) -> None:
    _assert_passed(tool.check_modulus(name))


@pytest.mark.parametrize("name", _cases("4"))
def test_m0_4_default_grid_has_4_to_8_voxels_across_the_thinnest_wall(name: str) -> None:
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
    stages = ("grid_generation_s", "distance_field_s", "modulus_s", "total_s")
    assert all(check.details[stage] >= 0.0 for stage in stages)
    assert check.details["total_s"] == pytest.approx(
        sum(check.details[stage] for stage in stages[:-1])
    )


@pytest.mark.parametrize("voxels_across", tool.FINE_EDT_VOXELS_ACROSS_WALL)
@pytest.mark.parametrize("name", tool.FINE_EDT_SOLIDS)
def test_m0_2_other_grids_of_the_t_and_x_junctions_are_measured(
    name: str, voxels_across: int
) -> None:
    check = tool.check_edt_max_fine(name, voxels_across)
    assert check.criterion == tool.fine_edt_criterion(voxels_across)
    assert check.criterion in tool.CRITERIA
    assert check.passed is None
    assert check.status is tool.Status.MEASURED
    assert not check.is_failure
    assert check.details["voxels_across"] == pytest.approx(voxels_across)
    error = check.details["error_voxels"]
    assert check.details["margin_voxels"] == pytest.approx(tool.EDT_TOLERANCE_VOXELS - abs(error))
    assert f"{error:+.3f} voxel" in check.measured
    assert f"margin {check.details['margin_voxels']:+.3f} voxel" in check.measured


def test_the_other_grids_are_the_t_and_x_junctions_at_5_and_7_voxels() -> None:
    assert tool.FINE_EDT_SOLIDS == ("t_junction", "x_junction")
    assert tool.FINE_EDT_VOXELS_ACROSS_WALL == (5, 7)


@pytest.mark.parametrize("name", tool.T0_NAMES)
def test_m0_2_rows_print_the_margin_to_half_a_voxel(name: str) -> None:
    check = tool.check_edt_max(name)
    margin = check.details["margin_voxels"]
    assert margin == pytest.approx(tool.EDT_TOLERANCE_VOXELS - abs(check.details["error_voxels"]))
    assert f"margin {margin:+.3f} voxel" in check.measured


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


def test_the_gaps_of_the_sampled_maximum_cite_issue_1068() -> None:
    """The exact field (issue #1067) closed #22; what is left waits for the refined radius."""
    gaps = {key: r for key, r in tool.PENDING_DECISIONS.items() if "issue #1068" in r}
    assert sorted(gaps) == [
        ("2", "x_junction"),
        ("5-controlled", "cylinder"),
        ("5-controlled", "sphere"),
        ("5-controlled", "t_junction"),
        ("5-default", "plate"),
    ]
    assert all("#22" not in reason for reason in tool.PENDING_DECISIONS.values())


@pytest.mark.parametrize("criterion", ["5-default", "5-controlled"])
def test_the_volume_still_converges_where_only_the_maximum_is_pending(criterion: str) -> None:
    """A gap of the maximum must not hide a volume that stops converging."""
    checks = {"5-default": tool.check_convergence_default}
    checks["5-controlled"] = tool.check_convergence_controlled
    for (found, name), reason in tool.PENDING_DECISIONS.items():
        if found == criterion and "issue #1068" in reason:
            measured = checks[criterion](name).measured
            assert measured.split("; V ")[1].endswith("(decreased)"), measured


def test_every_default_path_convergence_gap_cites_issue_91() -> None:
    """Criterion 5 on the default grid is tracked in issue #91."""
    reasons = {n: r for (c, n), r in tool.PENDING_DECISIONS.items() if c == "5-default"}
    assert sorted(reasons) == ["cylinder", "plate", "sphere", "x_junction"]
    assert all("issue #91" in reason for reason in reasons.values())


@pytest.mark.parametrize(("name", "at_half_spacing"), [("cylinder", -0.71), ("sphere", -0.87)])
def test_criterion_2_on_round_solids_passes_only_through_the_odd_voxel_count(
    name: str, at_half_spacing: float
) -> None:
    """docs/m0-acceptance.md and issue #91: within 1/2 voxel at h, beyond it at h/2."""
    from mrfoundry.mesh import DEFAULT_ALIGNMENT

    case = tool.t0_case(name)
    spacing = tool.default_analysis(name).analysis.grid.spacing_m
    study = tool._study(case, tuple(float(h) for h in spacing), DEFAULT_ALIGNMENT, 1)
    errors = {}
    for label, level in (("h", study.coarse), ("h/2", study.fine)):
        voxel_m = level.grid.max_spacing_m
        across = round(2.0 * case.inscribed_radius_m / voxel_m)
        errors[label] = (across, (level.max_distance_m - case.inscribed_radius_m) / voxel_m)
    (coarse_across, coarse_error), (fine_across, fine_error) = errors["h"], errors["h/2"]
    assert coarse_across % 2 == 1
    assert abs(coarse_error) <= tool.EDT_TOLERANCE_VOXELS
    assert fine_across % 2 == 0
    assert fine_error == pytest.approx(at_half_spacing, abs=0.005)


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
def test_status_of_a_check(passed: bool | None, pending: bool, status: str, failure: bool) -> None:
    criterion, case = next(iter(tool.PENDING_DECISIONS)) if pending else ("3", "cube")
    check = tool.Check(criterion=criterion, case=case, passed=passed, measured="", required="")
    assert check.status is tool.Status[status]
    assert check.is_failure is failure


def _fake_check(criterion: str, case: str, passed: bool | None) -> Callable[..., Any]:
    def run(*_: Any) -> Any:
        details = {"import_s": 0.0} if criterion.startswith("1") else {}
        return tool.Check(criterion, case, passed, "m", "r", details)

    return run


def test_report_lists_pending_decisions_and_exits_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    out = tmp_path / "m0.md"
    status = tool.main(["--solids", "cube", "x_junction", "--out", str(out)])
    text = capsys.readouterr().out
    assert status == 0
    assert out.read_text(encoding="utf-8").strip() in text
    assert "| criterion | T0 solid | status | measured | required |" in text
    assert "| 2 EDT max = r +- 1/2 voxel | x_junction | pending decision |" in text
    assert "| 2 EDT max = r +- 1/2 voxel | cube | pass |" in text
    assert "### Pending decisions" in text
    assert "issue #1068" in text
    assert "### Analysis time" in text
    assert "FAIL" not in text


def test_report_prints_the_measured_rows(capsys: pytest.CaptureFixture[str]) -> None:
    assert tool.main(["--solids", "x_junction"]) == 0
    text = capsys.readouterr().out
    for n in tool.FINE_EDT_VOXELS_ACROSS_WALL:
        assert f"| 2 EDT max at {n} voxels across the wall | x_junction | measured |" in text
    assert "| 5 modulus at h/2 (default path) | x_junction | measured |" in text
    assert "| 2 EDT max = r +- 1/2 voxel | x_junction | pending decision | " in text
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
