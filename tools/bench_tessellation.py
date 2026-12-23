"""Measure how far the mesh from STEP tessellation is from the exact B-rep solid.

Usage::

    uv run python tools/bench_tessellation.py [--cases cylinder sphere tube_r100_w4 ...]
        [--tolerances 0.001 0.0003 0.0001] [--out results.json] [--markdown]

For every case (solids of the T0 set, the PLACEHOLDER T1 and T4 parts, and thin-walled
tubes, see :data:`CASES`) and every relative linear deflection the tool

1. builds the exact B-rep solid with ``mrfoundry.cad`` and writes it to a temporary STEP
   file;
2. reads the file back with :class:`mrfoundry.cad.StepReader` (the path ``mrf import`` and the
   desktop app take; ``relative_linear_deflection`` as given, the angular deflection at its
   default), and times the whole ``read``: STEP parse, tessellation, merging of vertices,
   cleanup and the mesh checks;
3. compares the surface mesh with the B-rep: volume and area against ``volume_m3(shape)`` and
   ``area_m2(shape)``, and for the tubes the smallest wall thickness of the mesh against
   the exact wall ``outer radius - inner radius``.

The wall thickness of the mesh is the smallest distance between a triangle of the outer wall
and a vertex of the inner wall, or the other way round (:func:`min_wall_thickness_m`). The
tube is a prism along z, so its walls are parallel to z and this vertex-to-triangle distance
is the smallest distance between the two meshed surfaces. Triangles of the end caps are left
out.

The first tolerance in the default list is ``DEFAULT_RELATIVE_LINEAR_DEFLECTION`` of
``step_reader.py`` (read from there, not copied); the finer values are measurement settings.
Nothing here changes a default or a threshold, and nothing is validated: the dimensions of
the cases are test geometry, not physical constants. The T1 and T4 parts are PLACEHOLDERs.
The tool reports numbers only.

An ``--out`` whose folder is missing or not a folder, or that is a directory, ends with exit
code 2 before any case runs.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepReader, area_m2, make_t0_solid, volume_m3, write_step
from mrfoundry.cad.placeholder_parts import make_placeholder_solid
from mrfoundry.cad.step_reader import DEFAULT_RELATIVE_LINEAR_DEFLECTION
from mrfoundry.core.units import mm_to_m
from mrfoundry.geometry import t0

__all__ = [
    "CASES",
    "CaseResult",
    "TubeSpec",
    "default_tolerances",
    "measure_case",
    "min_wall_thickness_m",
    "point_triangle_distances_m",
    "render_markdown",
]

SIZE_MM = 100.0
"""Characteristic size of the T0 cylinder and sphere (diameter). A measurement setting, the
same as ``SIZE_MM`` in ``tools/make_t0_models.py``."""

FINER_RELATIVE_TOLERANCES = (3e-4, 1e-4)
"""The two finer relative deflections that follow the default. Measurement settings."""

_RADIUS_MATCH_RTOL = 1e-6
"""A mesh vertex belongs to a tube wall when its distance from the axis matches the wall radius
to this fraction of the wall thickness (OCCT places edge and surface nodes on the surface)."""

_DISTANCE_CHUNK = 2_000_000
"""Largest number of (point, triangle) pairs evaluated at once, to bound the memory."""


@dataclass(frozen=True)
class TubeSpec:
    """A thin-walled tube along z: outer and inner radius and the height, in meters."""

    outer_radius_m: float
    inner_radius_m: float
    height_m: float

    @property
    def wall_m(self) -> float:
        """The exact wall thickness."""
        return self.outer_radius_m - self.inner_radius_m


def make_tube(spec: TubeSpec) -> TopoDS_Shape:
    """The exact B-rep solid of a tube: an outer cylinder minus an inner one (meters)."""
    axis = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    outer = BRepPrimAPI_MakeCylinder(axis, spec.outer_radius_m, spec.height_m).Shape()
    inner = BRepPrimAPI_MakeCylinder(axis, spec.inner_radius_m, spec.height_m).Shape()
    cut = BRepAlgoAPI_Cut(outer, inner)
    if not cut.IsDone():
        raise RuntimeError("OCCT could not cut the tube bore")
    return cut.Shape()


def _tube(outer_radius_mm: float, wall_mm: float, height_mm: float) -> TubeSpec:
    return TubeSpec(
        mm_to_m(outer_radius_mm), mm_to_m(outer_radius_mm - wall_mm), mm_to_m(height_mm)
    )


_SIZE_M = mm_to_m(SIZE_MM)

CASES: dict[str, tuple[Callable[[], TopoDS_Shape], TubeSpec | None]] = {
    "cylinder": (lambda: make_t0_solid(t0.cylinder(_SIZE_M / 2, _SIZE_M)), None),
    "sphere": (lambda: make_t0_solid(t0.sphere(_SIZE_M / 2)), None),
    "t1": (lambda: make_placeholder_solid("t1"), None),
    "t4": (lambda: make_placeholder_solid("t4"), None),
    # Outer radius 100 mm, wall 4 mm, height 600 mm: the tube of review issue #240 point 8.
    "tube_r100_w4": (lambda: make_tube(_tube(100.0, 4.0, 600.0)), _tube(100.0, 4.0, 600.0)),
    # Outer radius 250 mm, wall 5 mm, height 600 mm (height chosen here).
    "tube_r250_w5": (lambda: make_tube(_tube(250.0, 5.0, 600.0)), _tube(250.0, 5.0, 600.0)),
}
"""Case name -> (builder of the exact solid in meters, tube geometry or ``None``)."""


def default_tolerances() -> tuple[float, ...]:
    """The default relative deflection of the STEP reader followed by the finer ones."""
    return (DEFAULT_RELATIVE_LINEAR_DEFLECTION, *FINER_RELATIVE_TOLERANCES)


def point_triangle_distances_m(
    points: NDArray[np.float64], triangles: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Distance of every point to its nearest triangle, shape ``(len(points),)``.

    Closest point on a triangle after Ericson, "Real-Time Collision Detection", section
    5.1.5, evaluated for all pairs in chunks.

    Args:
        points: Shape ``(n, 3)``.
        triangles: Corner coordinates, shape ``(m, 3, 3)``.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    tri = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    best = np.full(len(pts), np.inf)
    step = max(1, _DISTANCE_CHUNK // max(1, len(tri)))
    for start in range(0, len(pts), step):
        chunk = pts[start : start + step]
        best[start : start + step] = _closest_distance(chunk, tri).min(axis=1)
    return best


def _closest_distance(p: NDArray[np.float64], tri: NDArray[np.float64]) -> NDArray[np.float64]:
    """Distance matrix ``(len(p), len(tri))`` from points to triangles."""
    a = tri[None, :, 0, :]
    b = tri[None, :, 1, :]
    c = tri[None, :, 2, :]
    pp = p[:, None, :]
    ab, ac, ap = b - a, c - a, pp - a
    d1 = np.einsum("ijk,ijk->ij", ab, ap)
    d2 = np.einsum("ijk,ijk->ij", ac, ap)
    bp = pp - b
    d3 = np.einsum("ijk,ijk->ij", ab, bp)
    d4 = np.einsum("ijk,ijk->ij", ac, bp)
    cp = pp - c
    d5 = np.einsum("ijk,ijk->ij", ab, cp)
    d6 = np.einsum("ijk,ijk->ij", ac, cp)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    with np.errstate(divide="ignore", invalid="ignore"):
        # Interior of the face (the general case); the branches below override it.
        denom = va + vb + vc
        v_face = vb / denom
        w_face = vc / denom
        q = a + ab * v_face[..., None] + ac * w_face[..., None]
        # Edge AB, BC, CA.
        t_ab = d1 / (d1 - d3)
        q_ab = a + ab * t_ab[..., None]
        t_bc = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        q_bc = b + (c - b) * t_bc[..., None]
        t_ca = d2 / (d2 - d6)
        q_ca = a + ac * t_ca[..., None]
    # Vertex regions first, then edge regions, then the face (later assignments win, so the
    # order below is the reverse of Ericson's early returns).
    out = q.copy()
    m = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    out = np.where(m[..., None], q_bc, out)
    m = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    out = np.where(m[..., None], q_ca, out)
    m = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    out = np.where(m[..., None], q_ab, out)
    m = (d6 >= 0.0) & (d5 <= d6)
    out = np.where(m[..., None], np.broadcast_to(c, out.shape), out)
    m = (d3 >= 0.0) & (d4 <= d3)
    out = np.where(m[..., None], np.broadcast_to(b, out.shape), out)
    m = (d1 <= 0.0) & (d2 <= 0.0)
    out = np.where(m[..., None], np.broadcast_to(a, out.shape), out)
    return np.asarray(np.linalg.norm(pp - out, axis=2), dtype=np.float64)


def min_wall_thickness_m(
    vertices_m: NDArray[np.float64], faces: NDArray[np.int64], spec: TubeSpec
) -> float:
    """Smallest distance between the outer and the inner wall of a tube mesh, in meters.

    Triangles whose three corners all lie at the outer (inner) radius from the z axis belong
    to the outer (inner) wall; the end caps are ignored. The result is the smaller of the
    distances from the inner-wall vertices to the outer-wall triangles and from the
    outer-wall vertices to the inner-wall triangles.

    Raises:
        ValueError: The mesh has no triangle on one of the walls.
    """
    radius = np.hypot(vertices_m[:, 0], vertices_m[:, 1])
    tolerance = _RADIUS_MATCH_RTOL * spec.wall_m
    on_outer = np.abs(radius - spec.outer_radius_m) <= tolerance
    on_inner = np.abs(radius - spec.inner_radius_m) <= tolerance
    outer_faces = faces[on_outer[faces].all(axis=1)]
    inner_faces = faces[on_inner[faces].all(axis=1)]
    if len(outer_faces) == 0 or len(inner_faces) == 0:
        raise ValueError("the mesh has no triangle on the outer or the inner wall")
    inner_points = vertices_m[np.unique(inner_faces)]
    outer_points = vertices_m[np.unique(outer_faces)]
    to_outer = point_triangle_distances_m(inner_points, vertices_m[outer_faces]).min()
    to_inner = point_triangle_distances_m(outer_points, vertices_m[inner_faces]).min()
    return float(min(to_outer, to_inner))


@dataclass(frozen=True)
class CaseResult:
    """Measured values of one case at one relative deflection (SI units)."""

    case: str
    relative_linear_deflection: float
    linear_deflection_m: float
    triangles: int
    time_s: float
    watertight: bool
    exact_volume_m3: float
    mesh_volume_m3: float
    volume_deviation_percent: float
    exact_area_m2: float
    mesh_area_m2: float
    area_deviation_percent: float
    exact_wall_m: float | None
    mesh_min_wall_m: float | None
    wall_deviation_percent: float | None


def _percent(measured: float, exact: float) -> float:
    return (measured - exact) / exact * 100.0


def measure_case(name: str, relative_linear_deflection: float, work_dir: Path) -> CaseResult:
    """Measure case ``name`` at one relative deflection; ``work_dir`` holds the STEP file.

    Raises:
        KeyError: ``name`` is not in :data:`CASES`.
    """
    build, tube = CASES[name]
    shape = build()
    exact_volume = volume_m3(shape)
    exact_area = area_m2(shape)
    path = work_dir / f"{name}.step"
    write_step(shape, path, "AP214", verify=True)
    reader = StepReader(relative_linear_deflection=relative_linear_deflection)
    started = time.perf_counter()
    result = reader.read(path, None)
    elapsed = time.perf_counter() - started
    mesh = result.mesh
    mesh_volume = mesh.volume_m3
    mesh_area = mesh.area_m2
    exact_wall = mesh_wall = wall_dev = None
    if tube is not None:
        exact_wall = tube.wall_m
        mesh_wall = min_wall_thickness_m(mesh.vertices_m, mesh.faces, tube)
        wall_dev = _percent(mesh_wall, exact_wall)
    return CaseResult(
        case=name,
        relative_linear_deflection=relative_linear_deflection,
        linear_deflection_m=float(str(result.parameters["linear_deflection_m"])),
        triangles=len(mesh.faces),
        time_s=elapsed,
        watertight=mesh.is_watertight,
        exact_volume_m3=exact_volume,
        mesh_volume_m3=mesh_volume,
        volume_deviation_percent=_percent(mesh_volume, exact_volume),
        exact_area_m2=exact_area,
        mesh_area_m2=mesh_area,
        area_deviation_percent=_percent(mesh_area, exact_area),
        exact_wall_m=exact_wall,
        mesh_min_wall_m=mesh_wall,
        wall_deviation_percent=wall_dev,
    )


def run(cases: Sequence[str], tolerances: Sequence[float]) -> list[CaseResult]:
    """Measure every case at every tolerance."""
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="bench_tessellation_") as tmp:
        for name in cases:
            for tolerance in tolerances:
                results.append(measure_case(name, tolerance, Path(tmp)))
    return results


def render_markdown(results: Sequence[CaseResult]) -> str:
    """The results as a Markdown table."""
    lines = [
        "| case | rel. deflection | deflection mm | triangles | time s | volume dev % | "
        "area dev % | exact wall mm | mesh min wall mm | wall dev % |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        wall = ("", "", "")
        if r.exact_wall_m is not None and r.mesh_min_wall_m is not None:
            wall = (
                f"{r.exact_wall_m * 1e3:.3f}",
                f"{r.mesh_min_wall_m * 1e3:.3f}",
                f"{r.wall_deviation_percent:+.2f}",
            )
        lines.append(
            f"| {r.case} | {r.relative_linear_deflection:g} | {r.linear_deflection_m * 1e3:.4f} "
            f"| {r.triangles} | {r.time_s:.3f} | {r.volume_deviation_percent:+.3f} "
            f"| {r.area_deviation_percent:+.3f} | {wall[0]} | {wall[1]} | {wall[2]} |"
        )
    return "\n".join(lines)


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parent,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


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


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--cases", nargs="+", choices=list(CASES), default=list(CASES))
    parser.add_argument(
        "--tolerances",
        nargs="+",
        type=float,
        default=list(default_tolerances()),
        help="relative linear deflections (fraction of the bounding-box diagonal)",
    )
    parser.add_argument("--out", type=Path, help="also write the results as JSON")
    parser.add_argument("--markdown", action="store_true", help="print a Markdown table")
    args = parser.parse_args(argv)
    for value in args.tolerances:
        if not (math.isfinite(value) and value > 0.0):
            parser.error(f"a tolerance must be positive and finite, got {value!r}")
    _check_out(parser, args.out)

    results = run(args.cases, args.tolerances)
    meta = {
        "commit": _git_commit(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "processor": platform.processor(),
        "default_relative_linear_deflection": DEFAULT_RELATIVE_LINEAR_DEFLECTION,
    }
    if args.out is not None:
        args.out.write_text(
            json.dumps({"meta": meta, "results": [asdict(r) for r in results]}, indent=2),
            encoding="utf-8",
        )
    print(render_markdown(results) if args.markdown else json.dumps(meta, indent=2))
    if not args.markdown:
        for r in results:
            print(json.dumps(asdict(r)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
