"""In-process tests for the gaps of ``tools/bench_edt.py`` (H7).

The existing CLI tests run the tool in a subprocess, which coverage does not see. These tests
call ``main`` and the helpers in this process, with the child process replaced by a stub.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_edt.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_edt_h7", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


def test_estimated_bytes_per_voxel_is_the_largest_phase(tool: ModuleType) -> None:
    # voxelization chunk phase 2 * int64 = 16, parity phase int64 + bool = 9,
    # distance bool + float32 + int32 + float64 = 17, wall estimate 2 * float32 + 2 * bool = 10
    assert tool.estimated_bytes_per_voxel() == 17


@pytest.mark.parametrize("name", ["cube", "cylinder", "sphere", "plate", "t_junction"])
def test_t0_mesh_builds_every_listed_solid(tool: ModuleType, name: str) -> None:
    assert name in tool.T0_SOLIDS
    mesh = tool._t0_mesh(name, 0.1)
    assert mesh.volume_m3 > 0.0


def test_t0_mesh_rejects_unknown_solid(tool: ModuleType) -> None:
    with pytest.raises(ValueError, match="unknown T0 solid 'blob'"):
        tool._t0_mesh("blob", 0.1)


def test_posix_max_rss_is_none_on_windows(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool.sys, "platform", "win32")
    assert tool._posix_max_rss_bytes() is None


def test_native_peak_memory_posix_branch(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "_posix_max_rss_bytes", lambda: 123)
    assert tool.native_peak_memory("linux") == (123, tool.MEMORY_SOURCE_POSIX)
    monkeypatch.setattr(tool, "_posix_max_rss_bytes", lambda: None)
    assert tool.native_peak_memory("linux") == (None, "not measured")


def test_query_process_memory_counters_off_windows(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool.sys, "platform", "linux")
    counters = tool.ProcessMemoryCounters()
    assert tool._query_process_memory_counters(counters) is False


def test_run_case_rejects_bad_specs(tool: ModuleType) -> None:
    with pytest.raises(ValueError, match="unknown grid path 'weird'"):
        tool.run_case(tool.CaseSpec(label="x", voxel_m=1.0, path="weird", t0_solid="cube"))
    with pytest.raises(ValueError, match="needs a T0 solid or a mesh path"):
        tool.run_case(tool.CaseSpec(label="x", voxel_m=1.0))


def test_run_case_fixed_path_on_small_t0(tool: ModuleType) -> None:
    spec = tool.CaseSpec(label="cube", voxel_m=0.02, t0_solid="cube", t0_size_m=0.1)
    result = tool.run_case(spec)
    assert result["voxels"] == (
        result["grid_shape"][0] * result["grid_shape"][1] * result["grid_shape"][2]
    )
    assert 0 < result["inside_voxels"] <= result["voxels"]
    assert result["max_distance_m"] > 0.0
    assert result["spacing_m"] == pytest.approx(0.02)
    assert "estimate_passes" not in result  # only the auto path reports the refinement


def test_run_case_measures_the_field_of_the_analysis_by_default(tool: ModuleType) -> None:
    # A 0.1 m cube of 5 voxels: the middle center is 0.05 m from the surface and 3 voxels of
    # 0.02 m from the nearest outside voxel center.
    spec = tool.CaseSpec(label="cube", voxel_m=0.02, t0_solid="cube", t0_size_m=0.1)
    assert spec.distance == "surface"
    assert tool.run_case(spec)["max_distance_m"] == pytest.approx(0.05)
    edt = dataclasses.replace(spec, distance="edt")
    assert tool.run_case(edt)["max_distance_m"] == pytest.approx(0.06)
    with pytest.raises(ValueError, match="unknown distance field 'weird'"):
        tool.run_case(dataclasses.replace(spec, distance="weird"))
    args = tool.build_parser().parse_args(["--t0", "--distance", "edt", "--voxel-mm", "2"])
    assert {s.distance for s in tool.build_specs(args)} == {"edt"}


def test_run_case_on_separate_bodies(tool: ModuleType) -> None:
    """The pins stand flat on the plate: the exact field, measured to the union of the bodies."""
    spec = tool.CaseSpec(label="pins", voxel_m=0.004, t0_solid="pins", t0_size_m=0.3)
    result = tool.run_case(spec)
    assert result["distance_reference"] == "surface"
    assert 0.0 < result["surface_s"] <= result["edt_s"]
    # Half the plate, and up to half a voxel diagonal less; more under the pins.
    assert 0.0115 < result["max_distance_m"] < 0.02
    edt = tool.run_case(dataclasses.replace(spec, distance="edt"))
    assert edt["distance_reference"] == "outside_voxel_center"


def test_run_isolated_reports_child_failures(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeFuture:
        def __init__(self, error: BaseException | None) -> None:
            self.error = error

        def result(self) -> dict[str, Any]:
            if self.error is not None:
                raise self.error
            return {"ok": True}

    class FakePool:
        error: BaseException | None = None

        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> FakePool:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def submit(self, fn: Any, spec: Any) -> FakeFuture:
            return FakeFuture(FakePool.error)

    monkeypatch.setattr(tool.concurrent.futures, "ProcessPoolExecutor", FakePool)
    spec = tool.CaseSpec(label="x", voxel_m=1.0, t0_solid="cube")
    assert tool._run_isolated(spec) == {"ok": True}
    FakePool.error = tool.concurrent.futures.process.BrokenProcessPool()
    assert "child process died" in tool._run_isolated(spec)["error"]
    FakePool.error = RuntimeError("bad grid")
    assert tool._run_isolated(spec) == {"error": "RuntimeError: bad grid"}


def test_positive_accepts_and_rejects(tool: ModuleType) -> None:
    assert tool._positive("2.5") == 2.5
    for bad in ("0", "-1", "nan", "inf"):
        with pytest.raises(argparse.ArgumentTypeError, match="must be positive"):
            tool._positive(bad)


def test_gb_and_path_text(tool: ModuleType) -> None:
    assert tool._gb(None) == "n/a"
    assert tool._gb(tool.BYTES_PER_GB) == "1.00"
    assert tool._path_text({"path": "fixed"}) == "fixed"
    assert tool._path_text({"path": "auto"}) == "auto"
    assert tool._path_text({"path": "auto", "estimate_passes": 3}) == "auto (3 passes)"


def test_results_table_error_row(tool: ModuleType) -> None:
    rows = [
        tool.evaluate({"error": "boom"}, 60.0, 8.0)
        | {"label": "bad", "path": "fixed", "voxel_m": 0.002},
        tool.evaluate({"error": "boom"}, 60.0, 8.0)
        | {"label": "bad2", "path": "auto", "voxel_m": None},
    ]
    table = tool.results_table(rows)
    assert "| bad | fixed | 2 |" in table
    assert "| bad2 | auto |  |" in table
    assert "FAIL (boom)" in table
    assert "Native peak memory" not in table


def test_estimate_table_marks_memory_threshold(tool: ModuleType) -> None:
    text = tool.estimate_table([100.0, 100.0, 100.0], [10.0, 0.1], 0.5)
    lines = text.splitlines()
    assert "100 x 100 x 100 mm bounding box" in lines[0]
    assert lines[-2].endswith("| yes |")  # 10 mm: a few thousand voxels
    assert lines[-1].endswith("| no |")  # 0.1 mm: 1e9 voxels at 41 B each is far above 0.5 GB


def test_upper_bytes_per_voxel_is_the_grid_generation_bound(tool: ModuleType) -> None:
    from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL

    assert tool.upper_bytes_per_voxel() == PEAK_BYTES_PER_CELL
    assert tool.upper_bytes_per_voxel() > tool.estimated_bytes_per_voxel()


def test_estimate_table_threshold_uses_the_upper_bound(tool: ModuleType) -> None:
    # 1 mm in a 100 mm cube: 102^3 voxels with one padding layer on each side.
    _, count = tool.estimate_grid([0.1, 0.1, 0.1], 0.001)
    lower = count * tool.estimated_bytes_per_voxel()
    upper = count * tool.upper_bytes_per_voxel()
    # A threshold between the two bounds: the lower bound alone would say "yes".
    threshold_gb = (lower + upper) / 2 / tool.BYTES_PER_GB
    text = tool.estimate_table([100.0, 100.0, 100.0], [1.0], threshold_gb)
    row = text.splitlines()[-1]
    assert row.endswith("| no |")
    assert f"| {lower / tool.BYTES_PER_GB:.2f} | {upper / tool.BYTES_PER_GB:.2f} |" in row


def test_main_with_stubbed_child_writes_json(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = {
        "grid_shape": [10, 10, 10],
        "spacing_m": 0.01,
        "voxels": 1000,
        "inside_voxels": 500,
        "max_distance_m": 0.04,
        "grid_s": 0.1,
        "edt_s": 0.2,
        "tracemalloc_peak_bytes": 1000,
        "baseline_native_peak_bytes": 10,
        "native_peak_bytes": 2000,
        "native_memory_source": "stub source",
    }
    seen: list[Any] = []

    def run_isolated(spec: Any) -> dict[str, Any]:
        seen.append(spec)
        return dict(result)

    monkeypatch.setattr(tool, "_run_isolated", run_isolated)
    out = tmp_path / "bench.json"
    code = tool.main(["--t0", "--t0-solids", "cube", "--voxel-mm", "10", "--out", str(out)])
    assert code == 0
    assert [s.path for s in seen] == ["fixed", "auto"]
    captured = capsys.readouterr()
    assert "Thresholds (ADR 0001)" in captured.out
    assert "Native peak memory: stub source." in captured.out
    assert "running T0 cube 300 mm (fixed, 10 mm)" in captured.err
    assert "auto spacing" in captured.err
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert [c["verdict"] for c in payload["cases"]] == ["PASS", "PASS"]
    assert payload["estimated_bytes_per_voxel"] == tool.estimated_bytes_per_voxel()
    assert payload["upper_bytes_per_voxel"] == tool.upper_bytes_per_voxel()


def test_main_rejects_bad_threads_and_missing_mesh(tool: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--threads must be at least 1"):
        tool.main(["--threads", "0"])
    with pytest.raises(SystemExit, match="mesh file"):
        tool.main([str(tmp_path / "nope.stl")])
