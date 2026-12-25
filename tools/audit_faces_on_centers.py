"""How often the automatic voxel grid puts voxel centers on faces of a casting (a study).

A voxel center on a flat face counts as inside on the lower side of the solid and as outside on the
upper side (:mod:`mrfoundry.mesh.voxelization`). So a wall that ends there is half a voxel too thick
or too thin, and which of the two depends on the side: the mirrored casting gets the other answer.

``uv run python tools/audit_faces_on_centers.py COUNT SEED [solid]`` takes the castings of
``audit_metamorphic.py`` and COUNT random ones with sizes in whole millimeters, all fictitious, and
prints one line of JSON for each. ``solid`` also freezes a casting and its mirror images where the
number of voxels differs.

Found on main f322ab9, 150 random castings (60 of seed 1, 90 of seed 2) and the 20 of
``audit_metamorphic.py``:

* a flat inner face exactly on voxel centers of the final grid: 2 of 150, and 2 of 20;
* on some grid of the automatic search: 22 of 150. A tie there can change the wall estimate and so
  the final voxel edge;
* another number of voxels in a mirror image: 6 of 150, and 1 of 20. All 6 have such a tie, 2 on the
  final grid. In 5 the number changes by 2 to 42 %, in one it is 3.85 times as large;
* the last solidification time of the mirror image, where it was run: -4.8, -4.6 and +2.1 %, and
  +6.8 % for ``two_bodies``.
"""

from __future__ import annotations

import json
import sys
from typing import Any

import numpy as np

import audit_metamorphic as audit  # type: ignore[import-not-found]
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh.alignment import coordinate_band_voxels
from mrfoundry.mesh.generate import generate_voxel_grid
from mrfoundry.solid import RunSettings
from mrfoundry.workflow import SolidificationInputs, run_solidification

Array = np.ndarray[Any, np.dtype[Any]]
KINDS = ("steps", "u", "l", "t", "open box", "ribs")
MIRRORS = ("mirror x", "mirror y", "mirror z")
MAX_SOLID_VOXELS = 60_000
SAND_M = 0.03
MIN_WALL_M = 7.9e-3


def random_boxes(rng: np.random.Generator) -> tuple[str, list[Any]]:
    """Boxes in whole millimeters: outer sizes 40 to 200 mm, walls 8 to 30 mm."""
    kind = str(rng.choice(KINDS))
    x, y, z = (int(v) for v in rng.integers(40, 201, 3))
    a, b, c, d = (int(v) for v in rng.integers(8, 31, 4))
    if kind == "steps":
        x1 = int(rng.integers(12, max(x // 2, 13)))
        x2 = int(rng.integers(x // 2 + 1, x - 8))
        h1, h2 = a, a + b
        return kind, [
            ((0, 0, 0), (x1, y, h1)),
            ((x1, 0, 0), (x2, y, h2)),
            ((x2, 0, 0), (x, y, h2 + c)),
        ]
    x, y, z = max(x, a + b + 15), max(y, c + d + 15), max(z, c + 20)
    if kind == "u":
        return kind, [((0, 0, 0), (x, y, c)), ((0, 0, 0), (a, y, z)), ((x - b, 0, 0), (x, y, z))]
    if kind == "l":
        return kind, [((0, 0, 0), (x, y, c)), ((0, 0, 0), (a, y, z))]
    if kind == "t":
        low = int(rng.integers(5, x - a - 4))
        return kind, [((0, 0, 0), (x, y, c)), ((low, 0, 0), (low + a, y, z))]
    if kind == "open box":
        floor = int(rng.integers(8, 31))
        z = max(z, floor + 15)
        return kind, [
            ((0, 0, 0), (x, y, floor)),
            ((0, 0, 0), (a, y, z)),
            ((x - b, 0, 0), (x, y, z)),
            ((0, 0, 0), (x, c, z)),
            ((0, y - d, 0), (x, y, z)),
        ]
    x = max(x, 3 * a + 40)
    middle = int(rng.integers(a + 8, x - 2 * a - 8))
    ribs = [((v, 0, 0), (v + a, y, c + b)) for v in (0, middle, x - a)]
    return kind, [((0, 0, 0), (x, y, c)), *ribs]


def flat_faces(mesh: SurfaceMesh) -> list[dict[float, float]]:
    """For each axis, the coordinates of the flat faces across it with their areas."""
    corners = mesh.vertices_m[mesh.faces]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    areas = 0.5 * np.linalg.norm(normals, axis=1)
    faces: list[dict[float, float]] = [{}, {}, {}]
    for corner, normal, area in zip(corners, normals, areas, strict=True):
        axis = int(np.argmax(np.abs(normal)))
        if area > 0 and abs(normal[axis]) >= 2 * area * (1 - 1e-12):
            key = round(float(corner[0, axis]), 9)
            faces[axis][key] = faces[axis].get(key, 0.0) + float(area)
    return faces


def off_center(position: Array) -> Array:
    """Distance of positions, in voxels from the first voxel face, from the nearest center."""
    return np.abs(position - np.floor(position) - 0.5)


def layout(faces: dict[float, float], low: float, high: float, cells: int) -> tuple[float, float]:
    """For ``cells`` over the outer size: nearest face to a center, and worst error of a wall."""
    values = np.array(sorted(faces))
    position = (values - low) / (high - low) * cells
    inner = position[(values > low + 1e-9) & (values < high - 1e-9)]
    if not len(inner):
        return 0.5, 0.0
    layers = np.diff(np.ceil(np.round(position, 6) - 0.5))
    wall = np.diff(values) >= MIN_WALL_M  # not the small steps between two faces
    layers, thickness = layers[wall], np.diff(position)[wall]
    return float(off_center(inner).min()), float(
        np.max(np.abs(layers - thickness) / thickness, initial=0.0)
    )


def measure(name: str, mesh: SurfaceMesh, *, solid: bool) -> dict[str, Any]:
    grid = generate_voxel_grid(mesh).grid
    low, high = mesh.bounds_m
    band = coordinate_band_voxels(float(np.abs(mesh.vertices_m).max()), grid.spacing_m)
    faces = flat_faces(mesh)
    row: dict[str, Any] = {"name": name, "voxels": int(grid.mask.sum()), "axes": []}
    for axis in range(3):
        cells = round(float((high[axis] - low[axis]) / grid.spacing_m[axis]))
        near, error = layout(faces[axis], low[axis], high[axis], cells)
        better = {}
        for gap in (0.05, 0.1, 0.2):
            count = next(
                n
                for n in range(cells, 20 * cells)
                if layout(faces[axis], low[axis], high[axis], n)[0] >= gap or n == 20 * cells - 1
            )
            better[gap] = (count, layout(faces[axis], low[axis], high[axis], count)[1])
        row["axes"].append(
            {
                "cells": cells,
                "inner_faces": max(len(faces[axis]) - 2, 0),
                "near_center": near,
                "on_center": near <= float(band[axis]),
                "wall_error": error,
                "better": better,
            }
        )
    mirrored = {k: audit.TURNS[k].mesh(mesh) for k in MIRRORS}
    counts = {k: int(generate_voxel_grid(m).grid.mask.sum()) for k, m in mirrored.items()}
    row["mirrored_voxels"] = counts
    changed = [k for k, count in counts.items() if count != row["voxels"]]
    if solid and changed and row["voxels"] <= MAX_SOLID_VOXELS:
        times = {}
        for label, body in (("as drawn", mesh), *((k, mirrored[k]) for k in changed)):
            run = run_solidification(
                body,
                SolidificationInputs(
                    settings=RunSettings(end_time_s=4.0e4, stop_when_solid=True),
                    alloy_id="a",
                    sand_material="m",
                    pour_temperature_k=audit._value(1800.0),
                    mold_temperature_k=audit._value(300.0),
                    sand_thickness_m=SAND_M,
                    materials=audit._materials(),
                ),
            )
            times[label] = max(r.last_solidification_time_s or 0.0 for r in run.regions)
        row["times_s"] = times
    return row


def main(count: int, seed: int, *, solid: bool) -> None:
    rng = np.random.default_rng(seed)
    models = dict(audit.castings()) if seed == 0 else {}
    for index in range(count):
        kind, boxes = random_boxes(rng)
        scaled = [tuple(tuple(v * 1e-3 for v in corner) for corner in box) for box in boxes]
        mesh = boxes_union_mesh(scaled)  # type: ignore[arg-type]
        models[f"random {seed}-{index} {kind}"] = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    for name, mesh in models.items():
        print(json.dumps(measure(name, mesh, solid=solid)), flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), solid="solid" in sys.argv[3:])
