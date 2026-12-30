"""A size that times out or fails in ``tools/bench_project_io.py`` keeps the other sizes (#1568).

The child processes and the project of each size are replaced with stubs, so no benchmark runs.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_project_io.py"
ARGV = ["--edge-voxels", "8", "16", "32", "--repeat", "1", "--timeout-s", "5"]
FAILED_EDGE = 16


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io_1568", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The tool with a stubbed project per size and no question about the free memory."""
    module = _load_tool()
    monkeypatch.setattr(module, "_build_project", lambda directory, edge, solid: directory)
    monkeypatch.setattr(module, "_results_file_bytes", lambda project: (1000, 2000))
    monkeypatch.setattr(module, "_field_shape", lambda project: [10, 10, 10])
    monkeypatch.setattr(module, "_free_memory_gb", lambda: None)
    return module


def _stub_spawn(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    failing_phase: str,
    fail: Callable[[list[str], float], dict[str, Any]],
) -> None:
    """Replace ``_spawn``: ``failing_phase`` of the size ``FAILED_EDGE`` calls ``fail``."""
    failed_spacing_mm = repr(tool.BOX_MM / FAILED_EDGE)

    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        spacing_mm = args[args.index("--worker-spacing-mm") + 1]
        if args[:2] == ["--worker", failing_phase] and spacing_mm == failed_spacing_mm:
            return fail(args, timeout_s)
        return {"seconds": 0.5, "peak_bytes": 2048, "baseline_peak_bytes": 1024, "exit_code": 0}

    monkeypatch.setattr(tool, "_spawn", spawn)


def _timeout(args: list[str], timeout_s: float) -> dict[str, Any]:
    raise subprocess.TimeoutExpired(args, timeout_s)


def _killed(args: list[str], timeout_s: float) -> dict[str, Any]:
    raise RuntimeError("child ['--worker'] failed (-9): ")


def _traceback(args: list[str], timeout_s: float) -> dict[str, Any]:
    raise RuntimeError("child failed (1): Traceback:\n  File x\n\nMemoryError: no memory\n")


def _exit_code(args: list[str], timeout_s: float) -> dict[str, Any]:
    return {
        "seconds": 0.5,
        "peak_bytes": None,
        "baseline_peak_bytes": None,
        "exit_code": 1,
        "stderr": "error: too large\n",
    }


@pytest.mark.parametrize(
    ("phase", "fail", "reason"),
    [
        ("analyze", _timeout, "analyze timed out after 5 s"),
        ("report", _timeout, "report timed out after 5 s"),
        ("analyze", _killed, "child ['--worker'] failed (-9):"),
        ("load", _traceback, "child failed (1): Traceback: ... MemoryError: no memory"),
        ("analyze", _exit_code, "mrf analyze failed: error: too large"),
        ("info", _exit_code, "info failed: error: too large"),
    ],
)
def test_a_failed_size_is_reported_and_the_other_sizes_are_kept(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    phase: str,
    fail: Callable[[list[str], float], dict[str, Any]],
    reason: str,
) -> None:
    _stub_spawn(tool, monkeypatch, phase, fail)
    out = tmp_path / "io.json"
    assert tool.main([*ARGV, "--out", str(out)]) == 1

    first, failed, last = json.loads(out.read_text(encoding="utf-8"))
    assert [first["edge_voxels"], last["edge_voxels"]] == [8, 32]
    for measured in (first, last):
        assert set(measured["phases"]) == set(tool.PHASES)
        assert "error" not in measured
    assert failed == {"edge_voxels": 16, "voxel_mm": 12.5, "error": reason}

    captured = capsys.readouterr()
    assert f"[16] failed: {reason}" in captured.err.splitlines()
    assert "| 8 | analyze |" in captured.out
    assert "| 32 | analyze |" in captured.out
    assert "| 16 |" not in captured.out


def test_the_exit_code_is_zero_when_no_size_failed(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_spawn(tool, monkeypatch, "no such phase", _timeout)
    out = tmp_path / "io.json"
    assert tool.main([*ARGV, "--out", str(out)]) == 0
    records = json.loads(out.read_text(encoding="utf-8"))
    assert [r["edge_voxels"] for r in records] == [8, 16, 32]


def test_the_run_ends_normally_when_every_size_failed(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_spawn(tool, monkeypatch, "analyze", _timeout)
    out = tmp_path / "io.json"
    argv = ["--edge-voxels", str(FAILED_EDGE), "--timeout-s", "5", "--out", str(out)]
    assert tool.main(argv) == 1
    [failed] = json.loads(out.read_text(encoding="utf-8"))
    assert failed["error"] == "analyze timed out after 5 s"


def test_an_error_in_the_parent_process_keeps_the_other_sizes(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _stub_spawn(tool, monkeypatch, "no such phase", _timeout)

    def build(directory: Path, edge: int, solid: str) -> Path:
        if edge == FAILED_EDGE:
            raise zipfile.BadZipFile("File is not a zip file")
        return directory

    monkeypatch.setattr(tool, "_build_project", build)
    out = tmp_path / "io.json"
    assert tool.main([*ARGV, "--out", str(out)]) == 1
    records = json.loads(out.read_text(encoding="utf-8"))
    assert [r["edge_voxels"] for r in records] == [8, 16, 32]
    assert records[1]["error"] == "BadZipFile: File is not a zip file"


def test_an_error_without_a_message_gives_its_type(tool: ModuleType) -> None:
    assert tool._one_line(MemoryError()) == "MemoryError"


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("powershell", 60), FileNotFoundError("powershell")]
)
def test_free_memory_that_cannot_be_read_does_not_end_the_run(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    module = _load_tool()

    def run(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(module.sys, "platform", "win32")
    monkeypatch.setattr(module.subprocess, "run", run)
    assert module._free_memory_gb() is None


def test_a_failed_report_phase_returns_the_message_of_the_cli(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tool, "_run_cli", lambda argv: (1, "", "error: too large"))
    result = tool._worker("report", tmp_path / "model.mrcast", tmp_path, 1.0)
    assert result["exit_code"] == 1
    assert result["stderr"] == "error: too large"
