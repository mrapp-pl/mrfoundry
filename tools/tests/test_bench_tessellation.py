"""Tests for ``tools/bench_tessellation.py`` (one small solid, one tolerance)."""

from __future__ import annotations

import importlib.util
import itertools
import math
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_tessellation.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_tessellation", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_point_triangle_distance_regions() -> None:
    tool = _load_tool()
    tri = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]])
    points = np.array(
        [
            [0.25, 0.25, 2.0],  # above the face
            [-1.0, -1.0, 0.0],  # vertex region A
            [2.0, 0.0, 0.0],  # vertex region B
            [0.0, 3.0, 0.0],  # vertex region C
            [0.5, -1.0, 0.0],  # edge AB
            [1.0, 1.0, 0.0],  # edge BC
            [-1.0, 0.5, 0.0],  # edge CA
        ]
    )
    got = tool.point_triangle_distances_m(points, tri)
    expected = [2.0, math.sqrt(2.0), 1.0, 2.0, 1.0, math.sqrt(2.0) / 2.0, 1.0]
    assert got == pytest.approx(expected)


def test_default_tolerance_comes_first() -> None:
    tool = _load_tool()
    from mrfoundry.cad.step_reader import DEFAULT_RELATIVE_LINEAR_DEFLECTION

    tolerances = tool.default_tolerances()
    assert tolerances[0] == DEFAULT_RELATIVE_LINEAR_DEFLECTION
    assert all(a > b for a, b in itertools.pairwise(tolerances))


def test_cylinder_case_matches_brep(tmp_path: Path) -> None:
    tool = _load_tool()
    result = tool.measure_case("cylinder", 1e-3, tmp_path)
    assert result.watertight
    assert result.triangles > 0
    # The mesh is inscribed, so it is smaller than the exact solid, by well under 1 %.
    assert -1.0 < result.volume_deviation_percent < 0.0
    assert -1.0 < result.area_deviation_percent < 0.0
    assert result.exact_wall_m is None
    assert result.exact_volume_m3 == pytest.approx(math.pi * 0.05**2 * 0.1, rel=1e-9)


def test_tube_wall_is_not_thicker_than_exact(tmp_path: Path) -> None:
    tool = _load_tool()
    result = tool.measure_case("tube_r100_w4", 1e-3, tmp_path)
    assert result.exact_wall_m == pytest.approx(0.004)
    assert result.mesh_min_wall_m is not None
    assert 0.0 < result.mesh_min_wall_m <= result.exact_wall_m * (1 + 1e-6)


def test_markdown_table_has_a_row_per_result(tmp_path: Path) -> None:
    tool = _load_tool()
    results = tool.run(["cylinder"], [1e-3])
    table = tool.render_markdown(results).splitlines()
    assert len(table) == 3
    assert table[2].startswith("| cylinder |")


def test_main_rejects_bad_tolerance() -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit):
        tool.main(["--tolerances", "-1"])
