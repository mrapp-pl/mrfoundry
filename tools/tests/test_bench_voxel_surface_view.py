"""Tests for the 3D view benchmark ``tools/bench_voxel_surface_view.py`` (small sizes only)."""

from __future__ import annotations

import importlib.util
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest
import pyvista as pv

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


VTK_WARNING = "\x1b[0m\x1b[33mvtkXOpenGLRenderWindow WARN| bad X server connection\x1b[0m\n"


@pytest.mark.parametrize(
    ("child", "reason"),
    [
        (
            "sys.stderr.write('Traceback\\nMemoryError: no room\\n'); sys.exit(1)",
            "child process ended with 1: MemoryError: no room",
        ),
        # Results do not count when the child ends badly after it printed them.
        ("print('{}'); sys.exit(3)", "child process ended with 3: no message"),
        ("pass", "child process ended with 0: no message"),
        ("time.sleep(60)", "timed out after 5 s"),
    ],
    ids=["error", "error-after-the-results", "no-results", "timeout"],
)
def test_a_failed_size_does_not_end_the_run(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    child: str,
    reason: str,
) -> None:
    bad_edge = tool.edge_for_faces(2000)
    real_popen = subprocess.Popen
    commands: list[list[str]] = []

    def popen(command: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        """Start a small real child in place of the benchmark."""
        if "--worker" not in command:  # taskkill, which stops the child on Windows
            other: subprocess.Popen[str] = real_popen(command, **kwargs)
            return other
        commands.append(command)
        bad = command[command.index("--worker") + 1] == str(bad_edge)
        code = child if bad else f"print({json.dumps(_run())!r})"
        process: subprocess.Popen[str] = real_popen(
            [sys.executable, "-c", f"import sys, time; {code}"], **kwargs
        )
        return process

    monkeypatch.setattr(tool.subprocess, "Popen", popen)
    monkeypatch.setattr(tool, "_free_bytes", lambda: None)
    out = tmp_path / "results.json"
    argv = ["--faces", "1000", "2000", "3000", "--edges", "both", "--timeout-s", "5"]
    argv += ["--frames", "7", "--repeat", "2", "--out", str(out)]
    if reason.startswith("timed out"):  # one waiting child is enough
        argv[argv.index("both")] = "with"
    began = time.monotonic()
    assert tool.main(argv) == 1
    assert time.monotonic() - began < 50  # the waiting child was stopped
    sizes = json.loads(out.read_text(encoding="utf-8"))["sizes"]
    failed = [size for size in sizes if "error" in size]
    assert {size["edge_voxels"] for size in failed} == {bad_edge}
    assert {size["error"] for size in failed} == {reason}
    captured = capsys.readouterr()
    name = f"[{tool.finned_block_faces(bad_edge)} faces, with edges]"
    assert f"{name} failed: {reason}" in captured.err.splitlines()
    measured = [size for size in sizes if "runs" in size]
    assert len(measured) == len(sizes) - len(failed)
    assert all(len(size["runs"]) == 2 for size in measured)
    assert len(captured.out.split("\n\n")[0].splitlines()) == 2 + len(measured)
    # Every child got the options; a failed size is not run again.
    expected = [
        ["--worker", str(size["edge_voxels"]), "--edges", size["edges"], "--frames", "7"]
        for size in sizes
        for _ in range(1 if "error" in size else 2)
    ]
    assert [command[2:] for command in commands] == expected


def test_the_reason_of_a_crash_is_not_the_warning_of_vtk(tool: ModuleType) -> None:
    assert tool._failure_reason(-11, VTK_WARNING) == (
        "child process was killed by signal 11: no message"
    )
    assert tool._failure_reason(1, f"\x1b[31mno driver\x1b[0m\n{VTK_WARNING}") == (
        "child process ended with 1: no driver"
    )


def test_the_finished_runs_of_a_size_that_then_fails_are_kept(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    free = iter([None, None, 0])
    monkeypatch.setattr(tool, "_free_bytes", lambda: next(free))
    monkeypatch.setattr(tool, "_spawn", lambda *_: _run())
    out = tmp_path / "results.json"
    assert tool.main(["--faces", "1000", "--edges", "with", "--out", str(out)]) == 0
    [size] = json.loads(out.read_text(encoding="utf-8"))["sizes"]
    assert "0.0 GiB is free" in size["skipped"]
    assert size["finished_runs"] == [_run(), _run()]


@pytest.mark.skipif(sys.platform not in ("linux", "win32"), reason="no memory reading here")
def test_the_memory_readings(tool: ModuleType) -> None:
    assert tool._free_bytes() > 0
    before = tool._peak_bytes()
    block = np.ones(200 * 1024**2, dtype=np.uint8)
    high = tool._peak_bytes()
    del block
    # A peak does not go down when the memory is given back. The system counts it only roughly.
    assert before > 0
    assert high > 100 * 1024**2
    assert tool._peak_bytes() > high - 100 * 1024**2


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


needs_opengl = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="Windows CI runners have no OpenGL 3.2 driver for an off-screen render",
)


@needs_opengl
@pytest.mark.parametrize("with_edges", [False, True])
def test_the_run_draws_what_was_asked_and_turns_the_camera(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, with_edges: bool
) -> None:
    drawn: list[pv.PolyData] = []
    turns: list[float] = []
    add_mesh, azimuth = pv.Plotter.add_mesh, pv.Camera.Azimuth

    def spy_add_mesh(self: pv.Plotter, mesh: pv.PolyData, **kwargs: Any) -> Any:
        drawn.append(mesh)
        return add_mesh(self, mesh, **kwargs)

    def spy_azimuth(self: pv.Camera, angle: float) -> None:
        turns.append(angle)
        azimuth(self, angle)

    monkeypatch.setattr(pv.Plotter, "add_mesh", spy_add_mesh)
    monkeypatch.setattr(pv.Camera, "Azimuth", spy_azimuth, raising=False)
    result = tool._worker(16, with_edges, 3)
    faces = tool.finned_block_faces(16)
    # Closed surface of quads, two faces at each edge: two edges per face.
    lines = [2 * faces] if with_edges else []
    assert [mesh.n_cells for mesh in drawn] == [2 * faces, *lines]
    assert result["edge_lines"] == sum(lines)
    assert turns == [tool.TURN_DEG] * 3
    assert len(result["frames_s"]) == 3
    assert result["frame_s"] == statistics.median(result["frames_s"])


@needs_opengl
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
        assert (size["runs"][0]["edge_lines"] > 0) == (size["edges"] == "with")
        assert size["renderer"] != "unknown"
        if sys.platform in ("linux", "win32"):
            peaks = [size[name] for name in tool.PEAKS]
            assert peaks == sorted(peaks)
            assert peaks[0] > 0
        assert f"| {size['faces']} | {size['edges']} |" in completed.stdout
    assert "OpenGL renderer: " in completed.stdout
