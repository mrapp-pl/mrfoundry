"""Tests for the OpenCL stencil benchmark ``tools/bench_opencl_stencil.py``."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np
import pytest

from mrfoundry.app.hardware import CpuInfo, HardwareInfo, MemoryInfo, OpenCLDevice

TOOL = Path(__file__).resolve().parents[1] / "bench_opencl_stencil.py"

CASE_FIELDS = {
    "precision",
    "edge",
    "cells",
    "bytes_per_launch",
    "launches",
    "kernel_min_s",
    "kernel_median_s",
    "kernel_max_s",
    "bandwidth_gb_per_s",
    "cells_per_s",
    "tdr_fraction",
    "exceeds_tdr",
    "skipped",
    "error",
}


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_opencl_stencil", TOOL)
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
        timeout=300,
    )


def _hardware(devices: tuple[OpenCLDevice, ...] = ()) -> HardwareInfo:
    return HardwareInfo(
        cpu=CpuInfo(4, 2, None, None),
        memory=MemoryInfo(8 * 2**30, 4 * 2**30, None),
        opencl_devices=devices,
        notes=(),
    )


def _opencl_available() -> bool:
    """Whether both the tool's device list (``detect_hardware``) and ``pyopencl`` see a device."""
    from mrfoundry.app.hardware import detect_hardware

    if not detect_hardware().opencl_devices:
        return False
    try:
        import pyopencl as cl

        return any(platform.get_devices() for platform in cl.get_platforms())
    except Exception:
        return False


def test_tiny_grid_writes_json_and_summary(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    result = _run("--cells", "1000", "--repeat", "2", "--warmup", "0", "--json", str(out))
    assert result.returncode == 0, result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["schema_version"] == 1
    assert report["tool"] == "bench_opencl_stencil"
    assert report["settings"]["edges"] == [10]
    assert report["settings"]["repeat"] == 2
    assert report["settings"]["tdr_s"] == 2.0
    assert set(report["hardware"]) == {"cpu", "memory", "opencl_devices", "notes"}

    numpy_backend = report["backends"][0]
    assert numpy_backend["backend"] == "numpy"
    assert set(numpy_backend["largest_grid"]) == {"fp32", "fp64"}
    assert [c["precision"] for c in numpy_backend["cases"]] == ["fp32", "fp64"]
    for case in numpy_backend["cases"]:
        assert set(case) == CASE_FIELDS
        assert case["cells"] == 1000
        assert case["launches"] == 2
        assert case["skipped"] is None
        assert case["error"] is None
        assert case["kernel_min_s"] <= case["kernel_median_s"] <= case["kernel_max_s"]
        assert case["bandwidth_gb_per_s"] > 0
        assert case["cells_per_s"] > 0
        assert case["tdr_fraction"] is None  # NumPy runs on the CPU: no GPU timeout.
    itemsizes = {"fp32": 4, "fp64": 8}
    for case in numpy_backend["cases"]:
        assert case["bytes_per_launch"] == 2 * 1000 * itemsizes[case["precision"]]

    assert "numpy: NumPy" in result.stdout
    if not report["opencl_found"]:
        assert "No OpenCL device was found." in result.stdout
        assert len(report["backends"]) == 1


def test_no_opencl_device_runs_numpy_and_says_so() -> None:
    tool = _load_tool()
    report = tool.run_benchmark([27], repeat=1, warmup=0, hardware=_hardware())
    assert report["opencl_found"] is False
    assert "No OpenCL device was found." in report["notes"]
    assert [b["backend"] for b in report["backends"]] == ["numpy"]
    assert all(c["error"] is None for c in report["backends"][0]["cases"])
    assert "note: No OpenCL device was found." in tool.summary_lines(report)


def test_json_folder_must_exist(tmp_path: Path) -> None:
    result = _run("--cells", "1000", "--json", str(tmp_path / "missing" / "out.json"))
    assert result.returncode == 2
    assert "--json" in result.stderr


def _assert_summary_then_write_error(result: subprocess.CompletedProcess[str], out: Path) -> None:
    assert result.returncode == 1, result.stderr
    assert "numpy: NumPy" in result.stdout
    assert "cells/s" in result.stdout
    errors = result.stderr.splitlines()
    assert len(errors) == 1, result.stderr
    assert errors[0].startswith(f"error: cannot write {out}: ")


def test_summary_is_printed_when_the_json_name_is_too_long(tmp_path: Path) -> None:
    out = tmp_path / ("a" * 300 + ".json")
    result = _run("--cells", "1000", "--repeat", "1", "--backends", "numpy", "--json", str(out))
    _assert_summary_then_write_error(result, out)


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full (Linux)")
def test_summary_is_printed_when_the_disk_is_full() -> None:
    out = Path("/dev/full")
    result = _run("--cells", "1000", "--repeat", "1", "--backends", "numpy", "--json", str(out))
    _assert_summary_then_write_error(result, out)


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full (Linux)")
def test_json_is_written_when_the_summary_cannot_be_printed(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    args = ["--cells", "1000", "--repeat", "1", "--backends", "numpy", "--json", str(out)]
    with Path("/dev/full").open("w") as full:
        result = subprocess.run(
            [sys.executable, str(TOOL), *args],
            stdout=full,
            stderr=subprocess.PIPE,
            check=False,
            timeout=300,
        )
    assert result.returncode != 0
    assert json.loads(out.read_text(encoding="utf-8"))["tool"] == "bench_opencl_stencil"


def test_edge_for_cells_rounds_to_a_cube() -> None:
    tool = _load_tool()
    assert tool.edge_for_cells(1e6) == 100
    assert tool.edge_for_cells(1e7) == 215
    assert tool.edge_for_cells(1e8) == 464
    assert tool.edge_for_cells(1) == tool.MIN_EDGE
    with pytest.raises(ValueError, match="positive"):
        tool.edge_for_cells(0)


def test_largest_edge_respects_both_limits() -> None:
    tool = _load_tool()
    # 1000 cells of 4 bytes per buffer: 10^3 fits exactly.
    assert tool.largest_edge(4, per_array_limit_bytes=4000, total_limit_bytes=None, arrays=2) == 10
    assert tool.largest_edge(4, per_array_limit_bytes=3999, total_limit_bytes=None, arrays=2) == 9
    # Two buffers within 8000 bytes: again 1000 cells each.
    assert tool.largest_edge(4, per_array_limit_bytes=10**9, total_limit_bytes=8000, arrays=2) == 10
    assert (
        tool.largest_edge(8, per_array_limit_bytes=None, total_limit_bytes=None, arrays=3) is None
    )
    # Exact for large cubes, where the floating-point cube root may be off by one.
    edge = 1_000_003
    assert (
        tool.largest_edge(1, per_array_limit_bytes=edge**3, total_limit_bytes=None, arrays=1)
        == edge
    )


def test_numpy_stencil_matches_a_cell_by_cell_loop() -> None:
    tool = _load_tool()
    u = tool.make_input(5, np.float64)
    out = tool.numpy_stencil(u)
    expected = u.copy()
    for i in range(1, 4):
        for j in range(1, 4):
            for k in range(1, 4):
                neighbors = (
                    u[i - 1, j, k]
                    + u[i + 1, j, k]
                    + u[i, j - 1, k]
                    + u[i, j + 1, k]
                    + u[i, j, k - 1]
                    + u[i, j, k + 1]
                )
                expected[i, j, k] = (
                    tool.CENTER_WEIGHT * u[i, j, k] + tool.NEIGHBOR_WEIGHT * neighbors
                )
    np.testing.assert_allclose(out, expected, rtol=0, atol=1e-15)
    weight_sum = tool.CENTER_WEIGHT + 6 * tool.NEIGHBOR_WEIGHT
    assert weight_sum == pytest.approx(1.0)


def test_summarize_times_compares_with_the_timeout() -> None:
    tool = _load_tool()
    case = tool.CaseResult(precision="fp32", edge=10, cells=1000, bytes_per_launch=8000)
    tool.summarize_times(case, [0.5, 3.0, 1.0], tdr_s=2.0)
    assert case.launches == 3
    assert case.kernel_median_s == 1.0
    assert case.bandwidth_gb_per_s == pytest.approx(8000 / 1.0 / 1e9)
    assert case.cells_per_s == pytest.approx(1000.0)
    assert case.tdr_fraction == pytest.approx(1.5)
    assert case.exceeds_tdr is True


def test_pair_opencl_devices_by_name_and_vendor() -> None:
    tool = _load_tool()

    def detected(name: str) -> OpenCLDevice:
        return OpenCLDevice(name, "Vendor", "GPU", 2**30, 2**28, 8, False)

    cl_devices: list[Any] = [
        SimpleNamespace(name="B ", vendor="Vendor"),
        SimpleNamespace(name="A", vendor="Vendor"),
        SimpleNamespace(name="A", vendor="Vendor"),
    ]
    paired = tool.pair_opencl_devices(
        [detected("A"), detected("A"), detected("B"), detected("C")], cl_devices
    )
    assert paired == [cl_devices[1], cl_devices[2], cl_devices[0], None]


def test_unpaired_opencl_device_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool, "_pyopencl_devices", lambda notes: [])
    device = OpenCLDevice("Fake GPU", "Vendor", "GPU", 2**30, 2**28, 8, True)
    report = tool.run_benchmark(
        [27], backends=["opencl"], repeat=1, warmup=0, hardware=_hardware((device,))
    )
    assert report["opencl_found"] is True
    (entry,) = report["backends"]
    assert entry["error"] == "pyopencl does not list this device"
    # Each buffer within 2^28 bytes and both within 2^30 bytes.
    assert entry["largest_grid"]["fp32"] == {"edge": 406, "cells": 406**3}
    assert entry["largest_grid"]["fp64"] == {"edge": 322, "cells": 322**3}


def test_verification_entry_applies_the_tolerance() -> None:
    tool = _load_tool()
    reference = np.ones((3, 3, 3))
    assert tool.verification_entry(reference, reference, "fp64", 3)["passed"]
    off = reference.copy()
    off[1, 1, 1] += 1e-3
    entry = tool.verification_entry(off, reference, "fp32", 3)
    assert not entry["passed"]
    assert entry["max_abs_error"] == pytest.approx(1e-3)


def test_launch_sizes_pad_to_the_work_group() -> None:
    tool = _load_tool()
    assert tool.LOCAL_SIZE == (32, 4, 1)
    # 215 (the 1e7 default) and the prime 101 have no divisor near 32: pad instead.
    assert tool.launch_sizes(215, 1024, (1024, 1024, 64)) == ((224, 216, 215), (32, 4, 1))
    assert tool.launch_sizes(101, 256, (256, 256, 256)) == ((128, 104, 101), (32, 4, 1))
    assert tool.launch_sizes(64, 256, (256, 256, 256)) == ((64, 64, 64), (32, 4, 1))
    # A device that cannot run 128 work-items per group gets the driver's choice.
    assert tool.launch_sizes(101, 64, (64, 64, 64)) == ((101, 101, 101), None)
    assert tool.launch_sizes(101, 1024, (16, 1024, 1024)) == ((101, 101, 101), None)


def test_kernel_reads_the_six_face_neighbors_once() -> None:
    """Without a device the kernel cannot run here; at least check its stencil expression."""
    tool = _load_tool()
    source = tool.KERNEL_SOURCE
    reads = re.findall(r"u\[c( [+-] (?:si|sj|1))?\]", source.split("out[c] = center")[1])
    assert sorted(reads) == sorted([" - si", " + si", " - sj", " + sj", " - 1", " + 1", ""])
    assert "const size_t sj = n;" in source
    assert "const size_t si = (size_t)n * n;" in source
    assert "if (i >= n || j >= n || k >= n)" in source


def test_numpy_case_that_does_not_fit_is_skipped() -> None:
    tool = _load_tool()
    # 3 arrays of 4-byte cells within 12 000 bytes: 1000 cells, so 10^3 fits and 11^3 does not.
    result = tool.run_numpy([10, 11], ["fp32"], repeat=1, warmup=0, available_bytes=12_000)
    assert result.largest_grid["fp32"] == {"edge": 10, "cells": 1000}
    fits, too_big = result.cases
    assert fits.skipped is None
    assert fits.launches == 1
    assert too_big.skipped == "needs 3 arrays of 11^3 cells; largest is 10^3"
    assert too_big.launches == 0
    assert too_big.kernel_median_s is None


def test_numpy_memory_error_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()

    def no_memory(edge: int, dtype: Any) -> Any:
        raise MemoryError("out of memory")

    monkeypatch.setattr(tool, "make_input", no_memory)
    result = tool.run_numpy([10], ["fp64"], repeat=1, warmup=0, available_bytes=None)
    (case,) = result.cases
    assert case.error == "MemoryError: out of memory"
    assert case.kernel_median_s is None


def test_verify_edge_below_three_is_rejected() -> None:
    result = _run("--cells", "1000", "--verify-edge", "2")
    assert result.returncode == 2
    assert "--verify-edge" in result.stderr


@pytest.mark.skipif(not _opencl_available(), reason="no OpenCL device on this computer")
def test_opencl_devices_agree_with_numpy() -> None:
    tool = _load_tool()
    report = tool.run_benchmark([1000], backends=["opencl"], repeat=2, warmup=1, verify_edge=8)
    assert report["opencl_found"] is True
    for backend in report["backends"]:
        assert backend["backend"] == "opencl"
        assert backend["error"] is None, backend["error"]
        assert backend["verification"]["fp32"]["passed"], backend["verification"]
        if backend["fp64"]:
            assert backend["verification"]["fp64"]["passed"], backend["verification"]
        for case in backend["cases"]:
            assert set(case) == CASE_FIELDS
            assert case["error"] is None, case["error"]
            assert case["launches"] == 2
            assert case["tdr_fraction"] is not None
            assert case["exceeds_tdr"] is False
