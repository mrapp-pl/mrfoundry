"""Benchmark: grid generation and distance field, time and memory at several voxel sizes.

Usage::

    uv run python tools/bench_edt.py <mesh files...> [--voxel-mm 2 1] [--t0]
        [--distance surface] [--out results.json]

For every input the tool benchmarks two grid paths, each reported in its own row:

* ``fixed``: ``layout_voxel_grid`` with ``Alignment.none()`` and ``voxelize`` at each
  requested voxel size (``--voxel-mm``), then the distance field. This is the cost of one
  voxelization and one distance field at a known spacing.
* ``auto``: ``generate_voxel_grid`` with its defaults (automatic spacing from the thinnest
  wall, default alignment and cell limit), then the distance field of the grid it returns.
  This is the grid path the analysis takes when no spacing is given; its grid time includes
  every refinement pass (each pass voxelizes a grid and runs the distance transforms of the
  thinnest-wall estimate). It does not depend on ``--voxel-mm`` and runs once per input.

``--paths`` selects the paths (default: both). ``--distance`` selects the distance field:

* ``surface`` (default): what the analysis of a casting computes: the exact distance to the
  surface mesh (ADR 0015), or, where separate bodies nearly touch, the field of a bare grid
  (``mrfoundry.analysis.edt_field``). The JSON file names it in ``distance_reference``, and
  ``surface_s`` is the part of the time spent on the surface of the union of the bodies;
* ``edt``: the distance to the nearest outside voxel center by the ``edt`` package, the field
  of a bare grid, for comparison.

For every case the tool reports the grid shape, the number of voxels, the grid time, the time
of the distance field (column "distance [s]") and the peak memory, and checks
them against the decision thresholds for bringing in native code. Results are printed as a
Markdown table and can be written to a JSON file with ``--out``. An ``--out`` whose folder is
missing or not a folder, or that is a directory, ends with exit code 2 before any case runs.

Inputs:

* Casting model files (STL or STEP) given as **local paths**. Real customer castings are
  never committed to this repository (it is public); keep them outside the repository and
  pass their paths on the command line. They are read through
  ``mrfoundry.workflow.import_casting_model`` with the reader registry of the app (ADR
  0008). STL files carry no length unit, so state it with ``--mesh-unit`` (default ``mm``);
  STEP files declare their own.
* ``--t0``: generated T0 reference solids scaled to a realistic casting size
  (``--t0-size-mm``, default 300 mm), so the benchmark runs without any customer file. The
  solid ``pins`` has 101 separate bodies, for the cost of the union of bodies.

Thresholds: ``--max-seconds`` (default 30) and ``--max-memory-gb`` (default 8) are the
decision thresholds of ADR 0001 ("Language and architecture"): native code is brought in
when voxelization or EDT of the target casting takes longer than 15-30 s or needs more
than 8 GB. They are decision criteria for the project, not physical constants. A case
passes when the grid time plus the distance field time is at most ``--max-seconds`` (the
conservative reading of the ADR) and the native peak memory is at most
``--max-memory-gb`` (1 GB = 1e9 bytes).

Verdict: ``PASS``, ``FAIL``, or ``NOT MEASURED``. A case passes only with a native peak
memory figure. When the native peak cannot be measured, the case is ``NOT MEASURED``
(and does not count as passed) unless it already fails on time or on the ``tracemalloc``
peak: ``tracemalloc`` alone never makes a case pass, because it misses native buffers.

Measurement:

* Each case runs in a fresh child process (``spawn``), so the native peak memory belongs
  to that case alone. It is the peak memory of the whole process, read from the
  operating system:

  * POSIX: the maximum resident set size, ``resource.getrusage(RUSAGE_SELF).ru_maxrss``
    (kibibytes on Linux, bytes on macOS);
  * Windows: the peak working set, ``PeakWorkingSetSize`` from ``GetProcessMemoryInfo``
    (called through ``ctypes`` as ``K32GetProcessMemoryInfo`` in ``kernel32``, so no extra
    dependency is needed).

  It includes the interpreter and the imported libraries; the native peak before the case
  starts is reported as the baseline. The memory check uses the full native peak
  (conservative); the bytes per voxel column uses the memory attributable to the case, the
  larger of the native peak growth over the baseline and the ``tracemalloc`` peak.
* ``tracemalloc`` traces the Python and NumPy allocations during grid generation and the distance
  field. It does not see buffers allocated inside native extensions (for example the ``edt``
  package's working memory), which is why the native peak is measured too. The memory
  check uses the larger of the two.
* Times are wall-clock times measured with ``tracemalloc`` running.

The tool also prints, without allocating anything, the estimated voxel count and memory
for a bounding box (``--estimate-bbox-mm``, default 1000 x 800 x 600 mm, the size quoted
in ADR 0001) at every requested voxel size: a lower bound from
``estimated_bytes_per_voxel`` and an upper bound from ``upper_bytes_per_voxel``. The
"within memory threshold" column uses the upper bound, so it is never more optimistic than
the documented memory bound of grid generation.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import ctypes
import json
import math
import multiprocessing
import sys
import time
import tracemalloc
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from mrfoundry.core.units import LENGTH_UNITS, m_to_mm, mm_to_m

BYTES_PER_GB = 1e9
"""Bytes in one gigabyte (decimal, as in the ADR 0001 memory threshold)."""

DEFAULT_MAX_SECONDS = 30.0
"""ADR 0001 decision threshold for voxelization plus EDT time (upper end of 15-30 s)."""

DEFAULT_MAX_MEMORY_GB = 8.0
"""ADR 0001 decision threshold for memory."""

DEFAULT_VOXEL_MM = (2.0, 1.0)
DEFAULT_T0_SIZE_MM = 300.0
DEFAULT_ESTIMATE_BBOX_MM = (1000.0, 800.0, 600.0)
PADDING_VOXELS = 1
"""Empty voxel layers on each side of the grid (the default of ``layout_voxel_grid``)."""

# Wall thickness of the plate-like T0 solids as a fraction of the characteristic size.
# A shape parameter of the benchmark, not a physical constant.
_T0_WALL_FRACTION = 0.1

T0_SOLIDS = ("cube", "cylinder", "sphere", "plate", "t_junction", "pins")
"""Generated solids. ``pins`` is not a T0 solid but a mesh of 101 separate bodies: 100 round pins
standing on a plate. The exact distance then first finds the surface of their union."""

# Pins per side of the plate and facets per pin. Shape parameters, not physical constants.
_PINS_PER_SIDE = 10
_PIN_FACETS = 64

DISTANCES = ("surface", "edt")
"""Distance fields: exact distance to the surface mesh, and distance to the nearest outside
voxel center (see the module docstring)."""

PATHS = ("fixed", "auto")
"""Grid paths: fixed spacing (``layout_voxel_grid`` + ``voxelize``) and the automatic
``generate_voxel_grid`` (see the module docstring)."""


# ---------------------------------------------------------------------------
# Estimate without allocation
# ---------------------------------------------------------------------------


def estimated_bytes_per_voxel() -> int:
    """Approximate peak bytes per voxel of the current pipeline.

    Derived from the array data types of ``mrfoundry.mesh.voxelization.voxelize``,
    ``mrfoundry.analysis.edt_field.distance_field_m`` and the thinnest-wall estimate of
    ``mrfoundry.mesh.generate_voxel_grid`` (see "Memory" in ``mrfoundry.mesh.generate``):

    * voxelization, chunk phase: the int64 crossing-count array and the 8-byte bins of one
      chunk of crossings;
    * voxelization, parity phase (in place): the int64 crossing counts and the boolean mask;
    * exact distance: the boolean mask, the float32 distance, the int32 triangle and the
      float64 copy of the distance;
    * thinnest-wall estimate: the float32 field, its float32 maximum filter, the boolean
      mask and the boolean candidate mask.

    This is a lower bound: it ignores the mesh, the extra crossing layer, the bounded
    per-chunk candidate arrays, the ridge candidates (up to 32 bytes each; the upper
    bound is :func:`upper_bytes_per_voxel`) and the internal buffers of the ``edt``
    package. The measured bytes per voxel in the benchmark table show how close it is. It
    is a reference figure only: the memory threshold of :func:`estimate_table` uses the
    upper bound.
    """
    int64 = np.dtype(np.int64).itemsize
    bool_ = np.dtype(np.bool_).itemsize
    float32 = np.dtype(np.float32).itemsize
    int32 = np.dtype(np.int32).itemsize
    float64 = np.dtype(np.float64).itemsize
    voxelization_chunks = 2 * int64
    voxelization_parity = int64 + bool_
    distance = bool_ + float32 + int32 + float64
    wall_estimate = 2 * float32 + 2 * bool_
    return max(voxelization_chunks, voxelization_parity, distance, wall_estimate)


def upper_bytes_per_voxel() -> int:
    """Upper bound on the peak bytes per voxel of one pass of grid generation.

    This is ``mrfoundry.mesh.generate.PEAK_BYTES_PER_CELL``, derived from the array types
    of the fill, the distance field and the thinnest-wall estimate (see "Memory" in
    ``mrfoundry.mesh.generate``). It covers plate-like grids, where the measured figures
    are well above the lower bound of :func:`estimated_bytes_per_voxel`.
    """
    from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL

    return PEAK_BYTES_PER_CELL


def estimate_grid(bbox_m: Sequence[float], voxel_m: float) -> tuple[tuple[int, int, int], int]:
    """Grid shape and voxel count for a bounding box, as the benchmark lays it out.

    Matches ``mrfoundry.mesh.layout_voxel_grid`` with ``Alignment.none()`` (plain bounding
    box, the requested spacing kept exactly).
    """
    if not (math.isfinite(voxel_m) and voxel_m > 0.0):
        raise ValueError(f"voxel size must be positive and finite, got {voxel_m!r}")
    if len(bbox_m) != 3 or not all(math.isfinite(v) and v > 0.0 for v in bbox_m):
        raise ValueError(f"bounding box must have three positive extents, got {bbox_m!r}")
    shape = tuple(max(math.ceil(e / voxel_m), 1) + 2 * PADDING_VOXELS for e in bbox_m)
    nx, ny, nz = shape
    return (nx, ny, nz), nx * ny * nz


# ---------------------------------------------------------------------------
# Native peak memory of this process
# ---------------------------------------------------------------------------


class ProcessMemoryCounters(ctypes.Structure):
    """``PROCESS_MEMORY_COUNTERS`` of the Windows process status API (``psapi.h``).

    ``DWORD`` is a 32-bit unsigned integer and ``SIZE_T`` the pointer-sized unsigned
    integer, so the layout is the same as the Windows one on any platform of the same
    pointer size; the structure is only filled on Windows.
    """

    _fields_ = (
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    )


MEMORY_SOURCE_WINDOWS = "peak working set (GetProcessMemoryInfo)"
MEMORY_SOURCE_POSIX = "max RSS (getrusage)"


def _query_process_memory_counters(counters: ProcessMemoryCounters) -> bool:
    """Fill ``counters`` for the current process; ``False`` when that is not possible.

    Calls ``K32GetProcessMemoryInfo`` in ``kernel32`` (the ``psapi`` function
    ``GetProcessMemoryInfo`` lives there since Windows 7). Returns ``False`` off Windows.
    """
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_current_process = kernel32.GetCurrentProcess
    get_current_process.argtypes = []
    get_current_process.restype = wintypes.HANDLE
    get_memory_info = kernel32.K32GetProcessMemoryInfo
    get_memory_info.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(ProcessMemoryCounters),
        wintypes.DWORD,
    ]
    get_memory_info.restype = wintypes.BOOL
    counters.cb = ctypes.sizeof(ProcessMemoryCounters)
    return bool(get_memory_info(get_current_process(), ctypes.byref(counters), counters.cb))


def _windows_peak_working_set_bytes() -> int | None:
    """Peak working set of this process in bytes, or ``None`` when it cannot be read."""
    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(ProcessMemoryCounters)
    if not _query_process_memory_counters(counters):
        return None
    peak = int(counters.PeakWorkingSetSize)
    # A process always has a working set; zero means the call did not report it.
    return peak if peak > 0 else None


def ru_maxrss_bytes(ru_maxrss: int, platform: str) -> int:
    """Convert ``ru_maxrss`` to bytes: Linux reports kibibytes, macOS bytes."""
    return int(ru_maxrss) if platform == "darwin" else int(ru_maxrss) * 1024


def _posix_max_rss_bytes() -> int | None:
    """Maximum resident set size of this process in bytes, or ``None`` off POSIX."""
    if sys.platform == "win32":
        return None
    import resource

    return ru_maxrss_bytes(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, sys.platform)


def native_peak_memory(platform: str | None = None) -> tuple[int | None, str]:
    """Peak native memory of this process in bytes and how it was measured.

    Args:
        platform: ``sys.platform`` value that selects the measurement; the running
            platform by default.

    Returns:
        The peak in bytes, or ``None`` when it cannot be measured, and a description of
        the source (``"not measured"`` when it cannot be measured).
    """
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        peak = _windows_peak_working_set_bytes()
        source = MEMORY_SOURCE_WINDOWS
    else:
        peak = _posix_max_rss_bytes()
        source = MEMORY_SOURCE_POSIX
    return peak, (source if peak is not None else "not measured")


# ---------------------------------------------------------------------------
# One benchmark case (runs in a child process)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseSpec:
    """What to benchmark: a T0 solid or a mesh file, on one grid path.

    ``path`` is ``"fixed"`` (``layout_voxel_grid`` + ``voxelize`` at ``voxel_m``) or
    ``"auto"`` (``generate_voxel_grid`` with automatic spacing; ``voxel_m`` is ``None``).
    ``distance`` is one of :data:`DISTANCES`.
    """

    label: str
    voxel_m: float | None
    path: str = "fixed"
    t0_solid: str | None = None
    t0_size_m: float = 0.0
    mesh_path: str | None = None
    mesh_unit: str = "mm"
    threads: int = 1
    distance: str = "surface"


def _t0_mesh(name: str, size_m: float) -> Any:
    from mrfoundry.geometry import t0

    wall_m = _T0_WALL_FRACTION * size_m
    if name == "cube":
        return t0.cube(size_m).mesh
    if name == "cylinder":
        return t0.cylinder(size_m / 2.0, size_m).mesh
    if name == "sphere":
        return t0.sphere(size_m / 2.0).mesh
    if name == "plate":
        return t0.plate(wall_m, size_m, size_m).mesh
    if name == "t_junction":
        return t0.t_junction(wall_m, size_m, size_m - wall_m, size_m).mesh
    if name == "pins":
        return _pins_on_a_plate(wall_m, size_m)
    raise ValueError(f"unknown T0 solid {name!r}; choose from {T0_SOLIDS}")


def _pins_on_a_plate(wall_m: float, size_m: float) -> Any:
    """A plate of ``wall_m`` with a square grid of pins on it, each a separate body whose
    diameter is half the pitch."""
    import trimesh

    from mrfoundry.geometry import SurfaceMesh, t0

    pitch_m = size_m / _PINS_PER_SIDE
    bodies = [t0.boxes_union_mesh([((0.0, 0.0, 0.0), (size_m, size_m, wall_m))])]
    for i in range(_PINS_PER_SIDE):
        for j in range(_PINS_PER_SIDE):
            pin = trimesh.creation.cylinder(pitch_m / 4.0, wall_m, sections=_PIN_FACETS)
            pin.apply_translation([(i + 0.5) * pitch_m, (j + 0.5) * pitch_m, 1.5 * wall_m])
            bodies.append(pin)
    offsets = np.cumsum([0, *(len(body.vertices) for body in bodies[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([body.vertices for body in bodies]),
        np.concatenate([body.faces + o for body, o in zip(bodies, offsets, strict=True)]),
        merge_vertices=False,
    )


def run_case(spec: CaseSpec) -> dict[str, Any]:
    """Build the grid of one case on its path, transform it and return the measurements."""
    from mrfoundry.analysis.edt_field import distance_field_m, exact_field_surface
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.mesh import Alignment, generate_voxel_grid, layout_voxel_grid, voxelize
    from mrfoundry.mesh.surface_distance import surface_distance
    from mrfoundry.workflow import import_casting_model

    if spec.path not in PATHS:
        raise ValueError(f"unknown grid path {spec.path!r}; choose from {PATHS}")
    if spec.distance not in DISTANCES:
        raise ValueError(f"unknown distance field {spec.distance!r}; choose from {DISTANCES}")
    if spec.path == "fixed" and spec.voxel_m is None:
        raise ValueError("the fixed path needs a voxel size")
    if spec.t0_solid is not None:
        mesh = _t0_mesh(spec.t0_solid, spec.t0_size_m)
    elif spec.mesh_path is not None:
        registry = build_reader_registry()
        mesh = import_casting_model(spec.mesh_path, spec.mesh_unit, registry=registry).mesh
    else:
        raise ValueError("a case needs a T0 solid or a mesh path")

    baseline_peak, _ = native_peak_memory()
    generation: dict[str, Any] = {}
    tracemalloc.start()
    try:
        t_start = time.perf_counter()
        if spec.path == "fixed":
            assert spec.voxel_m is not None
            # The plain layout and the fill alone, without the thinnest-wall check of
            # generate_voxel_grid, so the time is that of one voxelization.
            layout = layout_voxel_grid(
                mesh.bounds_m, spec.voxel_m, Alignment.none(), padding_voxels=PADDING_VOXELS
            )
            grid = voxelize(mesh, layout)
        else:
            # The grid path of the analysis when no spacing is given, refinement included.
            generated = generate_voxel_grid(mesh, parallel=spec.threads)
            grid = generated.grid
            generation = {
                "estimate_passes": len(generated.estimate_passes),
                "estimate_stable": generated.estimate_stable,
                "thinnest_wall_m": generated.thinnest_wall_m,
                "warnings": [w.code.value for w in generated.warnings],
            }
        t_grid = time.perf_counter()
        surface = None
        if spec.distance == "surface":
            surface = exact_field_surface(grid, mesh, parallel=spec.threads)
        t_surface = time.perf_counter()
        if surface is not None:
            exact = surface_distance(grid, mesh, parallel=spec.threads, surface=surface)
            field = exact.distance_m.astype(np.float64)  # as the analysis keeps it
        else:
            field = distance_field_m(grid, parallel=spec.threads).values_m
        t_done = time.perf_counter()
        _, traced_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    native_peak, memory_source = native_peak_memory()

    nx, ny, nz = (int(v) for v in grid.mask.shape)
    return {
        "grid_shape": [nx, ny, nz],
        "spacing_m": float(max(grid.spacing_m)),
        "voxels": nx * ny * nz,
        "inside_voxels": int(np.count_nonzero(grid.mask)),
        "max_distance_m": float(field.max()),
        "grid_s": t_grid - t_start,
        "distance_reference": "outside_voxel_center" if surface is None else "surface",
        "surface_s": t_surface - t_grid,  # part of edt_s: the surface of the union of the bodies
        "edt_s": t_done - t_grid,  # either distance field; the name of earlier results files
        "tracemalloc_peak_bytes": int(traced_peak),
        "baseline_native_peak_bytes": baseline_peak,
        "native_peak_bytes": native_peak,
        "native_memory_source": memory_source,
        **generation,
    }


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def _run_isolated(spec: CaseSpec) -> dict[str, Any]:
    context = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=context) as pool:
        try:
            return pool.submit(run_case, spec).result()
        except concurrent.futures.process.BrokenProcessPool:
            return {"error": "child process died (out of memory?)"}
        except Exception as exc:  # report the failure in the table, keep benchmarking
            return {"error": f"{type(exc).__name__}: {exc}"}


VERDICT_PASS = "PASS"
VERDICT_FAIL = "FAIL"
VERDICT_NOT_MEASURED = "NOT MEASURED"


def evaluate(result: dict[str, Any], max_seconds: float, max_memory_gb: float) -> dict[str, Any]:
    """Add the total time, the memory used for the check and the verdict.

    The verdict is ``PASS`` only when the time and a native peak memory figure are within
    the thresholds. Without a native peak it is ``NOT MEASURED`` unless the time or the
    ``tracemalloc`` peak already exceeds a threshold (``FAIL``); ``passed`` is ``True``
    only for ``PASS``.
    """
    if "error" in result:
        return {**result, "verdict": VERDICT_FAIL, "passed": False}
    max_memory_bytes = max_memory_gb * BYTES_PER_GB
    total_s = float(result["grid_s"]) + float(result["edt_s"])
    traced = int(result["tracemalloc_peak_bytes"])
    native = result["native_peak_bytes"]
    memory_bytes = traced if native is None else max(traced, int(native))
    if total_s > max_seconds or memory_bytes > max_memory_bytes:
        verdict = VERDICT_FAIL
    elif native is None:
        verdict = VERDICT_NOT_MEASURED
    else:
        verdict = VERDICT_PASS
    # Memory attributable to the case: the native peak growth over the baseline, or the
    # traced peak.
    case_bytes = traced
    baseline = result["baseline_native_peak_bytes"]
    if native is not None and baseline is not None:
        case_bytes = max(case_bytes, int(native) - int(baseline))
    return {
        **result,
        "total_s": total_s,
        "memory_checked_bytes": memory_bytes,
        "memory_measured": native is not None,
        "bytes_per_voxel": case_bytes / int(result["voxels"]),
        "verdict": verdict,
        "passed": verdict == VERDICT_PASS,
    }


def _gb(value: float | None) -> str:
    return "n/a" if value is None else f"{value / BYTES_PER_GB:.2f}"


def _path_text(row: dict[str, Any]) -> str:
    if row["path"] != "auto":
        return "fixed"
    passes = row.get("estimate_passes")
    return "auto" if passes is None else f"auto ({passes} passes)"


def results_table(rows: Sequence[dict[str, Any]]) -> str:
    """Format the evaluated results as a Markdown table."""
    header = (
        "| case | path | voxel [mm] | grid | voxels | grid [s] | distance [s] | total [s] "
        "| tracemalloc peak [GB] | native peak [GB] | B/voxel | result |"
    )
    lines = [header, "|" + "---|" * 12]
    sources: list[str] = []
    for row in rows:
        path = _path_text(row)
        if "error" in row:
            voxel_mm = "" if row["voxel_m"] is None else f"{m_to_mm(row['voxel_m']):g}"
            lines.append(
                f"| {row['label']} | {path} | {voxel_mm} | | | | | | | | "
                f"| {row['verdict']} ({row['error']}) |"
            )
            continue
        if row["native_memory_source"] not in sources:
            sources.append(row["native_memory_source"])
        shape = "x".join(str(n) for n in row["grid_shape"])
        lines.append(
            f"| {row['label']} | {path} | {m_to_mm(row['spacing_m']):.3g} | {shape} "
            f"| {row['voxels']:.3e} | {row['grid_s']:.2f} | {row['edt_s']:.2f} "
            f"| {row['total_s']:.2f} | {_gb(row['tracemalloc_peak_bytes'])} "
            f"| {_gb(row['native_peak_bytes'])} | {row['bytes_per_voxel']:.1f} "
            f"| {row['verdict']} |"
        )
    if sources:
        lines += ["", f"Native peak memory: {', '.join(sources)}."]
    if any(row.get("verdict") == VERDICT_NOT_MEASURED for row in rows):
        lines.append(
            "NOT MEASURED: the native peak memory could not be read, and the tracemalloc "
            "peak alone misses native buffers, so the memory threshold is not confirmed."
        )
    return "\n".join(lines)


def estimate_table(
    bbox_mm: Sequence[float], voxel_mm: Sequence[float], max_memory_gb: float
) -> str:
    """Markdown table with the voxel count and memory estimate for a bounding box.

    The memory is given as a lower and an upper bound; the "within memory threshold"
    column uses the upper bound.
    """
    lower_per_voxel = estimated_bytes_per_voxel()
    upper_per_voxel = upper_bytes_per_voxel()
    bbox_text = " x ".join(f"{v:g}" for v in bbox_mm)
    lines = [
        f"Estimate for a {bbox_text} mm bounding box (not allocated; {lower_per_voxel} to "
        f"{upper_per_voxel} B/voxel, lower and upper bound for the current pipeline; the "
        "threshold uses the upper bound):",
        "",
        "| voxel [mm] | grid | voxels | estimated memory [GB] (lower) "
        "| estimated memory [GB] (upper) | within memory threshold |",
        "|---|---|---|---|---|---|",
    ]
    for v_mm in voxel_mm:
        shape, count = estimate_grid([mm_to_m(e) for e in bbox_mm], mm_to_m(v_mm))
        lower = count * lower_per_voxel
        upper = count * upper_per_voxel
        ok = upper <= max_memory_gb * BYTES_PER_GB
        lines.append(
            f"| {v_mm:g} | {'x'.join(str(n) for n in shape)} | {count:.3e} "
            f"| {_gb(lower)} | {_gb(upper)} | {'yes' if ok else 'no'} |"
        )
    return "\n".join(lines)


def _positive(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bench_edt",
        description="Benchmark grid generation and distance field time and memory "
        "(ADR 0001 thresholds).",
    )
    parser.add_argument("meshes", nargs="*", type=Path, help="local model files (STL/STEP)")
    parser.add_argument("--voxel-mm", nargs="+", type=_positive, default=list(DEFAULT_VOXEL_MM))
    parser.add_argument("--t0", action="store_true", help="benchmark generated T0 solids")
    parser.add_argument("--t0-size-mm", type=_positive, default=DEFAULT_T0_SIZE_MM)
    parser.add_argument(
        "--t0-solids", nargs="+", choices=T0_SOLIDS, default=list(T0_SOLIDS), metavar="NAME"
    )
    parser.add_argument(
        "--mesh-unit", choices=LENGTH_UNITS, default="mm", help="length unit of STL files"
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        choices=PATHS,
        default=list(PATHS),
        help="grid paths to benchmark: fixed spacing per --voxel-mm, and/or the automatic "
        "generate_voxel_grid once per input",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=1,
        help="threads for the exact distance to the surface; the edt package always runs on one",
    )
    parser.add_argument(
        "--distance",
        choices=DISTANCES,
        default=DISTANCES[0],
        help="distance field: exact distance to the surface mesh (as the analysis), or to the "
        "nearest outside voxel center (edt package)",
    )
    parser.add_argument(
        "--max-seconds",
        type=_positive,
        default=DEFAULT_MAX_SECONDS,
        help="ADR 0001 decision threshold for grid + distance field time",
    )
    parser.add_argument(
        "--max-memory-gb",
        type=_positive,
        default=DEFAULT_MAX_MEMORY_GB,
        help="ADR 0001 decision threshold for peak memory",
    )
    parser.add_argument(
        "--estimate-bbox-mm",
        nargs=3,
        type=_positive,
        default=list(DEFAULT_ESTIMATE_BBOX_MM),
        metavar=("X", "Y", "Z"),
    )
    parser.add_argument("--out", type=Path, help="write the results to this JSON file")
    return parser


def _check_out(parser: argparse.ArgumentParser, out: Path | None) -> None:
    """Refuse an ``--out`` that cannot be written, before any case runs (exit code 2)."""
    if out is None:
        return
    folder = out.parent
    if not folder.exists():
        parser.error(f"argument --out: folder '{folder}' does not exist")
    if not folder.is_dir():
        parser.error(f"argument --out: '{folder}' is not a directory")
    if out.is_dir():
        parser.error(f"argument --out: '{out}' is a directory, not a file")


def _inputs(args: argparse.Namespace) -> list[dict[str, Any]]:
    """The benchmark inputs: the selected T0 solids, then the mesh files."""
    inputs: list[dict[str, Any]] = []
    if args.t0:
        for name in args.t0_solids:
            inputs.append(
                {
                    "label": f"T0 {name} {args.t0_size_mm:g} mm",
                    "t0_solid": name,
                    "t0_size_m": mm_to_m(args.t0_size_mm),
                }
            )
    for path in args.meshes:
        inputs.append({"label": path.name, "mesh_path": str(path), "mesh_unit": args.mesh_unit})
    return inputs


def build_specs(args: argparse.Namespace) -> list[CaseSpec]:
    """Fixed-spacing cases for every voxel size, then one automatic case per input."""
    specs: list[CaseSpec] = []
    inputs = _inputs(args)
    common: dict[str, Any] = {"threads": args.threads, "distance": args.distance}
    if "fixed" in args.paths:
        for v_mm in args.voxel_mm:
            for item in inputs:
                specs.append(CaseSpec(voxel_m=mm_to_m(v_mm), path="fixed", **common, **item))
    if "auto" in args.paths:
        for item in inputs:
            specs.append(CaseSpec(voxel_m=None, path="auto", **common, **item))
    return specs


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _check_out(parser, args.out)
    if args.threads < 1:
        raise SystemExit("--threads must be at least 1")
    missing = [str(p) for p in args.meshes if not p.is_file()]
    if missing:
        raise SystemExit(f"mesh file(s) not found: {', '.join(missing)}")

    rows: list[dict[str, Any]] = []
    for spec in build_specs(args):
        where = "auto spacing" if spec.voxel_m is None else f"{m_to_mm(spec.voxel_m):g} mm"
        print(f"running {spec.label} ({spec.path}, {where}) ...", file=sys.stderr)
        result = evaluate(_run_isolated(spec), args.max_seconds, args.max_memory_gb)
        rows.append({**asdict(spec), **result})

    print(
        f"Thresholds (ADR 0001): grid + distance field <= {args.max_seconds:g} s, "
        f"peak memory <= {args.max_memory_gb:g} GB."
    )
    print()
    if rows:
        print(results_table(rows))
        print()
    print(estimate_table(args.estimate_bbox_mm, args.voxel_mm, args.max_memory_gb))

    if args.out is not None:
        payload = {
            "thresholds": {"max_seconds": args.max_seconds, "max_memory_gb": args.max_memory_gb},
            "estimated_bytes_per_voxel": estimated_bytes_per_voxel(),
            "upper_bytes_per_voxel": upper_bytes_per_voxel(),
            "estimate_bbox_mm": list(args.estimate_bbox_mm),
            "cases": rows,
        }
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
