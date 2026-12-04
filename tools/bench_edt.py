"""Sprint 0 benchmark: voxelization and EDT time and memory at several voxel sizes.

Usage::

    uv run python tools/bench_edt.py <mesh files...> [--voxel-mm 2 1] [--t0] [--out results.json]

For every input and voxel size the tool reports the grid shape, the number of voxels, the
voxelization time, the EDT time and the peak memory, and checks them against the decision
thresholds for bringing in native code. Results are printed as a Markdown table and can be
written to a JSON file with ``--out``.

Inputs:

* Casting model files (STL or STEP) given as **local paths**. Real customer castings are
  never committed to this repository (it is public); keep them outside the repository and
  pass their paths on the command line. They are read through
  ``mrfoundry.workflow.import_casting_model`` with the reader registry of the app (ADR
  0008). STL files carry no length unit, so state it with ``--mesh-unit`` (default ``mm``);
  STEP files declare their own.
* ``--t0``: generated T0 reference solids scaled to a realistic casting size
  (``--t0-size-mm``, default 300 mm), so the benchmark runs without any customer file.

Thresholds: ``--max-seconds`` (default 30) and ``--max-memory-gb`` (default 8) are the
decision thresholds of ADR 0001 ("Language and architecture"): native code is brought in
when voxelization or EDT of the target casting takes longer than 15-30 s or needs more
than 8 GB. They are decision criteria for the project, not physical constants. A case
passes when the voxelization time plus the EDT time is at most ``--max-seconds`` (the
conservative reading of the ADR) and the peak memory is at most ``--max-memory-gb``
(1 GB = 1e9 bytes).

Measurement:

* Each case runs in a fresh child process (``spawn``), so the peak resident set size
  (``resource.getrusage`` max RSS) belongs to that case alone. Max RSS includes the
  interpreter and the imported libraries; the RSS before the case starts is reported as
  the baseline. Max RSS is not available on Windows and is reported as ``n/a`` there.
  The memory check uses the full max RSS (conservative); the bytes per voxel column uses
  the memory attributable to the case, the larger of the RSS growth over the baseline
  and the ``tracemalloc`` peak.
* ``tracemalloc`` traces the Python and NumPy allocations during voxelization and EDT. It
  does not see buffers allocated inside native extensions (for example the ``edt``
  package's working memory), which is why max RSS is reported too. The memory check uses
  the larger of the two.
* Times are wall-clock times measured with ``tracemalloc`` running.

The tool also prints, without allocating anything, the estimated voxel count and memory
for a bounding box (``--estimate-bbox-mm``, default 1000 x 800 x 600 mm, the size quoted
in ADR 0001) at every requested voxel size.
"""

from __future__ import annotations

import argparse
import concurrent.futures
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

T0_SOLIDS = ("cube", "cylinder", "sphere", "plate", "t_junction")


# ---------------------------------------------------------------------------
# Estimate without allocation
# ---------------------------------------------------------------------------


def estimated_bytes_per_voxel() -> int:
    """Approximate peak bytes per voxel of the current voxelization + EDT pipeline.

    Derived from the array data types of ``mrfoundry.mesh.voxelize.voxelize`` and
    ``mrfoundry.analysis.edt_field.distance_field_m``:

    * voxelization, chunk phase: the int64 crossing-count array, the int64 per-chunk
      ``bincount`` result and its int64 copy are alive at the same time;
    * voxelization, parity phase: the int64 crossing counts, their int64 cumulative sum,
      the int64 parity array and the boolean mask;
    * EDT: the boolean mask, the float32 field returned by ``edt`` and its float64 copy.

    This is a lower bound: it ignores the mesh, the bounded per-chunk candidate arrays and
    the internal buffers of the ``edt`` package. The measured bytes per voxel in the
    benchmark table show how close it is.
    """
    int64 = np.dtype(np.int64).itemsize
    bool_ = np.dtype(np.bool_).itemsize
    float32 = np.dtype(np.float32).itemsize
    float64 = np.dtype(np.float64).itemsize
    voxelization_chunks = 3 * int64
    voxelization_parity = 3 * int64 + bool_
    edt = bool_ + float32 + float64
    return max(voxelization_chunks, voxelization_parity, edt)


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
# One benchmark case (runs in a child process)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseSpec:
    """What to benchmark: a T0 solid or a mesh file, at one voxel size."""

    label: str
    voxel_m: float
    t0_solid: str | None = None
    t0_size_m: float = 0.0
    mesh_path: str | None = None
    mesh_unit: str = "mm"
    threads: int = 1


def _max_rss_bytes() -> int | None:
    """Peak resident set size of this process, or ``None`` where it is unavailable."""
    if sys.platform == "win32":
        return None
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports kibibytes, macOS bytes.
    return int(rss) if sys.platform == "darwin" else int(rss) * 1024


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
    raise ValueError(f"unknown T0 solid {name!r}; choose from {T0_SOLIDS}")


def run_case(spec: CaseSpec) -> dict[str, Any]:
    """Voxelize and transform one case and return the measurements."""
    from mrfoundry.analysis.edt_field import distance_field_m
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.mesh import Alignment, layout_voxel_grid, voxelize
    from mrfoundry.workflow import import_casting_model

    if spec.t0_solid is not None:
        mesh = _t0_mesh(spec.t0_solid, spec.t0_size_m)
    elif spec.mesh_path is not None:
        registry = build_reader_registry()
        mesh = import_casting_model(spec.mesh_path, spec.mesh_unit, registry=registry).mesh
    else:
        raise ValueError("a case needs a T0 solid or a mesh path")

    baseline_rss = _max_rss_bytes()
    tracemalloc.start()
    try:
        t_start = time.perf_counter()
        # The plain layout and the fill alone, without the thinnest-wall check of
        # generate_voxel_grid, so the time is that of the voxelization itself.
        layout = layout_voxel_grid(
            mesh.bounds_m, spec.voxel_m, Alignment.none(), padding_voxels=PADDING_VOXELS
        )
        grid = voxelize(mesh, layout)
        t_voxelized = time.perf_counter()
        field = distance_field_m(grid, parallel=spec.threads).values_m
        t_done = time.perf_counter()
        _, traced_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    nx, ny, nz = (int(v) for v in grid.mask.shape)
    return {
        "grid_shape": [nx, ny, nz],
        "voxels": nx * ny * nz,
        "inside_voxels": int(np.count_nonzero(grid.mask)),
        "max_distance_m": float(field.max()),
        "voxelize_s": t_voxelized - t_start,
        "edt_s": t_done - t_voxelized,
        "tracemalloc_peak_bytes": int(traced_peak),
        "baseline_rss_bytes": baseline_rss,
        "max_rss_bytes": _max_rss_bytes(),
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


def evaluate(result: dict[str, Any], max_seconds: float, max_memory_gb: float) -> dict[str, Any]:
    """Add the total time, the memory used for the check and the pass/fail verdict."""
    if "error" in result:
        return {**result, "passed": False}
    total_s = float(result["voxelize_s"]) + float(result["edt_s"])
    peaks = [result["tracemalloc_peak_bytes"], result["max_rss_bytes"]]
    memory_bytes = max(int(p) for p in peaks if p is not None)
    passed = total_s <= max_seconds and memory_bytes <= max_memory_gb * BYTES_PER_GB
    # Memory attributable to the case: the RSS growth over the baseline, or the traced peak.
    case_bytes = int(result["tracemalloc_peak_bytes"])
    if result["max_rss_bytes"] is not None and result["baseline_rss_bytes"] is not None:
        case_bytes = max(
            case_bytes, int(result["max_rss_bytes"]) - int(result["baseline_rss_bytes"])
        )
    return {
        **result,
        "total_s": total_s,
        "memory_checked_bytes": memory_bytes,
        "bytes_per_voxel": case_bytes / int(result["voxels"]),
        "passed": passed,
    }


def _gb(value: float | None) -> str:
    return "n/a" if value is None else f"{value / BYTES_PER_GB:.2f}"


def results_table(rows: Sequence[dict[str, Any]]) -> str:
    """Format the evaluated results as a Markdown table."""
    header = (
        "| case | voxel [mm] | grid | voxels | voxelize [s] | EDT [s] | total [s] "
        "| tracemalloc peak [GB] | max RSS [GB] | B/voxel | result |"
    )
    lines = [header, "|" + "---|" * 11]
    for row in rows:
        voxel_mm = f"{m_to_mm(row['voxel_m']):g}"
        if "error" in row:
            lines.append(f"| {row['label']} | {voxel_mm} | | | | | | | | | FAIL ({row['error']}) |")
            continue
        shape = "x".join(str(n) for n in row["grid_shape"])
        lines.append(
            f"| {row['label']} | {voxel_mm} | {shape} | {row['voxels']:.3e} "
            f"| {row['voxelize_s']:.2f} | {row['edt_s']:.2f} | {row['total_s']:.2f} "
            f"| {_gb(row['tracemalloc_peak_bytes'])} | {_gb(row['max_rss_bytes'])} "
            f"| {row['bytes_per_voxel']:.1f} | {'PASS' if row['passed'] else 'FAIL'} |"
        )
    return "\n".join(lines)


def estimate_table(
    bbox_mm: Sequence[float], voxel_mm: Sequence[float], max_memory_gb: float
) -> str:
    """Markdown table with the voxel count and memory estimate for a bounding box."""
    per_voxel = estimated_bytes_per_voxel()
    bbox_text = " x ".join(f"{v:g}" for v in bbox_mm)
    lines = [
        f"Estimate for a {bbox_text} mm bounding box (not allocated; about {per_voxel} B/voxel, "
        "a lower bound for the current pipeline):",
        "",
        "| voxel [mm] | grid | voxels | estimated memory [GB] | within memory threshold |",
        "|---|---|---|---|---|",
    ]
    for v_mm in voxel_mm:
        shape, count = estimate_grid([mm_to_m(e) for e in bbox_mm], mm_to_m(v_mm))
        memory = count * per_voxel
        ok = memory <= max_memory_gb * BYTES_PER_GB
        lines.append(
            f"| {v_mm:g} | {'x'.join(str(n) for n in shape)} | {count:.3e} "
            f"| {_gb(memory)} | {'yes' if ok else 'no'} |"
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
        description="Benchmark voxelization and EDT time and memory (ADR 0001 thresholds).",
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
    parser.add_argument("--threads", type=int, default=1, help="threads for the edt package")
    parser.add_argument(
        "--max-seconds",
        type=_positive,
        default=DEFAULT_MAX_SECONDS,
        help="ADR 0001 decision threshold for voxelization + EDT time",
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


def build_specs(args: argparse.Namespace) -> list[CaseSpec]:
    specs: list[CaseSpec] = []
    for v_mm in args.voxel_mm:
        voxel_m = mm_to_m(v_mm)
        if args.t0:
            for name in args.t0_solids:
                specs.append(
                    CaseSpec(
                        label=f"T0 {name} {args.t0_size_mm:g} mm",
                        voxel_m=voxel_m,
                        t0_solid=name,
                        t0_size_m=mm_to_m(args.t0_size_mm),
                        threads=args.threads,
                    )
                )
        for path in args.meshes:
            specs.append(
                CaseSpec(
                    label=path.name,
                    voxel_m=voxel_m,
                    mesh_path=str(path),
                    mesh_unit=args.mesh_unit,
                    threads=args.threads,
                )
            )
    return specs


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.threads < 1:
        raise SystemExit("--threads must be at least 1")
    missing = [str(p) for p in args.meshes if not p.is_file()]
    if missing:
        raise SystemExit(f"mesh file(s) not found: {', '.join(missing)}")

    rows: list[dict[str, Any]] = []
    for spec in build_specs(args):
        print(f"running {spec.label} at {m_to_mm(spec.voxel_m):g} mm ...", file=sys.stderr)
        result = evaluate(_run_isolated(spec), args.max_seconds, args.max_memory_gb)
        rows.append({**asdict(spec), **result})

    print(
        f"Thresholds (ADR 0001): voxelization + EDT <= {args.max_seconds:g} s, "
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
            "estimate_bbox_mm": list(args.estimate_bbox_mm),
            "cases": rows,
        }
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
