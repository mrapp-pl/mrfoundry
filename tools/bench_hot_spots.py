"""Measure time and peak memory of the hot spot / feeding zone step on generated models.

Usage::

    uv run python tools/bench_hot_spots.py --shape block --voxels 1e6 1e7 --out result.json
    uv run python tools/bench_hot_spots.py --shape tilted_plate --voxels 1e7 --limit-gb 2.0

ADR 0011 (hot spots and feeding zones) states a cost for
:func:`mrfoundry.workflow.analyze_hot_spots`: about 30 B per inside voxel plus 8 B per grid
cell, up to 70 B per voxel with many spurious maxima, and 3 to 5 s and 0.8 GB at 1.56e7 inside
voxels. Nothing measured that on the application's own entry point; this tool does. For every
case it builds a generated closed surface mesh (no casting is committed, rule 7), runs the
distance-field analysis (:func:`mrfoundry.workflow.analyze_casting_model`, not timed here) and
then runs ``analyze_hot_spots`` ``--repeat`` times, each time recording:

* ``total_s`` and the two stage times (``hot_spots_s``: ``find_hot_spots``; ``zone_moduli_s``);
* ``peak_delta_bytes``: the highest working set the process had during the step minus the
  working set just before it. The upstream grid, the distance field and the mesh are already in
  memory at that point, so this is the memory the step itself adds.

Each case runs in its own child process, so the peak is that of one case. The parent polls the
child's working set (``GetProcessMemoryInfo``) every ``--poll-s`` seconds from outside, so the
reading does not take the child's GIL, and kills the child when it passes ``--limit-gb`` (the
case is then reported as ``aborted``, not as a result). The child's own ``PeakWorkingSetSize``
at the end is also reported (``process_peak_bytes``); it includes the upstream grid
generation and is only context. A polled peak is a lower bound: a short spike between two
polls is missed.

Shapes (all with ``--voxels`` inside voxels as the target; the spacing is set from the volume
of the solid, so the real count is a little different and is reported):

* ``block``: an axis-aligned box. The distance field has one flat ridge and few maxima.
* ``tilted_plate``: a thin plate rotated about two axes. The ADR names a tilted plate as the
  case with the most spurious maxima (hundreds).
* ``tilted_cylinder``: a cylinder rotated about two axes (the ADR's second example, 14 maxima
  on a 2 mm grid).

The machine load is recorded with every case: the number of ``python.exe`` processes (and of
those that run pytest) and the free physical memory at the start. Run the large cases when
few pytest runs are active; the timings of a loaded machine are indicative only.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
import math
import os
import statistics
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SHAPES = ("block", "tilted_plate", "tilted_cylinder")
DEFAULT_VOXELS = (1e6, 1e7, 3e7)
DEFAULT_LIMIT_GB = 2.0
BYTES_PER_GB = 1e9
BYTES_PER_MIB = 1024.0**2
_PHASE_PREFIX = "PHASE "
_RESULT_PREFIX = "RESULT "
_PID_PREFIX = "PID "

# Bench dimensions, not casting dimensions (mm). The plate is 6 : 6 : 1 and the cylinder
# is 2 : 1 (length : diameter), so the wall is a fraction of the extent as in a casting.
_BLOCK_EXTENTS_MM = (200.0, 150.0, 100.0)
_PLATE_EXTENTS_MM = (240.0, 240.0, 80.0)
_CYLINDER_RADIUS_MM = 50.0
_CYLINDER_HEIGHT_MM = 200.0
_TILT_DEGREES = (23.0, 31.0)
"""Rotation about x and y of the tilted shapes: generic angles, not multiples of 90."""


class _Counters(ctypes.Structure):
    _fields_ = (
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    )


class _MemoryStatus(ctypes.Structure):
    _fields_ = (
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    )


def _kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel


def _counters(handle: Any) -> _Counters | None:
    psapi = ctypes.WinDLL("psapi", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    psapi.GetProcessMemoryInfo.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_Counters),
        wintypes.DWORD,
    )
    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return None
    return counters


def own_counters() -> _Counters:
    """Memory counters of this process."""
    counters = _counters(_kernel().GetCurrentProcess())
    if counters is None:
        raise OSError("GetProcessMemoryInfo failed")
    return counters


def free_physical_bytes() -> int:
    """Free physical memory of the machine."""
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined,unused-ignore]
    return int(status.ullAvailPhys)


def machine_load() -> dict[str, int]:
    """Number of python.exe processes, of those that run pytest, and free memory in MiB."""
    script = (
        "$p = Get-CimInstance Win32_Process -Filter \"Name='python.exe'\"; "
        "$n = @($p).Count; "
        "$t = @($p | Where-Object { $_.CommandLine -match 'pytest' }).Count; "
        '"$n $t"'
    )
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return {
        "python_processes": int(out[0]),
        "pytest_processes": int(out[1]),
        "free_mib": int(free_physical_bytes() / BYTES_PER_MIB),
    }


@dataclass(frozen=True)
class Case:
    """One shape at one target size."""

    shape: str
    target_voxels: float


@dataclass
class Rep:
    """One run of the step."""

    total_s: float
    hot_spots_s: float
    zone_moduli_s: float
    peak_delta_bytes: int
    baseline_bytes: int


@dataclass
class CaseResult:
    """The outcome of one case."""

    shape: str
    target_voxels: float
    status: str  # "ok", "aborted" or "failed"
    detail: str = ""
    inside_voxels: int = 0
    cells: int = 0
    grid_shape: tuple[int, int, int] = (0, 0, 0)
    spacing_mm: float = 0.0
    zones: int = 0
    regional_maxima: int = 0
    process_peak_bytes: int = 0
    load: dict[str, int] = field(default_factory=dict)
    reps: list[Rep] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Child: build the model, run the step
# ---------------------------------------------------------------------------


def make_mesh_mm(shape: str) -> Any:
    """The trimesh solid of a shape, in millimeters."""
    import numpy as np
    import trimesh

    if shape == "block":
        return trimesh.creation.box(extents=list(_BLOCK_EXTENTS_MM))
    if shape == "tilted_plate":
        mesh = trimesh.creation.box(extents=list(_PLATE_EXTENTS_MM))
    elif shape == "tilted_cylinder":
        mesh = trimesh.creation.cylinder(
            radius=_CYLINDER_RADIUS_MM, height=_CYLINDER_HEIGHT_MM, sections=128
        )
    else:
        raise ValueError(f"unknown shape {shape!r}")
    rx, ry = (math.radians(a) for a in _TILT_DEGREES)
    mesh.apply_transform(trimesh.transformations.rotation_matrix(rx, [1.0, 0.0, 0.0]))  # type: ignore[no-untyped-call]
    mesh.apply_transform(trimesh.transformations.rotation_matrix(ry, [0.0, 1.0, 0.0]))  # type: ignore[no-untyped-call]
    assert np.isfinite(mesh.vertices).all()
    return mesh


def spacing_for_voxels_mm(volume_mm3: float, target_voxels: float) -> float:
    """Voxel edge so that a solid of this volume holds about ``target_voxels`` voxels."""
    return float((volume_mm3 / target_voxels) ** (1.0 / 3.0))


def run_child(shape: str, target_voxels: float, repeat: int) -> None:
    """Build, analyze and measure one case; report through stdout lines (module docstring)."""
    import numpy as np

    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.workflow import analyze_casting_model, analyze_hot_spots

    # On Windows the venv's python.exe can be a launcher that starts the real interpreter as
    # its own child, so the parent has to be told which process to watch.
    print(f"{_PID_PREFIX}{os.getpid()}", flush=True)
    mesh_mm = make_mesh_mm(shape)
    spacing_mm = spacing_for_voxels_mm(float(mesh_mm.volume), target_voxels)
    mesh = SurfaceMesh.from_arrays(mesh_mm.vertices * 1e-3, mesh_mm.faces)
    analysis = analyze_casting_model(mesh, spacing_mm * 1e-3)
    grid = analysis.analysis.field.grid
    inside = int(np.count_nonzero(grid.mask))
    info: dict[str, Any] = {
        "inside_voxels": inside,
        "cells": int(math.prod(grid.mask.shape)),
        "grid_shape": list(grid.mask.shape),
        "spacing_mm": spacing_mm,
    }
    print(_RESULT_PREFIX + json.dumps({"info": info}), flush=True)
    reps: list[dict[str, Any]] = []
    last = None
    for index in range(1, repeat + 1):
        last = None
        gc.collect()
        baseline = own_counters().WorkingSetSize
        print(f"{_PHASE_PREFIX}{index} {baseline}", flush=True)
        began = time.perf_counter()
        last = analyze_hot_spots(analysis, mesh)
        total = time.perf_counter() - began
        print(f"{_PHASE_PREFIX}0 0", flush=True)
        reps.append(
            {
                "total_s": total,
                "hot_spots_s": last.timings_s["hot_spots"],
                "zone_moduli_s": last.timings_s["zone_moduli"],
                "baseline_bytes": baseline,
            }
        )
    assert last is not None
    final = {
        "reps": reps,
        "zones": len(last.zones),
        "regional_maxima": last.hot_spots.regional_maxima,
        "process_peak_bytes": own_counters().PeakWorkingSetSize,
    }
    print(_RESULT_PREFIX + json.dumps(final), flush=True)


# ---------------------------------------------------------------------------
# Parent: start the child, poll its memory
# ---------------------------------------------------------------------------


def run_case(case: Case, repeat: int, limit_bytes: int, poll_s: float) -> CaseResult:
    """Run one case in a child process and poll its working set."""
    result = CaseResult(case.shape, case.target_voxels, "ok", load=machine_load())
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        case.shape,
        str(case.target_voxels),
        str(repeat),
    ]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, bufsize=1)
    kernel = _kernel()
    state: dict[str, Any] = {"phase": 0, "baseline": 0, "peaks": {}, "results": [], "pid": 0}
    lock = threading.Lock()

    def read_output() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            with lock:
                if line.startswith(_PID_PREFIX):
                    state["pid"] = int(line[len(_PID_PREFIX) :])
                elif line.startswith(_PHASE_PREFIX):
                    phase, baseline = line[len(_PHASE_PREFIX) :].split()
                    state["phase"] = int(phase)
                    state["baseline"] = int(baseline)
                    if int(phase):
                        state["peaks"].setdefault(int(phase), (int(baseline), int(baseline)))
                elif line.startswith(_RESULT_PREFIX):
                    state["results"].append(json.loads(line[len(_RESULT_PREFIX) :]))

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    aborted = ""
    peak_seen = 0
    handle = None
    while proc.poll() is None:
        if handle is None:
            with lock:
                pid = state["pid"]
            if not pid:
                time.sleep(poll_s)
                continue
            handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFO | VM_READ
        counters = _counters(handle)
        if counters is not None:
            peak_seen = max(peak_seen, counters.WorkingSetSize)
            with lock:
                phase = state["phase"]
                if phase:
                    base, top = state["peaks"].get(phase, (state["baseline"], 0))
                    state["peaks"][phase] = (base, max(top, counters.WorkingSetSize))
            if counters.WorkingSetSize > limit_bytes:
                aborted = (
                    f"working set {counters.WorkingSetSize / BYTES_PER_GB:.2f} GB passed "
                    f"the limit of {limit_bytes / BYTES_PER_GB:.2f} GB"
                )
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    check=False,
                )
                break
        time.sleep(poll_s)
    proc.wait()
    reader.join(timeout=5)
    if handle is not None:
        kernel.CloseHandle(handle)
    results = state["results"]
    if results:
        info = results[0].get("info", {})
        result.inside_voxels = info.get("inside_voxels", 0)
        result.cells = info.get("cells", 0)
        result.grid_shape = tuple(info.get("grid_shape", (0, 0, 0)))
        result.spacing_mm = info.get("spacing_mm", 0.0)
    if aborted:
        result.status, result.detail = "aborted", aborted
        result.process_peak_bytes = peak_seen
        return result
    if proc.returncode != 0 or len(results) < 2:
        result.status = "failed"
        result.detail = f"child exit code {proc.returncode}"
        return result
    final = results[1]
    result.zones = final["zones"]
    result.regional_maxima = final["regional_maxima"]
    result.process_peak_bytes = final["process_peak_bytes"]
    for index, rep in enumerate(final["reps"], start=1):
        base, top = state["peaks"].get(index, (rep["baseline_bytes"], rep["baseline_bytes"]))
        result.reps.append(
            Rep(
                total_s=rep["total_s"],
                hot_spots_s=rep["hot_spots_s"],
                zone_moduli_s=rep["zone_moduli_s"],
                peak_delta_bytes=max(top - base, 0),
                baseline_bytes=rep["baseline_bytes"],
            )
        )
    return result


def summarize(result: CaseResult) -> dict[str, Any]:
    """Medians and ranges of a finished case, and bytes per inside voxel and per cell."""
    if not result.reps:
        return {}
    totals = [r.total_s for r in result.reps]
    deltas = [r.peak_delta_bytes for r in result.reps]
    median_delta = statistics.median(deltas)
    return {
        "median_total_s": statistics.median(totals),
        "min_total_s": min(totals),
        "max_total_s": max(totals),
        "median_hot_spots_s": statistics.median(r.hot_spots_s for r in result.reps),
        "median_zone_moduli_s": statistics.median(r.zone_moduli_s for r in result.reps),
        "median_peak_delta_mib": median_delta / BYTES_PER_MIB,
        "bytes_per_inside_voxel": median_delta / result.inside_voxels,
        "bytes_per_cell": median_delta / result.cells if result.cells else None,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shape", nargs="+", choices=SHAPES, default=list(SHAPES))
    parser.add_argument("--voxels", nargs="+", type=float, default=list(DEFAULT_VOXELS))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--limit-gb", type=float, default=DEFAULT_LIMIT_GB)
    parser.add_argument("--poll-s", type=float, default=0.005)
    parser.add_argument("--min-free-gb", type=float, default=0.0)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--child", nargs=3, metavar=("SHAPE", "VOXELS", "REPEAT"))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if sys.platform != "win32":
        print(
            "bench_hot_spots.py measures the working set through the Windows API", file=sys.stderr
        )
        return 2
    if args.child:
        shape, voxels, repeat = args.child
        run_child(shape, float(voxels), int(repeat))
        return 0
    results = []
    for shape in args.shape:
        for target in args.voxels:
            free_gb = free_physical_bytes() / BYTES_PER_GB
            if free_gb < args.min_free_gb:
                print(f"skip {shape} {target:.0e}: free {free_gb:.2f} GB < {args.min_free_gb}")
                continue
            result = run_case(
                Case(shape, target), args.repeat, int(args.limit_gb * BYTES_PER_GB), args.poll_s
            )
            summary = summarize(result)
            print(
                f"{shape} target {target:.0e}: {result.status} {result.detail} "
                f"inside={result.inside_voxels} cells={result.cells} {summary} load={result.load}",
                flush=True,
            )
            results.append({"result": asdict(result), "summary": summary})
    if args.out:
        args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
