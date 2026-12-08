"""Tests for ``tools/bench_hot_spots.py``: memory readers, parsers, summary, one tiny case."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_hot_spots.py"

_STATUS = """Name:\tpython
VmPeak:\t  900000 kB
VmHWM:\t  250000 kB
VmRSS:\t  200000 kB
RssAnon:\t  150000 kB
Threads:\t4
"""


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_hot_spots", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


bench = _load_tool()


def test_parse_proc_status_converts_kib_to_bytes() -> None:
    found = bench.parse_proc_status(_STATUS)
    assert found == {"VmRSS": 200000 * 1024, "VmHWM": 250000 * 1024}


def test_parse_proc_status_without_vm_lines_is_empty() -> None:
    assert bench.parse_proc_status("Name:\tkthreadd\nThreads:\t1\n") == {}


def test_parse_proc_status_rejects_an_unknown_unit() -> None:
    with pytest.raises(ValueError, match="unexpected"):
        bench.parse_proc_status("VmRSS:\t 12 MB\n")


def test_parse_meminfo_available() -> None:
    text = "MemTotal:       16000000 kB\nMemFree:  100 kB\nMemAvailable:    8000000 kB\n"
    assert bench.parse_meminfo_available(text) == 8000000 * 1024
    with pytest.raises(ValueError, match="MemAvailable"):
        bench.parse_meminfo_available("MemTotal: 1 kB\n")


def test_memory_backend_by_platform() -> None:
    assert bench.memory_backend("win32") == "windows"
    assert bench.memory_backend("linux") == "linux"
    with pytest.raises(OSError, match="darwin"):
        bench.memory_backend("darwin")


def test_count_processes_counts_python_and_pytest() -> None:
    commands = [
        "/usr/bin/python3\0-m\0pytest\0-m\0not slow\0",
        "python\0tools/bench_hot_spots.py\0",
        "C:\\venv\\Scripts\\python.exe\0-c\0pass\0",
        "/usr/bin/bash\0-c\0pytest\0",  # not a python process
        "",  # a process without a command line
    ]
    assert bench.count_processes(commands) == {"python_processes": 3, "pytest_processes": 1}


def test_own_memory_reports_current_and_peak() -> None:
    current, peak = bench.own_memory()
    assert current > 10 * 1024**2  # an interpreter with numpy is far above 10 MiB
    # Peak is a high-water mark, never below the current size. Windows reads both from one
    # GetProcessMemoryInfo call; Linux reads VmRSS and VmHWM from one /proc/self/status read.
    assert peak >= current


def test_reader_of_a_live_process() -> None:
    import os

    reader = bench.open_reader(os.getpid())
    try:
        current = reader.current_bytes()
    finally:
        reader.close()
    assert current is not None
    assert current > 10 * 1024**2


def _case_result(deltas: list[int], inside: int = 1000, cells: int = 4000) -> object:
    reps = [
        bench.Rep(
            total_s=total,
            hot_spots_s=total / 2,
            zone_moduli_s=total / 4,
            peak_delta_bytes=delta,
            baseline_bytes=0,
        )
        for total, delta in zip((3.0, 1.0, 2.0), deltas, strict=True)
    ]
    return bench.CaseResult("block", 1e3, "ok", inside_voxels=inside, cells=cells, reps=reps)


def test_summarize_takes_medians_and_per_voxel_bytes() -> None:
    summary = bench.summarize(_case_result([30 * 1024**2, 10 * 1024**2, 20 * 1024**2]))
    assert summary["median_total_s"] == 2.0
    assert summary["min_total_s"] == 1.0
    assert summary["max_total_s"] == 3.0
    assert summary["median_hot_spots_s"] == 1.0
    assert summary["median_zone_moduli_s"] == 0.5
    assert summary["median_peak_delta_mib"] == pytest.approx(20.0)
    assert summary["bytes_per_inside_voxel"] == pytest.approx(20 * 1024**2 / 1000)
    assert summary["bytes_per_cell"] == pytest.approx(20 * 1024**2 / 4000)


def test_summarize_of_a_case_without_reps_is_empty() -> None:
    assert bench.summarize(bench.CaseResult("block", 1e3, "failed")) == {}


def test_spacing_gives_the_target_voxel_count() -> None:
    spacing = bench.spacing_for_voxels_mm(1.0e6, 1.0e3)
    assert spacing == pytest.approx(10.0)


def test_a_tiny_case_runs_end_to_end(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    code = bench.main(["--shape", "block", "--voxels", "1e5", "--repeat", "1", "--out", str(out)])
    assert code == 0
    (entry,) = json.loads(out.read_text(encoding="utf-8"))
    assert entry["result"]["status"] == "ok"
    assert entry["result"]["inside_voxels"] > 0
    assert entry["summary"]["median_total_s"] > 0


@pytest.mark.parametrize("step", ["convergence", "routes"])
def test_other_steps_run_end_to_end(tmp_path: Path, step: str) -> None:
    out = tmp_path / "result.json"
    args = ["--step", step, "--shape", "block", "--voxels", "2e4", "--repeat", "1"]
    assert bench.main([*args, "--out", str(out)]) == 0
    (entry,) = json.loads(out.read_text(encoding="utf-8"))
    assert entry["result"]["status"] == "ok"
    assert entry["result"]["step"] == step
    assert entry["summary"]["median_total_s"] > 0
    extra = entry["result"]["extra"]
    if step == "convergence":
        assert extra["fine_inside_voxels"] > extra["coarse_inside_voxels"] > 0
    else:
        # The block has one zone, the riser: nothing to route (value from a run of this tool).
        assert extra["routes"] == 0


def test_bulbs_row_has_several_zones_and_routes_on_a_tiny_grid(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    args = ["--step", "routes", "--shape", "bulbs_row", "--voxels", "2e4", "--repeat", "1"]
    assert bench.main([*args, "--out", str(out)]) == 0
    (entry,) = json.loads(out.read_text(encoding="utf-8"))
    assert entry["result"]["status"] == "ok"
    assert entry["result"]["zones"] >= 2
    assert entry["result"]["extra"]["routes"] >= 1
