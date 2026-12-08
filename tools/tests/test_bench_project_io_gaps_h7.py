"""In-process tests for the gaps of ``tools/bench_project_io.py`` (H7).

The existing test runs the tool in a subprocess, which coverage does not see. These tests call
the functions in this process, on an 8-voxel cube, and replace the child processes with stubs.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_project_io.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io_h7", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


def test_finest_voxel_rejects_bad_limit_and_oversized_single_voxel(tool: ModuleType) -> None:
    with pytest.raises(ValueError, match="positive"):
        tool.finest_voxel_mm_under_limit([10.0, 10.0, 10.0], 0)
    with pytest.raises(ValueError, match="positive"):
        tool.finest_voxel_mm_under_limit([10.0, 10.0, 10.0], 100, bytes_per_voxel=0.0)
    with pytest.raises(ValueError, match="single voxel"):
        tool.finest_voxel_mm_under_limit([10.0, 10.0, 10.0], 1)


def test_bytes_per_voxel(tool: ModuleType) -> None:
    assert tool.bytes_per_voxel(100, 50) == pytest.approx(2.0)
    with pytest.raises(ValueError, match="positive"):
        tool.bytes_per_voxel(100, 0)


def test_mib_and_median(tool: ModuleType) -> None:
    assert tool._mib(None) == "n/a"
    assert tool._mib(1024**2) == "1.0"
    assert tool._median([3.0, 1.0, 2.0]) == pytest.approx(2.0)


def test_format_estimates_rows(tool: ModuleType) -> None:
    text = tool.format_estimates([10.0, 10.0, 10.0], [5.0, 1.0], 1024**3)
    lines = text.splitlines()
    assert len(lines) == 4
    count = tool.grid_voxels([10.0, 10.0, 10.0], 5.0)
    assert f"| 5 | {count:.4g} |" in lines[2]


def test_format_table_with_and_without_shape(tool: ModuleType) -> None:
    phase = {"seconds": 0.5, "peak_bytes": 1024**2, "baseline_peak_bytes": None}
    phases = {name: dict(phase) for name in tool.PHASES}
    with_shape = tool.SizeResult(8, 12.5, [10, 10, 10], 1000, 2048, 4096, phases)
    without = tool.SizeResult(4, 25.0, None, 216, 100, 200, phases)
    table = tool.format_table([with_shape, without])
    assert "10x10x10" in table
    assert "| n/a |" in table
    assert "| 8 | analyze | 0.500 | 1.0 | n/a |" in table


def test_build_project_sphere_and_cube(tool: ModuleType, tmp_path: Path) -> None:
    cube = tool._build_project(tmp_path, 8, "cube")
    assert cube.name == "model.mrcast"
    assert cube.is_file()
    sphere = tool._build_project(tmp_path, 8, "sphere")
    assert sphere.is_file()
    assert (tmp_path / "sphere.stl").is_file()


def test_build_project_reports_import_failure(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "_run_cli", lambda argv: (1, "", "boom"))
    with pytest.raises(RuntimeError, match="mrf import failed: boom"):
        tool._build_project(tmp_path, 8, "cube")


def test_run_cli_captures_output(tool: ModuleType, tmp_path: Path) -> None:
    project = tool._build_project(tmp_path, 8, "cube")
    code, out, err = tool._run_cli(["info", str(project)])
    assert code == 0
    assert out.strip()
    assert err == ""


def test_peak_bytes_is_int_or_none(tool: ModuleType) -> None:
    peak = tool._peak_bytes()
    assert peak is None or (isinstance(peak, int) and peak > 0)


def test_worker_phases_in_process(tool: ModuleType, tmp_path: Path) -> None:
    project = tool._build_project(tmp_path, 8, "cube")
    spacing = tool.BOX_MM / 8
    analyze = tool._worker("analyze", project, tmp_path, spacing)
    assert analyze["exit_code"] == 0
    assert analyze["seconds"] > 0
    for phase in ("load", "info"):
        result = tool._worker(phase, project, tmp_path, spacing)
        assert result["phase"] == phase
    field = tool._worker("field", project, tmp_path, spacing)
    assert field["load_s"] > 0
    save = tool._worker("save", project, tmp_path, spacing)
    assert save["saved_bytes"] > 0
    assert (tmp_path / "saved.mrcast").is_file()
    report = tool._worker("report", project, tmp_path, spacing)
    assert report["exit_code"] == 0
    assert report["html_bytes"] > 0
    with pytest.raises(ValueError, match="unknown phase"):
        tool._worker("nope", project, tmp_path, spacing)


def test_results_file_bytes_and_field_shape(tool: ModuleType, tmp_path: Path) -> None:
    project = tool._build_project(tmp_path, 8, "cube")
    assert tool._field_shape(project) is None  # imported, not analyzed yet
    code, _out, err = tool._run_cli(["analyze", str(project), "--spacing-mm", str(tool.BOX_MM / 8)])
    assert code == 0, err
    assert tool._field_shape(project) == [10, 10, 10]
    npz, total = tool._results_file_bytes(project)
    assert npz > 0
    assert total == project.stat().st_size


def test_limit_demo_restores_the_limit(tool: ModuleType, tmp_path: Path) -> None:
    import mrfoundry.project.archive as archive

    before = dict(archive.save_project.__kwdefaults__ or {})
    demo = tool._limit_demo(tmp_path, 8, "cube")
    assert archive.save_project.__kwdefaults__ == before
    assert demo["limit_bytes"] == tool.LIMIT_DEMO_BYTES
    assert isinstance(demo["exit_code"], int)
    assert "analyses_in_project_after" in demo


def test_blob_worker_round_trips_the_blob(tool: ModuleType, tmp_path: Path) -> None:
    result = tool._blob_worker(tmp_path, 1)
    assert result["blob_mib"] == 1
    assert result["blob_read_bytes"] == 1024**2
    assert result["mrcast_bytes"] >= 1024**2  # random bytes do not compress


def test_spawn_parses_last_json_line(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args[0], 0, 'noise\n{"a": 1}\n{"a": 2}\n', "")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    assert tool._spawn(["--x"], 1.0) == {"a": 2}


@pytest.mark.parametrize(("code", "stdout"), [(1, '{"a": 1}'), (0, "no json here")])
def test_spawn_failure_raises(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, code: int, stdout: str
) -> None:
    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args[0], code, stdout, "stderr text")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="stderr text"):
        tool._spawn(["--x"], 1.0)


def test_free_memory_gb(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool.sys, "platform", "linux")
    assert tool._free_memory_gb() is None
    monkeypatch.setattr(tool.sys, "platform", "win32")

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args[0], 0, "3,5\n", "")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    assert tool._free_memory_gb() == pytest.approx(3.5)

    def bad_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args[0], 1, "", "err")

    monkeypatch.setattr(tool.subprocess, "run", bad_run)
    assert tool._free_memory_gb() is None


def _fake_child(exit_code_by_phase: dict[str, int] | None = None) -> Any:
    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        phase = args[1]
        return {
            "phase": phase,
            "exit_code": (exit_code_by_phase or {}).get(phase, 0),
            "stderr": "failure text",
            "seconds": 0.25,
            "peak_bytes": 2048,
            "baseline_peak_bytes": 1024,
        }

    return spawn


def test_bench_size_with_stubbed_children(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    child = _fake_child()

    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        calls.append(args[1])
        return child(args, timeout_s)  # type: ignore[no-any-return]

    monkeypatch.setattr(tool, "_spawn", spawn)
    # the stub does not analyze, so the project holds no field: voxels come from the formula
    result = tool.bench_size(8, "cube", 2, 10.0, lambda: None)
    assert calls[0] == "analyze"
    assert calls.count("load") == 2
    assert result.shape is None
    assert result.voxels == tool.grid_voxels([tool.BOX_MM] * 3, tool.BOX_MM / 8)
    assert result.phases["load"]["seconds"] == pytest.approx(0.25)


def test_bench_size_analyze_failure_raises(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "_spawn", _fake_child({"analyze": 2}))
    with pytest.raises(RuntimeError, match="mrf analyze failed: failure text"):
        tool.bench_size(8, "cube", 1, 10.0, lambda: 1.5)


def test_bench_size_later_phase_failure_raises(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "_spawn", _fake_child({"load": 3}))
    with pytest.raises(RuntimeError, match="load failed: failure text"):
        tool.bench_size(8, "cube", 1, 10.0, lambda: None)


def test_main_worker_modes(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tool._build_project(tmp_path, 8, "cube")
    argv = ["--worker", "info", "--worker-project", str(project), "--worker-scratch", str(tmp_path)]
    assert tool.main(argv) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["phase"] == "info"
    assert tool.main(["--worker-blob", "1"]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["blob_mib"] == 1
    demo_dir = tmp_path / "demo"
    demo_dir.mkdir()
    demo_argv = ["--worker-limit-demo", str(demo_dir), "--solid", "cube", "--edge-voxels", "8"]
    assert tool.main(demo_argv) == 0
    assert json.loads(capsys.readouterr().out)["limit_bytes"] == tool.LIMIT_DEMO_BYTES


def test_main_blob_and_limit_demo_spawn_children(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[list[str]] = []

    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        seen.append(args)
        return {"args": args}

    monkeypatch.setattr(tool, "_spawn", spawn)
    assert tool.main(["--blob-mib", "1", "2"]) == 0
    assert [a[1] for a in seen] == ["1", "2"]
    seen.clear()
    assert tool.main(["--limit-demo", "--solid", "cube"]) == 0
    assert seen[0][0] == "--worker-limit-demo"
    assert "--worker-limit-demo" in capsys.readouterr().out


def test_main_full_run_with_stubs(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    phase = {"seconds": 0.1, "peak_bytes": 1024**2, "baseline_peak_bytes": 1024**2}
    phases = {name: dict(phase) for name in tool.PHASES}
    size = tool.SizeResult(8, 12.5, [10, 10, 10], 1000, 2048, 4096, phases)
    sizes: list[int] = []

    def fake_bench(edge: int, *args: Any) -> Any:
        sizes.append(edge)
        return size

    monkeypatch.setattr(tool, "bench_size", fake_bench)
    free = iter([0.5, 8.0])
    monkeypatch.setattr(tool, "_free_memory_gb", lambda: next(free))
    out = tmp_path / "res.json"
    argv = ["--edge-voxels", "4", "8", "--min-free-gb", "1", "--out", str(out)]
    assert tool.main([*argv, "--estimate-voxel-mm", "2.0"]) == 0
    captured = capsys.readouterr()
    assert "skipping 4: only 0.50 GB free" in captured.err
    assert sizes == [8]
    assert "Finest voxel size" in captured.out
    assert json.loads(out.read_text(encoding="utf-8"))[0]["edge_voxels"] == 8
