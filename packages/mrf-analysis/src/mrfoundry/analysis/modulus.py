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

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.shells import find_shells, on_material_boundary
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

# Number of sample points next to a region border handled at once in the attribution
# (memory bound, 27 neighbors per point). A software parameter.
_CHUNK: Final = 200_000
_SMALLEST_AREA_M2: Final = math.nextafter(0.0, 1.0)
"""Lower end of the cooling-area range of the warning that a region touches no casting
surface: the smallest positive float, so that the value 0 of that warning lies outside its
range. Not a tolerance."""
_NEIGHBOR_OFFSETS: Final = np.array(list(np.ndindex(3, 3, 3)), dtype=np.int64) - 1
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
            "warnings": [_warning_to_dict(w) for w in self.warnings],
        }


def _warning_to_dict(warning: RuleWarning) -> dict[str, Any]:
    return {
        "code": warning.code.value,
        "quantity": warning.quantity,
        "value": warning.value,
        "message": warning.message,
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


def _labels(grid: VoxelGrid, labels: ArrayLike) -> NDArray[np.int64]:
    array = np.asarray(labels)
    if array.shape != grid.shape:
        raise ValueError(f"labels shape {array.shape} does not match the grid {grid.shape}")
    if array.dtype.kind not in "biu":
        raise ValueError(f"labels must be integers or booleans, got {array.dtype}")
    result = array.astype(np.int64)
    if np.any(result < 0):
        raise ValueError("labels must not be negative (0 means no region)")
    if np.any((result != 0) & ~grid.mask):
        raise ValueError("labeled voxels must lie inside the solid (grid.mask)")
    return result


def _barycentric_centroids(s: int) -> NDArray[np.float64]:
    """Barycentric ``(u, v)`` of the centroids of the ``s * s`` sub-triangles."""
    i, j = np.meshgrid(np.arange(s), np.arange(s), indexing="ij")
    up = (i + j) <= s - 1
    down = (i + j) <= s - 2
    upward = np.stack([(i[up] + 1.0 / 3.0) / s, (j[up] + 1.0 / 3.0) / s], axis=1)
    downward = np.stack([(i[down] + 2.0 / 3.0) / s, (j[down] + 2.0 / 3.0) / s], axis=1)
    return np.concatenate([upward, downward])


def _surface_samples(
    triangles: NDArray[np.float64], edge_m: float
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.int64]]:
    """Sample points of the surface, the area each carries (sums to the mesh area) and the
    index of its triangle."""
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
    points: list[NDArray[np.float64]] = []
    weights: list[NDArray[np.float64]] = []
    owners: list[NDArray[np.int64]] = []
    for s in np.unique(counts):
        index = np.flatnonzero(counts == s)
        uv = _barycentric_centroids(int(s))
        p = (
            a[index, None, :]
            + uv[None, :, :1] * e1[index, None, :]
            + uv[None, :, 1:] * e2[index, None, :]
        )
        points.append(p.reshape(-1, 3))
        weights.append(np.repeat(areas[index] / float(s * s), len(uv)))
        owners.append(np.repeat(index, len(uv)))
    if not points:
        return np.zeros((0, 3)), np.zeros(0), np.zeros(0, dtype=np.int64)
    return np.concatenate(points), np.concatenate(weights), np.concatenate(owners)


def _on_material_boundary(
    triangles: NDArray[np.float64],
    points: NDArray[np.float64],
    face_of_point: NDArray[np.int64],
    group_of_point: NDArray[np.int64],
) -> NDArray[np.bool_]:
    """Whether each sample point lies on the boundary of the material (module docstring,
    "Internal surface").

    The points of one group (the samples of one triangle in one voxel) share the answer
    for their first point, so the boundary between casting and internal surface is resolved
    to a voxel, as the attribution itself is.
    """
    flags = np.ones(len(points), dtype=bool)
    if len(points) == 0:
        return flags
    mesh = SurfaceMesh.from_arrays(
        triangles.reshape(-1, 3), np.arange(3 * len(triangles)).reshape(-1, 3)
    )
    faces = mesh.faces
    # Triangles whose corners coincide carry no area, and the separation needs them gone.
    kept = (
        (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    )
    if not kept.any():
        return flags
    if not kept.all():
        mesh = SurfaceMesh.from_arrays(mesh.vertices_m, faces[kept], merge_vertices=False)
    mesh, _ = separate_touching_bodies(mesh)
    structure = find_shells(mesh)
    shells = structure.shells
    if len(shells) < 2 or not structure.oriented:
        return flags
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
    mapped = face_map[face_of_point]
    known = np.flatnonzero(mapped >= 0)
    shell_of_point = structure.face_shell[mapped[known]]
    # Only a point near another shell can have material of another shell just off it.
    near = np.zeros(len(known), dtype=bool)
    for k in np.flatnonzero(meeting.any(axis=1)):
        own = np.flatnonzero(shell_of_point == k)
        own_points = points[known[own]]
        for j in np.flatnonzero(meeting[k]):
            near[own] |= np.all(
                (own_points >= boxes[j, 0] - reach) & (own_points <= boxes[j, 1] + reach), axis=1
            )
    tested = known[near]
    if len(tested):
        _, first, inverse = np.unique(
            group_of_point[tested], return_index=True, return_inverse=True
        )
        chosen = tested[first]
        answer = on_material_boundary(mesh, structure, points[chosen], mapped[chosen])
        flags[tested] = answer[inverse.ravel()]
    return flags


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
    label_array = _labels(grid, labels)
    triangles = _triangles(triangles_m)
    spacing = np.asarray(grid.spacing_m)
    origin = np.asarray(grid.origin_m)
    shape = np.asarray(grid.shape)
    points, weights, face_of_point = _surface_samples(
        triangles, min(grid.spacing_m) / SURFACE_SAMPLES_PER_VOXEL_EDGE
    )
    total_area = float(math.fsum(weights)) if len(weights) else 0.0
    cell = np.floor((points - origin) / spacing)
    # The voxel of every sample point, cells beyond the grid clipped to one layer around it,
    # and with the triangle the group of points that share one boundary test.
    padded = shape + 2
    clipped = np.clip(cell, -1.0, shape.astype(np.float64)).astype(np.int64) + 1
    cell_key = np.ravel_multi_index((clipped[:, 0], clipped[:, 1], clipped[:, 2]), padded)
    group = face_of_point * int(np.prod(padded)) + cell_key
    boundary = _on_material_boundary(triangles, points, face_of_point, group)
    internal_area = float(math.fsum(weights[~boundary]))
    points, weights, cell = points[boundary], weights[boundary], cell[boundary]
    owner = np.zeros(len(points), dtype=np.int64)
    # A point at most one cell beyond the grid counts as in the border voxel; a point
    # farther outside has no voxel of the grid around it and stays unattributed (module
    # docstring). The test runs on the floats, before a far point could overflow int64.
    near = np.flatnonzero(np.all((cell >= -1.0) & (cell <= shape), axis=1))
    if len(near):
        voxel = np.clip(cell[near].astype(np.int64), 0, shape - 1)
        linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid.shape)
        cells_linear, cell_of_point = np.unique(linear, return_inverse=True)
        cells = np.stack(np.unravel_index(cells_linear, grid.shape), axis=1)
        # The labels around each voxel that holds a sample point: one label decides all
        # its points at once; only voxels next to a region border need the distances.
        labels_around = _labels_around(label_array, cells, shape)
        nonzero = labels_around != 0
        highest = np.max(np.where(nonzero, labels_around, 0), axis=1)
        lowest = np.min(np.where(nonzero, labels_around, np.iinfo(np.int64).max), axis=1)
        near_owner = np.where(highest == 0, 0, lowest)[cell_of_point]
        border = np.flatnonzero(((highest != lowest) & (highest != 0))[cell_of_point])
        for begin in range(0, len(border), _CHUNK):
            index = border[begin : begin + _CHUNK]
            near_owner[index] = _nearest_label(
                label_array, points[near[index]], voxel[index], origin, spacing, shape
            )
        owner[near] = near_owner
    unattributed = float(math.fsum(weights[owner == 0]))
    sums: dict[int, float] = {}
    attributed = owner != 0
    if np.any(attributed):
        keys, inverse = np.unique(owner[attributed], return_inverse=True)
        partial = np.bincount(inverse, weights=weights[attributed])
        sums = {int(k): float(v) for k, v in zip(keys.tolist(), partial.tolist(), strict=True)}
    return SurfaceAttribution(
        area_by_label_m2=sums,
        unattributed_area_m2=unattributed,
        total_area_m2=total_area,
        internal_area_m2=internal_area,
    )


def _labels_around(
    labels: NDArray[np.int64], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Labels of the 27 voxels around each cell, 0 beyond the grid; shape ``(n, 27)``."""
    neighbors = cells[:, None, :] + _NEIGHBOR_OFFSETS[None, :, :]
    valid = np.all((neighbors >= 0) & (neighbors < shape), axis=2)
    clipped = np.clip(neighbors, 0, shape - 1)
    around = labels[clipped[..., 0], clipped[..., 1], clipped[..., 2]]
    return np.where(valid, around, 0)


def _nearest_label(
    labels: NDArray[np.int64],
    points: NDArray[np.float64],
    voxel: NDArray[np.int64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Label of the nearest labeled voxel center among the 27 around each point."""
    neighbors = voxel[:, None, :] + _NEIGHBOR_OFFSETS[None, :, :]
    around = _labels_around(labels, voxel, shape)
    centers = origin + (neighbors + 0.5) * spacing
    distance2 = np.sum((centers - points[:, None, :]) ** 2, axis=2)
    distance2 = np.where(around != 0, distance2, np.inf)
    nearest = np.argmin(distance2, axis=1)
    result: NDArray[np.int64] = around[np.arange(len(points)), nearest]
    return result


def _contact_area_m2(grid: VoxelGrid, labels: NDArray[np.int64], region: int) -> float:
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
    if isinstance(region, bool) or not isinstance(region, int | np.integer):
        raise ValueError(f"region labels are integers, got {region!r}")
    region = int(region)
    if region <= 0:
        raise ValueError(f"region labels are positive, got {region!r}")
    _check_reference_volume(reference_volume_m3)
    label_array = _labels(grid, labels)
    if attribution is None:
        attribution = attribute_surface(grid, label_array, triangles_m)
    count = int(np.count_nonzero(label_array == region))
    volume = count * grid.voxel_volume_m3
    cooling = attribution.area_by_label_m2.get(region, 0.0)
    contact = _contact_area_m2(grid, label_array, region)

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
    labels = grid.mask.astype(np.int64) * CASTING_REGION
    return region_modulus(
        grid, labels, CASTING_REGION, triangles_m, reference_volume_m3=reference_volume_m3
    )
