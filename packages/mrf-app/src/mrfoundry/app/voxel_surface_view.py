"""View data of the voxelized casting and of the places its grid is too coarse (no widget).

Two groups of pure functions turn results of :mod:`mrfoundry.mesh` into data that a 3D view
can draw:

* :func:`voxel_surface_view` turns the boundary surface of the inside voxels
  (:class:`~mrfoundry.mesh.boundary_surface.VoxelBoundarySurface`) into a PyVista mesh, and
  on request the edges of the voxel faces into a mesh of lines.
* :func:`grid_quality_colors` turns the located grid quality
  (:class:`~mrfoundry.mesh.fill_check.LocatedFillCheck`) into one color per triangle of the
  casting model, and :func:`grid_quality_text` gives the legend text of each color.

Coordinates are in meters, exactly as in the results (rule 1: no conversion here), as in
:func:`~mrfoundry.app.field_analysis.polydata_from_surface_mesh`. The colors only tell the
categories apart. They carry no physical meaning.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Final

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication

from mrfoundry.app.demo_model import DEMO_COLOR
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import LocatedFillCheck
from mrfoundry.mesh.boundary_surface import VoxelBoundarySurface

__all__ = [
    "ALL_GRID_QUALITY_CATEGORIES",
    "GRID_QUALITY_COLORS_RGB",
    "MODEL_COLOR_RGB",
    "GridQualityCategory",
    "VoxelSurfaceView",
    "grid_quality_colors",
    "grid_quality_text",
    "voxel_surface_view",
]


class GridQualityCategory(Enum):
    """A way in which the voxel grid is too coarse at a place of the model.

    The members are in the order of precedence: a triangle in more than one category gets
    the color of the first of them that is switched on.
    """

    NO_INSIDE_VOXEL = "no_inside_voxel"
    """Surface with no inside voxel nearby (``LocatedFillCheck.unresolved_surface``)."""
    NO_OUTSIDE_VOXEL = "no_outside_voxel"
    """Surface with no outside voxel nearby (``LocatedFillCheck.unresolved_gap``)."""
    THIN_SECTION = "thin_section"
    """Section with fewer voxels across than required (``LocatedFillCheck.thin_section``)."""


ALL_GRID_QUALITY_CATEGORIES: Final = frozenset(GridQualityCategory)
"""Every category: all of them switched on."""

GRID_QUALITY_COLORS_RGB: Final[Mapping[GridQualityCategory, tuple[int, int, int]]] = (
    MappingProxyType(
        {
            GridQualityCategory.NO_INSIDE_VOXEL: (213, 94, 0),
            GridQualityCategory.NO_OUTSIDE_VOXEL: (204, 121, 167),
            GridQualityCategory.THIN_SECTION: (240, 228, 66),
        }
    )
)
"""Display color of each category, red-green-blue in 0..255 (vermillion, reddish purple and
yellow of the Okabe-Ito colorblind-safe set). A display choice, not a physical constant."""

MODEL_COLOR_RGB: Final[tuple[int, int, int]] = pv.Color(DEMO_COLOR).int_rgb
"""Neutral color of the model, red-green-blue in 0..255: the one the 3D view draws it in."""


@dataclass(frozen=True, eq=False)
class VoxelSurfaceView:
    """The voxelized casting as data for the 3D view, in meters.

    Attributes:
        surface: The triangles of the boundary surface (two per voxel face), in its order.
        edges: The edges of the voxel faces as lines, each edge once and without the
            diagonals that split the faces into triangles; ``None`` when not asked for.
        face_count: Number of voxel faces. A caller can compare it with its face limit
            before it draws the meshes (``VoxelBoundarySurface.face_count`` is the same
            number, known before they are built).
    """

    surface: pv.PolyData
    edges: pv.PolyData | None
    face_count: int


def voxel_surface_view(
    surface: VoxelBoundarySurface, *, with_edges: bool = False
) -> VoxelSurfaceView:
    """Return the boundary surface of the inside voxels as data for the 3D view.

    Args:
        surface: The boundary surface. It may be empty; the meshes are then empty too.
        with_edges: Also return the edges of the voxel faces.
    """
    return VoxelSurfaceView(
        surface=pv.PolyData(np.array(surface.vertices_m), faces=_cells(surface.triangles)),
        edges=(
            pv.PolyData(np.array(surface.vertices_m), lines=_cells(_face_edges(surface)))
            if with_edges
            else None
        ),
        face_count=surface.face_count,
    )


def _cells(indices: NDArray[np.int64]) -> NDArray[np.int64]:
    """The rows of vertex indices as a flat VTK cell array (each row after its length)."""
    count, size = indices.shape
    return np.hstack([np.full((count, 1), size, dtype=np.int64), indices]).ravel()


def _face_edges(surface: VoxelBoundarySurface) -> NDArray[np.int64]:
    """Vertex indices ``(E, 2)`` of the edges of the voxel faces, each edge once."""
    # The two triangles of a face are neighbors in the list, split along the diagonal from
    # the first corner: (0, 1, 2) and (0, 2, 3).
    corners = np.column_stack([surface.triangles[0::2], surface.triangles[1::2, 2]])
    ends = np.stack([corners, np.roll(corners, -1, axis=1)], axis=-1).reshape(-1, 2)
    # One integer per undirected edge, sorted, without the repeats. np.unique gives the same
    # and was the slowest step of this function.
    keys = ends.min(axis=1) * surface.vertex_count + ends.max(axis=1)
    keys.sort()
    first = np.ones(len(keys), dtype=np.bool_)
    first[1:] = keys[1:] != keys[:-1]
    return np.column_stack(np.divmod(keys[first], surface.vertex_count))


def _flags(located: LocatedFillCheck, category: GridQualityCategory) -> NDArray[np.bool_] | None:
    """The triangles in ``category``, or ``None`` when its measure was not taken."""
    match category:
        case GridQualityCategory.NO_INSIDE_VOXEL:
            return located.unresolved_surface
        case GridQualityCategory.NO_OUTSIDE_VOXEL:
            return located.unresolved_gap
        case GridQualityCategory.THIN_SECTION:
            return located.thin_section


def grid_quality_colors(
    mesh: SurfaceMesh,
    located: LocatedFillCheck,
    *,
    shown: Collection[GridQualityCategory] = ALL_GRID_QUALITY_CATEGORIES,
) -> NDArray[np.uint8]:
    """Return the color of each triangle of the model by the located grid quality.

    A triangle flagged by a category in ``shown`` gets its color of
    :data:`GRID_QUALITY_COLORS_RGB` (the first one in the order of
    :class:`GridQualityCategory` when several apply). Every other triangle gets
    :data:`MODEL_COLOR_RGB`: one in no category, one only in categories that are switched
    off, and one whose measure was not taken (a ``None`` flag). The neutral color does not
    say that the grid resolves the place: a triangle without a sample point has no flag
    either (see :class:`~mrfoundry.mesh.fill_check.LocatedFillCheck`).

    Args:
        mesh: The surface mesh that ``located`` was measured on.
        located: The located grid quality of ``mesh``.
        shown: The categories that are switched on; all of them by default.

    Returns:
        ``(n, 3)`` red-green-blue values in 0..255, one row per triangle of ``mesh`` in its
        order: the cell colors of the mesh of
        :func:`~mrfoundry.app.field_analysis.polydata_from_surface_mesh`.

    Raises:
        ValueError: ``located`` has another number of triangles than ``mesh``, so it was
            measured on another mesh.
    """
    count = len(mesh.faces)
    if len(located.samples) != count:
        raise ValueError(
            f"the located grid quality has {len(located.samples)} triangles and the surface "
            f"mesh {count}: it was not measured on this mesh"
        )
    colors = np.empty((count, 3), dtype=np.uint8)
    colors[:] = MODEL_COLOR_RGB
    # The last one written stays, so the categories go from the lowest precedence up.
    for category in reversed(GridQualityCategory):
        flags = _flags(located, category) if category in shown else None
        if flags is not None:
            colors[flags] = GRID_QUALITY_COLORS_RGB[category]
    return colors


def grid_quality_text(category: GridQualityCategory) -> str:
    """Return the legend text of ``category`` in the current UI language."""
    match category:
        case GridQualityCategory.NO_INSIDE_VOXEL:
            return QCoreApplication.translate(
                "VoxelSurfaceView", "Surface with no voxel inside the solid nearby"
            )
        case GridQualityCategory.NO_OUTSIDE_VOXEL:
            return QCoreApplication.translate(
                "VoxelSurfaceView", "Surface with no voxel outside the solid nearby"
            )
        case GridQualityCategory.THIN_SECTION:
            return QCoreApplication.translate(
                "VoxelSurfaceView", "Section with fewer voxels across than required"
            )
