"""The order in which a casting fills, as an approximate preview (ADR 0023).

:func:`preview_filling` generates the voxel grid of a surface mesh and runs
:func:`mrfoundry.analysis.fill_order.fill_order` on it, which has the method and its limits. Nothing
is stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from mrfoundry.analysis.fill_order import FillIngate, FillOrder, fill_order
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid

__all__ = ["FillPreview", "preview_filling"]


@dataclass(frozen=True, eq=False)
class FillPreview:
    """The order of filling of a casting, with the grid it was calculated on.

    Attributes:
        order: the result.
        generated: the voxel grid with its own checks.
    """

    order: FillOrder
    generated: GeneratedVoxelGrid

    @property
    def warnings(self) -> tuple[RuleWarning, ...]:
        """The warnings of the grid and of the order of filling."""
        return (*self.generated.warnings, *self.order.warnings)


def preview_filling(
    mesh: SurfaceMesh,
    up: Sequence[float],
    flow_m3_per_s: float,
    ingates: Sequence[FillIngate],
    *,
    gravity_m_per_s2: float | None = None,
    spacing_m: float | None = None,
    thinnest_wall_m: float | None = None,
    parallel: int = 1,
) -> FillPreview:
    """The order in which the casting ``mesh`` fills through ``ingates``.

    Args:
        mesh: Watertight surface mesh of everything the metal fills, in meters.
        up: Direction to the mold top; along an axis of the model.
        flow_m3_per_s: Volume flow of all ingates together; the largest one if it changes.
        ingates: At least one.
        gravity_m_per_s2: Gravitational acceleration, only to check the ingate velocity.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest wall, instead of the estimate.
        parallel: Number of threads for the grid. The result does not depend on it.

    Raises:
        ValueError: As :func:`~mrfoundry.mesh.generate_voxel_grid` and
            :func:`~mrfoundry.analysis.fill_order.fill_order`.
    """
    generated = generate_voxel_grid(
        mesh, spacing_m, thinnest_wall_m=thinnest_wall_m, parallel=parallel
    )
    order = fill_order(
        generated.grid, up, flow_m3_per_s, ingates, gravity_m_per_s2=gravity_m_per_s2
    )
    return FillPreview(order=order, generated=generated)
