"""The filling of a casting, calculated as a flow with a free surface (ADR 0023).

:func:`simulate_filling` generates a grid of cubic voxels, puts the ingates on it and runs
:class:`mrfoundry.flow.FillingSolver`, whose method and limits are in
``docs/theory/filling-solver.md``. The result has the form of the preview
(:func:`mrfoundry.workflow.preview_filling`), so the same results file and the same views show both.
**It is approximate and not validated.** Walls have no friction, so no time to fill through a sprue
can be trusted. Nothing is stored.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.fill_order import (
    FILL_UNREACHED_QUANTITY,
    FillIngate,
    FillOrder,
    PlacedIngate,
    last_places,
)
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.flow import MODEL_LIMITS, FillingProblem, FillingSolver
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import Alignment, GeneratedVoxelGrid, VoxelGrid, generate_voxel_grid
from mrfoundry.workflow.filling import FillPreview

__all__ = [
    "FLOW_METHOD",
    "FLOW_METHOD_VERSION",
    "FLOW_MODEL_QUANTITY",
    "simulate_filling",
]

FLOW_METHOD: Final = "free_surface_flow"
"""Name of the method in the result."""

FLOW_METHOD_VERSION: Final = "1"
"""Version of the method: raised whenever the same input gives another result."""

FLOW_MODEL_QUANTITY: Final = "fill_flow_model"
"""Quantity of the warnings about what the model leaves out."""

FILLED: Final = 0.5
"""A voxel counts as filled when it is first more than half full, as in the preview, where the metal
level stands at its middle."""

SAMPLES: Final = 200
"""Times at which the fill is looked at, evenly over the pour. A choice: 0.5 % of the pour, and the
time of a voxel is interpolated between two of them."""

_ANY_DENSITY_KG_PER_M3: Final = 1.0
"""The density only scales the pressure, which is not part of the result."""

type _Axis = tuple[int, int]
"""An axis and the sign of a direction along it."""


def simulate_filling(
    mesh: SurfaceMesh,
    up: Sequence[float],
    flow_m3_per_s: float,
    ingates: Sequence[FillIngate],
    flow_direction: Sequence[float],
    *,
    gravity_m_per_s2: float,
    spacing_m: float | None = None,
    thinnest_wall_m: float | None = None,
    parallel: int = 1,
    on_grid: Callable[[GeneratedVoxelGrid], None] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> FillPreview:
    """Calculate how the casting ``mesh`` fills through ``ingates``.

    The metal enters through whole voxel faces with one speed, the flow over the area of all these
    faces. ``fill_time_s`` of the result is the time at which a voxel is first more than half full.
    Metal can leave it again, so at any time a little more voxels count as filled than there is
    metal.

    Args:
        mesh: Watertight surface mesh of everything the metal fills, in meters.
        up: Direction to the mold top; along an axis of the model.
        flow_m3_per_s: Volume flow of all ingates together, constant over the pour.
        ingates: At least one, each with its area. The point is the lowest one of the ingate, or its
            middle when the metal enters vertically.
        flow_direction: Direction in which the metal enters, along an axis; the same for all.
        gravity_m_per_s2: Gravitational acceleration.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest wall, instead of the estimate.
        parallel: Number of threads. The result does not depend on it.
        on_grid: Called with the grid before the calculation starts.
        on_progress: Called with the share of the pour that is done, from 0 to 1.

    Raises:
        ValueError: As :func:`~mrfoundry.mesh.generate_voxel_grid`; an ingate has no area, does not
            fit on the surface or covers another one; or a direction lies along no axis.
        RuntimeError: The calculation broke down.
    """
    upward, inward = _axis(up, "up"), _axis(flow_direction, "flow_direction")
    flow = _positive(flow_m3_per_s, "flow_m3_per_s")
    gravity = _positive(gravity_m_per_s2, "gravity_m_per_s2")
    # Without an alignment at both ends of the model the voxels stay cubes.
    generated = generate_voxel_grid(
        mesh,
        spacing_m,
        alignment=Alignment.none(),
        thinnest_wall_m=thinnest_wall_m,
        parallel=parallel,
    )
    grid = generated.grid
    if not grid.mask.any():
        raise ValueError("no voxel lies inside the casting; use a finer voxel spacing")
    placed, inlets = _placed(grid, ingates, upward, inward)
    if on_grid is not None:
        on_grid(generated)

    face_m2 = grid.spacing_m[0] ** 2
    speed_m_per_s = flow / (np.count_nonzero(inlets) * face_m2)
    solver = FillingSolver(
        FillingProblem(
            voxel_size_m=grid.spacing_m[0],
            open_cells=grid.mask,
            density_kg_per_m3=_ANY_DENSITY_KG_PER_M3,
            gravity_m_per_s2=_vector(upward, -gravity),
            inlet_cells=inlets,
            inlet_velocity_m_per_s=_vector(inward, speed_m_per_s),
        ),
        threads=parallel,
    )
    reached, longest_s = _reached(grid, inlets, inward, speed_m_per_s)
    times_s, end_s = _fill_times(solver, reached, longest_s, on_progress)
    total = flow * end_s / grid.voxel_volume_m3
    unreached = 1.0 - np.count_nonzero(reached) / grid.inside_count
    order = FillOrder(
        grid=grid,
        up=_vector(upward, 1.0),
        flow_m3_per_s=flow,
        gravity_m_per_s2=gravity,
        ingates=placed,
        fill_time_s=times_s,
        poured_volume_m3=flow * end_s,
        largest_fall_m=None,
        last_places=last_places(grid, times_s * (total / end_s), reached, total),
        warnings=_warnings(unreached),
        method=FLOW_METHOD,
        method_version=FLOW_METHOD_VERSION,
    )
    return FillPreview(order=order, generated=generated)


def _positive(value: float, name: str) -> float:
    number = float(value)
    if not (math.isfinite(number) and number > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return number


def _axis(direction: Sequence[float], name: str) -> _Axis:
    vector = [float(value) for value in direction]
    along = [axis for axis, value in enumerate(vector) if value != 0.0]
    if len(vector) != 3 or len(along) != 1 or not math.isfinite(vector[along[0]]):
        raise ValueError(f"{name} must lie along an axis of the model, got {vector}")
    return along[0], 1 if vector[along[0]] > 0.0 else -1


def _vector(axis: _Axis, size: float) -> tuple[float, float, float]:
    x, y, z = (axis[1] * size if i == axis[0] else 0.0 for i in range(3))
    return x, y, z


def _placed(
    grid: VoxelGrid, ingates: Sequence[FillIngate], upward: _Axis, inward: _Axis
) -> tuple[tuple[PlacedIngate, ...], NDArray[np.bool_]]:
    """The ingates on the grid, and the voxels outside the metal through which they feed it."""
    if not ingates:
        raise ValueError("at least one ingate is needed")
    axis, sign = inward
    metal = np.moveaxis(grid.mask, axis, 0)[::sign]
    # Metal behind its own surface; the voxel before it becomes the inlet, and must not have metal
    # on its other side too. The grid has an empty layer around the metal.
    surface = metal.copy()
    surface[1:] &= ~metal[:-1]
    surface[2:] &= ~metal[:-2]
    centers = [grid.centers_m(i) for i in range(3)]
    layers_m = centers[axis][::sign]
    across = [i for i in range(3) if i != axis]
    inlets = np.zeros_like(metal)
    counts, places = [], []
    for number, ingate in enumerate(ingates, start=1):
        if ingate.area_m2 is None:
            raise ValueError("the calculated flow needs the area of every ingate")
        wanted = max(1, round(_positive(ingate.area_m2, "area_m2") / grid.spacing_m[0] ** 2))
        point = ingate.point_m
        if not all(math.isfinite(value) for value in point):
            raise ValueError(f"point_m must be finite, got {point}")
        u, v = (centers[i] - point[i] for i in across)
        allowed = np.ones((len(u), len(v)), dtype=bool)
        if upward[0] != axis:  # the point is the lowest one of the ingate
            offsets = u[:, None] if across[0] == upward[0] else v[None, :]
            allowed &= offsets * upward[1] > -0.501 * grid.spacing_m[0]
        square = u[:, None] ** 2 + v[None, :] ** 2
        layer = _nearest_layer(surface, allowed, square, layers_m - point[axis])
        if layer is None:
            raise ValueError(
                f"ingate {number}: the casting has no surface there through which metal can enter "
                "in the given direction"
            )
        cells = _patch(surface[layer] & allowed, square, wanted)
        if len(cells) < wanted:
            raise ValueError(
                f"ingate {number}: its area is {wanted} voxel faces, but the flat surface at its "
                f"point has only {len(cells)}; check the point, the direction and the area"
            )
        taken = (layer - 1, *cells.T)
        if inlets[taken].any():
            raise ValueError(f"ingate {number} covers a part of another one")
        inlets[taken] = True
        counts.append(len(cells))
        voxel = [0, 0, 0]
        voxel[axis] = layer if sign > 0 else len(layers_m) - 1 - layer
        voxel[across[0]], voxel[across[1]] = (int(n) for n in cells[0])
        places.append(voxel)
    placed = []
    for ingate, (i, j, k), count in zip(ingates, places, counts, strict=True):
        center = (float(centers[0][i]), float(centers[1][j]), float(centers[2][k]))
        placed.append(PlacedIngate(ingate, (i, j, k), center, count / sum(counts)))
    return tuple(placed), np.ascontiguousarray(np.moveaxis(inlets[::sign], 0, axis))


def _nearest_layer(
    surface: NDArray[np.bool_],
    allowed: NDArray[np.bool_],
    square_m2: NDArray[np.float64],
    offsets_m: NDArray[np.float64],
) -> int | None:
    """The layer with the surface voxel nearest to the point."""
    best, nearest = math.inf, None
    for layer in np.flatnonzero(surface.any(axis=(1, 2))).tolist():
        there = surface[layer] & allowed
        if there.any():
            distance = float(square_m2[there].min() + offsets_m[layer] ** 2)
            if distance < best:
                best, nearest = distance, layer
    return nearest


def _patch(
    there: NDArray[np.bool_], square_m2: NDArray[np.float64], wanted: int
) -> NDArray[np.int64]:
    """Up to ``wanted`` voxels nearest to the point, on the piece of surface nearest to it."""
    from scipy import ndimage

    labels, _ = ndimage.label(there)
    distances = np.where(there, square_m2, math.inf)
    piece = labels == labels[np.unravel_index(int(distances.argmin()), there.shape)]
    cells = np.argwhere(piece)
    nearest_first = np.argsort(square_m2[piece], kind="stable")
    return cells[nearest_first[:wanted]]


def _reached(
    grid: VoxelGrid, inlets: NDArray[np.bool_], inward: _Axis, speed_m_per_s: float
) -> tuple[NDArray[np.bool_], float]:
    """The metal joined to an ingate, and the longest time to fill one of its separate parts."""
    from scipy import ndimage

    labels, count = ndimage.label(grid.mask)
    fed = np.roll(inlets, inward[1], axis=inward[0])
    faces = np.bincount(labels[fed], minlength=count + 1)
    volumes = np.bincount(labels.ravel(), minlength=count + 1)
    parts = np.flatnonzero(faces)
    longest = float((volumes[parts] / faces[parts]).max())
    return faces[labels] > 0, longest * grid.spacing_m[0] / speed_m_per_s


def _fill_times(
    solver: FillingSolver,
    reached: NDArray[np.bool_],
    longest_s: float,
    on_progress: Callable[[float], None] | None,
) -> tuple[NDArray[np.float64], float]:
    """Per voxel when it is first more than half full, and the time when all is full."""
    times_s = np.full(reached.shape, np.nan)
    before_s, before = 0.0, solver.state().fill
    # The last sample comes a little late, so that rounding cannot leave a rest.
    for time_s in [*(longest_s * n / SAMPLES for n in range(1, SAMPLES)), longest_s * (1 + 1e-6)]:
        solver.advance(time_s)
        now = solver.state().fill
        new = (now > FILLED) & np.isnan(times_s)
        rise = (FILLED - before[new]) / (now[new] - before[new])
        times_s[new] = before_s + np.clip(rise, 0.0, 1.0) * (time_s - before_s)
        before_s, before = time_s, now
        if on_progress is not None:
            on_progress(min(time_s / longest_s, 1.0))
    end_s = solver.full_time_s
    if end_s is None:
        raise RuntimeError("the mold was not full when all metal had entered")
    times_s[reached & np.isnan(times_s)] = end_s  # a void that closes only after the end
    np.minimum(times_s, end_s, out=times_s)
    times_s.flags.writeable = False
    return times_s, end_s


def _warnings(unreached: float) -> tuple[RuleWarning, ...]:
    warnings: list[RuleWarning] = [
        RuleWarning(code=WarningCode.LOW_CONFIDENCE, quantity=FLOW_MODEL_QUANTITY, message=limit)
        for limit in MODEL_LIMITS
    ]
    if unreached > 0.0:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FILL_UNREACHED_QUANTITY,
                value=unreached,
                valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
                message=(
                    f"no metal reaches {unreached * 100.0:.2g} % of the casting: it is not joined "
                    "to an ingate over voxel faces and has no fill time"
                ),
            )
        )
    return tuple(warnings)
