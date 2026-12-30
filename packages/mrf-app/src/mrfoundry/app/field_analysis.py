"""Display helpers of the distance-field preview.

The analysis itself is not here: the window runs ``mrfoundry.workflow`` in a background
thread (:mod:`mrfoundry.app.analysis_worker`), the same functions as the ``mrf analyze``
command, so both show the same numbers. This module only

* converts between a :class:`~mrfoundry.geometry.SurfaceMesh` (meters) and the PyVista mesh
  the 3D view draws,
* collects what the window shows of one analysis in a :class:`ShownAnalysis`, built from
  the workflow's result object (a stored :class:`~mrfoundry.project.AnalysisRecord`, or a
  :class:`~mrfoundry.workflow.CastingModelAnalysis` without a project), and
* builds the PyVista slice that the window shows, converting meters to millimeters for
  display (rule 1: unit conversions happen only in the app and on import/export).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pyvista as pv
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.app.flat_walls_text import FlatWallsText
from mrfoundry.app.time_text import total_time_s
from mrfoundry.core.units import m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import AnalysisRecord, AnalysisWarning, ModulusRecord
from mrfoundry.workflow import CastingModelAnalysis

__all__ = [
    "AXIS_NAMES",
    "DISTANCE_MM_ARRAY",
    "ShownAnalysis",
    "distance_slice",
    "polydata_from_surface_mesh",
    "slice_position_m",
    "surface_mesh_from_polydata",
]

AXIS_NAMES: tuple[str, str, str] = ("X", "Y", "Z")
"""Axis labels (not translated: they are coordinate names)."""

DISTANCE_MM_ARRAY = "distance_mm"
"""Name of the cell array of a slice, distance to the surface in millimeters."""

_MM_PER_M = m_to_mm(1.0)


def _stored_denser_spacing(grid: Mapping[str, Any]) -> tuple[float | None, bool]:
    """The proposed denser voxel spacing of a stored grid record, and whether it is confirmed.

    ``(None, False)`` for a grid without a proposal, an analysis stored before the proposal
    was recorded, or anything but a positive, finite length (the record is plain JSON).
    """
    generation = grid.get("generation")
    if not isinstance(generation, Mapping):
        return None, False
    spacing = generation.get("denser_spacing_m")
    if isinstance(spacing, bool) or not isinstance(spacing, int | float):
        return None, False
    try:
        usable = spacing > 0 and math.isfinite(m_to_mm(float(spacing)))
    except OverflowError:  # an integer too large for a float
        usable = False
    if not usable:
        return None, False
    return float(spacing), generation.get("denser_spacing_confirmed") is True


@dataclass(frozen=True, eq=False)
class ShownAnalysis:
    """What the window shows of one distance-field analysis.

    Every number is taken unchanged from the workflow's result object: the stored
    :class:`~mrfoundry.project.AnalysisRecord` when a project is open (the record that
    ``mrf analyze`` prints), or the :class:`~mrfoundry.workflow.CastingModelAnalysis` of a
    model without a project.

    Attributes:
        field: The distance field with its grid, in meters.
        spacing_m: Voxel edge lengths along x, y and z.
        max_distance_m: Radius of the largest sphere inside the casting, or the largest value of
            the distance field when ``sampled_max_distance_m`` is ``None``.
        thinnest_wall_m: The thinnest wall of the analysis, or ``None``.
        thinnest_wall_source: ``"given"``, ``"estimated"`` or ``None``.
        thinnest_wall_uncertainty_m: Stated uncertainty of an estimated thinnest wall, or
            ``None`` (a given wall, an estimate of fewer than four voxels, or an analysis
            stored before it was recorded).
        voxels_across_thinnest_wall: Thinnest wall over the largest voxel edge.
        min_voxels_across_wall: Required voxels across the thinnest wall.
        warnings: Warnings of the import (stored analyses only) and of the analysis.
        elapsed_s: Sum of the recorded stage times.
        record: The stored entry, or ``None`` for an analysis without a project.
        modulus: The solidification modulus of the whole casting, or ``None`` for an
            analysis stored before it was computed.
        denser_spacing_m: Largest voxel edge of the denser grid that the thin-section
            warning proposes, or ``None`` when none is proposed or it was not recorded.
        denser_spacing_confirmed: Whether that grid is known to be within the tolerance of
            the check; otherwise it may need a further refinement.
        first_spacing_m: Largest voxel edge of the first automatic grid, when a second, finer
            one was made because the first one left hot spots unclear; else ``None``.
        overwritten: Whether another program replaced the project file right after this analysis
            was stored in it, so that ``record`` is not in the file.
        sampled_max_distance_m: Largest value of the distance field when ``max_distance_m`` was
            searched between the voxel centers, else ``None``.
        flat_walls: The figures about the flat walls on the grid. They are known only for an
            analysis that just ran: a stored one does not hold them, and then this is ``None``.
        flat_walls_failed: Whether the analysis just ran, but these figures could not be calculated.
    """

    field: DistanceField
    spacing_m: tuple[float, float, float]
    max_distance_m: float
    thinnest_wall_m: float | None
    thinnest_wall_source: str | None
    voxels_across_thinnest_wall: float | None
    min_voxels_across_wall: float
    warnings: tuple[AnalysisWarning, ...]
    elapsed_s: float
    record: AnalysisRecord | None = None
    thinnest_wall_uncertainty_m: float | None = None
    modulus: ModulusRecord | None = None
    denser_spacing_m: float | None = None
    denser_spacing_confirmed: bool = False
    first_spacing_m: float | None = None
    overwritten: bool = False
    sampled_max_distance_m: float | None = None
    flat_walls: FlatWallsText | None = None
    flat_walls_failed: bool = False

    @classmethod
    def from_record(cls, record: AnalysisRecord, field: DistanceField) -> ShownAnalysis:
        """Show a stored analysis with its distance field (computed now or read back)."""
        denser_spacing_m, denser_spacing_confirmed = _stored_denser_spacing(record.grid)
        return cls(
            field=field,
            spacing_m=record.spacing_m,
            max_distance_m=record.max_distance_m,
            thinnest_wall_m=record.thinnest_wall_m,
            thinnest_wall_source=record.thinnest_wall_source,
            voxels_across_thinnest_wall=record.voxels_across_thinnest_wall,
            min_voxels_across_wall=record.min_voxels_across_wall,
            warnings=tuple(record.warnings),
            elapsed_s=total_time_s(record.timings_s.values()),
            record=record,
            thinnest_wall_uncertainty_m=record.thinnest_wall_uncertainty_m,
            modulus=record.modulus,
            denser_spacing_m=denser_spacing_m,
            denser_spacing_confirmed=denser_spacing_confirmed,
            first_spacing_m=record.first_grid_spacing_m,
            sampled_max_distance_m=record.sampled_max_distance_m,
        )

    @classmethod
    def from_model_analysis(cls, result: CastingModelAnalysis) -> ShownAnalysis:
        """Show an analysis of a model without a project (nothing is stored)."""
        analysis = result.analysis
        generated = analysis.generated
        return cls(
            field=analysis.field,
            spacing_m=analysis.grid.spacing_m,
            max_distance_m=analysis.max_distance_m,
            sampled_max_distance_m=(
                None if analysis.inscribed is None else analysis.sampled_max_distance_m
            ),
            thinnest_wall_m=analysis.thinnest_wall_m,
            thinnest_wall_source=analysis.thinnest_wall_source,
            voxels_across_thinnest_wall=analysis.voxels_across_thinnest_wall,
            min_voxels_across_wall=analysis.min_voxels_across_wall,
            warnings=result.warnings,
            elapsed_s=result.total_time_s,
            thinnest_wall_uncertainty_m=analysis.thinnest_wall_uncertainty_m,
            modulus=result.modulus_record,
            denser_spacing_m=generated.denser_spacing_m if generated is not None else None,
            denser_spacing_confirmed=(
                generated is not None and generated.denser_spacing_confirmed is True
            ),
            first_spacing_m=None if result.first_grid is None else max(result.first_grid.spacing_m),
        )

    @property
    def shape(self) -> tuple[int, int, int]:
        """Number of voxels along x, y and z."""
        return self.field.grid.shape

    @property
    def inside_count(self) -> int:
        """Number of voxels inside the solid."""
        return self.field.grid.inside_count

    @property
    def max_spacing_m(self) -> float:
        """Largest voxel edge."""
        return max(self.spacing_m)

    @property
    def created_at(self) -> datetime | None:
        """When the stored analysis ran (UTC), or ``None`` without a project."""
        return self.record.created_at if self.record is not None else None


def surface_mesh_from_polydata(mesh: pv.DataSet) -> SurfaceMesh:
    """Return the triangulated boundary of a PyVista mesh built in code (the demo solid).

    Casting model files never come through here: they are imported by
    ``mrfoundry.workflow.import_casting_model`` (ADR 0008). Coincident points are merged so
    that a closed surface is watertight, as the voxel grid generator requires. Coordinates
    are taken as they are (meters).
    """
    surface = (
        mesh if isinstance(mesh, pv.PolyData) else mesh.extract_surface(algorithm="dataset_surface")
    )
    surface = surface.triangulate().clean()
    faces = np.asarray(surface.faces).reshape(-1, 4)[:, 1:]
    return SurfaceMesh.from_arrays(np.asarray(surface.points, dtype=np.float64), faces)


def polydata_from_surface_mesh(mesh: SurfaceMesh) -> pv.PolyData:
    """Return a PyVista mesh of ``mesh`` for the 3D view, in meters."""
    faces = np.hstack([np.full((len(mesh.faces), 1), 3, dtype=np.int64), mesh.faces]).ravel()
    return pv.PolyData(np.array(mesh.vertices_m), faces)


def slice_position_m(field: DistanceField, axis: int, index: int) -> float:
    """Coordinate (meters) of the voxel-center plane ``index`` along ``axis``."""
    return float(field.grid.centers_m(axis)[index])


def distance_slice(field: DistanceField, axis: int, index: int) -> pv.ImageData:
    """Return one voxel layer of the field as a flat image in meters.

    The image lies in the plane of the voxel centers of layer ``index`` along ``axis``;
    each of its cells is one voxel of that layer. The cell array :data:`DISTANCE_MM_ARRAY`
    holds the distance in millimeters inside the solid and NaN outside, so the outside
    can be drawn transparent.

    Raises:
        IndexError: ``axis`` or ``index`` is outside the grid.
    """
    grid = field.grid
    if axis not in (0, 1, 2):
        raise IndexError(f"axis must be 0, 1 or 2, got {axis}")
    if not 0 <= index < grid.shape[axis]:
        raise IndexError(f"slice index {index} outside 0..{grid.shape[axis] - 1}")
    values_m = np.take(field.values_m, index, axis=axis)
    inside = np.take(grid.mask, index, axis=axis)
    values_mm: NDArray[np.float64] = np.where(inside, values_m * _MM_PER_M, np.nan)

    dimensions = [n + 1 for n in grid.shape]
    dimensions[axis] = 1
    origin = list(grid.origin_m)
    origin[axis] = slice_position_m(field, axis, index)
    image = pv.ImageData(dimensions=dimensions, spacing=grid.spacing_m, origin=origin)
    # VTK orders cells with x fastest: Fortran order of the remaining two axes.
    image.cell_data[DISTANCE_MM_ARRAY] = values_mm.ravel(order="F")
    return image
