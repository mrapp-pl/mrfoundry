"""Tests for ``tools/bench_hot_spots.py`` (I2): the child protocol run in this process, the
generated shapes, the parent's failure and abort paths, the process helpers and the command
line. The existing file covers the readers, the summary and end-to-end runs."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_hot_spots.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_hot_spots_i2", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_tool()


def _protocol_lines(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return capsys.readouterr().out.splitlines()


def test_run_child_zones_prints_the_protocol(capsys: pytest.CaptureFixture[str]) -> None:
    bench.run_child("block", 2e4, 2, "zones")
    lines = _protocol_lines(capsys)
    assert lines[0] == f"PID {os.getpid()}"
    info_line, *rest = [line for line in lines if line.startswith("RESULT ")]
    info = json.loads(info_line[len("RESULT ") :])["info"]
    assert info["inside_voxels"] > 0
    assert info["cells"] >= info["inside_voxels"]
    assert len(info["grid_shape"]) == 3
    assert info["spacing_mm"] > 0
    phases = [line for line in lines if line.startswith("PHASE ")]
    assert [p.split()[1] for p in phases] == ["1", "0", "2", "0"]
    final = json.loads(rest[-1][len("RESULT ") :])
    assert len(final["reps"]) == 2
    assert all(rep["total_s"] > 0 for rep in final["reps"])
    assert all(rep["hot_spots_s"] >= 0 for rep in final["reps"])
    assert final["zones"] >= 1
    assert final["process_peak_bytes"] > 0


def test_run_child_routes_reports_its_counts(capsys: pytest.CaptureFixture[str]) -> None:
    bench.run_child("block", 2e4, 1, "routes")
    results = [line for line in _protocol_lines(capsys) if line.startswith("RESULT ")]
    final = json.loads(results[-1][len("RESULT ") :])
    assert final["zones"] >= 1
    assert final["extra"]["routes"] >= 0
    assert final["extra"]["unfed_zones"] >= 0


def test_run_child_convergence_compares_two_grids(capsys: pytest.CaptureFixture[str]) -> None:
    bench.run_child("block", 2e4, 1, "convergence")
    results = [line for line in _protocol_lines(capsys) if line.startswith("RESULT ")]
    extra = json.loads(results[-1][len("RESULT ") :])["extra"]
    assert extra["fine_inside_voxels"] > extra["coarse_inside_voxels"] > 0
    assert extra["fine_cells"] > extra["coarse_cells"]
    assert extra["matches"] <= min(extra["coarse_hot_spots"], extra["fine_hot_spots"])


def test_run_child_rejects_an_unknown_shape() -> None:
    with pytest.raises(ValueError, match="unknown shape 'cube'"):
        bench.make_mesh_mm("cube")


def test_tilted_plate_keeps_the_volume_of_its_box() -> None:
    mesh = bench.make_mesh_mm("tilted_plate")
    # rotation keeps the volume: 240 x 240 x 80 mm
    assert mesh.volume == pytest.approx(240.0 * 240.0 * 80.0, rel=1e-9)
    assert mesh.is_watertight


def test_tilted_cylinder_has_the_volume_of_its_128_sided_prism() -> None:
    mesh = bench.make_mesh_mm("tilted_cylinder")
    sections = 128
    # area of a regular polygon of n sides inscribed in a circle of radius r, times the height
    prism = sections / 2 * 50.0**2 * math.sin(2 * math.pi / sections) * 200.0
    assert mesh.volume == pytest.approx(prism, rel=1e-9)
    assert mesh.is_watertight


def test_bulbs_row_spans_its_three_zones() -> None:
    mesh = bench.make_mesh_mm("bulbs_row")
    assert mesh.bounds[0].tolist() == pytest.approx([0.0, 0.0, 0.0])
    assert mesh.bounds[1].tolist() == pytest.approx([390.0, 100.0, 100.0])
    assert mesh.is_watertight


def test_linux_reader_of_a_missing_process_reads_none() -> None:
    reader = bench._LinuxReader(999_999_999)
    assert reader.current_bytes() is None
    assert reader.close() is None


@pytest.mark.skipif(sys.platform != "win32", reason="working set reader is Windows only")
def test_windows_reader_of_a_missing_process_reads_none() -> None:
    reader = bench._WindowsReader(999_999_999)
    try:
        assert reader.current_bytes() is None
    finally:
        reader.close()


def test_free_physical_memory_is_positive() -> None:
    assert bench.free_physical_bytes() > 0


def test_linux_process_list_only_on_linux() -> None:
    commands = bench._linux_commands()
    if sys.platform.startswith("linux"):
        assert bench.count_processes(commands)["python_processes"] >= 1
    else:
        assert commands == []


def test_stop_tree_kills_a_running_child() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        bench.stop_tree(proc)
        assert proc.wait(timeout=60) != 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_machine_load_counts_python_processes() -> None:
    load = bench.machine_load()
    assert set(load) == {"python_processes", "pytest_processes", "free_mib"}
    assert load["python_processes"] >= 1  # this interpreter
    assert 0 <= load["pytest_processes"] <= load["python_processes"]
    assert load["free_mib"] > 0


def test_a_failing_child_is_reported_as_failed() -> None:
    case = bench.Case("cube", 2e4)  # not a shape: the child raises and exits with 1
    result = bench.run_case(case, 1, int(2e9), 0.01)
    assert result.status == "failed"
    assert result.detail == "child exit code 1"
    assert result.reps == []


def test_a_child_above_the_memory_limit_is_aborted() -> None:
    result = bench.run_case(bench.Case("block", 2e4), 1, 1, 0.01)
    assert result.status == "aborted"
    assert "passed the limit of 0.00 GB" in result.detail
    assert result.process_peak_bytes > 0
    assert result.reps == []


def test_main_skips_cases_below_the_free_memory_floor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "result.json"
    args = ["--shape", "block", "--voxels", "2e4", "--min-free-gb", "1e9", "--out", str(out)]
    assert bench.main(args) == 0
    assert "skip block 2e+04: free" in capsys.readouterr().out
    assert json.loads(out.read_text(encoding="utf-8")) == []


def test_main_reports_an_unsupported_platform(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unsupported() -> str:
        raise OSError("no memory reading for platform 'darwin'")

    monkeypatch.setattr(bench, "memory_backend", unsupported)
    assert bench.main(["--shape", "block"]) == 2
    assert "no memory reading for platform 'darwin'" in capsys.readouterr().err


def test_main_child_mode_runs_one_child_in_process(capsys: pytest.CaptureFixture[str]) -> None:
    assert bench.main(["--child", "block", "2e4", "1"]) == 0
    assert any(line.startswith("RESULT ") for line in _protocol_lines(capsys))


def test_default_arguments() -> None:
    args = bench.parse_args([])
    assert args.shape == list(bench.SHAPES)
    assert args.voxels == [1e6, 1e7, 3e7]
    assert args.step == "zones"
    assert args.repeat == 3
    assert args.limit_gb == 2.0
    assert args.poll_s == 0.005
