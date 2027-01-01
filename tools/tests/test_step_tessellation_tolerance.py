"""Tests for ``tools/step_tessellation_tolerance.py``."""

from __future__ import annotations

import dataclasses
import importlib.util
import itertools
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "step_tessellation_tolerance.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("step_tessellation_tolerance", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_relative_deflection_gives_the_ratio_of_the_spacing() -> None:
    tool = _load_tool()
    relative = tool.relative_deflection_for(0.03, 0.002, 0.5)
    # StepReader multiplies the relative deflection by the diagonal.
    assert relative * 0.5 == pytest.approx(0.03 * 0.002)


@pytest.mark.parametrize("bad", [0.0, -1.0, math.inf, math.nan])
def test_relative_deflection_rejects_bad_values(bad: float) -> None:
    tool = _load_tool()
    for args in ((bad, 0.002, 0.5), (0.03, bad, 0.5), (0.03, 0.002, bad)):
        with pytest.raises(ValueError, match="positive and finite"):
            tool.relative_deflection_for(*args)


def test_surface_shift_of_a_cube_face_layer() -> None:
    tool = _load_tool()
    # A 0.1 m cube shrunk by 1 mm on every face: the shift is about -1 mm, -0.5 voxel of 2 mm.
    edge, shift = 0.1, 0.001
    exact_volume, exact_area = edge**3, 6 * edge**2
    shrunk = (edge - 2 * shift) ** 3
    got = tool.surface_shift_voxels(shrunk, exact_volume, exact_area, 0.002)
    assert got == pytest.approx(-0.5, rel=0.03)
    assert got < 0.0
    assert tool.surface_shift_voxels(exact_volume, exact_volume, exact_area, 0.002) == 0.0


@pytest.mark.parametrize("bad", [0.0, -1.0, math.inf, math.nan])
def test_surface_shift_rejects_bad_area_or_spacing(bad: float) -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="positive and finite"):
        tool.surface_shift_voxels(1.0, 1.0, bad, 0.002)
    with pytest.raises(ValueError, match="positive and finite"):
        tool.surface_shift_voxels(1.0, 1.0, 0.06, bad)


def test_ratios_are_increasing_and_above_the_reference() -> None:
    tool = _load_tool()
    assert all(a < b for a, b in itertools.pairwise(tool.DEFAULT_RATIOS))
    assert min(tool.DEFAULT_RATIOS) > tool.REFERENCE_RATIO


def test_cube_is_unaffected_by_the_deflection(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = tool.measure_case("cube", [1.0], tmp_path)
    assert [r.label for r in rows] == ["reference", "default", "ratio"]
    # Planar faces are meshed exactly at any deflection: nothing changes between the rows.
    assert {r.triangles for r in rows} == {12}
    for r in rows:
        assert r.mesh_volume_deviation_percent == pytest.approx(0.0, abs=1e-9)
        assert r.voxel_change_voxels == pytest.approx(0.0, abs=1e-12)
        assert r.wall_change_voxels == pytest.approx(0.0, abs=1e-12)
        assert r.modulus_change_percent == pytest.approx(0.0, abs=1e-9)
        assert r.mesh_wall_m is None
    assert rows[2].deflection_over_spacing == pytest.approx(1.0, rel=1e-6)


def test_cylinder_mesh_shrinks_with_the_deflection(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = tool.measure_case("cylinder", [0.01, 0.1], tmp_path)
    reference, _default, fine, coarse = rows
    for r, ratio in ((reference, tool.REFERENCE_RATIO), (fine, 0.01), (coarse, 0.1)):
        assert r.deflection_over_spacing == pytest.approx(ratio, rel=1e-6)
    # The mesh is inscribed: it loses volume, more for the larger deflection, and the
    # equivalent surface shift is smaller than the deflection itself.
    assert reference.mesh_shift_voxels > fine.mesh_shift_voxels > coarse.mesh_shift_voxels
    assert -0.1 < coarse.mesh_shift_voxels < 0.0
    assert coarse.triangles < fine.triangles < reference.triangles
    assert reference.voxel_change_voxels == 0.0
    assert reference.wall_estimate_m is not None
    assert reference.exact_volume_m3 == pytest.approx(math.pi * 0.05**2 * 0.1, rel=1e-9)


def test_finer_spacing_factor_gives_a_finer_grid(tmp_path: Path) -> None:
    tool = _load_tool()
    coarse = tool.measure_case("cube", [1.0], tmp_path)
    fine = tool.measure_case("cube", [1.0], tmp_path, spacing_factor=0.5)
    assert fine[0].spacing_m < coarse[0].spacing_m
    with pytest.raises(ValueError, match="spacing_factor"):
        tool.measure_case("cube", [1.0], tmp_path, spacing_factor=0.0)


def test_markdown_has_two_tables_with_a_row_per_result(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = tool.measure_case("cube", [1.0], tmp_path)
    with_wall = dataclasses.replace(rows[0], mesh_wall_m=0.0039, mesh_wall_error_voxels=-0.05)
    text = tool.render_markdown([*rows, with_wall])
    mesh_table, analysis_table = text.split("\n\n")
    assert len(mesh_table.splitlines()) == 2 + 4
    assert len(analysis_table.splitlines()) == 2 + 4
    assert mesh_table.splitlines()[2].startswith("| cube | 1 | reference |")
    assert mesh_table.splitlines()[-1].endswith("| -0.05 |")


def test_main_rejects_bad_arguments() -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit):
        tool.main(["--ratios", "-1"])
    with pytest.raises(SystemExit):
        tool.main(["--spacing-factor", "0"])


@pytest.mark.parametrize("bad", [math.inf, -math.inf, math.nan])
def test_surface_shift_rejects_non_finite_volumes(bad: float) -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="finite"):
        tool.surface_shift_voxels(bad, 1.0, 0.06, 0.002)
    with pytest.raises(ValueError, match="finite"):
        tool.surface_shift_voxels(1.0, bad, 0.06, 0.002)


def test_relative_deflection_rejects_an_underflow() -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="underflow"):
        tool.relative_deflection_for(1e-300, 1e-300, 1e300)


def test_rows_carry_the_requested_ratio_and_the_spacing_factor(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = tool.measure_case("cube", [1.0], tmp_path, spacing_factor=0.5)
    assert [r.requested_ratio for r in rows] == [tool.REFERENCE_RATIO, None, 1.0]
    assert {r.spacing_factor for r in rows} == {0.5}


def test_ratio_notes_name_rows_whose_measured_ratio_differs(tmp_path: Path) -> None:
    tool = _load_tool()
    reference, default, ratio = tool.measure_case("cube", [1.0], tmp_path)
    clamped = dataclasses.replace(ratio, requested_ratio=1e-6, deflection_over_spacing=7e-6)
    assert tool.ratio_notes([reference, default, ratio]) == []
    notes = tool.ratio_notes([reference, default, clamped])
    assert len(notes) == 1
    assert "cube" in notes[0]
    assert "1e-06" in notes[0]
    assert "7e-06" in notes[0]


def _summary_rows(tool: ModuleType, tmp_path: Path) -> list[object]:
    reference, default, ratio = tool.measure_case("cube", [1.0], tmp_path)

    def at(requested: float, modulus_change: float, factor: float) -> object:
        return dataclasses.replace(
            ratio,
            requested_ratio=requested,
            deflection_over_spacing=requested,
            modulus_change_percent=modulus_change,
            mesh_area_deviation_percent=-modulus_change,
            spacing_factor=factor,
        )

    coarse_reference = dataclasses.replace(reference, modulus_deviation_percent=0.3)
    fine_reference = dataclasses.replace(
        reference, modulus_deviation_percent=-2.5, spacing_factor=0.5
    )
    return [
        coarse_reference,
        # The default row is not one of the requested ratios: it is left out.
        dataclasses.replace(default, modulus_change_percent=50.0),
        at(0.003, 0.03, 1.0),
        at(0.01, -0.09, 1.0),
        at(0.03, 0.33, 1.0),
        fine_reference,
        at(0.01, 0.02, 0.5),
    ]


def test_summary_takes_the_worst_case_up_to_a_ratio_over_all_grids(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = _summary_rows(tool, tmp_path)
    (small,) = tool.summarize(rows, 0.01)
    assert small.case == "cube"
    assert small.max_ratio == 0.01
    assert small.spacing_factors == (1.0, 0.5)
    assert small.rows == 3
    assert small.modulus_change_percent == pytest.approx(0.09)
    assert small.mesh_area_deviation_percent == pytest.approx(0.09)
    # The voxel error is the largest over the grids, not the one of a single grid.
    assert small.modulus_error_percent == pytest.approx(2.5)
    assert small.mesh_wall_error_voxels is None
    (large,) = tool.summarize(rows, 0.03)
    assert large.rows == 4
    assert large.modulus_change_percent == pytest.approx(0.33)


def test_summary_markdown_has_a_row_per_case_and_ratio(tmp_path: Path) -> None:
    tool = _load_tool()
    rows = _summary_rows(tool, tmp_path)
    text = tool.render_summary_markdown([*tool.summarize(rows, 0.01), *tool.summarize(rows, 0.03)])
    lines = text.splitlines()
    assert len(lines) == 2 + 2
    assert lines[2].startswith("| cube | 0.01 |")
    assert lines[3].startswith("| cube | 0.03 |")


def test_run_skips_a_case_whose_grid_is_too_large(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    from mrfoundry.mesh import CellLimitError

    measured = tool.measure_case

    def measure(name: str, ratios: list[float], work_dir: Path, factor: float = 1.0) -> object:
        if factor < 1.0:
            raise CellLimitError("too many cells")
        return measured(name, ratios, work_dir, factor)

    monkeypatch.setattr(tool, "measure_case", measure)
    rows, skipped = tool.run(["cube"], [1.0], [1.0, 0.5])
    assert len(rows) == 3
    assert len(skipped) == 1
    assert "cube" in skipped[0]
    assert "0.5" in skipped[0]
    assert "too many cells" in skipped[0]


def test_tube_mesh_wall_gets_thinner_at_a_coarse_deflection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    assert tool.CASES["tube_r100_w4"].tube is not None
    # The path of tube_r100_w4 on a small tube with the same 4 mm wall, to keep the test fast.
    spec = tool._BENCH_TESSELLATION.TubeSpec(0.02, 0.016, 0.02)
    small = tool.Case(lambda: tool._BENCH_TESSELLATION.make_tube(spec), spec.wall_m, spec)
    monkeypatch.setitem(tool.CASES, "small_tube", small)
    reference, _default, coarse = tool.measure_case("small_tube", [1.0], tmp_path)
    assert reference.mesh_wall_m is not None
    assert coarse.mesh_wall_m is not None
    assert reference.mesh_wall_error_voxels == pytest.approx(0.0, abs=0.01)
    # The coarse mesh is thinner than the exact wall and than the reference mesh.
    assert coarse.mesh_wall_error_voxels is not None
    assert coarse.mesh_wall_error_voxels < -0.02
    assert coarse.mesh_wall_m < reference.mesh_wall_m


def test_main_writes_the_results_as_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    out = tmp_path / "results.json"
    args = ["--cases", "cube", "--ratios", "1", "--worst-up-to", "1", "--out", str(out)]
    assert tool.main([*args, "--markdown"]) == 0
    printed = capsys.readouterr().out
    assert "| cube | 1 | reference |" in printed
    assert "| cube | 1 |" in printed
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["meta"]["spacing_factors"] == [1.0]
    assert data["meta"]["skipped"] == []
    assert [r["label"] for r in data["rows"]] == ["reference", "default", "ratio"]
    assert data["rows"][2]["requested_ratio"] == 1.0
    assert len(data["summary"]) == 1


def _missing_folder(tmp_path: Path) -> tuple[Path, str]:
    return tmp_path / "nodir" / "x.json", f"folder '{tmp_path / 'nodir'}' does not exist"


def _folder_is_a_file(tmp_path: Path) -> tuple[Path, str]:
    blocker = tmp_path / "file.txt"
    blocker.write_text("not a folder", encoding="utf-8")
    return blocker / "x.json", f"'{blocker}' is not a directory"


def _out_is_a_directory(tmp_path: Path) -> tuple[Path, str]:
    return tmp_path, f"'{tmp_path}' is a directory, not a file"


@pytest.mark.parametrize(
    "bad_out",
    [_missing_folder, _folder_is_a_file, _out_is_a_directory],
    ids=["missing-folder", "folder-is-a-file", "out-is-a-directory"],
)
def test_main_rejects_a_bad_out_before_any_case(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    bad_out: Callable[[Path], tuple[Path, str]],
) -> None:
    """A bad ``--out`` is an argparse error (exit 2) before any case runs (#1194)."""
    tool = _load_tool()
    runs: list[tuple[Any, ...]] = []

    def run(*args: Any) -> tuple[list[Any], list[str]]:
        runs.append(args)
        return [], []

    monkeypatch.setattr(tool, "run", run)
    out, message = bad_out(tmp_path)
    with pytest.raises(SystemExit) as raised:
        tool.main(["--cases", "cube", "--ratios", "1", "--out", str(out)])
    assert raised.value.code == 2
    err = capsys.readouterr().err
    assert f"argument --out: {message}" in err
    assert runs == []
    assert not out.is_file()


def test_main_fails_a_run_in_which_every_case_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run without a measured row ends with exit code 1 and writes no ``--out`` (#1367)."""
    tool = _load_tool()
    from mrfoundry.mesh import CellLimitError

    def measure(name: str, ratios: list[float], work_dir: Path, factor: float = 1.0) -> object:
        raise CellLimitError("too many cells")

    monkeypatch.setattr(tool, "measure_case", measure)
    out = tmp_path / "results.json"
    args = ["--cases", "cube", "--ratios", "1", "--spacing-factor", "0.5", "--out", str(out)]
    assert tool.main(args) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    err_lines = captured.err.splitlines()
    assert len(err_lines) == 2
    assert "cube at spacing factor 0.5 skipped: too many cells" in err_lines[0]
    assert err_lines[1] == (
        "error: no case was measured (every case was skipped); no results written"
    )
    assert not out.exists()


def test_main_succeeds_when_only_some_cases_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Skipping one grid of a case still measures rows: exit code 0 (#1367)."""
    tool = _load_tool()
    from mrfoundry.mesh import CellLimitError

    measured = tool.measure_case

    def measure(name: str, ratios: list[float], work_dir: Path, factor: float = 1.0) -> object:
        if factor < 1.0:
            raise CellLimitError("too many cells")
        return measured(name, ratios, work_dir, factor)

    monkeypatch.setattr(tool, "measure_case", measure)
    out = tmp_path / "results.json"
    args = ["--cases", "cube", "--ratios", "1", "--spacing-factor", "1", "0.5", "--out", str(out)]
    assert tool.main(args) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["rows"]) == 3
    assert len(data["meta"]["skipped"]) == 1
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("bounds", [["0.005"], ["1", "0.005"]], ids=["only", "one-of-two"])
def test_main_rejects_a_worst_up_to_below_every_ratio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    bounds: list[str],
) -> None:
    """A ``--worst-up-to`` that covers no ratio is a usage error before any case (#1367)."""
    tool = _load_tool()
    runs: list[tuple[Any, ...]] = []

    def run(*args: Any) -> tuple[list[Any], list[str]]:
        runs.append(args)
        return [], []

    monkeypatch.setattr(tool, "run", run)
    out = tmp_path / "results.json"
    args = ["--cases", "cube", "--ratios", "0.01", "0.1", "--worst-up-to", *bounds]
    with pytest.raises(SystemExit) as raised:
        tool.main([*args, "--out", str(out)])
    assert raised.value.code == 2
    err = capsys.readouterr().err
    assert "argument --worst-up-to: 0.005 is below every --ratios value" in err
    assert "the smallest is 0.01)" in err
    assert runs == []
    assert not out.exists()


def test_main_accepts_a_worst_up_to_equal_to_the_smallest_ratio(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bound equal to the smallest ratio covers that ratio and gets its summary."""
    tool = _load_tool()
    assert tool.main(["--cases", "cube", "--ratios", "1", "3", "--worst-up-to", "1"]) == 0
    lines = capsys.readouterr().out.splitlines()
    records = [json.loads(line) for line in lines if line.startswith('{"')]
    summaries = [r for r in records if "max_ratio" in r]
    assert [(s["max_ratio"], s["rows"]) for s in summaries] == [(1.0, 1)]
