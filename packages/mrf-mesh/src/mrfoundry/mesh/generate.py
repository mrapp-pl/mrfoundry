"""Voxel grid generator with controlled spacing and alignment (ADR 0007).

:func:`generate_voxel_grid` is the one entry point that analyses use to get a voxel grid:

1. **Spacing.** Either given explicitly, or chosen from an estimate of the thinnest wall
   so that at least ``min_voxels_across_wall`` voxels span it (see below).
2. **Layout.** The extent is the bounding box of the surface mesh plus at least one empty
   voxel layer on every side, with an integer number of cells per axis; the origin is
   snapped so that the requested :class:`~mrfoundry.mesh.alignment.Alignment` holds.
3. **Fill.** Voxel-center sampling (:func:`~mrfoundry.mesh.voxelize.voxelize`).
4. **Checks.** Warnings (rule 11) when the thinnest wall gets fewer voxels than required or
   when the cell limit forces a coarser grid than requested.

Automatic spacing. A first pass uses ``min(bounding-box extent) / 8`` (the thinnest wall
cannot be thicker than the smallest extent). Each pass voxelizes the solid with spacing
``h``, takes the smallest ridge value ``D_max`` of the distance field (see
:mod:`mrfoundry.mesh.resolution`; points on the staircase of oblique surfaces and sharp
edges do not count) and proposes ``s = (2 D_max - h) / (N + 1)`` with
``N = min_voxels_across_wall``. Passes repeat with ``h = s`` until ``h <= s``. Because
``2 D_max - h < t + h`` for a flat wall of thickness ``t``, the accepted spacing satisfies
``s < t / N``, so the wall gets at least ``N`` voxels; because ``2 D_max - h > t - 2 h``, it
also stays above ``t / (N + 3)``. With ``N = 4`` the thinnest flat wall gets 4 to 7 voxels.
The bound is derived for axis-aligned flat walls; flat walls at any angle to the grid stay
inside it in the tests (randomly rotated T0 plates and L, T and X junctions get 5 to 7).
On a curved wall the ridge is a line or a point that voxel centers miss by up to
``sqrt(3) / 2 h``, so ``2 D_max`` is lower and the grid can be finer than the flat-wall
bound (the T0 sphere gets 8 voxels across its diameter).

Cell limit. :data:`MAX_CELLS` is a software limit on the number of cells, not a physical
constant: 1e8 cells need about 2.5 GB at the roughly 25 bytes per cell of the voxelization
and distance-transform pipeline (see ``estimated_bytes_per_voxel`` in
``tools/bench_edt.py``), which fits a 16 GB workstation with room for the rest of the
application. Automatic spacing is coarsened to respect it, with a warning; an explicit
spacing that exceeds it is an error, so a requested resolution is never changed silently.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import COUNT_RTOL, Alignment, GridLayout, layout_voxel_grid
from mrfoundry.mesh.resolution import (
    MIN_VOXELS_ACROSS_WALL,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
    estimate_thinnest_wall,
    voxels_across_wall,
    voxels_across_wall_range,
)
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.mesh.voxelize import require_watertight, voxelize_triangles

__all__ = [
    "DEFAULT_ALIGNMENT",
    "MAX_CELLS",
    "GeneratedVoxelGrid",
    "generate_voxel_grid",
]

MAX_CELLS = 100_000_000
"""Software limit on the number of cells of a generated voxel grid (see the module
docstring). Not a physical constant."""

DEFAULT_ALIGNMENT = Alignment(bounding_box=True)
"""Default placement: bounding-box faces on voxel faces."""

# Cells across the smallest bounding-box extent in the first automatic-spacing pass.
_FIRST_PASS_CELLS_ACROSS_MIN_EXTENT = 8
# Upper bound on automatic-spacing passes; they normally converge in two or three.
_MAX_SPACING_PASSES = 8
# Growth factor margin when coarsening the spacing to meet the cell limit.
_CELL_LIMIT_MARGIN = 1.001
_MAX_CELL_LIMIT_STEPS = 200

SpacingMode = Literal["explicit", "auto"]
WallSource = Literal["given", "estimated"]


@dataclass(frozen=True)
class GeneratedVoxelGrid:
    """A generated voxel grid with its generation parameters and warnings.

    Attributes:
        grid: The voxel grid.
        spacing_mode: ``"explicit"`` when the spacing was given, ``"auto"`` otherwise.
        requested_spacing_m: The spacing given or chosen before alignment and cell limit.
        min_voxels_across_wall: Required voxels across the thinnest wall.
        max_cells: Cell limit used.
        thinnest_wall_m: Thinnest wall thickness (given, or the central estimate), or
            ``None`` when it could not be estimated.
        thinnest_wall_source: Where ``thinnest_wall_m`` comes from.
        voxels_across_thinnest_wall: ``thinnest_wall_m`` over the largest voxel edge.
        warnings: Resolution and cell-limit warnings (rule 11).
    """

    grid: VoxelGrid
    spacing_mode: SpacingMode
    requested_spacing_m: tuple[float, float, float]
    min_voxels_across_wall: float
    max_cells: int
    thinnest_wall_m: float | None
    thinnest_wall_source: WallSource | None
    voxels_across_thinnest_wall: float | None
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def has_warnings(self) -> bool:
        """Whether the generation produced at least one warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable grid parameters plus how the grid was generated."""
        provenance = self.grid.to_provenance()
        provenance["generation"] = {
            "spacing_mode": self.spacing_mode,
            "requested_spacing_m": list(self.requested_spacing_m),
            "min_voxels_across_wall": self.min_voxels_across_wall,
            "max_cells": self.max_cells,
            "thinnest_wall_m": self.thinnest_wall_m,
            "thinnest_wall_source": self.thinnest_wall_source,
            "voxels_across_thinnest_wall": self.voxels_across_thinnest_wall,
            "warnings": [
                {
                    "code": w.code.value,
                    "quantity": w.quantity,
                    "value": w.value,
                    "message": w.message,
                }
                for w in self.warnings
            ],
        }
        return provenance


def _isotropic(value: float) -> tuple[float, float, float]:
    return value, value, value


def _requested_spacing(spacing_m: ArrayLike) -> tuple[float, float, float]:
    spacing = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(spacing)) or np.any(spacing <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    x, y, z = (float(v) for v in spacing)
    return x, y, z


def _fit_cell_limit(
    bounds: NDArray[np.float64],
    spacing_m: float,
    alignment: Alignment,
    padding_voxels: int,
    max_cells: int,
) -> tuple[GridLayout, float]:
    """Layout at ``spacing_m``, coarsened isotropically until it has at most ``max_cells``."""
    spacing = spacing_m
    for _ in range(_MAX_CELL_LIMIT_STEPS):
        layout = layout_voxel_grid(
            bounds, _isotropic(spacing), alignment, padding_voxels=padding_voxels
        )
        if layout.cell_count <= max_cells:
            return layout, spacing
        spacing *= (layout.cell_count / max_cells) ** (1.0 / 3.0) * _CELL_LIMIT_MARGIN
    raise RuntimeError("could not meet the cell limit")  # pragma: no cover - converges


def _auto_spacing(
    triangles_m: NDArray[np.float64],
    bounds: NDArray[np.float64],
    min_voxels: float,
    padding_voxels: int,
    max_cells: int,
) -> tuple[float, WallEstimate | None]:
    """Target spacing from the thinnest-wall estimate (see the module docstring)."""
    extents = bounds[1] - bounds[0]
    spacing = float(extents.min()) / _FIRST_PASS_CELLS_ACROSS_MIN_EXTENT
    target = spacing
    estimate: WallEstimate | None = None
    for _ in range(_MAX_SPACING_PASSES):
        layout, used = _fit_cell_limit(bounds, spacing, Alignment.none(), padding_voxels, max_cells)
        limited = used > spacing * (1.0 + COUNT_RTOL)
        estimate = estimate_thinnest_wall(voxelize_triangles(triangles_m, layout))
        if estimate is None:
            if limited:
                break
            spacing = used / 2.0
            continue
        target = (2.0 * estimate.max_distance_m - used) / (min_voxels + 1.0)
        if used <= target * (1.0 + COUNT_RTOL) or limited:
            break
        spacing = target
    if estimate is None:
        raise ValueError(
            "no voxel center lies inside the solid even at the finest spacing allowed by "
            "the cell limit; give spacing_m explicitly or raise max_cells"
        )
    return target, estimate


def _coarse_warning(
    count: float, thickness_m: float, spacing_m: float, minimum: float
) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=count,
        valid_range=voxels_across_wall_range(minimum),
        message=(
            f"only about {count:.2f} voxels across the thinnest wall "
            f"(estimated {thickness_m:.6g} m, voxel {spacing_m:.6g} m); at least "
            f"{minimum:g} are needed for a reliable distance field"
        ),
    )


def _wall_check(
    grid: VoxelGrid, thickness_m: float, source: WallSource, minimum: float
) -> tuple[float, list[RuleWarning]]:
    if source == "given":
        result = voxels_across_wall(thickness_m, grid.spacing_m, min_voxels=minimum)
        return result.value, list(result.warnings)
    count = max(thickness_m, 0.0) / grid.max_spacing_m
    if count >= minimum:
        return count, []
    return count, [_coarse_warning(count, thickness_m, grid.max_spacing_m, minimum)]


def generate_voxel_grid(
    surface_mesh: SurfaceMesh,
    spacing_m: ArrayLike | None = None,
    *,
    alignment: Alignment = DEFAULT_ALIGNMENT,
    min_voxels_across_wall: float = MIN_VOXELS_ACROSS_WALL,
    thinnest_wall_m: float | None = None,
    padding_voxels: int = 1,
    max_cells: int = MAX_CELLS,
) -> GeneratedVoxelGrid:
    """Generate a voxel grid of a closed surface mesh (see the module docstring).

    Args:
        surface_mesh: Watertight surface mesh in meters (ADR 0008: the one surface-mesh
            type, as returned by the model import or built for T0 solids).
        spacing_m: Voxel edge length, one value or one per axis, or ``None`` to choose it
            from the thinnest wall. The bounding-box alignment may reduce it per axis.
        alignment: Grid placement; by default the bounding-box faces lie on voxel faces.
        min_voxels_across_wall: Required voxels across the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest relevant wall. When given it
            replaces the estimate, both for choosing and for checking the spacing.
        padding_voxels: Empty voxel layers on each side; at least 1.
        max_cells: Software limit on the number of cells.

    Returns:
        The grid with its generation parameters and warnings.

    Raises:
        ValueError: For an open mesh, invalid parameters, an alignment that cannot be
            satisfied, or an explicit spacing that exceeds ``max_cells``.
    """
    require_watertight(surface_mesh)
    triangles_m = surface_mesh.triangles_m
    if not (math.isfinite(min_voxels_across_wall) and min_voxels_across_wall > 0.0):
        raise ValueError(
            f"min_voxels_across_wall must be positive and finite, got {min_voxels_across_wall!r}"
        )
    if thinnest_wall_m is not None and not (
        math.isfinite(thinnest_wall_m) and thinnest_wall_m > 0.0
    ):
        raise ValueError(f"thinnest_wall_m must be positive and finite, got {thinnest_wall_m!r}")
    if padding_voxels < 1:
        raise ValueError("padding_voxels must be at least 1 (an empty layer around the solid)")
    if max_cells < (1 + 2 * padding_voxels) ** 3:
        raise ValueError(f"max_cells={max_cells} is too small for any grid")
    corners = triangles_m.reshape(-1, 3)
    bounds = np.stack([corners.min(axis=0), corners.max(axis=0)])

    warnings: list[RuleWarning] = []
    thickness: float | None = thinnest_wall_m
    source: WallSource | None = "given" if thinnest_wall_m is not None else None

    if spacing_m is not None:
        mode: SpacingMode = "explicit"
        requested = _requested_spacing(spacing_m)
        layout = layout_voxel_grid(bounds, requested, alignment, padding_voxels=padding_voxels)
        if layout.cell_count > max_cells:
            raise ValueError(
                f"the grid would have {layout.cell_count} cells, more than max_cells="
                f"{max_cells}; use a coarser spacing or raise max_cells"
            )
        grid = voxelize_triangles(triangles_m, layout)
        if thickness is None:
            estimate = estimate_thinnest_wall(grid)
            if estimate is not None:
                thickness, source = estimate.thickness_m, "estimated"
        check_wall = True
    else:
        mode = "auto"
        if thickness is None:
            target, estimate = _auto_spacing(
                triangles_m, bounds, min_voxels_across_wall, padding_voxels, max_cells
            )
            if estimate is not None:
                thickness, source = estimate.thickness_m, "estimated"
        else:
            target = thickness / min_voxels_across_wall
        requested = _isotropic(target)
        layout, used = _fit_cell_limit(bounds, target, alignment, padding_voxels, max_cells)
        check_wall = used > target * (1.0 + COUNT_RTOL)
        if check_wall:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity="spacing_m",
                    value=used,
                    valid_range=ValidityRange(min=0.0, max=target, unit="m"),
                    message=(
                        f"the cell limit of {max_cells} cells forces a voxel spacing of "
                        f"{used:.6g} m instead of {target:.6g} m"
                    ),
                )
            )
        grid = voxelize_triangles(triangles_m, layout)

    count: float | None = None
    if thickness is not None and source is not None:
        count, wall_warnings = _wall_check(grid, thickness, source, min_voxels_across_wall)
        if check_wall:
            warnings.extend(wall_warnings)
    if not grid.mask.any():
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity="inside_cells",
                value=0.0,
                valid_range=ValidityRange(min=1.0, max=math.inf, unit="1"),
                message="no voxel center lies inside the solid; the spacing is too coarse",
            )
        )

    return GeneratedVoxelGrid(
        grid=grid,
        spacing_mode=mode,
        requested_spacing_m=requested,
        min_voxels_across_wall=float(min_voxels_across_wall),
        max_cells=max_cells,
        thinnest_wall_m=thickness,
        thinnest_wall_source=source,
        voxels_across_thinnest_wall=count,
        warnings=tuple(warnings),
    )
