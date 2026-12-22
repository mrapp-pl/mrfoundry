"""Tests for the 3D view benchmark ``tools/bench_voxel_surface_view.py`` (small sizes only)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from mrfoundry.mesh.boundary_surface import voxel_boundary_surface

TOOL = Path(__file__).resolve().parents[1] / "bench_voxel_surface_view.py"
GIB = 1024**3


@pytest.fixture
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_voxel_surface_view", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(**changes: Any) -> dict[str, Any]:
    """What a child process measures (invented values)."""
    return {
        "faces": 158,
        "build_s": 0.5,
        "first_render_s": 2.0,
        "frame_s": 1.0,
        "frames_s": [1.0],
        "baseline_peak_bytes": 1 * 1024**2,
        "surface_peak_bytes": 2 * 1024**2,
        "build_peak_bytes": 3 * 1024**2,
        "peak_bytes": 4 * 1024**2,
        "renderer": "invented",
    } | changes


# --- The generated solid ----------------------------------------------------------------


@pytest.mark.parametrize("edge", [*range(5, 26), 40])
def test_the_face_count_is_that_of_the_boundary_surface(tool: ModuleType, edge: int) -> None:
    surface = voxel_boundary_surface(tool.finned_block(edge), 0.0, tool.SPACING_M)
    assert tool.finned_block_faces(edge) == surface.face_count


def test_the_block_has_fins_on_a_base_plate(tool: ModuleType) -> None:
    mask = tool.finned_block(16)
    assert mask[:, :, :4].all()
    above = mask[:, :, 4:]
    assert np.array_equal(above.all(axis=(1, 2)), above.any(axis=(1, 2)))
    assert above[:, 0, 0].tolist() == ([True] * 4 + [False] * 4) * 2


@pytest.mark.parametrize("faces", [1000, 100_000, 1_000_000, 10_000_000])
def test_the_edge_is_the_smallest_with_enough_faces(tool: ModuleType, faces: int) -> None:
    edge = tool.edge_for_faces(faces)
    assert tool.finned_block_faces(edge - 1) < faces <= tool.finned_block_faces(edge)
    # "About" the requested number: the next block is never much larger.
    assert tool.finned_block_faces(edge) < 1.5 * faces


def test_few_faces_give_the_smallest_block(tool: ModuleType) -> None:
    assert tool.edge_for_faces(1) == tool.MIN_EDGE_VOXELS
    for function in (tool.finned_block, tool.finned_block_faces):
        with pytest.raises(ValueError, match="edge of 5 voxels, got 4"):
            function(tool.MIN_EDGE_VOXELS - 1)


# --- One size after another --------------------------------------------------------------


def test_the_memory_check_compares_the_estimate_with_the_free_memory(tool: ModuleType) -> None:
    needed = tool.PROCESS_BYTES + 100 * 1000
    assert tool.skip_reason(1000, 100.0, needed) is None
    assert tool.skip_reason(1000, 100.0, None) is None
    assert "is free" in tool.skip_reason(1000, 100.0, needed - 1)


def test_a_size_that_does_not_fit_is_skipped_and_the_others_run(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(tool, "_free_bytes", lambda: 2 * GIB)
    started: list[int] = []

    def spawn(edge: int, *_: Any) -> dict[str, Any]:
        started.append(edge)
        return _run()

    monkeypatch.setattr(tool, "_spawn", spawn)
    out = tmp_path / "results.json"
    argv = ["--faces", "1000", "10000000", "2000", "--edges", "with", "--repeat", "1"]
    assert tool.main([*argv, "--out", str(out)]) == 0
    assert started == [tool.edge_for_faces(1000), tool.edge_for_faces(2000)]
    first, large, last = json.loads(out.read_text(encoding="utf-8"))["sizes"]
    assert "2.0 GiB is free" in large["skipped"]
    assert "runs" not in large
    assert "runs" in first
    assert "runs" in last
    captured = capsys.readouterr()
    assert f"[{large['faces']} faces, with edges] skipped: needs about" in captured.err
    assert str(large["faces"]) not in captured.out


@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_a_failed_size_does_not_end_the_run(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    failure: str,
) -> None:
    bad_edge = tool.edge_for_faces(2000)

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if command[command.index("--worker") + 1] != str(bad_edge):
            return subprocess.CompletedProcess(command, 0, json.dumps(_run()) + "\n", "")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 1, "", "Traceback\nMemoryError: no room\n")

    monkeypatch.setattr(tool.subprocess, "run", run)
    monkeypatch.setattr(tool, "_free_bytes", lambda: None)
    out = tmp_path / "results.json"
    argv = ["--faces", "1000", "2000", "3000", "--edges", "without", "--timeout-s", "5"]
    assert tool.main([*argv, "--out", str(out)]) == 1
    sizes = json.loads(out.read_text(encoding="utf-8"))["sizes"]
    assert ["error" in size for size in sizes] == [False, True, False]
    expected = {
        "exit": "child process ended with code 1: MemoryError: no room",
        "timeout": "timed out after 5 s",
    }[failure]
    assert sizes[1]["error"] == expected
    name = f"[{tool.finned_block_faces(bad_edge)} faces, without edges]"
    captured = capsys.readouterr()
    assert f"{name} failed: {expected}" in captured.err.splitlines()
    assert len(captured.out.split("\n\n")[0].splitlines()) == 2 + 2


def test_the_runs_of_a_size_give_the_median_time_and_the_largest_peak(tool: ModuleType) -> None:
    runs = [
        _run(frame_s=3.0, peak_bytes=5),
        _run(frame_s=1.0, peak_bytes=9),
        _run(frame_s=2.0, peak_bytes=None),
    ]
    merged = tool.merge_runs(runs)
    assert merged["frame_s"] == 2.0
    assert merged["peak_bytes"] == 9
    assert merged["runs"] == runs
    unknown = tool.merge_runs([_run(peak_bytes=None)])
    assert unknown["peak_bytes"] is None
    row = tool.format_table([{"faces": 158, "edges": "with"} | unknown]).splitlines()[-1]
    assert row == "| 158 | with | 0.500 | 2.000 | 1.000 | 1 | 2 | 3 | n/a |"


def test_the_renderer_is_read_from_the_capabilities(tool: ModuleType) -> None:
    text = "OpenGL vendor string:  Mesa\nOpenGL renderer string:  llvmpipe (LLVM)\n"
    assert tool._opengl_renderer(text) == "llvmpipe (LLVM)"
    assert tool._opengl_renderer("") == "unknown"


# --- Arguments ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--faces", "0"], "--faces: must be at least 1"),
        (["--faces", "1e5"], "--faces: must be an integer"),
        (["--faces"], "--faces: expected at least one argument"),
        (["--edges", "some"], "--edges: invalid choice"),
        (["--frames", "0"], "--frames: must be at least 1"),
        (["--repeat", "-1"], "--repeat: must be at least 1"),
        (["--timeout-s", "inf"], "--timeout-s: must be positive and finite"),
        (["--timeout-s", "soon"], "--timeout-s: must be a number"),
        (["--bytes-per-face", "0"], "--bytes-per-face: must be positive and finite"),
        (["--out", "missing/results.json"], "does not exist"),
        (["--out", "."], "is a directory, not a file"),
    ],
)
def test_bad_arguments_end_before_any_run(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    argv: list[str],
    message: str,
) -> None:
    def no_run(*_: Any) -> dict[str, Any]:
        raise AssertionError("no size may run")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tool, "_spawn", no_run)
    with pytest.raises(SystemExit) as stopped:
        tool.main(argv)
    assert stopped.value.code == 2
    assert message in capsys.readouterr().err


# --- A real run --------------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="Windows CI runners have no OpenGL 3.2 driver for an off-screen render",
)
def test_a_small_surface_end_to_end(tool: ModuleType, tmp_path: Path) -> None:
    out = tmp_path / "results.json"
    argv = ["--faces", "1000", "--frames", "2", "--repeat", "1", "--out", str(out)]
    completed = subprocess.run(
        [sys.executable, str(TOOL), *argv],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert completed.returncode == 0, completed.stderr
    results = json.loads(out.read_text(encoding="utf-8"))
    assert results["machine"]["vtk"]
    assert [size["edges"] for size in results["sizes"]] == ["without", "with"]
    for size in results["sizes"]:
        assert size["faces"] == size["runs"][0]["faces"] >= 1000
        assert all(size[name] > 0 for name in tool.TIMES)
        assert len(size["runs"][0]["frames_s"]) == 2
        assert size["renderer"] != "unknown"
        if sys.platform in ("linux", "win32"):
            peaks = [size[name] for name in tool.PEAKS]
            assert peaks == sorted(peaks)
            assert peaks[0] > 0
        assert f"| {size['faces']} | {size['edges']} |" in completed.stdout
    assert "OpenGL renderer: " in completed.stdout
