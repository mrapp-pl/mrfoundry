"""Benchmark a 3D 7-point stencil with NumPy on the CPU and on every detected OpenCL device.

Usage::

    uv run python tools/bench_opencl_stencil.py [--cells 1e6 1e7 1e8] [--repeat 5] [--warmup 1]
        [--backends numpy opencl] [--precisions fp32 fp64] [--json results.json]

A 7-point stencil (each cell and its six face neighbors) is the core loop of grid solvers. This
tool measures how fast each device runs one, so a device can be chosen on numbers rather than
on its data sheet. **The kernel is a benchmark, not a solver**: its weights are arbitrary and
its result is used only to check that the devices agree.

What runs:

* ``numpy``: the stencil as NumPy slice arithmetic on the CPU (into preallocated arrays, one
  thread, as NumPy runs element-wise operations).
* ``opencl``: one OpenCL kernel launch per step on each device that
  :func:`mrfoundry.app.hardware.detect_hardware` lists, through ``pyopencl``. A device is
  paired with the ``pyopencl`` device of the same name and vendor.

Every backend runs each grid of ``--cells`` (rounded to a cube, ``edge**3`` cells) in FP32
and, where the device has ``cl_khr_fp64`` (always for NumPy), in FP64. Before timing, each
OpenCL device and precision is checked against NumPy on a small grid (``--verify-edge``).

Reported per case:

* time per launch (minimum, median, maximum of ``--repeat`` launches after ``--warmup``
  untimed ones). On OpenCL this is the kernel time from the event profiling counters; on
  NumPy the wall-clock time of one step;
* effective bandwidth in GB/s (1 GB = 1e9 bytes) and cells per second, both from the median.
  The byte count is the compulsory traffic: one read and one write of every cell
  (``2 * cells * itemsize``). Neighbor reads that hit a cache are not counted again, so for
  the OpenCL kernel the figure is comparable with the device's memory bandwidth. NumPy makes
  several passes over the arrays per step and moves several times more bytes than counted:
  its figure is the useful rate of a NumPy step, well below the memory bandwidth;
* the longest launch as a fraction of the Windows GPU timeout (TDR, ``--tdr-s``): a kernel
  that runs longer than the timeout on a GPU that drives a display is reset by Windows;
* the largest cubic grid that fits: on OpenCL, the input and the output buffer each within
  the device's maximum allocation and together within its global memory; on NumPy, the
  three arrays of :func:`numpy_step` within the available memory.

A grid that does not fit is skipped with the reason; an OpenCL error in one case is recorded
and the run goes on. Without any OpenCL device (or without ``pyopencl``) the tool runs the
NumPy cases, says that no OpenCL device was found, and exits with 0.

Output: a short summary on stdout and, with ``--json PATH``, all results as JSON. Exit codes:
0 when the run finished, 1 when the JSON file could not be written (the summary is still
printed, so the results are not lost), 2 for bad arguments (including a ``--json`` folder that
does not exist).

Numbers in this file: AGENTS.md rule 2 covers numbers that results depend on, not benchmark
settings. The settings here (grid sizes, repetitions, weights, the verification grid, the
TDR reference) are not physical constants; each one has a comment saying why it is what it
is, and the ones that matter can be changed on the command line.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import statistics
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from mrfoundry.app.hardware import HardwareInfo, OpenCLDevice, detect_hardware

SCHEMA_VERSION = 1
"""Version of the JSON layout written by ``--json``."""

DEFAULT_CELLS = (1e6, 1e7, 1e8)
"""Default grid sizes: the 10^6 to 10^8 cells the measurement asks for, one per decade."""

DEFAULT_REPEAT = 5
"""Timed launches per case: enough for a median that ignores one outlier."""

DEFAULT_WARMUP = 1
"""Untimed launches per case: the first launch includes one-time costs (page faults, caches)."""

DEFAULT_TDR_S = 2.0
"""Windows' default GPU timeout (``TdrDelay``), in seconds.

Microsoft documents a default of 2 seconds for the ``TdrDelay`` registry value ("Timeout
Detection and Recovery (TDR)" and "TDR registry keys" in the Windows driver documentation,
learn.microsoft.com). Computers can change it, hence ``--tdr-s``. A reference for the report,
not a physical constant.
"""

DEFAULT_VERIFY_EDGE = 32
"""Edge of the grid on which each OpenCL device is checked against NumPy: small enough to be
instant, large enough to have an interior of 30**3 cells on every work-group layout."""

MIN_EDGE = 3
"""Smallest grid edge with an interior cell (one boundary layer on each side)."""

BYTES_PER_GB = 1e9
"""Bytes in one gigabyte (decimal, as memory bandwidth is quoted)."""

NS_PER_S = 1e9
"""Nanoseconds per second (OpenCL profiling counters are in nanoseconds)."""

MS_PER_S = 1e3
"""Milliseconds per second (the summary prints times per launch in ms)."""

CENTER_WEIGHT = 0.4
NEIGHBOR_WEIGHT = 0.1
"""Stencil weights. Arbitrary: they sum to 1 (0.4 + 6 * 0.1), so values stay bounded when the
stencil is applied repeatedly. They are not a physical model."""

RANDOM_SEED = 0
"""Seed of the input field, so every run sees the same input."""

PRECISIONS = ("fp32", "fp64")
DTYPES: dict[str, type[np.floating[Any]]] = {"fp32": np.float32, "fp64": np.float64}
OPENCL_TYPES = {"fp32": "float", "fp64": "double"}
FP64_EXTENSION = "cl_khr_fp64"

VERIFY_RTOL = {"fp32": 1e-5, "fp64": 1e-12}
"""Relative tolerance of the check against NumPy, scaled by the largest input value. A few
units in the last place of each type: the operations are the same, only their order and any
fused multiply-add on the device may differ."""

NUMPY_ARRAYS = 3
"""Grid-sized arrays of :func:`numpy_step`: input, output and one scratch array."""

OPENCL_BUFFERS = 2
"""Grid-sized buffers of the OpenCL case: input and output."""

BACKENDS = ("numpy", "opencl")

LOCAL_SIZE = (32, 4, 1)
"""Work-group size of the kernel launch, fastest-varying index first. 128 work-items, 32 of
them along the contiguous index so that a group reads whole cache lines. A common choice for
memory-bound kernels, not tuned per device. It is fixed so that the driver cannot fall back to
tiny work-groups when the grid edge has no suitable divisor (OpenCL 1.2 requires the global
size to be a multiple of the work-group size, so the launch is padded instead). A device whose
work-group limits are smaller gets the driver's choice."""

KERNEL_SOURCE = """
#ifdef USE_FP64
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#endif

__kernel void stencil7(__global const REAL *u, __global REAL *out,
                       const REAL center, const REAL neighbor, const uint n)
{
    /* The grid is n x n x n. Dimension 0 is the fastest-varying index k (C order), so
       neighboring work-items read neighboring addresses. The launch may be padded to a
       multiple of the work-group size: work-items outside the grid do nothing. */
    const size_t k = get_global_id(0);
    const size_t j = get_global_id(1);
    const size_t i = get_global_id(2);
    if (i >= n || j >= n || k >= n) {
        return;
    }
    const size_t c = (i * n + j) * n + k;
    if (i == 0 || j == 0 || k == 0 || i == n - 1 || j == n - 1 || k == n - 1) {
        out[c] = u[c];
        return;
    }
    const size_t sj = n;
    const size_t si = (size_t)n * n;
    out[c] = center * u[c]
        + neighbor * (u[c - si] + u[c + si] + u[c - sj] + u[c + sj] + u[c - 1] + u[c + 1]);
}
"""


# ---------------------------------------------------------------------------
# Grid sizes
# ---------------------------------------------------------------------------


def edge_for_cells(cells: float) -> int:
    """Edge of the cubic grid closest to ``cells`` cells (at least :data:`MIN_EDGE`)."""
    if not (math.isfinite(cells) and cells > 0):
        raise ValueError(f"cell count must be positive and finite, got {cells!r}")
    return max(round(math.cbrt(cells)), MIN_EDGE)


def launch_sizes(
    edge: int, max_work_group_size: int, max_work_item_sizes: Sequence[int]
) -> tuple[tuple[int, int, int], tuple[int, int, int] | None]:
    """Global and local size of a kernel launch over an ``edge``-cubed grid.

    The global size is padded up to a multiple of :data:`LOCAL_SIZE`. When the device cannot
    run work-groups of that size, the global size is the grid and the local size ``None``
    (the driver chooses).
    """
    fits = math.prod(LOCAL_SIZE) <= max_work_group_size and all(
        size <= limit for size, limit in zip(LOCAL_SIZE, max_work_item_sizes, strict=False)
    )
    if not fits:
        return (edge, edge, edge), None
    k, j, i = (-(-edge // size) * size for size in LOCAL_SIZE)
    return (k, j, i), LOCAL_SIZE


def largest_edge(
    itemsize_bytes: int,
    *,
    per_array_limit_bytes: int | None,
    total_limit_bytes: int | None,
    arrays: int,
) -> int | None:
    """Largest cubic edge whose ``arrays`` grids fit both limits; ``None`` without any limit.

    Args:
        itemsize_bytes: bytes per cell.
        per_array_limit_bytes: largest single array (``CL_DEVICE_MAX_MEM_ALLOC_SIZE``).
        total_limit_bytes: memory for all arrays together.
        arrays: grid-sized arrays the case allocates.
    """
    limits = []
    if per_array_limit_bytes is not None:
        limits.append(per_array_limit_bytes // itemsize_bytes)
    if total_limit_bytes is not None:
        limits.append(total_limit_bytes // (arrays * itemsize_bytes))
    if not limits:
        return None
    max_cells = min(limits)
    edge = round(math.cbrt(max_cells))
    # The floating-point cube root can be one off either way: step to the exact answer.
    while edge > 0 and edge**3 > max_cells:
        edge -= 1
    while (edge + 1) ** 3 <= max_cells:
        edge += 1
    return edge


# ---------------------------------------------------------------------------
# NumPy backend
# ---------------------------------------------------------------------------


def make_input(edge: int, dtype: type[np.floating[Any]]) -> np.ndarray:
    """The benchmark input: uniform random values in [0, 1), the same for every run."""
    rng = np.random.default_rng(RANDOM_SEED)
    return rng.random((edge, edge, edge), dtype=dtype)


def numpy_step(u: np.ndarray, out: np.ndarray, scratch: np.ndarray) -> None:
    """One stencil step from ``u`` into the interior of ``out``.

    The boundary layer of ``out`` is not written: callers copy it from ``u`` once (the stencil
    keeps boundary cells unchanged, as the OpenCL kernel does). ``scratch`` has the interior's
    shape. No temporaries of the grid's size are allocated.
    """
    c = (slice(1, -1),) * 3
    acc = scratch
    np.add(u[:-2, 1:-1, 1:-1], u[2:, 1:-1, 1:-1], out=acc)
    np.add(acc, u[1:-1, :-2, 1:-1], out=acc)
    np.add(acc, u[1:-1, 2:, 1:-1], out=acc)
    np.add(acc, u[1:-1, 1:-1, :-2], out=acc)
    np.add(acc, u[1:-1, 1:-1, 2:], out=acc)
    acc *= u.dtype.type(NEIGHBOR_WEIGHT)
    interior = out[c]
    np.multiply(u[c], u.dtype.type(CENTER_WEIGHT), out=interior)
    np.add(interior, acc, out=interior)


def numpy_stencil(u: np.ndarray) -> np.ndarray:
    """Return one stencil step of ``u`` (boundary cells copied); the reference result."""
    out = u.copy()
    scratch = np.empty(tuple(s - 2 for s in u.shape), dtype=u.dtype)
    numpy_step(u, out, scratch)
    return out


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass
class CaseResult:
    """One grid size in one precision on one backend."""

    precision: str
    edge: int
    cells: int
    bytes_per_launch: int
    """Compulsory traffic of one step: one read and one write of every cell."""

    launches: int = 0
    kernel_min_s: float | None = None
    kernel_median_s: float | None = None
    kernel_max_s: float | None = None
    bandwidth_gb_per_s: float | None = None
    cells_per_s: float | None = None
    tdr_fraction: float | None = None
    """Longest launch divided by the TDR timeout (OpenCL only; above 1 means a reset)."""

    exceeds_tdr: bool | None = None
    skipped: str | None = None
    error: str | None = None


@dataclass
class BackendResult:
    """All cases of one backend (NumPy, or one OpenCL device)."""

    backend: str
    name: str
    vendor: str
    device_type: str
    timing: str
    """How the time per launch was measured."""

    max_allocation_bytes: int | None
    global_memory_bytes: int | None
    fp64: bool
    largest_grid: dict[str, dict[str, int] | None]
    """Per precision: the largest cubic grid that fits (``edge`` and ``cells``)."""

    verification: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Per precision: the check against NumPy (OpenCL only)."""

    cases: list[CaseResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None


def summarize_times(
    case: CaseResult, times_s: Sequence[float], *, tdr_s: float | None
) -> CaseResult:
    """Fill the time, bandwidth, throughput and TDR fields of ``case`` from launch times."""
    case.launches = len(times_s)
    case.kernel_min_s = min(times_s)
    case.kernel_max_s = max(times_s)
    median = statistics.median(times_s)
    case.kernel_median_s = median
    if median > 0:
        case.bandwidth_gb_per_s = case.bytes_per_launch / median / BYTES_PER_GB
        case.cells_per_s = case.cells / median
    if tdr_s is not None:
        case.tdr_fraction = case.kernel_max_s / tdr_s
        case.exceeds_tdr = case.kernel_max_s > tdr_s
    return case


def _new_case(precision: str, edge: int) -> CaseResult:
    itemsize = np.dtype(DTYPES[precision]).itemsize
    cells = edge**3
    return CaseResult(
        precision=precision, edge=edge, cells=cells, bytes_per_launch=2 * cells * itemsize
    )


def _largest_grid(edge: int | None) -> dict[str, int] | None:
    return None if edge is None else {"edge": edge, "cells": edge**3}


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def run_numpy(
    edges: Sequence[int],
    precisions: Sequence[str],
    *,
    repeat: int,
    warmup: int,
    available_bytes: int | None,
    clock: Callable[[], float] = time.perf_counter,
) -> BackendResult:
    """Run the NumPy cases on the CPU."""
    result = BackendResult(
        backend="numpy",
        name="NumPy " + np.__version__,
        vendor="",
        device_type="CPU",
        timing="wall clock of one step (time.perf_counter)",
        max_allocation_bytes=None,
        global_memory_bytes=available_bytes,
        fp64=True,
        largest_grid={},
    )
    for precision in precisions:
        itemsize = np.dtype(DTYPES[precision]).itemsize
        limit = largest_edge(
            itemsize,
            per_array_limit_bytes=None,
            total_limit_bytes=available_bytes,
            arrays=NUMPY_ARRAYS,
        )
        result.largest_grid[precision] = _largest_grid(limit)
        for edge in edges:
            case = _new_case(precision, edge)
            result.cases.append(case)
            if limit is not None and edge > limit:
                case.skipped = (
                    f"needs {NUMPY_ARRAYS} arrays of {edge}^3 cells; largest is {limit}^3"
                )
                continue
            try:
                u = make_input(edge, DTYPES[precision])
                out = u.copy()
                scratch = np.empty((edge - 2,) * 3, dtype=u.dtype)
                times: list[float] = []
                for index in range(warmup + repeat):
                    start = clock()
                    numpy_step(u, out, scratch)
                    if index >= warmup:
                        times.append(clock() - start)
                del u, out, scratch
            except MemoryError as exc:
                case.error = f"MemoryError: {exc}"
                continue
            summarize_times(case, times, tdr_s=None)
    return result


def pair_opencl_devices(detected: Sequence[OpenCLDevice], cl_devices: Sequence[Any]) -> list[Any]:
    """Pair each detected device with the first unused ``pyopencl`` device of the same name and
    vendor (both list devices per platform in the ICD loader's order); ``None`` when none
    matches."""
    unused = list(cl_devices)
    paired: list[Any] = []
    for device in detected:
        match = next(
            (
                d
                for d in unused
                if d.name.strip() == device.name and d.vendor.strip() == device.vendor
            ),
            None,
        )
        if match is not None:
            unused.remove(match)
        paired.append(match)
    return paired


def _opencl_backend_result(device: OpenCLDevice) -> BackendResult:
    largest: dict[str, dict[str, int] | None] = {}
    for precision in PRECISIONS:
        if precision == "fp64" and not device.fp64:
            continue
        largest[precision] = _largest_grid(
            largest_edge(
                np.dtype(DTYPES[precision]).itemsize,
                per_array_limit_bytes=device.max_allocation_bytes,
                total_limit_bytes=device.global_memory_bytes,
                arrays=OPENCL_BUFFERS,
            )
        )
    return BackendResult(
        backend="opencl",
        name=device.name,
        vendor=device.vendor,
        device_type=device.device_type,
        timing="kernel time from OpenCL event profiling",
        max_allocation_bytes=device.max_allocation_bytes,
        global_memory_bytes=device.global_memory_bytes,
        fp64=device.fp64,
        largest_grid=largest,
    )


def run_opencl_device(
    device: OpenCLDevice,
    cl_device: Any,
    edges: Sequence[int],
    precisions: Sequence[str],
    *,
    repeat: int,
    warmup: int,
    tdr_s: float,
    verify_edge: int,
) -> BackendResult:
    """Run the cases of one OpenCL device (``cl_device`` is its ``pyopencl.Device``)."""
    import pyopencl as cl

    result = _opencl_backend_result(device)
    try:
        context = cl.Context([cl_device])
        queue = cl.CommandQueue(context, properties=cl.command_queue_properties.PROFILING_ENABLE)
    except Exception as exc:
        result.error = f"cannot open the device: {exc}"
        return result
    for precision in precisions:
        if precision == "fp64" and not device.fp64:
            result.notes.append(f"fp64 not run: the device has no {FP64_EXTENSION}")
            continue
        dtype = DTYPES[precision]
        options = [f"-DREAL={OPENCL_TYPES[precision]}"]
        if precision == "fp64":
            options.append("-DUSE_FP64")
        try:
            program = cl.Program(context, KERNEL_SOURCE).build(options=options)
            kernel = cl.Kernel(program, "stencil7")
        except Exception as exc:
            result.verification[precision] = {"passed": False, "error": f"build failed: {exc}"}
            continue

        def launch(
            u_buf: Any, out_buf: Any, edge: int, kernel: Any = kernel, dtype: Any = dtype
        ) -> Any:
            kernel.set_args(
                u_buf, out_buf, dtype(CENTER_WEIGHT), dtype(NEIGHBOR_WEIGHT), np.uint32(edge)
            )
            global_size, local_size = launch_sizes(
                edge, cl_device.max_work_group_size, cl_device.max_work_item_sizes
            )
            return cl.enqueue_nd_range_kernel(queue, kernel, global_size, local_size)

        try:
            result.verification[precision] = _verify(
                cl, context, queue, launch, precision, verify_edge
            )
        except Exception as exc:
            result.verification[precision] = {"passed": False, "error": str(exc)}
        limit_entry = result.largest_grid.get(precision)
        limit = None if limit_entry is None else limit_entry["edge"]
        for edge in edges:
            case = _new_case(precision, edge)
            result.cases.append(case)
            if limit is not None and edge > limit:
                case.skipped = (
                    f"needs {OPENCL_BUFFERS} buffers of {edge}^3 cells; largest is {limit}^3"
                )
                continue
            try:
                times = _time_opencl_case(cl, context, launch, dtype, edge, repeat, warmup)
            except Exception as exc:
                case.error = f"{type(exc).__name__}: {exc}"
                continue
            summarize_times(case, times, tdr_s=tdr_s)
    return result


def _verify(
    cl: Any, context: Any, queue: Any, launch: Any, precision: str, edge: int
) -> dict[str, Any]:
    """Run one step on the device and compare it with :func:`numpy_stencil`."""
    u = make_input(edge, DTYPES[precision])
    device_out = np.empty_like(u)
    with _device_buffers(cl, context, u) as (u_buf, out_buf):
        launch(u_buf, out_buf, edge).wait()
        cl.enqueue_copy(queue, device_out, out_buf).wait()
    return verification_entry(device_out, numpy_stencil(u), precision, edge)


@contextlib.contextmanager
def _device_buffers(cl: Any, context: Any, u: np.ndarray) -> Iterator[tuple[Any, Any]]:
    """An input buffer holding ``u`` and an output buffer of its size, released on exit."""
    flags = cl.mem_flags
    u_buf = cl.Buffer(context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=u)
    try:
        out_buf = cl.Buffer(context, flags.WRITE_ONLY, u.nbytes)
        try:
            yield u_buf, out_buf
        finally:
            out_buf.release()
    finally:
        u_buf.release()


def verification_entry(
    device_out: np.ndarray, reference: np.ndarray, precision: str, edge: int
) -> dict[str, Any]:
    """Compare a device result with the NumPy reference within :data:`VERIFY_RTOL`."""
    scale = float(np.max(np.abs(reference))) or 1.0
    max_abs_error = float(np.max(np.abs(device_out.astype(np.float64) - reference)))
    tolerance = VERIFY_RTOL[precision] * scale
    return {
        "edge": edge,
        "max_abs_error": max_abs_error,
        "tolerance": tolerance,
        "passed": bool(max_abs_error <= tolerance),
    }


def _time_opencl_case(
    cl: Any, context: Any, launch: Any, dtype: Any, edge: int, repeat: int, warmup: int
) -> list[float]:
    times: list[float] = []
    with _device_buffers(cl, context, make_input(edge, dtype)) as (u_buf, out_buf):
        for index in range(warmup + repeat):
            event = launch(u_buf, out_buf, edge)
            event.wait()
            if index >= warmup:
                times.append((event.profile.end - event.profile.start) / NS_PER_S)
    return times


def _pyopencl_devices(notes: list[str]) -> list[Any]:
    """All ``pyopencl`` devices in platform order; empty (with a note) when there are none."""
    try:
        import pyopencl as cl
    except ImportError as exc:
        notes.append(f"pyopencl is not installed ({exc}); OpenCL devices are not benchmarked")
        return []
    try:
        platforms = cl.get_platforms()
    except Exception as exc:
        notes.append(f"pyopencl finds no OpenCL platform: {exc}")
        return []
    devices: list[Any] = []
    for platform in platforms:
        try:
            devices.extend(platform.get_devices())
        except Exception as exc:
            notes.append(f"pyopencl: platform {platform.name!r}: {exc}")
    return devices


def run_benchmark(
    cells: Sequence[float],
    *,
    backends: Sequence[str] = BACKENDS,
    precisions: Sequence[str] = PRECISIONS,
    repeat: int = DEFAULT_REPEAT,
    warmup: int = DEFAULT_WARMUP,
    tdr_s: float = DEFAULT_TDR_S,
    verify_edge: int = DEFAULT_VERIFY_EDGE,
    hardware: HardwareInfo | None = None,
) -> dict[str, Any]:
    """Run every backend and return the results as a JSON-ready dictionary."""
    edges = sorted({edge_for_cells(c) for c in cells})
    info = hardware if hardware is not None else detect_hardware()
    notes = list(info.notes)
    results: list[BackendResult] = []
    if "numpy" in backends:
        results.append(
            run_numpy(
                edges,
                precisions,
                repeat=repeat,
                warmup=warmup,
                available_bytes=info.memory.available_bytes,
            )
        )
    opencl_found = bool(info.opencl_devices)
    if "opencl" in backends:
        if not info.opencl_devices:
            notes.append("No OpenCL device was found.")
        else:
            cl_devices = _pyopencl_devices(notes)
            for device, cl_device in zip(
                info.opencl_devices,
                pair_opencl_devices(info.opencl_devices, cl_devices),
                strict=True,
            ):
                if cl_device is None:
                    entry = _opencl_backend_result(device)
                    entry.error = "pyopencl does not list this device"
                    results.append(entry)
                    continue
                results.append(
                    run_opencl_device(
                        device,
                        cl_device,
                        edges,
                        precisions,
                        repeat=repeat,
                        warmup=warmup,
                        tdr_s=tdr_s,
                        verify_edge=verify_edge,
                    )
                )
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bench_opencl_stencil",
        "settings": {
            "cells_requested": list(cells),
            "edges": edges,
            "backends": list(backends),
            "precisions": list(precisions),
            "repeat": repeat,
            "warmup": warmup,
            "tdr_s": tdr_s,
            "verify_edge": verify_edge,
            "center_weight": CENTER_WEIGHT,
            "neighbor_weight": NEIGHBOR_WEIGHT,
        },
        "hardware": asdict(info),
        "opencl_found": opencl_found,
        "notes": notes,
        "backends": [asdict(r) for r in results],
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _fmt(value: float | None, spec: str) -> str:
    return "-" if value is None else format(value, spec)


def summary_lines(report: dict[str, Any]) -> list[str]:
    """A short human-readable summary of :func:`run_benchmark`'s result."""
    lines = []
    tdr_s = report["settings"]["tdr_s"]
    for backend in report["backends"]:
        title = f"{backend['backend']}: {backend['name']}"
        if backend["vendor"]:
            title += f" ({backend['vendor']}, {backend['device_type']})"
        lines.append(title)
        if backend["error"]:
            lines.append(f"  error: {backend['error']}")
        lines.extend(f"  note: {note}" for note in backend["notes"])
        for precision, check in backend["verification"].items():
            state = "ok" if check.get("passed") else "FAILED"
            detail = check.get("error") or f"max abs error {check['max_abs_error']:.3g}"
            lines.append(f"  check against NumPy, {precision}: {state} ({detail})")
        for precision, grid in backend["largest_grid"].items():
            if grid is not None:
                lines.append(
                    f"  largest grid, {precision}: {grid['edge']}^3 = {grid['cells']} cells"
                )
        for case in backend["cases"]:
            head = f"  {case['precision']} {case['edge']}^3 = {case['cells']:>11} cells: "
            if case["skipped"]:
                lines.append(head + "skipped, " + case["skipped"])
            elif case["error"]:
                lines.append(head + "error, " + case["error"])
            else:
                text = (
                    f"{_fmt(case['kernel_median_s'] * MS_PER_S, '.3f')} ms/launch, "
                    f"{_fmt(case['bandwidth_gb_per_s'], '.1f')} GB/s, "
                    f"{_fmt(case['cells_per_s'], '.3g')} cells/s"
                )
                if case["tdr_fraction"] is not None:
                    flag = " EXCEEDS" if case["exceeds_tdr"] else ""
                    text += f", longest {case['tdr_fraction']:.1%} of TDR {tdr_s:g} s{flag}"
                lines.append(head + text)
    lines.extend(f"note: {note}" for note in report["notes"])
    return lines


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def _non_negative_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must not be negative, got {value}")
    return value


def _verify_edge(text: str) -> int:
    value = int(text)
    if value < MIN_EDGE:
        raise argparse.ArgumentTypeError(f"must be at least {MIN_EDGE}, got {value}")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="7-point 3D stencil benchmark on NumPy and every OpenCL device."
    )
    parser.add_argument(
        "--cells",
        type=_positive_float,
        nargs="+",
        default=list(DEFAULT_CELLS),
        help="grid sizes in cells, rounded to cubes (default: 1e6 1e7 1e8)",
    )
    parser.add_argument("--repeat", type=_positive_int, default=DEFAULT_REPEAT)
    parser.add_argument("--warmup", type=_non_negative_int, default=DEFAULT_WARMUP)
    parser.add_argument("--backends", nargs="+", choices=BACKENDS, default=list(BACKENDS))
    parser.add_argument("--precisions", nargs="+", choices=PRECISIONS, default=list(PRECISIONS))
    parser.add_argument(
        "--tdr-s",
        type=_positive_float,
        default=DEFAULT_TDR_S,
        help="GPU timeout to compare launches with, in seconds (default: Windows' 2)",
    )
    parser.add_argument(
        "--verify-edge",
        type=_verify_edge,
        default=DEFAULT_VERIFY_EDGE,
        help="edge of the grid on which each OpenCL device is checked against NumPy",
    )
    parser.add_argument("--json", type=Path, metavar="PATH", help="write all results here")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # os.path.isdir, not Path.is_dir: the latter raises on Python 3.13 if the name is too long.
    if args.json is not None and (os.path.isdir(args.json) or not os.path.isdir(args.json.parent)):
        parser.error(f"--json: cannot write {args.json} (missing folder or a directory)")
    report = run_benchmark(
        args.cells,
        backends=args.backends,
        precisions=args.precisions,
        repeat=args.repeat,
        warmup=args.warmup,
        tdr_s=args.tdr_s,
        verify_edge=args.verify_edge,
    )
    # A failed write is reported after the summary, and the file is written before the summary is
    # printed: whichever output fails, the other one still has the results of a long run.
    write_error: OSError | None = None
    if args.json is not None:
        try:
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            write_error = error
    print("\n".join(summary_lines(report)), flush=True)
    if write_error is not None:
        reason = write_error.strerror or write_error
        print(f"error: cannot write {args.json}: {reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
