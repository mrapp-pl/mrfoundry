"""Distance field of a voxel grid, in meters.

The input comes from ``mrfoundry.mesh`` (ADR 0007): the analysis never builds its own grid and
never takes a raw array without its spacing. The value at a voxel inside the solid is a
distance from its center; voxels outside the solid are 0. What the distance is measured to
depends on the input (:attr:`DistanceField.reference`):

* **A generated grid** (:class:`~mrfoundry.mesh.GeneratedVoxelGrid`) knows the surface mesh it
  was made from, and the field is the exact distance to that surface, computed with
  :func:`mrfoundry.mesh.surface_distance.surface_distance` (ADR 0015). Where bodies touch or
  overlap, the surface is that of their union. This is the field of almost every casting.
* **A generated grid of bodies that face each other across a gap narrower than one voxel
  diagonal** (:func:`mrfoundry.mesh.shell_gaps.shells_face_across_gap`) gets the field of a bare
  grid, next. Such gaps are mostly not in the casting but between the facets of two bodies that
  touch on a curved face, and measured to the surface mesh they would cut the metal apart (a
  riser saddled on a cylinder would seem to hang on by a neck of radius 0). The grid
  joins the bodies there, and so does this field. A real gap this narrow can be joined as well; the
  grid generator warns about every such pair of bodies (:mod:`mrfoundry.mesh.near_bodies`).
* **A bare voxel grid** has no surface. Its field is the distance to the center of the nearest
  voxel outside the solid, everything beyond the grid border counting as outside, from the
  Euclidean distance transform (EDT) of the ``edt`` package. It depends on where the grid lies:
  it is never shorter than the distance to the surface, next to a flat face parallel to the
  grid it is longer by up to almost one voxel edge, and elsewhere by up to one voxel diagonal, or
  more next to reentrant edges and narrow gaps (:mod:`.hot_spots`, "Threshold").

Both are stored with float32 precision in a float64 array (:attr:`DistanceField.
computed_dtype`); :meth:`DistanceField.rounding_rtol` bounds the rounding error of each.

The maximum of the exact field is at most the radius of the largest inscribed sphere, and at
most half a voxel diagonal below it: the center of that sphere is seldom a voxel center.

Note: the radius of the largest inscribed sphere is not the modulus V/A (for example, a cube of
edge a has an inscribed radius a/2 but a modulus a/6). The modulus is computed as V/A of a
region of the voxel grid in :mod:`mrfoundry.analysis.modulus` (ADR 0005, option 1), not from
this field; the shape-factor values r/k there use its maximum for comparison only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import edt
import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis._checks import thread_count
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh import GeneratedVoxelGrid, VoxelGrid
from mrfoundry.mesh.generate import finer_spacing_possible
from mrfoundry.mesh.resolution import (
    EDT_MAX_SQUARED_EXTENT_M2,
    EDT_MIN_SQUARED_SPACING_M2,
    EDT_THREADS,
    check_edt_float32_range,
)
from mrfoundry.mesh.shell_gaps import shells_face_across_gap
from mrfoundry.mesh.surface_distance import require_mesh_in_grid, surface_distance

if TYPE_CHECKING:
    from mrfoundry.geometry.material_surface import MaterialSurface
    from mrfoundry.geometry.shells import ShellStructure
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "EDT_MAX_SQUARED_EXTENT_M2",
    "EDT_MIN_SQUARED_SPACING_M2",
    "EDT_ROUNDING_EPS_OFFSET",
    "EDT_ROUNDING_EPS_PER_VOXEL",
    "SURFACE_ROUNDING_EPS64",
    "DistanceField",
    "DistanceReference",
    "distance_field_m",
    "exact_field_surface",
    "gap_within_a_body",
]

EDT_ROUNDING_EPS_OFFSET = 1.0
"""Constant part of the bound on the relative rounding error of one distance of the ``edt``
package (:attr:`DistanceReference.OUTSIDE_VOXEL_CENTER`), in machine epsilons of the type the
distances were computed in. A numerical tolerance, not a physical constant (see
:meth:`DistanceField.rounding_rtol`)."""

EDT_ROUNDING_EPS_PER_VOXEL = 0.25
"""Part of the bound on the relative rounding error of one ``edt`` distance that grows with the
distance counted in voxels of the smallest edge, in machine epsilons per voxel.

A numerical tolerance, not a physical constant. Measured against exact float64 distances
with ``edt`` 3.1.2 (float32): the worst relative error was about 0.4 eps at 1 voxel, 3.4 eps
at 32, 8.3 eps at 128, 49 eps at 512 and 157 eps at 2048 voxels, roughly 0.1 eps per voxel
for long distances. The bound ``eps * (1 + 0.25 * voxels)`` keeps a margin of at least 2.5
over those values; ``tests/test_edt_field.py`` checks it on lines of up to 4096
voxels (distances up to 2048 voxels)."""

SURFACE_ROUNDING_EPS64 = 16.0
"""Bound on the float64 rounding error of one exact distance to the surface
(:attr:`DistanceReference.SURFACE`) before it is stored, in float64 epsilons of the largest
coordinate of the grid. A numerical tolerance, not a physical constant.

The query subtracts coordinates of that size, one rounding each, and forms the foot of the
perpendicular from the differences: a small multiple of half an epsilon (the accuracy note in
``packages/mrf-native/src/triangle_bvh.cpp``). 16 leaves a margin; ``tests/test_edt_field.py``
checks it far from the origin, where this term decides."""

_FLOAT64 = np.dtype(np.float64)

# The float32 range limits of edt and their check live in mrfoundry.mesh, which also
# computes a distance field for the thinnest-wall estimate (#1643); they are re-exported
# here unchanged.


class DistanceReference(StrEnum):
    """What the values of a distance field are measured to."""

    SURFACE = "surface"
    """The surface of the solid: the exact distance to the surface mesh."""
    OUTSIDE_VOXEL_CENTER = "outside_voxel_center"
    """The center of the nearest voxel outside the solid."""


@dataclass(frozen=True, eq=False)
class DistanceField:
    """A distance field together with the grid it was computed on.

    Attributes:
        grid: The voxel grid.
        values_m: Read-only float64 array of the grid's shape, distance in meters from each
            inside voxel center to :attr:`reference`, positive inside the solid, 0 outside.
        computed_dtype: Floating-point type that sets the precision of the distances.
            ``values_m`` is always float64 but carries only the precision of this type
            (float32 for both fields of :func:`distance_field_m`).
        reference: What the distances are measured to.
        triangle: Read-only int32 array of the grid's shape for a field measured to the
            surface: row in ``SurfaceMesh.faces`` of the triangle nearest to each inside voxel
            center, -1 outside. ``None`` when it is not known (a field of a bare grid, or one
            read from a file).
        surface_mesh: The surface mesh the grid was generated from, for the analyses that need
            it (:mod:`.hot_spots`, "Bodies"). ``None`` when it is not known: a bare grid, or a
            field read from a file whose reader did not add it.
        finer_possible: Whether a warning may advise a finer voxel spacing: not when the cell
            limit set that of the grid (:func:`mrfoundry.mesh.generate.finer_spacing_possible`).
    """

    grid: VoxelGrid
    values_m: NDArray[np.float64]
    computed_dtype: np.dtype[Any] = _FLOAT64
    reference: DistanceReference = DistanceReference.OUTSIDE_VOXEL_CENTER
    triangle: NDArray[np.int32] | None = None
    surface_mesh: SurfaceMesh | None = field(default=None, repr=False)
    finer_possible: bool = True

    def __post_init__(self) -> None:
        if self.values_m.shape != self.grid.shape:
            raise ValueError(
                f"field shape {self.values_m.shape} does not match grid shape {self.grid.shape}"
            )
        dtype = np.dtype(self.computed_dtype)
        if not np.issubdtype(dtype, np.floating):
            raise ValueError(f"computed_dtype must be a floating-point type, got {dtype}")
        object.__setattr__(self, "computed_dtype", dtype)
        object.__setattr__(self, "reference", DistanceReference(self.reference))
        if self.triangle is not None and self.triangle.shape != self.grid.shape:
            raise ValueError(
                f"triangle shape {self.triangle.shape} does not match grid shape {self.grid.shape}"
            )

    @property
    def max_m(self) -> float:
        """Largest distance in the field."""
        return float(self.values_m.max())

    def rounding_rtol(self, distance_m: float) -> float:
        """Bound on the relative rounding error of a distance of this field.

        Two distances that differ by less than this are not distinguishable in the precision
        of the field. With ``eps`` the machine epsilon of :attr:`computed_dtype`:

        * measured to the surface: ``eps / 2`` for the one rounding when the value is stored,
          plus the float64 noise of the query, :data:`SURFACE_ROUNDING_EPS64` float64
          epsilons of the largest coordinate of the grid, relative to the distance. The first
          part decides unless the distance is below about 1e-7 of the coordinates. It holds
          for a distance of at least the smallest normal number of the type;
        * measured to the nearest outside voxel center:
          ``eps * (EDT_ROUNDING_EPS_OFFSET + EDT_ROUNDING_EPS_PER_VOXEL * n)``, with ``n`` the
          distance in voxels of the smallest edge (the ``edt`` package computes in this type
          throughout).

        Args:
            distance_m: The distance, e.g. :attr:`max_m`.
        """
        eps = float(np.finfo(self.computed_dtype).eps)
        if self.reference is DistanceReference.SURFACE:
            if distance_m == 0.0:
                return 0.5 * eps
            low = np.asarray(self.grid.origin_m)
            high = low + np.asarray(self.grid.shape) * np.asarray(self.grid.spacing_m)
            largest_m = float(np.maximum(np.abs(low), np.abs(high)).max())
            noise_m = SURFACE_ROUNDING_EPS64 * float(np.finfo(np.float64).eps) * largest_m
            return 0.5 * eps + noise_m / abs(distance_m)
        voxels = abs(distance_m) / min(self.grid.spacing_m)
        return eps * (EDT_ROUNDING_EPS_OFFSET + EDT_ROUNDING_EPS_PER_VOXEL * voxels)


def exact_field_surface(
    grid: VoxelGrid, surface_mesh: SurfaceMesh, *, parallel: int = 1
) -> MaterialSurface | None:
    """The surface the exact field of a grid is measured to, or ``None`` when separate bodies of
    its mesh face each other across less than a voxel diagonal, so that the field of a bare grid
    is used instead (module docstring).

    Args:
        grid: The voxel grid generated from ``surface_mesh``.
        surface_mesh: The watertight surface mesh.
        parallel: Number of threads, at least 1. It does not change the result.
    """
    structure = find_shells(surface_mesh)
    surface = material_surface(surface_mesh, structure)
    near = _face_across_gap(grid, surface_mesh, structure, surface, None, parallel)
    return None if near else surface


def gap_within_a_body(grid: VoxelGrid, surface_mesh: SurfaceMesh, *, parallel: int = 1) -> bool:
    """Whether shells of one body, which touch or overlap, face each other across less than a voxel
    diagonal: a sharp notch, or slits between the facets of curved faces.

    Such a gap alone is reason enough for :func:`exact_field_surface` to give ``None``. The gaps
    between separate bodies are left out. The arguments are those of that function.
    """
    structure = find_shells(surface_mesh)
    surface = material_surface(surface_mesh, structure)
    body_of_face = separate_bodies(surface_mesh, structure)
    return _face_across_gap(grid, surface_mesh, structure, surface, body_of_face, parallel)


def _face_across_gap(
    grid: VoxelGrid,
    surface_mesh: SurfaceMesh,
    structure: ShellStructure,
    surface: MaterialSurface,
    body_of_face: NDArray[np.int64] | None,
    parallel: int,
) -> bool:
    return shells_face_across_gap(
        surface_mesh,
        structure,
        surface,
        width_m=math.hypot(*grid.spacing_m),
        sample_step_m=min(grid.spacing_m),
        body_of_face=body_of_face,
        threads=parallel,
    )


def distance_field_m(grid: VoxelGrid | GeneratedVoxelGrid, *, parallel: int = 1) -> DistanceField:
    """Compute the distance field of a grid.

    Args:
        grid: A grid from :func:`mrfoundry.mesh.generate_voxel_grid`, for the exact distance to
            its surface mesh; or a bare voxel grid (or a generated grid without its surface
            mesh), for the distance to the nearest outside voxel center. A generated grid also
            gets the latter when bodies of its mesh face each other across less than a voxel
            diagonal (module docstring). Anisotropic spacing is supported.
        parallel: Number of threads of the exact distance, at least 1. It does not change the
            values. The transform of the ``edt`` package does not use it: it runs on
            :data:`~mrfoundry.mesh.resolution.EDT_THREADS`.

    Returns:
        The distance field with its grid. :attr:`DistanceField.reference` tells which it is.

    Raises:
        TypeError: If ``grid`` is not a :class:`~mrfoundry.mesh.VoxelGrid` or
            :class:`~mrfoundry.mesh.GeneratedVoxelGrid`, or if ``parallel`` is not an integer
            (any integer type except ``bool`` is accepted).
        ValueError: If ``parallel`` is below 1, or if the squared distances of the grid
            leave the normal float32 range: the squared smallest voxel edge is below
            :data:`EDT_MIN_SQUARED_SPACING_M2`, or the sum of the squared grid extents is
            above :data:`EDT_MAX_SQUARED_EXTENT_M2` (see
            :func:`mrfoundry.mesh.resolution.check_edt_float32_range`). Also if the surface
            mesh of a generated grid does not fit in the grid.
    """
    surface_mesh = None
    finer_possible = True
    if isinstance(grid, GeneratedVoxelGrid):
        finer_possible = finer_spacing_possible(grid.warnings)
        surface_mesh = grid.surface_mesh
        grid = grid.grid
    if not isinstance(grid, VoxelGrid):
        raise TypeError(
            f"distance_field_m takes a VoxelGrid or GeneratedVoxelGrid, got {type(grid).__name__}"
        )
    threads = thread_count(parallel)
    check_edt_float32_range(grid)
    if surface_mesh is not None:
        require_mesh_in_grid(surface_mesh, grid)
        surface = exact_field_surface(grid, surface_mesh, parallel=threads)
        if surface is not None:
            exact = surface_distance(grid, surface_mesh, parallel=threads, surface=surface)
            values = exact.distance_m.astype(np.float64)
            values.flags.writeable = False
            return DistanceField(
                grid=grid,
                values_m=values,
                computed_dtype=np.dtype(np.float32),
                reference=DistanceReference.SURFACE,
                triangle=exact.triangle,
                surface_mesh=surface_mesh,
                finer_possible=finer_possible,
            )
    # The edt package needs a writable buffer; the grid mask is read-only.
    data = np.array(grid.mask, order="C", copy=True)
    distance = edt.edt(
        data,
        anisotropy=grid.spacing_m,
        black_border=True,
        parallel=EDT_THREADS,
    )
    values = np.asarray(distance, dtype=np.float64)
    values.flags.writeable = False
    return DistanceField(
        grid=grid,
        values_m=values,
        computed_dtype=np.dtype(distance.dtype),
        surface_mesh=surface_mesh,
        finer_possible=finer_possible,
    )
