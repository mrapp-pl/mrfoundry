"""Tests for the sprint 0 benchmark tool ``tools/bench_edt.py``."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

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


def _measured(**overrides: object) -> dict[str, object]:
    measured: dict[str, object] = {
        "voxels": 1000,
        "grid_s": 1.0,
        "edt_s": 2.0,
        "tracemalloc_peak_bytes": 2_000,
        "baseline_native_peak_bytes": 1_000,
        "native_peak_bytes": 10_000,
    }
    measured.update(overrides)
    return measured


def test_evaluate_applies_thresholds() -> None:
    tool = _load_tool()
    measured = _measured()
    passed = tool.evaluate(measured, max_seconds=3.0, max_memory_gb=1.0)
    assert passed["passed"]
    assert passed["verdict"] == "PASS"
    assert passed["memory_measured"]
    assert passed["total_s"] == pytest.approx(3.0)
    assert passed["memory_checked_bytes"] == 10_000
    assert passed["bytes_per_voxel"] == pytest.approx(9.0)
    slow = tool.evaluate(measured, max_seconds=2.9, max_memory_gb=1.0)
    assert (slow["passed"], slow["verdict"]) == (False, "FAIL")
    big = tool.evaluate(measured, max_seconds=3.0, max_memory_gb=9e-6)
    assert (big["passed"], big["verdict"]) == (False, "FAIL")
    # The traced peak counts when it is larger than the native peak.
    traced = tool.evaluate(
        _measured(tracemalloc_peak_bytes=20_000), max_seconds=3.0, max_memory_gb=1.0
    )
    assert traced["memory_checked_bytes"] == 20_000
    error = tool.evaluate({"error": "boom"}, max_seconds=3.0, max_memory_gb=1.0)
    assert (error["passed"], error["verdict"]) == (False, "FAIL")


def test_evaluate_never_passes_without_native_memory() -> None:
    tool = _load_tool()
    # Issue #27: without a native figure the verdict used the tracemalloc peak alone and
    # passed, although tracemalloc misses the native buffers of the edt package.
    no_native = _measured(baseline_native_peak_bytes=None, native_peak_bytes=None)
    result = tool.evaluate(no_native, max_seconds=3.0, max_memory_gb=1.0)
    assert not result["passed"]
    assert result["verdict"] == "NOT MEASURED"
    assert not result["memory_measured"]
    assert result["memory_checked_bytes"] == 2_000
    # A definite failure stays a failure: on time, or on the traced peak alone.
    slow = tool.evaluate(no_native, max_seconds=2.9, max_memory_gb=1.0)
    assert slow["verdict"] == "FAIL"
    big = tool.evaluate(no_native, max_seconds=3.0, max_memory_gb=1e-6)
    assert big["verdict"] == "FAIL"
    # A native peak without a baseline still gives a verdict.
    no_baseline = tool.evaluate(
        _measured(baseline_native_peak_bytes=None), max_seconds=3.0, max_memory_gb=1.0
    )
    assert no_baseline["verdict"] == "PASS"
    assert no_baseline["bytes_per_voxel"] == pytest.approx(2.0)


def test_results_table_flags_not_measured_memory() -> None:
    tool = _load_tool()
    row = {
        "label": "part.stl",
        "path": "auto",
        "voxel_m": None,
        "grid_shape": [10, 10, 10],
        "spacing_m": 2e-3,
        "estimate_passes": 3,
        "native_memory_source": "not measured",
        **_measured(baseline_native_peak_bytes=None, native_peak_bytes=None),
    }
    table = tool.results_table([tool.evaluate(row, max_seconds=3.0, max_memory_gb=1.0)])
    assert "| part.stl | auto (3 passes) | 2 | 10x10x10 |" in table
    assert "| n/a |" in table
    assert "| NOT MEASURED |" in table
    assert "Native peak memory: not measured." in table
    assert "memory threshold is not confirmed" in table
    assert "PASS" not in table


def test_process_memory_counters_layout() -> None:
    tool = _load_tool()
    # PROCESS_MEMORY_COUNTERS: two DWORDs, then eight SIZE_T fields (72 bytes on 64-bit
    # Windows, 40 bytes on 32-bit Windows).
    size_t = ctypes.sizeof(ctypes.c_size_t)
    assert ctypes.sizeof(tool.ProcessMemoryCounters) == 2 * 4 + 8 * size_t
    assert tool.ProcessMemoryCounters.PeakWorkingSetSize.offset == 8
    assert tool.ProcessMemoryCounters.PeakPagefileUsage.offset == 8 + 7 * size_t


def test_native_peak_memory_windows_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    sizes: list[int] = []

    def fake_query(counters: Any) -> bool:
        sizes.append(counters.cb)
        counters.PeakWorkingSetSize = 123_456_789
        counters.WorkingSetSize = 1_000
        return True

    monkeypatch.setattr(tool, "_query_process_memory_counters", fake_query)
    peak, source = tool.native_peak_memory("win32")
    assert peak == 123_456_789
    assert source == "peak working set (GetProcessMemoryInfo)"
    assert sizes == [ctypes.sizeof(tool.ProcessMemoryCounters)]


def test_native_peak_memory_windows_failure_is_not_measured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool, "_query_process_memory_counters", lambda counters: False)
    assert tool.native_peak_memory("win32") == (None, "not measured")
    # A call that succeeds but reports no working set is not a measurement either.
    monkeypatch.setattr(tool, "_query_process_memory_counters", lambda counters: True)
    assert tool.native_peak_memory("win32") == (None, "not measured")


def test_ru_maxrss_units() -> None:
    tool = _load_tool()
    assert tool.ru_maxrss_bytes(2_048, "linux") == 2_048 * 1024
    assert tool.ru_maxrss_bytes(2_048, "darwin") == 2_048


def test_native_peak_memory_on_this_platform() -> None:
    tool = _load_tool()
    peak, source = tool.native_peak_memory()
    assert peak is not None
    assert peak > 0
    if sys.platform == "win32":
        assert source == "peak working set (GetProcessMemoryInfo)"
    else:
        assert source == "max RSS (getrusage)"
    # The peak never decreases, also not after the process allocated and freed memory.
    block = bytearray(32 * 1024 * 1024)
    del block
    later, _ = tool.native_peak_memory()
    assert later is not None
    assert later >= peak


def test_build_specs_covers_both_paths() -> None:
    tool = _load_tool()
    args = tool.build_parser().parse_args(
        ["--t0", "--t0-solids", "cube", "plate", "--voxel-mm", "2", "1"]
    )
    specs = tool.build_specs(args)
    assert [(s.path, s.label, s.voxel_m) for s in specs] == [
        ("fixed", "T0 cube 300 mm", pytest.approx(2e-3)),
        ("fixed", "T0 plate 300 mm", pytest.approx(2e-3)),
        ("fixed", "T0 cube 300 mm", pytest.approx(1e-3)),
        ("fixed", "T0 plate 300 mm", pytest.approx(1e-3)),
        ("auto", "T0 cube 300 mm", None),
        ("auto", "T0 plate 300 mm", None),
    ]
    only_auto = tool.build_parser().parse_args(["--t0", "--t0-solids", "cube", "--paths", "auto"])
    assert [s.path for s in tool.build_specs(only_auto)] == ["auto"]


def test_run_case_auto_path_matches_generate_voxel_grid() -> None:
    tool = _load_tool()
    from mrfoundry.mesh import generate_voxel_grid

    spec = tool.CaseSpec(label="plate", voxel_m=None, path="auto", t0_solid="plate", t0_size_m=0.1)
    result = tool.run_case(spec)
    expected = generate_voxel_grid(tool._t0_mesh("plate", 0.1))
    assert result["grid_shape"] == list(expected.grid.mask.shape)
    assert result["spacing_m"] == pytest.approx(max(expected.grid.spacing_m))
    # The refinement passes of the automatic spacing are part of the timed grid path.
    assert result["estimate_passes"] == len(expected.estimate_passes)
    assert result["estimate_passes"] > 1
    assert result["thinnest_wall_m"] == pytest.approx(expected.thinnest_wall_m)
    assert result["native_peak_bytes"] is not None
    with pytest.raises(ValueError, match="fixed path needs a voxel size"):
        tool.run_case(tool.CaseSpec(label="x", voxel_m=None, path="fixed", t0_solid="cube"))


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
    assert "| T0 cube 20 mm | fixed | 4 | 7x7x7 |" in result.stdout
    assert "| block.stl | fixed | 4 | 7x7x7 |" in result.stdout
    assert "| T0 cube 20 mm | auto (" in result.stdout
    assert "| block.stl | auto (" in result.stdout
    assert "Native peak memory: " in result.stdout
    assert "Estimate for a 1000 x 800 x 600 mm bounding box" in result.stdout
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["thresholds"] == {"max_seconds": 30.0, "max_memory_gb": 8.0}
    cases = payload["cases"]
    assert [(case["label"], case["path"]) for case in cases] == [
        ("T0 cube 20 mm", "fixed"),
        ("block.stl", "fixed"),
        ("T0 cube 20 mm", "auto"),
        ("block.stl", "auto"),
    ]
    for case in cases:
        assert "error" not in case
        # The native peak is measured on every CI platform (Linux and Windows).
        assert case["native_peak_bytes"] > 0
        assert case["verdict"] == "PASS"
        assert case["passed"]
    for case in cases[:2]:
        assert case["voxels"] == 7**3
        # A 20 mm cube at 4 mm: 5 x 5 x 5 voxel centers inside.
        assert case["inside_voxels"] == 5**3
    for case in cases[2:]:
        assert case["voxel_m"] is None
        assert case["estimate_passes"] >= 1
        assert case["inside_voxels"] > 0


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
    # Five T0 solids and the pins on the fixed path at 2 mm and on the automatic path.
    assert [case["path"] for case in cases] == ["fixed"] * 6 + ["auto"] * 6
    assert all("error" not in case for case in cases)
    assert all(case["native_peak_bytes"] is not None for case in cases)
