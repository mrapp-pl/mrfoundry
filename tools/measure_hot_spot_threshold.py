"""Missed and false hot spots by prominence threshold, on solids with known hot spots.

Usage::

    uv run python tools/measure_hot_spot_threshold.py run {solids,bare,necks,uneven,search,cases}
        --out FILE [--part 1/3]
    uv run python tools/measure_hot_spot_threshold.py report FILE [FILE ...]

``run`` writes one JSON line per run, ``report`` prints the tables of
``docs/measurements/hot-spot-threshold.md`` from those files. The sets:

* ``solids``: 14 solids (:func:`solids`) on 4, 6, 8 and 12 voxels per wall, along the grid,
  slightly tilted and freely turned, with a random offset to the grid; ``bare`` is the same on
  the field of a bare grid;
* ``necks``: two equal cubes joined by a thinner bar, by the true prominence;
* ``uneven``: the solids on voxels with unequal edges;
* ``search``: a search for the largest spurious prominence on plates, bars and cylinders. It has
  its own distance field, from the planes of the faces, and repeats the worst case with the field
  of the analysis;
* ``cases``: a slender cylinder that leaves the grid axis by one voxel diagonal.

All solids are fictitious. The random numbers have fixed seeds. The prominence of every maximum is
read once with a threshold near zero; whether a threshold and a warning fraction report, miss or
warn follows from it. For the constants of the program the result is compared with that of
:func:`mrfoundry.analysis.hot_spots.find_hot_spots` with its default threshold.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from numpy.typing import NDArray
from scipy.optimize import differential_evolution
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import (
    BARE_GRID_MIN_PROMINENCE_DIAGONALS,
    BARE_GRID_UNRESOLVED_PROMINENCE_FRACTION,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    SURFACE_MIN_PROMINENCE_DIAGONALS,
    SURFACE_UNRESOLVED_PROMINENCE_FRACTION,
    find_hot_spots,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import Alignment, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.alignment import AXES, PlanePlacement, ReferencePlane

Array = NDArray[np.float64]

WALL_M = 0.012
"""Wall thickness of the solids. A setting: the results depend on voxels per wall only."""

NEAR_ZERO_DIAGONALS = 0.04
"""Threshold of the run that reads the prominences, in voxel diagonals. A setting."""

UNEVEN_RATIOS = ((1.0, 1.0, 0.5), (1.0, 0.6, 1.4))
NECK_PROMINENCES = (0.05, 0.08, 0.12, 0.16, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5)
"""True prominence of the necks, in wall thicknesses."""

SETTINGS = (
    (BARE_GRID_MIN_PROMINENCE_DIAGONALS, BARE_GRID_UNRESOLVED_PROMINENCE_FRACTION),
    (SURFACE_MIN_PROMINENCE_DIAGONALS, 0.5),
    (SURFACE_MIN_PROMINENCE_DIAGONALS, 0.75),
    (SURFACE_MIN_PROMINENCE_DIAGONALS, SURFACE_UNRESOLVED_PROMINENCE_FRACTION),
)
"""Pairs of threshold (voxel diagonals) and warning fraction that the report compares."""

_POSES = (("aligned", 3), ("tilted", 4), ("turned", 5))
_SEARCH_SHAPES = ("plate", "bar", "cylinder")
_SEARCH_GENERATIONS = 25
_SEARCH_POPULATION = 8


@dataclass(frozen=True)
class HotSpotTruth:
    """A true hot spot: points of its flat top, its radius and prominence (``None``: highest)."""

    points_m: Array
    radius_m: float
    prominence_m: float | None


@dataclass(frozen=True)
class Solid:
    """A closed triangle mesh with its true hot spots."""

    vertices_m: Array
    faces: NDArray[np.int64]
    truths: tuple[HotSpotTruth, ...]


def _truth(
    ranges: Sequence[tuple[float, float]], radius: float, prominence: float | None = None
) -> HotSpotTruth:
    """The top as a box of points; all arguments in wall thicknesses."""
    step = 0.02
    axes = [np.linspace(a, b, round((b - a) / step) + 1) for a, b in ranges]
    points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    return HotSpotTruth(
        points * WALL_M, radius * WALL_M, None if prominence is None else prominence * WALL_M
    )


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> Any:
    def scaled(corner: tuple[float, float, float]) -> tuple[float, float, float]:
        return (corner[0] * WALL_M, corner[1] * WALL_M, corner[2] * WALL_M)

    return t0.boxes_union_mesh(tuple((scaled(low), scaled(high)) for low, high in boxes))


def _solid(mesh: Any, *truths: HotSpotTruth) -> Solid:
    return Solid(np.asarray(mesh.vertices, float), np.asarray(mesh.faces, np.int64), truths)


def solids() -> dict[str, Solid]:
    """The solids of the sets ``solids``, ``bare`` and ``uneven``, by name.

    The last three have a junction beside a section twice as thick (issue #2208).
    """
    half_diagonal = math.sqrt(0.75)  # a sphere of radius 1 against the edges of a 1 x 1 opening
    r_l = 2 - math.sqrt(2)
    r_x = math.sqrt(0.5)
    r_t = 0.625
    sections = 128
    cylinder = t0.cylinder(0.5 * WALL_M, 8 * WALL_M, sections=sections).mesh.to_trimesh()
    center = cylinder.bounds.mean(axis=0) / WALL_M
    axis = [(float(c), float(c)) for c in center]
    long = int(np.argmax(np.ptp(cylinder.bounds, axis=0)))
    axis[long] = (float(center[long]) - 3.5, float(center[long]) + 3.5)
    sphere = trimesh.creation.icosphere(4, radius=WALL_M)
    inner = float(np.abs(np.einsum("ij,ij->i", sphere.face_normals, sphere.triangles_center)).min())
    boss = (((0, 0, 0), (10, 1, 5)), ((0, 0, 0), (2, 2, 5)))
    boss_top = _truth([(1, 1), (1, 1), (1, 4)], 1)
    slope = math.atan(0.05)
    r_taper = math.cos(slope) / (1 + math.sin(slope))
    taper_side = [(0, -1), (10, -0.5), (10, 0.5), (0, 1)]
    taper = trimesh.convex.convex_hull(
        np.array([(x, y, z) for x, y in taper_side for z in (0, 5)]) * WALL_M
    )
    return {
        "plate": _solid(
            _boxes(((0, 0, 0), (10, 10, 1))), _truth([(0.5, 9.5), (0.5, 9.5), (0.5, 0.5)], 0.5)
        ),
        "bar": _solid(
            _boxes(((0, 0, 0), (10, 1, 1))), _truth([(0.5, 9.5), (0.5, 0.5), (0.5, 0.5)], 0.5)
        ),
        "cylinder": _solid(cylinder, _truth(axis, 0.5 * math.cos(math.pi / sections))),
        "sphere": _solid(sphere, _truth([(0, 0)] * 3, inner / WALL_M)),
        "L junction": _solid(
            _boxes(((0, 0, 0), (6, 1, 5)), ((0, 0, 0), (1, 6, 5))),
            _truth([(r_l, r_l), (r_l, r_l), (r_l, 5 - r_l)], r_l),
        ),
        "T junction": _solid(
            _boxes(((-4, 0, 0), (4, 1, 5)), ((-0.5, 0, 0), (0.5, 5, 5))),
            _truth([(0, 0), (r_t, r_t), (r_t, 5 - r_t)], r_t),
        ),
        "X junction": _solid(
            _boxes(((-4, -0.5, 0), (4, 0.5, 5)), ((-0.5, -4, 0), (0.5, 4, 5))),
            _truth([(0, 0), (0, 0), (r_x, 5 - r_x)], r_x),
        ),
        "stepped bar": _solid(
            _boxes(((0, -1, -1), (5, 1, 1)), ((5, -0.5, -0.5), (11, 0.5, 0.5))),
            _truth([(1, 5 - half_diagonal), (0, 0), (0, 0)], 1),
        ),
        "dumbbell": _solid(
            _boxes(
                ((0, -1, -1), (2, 1, 1)),
                ((2, -0.5, -0.5), (6, 0.5, 0.5)),
                ((6, -1, -1), (8, 1, 1)),
            ),
            _truth([(1, 2 - half_diagonal), (0, 0), (0, 0)], 1),
            _truth([(6 + half_diagonal, 7), (0, 0), (0, 0)], 1, 0.5),
        ),
        "hub with rim": _hub_with_rim(half_diagonal),
        "taper": _solid(
            taper, _truth([(r_taper, r_taper), (0, 0), (r_taper, 5 - r_taper)], r_taper)
        ),
        "boss + T": _solid(
            _boxes(*boss, ((7, 0, 0), (8, 5, 5))),
            boss_top,
            _truth([(7.5, 7.5), (r_t, r_t), (r_t, 5 - r_t)], r_t, r_t - 0.5),
        ),
        "boss + L": _solid(
            _boxes(*boss, ((9, 0, 0), (10, 5, 5))),
            boss_top,
            _truth([(10 - r_l, 10 - r_l), (r_l, r_l), (r_l, 5 - r_l)], r_l, r_l - 0.5),
        ),
        "boss + X": _solid(
            _boxes(*boss, ((6.5, -4, 0), (7.5, 5, 5))),
            boss_top,
            _truth([(7, 7), (0.5, 0.5), (r_x, 5 - r_x)], r_x, r_x - 0.5),
        ),
    }


def _hub_with_rim(half_diagonal: float) -> Solid:
    """A hub of radius 1.5 and height 2.5 joined to a rim of 2 x 2 by a web of thickness 1."""
    profile = [(0, -1.25), (1.5, -1.25), (1.5, -0.5), (4, -0.5), (4, -1), (6, -1)]
    profile += [(r, -z) for r, z in reversed(profile)]
    solid = trimesh.creation.revolve(np.array(profile, float) * WALL_M, sections=96)
    solid.merge_vertices()
    if solid.volume < 0:
        solid.invert()
    angle = np.linspace(0, 2 * np.pi, 1500, endpoint=False)

    def ring(radius: float) -> Array:
        circle = np.c_[np.cos(angle), np.sin(angle), 0 * angle]
        return np.asarray(circle * radius * WALL_M, dtype=np.float64)

    # The largest sphere of the hub touches its end faces; the web opening limits its way out.
    reach = 1.5 - math.sqrt(1.25**2 - 0.5**2)
    disc = np.concatenate([ring(r) for r in np.linspace(0, reach, 8)])
    rim = np.concatenate([ring(r) for r in np.linspace(4 + half_diagonal, 5, 4)])
    return _solid(
        solid,
        HotSpotTruth(disc, 1.25 * WALL_M, None),
        HotSpotTruth(rim, WALL_M, 0.5 * WALL_M),
    )


def neck_pair(prominence: float) -> Solid:
    """Two cubes of edge 2 joined by a square bar; ``prominence`` in wall thicknesses."""
    b = 1 - prominence
    e = math.sqrt(1 - b * b)
    return _solid(
        _boxes(((0, -1, -1), (2, 1, 1)), ((2, -b, -b), (6, b, b)), ((6, -1, -1), (8, 1, 1))),
        _truth([(1, max(1.0, 2 - e)), (0, 0), (0, 0)], 1),
        _truth([(min(7.0, 6 + e), 7), (0, 0), (0, 0)], 1, prominence),
    )


def _field(
    vertices_m: Array, faces: Any, spacing_m: Array, plane_m: Array, *, bare: bool = False
) -> DistanceField:
    """The field of the analysis, on a grid with voxel faces at ``plane_m``."""
    planes = tuple(
        ReferencePlane(axis, axis, float(at), PlanePlacement.VOXEL_FACES)
        for axis, at in zip(AXES, plane_m, strict=True)
    )
    mesh = SurfaceMesh.from_arrays(vertices_m, faces, merge_vertices=False)
    alignment = Alignment(planes=planes, bounding_box=False)
    generated = generate_voxel_grid(mesh, spacing_m, alignment=alignment)
    return distance_field_m(generated.grid if bare else generated)


def prominences(field: DistanceField, threshold_diagonals: float) -> list[tuple[Any, float]]:
    """Position and prominence in voxel diagonals (``inf``: the highest) of every maximum."""
    diagonal = math.hypot(*field.grid.spacing_m)
    found = find_hot_spots(field, min_prominence_m=threshold_diagonals * diagonal)
    return [
        (s.position_m, math.inf if s.prominence_m is None else s.prominence_m / diagonal)
        for s in found.hot_spots
    ]


def measure(
    solid: Solid, pose: Array, spacing_m: Array, offset: Array, bare: bool
) -> dict[str, Any]:
    """One run: the prominence of each true hot spot on the grid (0: no maximum) and the others."""
    vertices = solid.vertices_m @ pose.T
    plane = vertices.min(axis=0) + offset * spacing_m
    field = _field(vertices, solid.faces, spacing_m, plane, bare=bare)
    diagonal = math.hypot(*field.grid.spacing_m)
    trees = [cKDTree(t.points_m @ pose.T) for t in solid.truths]
    real = [0.0] * len(trees)
    spurious: list[float] = []
    for position, prominence in prominences(field, NEAR_ZERO_DIAGONALS):
        ways = [
            tree.query(position)[0] / t.radius_m
            for tree, t in zip(trees, solid.truths, strict=True)
        ]
        nearest = int(np.argmin(ways))
        if ways[nearest] >= 1:  # outside the largest sphere of every true hot spot
            spurious.append(prominence)
        elif prominence > real[nearest]:
            spurious += [real[nearest]] if real[nearest] else []
            real[nearest] = prominence
        else:
            spurious.append(prominence)
    record = {
        "reference": field.reference.value,
        "true": [
            None if t.prominence_m is None else t.prominence_m / diagonal for t in solid.truths
        ],
        "real": [_plain(p) for p in real],
        "spurious": [_plain(p) for p in sorted(spurious, reverse=True)],
    }
    default = find_hot_spots(field)
    warned = any(w.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY for w in default.warnings)
    exact = field.reference is DistanceReference.SURFACE
    verdict = judge(record, *(SETTINGS[-1] if exact else SETTINGS[0]))
    if (len(default.hot_spots), warned) != (verdict.reported, verdict.warned):
        raise RuntimeError("find_hot_spots does not give what the prominences say")
    return record


def _plain(prominence: float) -> float | str:
    return "highest" if math.isinf(prominence) else round(prominence, 6)


def _number(value: float | str) -> float:
    return math.inf if value == "highest" else float(value)


@dataclass(frozen=True)
class Verdict:
    """What a threshold and a warning fraction make of one run."""

    reported: int
    missed: int
    false: int
    warned: bool


def judge(record: dict[str, Any], threshold: float, fraction: float) -> Verdict:
    """Apply a threshold (voxel diagonals) and a warning fraction to a record of :func:`measure`."""
    real = [_number(p) for p in record["real"]]
    spurious = [_number(p) for p in record["spurious"]]
    found = sum(p > threshold for p in real)
    false = sum(p > threshold for p in spurious)
    warned = any(fraction * threshold < p <= threshold for p in real + spurious)
    return Verdict(found + false, len(real) - found, false, warned)


def _pose(kind: str, rng: np.random.Generator) -> Array:
    if kind == "aligned":
        return np.eye(3)
    if kind == "tilted":
        rotation = Rotation.from_euler("xyz", rng.uniform(-3, 3, 3), degrees=True)
    else:
        rotation = Rotation.random(random_state=rng)
    return np.asarray(rotation.as_matrix(), dtype=np.float64)


def grid_runs(name: str) -> Iterator[Callable[[], dict[str, Any]]]:
    """The runs of the sets with known hot spots, as functions without arguments."""
    per_wall: tuple[int, ...]
    if name == "necks":
        cases = {f"neck {p:g}": neck_pair(p) for p in NECK_PROMINENCES}
        per_wall, poses = (4, 8), tuple((kind, 8) for kind, _ in _POSES)
    else:
        cases = solids()
        per_wall, poses = (4, 6, 8, 12), _POSES
    ratios: tuple[tuple[float, float, float], ...] = ((1.0, 1.0, 1.0),)
    if name == "uneven":
        per_wall, poses, ratios = (4, 6), (("tilted", 6), ("turned", 6)), UNEVEN_RATIOS
    for label, solid in cases.items():
        for voxels in per_wall:
            for ratio in ratios:
                for kind, count in poses:
                    for seed in range(count):

                        def run(
                            label: str = label,
                            solid: Solid = solid,
                            voxels: int = voxels,
                            ratio: tuple[float, float, float] = ratio,
                            kind: str = kind,
                            seed: int = seed,
                        ) -> dict[str, Any]:
                            rng = np.random.default_rng([voxels, seed])
                            pose = _pose(kind, rng)
                            edges = np.asarray(ratio) * WALL_M / voxels
                            head = {"set": name, "solid": label, "voxels": voxels}
                            head |= {"ratio": ratio, "pose": kind, "seed": seed}
                            return head | measure(solid, pose, edges, rng.random(3), name == "bare")

                        yield run


def convex_field(points: Array, spacing: Array, center: Array) -> DistanceField:
    """The distance to the surface of a convex hull, as the smallest distance to a face plane.

    Independent of the distance query of the analysis. ``center`` is a voxel center.
    """
    equations = np.unique(np.round(ConvexHull(points).equations, 9), axis=0)
    low = np.floor((points.min(axis=0) - center) / spacing) - 1
    high = np.ceil((points.max(axis=0) - center) / spacing) + 1
    x, y, z = (center[k] + np.arange(low[k], high[k] + 1) * spacing[k] for k in range(3))
    depth = np.full((x.size, y.size, z.size), np.inf)
    for a, b, c, d in equations:
        plane = a * x[:, None, None] + b * y[None, :, None] + c * z[None, None, :] + d
        np.minimum(depth, -plane, out=depth)
    mask = depth > 0
    values = np.where(mask, depth, 0.0).astype(np.float32).astype(np.float64)
    origin = center + (low - 0.5) * spacing
    grid = VoxelGrid(
        mask=mask,
        origin_m=(float(origin[0]), float(origin[1]), float(origin[2])),
        spacing_m=(float(spacing[0]), float(spacing[1]), float(spacing[2])),
    )
    return DistanceField(
        grid=grid,
        values_m=values,
        computed_dtype=np.dtype(np.float32),
        reference=DistanceReference.SURFACE,
    )


def _worst(field: DistanceField) -> float:
    return max((p for _, p in prominences(field, 0.02) if math.isfinite(p)), default=0.0)


def _search_case(shape: str, uneven: bool, x: Array) -> tuple[Array, Array, Array]:
    """Corners, voxel edges and a voxel center for a point ``x`` of the unit cube.

    Lengths are in units of 1 mm, the largest voxel edge.
    """
    size = 1e-3 * (3 + 5 * x[0])
    if shape == "cylinder":
        angle = np.linspace(0, 2 * np.pi, 32, endpoint=False)
        length = size * (3 + 9 * x[1])
        points = np.concatenate(
            [
                np.c_[np.cos(angle) * size, np.sin(angle) * size, 0 * angle + s * length] / 2
                for s in (-1, 1)
            ]
        )
    else:
        length = size * (4 + 8 * x[1])
        width = size * (3 + 4 * x[2] if shape == "plate" else 1 + 0.5 * x[2])
        signs = np.array([(a, b, c) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)])
        points = signs * np.array([length, width, size]) / 2
    # Half of the tilts stay below 3 degrees: long ridges almost along the grid are the worst.
    limit = 3 if x[6] < 0.5 else 45
    tilt = Rotation.from_euler("xyz", limit * (2 * x[3:6] - 1), degrees=True)
    edges = 4.0 ** -x[10:13] if uneven else np.ones(3)
    edges = 1e-3 * edges / edges.max()
    return tilt.apply(points), edges, x[7:10] * edges


def search(shape: str, uneven: bool, seed: int = 0) -> dict[str, Any]:
    """Largest spurious prominence that differential evolution finds on a convex solid."""
    evaluations = 0

    def objective(x: Array) -> float:
        nonlocal evaluations
        evaluations += 1
        return -_worst(convex_field(*_search_case(shape, uneven, x)))

    found = differential_evolution(
        objective,
        [(0.0, 1.0)] * (13 if uneven else 10),
        popsize=_SEARCH_POPULATION,
        maxiter=_SEARCH_GENERATIONS,
        rng=np.random.default_rng(seed),
        tol=0.0,
        polish=False,
    )
    points, edges, center = _search_case(shape, uneven, found.x)
    hull = ConvexHull(points)
    corners = points[hull.simplices]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    inward = np.einsum("ij,ij->i", normals, hull.equations[:, :3]) < 0
    faces = np.where(inward[:, None], hull.simplices[:, ::-1], hull.simplices)
    repeated = _field(points, faces, edges, center + edges / 2)
    return {
        "set": "search",
        "solid": shape,
        "uneven": uneven,
        "evaluations": evaluations,
        "worst": round(-float(found.fun), 6),
        "same case, field of the analysis": round(_worst(repeated), 6),
        "edge ratio": [round(float(e / edges.max()), 3) for e in edges],
    }


def drifting_cylinder(voxel_height: float) -> dict[str, Any]:
    """A cylinder of 10 x 70 voxels whose axis leaves a column of voxel centers sideways.

    It passes midway between four columns on its way to the next one across the diagonal.
    """
    axis = np.array([1.0, 1.0, 60.0])
    rotation, _ = Rotation.align_vectors([axis / np.linalg.norm(axis)], [[0.0, 0.0, 1.0]])
    mesh = t0.cylinder(0.005, 0.07, sections=48).mesh
    vertices = rotation.apply(mesh.vertices_m)
    edges = np.array([1.0, 1.0, voxel_height]) * 1e-3
    field = _field(vertices, np.asarray(mesh.faces), edges, np.array([0.0, 0.0, 0.0005]))
    default = find_hot_spots(field)
    return {
        "set": "cases",
        "solid": "cylinder leaving the grid axis",
        "tilt_deg": round(math.degrees(math.atan2(math.hypot(axis[0], axis[1]), axis[2])), 3),
        "voxel height": voxel_height,
        "worst": round(_worst(field), 6),
        "hot spots": len(default.hot_spots),
        "warned": default.has_warnings,
    }


def _runs(name: str) -> list[Callable[[], dict[str, Any]]]:
    if name == "search":
        return [
            lambda shape=shape, uneven=uneven: search(shape, uneven)  # type: ignore[misc]
            for uneven in (False, True)
            for shape in _SEARCH_SHAPES
        ]
    if name == "cases":
        return [lambda z=z: drifting_cylinder(z) for z in (1.0, 0.5, 0.25)]  # type: ignore[misc]
    return list(grid_runs(name))


def report(records: Iterable[dict[str, Any]]) -> list[str]:
    """The tables of the measurement page as lines of text."""
    every = list(records)
    lines: list[str] = []
    grid_sets = [
        s for s in ("solids", "bare", "necks", "uneven") if any(r["set"] == s for r in every)
    ]
    lines.append("largest spurious prominence in voxel diagonals")
    for name in grid_sets:
        rows = [r for r in every if r["set"] == name]
        values = [
            (max((_number(p) for p in r["spurious"] if p != "highest"), default=0.0), r)
            for r in rows
        ]
        worst, at = max(values, key=lambda v: v[0])
        moved = sum("highest" in r["spurious"] for r in rows)
        kinds = ", ".join(sorted({r["reference"] for r in rows}))
        lines.append(
            f"  {name} ({kinds}): {len(rows)} runs, largest {worst:.3f} ({at['solid']}, "
            f"{at['voxels']} voxels, {at['pose']}); highest voxel away from every true hot spot "
            f"in {moved}"
        )
        solid_names = dict.fromkeys(r["solid"] for r in rows)
        if name != "necks":
            by_solid = (
                f"{s} {max(v for v, r in values if r['solid'] == s):.3f}" for s in solid_names
            )
            lines.append("    " + ", ".join(by_solid))
    for r in every:
        if r["set"] in ("search", "cases"):
            lines.append("  " + ", ".join(f"{k}: {v}" for k, v in r.items()))
    lines.append(
        "threshold, fraction: runs that miss a hot spot / of them warned / false warnings /"
    )
    lines.append("  runs with a false hot spot")
    for name in grid_sets:
        rows = [r for r in every if r["set"] == name]
        for threshold, fraction in SETTINGS:
            verdicts = [judge(r, threshold, fraction) for r in rows]
            missed = [v for v in verdicts if v.missed]
            lines.append(
                f"  {name} {threshold:g}, {fraction:g}: {len(missed)} / "
                f"{sum(v.warned for v in missed)} / "
                f"{sum(v.warned and not v.missed for v in verdicts)} / "
                f"{sum(v.false > 0 for v in verdicts)} of {len(rows)}"
            )
    lines.append(
        "share of true hot spots reported, by true prominence in voxel diagonals (exact field)"
    )
    # Of two equal hot spots the grid can make either the lower one, so the lower prominence counts.
    pairs = [
        (float(p), min(_number(q) for q in r["real"]))
        for r in every
        if r["set"] in ("solids", "necks")
        for p in r["true"]
        if p is not None
    ]
    limits = (0.0, 0.25, 0.5, 0.75, 1.0, math.inf)
    for low, high in itertools.pairwise(limits):
        inside = [q for p, q in pairs if low <= p < high]
        if inside:
            shares = ", ".join(
                f"threshold {t:g}: {sum(q > t for q in inside)}"
                for t in (SETTINGS[0][0], SETTINGS[-1][0])
            )
            lines.append(f"  {low:g} to {high:g}: {len(inside)} hot spots; {shares}")
    lines.append(
        "runs that miss the junction beside the thicker section, of 12, by voxels per wall"
    )
    for label in ("boss + T", "boss + L", "boss + X"):
        cells = []
        for voxels in (4, 6, 8, 12):
            rows = [
                r
                for r in every
                if r["set"] == "solids" and r["solid"] == label and r["voxels"] == voxels
            ]
            counts = [
                sum(judge(r, t, f).missed > 0 for r in rows) for t, f in (SETTINGS[0], SETTINGS[-1])
            ]
            cells.append(f"{voxels}: {counts[0]} -> {counts[1]}")
        lines.append(f"  {label}: " + ", ".join(cells))
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="measure one set")
    run.add_argument("set", choices=("solids", "bare", "necks", "uneven", "search", "cases"))
    run.add_argument("--out", type=Path, required=True, help="file for the JSON lines")
    run.add_argument("--part", default="1/1", help="part of the runs, for example 2/3")
    show = commands.add_parser("report", help="print the tables")
    show.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.command == "report":
        records = [
            json.loads(line) for file in args.files for line in file.read_text("utf-8").splitlines()
        ]
        print("\n".join(report(records)))
        return 0
    part, _, parts = args.part.partition("/")
    if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
        parser.error("--part must be K/N with 1 <= K <= N")
    runs = _runs(args.set)[int(part) - 1 :: int(parts)]
    with args.out.open("w", encoding="utf-8", newline="\n") as out:
        for one in runs:
            out.write(json.dumps(one()) + "\n")
            out.flush()
    print(f"{args.set} {args.part}: {len(runs)} runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
