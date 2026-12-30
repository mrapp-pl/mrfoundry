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
* ``peak_delta_bytes``: the highest resident memory the process had during the step minus the
  resident memory just before it. The upstream grid, the distance field and the mesh are
  already in memory at that point, so this is the memory the step itself adds.

Each case runs in its own child process, so the peak is that of one case. The parent polls the
child's resident memory every ``--poll-s`` seconds from outside, so the reading does not take
the child's GIL, and kills the child when it passes ``--limit-gb`` (the case is then reported
as ``aborted``, not as a result). The child's own peak at the end is also reported
(``process_peak_bytes``); it includes the upstream grid generation and is only context. A
polled peak is a lower bound: a short spike between two polls is missed.

What is measured depends on the system (see :func:`own_memory`, :func:`parse_proc_status`):

* Windows: the working set, ``WorkingSetSize`` / ``PeakWorkingSetSize`` of
  ``GetProcessMemoryInfo`` (psapi).
* Linux: the resident set size, ``VmRSS`` / ``VmHWM`` of ``/proc/<pid>/status`` (proc(5)).

They are not the same quantity, so ``*_bytes`` numbers from the two systems are not compared
directly; compare only runs on the same system (nightly on ubuntu against nightly on ubuntu).
Unsupported systems (macOS, for one) exit with code 2.

Steps (``--step``): ``zones`` (default) times ``analyze_hot_spots``; ``convergence`` times
``mrfoundry.analysis.hot_spot_convergence`` (h from ``--voxels``, so about eight times as many
voxels at h/2, and the exact distance to the surface on ``--threads`` threads); ``routes`` times
``mrfoundry.analysis.feeding_routes`` with the first zone as the riser zone.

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
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    from ctypes import wintypes

SHAPES = ("block", "tilted_plate", "tilted_cylinder", "bulbs_row")
STEPS = ("zones", "convergence", "routes")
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
_BULBS_ROW_BOXES_MM = (
    ((0.0, 0.0, 0.0), (100.0, 100.0, 100.0)),
    ((100.0, 40.0, 40.0), (200.0, 60.0, 60.0)),
    ((200.0, 15.0, 15.0), (270.0, 85.0, 85.0)),
    ((270.0, 40.0, 40.0), (340.0, 60.0, 60.0)),
    ((340.0, 25.0, 25.0), (390.0, 75.0, 75.0)),
)
"""``bulbs_row``: cubes of 100, 70 and 50 mm joined by two 20 mm x 20 mm bars (100 mm and 70 mm
long; 390 mm in total), a row along x (the dumbbell of the workflow tests, extended). Three thick
zones joined by thin necks."""
_TILT_DEGREES = (23.0, 31.0)
"""Rotation about x and y of the tilted shapes: generic angles, not multiples of 90."""


if sys.platform == "win32":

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
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        return kernel

    def _counters(handle: Any) -> _Counters | None:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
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

    def _own_counters() -> _Counters:
        counters = _counters(_kernel().GetCurrentProcess())
        if counters is None:
            raise OSError("GetProcessMemoryInfo failed")
        return counters

    def _free_physical_windows() -> int:
        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
        return int(status.ullAvailPhys)

    class _WindowsReader:
        """Working set of another process through ``GetProcessMemoryInfo``."""

        def __init__(self, pid: int) -> None:
            self._kernel = _kernel()
            # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
            self._handle = self._kernel.OpenProcess(0x0400 | 0x0010, False, pid)

        def current_bytes(self) -> int | None:
            counters = _counters(self._handle)
            return None if counters is None else int(counters.WorkingSetSize)

        def close(self) -> None:
            self._kernel.CloseHandle(self._handle)


def parse_proc_status(text: str) -> dict[str, int]:
    """``VmRSS`` and ``VmHWM`` in bytes from the text of ``/proc/<pid>/status``.

    proc(5) (https://man7.org/linux/man-pages/man5/proc_pid_status.5.html): ``VmRSS`` is the
    resident set size (the sum of ``RssAnon``, ``RssFile`` and ``RssShmem``) and ``VmHWM`` its
    peak, the "high water mark". proc(5) says both are inaccurate and points to
    ``/proc/<pid>/statm``; the polled peak is therefore indicative. The unit is the ``kB``
    suffix of the line. proc(5) and the kernel documentation do not define it; the kernel
    source (``fs/proc/task_mmu.c``, ``task_mem``) prints pages shifted by ``PAGE_SHIFT - 10``,
    that is KiB, so 1 kB here is 1024 bytes. A line whose unit is not ``kB`` is rejected
    rather than guessed. A key that is absent (kernel threads have no ``Vm*`` lines) is absent
    from the result.
    """
    found: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key not in ("VmRSS", "VmHWM"):
            continue
        parts = rest.split()
        if len(parts) != 2 or parts[1] != "kB":
            raise ValueError(f"unexpected /proc status line {line!r}")
        found[key] = int(parts[0]) * 1024
    return found


def parse_meminfo_available(text: str) -> int:
    """``MemAvailable`` of ``/proc/meminfo`` in bytes (the line is in ``kB``, 1024 bytes)."""
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key == "MemAvailable":
            parts = rest.split()
            if len(parts) != 2 or parts[1] != "kB":
                raise ValueError(f"unexpected /proc/meminfo line {line!r}")
            return int(parts[0]) * 1024
    raise ValueError("no MemAvailable line in /proc/meminfo")


class _LinuxReader:
    """Resident set size of another process from ``/proc/<pid>/status``."""

    def __init__(self, pid: int) -> None:
        self._path = Path(f"/proc/{pid}/status")

    def current_bytes(self) -> int | None:
        try:
            return parse_proc_status(self._path.read_text(encoding="ascii")).get("VmRSS")
        except OSError:
            return None  # the process has just ended

    def close(self) -> None:
        return None


def memory_backend(platform: str | None = None) -> str:
    """``"windows"`` or ``"linux"`` for the platform; anything else is not supported."""
    name = sys.platform if platform is None else platform
    if name == "win32":
        return "windows"
    if name.startswith("linux"):
        return "linux"
    raise OSError(f"no memory reading for platform {name!r}")


def open_reader(pid: int) -> Any:
    """Reader of the memory of process ``pid`` with ``current_bytes()`` and ``close()``."""
    if sys.platform == "win32":
        return _WindowsReader(pid)
    memory_backend()  # raises on an unsupported system
    return _LinuxReader(pid)


def own_memory() -> tuple[int, int]:
    """Memory of this process in bytes: ``(current, peak)``.

    Windows: ``WorkingSetSize`` and ``PeakWorkingSetSize`` (``GetProcessMemoryInfo``, the pages
    in physical memory, shared pages included). Linux: ``VmRSS`` and ``VmHWM`` of
    ``/proc/self/status`` (resident set size, see :func:`parse_proc_status`). Both are
    "resident memory" but are counted differently, so numbers from the two systems are not
    compared directly.
    """
    if sys.platform == "win32":
        counters = _own_counters()
        return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)
    found = parse_proc_status(Path("/proc/self/status").read_text(encoding="ascii"))
    return found["VmRSS"], found["VmHWM"]


def free_physical_bytes() -> int:
    """Free physical memory of the machine (Linux: ``MemAvailable``)."""
    if sys.platform == "win32":
        return _free_physical_windows()
    return parse_meminfo_available(Path("/proc/meminfo").read_text(encoding="ascii"))


def count_processes(commands: list[str]) -> dict[str, int]:
    """Python and pytest process counts from command lines (NUL-separated ``cmdline`` text)."""
    python = pytest = 0
    for command in commands:
        argv = [a for a in command.split("\0") if a]
        if not argv or "python" not in Path(argv[0]).name.lower():
            continue
        python += 1
        if any("pytest" in a for a in argv):
            pytest += 1
    return {"python_processes": python, "pytest_processes": pytest}


def _linux_commands() -> list[str]:
    commands = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            commands.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return commands


def stop_tree(proc: subprocess.Popen[str]) -> None:
    """Kill the child (on Windows with its own children: the venv launcher)."""
    if memory_backend() == "windows":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
        )
    else:
        proc.kill()


def machine_load() -> dict[str, int]:
    """Number of python processes, of those that run pytest, and free memory in MiB."""
    if memory_backend() == "windows":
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
        counts = {"python_processes": int(out[0]), "pytest_processes": int(out[1])}
    else:
        counts = count_processes(_linux_commands())
    return {**counts, "free_mib": int(free_physical_bytes() / BYTES_PER_MIB)}


@dataclass(frozen=True)
class Case:
    """One shape at one target size."""

    shape: str
    target_voxels: float
    step: str = "zones"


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
    step: str = "zones"
    extra: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Child: build the model, run the step
# ---------------------------------------------------------------------------


def make_mesh_mm(shape: str) -> Any:
    """The trimesh solid of a shape, in millimeters."""
    import numpy as np
    import trimesh

    if shape == "block":
        return trimesh.creation.box(extents=list(_BLOCK_EXTENTS_MM))
    if shape == "bulbs_row":
        from mrfoundry.geometry import t0

        boxes = [
            (tuple(v * 1e-3 for v in lo), tuple(v * 1e-3 for v in hi))
            for lo, hi in _BULBS_ROW_BOXES_MM
        ]
        mesh = t0.boxes_union_mesh(boxes)  # type: ignore[arg-type]
        mesh.apply_scale(1e3)  # type: ignore[no-untyped-call]
        return mesh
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


def run_child(
    shape: str, target_voxels: float, repeat: int, step: str = "zones", threads: int = 1
) -> None:
    """Build, analyze and measure one case; report through stdout lines (module docstring).

    ``zones`` times ``analyze_hot_spots`` on a finished distance-field analysis. ``routes``
    times ``feeding_routes`` (the first zone, the largest, as the only riser zone; on
    ``bulbs_row`` it is the end bulb, so the other zones are fed through the bars) on the hot
    spots of one untimed ``analyze_hot_spots``. ``convergence`` times ``hot_spot_convergence``
    (grids at h and h/2, both hot-spot sets, comparison) from the mesh, with h set by
    ``target_voxels``; nothing upstream is built, so its memory includes both grids and
    distance fields. Only ``convergence`` uses ``threads``.
    """
    import numpy as np

    from mrfoundry.analysis.feeding import feeding_routes
    from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.workflow import analyze_casting_model, analyze_hot_spots

    # On Windows the venv's python.exe can be a launcher that starts the real interpreter as
    # its own child, so the parent has to be told which process to watch.
    print(f"{_PID_PREFIX}{os.getpid()}", flush=True)
    mesh_mm = make_mesh_mm(shape)
    spacing_mm = spacing_for_voxels_mm(float(mesh_mm.volume), target_voxels)
    mesh = SurfaceMesh.from_arrays(mesh_mm.vertices * 1e-3, mesh_mm.faces)
    analysis: Any = None
    zones_result: Any = None
    info: dict[str, Any] = {"spacing_mm": spacing_mm}
    if step != "convergence":
        analysis = analyze_casting_model(mesh, spacing_mm * 1e-3)
        grid = analysis.analysis.field.grid
        info.update(
            inside_voxels=int(np.count_nonzero(grid.mask)),
            cells=int(math.prod(grid.mask.shape)),
            grid_shape=list(grid.mask.shape),
        )
        if step == "routes":
            zones_result = analyze_hot_spots(analysis, mesh)  # input of the step, not timed
    print(_RESULT_PREFIX + json.dumps({"info": info}), flush=True)
    reps: list[dict[str, Any]] = []
    last: Any = None
    for index in range(1, repeat + 1):
        last = None
        gc.collect()
        baseline = own_memory()[0]
        print(f"{_PHASE_PREFIX}{index} {baseline}", flush=True)
        began = time.perf_counter()
        if step == "convergence":
            last = hot_spot_convergence(mesh, spacing_mm * 1e-3, parallel=threads)
        elif step == "routes":
            last = feeding_routes(zones_result.hot_spots, riser_zones=[zones_result.zones[0].zone])
        else:
            last = analyze_hot_spots(analysis, mesh)
        total = time.perf_counter() - began
        print(f"{_PHASE_PREFIX}0 0", flush=True)
        entry: dict[str, Any] = {"total_s": total, "baseline_bytes": baseline}
        if step == "zones":
            entry["hot_spots_s"] = last.timings_s["hot_spots"]
            entry["zone_moduli_s"] = last.timings_s["zone_moduli"]
        reps.append(entry)
    assert last is not None
    final: dict[str, Any] = {"reps": reps, "process_peak_bytes": own_memory()[1]}
    if step == "zones":
        final["zones"] = len(last.zones)
        final["regional_maxima"] = last.hot_spots.regional_maxima
    elif step == "routes":
        final["zones"] = len(zones_result.zones)
        final["extra"] = {"routes": len(last.routes), "unfed_zones": len(last.unfed_zones)}
    else:
        study, cmp = last.study, last.comparison
        final["extra"] = {
            "coarse_inside_voxels": int(np.count_nonzero(study.coarse.grid.mask)),
            "fine_inside_voxels": int(np.count_nonzero(study.fine.grid.mask)),
            "coarse_cells": int(math.prod(study.coarse.grid.mask.shape)),
            "fine_cells": int(math.prod(study.fine.grid.mask.shape)),
            "coarse_hot_spots": cmp.coarse_count,
            "fine_hot_spots": cmp.fine_count,
            "matches": len(cmp.matches),
            "warnings": len(last.warnings),
        }
    print(_RESULT_PREFIX + json.dumps(final), flush=True)


# ---------------------------------------------------------------------------
# Parent: start the child, poll its memory
# ---------------------------------------------------------------------------


def run_case(
    case: Case, repeat: int, limit_bytes: int, poll_s: float, threads: int = 1
) -> CaseResult:
    """Run one case in a child process and poll its memory."""
    result = CaseResult(case.shape, case.target_voxels, "ok", load=machine_load(), step=case.step)
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        case.shape,
        str(case.target_voxels),
        str(repeat),
        "--child-step",
        case.step,
        "--threads",
        str(threads),
    ]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, bufsize=1)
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
    child_reader: Any = None
    # Whatever leaves the loop (the limit, the child's end, or an error in reading its
    # memory or in sleeping), the child does not outlive it: it is stopped before the
    # error goes on, and the memory reader is closed.
    try:
        while proc.poll() is None:
            if child_reader is None:
                with lock:
                    pid = state["pid"]
                if not pid:
                    time.sleep(poll_s)
                    continue
                child_reader = open_reader(pid)
            current = child_reader.current_bytes()
            if current is not None:
                peak_seen = max(peak_seen, current)
                with lock:
                    phase = state["phase"]
                    if phase:
                        base, top = state["peaks"].get(phase, (state["baseline"], 0))
                        state["peaks"][phase] = (base, max(top, current))
                if current > limit_bytes:
                    aborted = (
                        f"memory {current / BYTES_PER_GB:.2f} GB passed "
                        f"the limit of {limit_bytes / BYTES_PER_GB:.2f} GB"
                    )
                    break  # the ``finally`` below stops the child
            time.sleep(poll_s)
    finally:
        try:
            if proc.poll() is None:
                stop_tree(proc)
        finally:
            proc.wait()
            reader.join(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
            if child_reader is not None:
                child_reader.close()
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
    result.zones = final.get("zones", 0)
    result.regional_maxima = final.get("regional_maxima", 0)
    result.extra = final.get("extra", {})
    if case.step == "convergence":
        result.inside_voxels = result.extra["coarse_inside_voxels"]
        result.cells = result.extra["coarse_cells"]
    result.process_peak_bytes = final["process_peak_bytes"]
    for index, rep in enumerate(final["reps"], start=1):
        base, top = state["peaks"].get(index, (rep["baseline_bytes"], rep["baseline_bytes"]))
        result.reps.append(
            Rep(
                total_s=rep["total_s"],
                hot_spots_s=rep.get("hot_spots_s", 0.0),
                zone_moduli_s=rep.get("zone_moduli_s", 0.0),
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


def _positive_float(text: str) -> float:
    """``argparse`` type: a finite number above zero."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive number, got {text!r}")
    return value


def _positive_int(text: str) -> int:
    """``argparse`` type: a whole number of at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and check the options before any child starts.

    A bad ``--voxels``, ``--repeat``, ``--limit-gb`` or ``--poll-s``, or an ``--out`` whose
    folder is missing, ends with exit code 2 and a usage message, not after every case has run.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shape", nargs="+", choices=SHAPES, default=list(SHAPES))
    parser.add_argument("--voxels", nargs="+", type=_positive_float, default=list(DEFAULT_VOXELS))
    parser.add_argument("--step", choices=STEPS, default="zones")
    parser.add_argument("--repeat", type=_positive_int, default=3)
    parser.add_argument("--limit-gb", type=_positive_float, default=DEFAULT_LIMIT_GB)
    parser.add_argument("--poll-s", type=_positive_float, default=0.005)
    parser.add_argument("--min-free-gb", type=float, default=0.0)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--threads",
        type=_positive_int,
        default=1,
        help="threads of the exact distance to the surface, for the step convergence only",
    )
    parser.add_argument("--child", nargs=3, metavar=("SHAPE", "VOXELS", "REPEAT"))
    parser.add_argument("--child-step", choices=STEPS, default="zones", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.out is not None:
        folder = args.out.parent
        if not folder.exists():
            parser.error(f"argument --out: folder '{folder}' does not exist")
        if not folder.is_dir():
            parser.error(f"argument --out: '{folder}' is not a directory")
        if args.out.is_dir():
            parser.error(f"argument --out: '{args.out}' is a directory, not a file")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        memory_backend()
    except OSError as error:
        print(f"bench_hot_spots.py: {error}", file=sys.stderr)
        return 2
    if args.child:
        shape, voxels, repeat = args.child
        run_child(shape, float(voxels), int(repeat), args.child_step, args.threads)
        return 0
    results = []
    for shape in args.shape:
        for target in args.voxels:
            free_gb = free_physical_bytes() / BYTES_PER_GB
            if free_gb < args.min_free_gb:
                print(f"skip {shape} {target:.17g}: free {free_gb:.2f} GB < {args.min_free_gb}")
                continue
            result = run_case(
                Case(shape, target, args.step),
                args.repeat,
                int(args.limit_gb * BYTES_PER_GB),
                args.poll_s,
                args.threads,
            )
            summary = summarize(result)
            print(
                f"{args.step} {shape} target {target:.17g}: {result.status} {result.detail} "
                f"inside={result.inside_voxels} cells={result.cells} {summary} load={result.load}",
                flush=True,
            )
            if result.extra:
                print(f"  {result.extra}", flush=True)
            results.append({"result": asdict(result), "summary": summary})
    if args.out:
        args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
