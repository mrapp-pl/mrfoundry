"""Benchmark of drawing the voxel boundary surface in the 3D view, by its number of faces.

Usage::

    uv run python tools/bench_voxel_surface_view.py [--faces 100000 1000000 10000000]
        [--edges both] [--frames 5] [--repeat 3] [--out results.json]

``mrfoundry.app.voxel_surface_view.voxel_surface_view`` turns the boundary surface of a voxel
grid into meshes for the 3D view. For every size of ``--faces``, without and with the voxel
edges, the tool measures:

* ``build_s``: the time of ``voxel_surface_view`` (the boundary surface is ready before);
* ``first_render_s``: the time from an empty off-screen plotter to the finished first frame:
  adding the meshes, creating the OpenGL context, copying the meshes to OpenGL, drawing
  (creating the plotter object itself is not included);
* ``frame_s``: the time of one frame while the camera turns around the solid, the median of
  ``--frames`` frames after the first one;
* the peak memory of the process, read at four points: after the imports
  (``baseline_peak_bytes``), after the boundary surface (``surface_peak_bytes``), after the
  meshes (``build_peak_bytes``) and after the last frame (``peak_bytes``). A peak never goes
  down, so a step that stays below the peak of an earlier one does not show.

Every time ends after ``vtkRenderWindow.WaitForCompletion``, so a graphics card cannot return
before the frame is finished. After the measurements the tool looks at the last frame: one
that shows only the background is an error, not a fast result.

The solid is generated: a cube of voxels cut into fins (:func:`finned_block`). It has many
faces in a small grid, so the grid itself needs little memory. ``--faces`` is a target: the
tool takes the smallest block with at least that many faces and reports the real number.

Every run of every size is a fresh child process, one after another. The table shows the
median time and the largest peak of ``--repeat`` runs. The OpenGL renderer that drew the
frames is part of the output. A software renderer (``llvmpipe``) draws on the processor: its
times are not the speed of a graphics card.

Before each child process the tool compares the free memory with an estimate for that size
(``PROCESS_BYTES`` plus ``--bytes-per-face`` for each face). A size that would not fit is
skipped with a message on stderr. Where the free memory cannot be read, the size runs. The
memory of a graphics card is not checked.

A size whose child process fails or times out (``--timeout-s``) does not end the run: the tool
prints one line ``[<faces> faces, <edges>] failed: <reason>`` on stderr and goes on. The table
holds the measured sizes only. ``--out`` holds every size, a failed one with ``error`` and a
skipped one with ``skipped`` (the reason) in place of the medians, and the runs that finished
before in ``finished_runs``.

Exit code 0 when nothing failed (a skipped size is not a failure), 1 when at least one size
failed (the table and ``--out`` are still written), 2 for bad arguments. The directory of
``--out`` is checked before the first run.

The large sizes are a measurement of the machine they run on, not part of CI.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import platform
import re
import statistics
import subprocess
import sys
import time
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

DEFAULT_FACES = (100_000, 1_000_000, 10_000_000)

FIN_VOXELS = 4
"""Thickness of a fin, of the gap after it and of the base plate, in voxels. A benchmark
setting, not a casting dimension."""

MIN_EDGE_VOXELS = FIN_VOXELS + 1
"""Smallest block: one fin, one voxel high, on the base plate."""

SPACING_M = 0.001
"""Voxel spacing of the block. A benchmark setting: the camera fits the block to the window."""

WINDOW_PX = (1280, 960)
"""Size of the off-screen window."""

TURN_DEG = 7.0
"""Turn of the camera from one frame to the next, in degrees."""

PROCESS_BYTES = 800 * 1024**2
"""Fixed part of the memory estimate of the check before a run. With
:data:`DEFAULT_BYTES_PER_FACE` it lies above every peak in
``docs/measurements/voxel-surface-view.md``. A benchmark setting, not a limit of the app."""

DEFAULT_BYTES_PER_FACE = 750
"""Part of the memory estimate that grows with the surface (see :data:`PROCESS_BYTES`)."""

EDGE_CHOICES = {"without": (False,), "with": (True,), "both": (False, True)}

TIMES = ("build_s", "first_render_s", "frame_s")
PEAKS = ("baseline_peak_bytes", "surface_peak_bytes", "build_peak_bytes", "peak_bytes")

_TERMINAL_COLOR = re.compile(r"\x1b\[[0-9;]*m")

_TOOLS_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# The generated solid
# ---------------------------------------------------------------------------


def finned_block_faces(edge_voxels: int) -> int:
    """Number of exposed voxel faces of :func:`finned_block`, without building it."""
    _check_edge(edge_voxels)
    n, t = edge_voxels, FIN_VOXELS
    periods, rest = divmod(n, 2 * t)
    fins = periods + (rest > 0)
    fin_columns = periods * t + min(rest, t)
    # The block is one x-z section pulled along y: two ends and the walls between them.
    section_area = n * t + fin_columns * (n - t)
    section_perimeter = 2 * n + 2 * t + 2 * fins * (n - t)
    return 2 * section_area + n * section_perimeter


def finned_block(edge_voxels: int) -> NDArray[np.bool_]:
    """Voxel mask of a cube of ``edge_voxels`` cut into fins that stand on a base plate."""
    import numpy as np

    _check_edge(edge_voxels)
    mask = np.zeros((edge_voxels,) * 3, dtype=np.bool_)
    mask[np.arange(edge_voxels) // FIN_VOXELS % 2 == 0] = True
    mask[:, :, :FIN_VOXELS] = True
    return mask


def _check_edge(edge_voxels: int) -> None:
    if edge_voxels < MIN_EDGE_VOXELS:
        raise ValueError(f"the block needs an edge of {MIN_EDGE_VOXELS} voxels, got {edge_voxels}")


def edge_for_faces(faces: int) -> int:
    """Edge in voxels of the smallest block with at least ``faces`` faces."""
    if finned_block_faces(MIN_EDGE_VOXELS) >= faces:
        return MIN_EDGE_VOXELS
    low, high = MIN_EDGE_VOXELS, 2 * MIN_EDGE_VOXELS
    while finned_block_faces(high) < faces:
        low, high = high, 2 * high
    while high - low > 1:  # ``low`` has too few faces, ``high`` has enough
        middle = (low + high) // 2
        if finned_block_faces(middle) < faces:
            low = middle
        else:
            high = middle
    return high


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


def _bench_hot_spots() -> ModuleType:
    """``tools/bench_hot_spots.py``: its memory readings work on Linux and Windows."""
    name = "bench_hot_spots"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, _TOOLS_DIR / f"{name}.py")
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load tools/{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _peak_bytes() -> int | None:
    """Peak resident memory of this process, or ``None`` when it cannot be read."""
    try:
        return int(_bench_hot_spots().own_memory()[1])
    except (OSError, ValueError, KeyError):
        return None


def _free_bytes() -> int | None:
    """Free physical memory of the machine, or ``None`` when it cannot be read."""
    try:
        return int(_bench_hot_spots().free_physical_bytes())
    except (OSError, ValueError):
        return None


def skip_reason(faces: int, bytes_per_face: float, free_bytes: int | None) -> str | None:
    """Why a surface of ``faces`` faces does not fit in the free memory, or ``None``."""
    needed = PROCESS_BYTES + bytes_per_face * faces
    if free_bytes is None or needed <= free_bytes:
        return None
    return (
        f"needs about {needed / 1024**3:.1f} GiB of memory, {free_bytes / 1024**3:.1f} GiB is free"
    )


# ---------------------------------------------------------------------------
# One run (in a child process)
# ---------------------------------------------------------------------------


def _worker(edge_voxels: int, with_edges: bool, frames: int) -> dict[str, Any]:
    """Build and draw one surface in this (child) process and return the measurements."""
    import numpy as np
    import pyvista as pv

    from mrfoundry.app.demo_model import DEMO_COLOR
    from mrfoundry.app.voxel_surface_view import voxel_surface_view
    from mrfoundry.mesh.boundary_surface import voxel_boundary_surface

    result: dict[str, Any] = {"baseline_peak_bytes": _peak_bytes()}
    surface = voxel_boundary_surface(finned_block(edge_voxels), 0.0, SPACING_M)
    result["surface_peak_bytes"] = _peak_bytes()

    start = time.perf_counter()
    view = voxel_surface_view(surface, with_edges=with_edges)
    result["build_s"] = time.perf_counter() - start
    result["build_peak_bytes"] = _peak_bytes()
    result["faces"] = view.face_count
    result["edge_lines"] = 0 if view.edges is None else view.edges.n_lines

    plotter = pv.Plotter(off_screen=True, window_size=list(WINDOW_PX))
    try:
        window = plotter.render_window
        if window is None:
            raise RuntimeError("the plotter has no render window")

        def draw() -> None:
            window.Render()
            window.WaitForCompletion()

        start = time.perf_counter()
        plotter.add_mesh(view.surface, color=DEMO_COLOR)
        if view.edges is not None:
            plotter.add_mesh(view.edges, color="black")
        plotter.camera_position = "iso"
        draw()
        result["first_render_s"] = time.perf_counter() - start

        times = []
        for _ in range(frames):
            start = time.perf_counter()
            plotter.camera.Azimuth(TURN_DEG)
            plotter.reset_camera_clipping_range()
            draw()
            times.append(time.perf_counter() - start)
        result["frame_s"] = statistics.median(times)
        result["frames_s"] = times
        result["peak_bytes"] = _peak_bytes()

        result["renderer"] = _opengl_renderer(window.ReportCapabilities())
        image = pv.wrap(_window_image(window)).point_data.active_scalars
        if image is None or (np.asarray(image) == np.asarray(image)[0]).all():
            raise RuntimeError("the rendered frame is empty: no working OpenGL?")
    finally:
        plotter.close()
    return result


def _window_image(window: Any) -> Any:
    """The current frame of the render window as VTK image data."""
    from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

    reader = vtkWindowToImageFilter()
    reader.SetInput(window)
    reader.ShouldRerenderOff()
    reader.Update()
    return reader.GetOutput()


def _opengl_renderer(capabilities: str) -> str:
    """The OpenGL renderer named in the text of ``vtkRenderWindow.ReportCapabilities``."""
    for line in capabilities.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "OpenGL renderer string":
            return value.strip()
    return "unknown"


# ---------------------------------------------------------------------------
# The runs and the report
# ---------------------------------------------------------------------------


def _spawn(edge_voxels: int, with_edges: bool, frames: int, timeout_s: float) -> dict[str, Any]:
    """Measure one surface in a child process.

    Raises:
        RuntimeError: The child timed out, failed or was killed; the message is one line.
    """
    command = [sys.executable, str(Path(__file__).resolve()), "--worker", str(edge_voxels)]
    command += ["--edges", "with" if with_edges else "without", "--frames", str(frames)]
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as process:
        try:
            out, err = process.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _stop(process)
            raise RuntimeError(f"timed out after {timeout_s:g} s") from None
        except BaseException:  # Ctrl+C included: leave no child behind
            _stop(process)
            raise
    lines = [line for line in out.splitlines() if line.startswith("{")]
    if process.returncode != 0 or not lines:
        raise RuntimeError(_failure_reason(process.returncode, err))
    measured: dict[str, Any] = json.loads(lines[-1])
    return measured


def _stop(process: subprocess.Popen[str]) -> None:
    """Kill the child, on Windows with its own children (the venv launcher starts Python)."""
    try:
        if sys.platform == "win32":
            _bench_hot_spots().stop_tree(process)
    finally:
        process.kill()


def _failure_reason(returncode: int, stderr: str) -> str:
    """One line on why the child failed: how it ended and the last line it wrote.

    VTK warnings are left out. On Linux without a display it always writes one about the X
    server, which would hide the reason of a crash.
    """
    ended = f"was killed by signal {-returncode}" if returncode < 0 else f"ended with {returncode}"
    lines = [_TERMINAL_COLOR.sub("", line).strip() for line in stderr.splitlines()]
    errors = [line for line in lines if line and "WARN|" not in line]
    return f"child process {ended}: {errors[-1] if errors else 'no message'}"


def merge_runs(runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The runs of one size as one record: median times, largest peaks, and the runs."""
    merged: dict[str, Any] = {"renderer": runs[0]["renderer"]}
    for name in TIMES:
        merged[name] = statistics.median(run[name] for run in runs)
    for name in PEAKS:
        measured = [run[name] for run in runs if run[name] is not None]
        merged[name] = max(measured) if measured else None
    merged["runs"] = list(runs)
    return merged


def _mib(value: int | None) -> str:
    return "n/a" if value is None else f"{value / 1024**2:.0f}"


def format_table(records: Sequence[dict[str, Any]]) -> str:
    """Markdown table of the measured sizes."""
    lines = [
        "| faces | edges | build s | first render s | frame s "
        "| peak MiB: imports | surface | meshes | render |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in records:
        cells = [str(r["faces"]), r["edges"], *(f"{r[name]:.3f}" for name in TIMES)]
        cells += [_mib(r[name]) for name in PEAKS]
        lines.append(f"| {' | '.join(cells)} |")
    return "\n".join(lines)


def _machine() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        **{name: version(name) for name in ("numpy", "pyvista", "vtk")},
    }


def _measure(args: argparse.Namespace, edge_voxels: int, with_edges: bool) -> dict[str, Any]:
    """Run one size ``--repeat`` times; the record says when it was skipped or failed."""
    record: dict[str, Any] = {
        "faces": finned_block_faces(edge_voxels),
        "edges": "with" if with_edges else "without",
        "edge_voxels": edge_voxels,
    }
    name = f"[{record['faces']} faces, {record['edges']} edges]"
    runs: list[dict[str, Any]] = []
    for _ in range(args.repeat):
        reason = skip_reason(record["faces"], args.bytes_per_face, _free_bytes())
        if reason is not None:
            print(f"{name} skipped: {reason}", file=sys.stderr)
            return record | {"skipped": reason, "finished_runs": runs}
        try:
            runs.append(_spawn(edge_voxels, with_edges, args.frames, args.timeout_s))
        except Exception as exc:  # whatever went wrong, the other sizes are kept
            print(f"{name} failed: {exc}", file=sys.stderr)
            return record | {"error": str(exc), "finished_runs": runs}
    print(f"{name} measured", file=sys.stderr)
    return record | merge_runs(runs)


def _positive_int(text: str) -> int:
    """Argparse type: an integer of at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be an integer, got {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return value


def _positive(text: str) -> float:
    """Argparse type: a positive finite number."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a number, got {text!r}") from None
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument(
        "--faces",
        type=_positive_int,
        nargs="+",
        default=list(DEFAULT_FACES),
        help="voxel faces of each surface (the generated solid has at least that many)",
    )
    parser.add_argument(
        "--edges", choices=EDGE_CHOICES, default="both", help="draw the voxel edges or not"
    )
    parser.add_argument(
        "--frames", type=_positive_int, default=5, help="frames per run while the camera turns"
    )
    parser.add_argument(
        "--repeat", type=_positive_int, default=3, help="runs per size (median time)"
    )
    parser.add_argument("--timeout-s", type=_positive, default=600.0, help="limit of one run")
    parser.add_argument(
        "--bytes-per-face",
        type=_positive,
        default=float(DEFAULT_BYTES_PER_FACE),
        help="memory per face assumed when checking whether a size fits",
    )
    parser.add_argument("--out", type=Path, help="write the raw results as JSON")
    parser.add_argument("--worker", type=_positive_int, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.worker is not None:
        print(json.dumps(_worker(args.worker, args.edges == "with", args.frames)))
        return 0
    if args.out is not None:
        # Checked before any run, so a long benchmark is not lost to a bad path at the end.
        if not args.out.parent.is_dir():
            parser.error(f"--out: directory {str(args.out.parent)!r} does not exist")
        if args.out.is_dir():
            parser.error(f"--out: {str(args.out)!r} is a directory, not a file")

    records = [
        _measure(args, edge_for_faces(faces), with_edges)
        for faces in args.faces
        for with_edges in EDGE_CHOICES[args.edges]
    ]
    measured = [r for r in records if "runs" in r]
    print(format_table(measured))
    for renderer in dict.fromkeys(r["renderer"] for r in measured):
        print(f"\nOpenGL renderer: {renderer}")
    if args.out is not None:
        text = json.dumps({"machine": _machine(), "sizes": records}, indent=2)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 1 if any("error" in r for r in records) else 0


if __name__ == "__main__":
    sys.exit(main())
