"""Tests for ``tools/step_tessellation_tolerance.py``."""

from __future__ import annotations

import dataclasses
import importlib.util
import itertools
import math
import sys
from pathlib import Path
from types import ModuleType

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
    assert mesh_table.splitlines()[2].startswith("| cube | reference |")
    assert mesh_table.splitlines()[-1].endswith("| -0.05 |")


def test_main_rejects_bad_arguments() -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit):
        tool.main(["--ratios", "-1"])
    with pytest.raises(SystemExit):
        tool.main(["--spacing-factor", "0"])
