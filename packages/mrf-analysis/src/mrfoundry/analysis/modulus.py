"""Solidification modulus M = V/A of a region of the voxel grid (ADR 0005).

ADR 0005 proposes two ways to get a modulus from the voxel analysis:

1. **V/A of a region** (the basis). A region is a set of voxels inside the solid, given as
   a label array on the grid: the whole casting in M0, a feeding zone once the zones are
   segmented (M1). :func:`region_modulus` computes

   * ``V``: the number of voxels of the region times the voxel volume;
   * ``A``: the **cooling surface** of the region, the part of the casting surface that
     belongs to the region. It is taken from the surface mesh, not counted from voxel
     faces: the faces of a voxel staircase overestimate the area of an oblique or curved
     surface (by up to a factor of ``sqrt(3)``), however fine the grid. A point of the
     surface belongs to the region of the nearest labeled voxel center in the 3 x 3 x 3
     voxel neighborhood of the voxel that contains it (see "Surface attribution" below).
   * Only surface on the **boundary of the material** enters ``A``. Where separate bodies
     of the model touch (a riser standing on a face of the casting, a plate split into two
     bodies) or overlap, the faces that lie against or inside another body are surface of
     the mesh but not of the casting: the metal does not cool through them. See "Internal
     surface" below.
   * The **contact sections** with neighboring regions are not part of the casting
     surface, so they never enter ``A``: a zone does not cool through the section it shares
     with a neighboring zone. Their area is reported (``contact_area_m2``) for information,
     counted from the voxel faces between the region and another labeled region, so it
     carries the staircase overestimate of an oblique section.

   :func:`casting_modulus` is the M0 case: the whole casting is one region, so ``A`` is the
   area of the casting surface and the contact area is zero.

2. **Shape factor** (a comparison only, never the reported modulus):
   :func:`shape_factor_modulus_m` gives ``r / k`` with ``k`` = 1 for a plate, 2 for a
   cylinder and 3 for a sphere, ``r`` being the radius of the largest inscribed sphere (the
   maximum of the distance field approximates it). These factors are not literature
   constants: they follow from ``V/A`` of the ideal solids. An infinite plate of thickness
   ``2 r`` has ``V/A = (2 r S) / (2 S) = r``; an infinite cylinder of radius ``r`` has
   ``V/A = (pi r^2 L) / (2 pi r L) = r / 2``; a sphere of radius ``r`` has
   ``V/A = (4/3 pi r^3) / (4 pi r^2) = r / 3``.

Surface attribution
-------------------

Every triangle of the surface mesh is split into ``s x s`` congruent sub-triangles, with
``s`` chosen so that a sub-triangle edge is at most the smallest voxel edge
(:data:`SURFACE_SAMPLES_PER_VOXEL_EDGE` per edge); the centroid of each sub-triangle carries
its area. The areas of all sub-triangles add up to the triangle area exactly, so a region
that owns the whole surface gets exactly the mesh area: the only discretization error of
``A`` is the attribution along the borders between regions, at most about one voxel wide.
A sample point is attributed to the region of the nearest voxel center with a nonzero
label among the 27 voxels around it. A point with no labeled voxel among them lies on a
part of the solid the grid does not resolve (a wall thinner than a voxel, compare
:mod:`mrfoundry.mesh.fill_check`); its area is left unattributed and reported.

A point in the layer of cells just beyond the grid (at most one voxel edge outside it along
each axis) counts as a point of the border voxel next to it: the faces of the casting can
lie on the border of the grid (the default bounding-box alignment) or a fraction of a voxel
beyond it. A point farther outside has no voxel of the grid among the 27 around it, so it is
left unattributed: a surface mesh that does not match the grid (another unit, a shifted or
transformed model) gives the unattributed-surface warning instead of a modulus that looks
valid.

Internal surface
----------------

The surface mesh of a model with several bodies holds the faces where two bodies touch
twice, once per body, and the faces of a body that reach into another body once. Neither
is casting surface. A sample point counts as cooling surface only when it lies on the
boundary of the material (:func:`mrfoundry.geometry.shells.on_material_boundary`, the test
the voxel grid generation uses for its unresolved-surface check); its area is otherwise
*internal* (``internal_area_m2``) and enters neither ``A`` nor the unattributed area. For
this the triangles are joined into a surface mesh again (equal vertices merged, touching
bodies separated as on import, :mod:`mrfoundry.geometry.mesh_cleanup`) and split into
closed shells. A surface with one shell has no internal surface, and only the sample points
of triangles near another shell are tested. Example: a 100 mm cube with a riser of the same
footprint, 50 mm high, as a second body: ``A`` is 800 cm2, as for the fused
100 x 100 x 150 mm block, not the 1000 cm2 of both surfaces.

Warnings (rule 11)
------------------

* The voxel volume of the region deviates from a given reference volume (for the whole
  casting: the volume enclosed by the surface mesh) by more than the modulus tolerance
  :data:`MODULUS_VOLUME_DEVIATION_RTOL` (see "Accuracy" below).
* More of the casting surface than the fill-check tolerance
  :data:`mrfoundry.mesh.fill_check.UNRESOLVED_SURFACE_TOLERANCE` has no labeled voxel near
  it, so cooling surface may be missing from the regions.
* The region has no voxel, or touches no casting surface: the modulus is undefined
  (``modulus_m`` is ``None``). The value of the warning (0 voxels, 0 m2) lies below the
  range it gives (at least one voxel, a positive cooling area).

Accuracy
--------

The cooling area is the area of the surface mesh, so for the whole casting, with the whole
surface attributed, ``M / (V_mesh / A_mesh) - 1 = V_voxels / V_mesh - 1``: the relative
error of the modulus is the relative deviation of the voxel volume, sign included. The
modulus carries the full voxel-volume error, so its own tolerance
:data:`MODULUS_VOLUME_DEVIATION_RTOL` bounds that deviation; the looser fill-check tolerance
(:data:`mrfoundry.mesh.fill_check.VOLUME_DEVIATION_RTOL`, 30 %) only tells whether a wall is
missing from the grid. Measured on the T0 solids of ``tests/test_modulus.py`` (100 mm
cube, cylinder and sphere; 20 mm plate and L, T and X junctions) with the default
(bounding-box) alignment, modulus error against ``V/A`` of the surface mesh and voxel
volume deviation, in percent:

* explicit spacing 16.67 mm (6 voxels across 100 mm): sphere +20.51 and +20.51, cylinder
  +13.19 and +13.19, T junction +23.46 and +23.46, X junction +54.32 and +54.32;
* explicit spacing 6.25 mm: T junction +8.51 and +8.51, X junction +21.53 and +21.53;
* every spacing from 25 mm to 2.5 mm where the whole surface is attributed: the two agree to
  the floating-point summation of the cooling area (largest difference 1.5e-11);
* the default grids (automatic spacing) and half their spacing, which the M0 acceptance
  requires without warnings: at most 6.29 % (the L, T and X junctions at the default
  spacing; cylinder -3.85 %, sphere -0.12 %, cube and plate 0.00 %).

Memory
------

The attribution keeps two numbers per surface sample: the area it carries and the region
it goes to (8 bytes each); while the areas are built, their parts and the joined array are
alive together (16 bytes). The sample points, their voxels, the labels around them and the
internal-surface test are computed for at most ``_CHUNK`` samples at a time, and the 27
voxels around a point are visited one after the other. The label array is used as given,
without a copy (a boolean mask as a ``uint8`` view, so :func:`casting_modulus` copies
nothing); checking it and counting the contact area take a few one-byte arrays of the grid.
So the memory is about 17 bytes per sample, at most 25 when no sample is attributed or all
are internal (at most :data:`MAX_SURFACE_SAMPLES` samples: 100 MB), plus 4 bytes per grid
cell, plus the block of ``_CHUNK`` samples (a few MB), plus the surface mesh rebuilt for the
internal-surface test, which grows with the triangles, not with the samples (and the
answers handed on for the tested voxels of a triangle split over several blocks, 9 bytes
each). Measured with ``tracemalloc`` on a plate of 300 x 300 x 4 voxels (1.4e6 samples,
0.55e6 cells): 34 MB; the same plate as two touching bodies of 150 x 300 x 4 voxels, so
that the internal-surface test runs: 41 MB. Before issue #241 (finding 8) the labels and coordinates
of the 27 voxels around every sampled voxel were built at once and the label array was
copied three times as int64, and the internal-surface test (issue #242) took the points,
triangles and voxels of all samples at once: 575 MB on that plate, 593 MB as two bodies.

The moduli of several regions of one label array (the feeding zones of
:func:`mrfoundry.analysis.hot_spots.zone_moduli`) check the labels once and count the
voxels and contact faces of all regions in one pass over the label array, ``_SLAB_CELLS``
cells at a time, so that pass takes a few arrays of one slab, not of the grid, and its time
does not grow with the number of regions times the grid cells.

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.shells import ShellStructure, find_shells, on_material_boundary
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_TOLERANCE

__all__ = [
    "CASTING_REGION",
    "MAX_SURFACE_SAMPLES",
    "MODULUS_METHOD",
    "MODULUS_METHOD_VERSION",
    "MODULUS_SURFACE_QUANTITY",
    "MODULUS_UNATTRIBUTED_SURFACE_QUANTITY",
    "MODULUS_VOLUME_DEVIATION_QUANTITY",
    "MODULUS_VOLUME_DEVIATION_RTOL",
    "MODULUS_VOLUME_QUANTITY",
    "SHAPE_FACTORS",
    "SURFACE_SAMPLES_PER_VOXEL_EDGE",
    "RegionModulus",
    "Shape",
    "SurfaceAttribution",
    "attribute_surface",
    "casting_modulus",
    "region_modulus",
    "shape_factor_modulus_m",
    "volume_deviation_warning",
]

MODULUS_METHOD: Final = "mrfoundry.analysis.modulus.region_volume_over_cooling_area"
"""Name of the modulus method (ADR 0005, option 1) recorded in the provenance."""

MODULUS_METHOD_VERSION: Final = "2"
"""Version of the modulus method. Bump it whenever the same grid and surface mesh would
give a different modulus. Version 2 leaves out the internal surface of touching or
overlapping bodies (module docstring, "Internal surface")."""

CASTING_REGION: Final = 1
"""Label of the whole casting in :func:`casting_modulus` (one region, M0)."""

Shape = Literal["plate", "cylinder", "sphere"]
"""Ideal solids of the shape-factor comparison (ADR 0005, option 2)."""

SHAPE_FACTORS: Final[dict[Shape, int]] = {"plate": 1, "cylinder": 2, "sphere": 3}
"""``k`` in ``M = r / k``: exact ``V/A`` ratios of the ideal solids (module docstring), not
literature constants."""

SURFACE_SAMPLES_PER_VOXEL_EDGE: Final = 1.0
"""Sub-triangle edges per smallest voxel edge in the surface attribution. A numerical
parameter, not a physical constant."""

MAX_SURFACE_SAMPLES: Final = 4_000_000
"""Upper bound on the number of surface sample points; above it the subdivision is made
coarser (the total area stays exact, only the attribution along region borders gets
coarser). A software limit, not a physical constant."""

MODULUS_VOLUME_DEVIATION_RTOL: Final = 0.08
"""Largest relative deviation of the region's voxel volume from its reference volume
without a warning; for the whole casting this is the relative error of the modulus itself
(module docstring, "Accuracy"). The largest deviation measured on the default grids of the
T0 solids and on half their spacing is 6.29 %; the tolerance leaves a margin of about a
quarter above it, so the default path of the T0 solids stays without a warning while a
coarser explicit spacing (the sphere at 6 voxels across, +20.5 %) warns. A numerical
acceptance criterion, not a physical constant."""

MODULUS_VOLUME_DEVIATION_QUANTITY: Final = "modulus_voxel_volume_deviation"
"""Quantity of the warning that the region's voxel volume deviates from its reference by
more than :data:`MODULUS_VOLUME_DEVIATION_RTOL`."""

MODULUS_UNATTRIBUTED_SURFACE_QUANTITY: Final = "modulus_unattributed_surface_fraction"
"""Quantity of the warning that part of the casting surface has no labeled voxel near it."""

MODULUS_SURFACE_QUANTITY: Final = "modulus_cooling_area"
"""Quantity of the warning that the region touches no casting surface."""

MODULUS_VOLUME_QUANTITY: Final = "modulus_region_cells"
"""Quantity of the warning that the region has no voxel."""

# Number of surface sample points attributed at once: it bounds the working memory of the
# attribution that does not grow with the surface (module docstring, "Memory"). A software
# parameter.
_CHUNK: Final = 65_536
# Owner of a sample point on internal surface (module docstring, "Internal surface") while
# the attribution runs; region labels are never negative. A marker, not a number.
_INTERNAL: Final = -1
_SMALLEST_AREA_M2: Final = math.nextafter(0.0, 1.0)
"""Lower end of the cooling-area range of the warning that a region touches no casting
surface: the smallest positive float, so that the value 0 of that warning lies outside its
range. Not a tolerance."""
_NEIGHBOR_OFFSETS: Final = np.array(list(np.ndindex(3, 3, 3)), dtype=np.int64) - 1
# Grid cells per slab of the label array when the voxels and contact faces of several
# regions are counted in one pass (module docstring, "Memory"): the temporary arrays of the
# pass are those of one slab, not of the grid. A software parameter.
_SLAB_CELLS: Final = 1 << 20
# Distance, as a fraction of the bounding-box diagonal, within which a sample point must
# come to the bounding box of another shell to be tested for the material boundary. Far
# above the offset of that test (1e-6 of the diagonal), so the filter never skips a point
# the test could find internal; a software parameter for speed only.
_NEAR_OTHER_SHELL_FRACTION: Final = 1e-3


@dataclass(frozen=True)
class SurfaceAttribution:
    """The casting surface split among the regions of a label array.

    Attributes:
        area_by_label_m2: Cooling area of each label that owns part of the surface.
        unattributed_area_m2: Casting surface area with no labeled voxel among the 27
            voxels around it.
        total_area_m2: Area of the surface mesh (the sum of all the above and the
            internal area).
        internal_area_m2: Area of the surface mesh that is not on the boundary of the
            material (faces where separate bodies touch or overlap, module docstring); not
            casting surface.
    """

    area_by_label_m2: dict[int, float]
    unattributed_area_m2: float
    total_area_m2: float
    internal_area_m2: float = 0.0

    @property
    def casting_area_m2(self) -> float:
        """Area of the casting surface: the surface mesh without its internal surface."""
        return self.total_area_m2 - self.internal_area_m2

    @property
    def unattributed_fraction(self) -> float:
        """Share of the casting surface left unattributed (0 for an empty surface)."""
        casting = self.casting_area_m2
        if casting <= 0.0:
            return 0.0
        return self.unattributed_area_m2 / casting


@dataclass(frozen=True)
class RegionModulus:
    """Modulus of one region (:func:`region_modulus`).

    Attributes:
        region: Label of the region.
        modulus_m: ``volume_m3 / cooling_area_m2``; ``None`` when the region has no voxel
            or touches no casting surface (a warning says which).
        volume_m3: Voxel count of the region times the voxel volume.
        cooling_area_m2: Area of the casting surface attributed to the region.
        contact_area_m2: Area of the voxel faces shared with other labeled regions
            (excluded from the cooling area; staircase count, for information).
        voxel_count: Number of voxels of the region.
        reference_volume_m3: The volume ``volume_m3`` was compared with, if given.
        unattributed_area_m2: Casting surface area attributed to no region (whole label
            array, not only this region).
        surface_area_m2: Area of the whole surface mesh.
        internal_area_m2: Area of the surface mesh that is not casting surface: faces
            where separate bodies touch or overlap (module docstring, "Internal surface").
        warnings: Warnings (rule 11).
    """

    region: int
    modulus_m: float | None
    volume_m3: float
    cooling_area_m2: float
    contact_area_m2: float
    voxel_count: int
    reference_volume_m3: float | None
    unattributed_area_m2: float
    surface_area_m2: float
    internal_area_m2: float = 0.0
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def volume_deviation(self) -> float | None:
        """``(V_voxels - V_reference) / V_reference``, or ``None`` without a reference."""
        if self.reference_volume_m3 is None:
            return None
        return (self.volume_m3 - self.reference_volume_m3) / self.reference_volume_m3

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the result and the method."""
        return {
            "method": MODULUS_METHOD,
            "version": MODULUS_METHOD_VERSION,
            "region": self.region,
            "modulus_m": self.modulus_m,
            "volume_m3": self.volume_m3,
            "cooling_area_m2": self.cooling_area_m2,
            "contact_area_m2": self.contact_area_m2,
            "voxel_count": self.voxel_count,
            "reference_volume_m3": self.reference_volume_m3,
            "volume_deviation": self.volume_deviation,
            "unattributed_area_m2": self.unattributed_area_m2,
            "surface_area_m2": self.surface_area_m2,
            "internal_area_m2": self.internal_area_m2,
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


def shape_factor_modulus_m(inscribed_radius_m: float, shape: Shape) -> float:
    """``r / k`` of ADR 0005 option 2, for comparison only.

    ``k`` is the exact ``V/A`` ratio of the ideal solid (:data:`SHAPE_FACTORS`): 1 for an
    infinite plate of thickness ``2 r``, 2 for an infinite cylinder of radius ``r``, 3 for a
    sphere of radius ``r``. No literature constant is involved. For a real casting the
    shape is not one of these, so this is not the reported modulus.

    Raises:
        ValueError: ``inscribed_radius_m`` is negative or not finite, or ``shape`` is
            unknown.
    """
    if not (math.isfinite(inscribed_radius_m) and inscribed_radius_m >= 0.0):
        raise ValueError(f"inscribed radius must be finite and >= 0, got {inscribed_radius_m!r}")
    if shape not in SHAPE_FACTORS:
        raise ValueError(f"unknown shape {shape!r}; expected one of {sorted(SHAPE_FACTORS)}")
    return inscribed_radius_m / SHAPE_FACTORS[shape]


def _triangles(triangles_m: ArrayLike) -> NDArray[np.float64]:
    array = np.asarray(triangles_m, dtype=np.float64)
    if array.ndim != 3 or array.shape[1:] != (3, 3):
        raise ValueError(f"triangles must have shape (n, 3, 3), got {array.shape}")
    if not np.all(np.isfinite(array)):
        raise ValueError("triangle coordinates must be finite")
    return array


def _labels(grid: VoxelGrid, labels: ArrayLike) -> NDArray[np.integer[Any]]:
    """The label array, validated, without a copy where its type allows (see "Memory").

    A boolean array is read as 0 and 1 (an ``uint8`` view); an ``uint64`` array is
    converted to ``int64`` so that its labels mix with the ``int64`` results; any other
    integer type is kept as it is.
    """
    array = np.asarray(labels)
    if array.shape != grid.shape:
        raise ValueError(f"labels shape {array.shape} does not match the grid {grid.shape}")
    if array.dtype.kind not in "biu":
        raise ValueError(f"labels must be integers or booleans, got {array.dtype}")
    if array.dtype.kind == "b":
        array = array.view(np.uint8)
    elif array.dtype == np.uint64:
        if array.size and int(array.max()) > np.iinfo(np.int64).max:
            raise ValueError("labels must fit a 64-bit signed integer")
        array = array.astype(np.int64)
    if array.dtype.kind == "i" and np.any(array < 0):
        raise ValueError("labels must not be negative (0 means no region)")
    if np.any((array != 0) & ~grid.mask):
        raise ValueError("labeled voxels must lie inside the solid (grid.mask)")
    return array


def _barycentric_centroids(s: int, low: int, high: int) -> NDArray[np.float64]:
    """Barycentric ``(u, v)`` of the centroids of sub-triangles ``low`` to ``high - 1``.

    The ``s * s`` sub-triangles are ordered with the ``s (s + 1) / 2`` upward ones first,
    row by row (row ``i`` holds ``s - i`` of them), then the downward ones (row ``i`` holds
    ``s - 1 - i``). Only the requested range is built, so a finely split triangle never
    needs all of its centroids at once.
    """
    k = np.arange(low, high, dtype=np.int64)
    upward_count = s * (s + 1) // 2
    k_up = k[k < upward_count]
    k_down = k[k >= upward_count] - upward_count
    rows = np.arange(s, dtype=np.int64)
    first_up = rows * s - rows * (rows - 1) // 2
    i_up = np.searchsorted(first_up, k_up, side="right") - 1
    j_up = k_up - first_up[i_up]
    rows = rows[: s - 1]
    first_down = rows * (s - 1) - rows * (rows - 1) // 2
    i_down = np.searchsorted(first_down, k_down, side="right") - 1
    j_down = k_down - first_down[i_down]
    upward = np.stack([(i_up + 1.0 / 3.0) / s, (j_up + 1.0 / 3.0) / s], axis=1)
    downward = np.stack([(i_down + 2.0 / 3.0) / s, (j_down + 2.0 / 3.0) / s], axis=1)
    return np.concatenate([upward, downward])


@dataclass(frozen=True)
class _SurfaceSamples:
    """Sample points of the surface (module docstring), produced in bounded blocks.

    The points are ordered by subdivision, then by triangle, then by sub-triangle; the
    areas they carry (``weights``, in the same order) add up to the mesh area. The points of
    one triangle are therefore consecutive.
    """

    a: NDArray[np.float64]
    e1: NDArray[np.float64]
    e2: NDArray[np.float64]
    subdivision: NDArray[np.int64]
    weights: NDArray[np.float64]

    @classmethod
    def of(cls, triangles: NDArray[np.float64], edge_m: float) -> _SurfaceSamples:
        a = triangles[:, 0]
        e1 = triangles[:, 1] - a
        e2 = triangles[:, 2] - a
        areas = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
        longest = np.max(
            np.linalg.norm(np.stack([e1, e2, triangles[:, 2] - triangles[:, 1]]), axis=2), axis=0
        )
        subdivision = np.maximum(np.ceil(longest / edge_m), 1.0)
        total = float(np.sum(subdivision**2))
        if total > MAX_SURFACE_SAMPLES:
            subdivision = np.maximum(
                np.floor(subdivision * math.sqrt(MAX_SURFACE_SAMPLES / total)), 1.0
            )
        counts = subdivision.astype(np.int64)
        # Every sub-triangle carries an equal share of its triangle's area.
        weights = [
            np.repeat(areas[counts == s] / float(s * s), int(s * s)) for s in np.unique(counts)
        ]
        return cls(a, e1, e2, counts, np.concatenate(weights) if weights else np.zeros(0))

    def blocks(self, size: int) -> Iterator[tuple[int, NDArray[np.float64], NDArray[np.int64]]]:
        """``(index of the first point, points, triangle of each point)`` in blocks of at
        most ``size`` points.

        The sub-triangles of a triangle with more of them than ``size`` are split over
        several blocks.
        """
        begin = 0
        for s in np.unique(self.subdivision).tolist():
            index = np.flatnonzero(self.subdivision == s)
            count = s * s
            if count <= size:
                # Whole triangles, as many as fit in a block.
                parts = [
                    (index[f : f + size // count], 0, count)
                    for f in range(0, len(index), size // count)
                ]
            else:
                # One triangle at a time, its sub-triangles in several blocks.
                parts = [
                    (index[f : f + 1], low, min(low + size, count))
                    for f in range(len(index))
                    for low in range(0, count, size)
                ]
            for part, low, high in parts:
                uv = _barycentric_centroids(s, low, high)
                points = (
                    self.a[part, None, :]
                    + uv[None, :, :1] * self.e1[part, None, :]
                    + uv[None, :, 1:] * self.e2[part, None, :]
                ).reshape(-1, 3)
                yield begin, points, np.repeat(part, high - low)
                begin += len(points)


@dataclass(frozen=True)
class _MaterialBoundary:
    """The test whether sample points lie on the boundary of the material (module
    docstring, "Internal surface"), set up once for a surface with several shells.

    The setup (the surface mesh joined again, touching bodies separated, its shells and
    their bounding boxes) grows with the triangles; :meth:`test` then takes the sample
    points block by block.
    """

    mesh: SurfaceMesh
    structure: ShellStructure
    face_map: NDArray[np.int64]
    """Index into the rebuilt mesh of every input triangle, -1 for one without area."""
    boxes: NDArray[np.float64]
    """Bounding box of every shell, shape ``(shells, 2, 3)``."""
    meeting: NDArray[np.bool_]
    """Whether the boxes of two different shells come within ``reach`` of each other."""
    reach: float

    @classmethod
    def of(cls, triangles: NDArray[np.float64]) -> _MaterialBoundary | None:
        """The test for these triangles; ``None`` when every point lies on the boundary
        (no triangle with area, one shell, or a mesh not consistently oriented)."""
        if len(triangles) == 0:
            return None
        mesh = SurfaceMesh.from_arrays(
            triangles.reshape(-1, 3), np.arange(3 * len(triangles)).reshape(-1, 3)
        )
        faces = mesh.faces
        # Triangles whose corners coincide carry no area, and the separation needs them
        # gone.
        kept = (
            (faces[:, 0] != faces[:, 1])
            & (faces[:, 1] != faces[:, 2])
            & (faces[:, 0] != faces[:, 2])
        )
        if not kept.any():
            return None
        if not kept.all():
            mesh = SurfaceMesh.from_arrays(mesh.vertices_m, faces[kept], merge_vertices=False)
        mesh, _ = separate_touching_bodies(mesh)
        structure = find_shells(mesh)
        shells = structure.shells
        if len(shells) < 2 or not structure.oriented:
            return None
        corners = mesh.triangles_m
        reach = _NEAR_OTHER_SHELL_FRACTION * mesh.diagonal_m
        boxes = np.array(
            [
                [
                    corners[shell.face_indices].min(axis=(0, 1)),
                    corners[shell.face_indices].max(axis=(0, 1)),
                ]
                for shell in shells
            ]
        )
        meeting = np.all(
            (boxes[:, None, 0] <= boxes[None, :, 1] + reach)
            & (boxes[None, :, 0] <= boxes[:, None, 1] + reach),
            axis=2,
        )
        np.fill_diagonal(meeting, False)
        face_map = np.full(len(triangles), -1, dtype=np.int64)
        face_map[np.flatnonzero(kept)] = np.arange(len(corners))
        return cls(mesh, structure, face_map, boxes, meeting, reach)

    def test(
        self,
        points: NDArray[np.float64],
        face_of_point: NDArray[np.int64],
        group_of_point: NDArray[np.int64],
        earlier: _TestedGroups,
    ) -> tuple[NDArray[np.bool_], _TestedGroups]:
        """Whether each point of a block lies on the boundary of the material.

        The points of one group (the samples of one triangle in one voxel) share the answer
        for their first tested point, so the boundary between casting and internal surface
        is resolved to a voxel, as the attribution itself is. The points of a triangle are
        consecutive, so a group can reach into the next block only through the last
        triangle of a block: ``earlier`` holds the answers of the groups of the previous
        block's last triangle, and the second result those of this block's last triangle
        (with ``earlier`` when it is the same triangle). So the answers do not depend on
        where the blocks begin.
        """
        flags = np.ones(len(points), dtype=bool)
        mapped = self.face_map[face_of_point]
        known = np.flatnonzero(mapped >= 0)
        shell_of_point = self.structure.face_shell[mapped[known]]
        # Only a point near another shell can have material of another shell just off it.
        near = np.zeros(len(known), dtype=bool)
        for k in np.flatnonzero(self.meeting.any(axis=1)):
            own = np.flatnonzero(shell_of_point == k)
            own_points = points[known[own]]
            for j in np.flatnonzero(self.meeting[k]):
                near[own] |= np.all(
                    (own_points >= self.boxes[j, 0] - self.reach)
                    & (own_points <= self.boxes[j, 1] + self.reach),
                    axis=1,
                )
        tested = known[near]
        groups, first, inverse = np.unique(
            group_of_point[tested], return_index=True, return_inverse=True
        )
        answer = np.empty(len(groups), dtype=bool)
        # Groups already tested in the previous block keep their answer.
        found = np.zeros(len(groups), dtype=bool)
        if len(earlier.groups) and len(groups):
            position = np.minimum(np.searchsorted(earlier.groups, groups), len(earlier.groups) - 1)
            found = earlier.groups[position] == groups
            answer[found] = earlier.answers[position[found]]
        new = ~found
        if new.any():
            chosen = tested[first[new]]
            answer[new] = on_material_boundary(
                self.mesh, self.structure, points[chosen], mapped[chosen]
            )
        flags[tested] = answer[inverse.ravel()]
        if not len(points):
            return flags, earlier
        last_face = int(face_of_point[-1])
        of_last = face_of_point[tested[first]] == last_face
        groups, answer = groups[of_last], answer[of_last]
        if earlier.face == last_face:
            kept = ~np.isin(earlier.groups, groups)
            groups = np.concatenate([groups, earlier.groups[kept]])
            answer = np.concatenate([answer, earlier.answers[kept]])
            order = np.argsort(groups)
            groups, answer = groups[order], answer[order]
        return flags, _TestedGroups(last_face, groups, answer)


@dataclass(frozen=True)
class _TestedGroups:
    """Answers of the material-boundary test for the tested groups of one triangle, the
    groups sorted (see :meth:`_MaterialBoundary.test`)."""

    face: int
    groups: NDArray[np.int64]
    answers: NDArray[np.bool_]

    @classmethod
    def none(cls) -> _TestedGroups:
        """No group tested yet."""
        return cls(-1, np.zeros(0, dtype=np.int64), np.zeros(0, dtype=bool))


def attribute_surface(
    grid: VoxelGrid,
    labels: ArrayLike,
    triangles_m: ArrayLike,
) -> SurfaceAttribution:
    """Split the casting surface among the labeled regions (module docstring).

    Args:
        grid: The voxel grid the labels live on.
        labels: Integer array of the grid shape; 0 is no region, a positive value the
            region of the voxel. Labeled voxels must lie inside the solid.
        triangles_m: Triangles of the closed surface mesh of the casting, shape
            ``(n, 3, 3)``, in meters.
    """
    return _attribute(grid, _labels(grid, labels), _triangles(triangles_m))


def _attribute(
    grid: VoxelGrid, label_array: NDArray[np.integer[Any]], triangles: NDArray[np.float64]
) -> SurfaceAttribution:
    """:func:`attribute_surface` of labels and triangles already validated."""
    spacing = np.asarray(grid.spacing_m)
    origin = np.asarray(grid.origin_m)
    shape = np.asarray(grid.shape)
    samples = _SurfaceSamples.of(triangles, min(grid.spacing_m) / SURFACE_SAMPLES_PER_VOXEL_EDGE)
    weights = samples.weights
    total_area = float(math.fsum(weights)) if len(weights) else 0.0
    owner = np.zeros(len(weights), dtype=np.int64)
    boundary = _MaterialBoundary.of(triangles)
    # A group of points shares one boundary test: the points of one triangle in one voxel,
    # cells beyond the grid clipped to one layer around it.
    padded = shape + 2
    cells_padded = int(np.prod(padded))
    tested = _TestedGroups.none()
    for begin, points, face_of_point in samples.blocks(_CHUNK):
        block = owner[begin : begin + len(points)]
        if boundary is None:
            block[:] = _owners(label_array, points, origin, spacing, shape)
            continue
        cell = np.floor((points - origin) / spacing)
        clipped = np.clip(cell, -1.0, shape.astype(np.float64)).astype(np.int64) + 1
        del cell
        cell_key = np.ravel_multi_index((clipped[:, 0], clipped[:, 1], clipped[:, 2]), padded)
        del clipped
        group = face_of_point * cells_padded + cell_key
        on_boundary, tested = boundary.test(points, face_of_point, group, tested)
        block[on_boundary] = _owners(label_array, points[on_boundary], origin, spacing, shape)
        block[~on_boundary] = _INTERNAL
    internal_area = float(math.fsum(weights[owner == _INTERNAL]))
    unattributed = float(math.fsum(weights[owner == 0]))
    # The internal samples go to no region: to bin 0, which the sums below leave out.
    np.maximum(owner, 0, out=owner)
    sums: dict[int, float] = {}
    if len(owner) and int(owner.max()) <= len(owner):
        # Labels no larger than the number of samples (zone labels count from 1): binned by
        # the label itself, without sorting the samples. Each bin adds its samples in
        # their order, as the sorted path below does, so both give the same sums.
        present = np.flatnonzero(np.bincount(owner))
        partial = np.bincount(owner, weights=weights)
        sums = {int(k): float(partial[k]) for k in present.tolist() if k != 0}
    elif len(owner):
        attributed = owner != 0
        keys, inverse = np.unique(owner[attributed], return_inverse=True)
        partial = np.bincount(inverse, weights=weights[attributed])
        sums = {int(k): float(v) for k, v in zip(keys.tolist(), partial.tolist(), strict=True)}
    return SurfaceAttribution(
        area_by_label_m2=sums,
        unattributed_area_m2=unattributed,
        total_area_m2=total_area,
        internal_area_m2=internal_area,
    )


def _owners(
    labels: NDArray[np.integer[Any]],
    points: NDArray[np.float64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Region of each sample point, 0 for none (module docstring)."""
    owner = np.zeros(len(points), dtype=np.int64)
    cell = np.floor((points - origin) / spacing)
    # A point at most one cell beyond the grid counts as in the border voxel; a point
    # farther outside has no voxel of the grid around it and stays unattributed (module
    # docstring). The test runs on the floats, before a far point could overflow int64.
    near = np.flatnonzero(np.all((cell >= -1.0) & (cell <= shape), axis=1))
    if not len(near):
        return owner
    voxel = np.clip(cell[near].astype(np.int64), 0, shape - 1)
    del cell
    grid_shape = (int(shape[0]), int(shape[1]), int(shape[2]))
    linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid_shape)
    cells_linear, cell_of_point = np.unique(linear, return_inverse=True)
    cells = np.stack(np.unravel_index(cells_linear, grid_shape), axis=1)
    # The labels around each voxel that holds a sample point: one label decides all its
    # points at once; only voxels next to a region border need the distances.
    highest, lowest = _label_range_around(labels, cells, shape)
    near_owner = np.where(highest == 0, 0, lowest)[cell_of_point]
    border = np.flatnonzero(((highest != lowest) & (highest != 0))[cell_of_point])
    if len(border):
        near_owner[border] = _nearest_label(
            labels, points[near[border]], voxel[border], origin, spacing, shape
        )
    owner[near] = near_owner
    return owner


def _label_at(
    labels: NDArray[np.integer[Any]], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Label of each cell, 0 beyond the grid."""
    valid = np.all((cells >= 0) & (cells < shape), axis=1)
    clipped = np.clip(cells, 0, shape - 1)
    found = labels[clipped[:, 0], clipped[:, 1], clipped[:, 2]].astype(np.int64)
    result: NDArray[np.int64] = np.where(valid, found, 0)
    return result


def _label_range_around(
    labels: NDArray[np.integer[Any]], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Highest label, and lowest nonzero label, among the 27 voxels around each cell.

    The highest is 0 when no voxel around the cell is labeled. The 27 neighbors are visited
    one after the other, so the memory is a few arrays of the cells (see "Memory").
    """
    highest = np.zeros(len(cells), dtype=np.int64)
    lowest = np.full(len(cells), np.iinfo(np.int64).max, dtype=np.int64)
    for offset in _NEIGHBOR_OFFSETS:
        label = _label_at(labels, cells + offset, shape)
        np.maximum(highest, label, out=highest)
        np.minimum(lowest, np.where(label != 0, label, lowest), out=lowest)
    return highest, lowest


def _nearest_label(
    labels: NDArray[np.integer[Any]],
    points: NDArray[np.float64],
    voxel: NDArray[np.int64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Label of the nearest labeled voxel center among the 27 around each point.

    Of equally near centers the first in the order of ``_NEIGHBOR_OFFSETS`` wins.
    """
    best = np.full(len(points), np.inf)
    result = np.zeros(len(points), dtype=np.int64)
    for offset in _NEIGHBOR_OFFSETS:
        neighbor = voxel + offset
        label = _label_at(labels, neighbor, shape)
        difference = origin + (neighbor + 0.5) * spacing - points
        distance2 = np.sum(difference**2, axis=1)
        closer = (label != 0) & (distance2 < best)
        best = np.where(closer, distance2, best)
        result = np.where(closer, label, result)
    return result


def _contact_area_m2(grid: VoxelGrid, labels: NDArray[np.integer[Any]], region: int) -> float:
    """Area of the voxel faces between ``region`` and other labeled regions."""
    inside = labels == region
    other = (labels != 0) & ~inside
    sx, sy, sz = grid.spacing_m
    face_areas = (sy * sz, sx * sz, sx * sy)
    total = 0.0
    for axis, face in enumerate(face_areas):
        lo = [slice(None)] * 3
        hi = [slice(None)] * 3
        lo[axis] = slice(None, -1)
        hi[axis] = slice(1, None)
        a, b = inside[tuple(lo)], inside[tuple(hi)]
        oa, ob = other[tuple(lo)], other[tuple(hi)]
        count = int(np.count_nonzero(a & ob)) + int(np.count_nonzero(b & oa))
        total += count * face
    return total


def region_modulus(
    grid: VoxelGrid,
    labels: ArrayLike,
    region: int,
    triangles_m: ArrayLike,
    *,
    reference_volume_m3: float | None = None,
    attribution: SurfaceAttribution | None = None,
) -> RegionModulus:
    """Modulus ``V/A`` of one region of the voxel grid (ADR 0005, option 1).

    Args:
        grid: The voxel grid.
        labels: Integer array of the grid shape: 0 outside every region, otherwise the
            region of the voxel (for M0, ``grid.mask`` itself: the whole casting is region
            1). Labeled voxels must lie inside the solid.
        region: The label of the region; a positive integer.
        triangles_m: Triangles of the closed surface mesh of the casting, shape
            ``(n, 3, 3)``, in meters.
        reference_volume_m3: Volume the voxel volume of the region should match (for the
            whole casting, the volume enclosed by the surface mesh); a deviation beyond
            :data:`MODULUS_VOLUME_DEVIATION_RTOL` gives a warning.
        attribution: A precomputed :func:`attribute_surface` of the same grid, labels and
            surface, to share between the regions of one label array.

    Returns:
        The modulus with its volume, cooling area, contact area and warnings.

    Raises:
        ValueError: Invalid labels, region (not a positive integer), triangles or reference
            volume.
    """
    region = _region_number(region)
    _check_reference_volume(reference_volume_m3)
    label_array = _labels(grid, labels)
    if attribution is None:
        attribution = _attribute(grid, label_array, _triangles(triangles_m))
    count = int(np.count_nonzero(label_array == region))
    contact = _contact_area_m2(grid, label_array, region)
    return _region_result(grid, region, count, contact, attribution, reference_volume_m3)


def _region_number(region: int) -> int:
    """``region`` as a Python ``int``, checked to be a positive integer."""
    if isinstance(region, bool) or not isinstance(region, int | np.integer):
        raise ValueError(f"region labels are integers, got {region!r}")
    region = int(region)
    if region <= 0:
        raise ValueError(f"region labels are positive, got {region!r}")
    return region


def _region_moduli(
    grid: VoxelGrid,
    labels: ArrayLike,
    regions: Iterable[int],
    triangles_m: ArrayLike,
) -> tuple[RegionModulus, ...]:
    """:func:`region_modulus` of each of ``regions`` (no reference volume), in their order.

    The results equal those of :func:`region_modulus` with a shared attribution, but the
    labels are checked once and the voxels and contact faces of all regions are counted in
    one pass over the label array (module docstring, "Memory"), so the time does not grow
    with the number of regions times the grid cells. The counts take one bin per label up
    to the largest region asked for, so the regions should be small labels, as the feeding
    zones (1 to the number of zones) are; for a large region number (say ``2**31``) the
    bins alone would not fit in memory, where :func:`region_modulus` still works.

    Raises:
        ValueError: Invalid labels, a region that is not a positive integer, or invalid
            triangles.
    """
    numbers = [_region_number(region) for region in regions]
    label_array = _labels(grid, labels)
    attribution = _attribute(grid, label_array, _triangles(triangles_m))
    if not numbers:
        return ()
    counts, faces = _region_counts(label_array, max(numbers))
    sx, sy, sz = grid.spacing_m
    face_areas = (sy * sz, sx * sz, sx * sy)
    results = []
    for region in numbers:
        # The same sum, in the same order, as _contact_area_m2.
        contact = 0.0
        for axis, face in enumerate(face_areas):
            contact += int(faces[axis, region]) * face
        results.append(
            _region_result(grid, region, int(counts[region]), contact, attribution, None)
        )
    return tuple(results)


def _region_counts(
    labels: NDArray[np.integer[Any]], top: int
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Voxel count, and contact faces per axis, of every label up to ``top``, in one pass.

    Returns ``counts`` (``counts[r]`` voxels of label ``r``) and ``faces`` (``faces[axis,
    r]`` voxel faces normal to ``axis`` between label ``r`` and another nonzero label), for
    ``r`` up to ``top``. Every label above ``top`` is counted as ``top + 1``, one extra bin
    that only keeps those labels out of the bins up to ``top``: a face between two labels
    above ``top`` is not counted at all, so ``faces[:, top + 1]`` is not the contact of
    those labels and is never read, while the counts up to ``top`` stay exact. When
    ``top + 1`` does not fit the label type, no label lies above ``top`` and the labels are
    counted as they are. The label array is read in slabs of about ``_SLAB_CELLS`` cells
    along the first axis, each with the first plane of the next slab for the faces between
    them.
    """
    cap = top + 1
    clip = cap <= np.iinfo(labels.dtype).max
    counts = np.zeros(cap + 1, dtype=np.int64)
    faces = np.zeros((3, cap + 1), dtype=np.int64)
    planes = labels.shape[0]
    plane_cells = labels.shape[1] * labels.shape[2]
    step = max(1, _SLAB_CELLS // max(plane_cells, 1))
    for start in range(0, planes, step):
        stop = min(start + step, planes)
        block = labels[start : min(stop + 1, planes)]
        if clip:
            block = np.minimum(block, cap)
        own = block[: stop - start]
        counts += np.bincount(own.ravel(), minlength=cap + 1)
        pairs = (
            (block[:-1], block[1:]),
            (own[:, :-1], own[:, 1:]),
            (own[:, :, :-1], own[:, :, 1:]),
        )
        for axis, (a, b) in enumerate(pairs):
            contact = (a != b) & (a != 0) & (b != 0)
            faces[axis] += np.bincount(a[contact], minlength=cap + 1)
            faces[axis] += np.bincount(b[contact], minlength=cap + 1)
    return counts, faces


def _region_result(
    grid: VoxelGrid,
    region: int,
    count: int,
    contact: float,
    attribution: SurfaceAttribution,
    reference_volume_m3: float | None,
) -> RegionModulus:
    """The :class:`RegionModulus` of a region of ``count`` voxels, with its warnings."""
    volume = count * grid.voxel_volume_m3
    cooling = attribution.area_by_label_m2.get(region, 0.0)

    warnings: list[RuleWarning] = []
    modulus: float | None = None
    if count == 0:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=MODULUS_VOLUME_QUANTITY,
                value=0.0,
                valid_range=ValidityRange(min=1.0, max=math.inf, unit="1"),
                message=f"region {region} has no voxel; its modulus is undefined",
            )
        )
    elif cooling <= 0.0:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=MODULUS_SURFACE_QUANTITY,
                value=0.0,
                # The smallest positive area: the value 0 lies outside the range.
                valid_range=ValidityRange(min=_SMALLEST_AREA_M2, max=math.inf, unit="m2"),
                message=(
                    f"region {region} touches no casting surface, so it has no cooling "
                    f"surface and its modulus V/A is undefined"
                ),
            )
        )
    else:
        modulus = volume / cooling
    if reference_volume_m3 is not None and count > 0:
        deviation_warning = volume_deviation_warning(
            volume,
            reference_volume_m3,
            subject=f"the modulus is unreliable: the voxel volume of region {region}",
            consequence="the modulus V/A carries this error",
        )
        if deviation_warning is not None:
            warnings.append(deviation_warning)
    share = attribution.unattributed_fraction
    if share > UNRESOLVED_SURFACE_TOLERANCE:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
                value=share,
                valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
                message=(
                    f"the modulus may be too large: {share:.1%} of the casting surface has "
                    f"no voxel of a region within one voxel (at most "
                    f"{UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), so its cooling area is "
                    f"not counted; give a finer voxel spacing"
                ),
            )
        )
    return RegionModulus(
        region=region,
        modulus_m=modulus,
        volume_m3=volume,
        cooling_area_m2=cooling,
        contact_area_m2=contact,
        voxel_count=count,
        reference_volume_m3=reference_volume_m3,
        unattributed_area_m2=attribution.unattributed_area_m2,
        surface_area_m2=attribution.total_area_m2,
        internal_area_m2=attribution.internal_area_m2,
        warnings=tuple(warnings),
    )


def _check_reference_volume(reference_volume_m3: float | None) -> None:
    if reference_volume_m3 is not None and not (
        math.isfinite(reference_volume_m3) and reference_volume_m3 > 0.0
    ):
        raise ValueError(
            f"reference volume must be positive and finite, got {reference_volume_m3!r}"
        )


def volume_deviation_warning(
    volume_m3: float,
    reference_volume_m3: float,
    *,
    subject: str,
    consequence: str,
) -> RuleWarning | None:
    """The warning that a voxel volume deviates from its reference volume (rule 11).

    Args:
        volume_m3: The voxel volume of a region, or of several regions together.
        reference_volume_m3: The volume it should match: the volume enclosed by the surface
            mesh.
        subject: Start of the message up to the volume, e.g. ``"the modulus is unreliable:
            the voxel volume of region 2"``.
        consequence: What the deviation does to the result, e.g. ``"the modulus V/A carries
            this error"``.

    Returns:
        A warning with the quantity :data:`MODULUS_VOLUME_DEVIATION_QUANTITY` and the value
        ``(volume_m3 - reference_volume_m3) / reference_volume_m3`` when its magnitude
        exceeds :data:`MODULUS_VOLUME_DEVIATION_RTOL`, otherwise ``None``.

    Raises:
        ValueError: ``reference_volume_m3`` is not positive and finite.
    """
    _check_reference_volume(reference_volume_m3)
    deviation = (volume_m3 - reference_volume_m3) / reference_volume_m3
    if abs(deviation) <= MODULUS_VOLUME_DEVIATION_RTOL:
        return None
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_VOLUME_DEVIATION_QUANTITY,
        value=deviation,
        valid_range=ValidityRange(
            min=-MODULUS_VOLUME_DEVIATION_RTOL, max=MODULUS_VOLUME_DEVIATION_RTOL, unit="1"
        ),
        message=(
            f"{subject} differs from the volume enclosed by the surface mesh by "
            f"{deviation:+.1%} (at most {MODULUS_VOLUME_DEVIATION_RTOL:.0%} allowed), and "
            f"{consequence}; give a finer voxel spacing"
        ),
    )


def casting_modulus(
    grid: VoxelGrid,
    triangles_m: ArrayLike,
    *,
    reference_volume_m3: float | None = None,
) -> RegionModulus:
    """Modulus of the whole casting as one region (M0): ``V`` of all inside voxels over
    the area of the casting surface.

    Args:
        grid: The voxel grid of the casting.
        triangles_m: Triangles of its closed surface mesh, shape ``(n, 3, 3)``, in meters.
        reference_volume_m3: The volume enclosed by the surface mesh, for the volume check.
    """
    # The mask is the label array itself, without a copy: True is label 1, CASTING_REGION.
    labels = grid.mask
    return region_modulus(
        grid, labels, CASTING_REGION, triangles_m, reference_volume_m3=reference_volume_m3
    )
