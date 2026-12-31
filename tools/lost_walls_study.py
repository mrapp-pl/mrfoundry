"""Error of the modulus of castings drawn as several bodies, with walls that the grid loses.

Four castings of blocks, ribs and a riser are drawn twice: as bodies that reach into each other, and
as one body. The volume and the surface of the one body are exact (it has only flat walls along the
axes), so ``V/A`` is known. The table gives by how much V, A and V/A of the whole casting are off on
three grids (issues #1070 and #2528). The shapes are fictitious.

    uv run python tools/lost_walls_study.py

Report: ``docs/measurements/modulus-lost-walls.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import trimesh

from mrfoundry.analysis.modulus import RegionModulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.workflow.distance_analysis import analyze_casting_model

__all__ = ["CASTINGS", "SPACINGS_M", "Errors", "as_bodies", "as_one_body", "errors", "table"]

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

BLOCK_AND_RISER: Final = "block and riser"
"""The only casting without a thin wall."""

CASTINGS: Final[dict[str, tuple[Box, ...]]] = {
    BLOCK_AND_RISER: (((0, 0, 0), (103, 97, 61)), ((21, 23, 47), (71, 73, 139))),
    "block, 2 ribs": (
        ((0, 0, 0), (101, 97, 63)),
        ((93, 31.3, 11), (181, 34.3, 52)),
        ((17, 48.7, 55), (79, 51.7, 133)),
    ),
    "block, riser, 3 ribs": (
        ((0, 0, 0), (103, 97, 61)),
        ((21, 23, 47), (71, 73, 139)),
        ((95, 31.3, 11), (181, 34.3, 52)),
        ((-73, 61.2, 9), (8, 64.2, 49)),
        ((97, 71.1, 7), (163, 73.1, 55)),
    ),
    "2 blocks and a sheet": (
        ((0, 0, 0), (83, 79, 81)),
        ((201, 0, 0), (263, 79, 71)),
        ((74, 3, 33.3), (211, 76, 36.3)),
    ),
}
"""The corners of the boxes of each casting, in millimeters. Each box reaches into another one."""

SPACINGS_M: Final = (0.015, 0.010, 0.008)
"""Voxel spacings: all larger than the 2 and 3 mm of the ribs and the sheet."""


@dataclass(frozen=True, slots=True)
class Errors:
    """Relative errors of the whole casting."""

    volume: float
    area: float
    modulus: float


def _boxes(boxes: Sequence[Box]) -> trimesh.Trimesh:
    return boxes_union_mesh(
        [
            ((x0 / 1000, y0 / 1000, z0 / 1000), (x1 / 1000, y1 / 1000, z1 / 1000))
            for (x0, y0, z0), (x1, y1, z1) in boxes
        ]
    )


def as_one_body(name: str) -> SurfaceMesh:
    """The casting as the union of its boxes."""
    whole = _boxes(CASTINGS[name])
    return SurfaceMesh.from_arrays(whole.vertices, whole.faces, merge_vertices=False)


def as_bodies(name: str) -> SurfaceMesh:
    """The casting with every box as a body of its own."""
    parts = [_boxes([box]) for box in CASTINGS[name]]
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )


def errors(name: str, modulus: RegionModulus) -> Errors:
    """How far a modulus of the whole casting is from that of the one body."""
    exact = as_one_body(name)
    if modulus.modulus_m is None:
        raise ValueError(f"the modulus of {name} is undefined")
    return Errors(
        volume=modulus.volume_m3 / exact.volume_m3 - 1.0,
        area=modulus.cooling_area_m2 / exact.area_m2 - 1.0,
        modulus=modulus.modulus_m / (exact.volume_m3 / exact.area_m2) - 1.0,
    )


def table() -> str:
    """The Markdown table of the errors, in percent."""
    lines = [
        "| Casting | Drawn as | Voxel, mm | V, % | A, % | V/A, % |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for name in CASTINGS:
        for form, model in (("bodies", as_bodies(name)), ("one body", as_one_body(name))):
            for spacing_m in SPACINGS_M:
                off = errors(name, analyze_casting_model(model, spacing_m).modulus)
                cells = (
                    f"{round(100.0 * x, 1) + 0.0:+.1f}" for x in (off.volume, off.area, off.modulus)
                )
                lines.append(
                    f"| {name} | {form} | {1000.0 * spacing_m:.0f} | {' | '.join(cells)} |"
                )
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
