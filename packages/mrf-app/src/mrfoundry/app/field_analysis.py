"""Distance-field analysis of the shown casting model, run off the GUI thread.

The analysis itself lives in the lower layers: ``mrfoundry.mesh`` generates the voxel grid
and decides the thinnest wall (automatic spacing refined until the estimate settles, ADR
0007), and ``mrfoundry.analysis`` computes the Euclidean distance transform (EDT) on it and
returns a :class:`~mrfoundry.analysis.distance_analysis.DistanceAnalysis`, the same result
object the ``mrf analyze`` command stores, so both show the same thinnest wall. This module
only

* converts between the analyzed :class:`~mrfoundry.geometry.SurfaceMesh` (meters) and the
  PyVista mesh the 3D view draws,
* runs both steps in a :class:`AnalysisWorker` thread so the window stays responsive, and
* builds the PyVista slice that the window shows, converting meters to millimeters for
  display (rule 1: unit conversions happen only in the app and on import/export).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PySide6.QtCore import QThread, Signal

from mrfoundry.analysis.distance_analysis import DistanceAnalysis, analyze_distance_field
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.core.units import m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid

__all__ = [
    "AXIS_NAMES",
    "DISTANCE_MM_ARRAY",
    "AnalysisStage",
    "AnalysisWorker",
    "FieldAnalysisResult",
    "distance_slice",
    "polydata_from_surface_mesh",
    "run_field_analysis",
    "slice_position_m",
    "surface_mesh_from_polydata",
]

AXIS_NAMES: tuple[str, str, str] = ("X", "Y", "Z")
"""Axis labels (not translated: they are coordinate names)."""

DISTANCE_MM_ARRAY = "distance_mm"
"""Name of the cell array of a slice, distance to the surface in millimeters."""

_MM_PER_M = m_to_mm(1.0)


class AnalysisStage(IntEnum):
    """Stages reported by the worker; the window turns them into translated text."""

    GENERATING_GRID = 1
    COMPUTING_FIELD = 2


@dataclass(frozen=True)
class FieldAnalysisResult:
    """A generated voxel grid and the distance-field analysis on it.

    Attributes:
        generated: The voxel grid with its generation parameters.
        analysis: The analysis result: distance field, thinnest wall and all warnings.
        elapsed_s: Wall-clock time of grid generation plus distance transform.
    """

    generated: GeneratedVoxelGrid
    analysis: DistanceAnalysis
    elapsed_s: float

    @property
    def field(self) -> DistanceField:
        """The distance field in meters on ``generated.grid``."""
        return self.analysis.field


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


def run_field_analysis(
    surface_mesh: SurfaceMesh,
    report_stage: Callable[[AnalysisStage], None] | None = None,
) -> FieldAnalysisResult:
    """Generate a voxel grid with automatic spacing and analyze its distance field.

    Args:
        surface_mesh: Watertight surface mesh in meters, as kept by the main window.
        report_stage: Optional callable taking an :class:`AnalysisStage`, called before
            each stage.

    Raises:
        ValueError: The surface mesh cannot be voxelized (for example, it is open).
    """
    threads = os.cpu_count() or 1
    start = time.perf_counter()
    if report_stage is not None:
        report_stage(AnalysisStage.GENERATING_GRID)
    generated = generate_voxel_grid(surface_mesh, parallel=threads)
    grid_s = time.perf_counter() - start
    if report_stage is not None:
        report_stage(AnalysisStage.COMPUTING_FIELD)
    analysis = analyze_distance_field(generated, grid_generation_s=grid_s, parallel=threads)
    return FieldAnalysisResult(
        generated=generated, analysis=analysis, elapsed_s=time.perf_counter() - start
    )


class AnalysisWorker(QThread):
    """Run :func:`run_field_analysis` in a background thread.

    Signals are emitted from the worker thread and delivered to receivers in the GUI
    thread through queued connections.
    """

    stage_changed = Signal(int)
    """The analysis entered a new :class:`AnalysisStage` (its integer value)."""
    succeeded = Signal(object)
    """The analysis finished; the argument is a :class:`FieldAnalysisResult`."""
    failed = Signal(str)
    """The analysis failed; the argument is the (English) technical reason."""

    def __init__(self, surface_mesh: SurfaceMesh) -> None:
        super().__init__()
        self._surface_mesh = surface_mesh

    def run(self) -> None:
        try:
            result = run_field_analysis(
                self._surface_mesh, lambda stage: self.stage_changed.emit(int(stage))
            )
        except (ValueError, RuntimeError, MemoryError) as error:
            self.failed.emit(str(error) or type(error).__name__)
            return
        self.succeeded.emit(result)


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
