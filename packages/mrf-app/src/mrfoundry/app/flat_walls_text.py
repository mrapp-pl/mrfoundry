"""The figures about flat walls on the voxel grid, as ``mrf analyze`` and the desktop app show them.

Both compare the flat walls along the grid axes with the grid
(:mod:`mrfoundry.mesh.wall_thickness`) and take the finished number texts from here, so both show
the same digits. The words around them are in :mod:`mrfoundry.app.cli_analysis` and, translated, in
:mod:`mrfoundry.app.field_panel`.

The comparison needs the voxel grid and the surface mesh and takes about a second for a large model,
so the desktop app makes it in the job of the analysis (:mod:`mrfoundry.app.child_jobs`). It is not
stored in a project. This module does not import Qt, and it loads the mesh modules only for the
comparison itself.

Nothing here is a warning; only the proposal of a better spacing has a limit.
:attr:`FlatWallsText.share_percent` belongs next to the error: curved and oblique walls are
not compared.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from mrfoundry.app.wall_text import format_length_mm
from mrfoundry.core.units import format_significant, m2_to_cm2, m_to_mm

if TYPE_CHECKING:
    from mrfoundry.core.validity import RuleWarning
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.mesh import FlatWall, VoxelGrid

__all__ = [
    "BetterSpacingText",
    "FlatWallText",
    "FlatWallsText",
    "WallErrorText",
    "flat_walls_text",
    "percent_text",
]

_MORE_DIGITS: Final = 8
"""Significant digits of two thicknesses that are the same text with fewer (not a physical
constant)."""


@dataclass(frozen=True)
class FlatWallText:
    """Where a wall is and how large: the axis across it, its two faces, thickness and area."""

    axis: str
    start_mm: str
    end_mm: str
    thickness_mm: str
    area_cm2: str


@dataclass(frozen=True)
class WallErrorText:
    """The wall with the largest relative thickness error on the grid.

    Attributes:
        wall: The wall, with its true thickness.
        error_percent: The size of the error, without a sign.
        too_thin: Whether the wall is too thin on the grid; otherwise it is too thick.
        grid_thickness_mm: Its thickness on the grid.
        voxels: The voxels across it.
    """

    wall: FlatWallText
    error_percent: str
    too_thin: bool
    grid_thickness_mm: str
    voxels: int


@dataclass(frozen=True)
class BetterSpacingText:
    """A voxel spacing that fits the walls on the grid better.

    Attributes:
        spacing_mm: The spacing, to be given for the next analysis.
        error_percent: The largest error it leaves, never rounded down; ``None`` for no error.
        cell_factor: How many times as many voxels its grid has.
    """

    spacing_mm: str
    error_percent: str | None
    cell_factor: str


@dataclass(frozen=True)
class FlatWallsText:
    """The figures about the flat walls along the grid axes.

    Attributes:
        share_percent: The share of the surface that the walls on the grid make up, or ``None``
            when there is no such wall and so no error to state.
        worst: The wall with the largest error, or ``None`` when no wall has one.
        better: A spacing with a smaller error, or ``None`` when there is none to propose,
            also because it could join bodies that nearly touch.
        missing_count: The number of walls that the grid misses completely.
        largest_missing: The one of them with the largest area, or ``None`` without any.
    """

    share_percent: str | None
    worst: WallErrorText | None = None
    better: BetterSpacingText | None = None
    missing_count: int = 0
    largest_missing: FlatWallText | None = None


def flat_walls_text(
    grid: VoxelGrid, surface_mesh: SurfaceMesh, warnings: Iterable[RuleWarning]
) -> FlatWallsText:
    """Compare the flat walls of ``surface_mesh`` with ``grid``, which was filled from it.

    ``warnings`` are those of the analysis on ``grid``. When one is about bodies that nearly touch,
    only a spacing that surely keeps them apart is proposed: the walls alone do not tell whether a
    grid joins two bodies (issue #3197).
    """
    from mrfoundry.app.near_bodies_advice import surely_keeps_bodies_apart
    from mrfoundry.mesh import better_spacing, flat_walls
    from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY

    walls = flat_walls(grid, surface_mesh)
    worst: WallErrorText | None = None
    better: BetterSpacingText | None = None
    if (wall := walls.worst) is not None:
        true_mm, grid_mm = map(format_length_mm, (wall.thickness_m, wall.grid_thickness_m))
        if true_mm == grid_mm:
            true_mm, grid_mm = (
                format_significant(m_to_mm(value), _MORE_DIGITS)
                for value in (wall.thickness_m, wall.grid_thickness_m)
            )
        worst = WallErrorText(
            wall=_wall_text(wall, true_mm),
            error_percent=percent_text(abs(wall.error)),
            too_thin=wall.error < 0,
            grid_thickness_mm=grid_mm,
            voxels=wall.voxels,
        )
        proposed = better_spacing(walls, grid, surface_mesh)
        if proposed is not None and all(
            surely_keeps_bodies_apart(proposed.spacing_m, warning.message)
            for warning in warnings
            if warning.quantity == NEAR_BODIES_QUANTITY
        ):
            better = BetterSpacingText(
                spacing_mm=format_length_mm(proposed.spacing_m),
                error_percent=(
                    None if proposed.error == 0.0 else percent_text(proposed.error, up=True)
                ),
                cell_factor=format_significant(proposed.cell_count / grid.mask.size, 2),
            )
    missing = walls.missing
    return FlatWallsText(
        share_percent=percent_text(walls.surface_share) if walls.on_grid else None,
        worst=worst,
        better=better,
        missing_count=len(missing),
        largest_missing=(
            _wall_text(missing[0], format_length_mm(missing[0].thickness_m)) if missing else None
        ),
    )


def _wall_text(wall: FlatWall, thickness_mm: str) -> FlatWallText:
    return FlatWallText(
        axis="xyz"[wall.axis],
        start_mm=format_length_mm(wall.start_m),
        end_mm=format_length_mm(wall.end_m),
        thickness_mm=thickness_mm,
        area_cm2=format_significant(m2_to_cm2(wall.area_m2), 3),
    )


def percent_text(share: float, *, up: bool = False) -> str:
    """A share in percent, without the sign %: two digits, without decimals from 10 % on.

    With ``up`` it is never below ``share``.
    """
    percent = 100.0 * share
    digits = 0 if percent >= 10.0 or percent <= 0.0 else 1 - math.floor(math.log10(percent))
    if up:
        # A value that is exact but for rounding keeps its text.
        percent = math.ceil(percent * 10.0**digits * (1.0 - 1e-9)) / 10.0**digits
    return f"{percent:.0f}" if percent >= 10.0 else format_significant(percent, 2)
