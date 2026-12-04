"""Tests for the sprint 0 benchmark tool ``tools/bench_edt.py``."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_edt.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_edt", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def test_estimate_grid_matches_voxelize_layout() -> None:
    tool = _load_tool()
    # 1000 x 800 x 600 mm at 1 mm: 1000 voxels plus one padding layer on each side.
    shape, count = tool.estimate_grid([1.0, 0.8, 0.6], 1e-3)
    assert shape == (1002, 802, 602)
    assert count == 1002 * 802 * 602

    from mrfoundry.mesh import Alignment, layout_voxel_grid

    bounds = [[0.0, 0.0, 0.0], [0.1234, 0.05, 0.0731]]
    layout = layout_voxel_grid(bounds, 2e-3, Alignment.none(), padding_voxels=tool.PADDING_VOXELS)
    assert tool.estimate_grid(bounds[1], 2e-3) == (layout.shape, layout.cell_count)


def test_estimate_grid_rejects_invalid_input() -> None:
    tool = _load_tool()
    with pytest.raises(ValueError, match="voxel size"):
        tool.estimate_grid([1.0, 1.0, 1.0], 0.0)
    with pytest.raises(ValueError, match="bounding box"):
        tool.estimate_grid([1.0, -1.0, 1.0], 1e-3)


def test_evaluate_applies_thresholds() -> None:
    tool = _load_tool()
    measured = {
        "voxels": 1000,
        "voxelize_s": 1.0,
        "edt_s": 2.0,
        "tracemalloc_peak_bytes": 2_000,
        "baseline_rss_bytes": 1_000,
        "max_rss_bytes": 10_000,
    }
    passed = tool.evaluate(measured, max_seconds=3.0, max_memory_gb=1.0)
    assert passed["passed"]
    assert passed["total_s"] == pytest.approx(3.0)
    assert passed["memory_checked_bytes"] == 10_000
    assert passed["bytes_per_voxel"] == pytest.approx(9.0)
    assert not tool.evaluate(measured, max_seconds=2.9, max_memory_gb=1.0)["passed"]
    assert not tool.evaluate(measured, max_seconds=3.0, max_memory_gb=9e-6)["passed"]
    # Without max RSS (Windows) the traced peak is used.
    no_rss = {**measured, "baseline_rss_bytes": None, "max_rss_bytes": None}
    assert (
        tool.evaluate(no_rss, max_seconds=3.0, max_memory_gb=1.0)["memory_checked_bytes"] == 2_000
    )
    assert not tool.evaluate({"error": "boom"}, max_seconds=3.0, max_memory_gb=1.0)["passed"]


def test_cli_end_to_end_on_t0_and_mesh_file(tmp_path: Path) -> None:
    from mrfoundry.geometry import t0

    # A local mesh file in millimeters, as a real casting would be passed.
    mesh_path = tmp_path / "block.stl"
    t0.cube(20.0).mesh.to_trimesh().export(mesh_path)
    out = tmp_path / "results.json"

    result = _run(
        str(mesh_path),
        "--t0",
        "--t0-size-mm",
        "20",
        "--t0-solids",
        "cube",
        "--voxel-mm",
        "4",
        "--out",
        str(out),
    )

    assert result.returncode == 0, result.stderr
    assert "| T0 cube 20 mm | 4 | 7x7x7 |" in result.stdout
    assert "| block.stl | 4 | 7x7x7 |" in result.stdout
    assert "Estimate for a 1000 x 800 x 600 mm bounding box" in result.stdout
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["thresholds"] == {"max_seconds": 30.0, "max_memory_gb": 8.0}
    cases = payload["cases"]
    assert [case["label"] for case in cases] == ["T0 cube 20 mm", "block.stl"]
    for case in cases:
        assert "error" not in case
        assert case["voxels"] == 7**3
        # A 20 mm cube at 4 mm: 5 x 5 x 5 voxel centers inside.
        assert case["inside_voxels"] == 5**3
        assert case["passed"]


def test_cli_reports_failed_threshold(tmp_path: Path) -> None:
    result = _run(
        "--t0",
        "--t0-size-mm",
        "20",
        "--t0-solids",
        "cube",
        "--voxel-mm",
        "4",
        "--max-seconds",
        "1e-12",
    )
    assert result.returncode == 0, result.stderr
    assert "| FAIL |" in result.stdout


def test_cli_rejects_missing_file(tmp_path: Path) -> None:
    result = _run(str(tmp_path / "missing.stl"))
    assert result.returncode != 0
    assert "not found" in result.stderr


@pytest.mark.slow
def test_cli_t0_realistic_size_at_2_mm(tmp_path: Path) -> None:
    out = tmp_path / "results.json"
    result = _run("--t0", "--voxel-mm", "2", "--out", str(out))
    assert result.returncode == 0, result.stderr
    cases = json.loads(out.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 5
    assert all("error" not in case for case in cases)
