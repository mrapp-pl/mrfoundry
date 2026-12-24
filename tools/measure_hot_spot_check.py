"""Measure how often the hot spots of the geometry are where the simulation freezes last.

Usage::

    uv run python tools/measure_hot_spot_check.py                # the table, about 3 minutes
    uv run python tools/measure_hot_spot_check.py --cell-mm 2.5  # finer, much longer
    uv run python tools/measure_hot_spot_check.py --exact        # on the exact distance field

Every case of :data:`SHAPES` is a casting in sand. Its hot spots
(:mod:`mrfoundry.analysis.hot_spots`) are compared with a run of the reference solver
(:mod:`mrfoundry.workflow.hot_spot_check`), for each sand of :data:`SANDS`.

The hot spots come from the distance field of the bare voxel grid. The app uses the exact distance
to the surface. ``--exact`` does the same for the shapes along the grid, whose surface is that of
their voxels; the turned ones and the round bore are left out.

All materials are fictitious. The results are in ``docs/measurements/hot-spot-check.md``.
"""

from __future__ import annotations

import argparse
import itertools
import math
import os
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    VoxelGrid,
)
from mrfoundry.mesh.surface_distance import surface_distance
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    LiquidRegions,
    LiquidRegionsResult,
    OuterConditions,
    RunSettings,
    Side,
    SolidificationResult,
    simulate_solidification,
)
from mrfoundry.workflow.hot_spot_check import Circumstance, HotSpotCheckResult, check_hot_spots

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]
"""Lower and upper corner in millimeters."""


@dataclass(frozen=True)
class Shape:
    """A casting: boxes of metal and of chill, as a whole turned about x, then y, then z."""

    metal: tuple[Box, ...]
    chill: tuple[Box, ...] = ()
    turn_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bore_mm: tuple[float, float, float] | None = None
    """Center in x and y and radius of a round hole along z, filled with sand."""
    chill_contact_w_per_m2_k: float = 1000.0


CUBE: Box = ((0, 0, 0), (60, 60, 60))
CHILL_LOW: Box = ((-20, 0, 0), (0, 60, 60))
CHILL_HIGH: Box = ((60, 0, 0), (80, 60, 60))
STRONG_CONTACT_W_PER_M2_K = 5000.0
"""Contact of the strong chill; the weak one has that of the sand."""
BAR: Box = ((0, 0, 0), (150, 30, 30))
PLATE: Box = ((0, 0, 0), (120, 120, 20))
TURN_DEG = (33.0, -12.0, 7.0)

SHAPES: dict[str, Shape] = {
    "cube": Shape((CUBE,)),
    "plate": Shape((PLATE,)),
    "plate, chilled edge": Shape(
        (PLATE,), (((-20, 0, 0), (0, 120, 20)),), chill_contact_w_per_m2_k=STRONG_CONTACT_W_PER_M2_K
    ),
    "plate, tilted": Shape((PLATE,), turn_deg=TURN_DEG),
    "bar": Shape((BAR,)),
    "bar, tilted": Shape((BAR,), turn_deg=TURN_DEG),
    "square block, round bore": Shape((((0, 0, 0), (180, 180, 60)),), bore_mm=(90, 90, 60)),
    "stepped plate": Shape((CUBE, ((60, 0, 0), (120, 60, 40)), ((120, 0, 0), (180, 60, 20)))),
    "dumbbell": Shape((CUBE, ((60, 20, 20), (120, 40, 40)), ((120, 10, 10), (160, 50, 50)))),
    "T junction": Shape((((0, 0, 0), (120, 60, 20)), ((50, 0, 20), (70, 60, 80)))),
    "cube, weak chill": Shape((CUBE,), (CHILL_LOW,)),
    "cube, strong chill": Shape(
        (CUBE,), (CHILL_LOW,), chill_contact_w_per_m2_k=STRONG_CONTACT_W_PER_M2_K
    ),
    "cube, strong chill, mirrored": Shape(
        (CUBE,), (CHILL_HIGH,), chill_contact_w_per_m2_k=STRONG_CONTACT_W_PER_M2_K
    ),
    "two cubes, 10 mm sand": Shape((((0, 0, 0), (50, 50, 50)), ((60, 0, 0), (110, 50, 50)))),
    "two cubes, 50 mm sand": Shape((((0, 0, 0), (50, 50, 50)), ((100, 0, 0), (150, 50, 50)))),
}

SAND_AROUND_MM = 30.0
CORNERS = tuple(itertools.product((0, 1), repeat=3))

# Fictitious materials: every number here is made up.
METAL, SAND, CHILL = 1, 2, 3
DENSITY_KG_PER_M3 = 1000.0
SPECIFIC_HEAT_J_PER_KG_K = 100.0
LATENT_HEAT_J_PER_KG = 50000.0
METAL_CONDUCTIVITY_W_PER_M_K = 10.0
CHILL_CONDUCTIVITY_W_PER_M_K = 50.0
CONTACT_W_PER_M2_K = 1000.0
SANDS = {"conductive": 1.0, "medium": 0.2, "insulating": 0.05}
"""Sand conductivity in W/(m*K). With the same density and specific heat in both, the metal has 3, 7
and 14 times the thermal effusivity ``sqrt(k * rho * c)`` of the sand."""
FREEZING = {700.0: 1.0, 800.0: 0.0}
POUR_K, MOLD_K, END_S = 900.0, 300.0, 20000.0
SOURCE = "fictitious"


def _material(name: str, values: dict[str, tuple[str, Any]], **fields: Any) -> ResolvedMaterial:
    scalars, tables = [], []
    for name_of_property, (unit, given) in values.items():
        entry: dict[str, Any] = {
            "property": name_of_property,
            "unit": unit,
            "description": "Fictitious.",
            "confidence": "low",
            "origin": "literature",
            "source": {"bibtex_key": SOURCE, "page": "1"},
        }
        if name_of_property == "density_solid_kg_per_m3":
            entry["at_temperature_k"] = 300.0
        if name_of_property == "solid_fraction":
            entry["basis"] = "mass"
        if isinstance(given, dict):
            tables.append({**entry, "temperature_k": list(given), "values": [*given.values()]})
        else:
            limits = {"min": 0.0, "max": math.inf, "unit": unit}
            scalars.append({**entry, "value": given, "valid_range": limits})
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for a measurement, not a real one.",
            "properties": scalars,
            "tables": tables,
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def _thermal(conductivity_w_per_m_k: float) -> dict[str, tuple[str, Any]]:
    return {
        "density_solid_kg_per_m3": ("kg/m3", DENSITY_KG_PER_M3),
        "thermal_conductivity_w_per_m_k": (
            "W/(m*K)",
            {200.0: conductivity_w_per_m_k, 1300.0: conductivity_w_per_m_k},
        ),
        "specific_heat_j_per_kg_k": (
            "J/(kg*K)",
            {200.0: SPECIFIC_HEAT_J_PER_KG_K, 1300.0: SPECIFIC_HEAT_J_PER_KG_K},
        ),
    }


def _materials(
    sand_w_per_m_k: float, chill_contact_w_per_m2_k: float
) -> dict[str, ResolvedMaterial]:
    latent = {
        "latent_heat_j_per_kg": ("J/kg", LATENT_HEAT_J_PER_KG),
        "solid_fraction": ("1", {200.0: 1.0, **FREEZING, 1300.0: 0.0}),
    }
    found = [
        _material(
            "alloy",
            _thermal(METAL_CONDUCTIVITY_W_PER_M_K) | latent,
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        _material("sand", _thermal(sand_w_per_m_k), kind="mold"),
        _material("chill", _thermal(CHILL_CONDUCTIVITY_W_PER_M_K), kind="mold"),
        *(
            _material(
                f"alloy_{mold}",
                {"heat_transfer_coefficient_w_per_m2_k": ("W/(m2*K)", contact)},
                kind="interface",
                alloy_id="alloy",
                mold_id=mold,
            )
            for mold, contact in (
                ("sand", CONTACT_W_PER_M2_K),
                ("chill", chill_contact_w_per_m2_k),
            )
        ),
    ]
    return {material.id: material for material in found}


def _turn(degrees: tuple[float, float, float]) -> NDArray[np.float64]:
    x, y, z = (math.radians(angle) for angle in degrees)
    about_x = [[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]]
    about_y = [[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]]
    about_z = [[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]]
    turn: NDArray[np.float64] = np.array(about_z) @ np.array(about_y) @ np.array(about_x)
    return turn


def domain_of(shape: Shape, cell_mm: float) -> MaterialDomain:
    """``shape`` in sand; a cell belongs to the body that holds its center."""
    boxes = np.array(shape.metal + shape.chill, dtype=np.float64)
    turn = _turn(shape.turn_deg)
    corners = np.array([[box[i, a] for a, i in enumerate(c)] for box in boxes for c in CORNERS])
    corners = corners @ turn.T
    low = np.floor((corners.min(axis=0) - SAND_AROUND_MM) / cell_mm) * cell_mm
    high = corners.max(axis=0) + SAND_AROUND_MM
    counts = tuple(math.ceil(n) for n in ((high - low) / cell_mm - 1e-9).tolist())
    centers = np.moveaxis(np.indices(counts), 0, -1) * cell_mm + low + cell_mm / 2.0
    at = centers @ turn  # turned back: the inverse of a rotation is its transpose
    ids = np.full(counts, SAND, dtype=np.uint8)
    for number, box in enumerate(boxes):
        inside = np.all((at >= box[0]) & (at < box[1]), axis=-1)
        ids[inside] = METAL if number < len(shape.metal) else CHILL
    if shape.bore_mm is not None:
        x, y, radius = shape.bore_mm
        ids[(at[..., 0] - x) ** 2 + (at[..., 1] - y) ** 2 < radius**2] = SAND
    entries = [
        MaterialEntry(METAL, "alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "sand", MaterialCategory.SAND),
    ]
    if shape.chill:
        entries.append(MaterialEntry(CHILL, "chill", MaterialCategory.CHILL))
    x, y, z = (float(v) / 1000.0 for v in low)
    return MaterialDomain(ids, (x, y, z), (cell_mm / 1000.0,) * 3, MaterialTable(tuple(entries)))


def simulate(
    shape: str, sand: str, cell_mm: float
) -> tuple[SolidificationResult, tuple[LiquidRegionsResult, LiquidRegionsResult]]:
    """The run of one case and its liquid regions with connectivity 6 and 26."""
    given = SHAPES[shape]
    faces = LiquidRegions()
    corners = LiquidRegions(connectivity=26, name="liquid_regions_26")
    run = simulate_solidification(
        domain_of(given, cell_mm),
        _materials(SANDS[sand], given.chill_contact_w_per_m2_k),
        initial=InstantFill(POUR_K, MOLD_K),
        settings=RunSettings(end_time_s=END_S, stop_when_solid=True),
        outer=OuterConditions({side: Adiabatic() for side in Side}),
        observers=[faces, corners],
    )
    return run, (faces.result, corners.result)


def measure(shape: str, sand: str, cell_mm: float, exact: bool = False) -> HotSpotCheckResult:
    """Compare both methods on one case."""
    return compare(*simulate(shape, sand, cell_mm), exact)


def measure_row(shape: str, sand: str, cell_mm: float, exact: bool = False) -> str:
    """One row of the table."""
    run, regions = simulate(shape, sand, cell_mm)
    return _row(shape, sand, compare(run, regions, exact), *last_metal(run, exact))


def compare(
    run: SolidificationResult,
    regions: tuple[LiquidRegionsResult, LiquidRegionsResult],
    exact: bool = False,
) -> HotSpotCheckResult:
    """The comparison for a finished run; ``exact`` only when all faces are voxel faces."""
    casting = run.domain.voxel_grid(MaterialCategory.CASTING)
    field = exact_field(casting) if exact else distance_field_m(casting)
    return check_hot_spots(find_hot_spots(field), run, regions)


def last_metal(
    run: SolidificationResult, exact: bool = False
) -> tuple[float, float, tuple[float, float, float]]:
    """How much earlier the largest hot spot freezes than the last metal, and how far away it is.

    Returns:
        The solidification time at the hot spot as a share of that of the last metal, the share of
        the metal that was solid later than the hot spot, and the way from the hot spot to the last
        metal in meters. Where several places freeze last, to the nearest one.
    """
    casting = run.domain.voxel_grid(MaterialCategory.CASTING)
    field = exact_field(casting) if exact else distance_field_m(casting)
    spot = find_hot_spots(field).hot_spots[0]
    diagonal_m = math.hypot(*casting.spacing_m)
    centers_m = (np.indices(casting.shape).reshape(3, -1).T + 0.5) * casting.spacing_m
    centers_m += casting.origin_m
    values_m, times_s = field.values_m.ravel(), run.solidification_time_s.ravel()
    # The cells that share the peak around the reported position: 8 in a cube of even width.
    near = np.linalg.norm(centers_m - spot.position_m, axis=1) <= diagonal_m * (1.0 + 1e-6)
    peak = near & (values_m >= spot.inscribed_radius_m * (1.0 - 1e-6))
    middle_m = centers_m[peak].mean(axis=0)
    last_s = float(np.nanmax(times_s))
    last_m = centers_m[times_s >= last_s - run.time_step.time_step_s]
    nearest_m = last_m[np.argmin(np.linalg.norm(last_m - middle_m, axis=1))]
    place_m = last_m[np.linalg.norm(last_m - nearest_m, axis=1) <= diagonal_m * (1.0 + 1e-6)]
    x_m, y_m, z_m = (place_m.mean(axis=0) - middle_m).tolist()
    spot_s = float(times_s[peak].mean())
    later = np.count_nonzero(times_s > spot_s + run.time_step.time_step_s)
    return spot_s / last_s, later / casting.inside_count, (x_m, y_m, z_m)


def along_the_grid(shape: Shape) -> bool:
    """Whether all faces of the casting are voxel faces."""
    return shape.bore_mm is None and not any(shape.turn_deg)


def exact_field(casting: VoxelGrid) -> DistanceField:
    """The exact distance to the surface of the voxels."""
    distance = surface_distance(casting, voxel_surface(casting))
    return DistanceField(
        casting,
        distance.distance_m.astype(np.float64),
        np.dtype(np.float32),
        DistanceReference.SURFACE,
        distance.triangle,
    )


def voxel_surface(grid: VoxelGrid) -> SurfaceMesh:
    """The outer faces of the inside voxels, two triangles each."""
    inside = np.pad(grid.mask, 1)
    squares = []
    for axis in range(3):
        across, up, along = (np.eye(3, dtype=np.int64)[(axis + n) % 3] for n in (1, 2, 0))
        for side in (1, -1):
            low = np.argwhere(inside & ~np.roll(inside, -side, axis)) - 1
            if side == 1:
                low += along
            first, second = (across, up) if side == 1 else (up, across)
            squares.append(np.stack([low, low + first, low + first + second, low + second], axis=1))
    corners = np.concatenate(squares)
    points, index = np.unique(corners.reshape(-1, 3), axis=0, return_inverse=True)
    index = index.reshape(-1, 4)
    faces = np.concatenate([index[:, [0, 1, 2]], index[:, [0, 2, 3]]])
    return SurfaceMesh(
        np.asarray(grid.origin_m) + points * np.asarray(grid.spacing_m), faces.astype(np.int64)
    )


def _row(
    shape: str,
    sand: str,
    found: HotSpotCheckResult,
    time_share: float,
    later_share: float,
    way_m: tuple[float, float, float],
) -> str:
    check = found.checks[0]
    shares = [
        f"{pair.distance_m / pair.inscribed_radius_m:.2f}" + "*" * pair.limited_by_grid
        for pair in check.pairs
    ]
    missed = [
        "-"
        if left.nearest_distance_m is None
        else f"{left.nearest_distance_m / left.inscribed_radius_m:.2f}"
        for left in check.unmatched_hot_spots
    ]
    covered = [f"{pair.covered_share:.2f}" + " (extended)" * pair.extended for pair in check.pairs]
    seen = {c.value for pair in check.pairs for c in pair.circumstances}
    seen |= {c.value for left in check.unmatched_hot_spots for c in left.circumstances}
    seen |= {c.value for left in check.unmatched_regions for c in left.circumstances}
    extended = any(pair.zone == 1 and pair.extended for pair in check.pairs) or any(
        left.zone == 1 and Circumstance.EXTENDED in left.circumstances
        for left in check.unmatched_hot_spots
    )
    # Adding zero turns "-0.0" into "0.0".
    way = ", ".join(f"{round(1000.0 * along_m, 1) + 0.0:.1f}" for along_m in way_m)
    order = (check.order_agreements, len(check.order_conflicts), check.order_undecided)
    cells = [
        shape,
        sand,
        check.verdict.value,
        f"{len(check.pairs)} of {len(check.pairs) + len(check.unmatched_hot_spots)}",
        ", ".join(shares) or "-",
        ", ".join(covered) or "-",
        ", ".join(missed) or "-",
        str(len(check.unmatched_regions)),
        " / ".join(str(other.pairs) for other in check.sensitivity),
        " / ".join(map(str, order)) if sum(order) else "-",
        "yes" if found.connectivity_matters else "no",
        ", ".join(sorted(seen)) or "-",
        *(["-"] * 3 if extended else [f"{time_share:.3f}", f"{later_share:.2f}", way]),
    ]
    return "| " + " | ".join(cells) + " |"


def table(cell_mm: float, sands: Sequence[str] = tuple(SANDS), exact: bool = False) -> list[str]:
    """All cases as a Markdown table."""
    shapes = [name for name, shape in SHAPES.items() if along_the_grid(shape) or not exact]
    cases = [(shape, sand) for shape in shapes for sand in sands]
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        jobs = [pool.submit(measure_row, shape, sand, cell_mm, exact) for shape, sand in cases]
        rows = [job.result() for job in jobs]
    return [
        "| case | sand | verdict | hot spots with a region | distance / R of these "
        "| metal that would have been a pair | distance / R of the others "
        "| regions left | pairs at 0.5 / 1 / 2 x tolerance | order right / wrong / undecided "
        "| 6 and 26 differ | circumstances | time at the largest hot spot / last time "
        "| share of the metal solid later "
        "| from there to the last metal in x, y, z, mm |",
        "|" + "---|" * 15,
        *rows,
        "",
        "`*`: the size of the cells decides that it is a pair. The last three columns are empty "
        "for a hot spot that is a plane or an axis: its reported place can be anywhere on it.",
    ]


def main(arguments: Sequence[str] | None = None) -> None:
    """Print the table."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--cell-mm", type=float, default=5.0, help="cell size, a divisor of 10")
    parser.add_argument("--sand", choices=SANDS, nargs="+", default=list(SANDS))
    parser.add_argument("--exact", action="store_true", help="use the exact distance field")
    given = parser.parse_args(arguments)
    if not (given.cell_mm > 0.0 and math.isclose((10.0 / given.cell_mm) % 1.0, 0.0)):
        parser.error("--cell-mm must divide 10 mm, or the voxels change the size of the shapes")
    print("\n".join(table(given.cell_mm, given.sand, given.exact)))


if __name__ == "__main__":
    main()
