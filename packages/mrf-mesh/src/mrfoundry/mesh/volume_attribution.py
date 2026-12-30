"""The volume of a casting split among the regions of a voxel grid (ADR 0005, ADR 0015).

The volume of a region is the sum of the volume fractions of its voxels
(:mod:`mrfoundry.mesh.volume_fractions`) times the voxel volume. Counted in whole voxels it is
wrong by up to half a voxel at every face that does not lie on voxel faces. On the default grid
only the outer faces of the bounding box do, so one feeding zone can be several percent too
large and its neighbor too small while the volume of the whole casting looks right (issue
#2481). :func:`attribute_volume` is the counterpart of
:func:`~mrfoundry.mesh.surface_attribution.attribute_surface`, which splits the surface.

The fractions decide only the volume. The voxel mask stays what the labels, the fill check and
the distance field are built on.

Voxels without a label
----------------------

The labels cover the voxels whose center lies inside the solid. A voxel that the surface cuts
can hold metal although its center is outside; it has a fraction and no label. **Its volume goes
to the region of the nearest voxel of the mask**, measured between the voxel centers: the nearest
of the 26 voxels around it, or where none of them is in the mask, the nearest one at any distance.

* This is the rule that gives a point of the casting surface to a region
  (:mod:`mrfoundry.mesh.surface_attribution`, "Surface attribution"), taken at the center of the
  voxel. So the volume of a cut voxel and the surface in it go to the same region, except in the
  voxels at the border of two regions, where the points of one voxel can be nearest to
  different regions.
* Of equally near voxels among the 26 the first in the order of the grid axes wins, as for a
  surface point. The distances are compared from the steps between the voxels, not from their
  coordinates, so the position of the model does not decide a tie.
* The surface rule stops at the voxels around a point, and reports what is farther away as
  unattributed. Here the search goes on, so that no volume is lost: in the tip of a sharp edge
  and in a wall thinner than a voxel there can be metal with no voxel of the mask next to it.
  The surface there stays unattributed (issue #2528), so a modulus is then too large; the modulus
  warns about unattributed surface above a tolerance. (Which of several equally near voxels is
  taken there follows from the search tree. The same input gives the same result.)
* The nearest voxel is looked for in the whole mask, not only among labeled voxels. If it has no
  label itself (label 0, a part of the casting that belongs to no region), the volume is
  *unattributed*. Otherwise a region would get metal from the skin of its neighbor.

* **Separate bodies keep their own metal** (:mod:`mrfoundry.mesh.body_parts`, issue #2598). The
  nearest voxel is one of the same body, and a voxel that holds metal of two bodies is split
  between them by the fraction of each. Without this, two equal 60 mm cubes with a gap of 0.5 mm
  had zone volumes 7 % too large and too small.

Every voxel gives the whole fraction of a body to exactly one label, 0 included. So the
volumes of all regions and the unattributed volume add up to the volume of the casting, up to the
rounding of the sum.

When the fractions cannot be used
---------------------------------

There are models whose fractions are not known, or do not belong to the grid. The volume of
**every** region is then the number of its voxels times the voxel volume, as before the
fractions were used: one calculation never mixes the two methods, because the sum over the
regions would mean nothing. ``VolumeAttribution.method`` says which one was used and
``VolumeAttribution.fallback`` why (:class:`VolumeFallback`):

* ``open_surface``: the surface is not closed, or bodies that share edges cannot be told apart.
* ``unknown_orientation``: the triangles are not consistently oriented, so the material count is
  not defined.
* ``undetermined_cells``: a void that overlaps another void or reaches into another body passes
  through the same voxel as another surface, and the fractions of the single shells do not give
  the fraction of the metal, only a lower and an upper bound. Overlapping bodies without such a
  void do not need the voxel count (next section).
* ``count_out_of_range``: a body encloses part of the grid twice or inside out
  (:mod:`mrfoundry.mesh.volume_fractions`).
* ``other_solid``: the surface reaches out of the grid, a voxel of the mask holds no metal, or a
  voxel outside the mask is completely full. The mask and the surface are then not of the same
  solid (another model, another unit, a shift), and the volume of the surface says nothing about
  the regions of the grid. For the surface the grid was filled from this cannot happen: the grid
  covers it, and the center of a voxel decides the mask.

Voids need no fallback, and an inverted body counts as a body.

Bodies that overlap
-------------------

Where the surfaces of two overlapping bodies pass through the same voxel, their single fractions
give only two bounds of the metal in it (:mod:`mrfoundry.mesh.volume_fractions`). Where between
them it lies is taken from sample lines through the voxel (:mod:`mrfoundry.mesh.overlap_sampling`,
issue #1070), with an estimate of the error per region
(:meth:`VolumeAttribution.region_uncertain_share`).

Such voxels are common for a model drawn as several bodies. The surfaces need not cross:
it is enough that both pass through one voxel. Measured, with the bodies along the axes and
turned, at 8 to 3 mm voxels:

* A riser that reaches into a block or into a lying cylinder, and a neck cut to the round of a
  cylinder: mostly or always, from a STEP file as from an STL file and along the axes too.
  The triangles of two round faces do not coincide even where the faces do.
* Bodies that only touch have none as long as their faces coincide: a riser that stands on
  a flat face. The rounding of an STL file to float32 lets faces that are tilted against the axes
  cross, which does not count as an overlap (:mod:`mrfoundry.geometry.shells`): a riser on a block
  had some in none of 40 random orientations. A cylinder that lies on a plate touches it along a
  line; there the rounding can still count as an overlap.

Computed when needed
--------------------

The fractions are not stored on the voxel grid. Only the modulus uses them so far, for the one
grid that the automatic spacing ends with, while the grid generation fills up to eight. Stored,
they would take four more bytes per cell for as long as the grid is in memory. Computed here
they are summed one tile at a time
(:func:`~mrfoundry.mesh.volume_fractions.cut_cell_fraction_tiles`) and dropped.

Memory
------

A tile has about a million cells, or one column of the grid, so the memory does not grow with
the grid: a few arrays of one tile, the block of (triangle, column) pairs, and the triangles in
voxel units (:mod:`mrfoundry.mesh.volume_fractions`, "Memory"). Metal far from every voxel of the
mask is collected until there are ``_FAR_VOXELS`` such voxels, and then given to its regions; the
border voxels of the mask are searched about a million at a time.
Only telling separate bodies apart takes memory that grows with the grid: one byte per cell, and
one per cell of the box around every body.

Measured with ``tracemalloc`` on a 100 mm cube, a cylinder of that size and a plate of 400 x 400
x 20 mm, both also tilted, and one box in another: 56 to 152 MB on 1 million cells, 44 to 152 MB
on 5 and 21 million; 223 MB for a sphere of 327 680 triangles on 1 million cells; 132 to 189 MB
for a thin wedge with metal far from the mask on 12.5 million cells; 131 MB for thin sheets of
which nearly all metal is far from the mask on 34 million cells (1.2 GB if all of it, 8.1 million
voxels, is collected first, in the same time). So the step stays outside
:data:`mrfoundry.mesh.generate.PEAK_BYTES_PER_CELL`, which bounds what grows with the grid: it
allows 0.5 GB on 12.5 million cells and 4.1 GB on 1e8. Larger grids were not measured.

The time of the step was 0.5 to 1.9 times that of the grid generation on the same cases, and 2.3
times for the wedge, whose two large faces cut every column of a grid five cells high. For the thin
sheets it was 3.2 times.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry.shells import ShellStructure, find_shells, overlapping_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import MAX_COORDINATE_BAND_VOXELS, GridLayout
from mrfoundry.mesh.body_parts import BodyPart, body_parts, divides_the_casting
from mrfoundry.mesh.overlap_sampling import KnownFractions, sample_overlaps
from mrfoundry.mesh.surface_attribution import checked_labels, checked_triangles, joined_surface
from mrfoundry.mesh.volume_fractions import CutCellFractions, cut_cell_fraction_tiles
from mrfoundry.mesh.voxel_grid import VoxelGrid, checked_total_volume_m3

__all__ = [
    "VolumeAttribution",
    "VolumeFallback",
    "VolumeMethod",
    "attribute_volume",
    "attribute_volumes",
    "count_volume",
]

# Largest label up to which the volumes are summed in one bin per label; above it only the
# labels that occur get one. A software parameter.
_MAX_BINS: Final = 1 << 20
# Grid cells per slab when the voxels of the mask at its border are looked for. A software
# parameter for memory.
_SLAB_CELLS: Final = 1 << 20
# Voxels of the mask in one search tree. A software parameter for memory.
_TREE_VOXELS: Final = 1 << 20
# Voxels far from the mask that are collected before their regions are looked up. A software
# parameter for memory: each lookup builds the search trees again.
_FAR_VOXELS: Final = 1 << 18


class VolumeMethod(StrEnum):
    """How the volume of the regions was taken."""

    CUT_CELL_FRACTIONS = "cut_cell_fractions"
    """The sum of the volume fractions of the voxels times the voxel volume."""
    VOXEL_COUNT = "voxel_count"
    """The number of voxels times the voxel volume."""


class VolumeFallback(StrEnum):
    """Why the volume is a voxel count (module docstring)."""

    OPEN_SURFACE = "open_surface"
    UNKNOWN_ORIENTATION = "unknown_orientation"
    UNDETERMINED_CELLS = "undetermined_cells"
    COUNT_OUT_OF_RANGE = "count_out_of_range"
    OTHER_SOLID = "other_solid"


@dataclass(frozen=True)
class VolumeAttribution:
    """The volume of a casting split among the regions of a label array.

    Attributes:
        method: How the volumes were taken, the same for all of them.
        fallback: Why they are not the sum of the volume fractions; ``None`` when they are.
        cells_by_label: Volume of every label that has some, in voxels.
        unattributed_cells: Volume that belongs to no region (label 0), in voxels.
        total_cells: Volume of the casting in voxels, summed on its own and not over the
            regions.
        overlap_cells: Volume that the bodies of the surface count more than once, in voxels;
            ``None`` for a voxel count, which does not tell.
        cell_volume_m3: Volume of one voxel.
        uncertain_by_label: Estimated error of the volume of a label, in voxels, where the
            surfaces of overlapping bodies pass through the same voxel (module docstring, "Bodies
            that overlap"); label 0 is the unattributed volume. Empty for a voxel count.
    """

    method: VolumeMethod
    fallback: VolumeFallback | None
    cells_by_label: dict[int, float]
    unattributed_cells: float
    total_cells: float
    overlap_cells: float | None
    cell_volume_m3: float
    uncertain_by_label: dict[int, float] = field(default_factory=dict)

    def region_uncertain_share(self, region: int) -> float:
        """Estimated error of the volume of a region, either way, as a share of it, 0 to 1.

        0 when the volume is exact, and for a voxel count, which does not tell.
        """
        uncertain = self.uncertain_by_label.get(region, 0.0)
        if uncertain <= 0.0:
            return 0.0
        cells = self.cells_by_label.get(region, 0.0)
        return uncertain / cells if cells > uncertain else 1.0

    def region_volume_m3(self, region: int) -> float:
        """Volume of a region, 0 for a label that has none.

        Raises:
            ValueError: If the volume is not finite (it overflows float64).
        """
        return checked_total_volume_m3(self.cells_by_label.get(region, 0.0), self.cell_volume_m3)

    @property
    def attributed_volume_m3(self) -> float:
        """Volume of all regions together.

        Raises:
            ValueError: If the volume is not finite (it overflows float64).
        """
        cells = max(self.total_cells - self.unattributed_cells, 0.0)
        return checked_total_volume_m3(cells, self.cell_volume_m3, "voxel_volume_m3")

    @property
    def overlap_volume_m3(self) -> float | None:
        """Volume that the bodies count more than once; ``None`` for a voxel count."""
        if self.overlap_cells is None:
            return None
        return self.overlap_cells * self.cell_volume_m3


def attribute_volume(
    grid: VoxelGrid, labels: ArrayLike, surface: SurfaceMesh | ArrayLike
) -> VolumeAttribution:
    """Split the volume of the casting among the labeled regions (module docstring).

    Args:
        grid: The voxel grid the labels live on.
        labels: Integer array of the grid shape; 0 is no region, a positive value the region of
            the voxel. Labeled voxels must lie inside the solid.
        surface: The surface of the casting, as for
            :func:`~mrfoundry.mesh.surface_attribution.attribute_surface`.

    Raises:
        ValueError: Invalid labels or triangles.
    """
    return attribute_volumes(grid, (labels,), surface)[0]


def attribute_volumes(
    grid: VoxelGrid, label_arrays: Sequence[ArrayLike], surface: SurfaceMesh | ArrayLike
) -> tuple[VolumeAttribution, ...]:
    """:func:`attribute_volume` of each of ``label_arrays``, in their order.

    All of them take the volume the same way: when one has to count voxels, all do. Otherwise the
    results equal those of separate calls.
    """
    arrays = [checked_labels(grid, labels) for labels in label_arrays]
    parts = _body_parts(grid, arrays, surface)
    if not parts:
        return _attribute(grid, arrays, surface)
    is_divided = [divides_the_casting(grid, labels) for labels in arrays]
    divided = [labels for labels, split in zip(arrays, is_divided, strict=True) if split]
    undivided = [labels for labels, split in zip(arrays, is_divided, strict=True) if not split]
    by_part = [
        _attribute(part.grid, [part.labels(labels) for labels in divided], part.surface)
        for part in parts
    ]
    whole = _attribute(grid, undivided, surface) if undivided else ()
    # One calculation never mixes the two methods.
    reasons = [
        volumes[0].fallback for volumes in (*by_part, whole) if volumes and volumes[0].fallback
    ]
    if reasons:
        return tuple(count_volume(grid, labels, reasons[0]) for labels in arrays)
    of_divided = iter([_together(volumes) for volumes in zip(*by_part, strict=True)])
    of_undivided = iter(whole)
    return tuple(next(of_divided if split else of_undivided) for split in is_divided)


def _body_parts(
    grid: VoxelGrid,
    arrays: Sequence[NDArray[np.integer[Any]]],
    surface: SurfaceMesh | ArrayLike,
) -> tuple[BodyPart, ...]:
    """The separate bodies of the casting; none when it is taken as a whole."""
    given = surface if isinstance(surface, SurfaceMesh) else checked_triangles(surface)
    joined = joined_surface(given)
    if not arrays or joined is None or _reaches_out_of(grid, joined[0]):
        return ()
    # Bodies with a gap that counts as contact for the cooling area stay apart here: each keeps
    # its own metal in the voxels that they share.
    return body_parts(grid, arrays, joined[0])


def _together(volumes: Sequence[VolumeAttribution]) -> VolumeAttribution:
    """The volumes of the bodies of one casting, all taken from the fractions, added up."""
    by_label: dict[int, float] = {}
    uncertain: dict[int, float] = {}
    for volume in volumes:
        for label, cells in volume.cells_by_label.items():
            by_label[label] = by_label.get(label, 0.0) + cells
        for label, cells in volume.uncertain_by_label.items():
            uncertain[label] = uncertain.get(label, 0.0) + cells
    return VolumeAttribution(
        method=VolumeMethod.CUT_CELL_FRACTIONS,
        fallback=None,
        cells_by_label=dict(sorted(by_label.items())),
        unattributed_cells=math.fsum(volume.unattributed_cells for volume in volumes),
        total_cells=math.fsum(volume.total_cells for volume in volumes),
        overlap_cells=math.fsum(volume.overlap_cells or 0.0 for volume in volumes),
        cell_volume_m3=volumes[0].cell_volume_m3,
        uncertain_by_label=dict(sorted(uncertain.items())),
    )


def _attribute(
    grid: VoxelGrid,
    arrays: Sequence[NDArray[np.integer[Any]]],
    surface: SurfaceMesh | ArrayLike,
) -> tuple[VolumeAttribution, ...]:
    """:func:`attribute_volumes` of labels already validated, without telling bodies apart."""
    sums = [_Cells.of_labels(labels) for labels in arrays]
    source = _fraction_source(grid, surface)
    if isinstance(source, VolumeFallback):
        return tuple(count_volume(grid, labels, source) for labels in arrays)
    tiles = cut_cell_fraction_tiles(
        source.triangles_m, source.layout, source.shells, source.overlapping
    )
    far: list[tuple[NDArray[np.int64], NDArray[np.float64]]] = []
    far_count = 0
    overlap = 0.0
    open_cells = _OpenCells.none()
    for tile in tiles:
        columns, result = tile.columns, tile.result
        reason = _unusable_fractions(result, grid.mask[columns])
        if reason is not None:
            return tuple(count_volume(grid, labels, reason) for labels in arrays)
        for cells, labels in zip(sums, arrays, strict=True):
            left = _add_tile(cells, grid, labels, columns, result.fractions)
        far.append(left)  # the same voxels for every label array
        if len(result.undetermined_cells):
            open_cells.add(columns, result, grid.shape)
        overlap += result.overlap_cells
        far_count += len(far[-1][0])
        if far_count >= _FAR_VOXELS:
            for cells, labels in zip(sums, arrays, strict=True):
                _add_far(cells, grid, labels, far)
            far, far_count = [], 0
    if far_count:
        for cells, labels in zip(sums, arrays, strict=True):
            _add_far(cells, grid, labels, far)
    uncertain = [_Cells.of_labels(labels) for labels in arrays]
    if open_cells.count:
        voxels, known = open_cells.joined()
        fractions, error = sample_overlaps(
            source.triangles_m, source.shells, source.layout, voxels, known
        )
        # What is metal once is no longer counted as overlap, so the volume and the reference
        # volume of the casting stay equal.
        overlap -= float((fractions - known.lower).sum())
        for labels, cells, unsure in zip(arrays, sums, uncertain, strict=True):
            regions = _regions_of(grid, labels, voxels)
            cells.add(regions, fractions - known.lower)
            unsure.add(regions, error)
    return tuple(
        cells.attribution(
            VolumeMethod.CUT_CELL_FRACTIONS, None, overlap, grid.voxel_volume_m3, more.by_label()
        )
        for cells, more in zip(sums, uncertain, strict=True)
    )


def count_volume(grid: VoxelGrid, labels: ArrayLike, reason: VolumeFallback) -> VolumeAttribution:
    """The volume of the regions as the number of their voxels, for the ``reason`` given."""
    label_array = checked_labels(grid, labels)
    cells = _Cells.of_labels(label_array)
    for planes in _slabs(grid.shape):
        inside = grid.mask[planes]
        cells.add(label_array[planes][inside], np.ones(int(np.count_nonzero(inside))))
    return cells.attribution(VolumeMethod.VOXEL_COUNT, reason, None, grid.voxel_volume_m3)


@dataclass(frozen=True)
class _FractionSource:
    """What the volume fractions of a surface on the grid are calculated from."""

    triangles_m: NDArray[np.float64]
    layout: GridLayout
    shells: ShellStructure
    overlapping: Sequence[int]


def _fraction_source(
    grid: VoxelGrid, surface: SurfaceMesh | ArrayLike
) -> _FractionSource | VolumeFallback:
    """The surface for its volume fractions on the grid, or why it has none."""
    given = surface if isinstance(surface, SurfaceMesh) else checked_triangles(surface)
    joined = joined_surface(given)
    if joined is None:
        return VolumeFallback.OPEN_SURFACE
    mesh = joined[0]
    if _reaches_out_of(grid, mesh):
        return VolumeFallback.OTHER_SOLID
    if not mesh.is_watertight:
        return VolumeFallback.OPEN_SURFACE
    shells = find_shells(mesh)
    if not shells.oriented:
        return VolumeFallback.UNKNOWN_ORIENTATION
    layout = GridLayout(
        origin_m=grid.origin_m,
        spacing_m=grid.spacing_m,
        shape=grid.shape,
        alignment=grid.alignment,
        padding_voxels=grid.padding_voxels,
    )
    return _FractionSource(mesh.triangles_m, layout, shells, overlapping_shells(mesh, shells))


def _reaches_out_of(grid: VoxelGrid, mesh: SurfaceMesh) -> bool:
    """Whether the surface has a point outside the grid, beyond the largest coordinate band."""
    # A part of a casting has the vertices of all bodies (BodyPart.surface), so not mesh.bounds_m.
    points_m = mesh.triangles_m.reshape(-1, 3)
    bounds_m = np.stack([points_m.min(axis=0), points_m.max(axis=0)])
    low, high = (bounds_m - np.asarray(grid.origin_m)) / np.asarray(grid.spacing_m)
    band = MAX_COORDINATE_BAND_VOXELS
    return bool(np.any(low < -band) or np.any(high > np.asarray(grid.shape) + band))


def _unusable_fractions(
    result: CutCellFractions, inside: NDArray[np.bool_]
) -> VolumeFallback | None:
    """Why the fractions of a tile cannot be used, or ``None`` (module docstring)."""
    if result.void_undetermined:
        return VolumeFallback.UNDETERMINED_CELLS
    if result.count_out_of_range:
        return VolumeFallback.COUNT_OUT_OF_RANGE
    # Exactly 0 and 1 are the cells that the surface does not cut. The lower bound of a cell that
    # it does cut can be 0 too.
    empty = result.fractions == 0.0
    empty.flat[result.undetermined_cells] = False
    if np.any(inside & empty) or np.any(~inside & (result.fractions == 1.0)):
        return VolumeFallback.OTHER_SOLID
    return None


@dataclass
class _OpenCells:
    """The voxels that several overlapping bodies cut, with the bounds of their fractions."""

    voxels: list[NDArray[np.int64]]
    known: list[KnownFractions]
    count: int = 0

    @classmethod
    def none(cls) -> _OpenCells:
        return cls([], [])

    def add(
        self, columns: tuple[slice, slice], result: CutCellFractions, shape: tuple[int, int, int]
    ) -> None:
        """Add those of one tile."""
        cells = result.undetermined_cells
        i, j, k = np.unravel_index(cells, result.fractions.shape)
        self.voxels.append(
            np.ravel_multi_index((i + columns[0].start, j + columns[1].start, k), shape)
        )
        self.known.append(
            KnownFractions(
                lower=result.fractions.flat[cells],
                upper=result.undetermined_upper,
                body_sum=result.undetermined_sum,
                largest_body=result.undetermined_largest,
            )
        )
        self.count += len(cells)

    def joined(self) -> tuple[NDArray[np.int64], KnownFractions]:
        return np.concatenate(self.voxels), KnownFractions.joined(self.known)


class _Cells:
    """Running sums of the volume of every label, in voxels."""

    def __init__(self, top: int) -> None:
        self._bins = np.zeros(top + 1) if top <= _MAX_BINS else None
        self._sums: dict[int, float] = {}
        self._total = 0.0

    @classmethod
    def of_labels(cls, labels: NDArray[np.integer[Any]]) -> _Cells:
        return cls(int(labels.max(initial=0)))

    def add(self, labels: NDArray[np.integer[Any]], fractions: NDArray[np.float64]) -> None:
        self._total += float(fractions.sum())
        if self._bins is not None:
            self._bins += np.bincount(labels, weights=fractions, minlength=len(self._bins))
            return
        found, position = np.unique(labels, return_inverse=True)
        sums = np.bincount(position.ravel(), weights=fractions, minlength=len(found))
        for label, cells in zip(found.tolist(), sums.tolist(), strict=True):
            self._sums[label] = self._sums.get(label, 0.0) + cells

    def attribution(
        self,
        method: VolumeMethod,
        fallback: VolumeFallback | None,
        overlap_cells: float | None,
        cell_volume_m3: float,
        uncertain_by_label: dict[int, float] | None = None,
    ) -> VolumeAttribution:
        by_label = self.by_label()
        unattributed = by_label.pop(0, 0.0)
        return VolumeAttribution(
            method=method,
            fallback=fallback,
            cells_by_label=by_label,
            unattributed_cells=unattributed,
            total_cells=self._total,
            overlap_cells=overlap_cells,
            cell_volume_m3=cell_volume_m3,
            uncertain_by_label=uncertain_by_label or {},
        )

    def by_label(self) -> dict[int, float]:
        """The volume of every label that has some, label 0 included."""
        sums = self._sums
        if self._bins is not None:
            labels = np.flatnonzero(self._bins)
            sums = dict(zip(labels.tolist(), self._bins[labels].tolist(), strict=True))
        return {label: cells for label, cells in sorted(sums.items()) if cells > 0.0}


def _add_far(
    cells: _Cells,
    grid: VoxelGrid,
    labels: NDArray[np.integer[Any]],
    far: list[tuple[NDArray[np.int64], NDArray[np.float64]]],
) -> None:
    """Add the volume of the voxels far from the mask that :func:`_add_tile` left."""
    voxels = np.concatenate([part for part, _ in far])
    fractions = np.concatenate([part for _, part in far])
    cells.add(_nearest_labels(grid, labels, voxels), fractions)


def _regions_of(
    grid: VoxelGrid, labels: NDArray[np.integer[Any]], voxels: NDArray[np.int64]
) -> NDArray[np.integer[Any]]:
    """The label that the metal in each of the flat indices ``voxels`` belongs to.

    That of the voxel, or of the nearest voxel of the mask if it is not in the mask, as
    :func:`_add_tile` and :func:`_add_far` find it.
    """
    regions = labels.reshape(-1)[voxels].copy()
    outside = np.flatnonzero(~grid.mask.reshape(-1)[voxels])
    left = np.stack(np.unravel_index(voxels[outside], grid.shape), axis=1).astype(np.int64)
    shape = np.asarray(grid.shape)
    for offset in _offsets_by_distance(grid.spacing_m):
        if not len(left):
            return regions
        neighbor = left + offset
        found = np.all((neighbor >= 0) & (neighbor < shape), axis=1)
        found[found] = grid.mask[tuple(neighbor[found].T)]
        regions[outside[found]] = labels[tuple(neighbor[found].T)]
        left, outside = left[~found], outside[~found]
    if len(left):
        regions[outside] = _nearest_labels(grid, labels, left)
    return regions


def _add_tile(
    cells: _Cells,
    grid: VoxelGrid,
    labels: NDArray[np.integer[Any]],
    columns: tuple[slice, slice],
    fractions: NDArray[np.float64],
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Add the volume of the tile of ``columns`` to the sums, without the voxels far from the mask.

    Returns:
        The voxels with metal and no voxel of the mask among the 27 around them, shape
        ``(n, 3)``, and their fractions.
    """
    inside = grid.mask[columns]
    cells.add(labels[columns][inside], fractions[inside])
    cut = np.nonzero(~inside & (fractions > 0.0))
    left_fractions = fractions[cut]
    left = np.stack(cut, axis=1).astype(np.int64)
    left += np.array([columns[0].start, columns[1].start, 0])
    shape = np.asarray(grid.shape)
    for offset in _offsets_by_distance(grid.spacing_m):
        if not len(left):
            break
        neighbor = left + offset
        found = np.all((neighbor >= 0) & (neighbor < shape), axis=1)
        found[found] = grid.mask[tuple(neighbor[found].T)]
        cells.add(labels[tuple(neighbor[found].T)], left_fractions[found])
        left, left_fractions = left[~found], left_fractions[~found]
    return left, left_fractions


def _offsets_by_distance(spacing_m: tuple[float, float, float]) -> NDArray[np.int64]:
    """The steps to the 26 voxels around a voxel, the nearest first.

    Steps of the same length keep the order of the grid axes, that of the surface attribution.
    """
    offsets = np.array(list(np.ndindex(3, 3, 3)), dtype=np.int64) - 1
    offsets = offsets[np.any(offsets != 0, axis=1)]
    # Relative to the largest edge, so that no square underflows or overflows.
    edges = np.asarray(spacing_m) / max(spacing_m)
    # Sorted before the sum, so that steps along different axes with the same edges give the
    # same sum.
    squares = np.sort((offsets * edges) ** 2, axis=1).sum(axis=1)
    nearest_first: NDArray[np.int64] = offsets[np.argsort(squares, kind="stable")]
    return nearest_first


def _nearest_labels(
    grid: VoxelGrid, labels: NDArray[np.integer[Any]], voxels: NDArray[np.int64]
) -> NDArray[np.integer[Any]]:
    """Label of the voxel of the mask nearest to each of ``voxels``, at any distance.

    0 when the mask is empty. Only the voxels of the mask with a neighbor outside it are
    searched: from any other one, a step towards the point ends in a nearer voxel of the mask.
    They are searched ``_TREE_VOXELS`` at a time, so that the search trees stay small on a large
    grid with thin walls, where most voxels of the mask lie at its border.
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    found = np.zeros(len(voxels), dtype=labels.dtype)
    nearest = np.full(len(voxels), np.inf)
    edges = np.asarray(grid.spacing_m) / max(grid.spacing_m)
    points = voxels * edges
    for planes in _slabs(grid.shape):
        border = _border_voxels(grid.mask, planes)
        for start in range(0, len(border), _TREE_VOXELS):
            part = border[start : start + _TREE_VOXELS]
            # Neither balanced nor compact: faster to build, and there are few points to look up.
            tree = cKDTree(part * edges, compact_nodes=False, balanced_tree=False)
            distances, index = tree.query(points)
            nearer = distances < nearest
            nearest[nearer] = distances[nearer]
            found[nearer] = labels[tuple(part[index[nearer]].T)]
    return found


def _border_voxels(mask: NDArray[np.bool_], planes: slice) -> NDArray[np.int64]:
    """The voxels of the mask in ``planes`` with a voxel of the grid outside it next to them."""
    low = max(planes.start - 1, 0)
    block = mask[low : planes.stop + 1]
    border = np.zeros(block.shape, dtype=bool)
    for axis in range(3):
        differs = np.diff(block, axis=axis)
        first = tuple(slice(None, -1) if a == axis else slice(None) for a in range(3))
        second = tuple(slice(1, None) if a == axis else slice(None) for a in range(3))
        border[first] |= differs
        border[second] |= differs
    border &= block
    own = border[planes.start - low : planes.stop - low]
    voxels = np.stack(np.nonzero(own), axis=1).astype(np.int64)
    voxels[:, 0] += planes.start
    return voxels


def _slabs(shape: tuple[int, int, int]) -> Iterator[slice]:
    """Consecutive x planes of about ``_SLAB_CELLS`` cells, at least one plane each."""
    step = max(_SLAB_CELLS // (shape[1] * shape[2]), 1)
    for start in range(0, shape[0], step):
        yield slice(start, min(start + step, shape[0]))
