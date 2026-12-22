"""Failures of ``--blob-mib``, ``--limit-demo`` and the estimates of ``bench_project_io`` (#1739).

They end with one line on stderr instead of a traceback, and nothing measured is lost. The child
processes are replaced with stubs, except in the two tests that let a real child time out.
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
CHILD_ERROR = "child failed (1): Traceback:\n  File x\n\nMemoryError: no memory\n"
CHILD_REASON = "child failed (1): Traceback: ... MemoryError: no memory"


@pytest.fixture
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io_1739", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (subprocess.TimeoutExpired("child", 5.0), "blob timed out after 5 s"),
        (RuntimeError(CHILD_ERROR), CHILD_REASON),
        (OSError("cannot start"), "OSError: cannot start"),
    ],
)
def test_a_failed_blob_size_is_reported_and_the_other_sizes_are_kept(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    error: Exception,
    reason: str,
) -> None:
    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        if args == ["--worker-blob", "2"]:
            raise error
        return {"blob_mib": int(args[1]), "save_s": 0.5}

    monkeypatch.setattr(tool, "_spawn", spawn)
    out = tmp_path / "blob.json"
    argv = ["--blob-mib", "1", "2", "3", "--timeout-s", "5", "--out", str(out)]
    assert tool.main(argv) == 1

    measured = [{"blob_mib": 1, "save_s": 0.5}, {"blob_mib": 3, "save_s": 0.5}]
    failed = {"blob_mib": 2, "error": reason}
    assert json.loads(out.read_text(encoding="utf-8")) == [measured[0], failed, measured[1]]
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [f"[2 MiB] failed: {reason}"]
    assert [json.loads(line) for line in captured.out.splitlines()] == measured


def test_blob_children_that_really_time_out_are_all_recorded(
    tool: ModuleType, tmp_path: Path
) -> None:
    out = tmp_path / "blob.json"
    argv = ["--blob-mib", "1", "200", "--timeout-s", "0.001", "--out", str(out)]
    assert tool.main(argv) == 1
    reason = "blob timed out after 0.001 s"
    assert json.loads(out.read_text(encoding="utf-8")) == [
        {"blob_mib": 1, "error": reason},
        {"blob_mib": 200, "error": reason},
    ]


def test_a_limit_demo_that_really_times_out_prints_one_line(
    tool: ModuleType, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    out = tmp_path / "demo.json"
    assert tool.main(["--limit-demo", "--timeout-s", "0.001", "--out", str(out)]) == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == ["limit demo failed: child timed out after 0.001 s"]
    assert captured.out == ""
    assert not out.exists()


def test_a_limit_demo_whose_child_fails_prints_one_line(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        raise RuntimeError(CHILD_ERROR)

    monkeypatch.setattr(tool, "_spawn", spawn)
    assert tool.main(["--limit-demo"]) == 1
    assert capsys.readouterr().err.splitlines() == [f"limit demo failed: {CHILD_REASON}"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (
            ["--estimate-bbox-mm", "5e-324", "5e-324", "5e-324"],
            "error: --estimate-bbox-mm: no finest voxel size can be found for [5e-324, ",
        ),
        # The table still works for this one, but not the search for the finest voxel size.
        (
            ["--estimate-bbox-mm", "1e307", "1e-5", "1e-5"],
            "error: --estimate-bbox-mm: no finest voxel size can be found for [1e+307, ",
        ),
        (
            ["--estimate-bbox-mm", "1e200", "1e200", "1e200"],
            "error: --estimate-bbox-mm, --estimate-voxel-mm: the grid of [1e+200, ",
        ),
        (
            ["--estimate-voxel-mm", "5e-324"],
            "error: --estimate-bbox-mm, --estimate-voxel-mm: the grid of [1000.0, ",
        ),
    ],
)
def test_an_estimate_that_cannot_be_computed_is_a_usage_error_before_any_run(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    message: str,
) -> None:
    ran: list[int] = []

    def bench_size(edge_voxels: int, *args: Any) -> Any:
        ran.append(edge_voxels)
        raise RuntimeError("must not run")

    monkeypatch.setattr(tool, "bench_size", bench_size)
    with pytest.raises(SystemExit) as stopped:
        tool.main(["--edge-voxels", "8", *options])
    assert stopped.value.code == 2
    assert ran == []
    assert message in capsys.readouterr().err.splitlines()[-1]


def test_the_estimates_are_not_needed_in_the_other_modes(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "_spawn", lambda args, timeout_s: {"ok": True})
    bbox = ["--estimate-bbox-mm", "5e-324", "5e-324", "5e-324"]
    assert tool.main(["--blob-mib", "1", *bbox]) == 0
    assert tool.main(["--limit-demo", *bbox]) == 0
