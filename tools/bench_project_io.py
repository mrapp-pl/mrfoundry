"""Benchmark of saving, loading and reporting a ``.mrcast`` project that holds a large field.

Usage::

    uv run python tools/bench_project_io.py [--edge-voxels 32 64 128] [--solid sphere]
        [--repeat 3] [--out results.json]
    uv run python tools/bench_project_io.py --limit-demo [--out demo.json]
    uv run python tools/bench_project_io.py --blob-mib 64 256 [--out blobs.json]

For every requested size the tool builds a project through the public API and CLI (an
STL of a T0 solid, ``mrf import``, ``mrf analyze`` with a fixed voxel size, so the
distance field is written by the existing workflow code, nothing here writes a results
file by hand) and then measures, each in a fresh child process:

* ``analyze``: ``mrf analyze`` (grid, distance transform, results file, project save);
* ``save``: ``mrfoundry.project.save_project`` of the loaded project to a new file;
* ``load``: ``mrfoundry.project.load_project``;
* ``field``: ``mrfoundry.workflow.load_distance_field`` of the loaded project (what the
  desktop app does to show a stored field);
* ``report``: ``mrf report``;
* ``info``: ``mrf info``.

For each it reports wall time (median of ``--repeat`` runs) and the peak memory of the
whole child process, read from the operating system: ``VmHWM`` of ``/proc/self/status`` on
Linux, the peak working set on Windows and the maximum resident set size elsewhere (see
``bench_edt.native_peak_memory``). Linux does not use ``getrusage`` because a child's
``ru_maxrss`` after fork and exec starts at the resident size of the parent at spawn time,
so a light phase would report the peak of the parent (which imports the model itself);
``VmHWM`` belongs to the child's own address space. When ``VmHWM`` cannot be read the peak
is ``null`` ("n/a" in the table), never the inherited value. The peak includes the
interpreter and the imported libraries; the baseline after the imports
(``baseline_peak_bytes``) is the child's own peak at that point, measured the same way.
The ``save`` row reports the peak after the project was loaded and the peak after it was
saved, because the child has to load the project first.

Sizes: ``--edge-voxels`` is the number of voxels along the edge of the cubic bounding box
of the solid (the grid has two extra padding layers per axis). The solid has a fixed
bounding box of 200 mm, so the voxel size is ``200 / edge`` mm.

The tool also prints the arithmetic of the size of the field at a casting size
(``--estimate-bbox-mm``, default 1000 x 800 x 600 mm) and the finest voxel size for which
the raw float32 field alone reaches the uncompressed-size limit of ``save_project``
(``DEFAULT_MAX_UNCOMPRESSED_BYTES``), which is an upper bound for the results file because
deflate does not make the data much larger.

``--limit-demo`` shows what the CLI prints when the limit is reached: it lowers the default
limit of ``save_project`` inside one child process only (nothing in the package changes)
and runs ``mrf analyze`` on a small project.

``--blob-mib`` saves and loads projects that hold an incompressible results blob of the given
sizes. ``--out`` writes the raw JSON of whichever mode ran.

Sizes and counts are checked before any run: ``--edge-voxels``, ``--repeat`` and
``--blob-mib`` must be at least 1, the ``--estimate-*`` values and ``--timeout-s`` positive
and finite, and the directory of ``--out`` must exist while ``--out`` itself is not a
directory. The estimates of the ``--edge-voxels`` mode are computed before the first size runs
too: a bounding box or a voxel size for which they cannot be computed is a usage error.

A size of ``--edge-voxels`` whose child process times out (``--timeout-s``) or fails does not
end the run: the tool prints one line ``[<edge>] failed: <reason>`` on stderr and goes on with
the next size. The tables hold the measured sizes only. ``--out`` holds every size that ran, in
the order they ran; a failed one has only ``edge_voxels``, ``voxel_mm`` and ``error`` (the
reason).

``--blob-mib`` does the same: a failed size prints ``[<size> MiB] failed: <reason>`` on stderr,
the next sizes still run, and its record in ``--out`` has only ``blob_mib`` and ``error``. A
``--limit-demo`` that times out or fails prints ``limit demo failed: <reason>`` on stderr and
does not write ``--out``.

Exit code 0 when nothing failed, 1 when at least one size of ``--edge-voxels`` or
``--blob-mib`` failed (the tables and ``--out`` are still written) or when the limit demo
failed, 2 for bad arguments.

The large sizes are a measurement of the machine they run on, not part of CI. Keep the peak
below the free memory of the machine: check it before each large size.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import math
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

PHASES = ("analyze", "save", "load", "field", "report", "info")
"""The measured phases, in the order they run."""

SOLIDS = ("sphere", "cube")
BOX_MM = 200.0
"""Edge of the bounding box of the benchmark solid. A benchmark setting, not a constant."""

PADDING_VOXELS = 1
"""Padding layers per side of the grid (as in ``tools/bench_edt.py``)."""

DEFAULT_BBOX_MM = (1000.0, 800.0, 600.0)
"""The casting size quoted in PLAN.md (section on the target casting)."""

FLOAT32_BYTES = 4
"""Size of one stored distance value (the results file stores ``float32``)."""

LIMIT_DEMO_BYTES = 64 * 1024
"""Limit used by ``--limit-demo`` (64 KiB, below the STL of the demo solid); demo child only."""

_TOOLS_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------


def grid_voxels(bbox_mm: Sequence[float], voxel_mm: float) -> int:
    """Number of voxels of a grid over ``bbox_mm`` at ``voxel_mm``, with padding layers."""
    if not (math.isfinite(voxel_mm) and voxel_mm > 0.0):
        raise ValueError(f"voxel size must be positive and finite, got {voxel_mm!r}")
    if len(bbox_mm) != 3 or any(not (math.isfinite(e) and e > 0.0) for e in bbox_mm):
        raise ValueError(f"bounding box must be three positive lengths, got {list(bbox_mm)!r}")
    count = 1
    for edge in bbox_mm:
        count *= max(math.ceil(edge / voxel_mm), 1) + 2 * PADDING_VOXELS
    return count


def finest_voxel_mm_under_limit(
    bbox_mm: Sequence[float], limit_bytes: int, bytes_per_voxel: float = FLOAT32_BYTES
) -> float:
    """Smallest voxel size (mm) whose raw field of ``bbox_mm`` still fits ``limit_bytes``.

    Bisection on :func:`grid_voxels` times ``bytes_per_voxel``. The lower bound starts at
    1e-3 mm and moves down by factors of ten until the field there no longer fits, so a
    small box never gets the starting bound back as its answer.
    """
    if limit_bytes <= 0 or bytes_per_voxel <= 0.0:
        raise ValueError("limit and bytes per voxel must be positive")

    def fits(voxel_mm: float) -> bool:
        return grid_voxels(bbox_mm, voxel_mm) * bytes_per_voxel <= limit_bytes

    low, high = 1e-3, max(bbox_mm)  # ``high`` is a single voxel
    if not fits(high):
        raise ValueError("even a single voxel layer does not fit the limit")
    try:
        while fits(low):  # ``low`` must be too fine, or the bisection only finds ``low``
            high = min(high, low)
            low /= 10.0
            if low == 0.0:
                raise OverflowError
    except OverflowError:
        # Either the ``raise`` above (``low`` reached zero) or ``grid_voxels``: ``math.ceil`` of
        # an infinite quotient, when ``edge / low`` is too large for a float.
        raise ValueError("no voxel size is fine enough to exceed the limit") from None
    for _ in range(100):
        middle = math.sqrt(low) * math.sqrt(high)  # ``low * high`` can underflow
        if fits(middle):
            high = middle
        else:
            low = middle
    return high


def bytes_per_voxel(total_bytes: int, voxels: int) -> float:
    """``total_bytes`` per voxel."""
    if voxels <= 0:
        raise ValueError("voxel count must be positive")
    return total_bytes / voxels


def extrapolate_linear(small: tuple[int, float], large: tuple[int, float], voxels: int) -> float:
    """Value at ``voxels`` on the line through two measured ``(voxels, value)`` points.

    An extrapolation, not a measurement: use it only to say what a bigger field would need.
    """
    (v1, y1), (v2, y2) = small, large
    if v1 == v2:
        raise ValueError("the two measured sizes must differ")
    return y1 + (y2 - y1) * (voxels - v1) / (v2 - v1)


# ---------------------------------------------------------------------------
# Child processes
# ---------------------------------------------------------------------------


def _load_bench_edt() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_edt", _TOOLS_DIR / "bench_edt.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load tools/bench_edt.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


PROC_STATUS = Path("/proc/self/status")
"""Status file of the running process on Linux (holds ``VmHWM``)."""


def linux_peak_rss_bytes(status_path: Path = PROC_STATUS) -> int | None:
    """Peak resident set size (``VmHWM``) of the process in bytes, from a Linux status file.

    Unlike ``getrusage(RUSAGE_SELF).ru_maxrss``, ``VmHWM`` belongs to the address space the
    process got at ``exec``, so a child does not inherit the peak of its parent.

    Args:
        status_path: The ``/proc/<pid>/status`` file to read; this process by default.

    Returns:
        The peak in bytes, or ``None`` when the file cannot be read or has no ``VmHWM``
        line in kB.
    """
    try:
        text = status_path.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmHWM:"):
            fields = line.split()
            if len(fields) == 3 and fields[2] == "kB" and fields[1].isdigit():
                return int(fields[1]) * 1024
            return None
    return None


def _peak_bytes() -> int | None:
    """Peak memory of this process in bytes, or ``None`` when it cannot be measured.

    On Linux it is ``VmHWM`` (see ``linux_peak_rss_bytes``) and there is no fallback to
    ``ru_maxrss``, which would carry the peak of the parent. Elsewhere it is
    ``bench_edt.native_peak_memory``.
    """
    if sys.platform.startswith("linux"):
        return linux_peak_rss_bytes()
    peak, _source = _load_bench_edt().native_peak_memory()
    return int(peak) if peak is not None else None


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    from mrfoundry.app.cli import main

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def _worker(phase: str, project: Path, scratch: Path, spacing_mm: float | None) -> dict[str, Any]:
    """Run one phase in this (child) process and return its measurements."""
    from mrfoundry.project import load_project, save_project
    from mrfoundry.workflow import load_distance_field

    baseline = _peak_bytes()
    result: dict[str, Any] = {"phase": phase, "baseline_peak_bytes": baseline}
    start = time.perf_counter()
    if phase == "analyze":
        code, _out, err = _run_cli(["analyze", str(project), "--spacing-mm", str(spacing_mm)])
        result["exit_code"] = code
        result["stderr"] = err.strip()[-300:]
    elif phase == "load":
        load_project(project)
    elif phase == "field":
        loaded = load_project(project)
        result["load_s"] = time.perf_counter() - start
        record = next(a for a in loaded.project.analyses if a.results_file is not None)
        start = time.perf_counter()
        load_distance_field(loaded, record)
    elif phase == "save":
        loaded = load_project(project)
        result["load_s"] = time.perf_counter() - start
        result["peak_after_load_bytes"] = _peak_bytes()
        target = scratch / "saved.mrcast"
        start = time.perf_counter()
        save_project(loaded.project, target, loaded.files, provenance=loaded.provenance)
        result["saved_bytes"] = target.stat().st_size
    elif phase == "report":
        code, _out, err = _run_cli(
            ["report", str(project), "-o", str(scratch / "r.html"), "--force"]
        )
        result["exit_code"] = code
        result["stderr"] = err.strip()[-300:]
        if code == 0:  # a failed report may leave no file
            result["html_bytes"] = (scratch / "r.html").stat().st_size
    elif phase == "info":
        code, _out, err = _run_cli(["info", str(project)])
        result["exit_code"] = code
        result["stderr"] = err.strip()[-300:]
    else:
        raise ValueError(f"unknown phase {phase!r}")
    result["seconds"] = time.perf_counter() - start
    result["peak_bytes"] = _peak_bytes()
    return result


def _limit_demo(scratch: Path, edge_voxels: int, solid: str) -> dict[str, Any]:
    """Run ``mrf analyze`` with the save limit lowered in this process only."""
    import mrfoundry.project.archive as archive

    project = _build_project(scratch, edge_voxels, solid)
    saved = dict(archive.save_project.__kwdefaults__ or {})
    archive.save_project.__kwdefaults__ = {**saved, "max_uncompressed_bytes": LIMIT_DEMO_BYTES}
    try:
        spacing_mm = BOX_MM / edge_voxels
        code, out, err = _run_cli(["analyze", str(project), "--spacing-mm", str(spacing_mm)])
    finally:
        archive.save_project.__kwdefaults__ = saved
    from mrfoundry.project import load_project

    loaded = load_project(project)
    return {
        "limit_bytes": LIMIT_DEMO_BYTES,
        "exit_code": code,
        "stdout": out.strip(),
        "stderr": err.strip(),
        "analyses_in_project_after": len(loaded.project.analyses),
    }


def _blob_worker(scratch: Path, blob_mib: int) -> dict[str, Any]:
    """Save and load a project that holds an incompressible results blob of ``blob_mib`` MiB.

    The worst case for the size limit: random bytes do not compress, so the stored size
    equals the content size. The blob stands in for a ``.npz`` field of that size.
    """
    import os

    from mrfoundry.project import load_project, save_project

    project = _build_project(scratch, 8, "cube")
    loaded = load_project(project)
    files = {**loaded.files, "results/blob.npz": os.urandom(blob_mib * 1024**2)}
    baseline = _peak_bytes()
    target = scratch / "blob.mrcast"
    start = time.perf_counter()
    save_project(loaded.project, target, files, provenance=loaded.provenance)
    save_s = time.perf_counter() - start
    save_peak = _peak_bytes()
    del files
    start = time.perf_counter()
    again = load_project(target)
    load_s = time.perf_counter() - start
    return {
        "blob_mib": blob_mib,
        "mrcast_bytes": target.stat().st_size,
        "baseline_peak_bytes": baseline,
        "save_s": save_s,
        "save_peak_bytes": save_peak,
        "load_s": load_s,
        "load_peak_bytes": _peak_bytes(),
        "blob_read_bytes": len(again.files["results/blob.npz"]),
    }


def _build_project(directory: Path, edge_voxels: int, solid: str) -> Path:
    """Write the STL of ``solid`` and import it into ``directory/model.mrcast``."""
    from mrfoundry.geometry import t0

    half_m = BOX_MM / 2000.0
    t0_solid = t0.sphere(half_m) if solid == "sphere" else t0.cube(2 * half_m)
    mesh = t0_solid.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * 1000.0  # STL carries no unit and the CLI assumes mm
    stl = directory / f"{solid}.stl"
    mesh.export(stl, file_type="stl")
    project = directory / "model.mrcast"
    code, _out, err = _run_cli(["import", str(stl), "-o", str(project), "--force"])
    if code != 0:
        raise RuntimeError(f"mrf import failed: {err}")
    return project


def _spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_s,
    )
    lines = [line for line in completed.stdout.splitlines() if line.startswith("{")]
    if completed.returncode != 0 or not lines:
        raise RuntimeError(
            f"child {args} failed ({completed.returncode}): {completed.stderr[-800:]}"
        )
    parsed: dict[str, Any] = json.loads(lines[-1])
    return parsed


# ---------------------------------------------------------------------------
# Benchmark and report
# ---------------------------------------------------------------------------


@dataclass
class SizeResult:
    """Measurements for one field size."""

    edge_voxels: int
    voxel_mm: float
    shape: list[int] | None
    voxels: int
    npz_bytes: int
    mrcast_bytes: int
    phases: dict[str, dict[str, Any]]


@dataclass
class SizeFailure:
    """A field size that could not be measured, with a one-line reason."""

    edge_voxels: int
    voxel_mm: float
    error: str


def _one_line(exc: Exception) -> str:
    """The message of ``exc`` on one line: the first and the last line of a longer one.

    The type is named too, except for ``RuntimeError``, which this tool raises itself with a
    message that is clear on its own.
    """
    lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
    if not lines:
        return type(exc).__name__
    text = lines[0] if len(lines) == 1 else f"{lines[0]} ... {lines[-1]}"
    return text if type(exc) is RuntimeError else f"{type(exc).__name__}: {text}"


def _results_file_bytes(project: Path) -> tuple[int, int]:
    """Sizes of the stored results ``.npz`` and of the whole ``.mrcast`` file."""
    with zipfile.ZipFile(project) as archive:
        npz = sum(i.file_size for i in archive.infolist() if i.filename.startswith("results/"))
    return npz, project.stat().st_size


def _median(values: Sequence[float]) -> float:
    return statistics.median(values)


def _spawn_named(name: str, args: list[str], timeout_s: float) -> dict[str, Any]:
    """Run a child process; a timeout is a ``RuntimeError`` that starts with ``name``."""
    try:
        return _spawn(args, timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{name} timed out after {timeout_s:g} s") from exc


def _spawn_phase(phase: str, base: Sequence[str], timeout_s: float) -> dict[str, Any]:
    """Run one phase in a child process; a timeout names the phase."""
    return _spawn_named(phase, ["--worker", phase, *base], timeout_s)


def bench_size(
    edge_voxels: int,
    solid: str,
    repeat: int,
    timeout_s: float,
    free_memory_gb: Callable[[], float | None],
) -> SizeResult:
    """Build the project for one size and measure every phase (one child per run)."""
    spacing_mm = BOX_MM / edge_voxels
    with tempfile.TemporaryDirectory(prefix="mrf_bench_io_") as tmp:
        directory = Path(tmp)
        free = free_memory_gb()
        print(
            f"[{edge_voxels}] free memory before: {free if free is None else round(free, 2)} GB",
            file=sys.stderr,
        )
        _build_project(directory, edge_voxels, solid)
        project = directory / "model.mrcast"
        base = [
            "--worker-project",
            str(project),
            "--worker-scratch",
            str(directory),
            "--worker-spacing-mm",
            repr(spacing_mm),
        ]
        phases: dict[str, dict[str, Any]] = {}
        # The first analyze stores the field; later repeats would add more fields, so only
        # the first run is measured, on a copy of the freshly imported project.
        phases["analyze"] = _spawn_phase("analyze", base, timeout_s)
        if phases["analyze"]["exit_code"] != 0:
            raise RuntimeError(f"mrf analyze failed: {phases['analyze']['stderr']}")
        for phase in PHASES[1:]:
            runs = [_spawn_phase(phase, base, timeout_s) for _ in range(repeat)]
            merged = dict(runs[-1])
            merged["seconds"] = _median([r["seconds"] for r in runs])
            merged["peak_bytes"] = _max_or_none([r["peak_bytes"] for r in runs])
            phases[phase] = merged
            if merged.get("exit_code", 0) != 0:
                raise RuntimeError(f"{phase} failed: {merged['stderr']}")
        npz_bytes, mrcast_bytes = _results_file_bytes(project)
        shape = _field_shape(project)
    voxels = math.prod(shape) if shape else grid_voxels([BOX_MM] * 3, spacing_mm)
    return SizeResult(edge_voxels, spacing_mm, shape, voxels, npz_bytes, mrcast_bytes, phases)


def _max_or_none(values: Sequence[int | None]) -> int | None:
    """Largest measured value, or ``None`` when no run could measure it."""
    measured = [v for v in values if v is not None]
    return max(measured) if measured else None


def _field_shape(project: Path) -> list[int] | None:
    from mrfoundry.project import load_project

    for record in load_project(project).project.analyses:
        shape = record.grid.get("shape")
        if isinstance(shape, list):
            return [int(str(v)) for v in shape]
    return None


def _mib(value: float | int | None) -> str:
    return "n/a" if value is None else f"{value / 1024**2:.1f}"


def format_table(results: Sequence[SizeResult]) -> str:
    """Markdown tables of the sizes and of the time and peak memory of every phase."""
    lines = [
        "| edge voxels | voxel mm | grid shape | voxels | npz MiB | .mrcast MiB | npz B/voxel |",
        "|---:|---:|---|---:|---:|---:|---:|",
    ]
    for r in results:
        shape = "x".join(str(v) for v in r.shape) if r.shape else "n/a"
        lines.append(
            f"| {r.edge_voxels} | {r.voxel_mm:.3g} | {shape} | {r.voxels} | {_mib(r.npz_bytes)} "
            f"| {_mib(r.mrcast_bytes)} | {bytes_per_voxel(r.npz_bytes, r.voxels):.3f} |"
        )
    lines += [
        "",
        "| edge voxels | phase | seconds | peak MiB (process) | baseline MiB |",
        "|---:|---|---:|---:|---:|",
    ]
    for r in results:
        for phase in PHASES:
            p = r.phases[phase]
            lines.append(
                f"| {r.edge_voxels} | {phase} | {p['seconds']:.3f} | {_mib(p['peak_bytes'])} "
                f"| {_mib(p['baseline_peak_bytes'])} |"
            )
    return "\n".join(lines)


def format_estimates(bbox_mm: Sequence[float], voxel_mms: Sequence[float], limit_bytes: int) -> str:
    """Markdown table of the raw float32 field size at ``bbox_mm`` for each voxel size."""
    lines = [
        "| voxel mm | voxels | raw float32 GiB | share of limit |",
        "|---:|---:|---:|---:|",
    ]
    for voxel_mm in voxel_mms:
        count = grid_voxels(bbox_mm, voxel_mm)
        raw = count * FLOAT32_BYTES
        lines.append(
            f"| {voxel_mm:g} | {count:.4g} | {raw / 1024**3:.2f} | {raw / limit_bytes:.2f} |"
        )
    return "\n".join(lines)


def _estimates_text(bbox_mm: Sequence[float], voxel_mms: Sequence[float], limit_bytes: int) -> str:
    """The estimates printed after the measurements: the table and the finest voxel size.

    Raises:
        ValueError: One of them cannot be computed; the message starts with the options to change.
    """
    try:
        table = format_estimates(bbox_mm, voxel_mms, limit_bytes)
    except OverflowError:
        raise ValueError(
            f"--estimate-bbox-mm, --estimate-voxel-mm: the grid of {list(bbox_mm)} mm at the "
            f"voxel sizes {list(voxel_mms)} mm is too large to compute"
        ) from None
    try:
        finest = finest_voxel_mm_under_limit(bbox_mm, limit_bytes)
    except ValueError:
        raise ValueError(
            f"--estimate-bbox-mm: no finest voxel size can be found for {list(bbox_mm)} mm"
        ) from None
    return (
        f"{table}\n\nFinest voxel size whose raw float32 field fits {limit_bytes} "
        f"bytes at {bbox_mm} mm: {finest:.4g} mm"
    )


def _free_memory_gb() -> float | None:
    """Free memory on Windows; ``None`` elsewhere and when it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return float(completed.stdout.strip().replace(",", "."))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None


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


def _write_json(path: Path | None, data: Any) -> None:
    """Write ``data`` as indented JSON to ``path`` when ``--out`` was given."""
    if path is not None:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _run_blobs(blob_mibs: Sequence[int], timeout_s: float, out: Path | None) -> int:
    """Measure every blob size in a child process; a failed one does not end the run."""
    records: list[dict[str, Any]] = []  # every size that ran, for --out
    failed = False
    for mib in blob_mibs:
        try:
            record = _spawn_named("blob", ["--worker-blob", str(mib)], timeout_s)
        except Exception as exc:  # whatever went wrong, the other sizes are kept
            failed = True
            record = {"blob_mib": mib, "error": _one_line(exc)}
            print(f"[{mib} MiB] failed: {record['error']}", file=sys.stderr)
        else:
            print(json.dumps(record))
        records.append(record)
    _write_json(out, records)
    return 1 if failed else 0


def _run_limit_demo(solid: str, timeout_s: float, out: Path | None) -> int:
    """Run the limit demo in a child process and print what it returned."""
    try:
        with tempfile.TemporaryDirectory(prefix="mrf_bench_io_") as tmp:
            demo = _spawn_named(
                "child",
                ["--worker-limit-demo", tmp, "--edge-voxels", "16", "--solid", solid],
                timeout_s,
            )
    except Exception as exc:  # one line instead of a traceback
        print(f"limit demo failed: {_one_line(exc)}", file=sys.stderr)
        return 1
    print(json.dumps(demo, indent=2))
    _write_json(out, demo)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--edge-voxels", type=_positive_int, nargs="+", default=[16, 32, 64])
    parser.add_argument("--solid", choices=SOLIDS, default="sphere")
    parser.add_argument(
        "--repeat", type=_positive_int, default=3, help="runs per phase (median time)"
    )
    parser.add_argument("--timeout-s", type=_positive, default=3600.0)
    parser.add_argument("--out", type=Path, help="write the raw results of any mode as JSON")
    parser.add_argument(
        "--estimate-bbox-mm", type=_positive, nargs=3, default=list(DEFAULT_BBOX_MM)
    )
    parser.add_argument(
        "--estimate-voxel-mm", type=_positive, nargs="+", default=[2.0, 1.5, 1.0, 0.9]
    )
    parser.add_argument("--limit-demo", action="store_true")
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=0.0,
        help="skip a size when less memory than this is free (Windows only)",
    )
    parser.add_argument("--worker", choices=PHASES, help=argparse.SUPPRESS)
    parser.add_argument("--worker-project", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--worker-scratch", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--worker-spacing-mm", type=float, help=argparse.SUPPRESS)
    parser.add_argument(
        "--blob-mib", type=_positive_int, nargs="+", help="measure incompressible blobs"
    )
    parser.add_argument("--worker-blob", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--worker-limit-demo", type=Path, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.out is not None:
        # Checked before any run, so a long benchmark is not lost to a bad path at the end.
        if not args.out.parent.is_dir():
            parser.error(f"--out: directory {str(args.out.parent)!r} does not exist")
        if args.out.is_dir():
            parser.error(f"--out: {str(args.out)!r} is a directory, not a file")
    if args.worker is not None:
        measured = _worker(
            args.worker, args.worker_project, args.worker_scratch, args.worker_spacing_mm
        )
        print(json.dumps(measured))
        return 0
    if args.worker_blob is not None:
        with tempfile.TemporaryDirectory(prefix="mrf_bench_io_") as tmp:
            print(json.dumps(_blob_worker(Path(tmp), args.worker_blob)))
        return 0
    if args.blob_mib:
        return _run_blobs(args.blob_mib, args.timeout_s, args.out)
    if args.worker_limit_demo is not None:
        print(json.dumps(_limit_demo(args.worker_limit_demo, args.edge_voxels[0], args.solid)))
        return 0
    if args.limit_demo:
        return _run_limit_demo(args.solid, args.timeout_s, args.out)

    from mrfoundry.project import DEFAULT_MAX_UNCOMPRESSED_BYTES

    # Before any run, so measured sizes are not lost to a bad estimate option.
    try:
        estimates = _estimates_text(
            args.estimate_bbox_mm, args.estimate_voxel_mm, DEFAULT_MAX_UNCOMPRESSED_BYTES
        )
    except ValueError as exc:
        parser.error(str(exc))

    results: list[SizeResult] = []
    records: list[SizeResult | SizeFailure] = []  # every size that ran, for --out
    for edge in args.edge_voxels:
        free = _free_memory_gb()
        if free is not None and free < args.min_free_gb:
            print(f"skipping {edge}: only {free:.2f} GB free", file=sys.stderr)
            continue
        try:
            result = bench_size(edge, args.solid, args.repeat, args.timeout_s, _free_memory_gb)
        except Exception as exc:  # whatever went wrong, the other sizes are kept
            failure = SizeFailure(edge, BOX_MM / edge, _one_line(exc))
            records.append(failure)
            print(f"[{edge}] failed: {failure.error}", file=sys.stderr)
            continue
        results.append(result)
        records.append(result)
        print(format_table(results[-1:]), file=sys.stderr)
    print(format_table(results))
    print()
    print(estimates)
    _write_json(args.out, [r.__dict__ for r in records])
    return 1 if len(records) > len(results) else 0


if __name__ == "__main__":
    sys.exit(main())
