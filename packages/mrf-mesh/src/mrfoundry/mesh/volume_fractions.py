"""Exact cut-cell volume fractions of a closed surface mesh on a voxel grid (ADR 0015).

The *volume fraction* of a voxel is the part of its volume that lies inside the material:
0 outside, 1 inside, and in between in the cut cells that the surface passes through. The
volume of a region is the sum of its fractions times the cell volume. Unlike the binary mask
of :mod:`mrfoundry.mesh.voxelization` (voxel-center sampling), the fractions do not depend
on where the grid lies relative to the surface, up to rounding and the coordinate band
below. Material outside the layout is ignored, as in the mask.

**Method: column clipping.** Along a vertical line through a closed surface, the length of
the material below a height ``f`` is the sum, over the crossings below ``f``, of ``f - z``
where the line enters the material and ``z - f`` where it leaves it. Integrated over a voxel
column (the cells with the same ``(i, j)``), this is a sum over the triangles of
``w * integral of (z - f)`` over the part of the triangle's ``(x, y)`` projection that lies in
the column and below ``f``, taken with the signed (counterclockwise positive) projected area:
a triangle facing ``-z`` (the line enters) has a negative projected area. ``w`` is the
triangle's weight for the material count (:attr:`ShellStructure.face_weights
<mrfoundry.geometry.shells.ShellStructure.face_weights>`). With ``F(k)`` that integral up to
the face ``z = k`` of the column, in voxel units, the fraction of cell ``k`` is
``F(k + 1) - F(k)``.

Every triangle is clipped to each column that its ``(x, y)`` projection touches
(Sutherland-Hodgman, against the four side planes of the column); the columns are found
per x strip of its bounding box, so a long triangle across the grid diagonal is not
clipped against the many columns of its bounding box that it misses (issue #1578). The
resulting convex piece adds to ``F`` at the faces above it in closed form (its signed
projected area and its first moment in z), and it is clipped again against ``z <= k`` at
every face ``k`` it straddles.

**Near-vertical facets** (issue #1070: volume off by up to 6.1e-4 unless they are
handled). The clipping works on the 3D corners of the pieces: every new corner is
interpolated along an edge of the piece, and the integrals come from a fan of triangles
over the corners. Nothing divides by the z component of a normal, so a facet whose normal
is horizontal up to rounding (the side facets of a tessellated cylinder, tilted or read
from STEP) adds a contribution of the size of its tiny projected area, as it should. The
form that writes each triangle as ``z = c + gx * x + gy * y`` divides by that component,
so its gradients grow without bound on such facets; it needs a cut-off on the normal that
this form does not.

**Exact 0 and 1: the coordinate band.** The fractions use the coordinate band of the
layout and the mask (ADR 0015 decision 3): per axis,
:func:`~mrfoundry.mesh.alignment.coordinate_band_voxels` of the largest absolute
coordinate. A piece of the surface cuts a cell only where it reaches into it by more than
the band, and a piece that lies within the band of a side plane of its column cuts none of
its cells. A cell that no piece cuts gets the nearest integer of its value, the material
count there, so it is exactly 0 or 1. So a face that lies on a grid plane up to rounding
(the bounding-box faces on the default aligned layout, or a float32 copy of a model) gives
whole cells on both sides. The value of such a cell differs from its integer by at most the
material within the band of its faces, at most ``2 * (bx + by + bz)`` of the cell (band
``b`` in voxels, at most ``MAX_COORDINATE_BAND_VOXELS`` = 0.01 each, so the nearest integer
is the count). That is all the band changes: cut cells keep their exact values, and a
surface farther than the band from every grid plane is not affected. The volume changes by
that material: of the order of the rounding for faces that lie on grid planes up to
rounding, of second order in the band where a vertex of a tessellated surface pokes into a
cell by less than the band, and of first order only where a face or an edge runs along a
grid plane within the band (a face that is genuinely, not by rounding, that close to it).
The mask's tie rule (ADR 0007 amendment 1, item 4) has no counterpart here: the fractions
are continuous in the geometry, so a face exactly on a grid plane gives the same fractions
whichever side it is taken to lie on. Cut cells carry the rounding of the integrals, of the
order of 1e-15 per cell, and are clipped to ``[0, 1]``.

**Overlapping bodies: the material-count rule** (ADR 0007 amendment 1, item 3; see
:mod:`mrfoundry.geometry.shells`). A point is material when its material count, the bodies
enclosing it minus the voids enclosing it, is positive. Where the count is 0 or 1 in a whole
cell, its fraction is the integral of the count, which is linear in the triangles and so
exact. That holds in every cell of a mesh whose shells do not overlap
(:func:`~mrfoundry.geometry.shells.overlapping_shells`), and in every cell of any mesh where
at most one overlapping body and no overlapping void has a nonzero fraction. Elsewhere the
fractions of the single shells are combined per cell: with all of them 0 or 1, or only one
of them strictly between, the count, and so the fraction, is known exactly. A cell that two
or more shells cut in this way (for example where the surfaces of two overlapping bodies
cross) has a fraction that the single fractions do not determine; the cell and its upper
bound are reported (:attr:`CutCellFractions.undetermined_cells`), and its stored value is
**provisionally the lower bound**. The value to use there is not decided: a rule for the
value, or a boolean union of the bodies before the fractions, needs a decision. Until then
the volume of crossing overlapping bodies is biased low (see
:attr:`CutCellFractions.volume_m3`).

**Not handled here.** A mesh without consistent orientation has no material count (the
mask then uses the parity rule) and is rejected.

**A shell that encloses a region more than once.** The rule above takes the count of a single
shell to be 0 or 1 everywhere. Where the surface of a shell crosses itself it can be 2 or -1
(two bodies separated the wrong way round, :mod:`mrfoundry.geometry.shells`, "Material"). In a
mesh without overlapping shells only the count of all shells together matters, so there it is
the sum that must be 0 or 1. The fractions of the cells next to such a region can be wrong, and
no bound is known for them. :attr:`CutCellFractions.count_out_of_range` says that a cell with
such a count was seen: its value lies nearer to another integer than to 0 or 1, which no
rounding can cause. A region that nowhere fills half a cell is not seen.

**Tiles.** Every column is computed on its own, so the grid can be split into rectangles of
whole columns (*tiles*) and computed one after the other: :func:`cut_cell_fraction_tiles`
yields them, and the memory below is then that of one tile instead of the grid. The values
are those of the whole grid up to rounding, because the coordinates are shifted by a whole
number of voxels.

**Memory** (peak, measured with ``tracemalloc`` on 1 to 10 million cells; issue #1578).
For one shell, two float64 arrays and an int32 array of the grid size: 20 bytes per cell.
The scatter-adds into them need memory of the size of a chunk, not of the range of cells
it reaches. With overlapping shells, the per-cell data of the combination are nine arrays
of the grid size (42 bytes per cell), and while the fractions of a shell are computed, its
arrays above take 20 bytes per cell of its bounding box. At the end, the rule works on
fancy-indexed copies of the cells where it applies (those that two overlapping bodies, or
an overlapping void, reach into): about 105 bytes per such cell, besides 9 bytes per cell
of the grid. The peak is the larger of the two stages, so it depends on how far the
bodies overlap. Measured (with chunks of 1024 pairs): 53.5 bytes per cell for two boxes,
each in about half of the grid, that overlap in a tenth of it (the shell stage), and 95.7
for two boxes, each in about 0.92 of the grid, that overlap in 0.84 of it (the rule stage,
9 + 105 * 0.84). Besides, the (triangle, column) pairs are processed in chunks of at most
``_PAIR_CHUNK`` pairs, as in the mask, about 1.7 kB per pair (about 115 MB for a whole
chunk, which adds 12 bytes per cell on 10 million cells and more on smaller grids).
"""

from __future__ import annotations

import operator
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry.shells import ShellRole, ShellStructure, find_shells, overlapping_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import (
    MAX_COORDINATE_BAND_VOXELS,
    GridLayout,
    coordinate_band_voxels,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.voxel_grid import _checked_spacing, _checked_volume_m3, _triple
from mrfoundry.mesh.voxelization import require_watertight

__all__ = [
    "CutCellFractions",
    "FractionTile",
    "cut_cell_fraction_tiles",
    "cut_cell_fractions",
    "cut_cell_fractions_of_triangles",
]

Band = tuple[float, float, float]
"""The coordinate band in voxels along x, y and z."""

# Upper bound on (triangle, column), (strip, column) and (piece, straddled face) pairs
# processed at once. It bounds the working memory that does not grow with the grid (about
# 1.7 kB per pair, measured; module docstring).
_PAIR_CHUNK = 65_536

# Cells of a tile of :func:`cut_cell_fraction_tiles`, unless one column has more. It bounds the
# memory per tile (at most about 115 bytes per cell, module docstring) near that of a chunk of
# pairs. A software parameter.
_TILE_CELLS = 1 << 20

# A triangle whose bounding box spans at most this many rows of columns (in y) is paired
# with every column of its bounding box: the y range per x strip can leave out at most one
# column per strip there, and computing it costs about as much as clipping that column
# (issue #1578: a thin cylinder along x was about 15% slower with it). An algorithmic
# choice, not a physical constant.
_NARROW_ROWS = 2


@dataclass(frozen=True)
class CutCellFractions:
    """Volume fractions of the voxels of a grid layout.

    Attributes:
        fractions: Fraction of every voxel inside the material, shape ``layout.shape``,
            float64 in ``[0, 1]``: exactly 0 and 1 in the cells that the surface does not
            cut (by more than the coordinate band). In the undetermined cells,
            provisionally the lower bound (see the module docstring).
        undetermined_cells: Flat indices (C order) of the cells whose fraction the shells'
            own fractions do not determine (see the module docstring); empty unless bodies
            overlap.
        undetermined_upper: The upper bound of the fraction of each undetermined cell.
        cell_volume_m3: Volume of one voxel.
        overlap_cells: Material that the bodies count more than once, in cells: the sum of the
            material counts minus the sum of the fractions. 0 unless bodies overlap. As
            uncertain as the fractions where there are undetermined cells.
        count_out_of_range: Whether a shell encloses part of the grid more than once or inside
            out, so that the fractions near it can be wrong (see the module docstring).
    """

    fractions: NDArray[np.float64]
    undetermined_cells: NDArray[np.int64]
    undetermined_upper: NDArray[np.float64]
    cell_volume_m3: float
    overlap_cells: float = 0.0
    count_out_of_range: bool = False

    @property
    def volume_m3(self) -> float:
        """The material volume: the sum of the fractions times the cell volume.

        Exact up to rounding and the coordinate band when there are no undetermined cells.
        With undetermined cells (bodies whose surfaces cross in a cell) it is a lower
        bound, not the volume: the undetermined cells hold their lower bound until the value
        rule is decided. For a 64-sided riser cylinder (radius 15 mm, height 53.7 mm) set
        10.3 mm into a 100 x 80 x 50 mm box, on the bounding-box aligned layout at 4, 2 and
        1 mm voxels and three placements, it was 2.1e-5 to 2.4e-4 below the volume of the
        union, far above the rounding. Callers that need the volume of such a model must not
        take it as exact; :attr:`upper_volume_m3` bounds it from above.

        Raises:
            ValueError: If the volume is not finite: it overflows float64, or a directly
                built instance has a fraction or cell volume that is not finite.
        """
        cells = float(self.fractions.sum())
        return _checked_volume_m3(cells * self.cell_volume_m3, cells, self.cell_volume_m3)

    @property
    def upper_volume_m3(self) -> float:
        """The upper bound of the material volume; :attr:`volume_m3` without undetermined cells.

        Raises:
            ValueError: If this bound or :attr:`volume_m3` is not finite, as in
                :attr:`volume_m3`.
        """
        lower = self.fractions.ravel()[self.undetermined_cells]
        excess = float((self.undetermined_upper - lower).sum())
        upper_m3 = self.volume_m3 + excess * self.cell_volume_m3
        cells = float(self.fractions.sum()) + excess
        return _checked_volume_m3(upper_m3, cells, self.cell_volume_m3, "upper_volume_m3")


@dataclass(frozen=True)
class FractionTile:
    """The volume fractions of a rectangle of whole columns of the grid.

    Attributes:
        columns: The columns ``(i, j)`` of the tile, as slices of the first two axes of the
            grid.
        result: Their fractions, shape ``(columns along x, columns along y, nz)``; the
            undetermined cells are flat indices into this array.
    """

    columns: tuple[slice, slice]
    result: CutCellFractions


def cut_cell_fractions(surface_mesh: SurfaceMesh, layout: GridLayout) -> CutCellFractions:
    """Exact volume fractions of a watertight surface mesh on a grid layout.

    Args:
        surface_mesh: Watertight, consistently oriented surface mesh in meters.
        layout: Grid layout, usually from ``layout_voxel_grid``.

    Returns:
        The fractions; see the module docstring.

    Raises:
        OpenSurfaceError: If the mesh is not watertight.
        ValueError: If its triangles are not consistently oriented, or the layout is not
            valid (see :func:`cut_cell_fractions_of_triangles`).
        TypeError: If an entry of the layout's shape is not an integer.
    """
    require_watertight(surface_mesh)
    shells = find_shells(surface_mesh)
    overlapping = overlapping_shells(surface_mesh, shells) if shells.oriented else ()
    return cut_cell_fractions_of_triangles(surface_mesh.triangles_m, layout, shells, overlapping)


def cut_cell_fractions_of_triangles(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    shells: ShellStructure,
    overlapping: Sequence[int] = (),
    *,
    band_voxels: ArrayLike | None = None,
) -> CutCellFractions:
    """Exact volume fractions of the triangles of a surface known to be watertight.

    Args:
        triangles_m: Triangle corners in meters, shape ``(m, 3, 3)``.
        layout: Grid layout.
        shells: The shells of the surface, from
            :func:`~mrfoundry.geometry.shells.find_shells`.
        overlapping: Indices into ``shells.shells`` of the shells that overlap another
            shell, from :func:`~mrfoundry.geometry.shells.overlapping_shells`.
        band_voxels: Coordinate band in voxels along x, y and z (see the module
            docstring), at most ``MAX_COORDINATE_BAND_VOXELS``. By default the band of the
            layout and the mask for these triangles; 0 turns the band off, so every cell
            the surface reaches into is cut.

    Raises:
        ValueError: If the layout's spacing is not finite and positive, its cell volume
            is not finite, positive and normal, or its origin is not finite (with the
            messages of :class:`~mrfoundry.mesh.voxel_grid.VoxelGrid`, which the mask
            builds), its shape has a negative entry, a corner is not finite, the triangles
            are not consistently oriented, the shells do not match the triangles, or the
            band is out of range.
        TypeError: If an entry of the layout's shape is not an integer, as when the mask
            is built.
    """
    surface = _GridSurface.of(triangles_m, layout, shells, overlapping, band_voxels)
    nx, ny, _ = surface.shape
    return surface.fractions(slice(0, nx), slice(0, ny))


def cut_cell_fraction_tiles(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    shells: ShellStructure,
    overlapping: Sequence[int] = (),
) -> Iterator[FractionTile]:
    """The fractions of :func:`cut_cell_fractions_of_triangles`, a part of the grid at a time.

    The tiles hold about a million cells or one column, cover every column once and come in
    the order of the columns (see "Tiles" in the module docstring). Arguments and errors are
    those of :func:`cut_cell_fractions_of_triangles`; the errors are raised with the first
    tile.
    """
    surface = _GridSurface.of(triangles_m, layout, shells, overlapping, None)
    for columns in _tiles(surface.shape, _TILE_CELLS):
        yield FractionTile(columns, surface.fractions(*columns))


def _tiles(shape: tuple[int, int, int], cells: int) -> Iterator[tuple[slice, slice]]:
    """Rectangles of whole columns with at most ``cells`` cells, or one column, each.

    Whole x planes where one fits, otherwise parts of one x plane.
    """
    nx, ny, nz = shape
    if min(shape) == 0:
        return
    columns = max(cells // nz, 1)
    step_x = max(columns // ny, 1)
    step_y = min(columns, ny)
    for i in range(0, nx, step_x):
        for j in range(0, ny, step_y):
            yield slice(i, min(i + step_x, nx)), slice(j, min(j + step_y, ny))


@dataclass(frozen=True)
class _GridSurface:
    """The triangles of a surface in voxel units, checked, with what a tile needs of them."""

    corners: NDArray[np.float64]
    """Voxel units: cell ``(i, j, k)`` is ``[i, i + 1] x [j, j + 1] x [k, k + 1]``."""
    weights: NDArray[np.float64]
    low: NDArray[np.float64]
    """Smallest x and y of every triangle."""
    high: NDArray[np.float64]
    """Largest x and y of every triangle."""
    shells: ShellStructure
    overlapping: frozenset[int]
    shape: tuple[int, int, int]
    band: Band
    cell_volume_m3: float

    @classmethod
    def of(
        cls,
        triangles_m: NDArray[np.float64],
        layout: GridLayout,
        shells: ShellStructure,
        overlapping: Sequence[int],
        band_voxels: ArrayLike | None,
    ) -> _GridSurface:
        origin, spacing, shape = _checked_layout(layout)
        weights = shells.face_weights
        if weights is None:
            raise ValueError(
                "volume fractions need a consistently oriented surface mesh: without it the "
                "material count is not defined"
            )
        triangles = np.asarray(triangles_m, dtype=np.float64)
        if triangles.ndim != 3 or triangles.shape[1:] != (3, 3):
            raise ValueError(f"triangles_m must have shape (m, 3, 3), got {triangles.shape}")
        if not np.all(np.isfinite(triangles)):
            raise ValueError("triangles_m must be finite: a NaN or infinite corner has no volume")
        if weights.shape != (len(triangles),):
            raise ValueError("the shells must have one shell index per triangle")
        corners = (triangles - origin) / spacing
        band = _band_voxels(triangles, spacing) if band_voxels is None else _band_of(band_voxels)
        return cls(
            corners=corners,
            weights=weights.astype(np.float64),
            low=corners[:, :, :2].min(axis=1),
            high=corners[:, :, :2].max(axis=1),
            shells=shells,
            overlapping=frozenset(int(index) for index in overlapping),
            shape=shape,
            band=band,
            cell_volume_m3=float(np.prod(spacing)),
        )

    def fractions(self, along_x: slice, along_y: slice) -> CutCellFractions:
        """The fractions of the columns ``along_x`` and ``along_y``."""
        shape = (along_x.stop - along_x.start, along_y.stop - along_y.start, self.shape[2])
        # A whole number of voxels, so no corner moves relative to the grid.
        shift = np.array([along_x.start, along_y.start, 0], dtype=np.float64)
        near = (
            (self.high[:, 0] >= along_x.start)
            & (self.low[:, 0] <= along_x.stop)
            & (self.high[:, 1] >= along_y.start)
            & (self.low[:, 1] <= along_y.stop)
        )
        if self.overlapping:
            return _combine_shells(
                self.corners,
                near,
                shift,
                self.shells,
                self.overlapping,
                shape,
                self.band,
                self.cell_volume_m3,
            )
        fractions = _shell_fractions(
            self.corners[near] - shift, self.weights[near], shape, self.band
        )
        out_of_range = _count_out_of_range(fractions)
        np.clip(fractions, 0.0, 1.0, out=fractions)
        return CutCellFractions(
            fractions=fractions,
            undetermined_cells=np.zeros(0, dtype=np.int64),
            undetermined_upper=np.zeros(0, dtype=np.float64),
            cell_volume_m3=self.cell_volume_m3,
            count_out_of_range=out_of_range,
        )


def _count_out_of_range(counts: NDArray[np.float64]) -> bool:
    """Whether the mean count of a cell lies nearer to another integer than to 0 or 1."""
    return bool(counts.size) and not (counts.min() >= -0.5 and counts.max() <= 1.5)


def _checked_layout(
    layout: GridLayout,
) -> tuple[NDArray[np.float64], NDArray[np.float64], tuple[int, int, int]]:
    """The origin, spacing and shape of a layout; a ValueError where they are not valid.

    The spacing and origin checks and messages are those of
    :class:`~mrfoundry.mesh.voxel_grid.VoxelGrid` (its helpers are reused), so a layout that
    the mask rejects is rejected here with the same message (issue #1577: without them, a
    zero, negative or NaN spacing or a NaN origin gave a volume of 0; issue #1586: a
    spacing whose cell volume underflows to 0 or overflows gave a volume of 0 or NaN, and
    one whose cell volume is subnormal gave a volume off by up to tens of percent). A
    shape entry that is not an integer raises the TypeError that building the mask raises,
    instead of being truncated. A shape with a zero entry is valid: it has no cells. The
    padding is not checked, because the fractions do not use it.
    """
    spacing = np.asarray(_checked_spacing(layout.spacing_m), dtype=np.float64)
    origin = np.asarray(_triple(layout.origin_m, "origin_m"), dtype=np.float64)
    nx, ny, nz = (operator.index(n) for n in layout.shape)
    if min(nx, ny, nz) < 0:
        raise ValueError(f"shape must be non-negative, got {layout.shape!r}")
    return origin, spacing, (nx, ny, nz)


def _band_of(band_voxels: ArrayLike) -> Band:
    band = np.broadcast_to(np.asarray(band_voxels, dtype=np.float64), (3,))
    if not np.all((band >= 0.0) & (band <= MAX_COORDINATE_BAND_VOXELS)):
        raise ValueError(
            f"band_voxels must lie in [0, {MAX_COORDINATE_BAND_VOXELS}], got {band_voxels!r}"
        )
    return (float(band[0]), float(band[1]), float(band[2]))


def _band_voxels(triangles_m: NDArray[np.float64], spacing_m: NDArray[np.float64]) -> Band:
    """The coordinate band of the layout and the mask, per axis, in voxels."""
    if triangles_m.size == 0:
        return (0.0, 0.0, 0.0)
    band = coordinate_band_voxels(max_abs_coordinate_m(triangles_m), spacing_m)
    return (float(band[0]), float(band[1]), float(band[2]))


def _combine_shells(
    corners: NDArray[np.float64],
    near: NDArray[np.bool_],
    shift: NDArray[np.float64],
    shells: ShellStructure,
    overlapping: frozenset[int],
    shape: tuple[int, int, int],
    band: Band,
    cell_volume_m3: float,
) -> CutCellFractions:
    """The material-count rule over shells that overlap (see the module docstring).

    For the ``shape`` cells from the cell ``shift`` on; ``near`` are the triangles that reach
    into their columns.
    """
    stacked = np.zeros(shape, dtype=np.float64)  # sum of role sign * shell fraction
    full_count = np.zeros(shape, dtype=np.int16)  # material count of the shells at 1
    partial_bodies = np.zeros(shape, dtype=np.int16)
    partial_voids = np.zeros(shape, dtype=np.int16)
    body_sum = np.zeros(shape, dtype=np.float64)  # sum of the partial body fractions
    body_max = np.zeros(shape, dtype=np.float64)
    void_sum = np.zeros(shape, dtype=np.float64)
    overlapping_bodies = np.zeros(shape, dtype=np.int16)  # with a nonzero fraction
    overlapping_voids = np.zeros(shape, dtype=np.int16)
    out_of_range = False
    for index, shell in enumerate(shells.shells):
        faces = shell.face_indices[near[shell.face_indices]]
        if not len(faces):
            continue
        shell_corners = corners[faces] - shift
        low = np.clip(np.floor(shell_corners.min(axis=(0, 1))), 0, shape).astype(np.int64)
        high = np.clip(np.ceil(shell_corners.max(axis=(0, 1))), 0, shape).astype(np.int64)
        if np.any(high <= low):
            continue  # the shell lies outside the grid
        box = tuple(slice(int(a), int(b)) for a, b in zip(low, high, strict=True))
        sub_shape = (int(high[0] - low[0]), int(high[1] - low[1]), int(high[2] - low[2]))
        # The fraction of the region the shell encloses, whichever way it is oriented.
        orientation = 1.0 if shell.volume_m3 >= 0.0 else -1.0
        weights = np.full(len(shell_corners), orientation)
        fraction = _shell_fractions(shell_corners - low, weights, sub_shape, band)
        out_of_range |= _count_out_of_range(fraction)
        np.clip(fraction, 0.0, 1.0, out=fraction)
        sign = shell.role_sign
        stacked[box] += sign * fraction
        full = fraction == 1.0
        partial = (fraction > 0.0) & ~full
        full_count[box] += sign * full.astype(np.int16)
        if shell.role is ShellRole.BODY:
            partial_bodies[box] += partial
            body_sum[box] += np.where(partial, fraction, 0.0)
            np.maximum(body_max[box], np.where(partial, fraction, 0.0), out=body_max[box])
            if index in overlapping:
                overlapping_bodies[box] += fraction > 0.0
        else:
            partial_voids[box] += partial
            void_sum[box] += np.where(partial, fraction, 0.0)
            if index in overlapping:
                overlapping_voids[box] += fraction > 0.0
        # Not held while the next shell's fractions are computed.
        del fraction, full, partial

    # Where at most one overlapping body and no overlapping void reaches into a cell, the
    # material count there is 0 or 1 and its integral, the stacked fraction, is exact.
    fractions = np.clip(stacked, 0.0, 1.0)
    count_sum = float(stacked.sum())
    del stacked
    rule = (overlapping_bodies > 1) | (overlapping_voids > 0)
    del overlapping_bodies, overlapping_voids
    c0 = full_count[rule].astype(np.int64)
    nb = partial_bodies[rule].astype(np.int64)
    nv = partial_voids[rule].astype(np.int64)
    sb, mb, sv = body_sum[rule], body_max[rule], void_sum[rule]
    del full_count, partial_bodies, partial_voids, body_sum, body_max, void_sum
    inside_at = (c0 > 0).astype(np.float64)  # outside every partial shell
    lower = inside_at.copy()
    upper = inside_at.copy()
    one_body = (nb == 1) & (nv == 0)
    exact = np.where(c0 + 1 > 0, sb, 0.0) + (1.0 - sb) * inside_at
    lower[one_body] = upper[one_body] = exact[one_body]
    one_void = (nb == 0) & (nv == 1)
    exact = np.where(c0 - 1 > 0, sv, 0.0) + (1.0 - sv) * inside_at
    lower[one_void] = upper[one_void] = exact[one_void]
    several = nb + nv > 1
    # The count lies between c0 - nv and c0 + nb in the cell.
    lower[several & (c0 - nv >= 1)] = 1.0
    upper[several & (c0 - nv >= 1)] = 1.0
    lower[several & (c0 + nb <= 0)] = 0.0
    upper[several & (c0 + nb <= 0)] = 0.0
    open_cells = several & (c0 - nv < 1) & (c0 + nb > 0)
    # Outside every partial void the count is at least c0; inside a partial body that
    # leaves no partial void, at least c0 + 1. A positive count needs a partial body
    # unless c0 is positive.
    positive = c0 >= 1
    lower[open_cells & positive] = np.maximum(1.0 - sv, 0.0)[open_cells & positive]
    upper[open_cells & positive] = 1.0
    zero = c0 == 0
    lower[open_cells & zero] = np.maximum(mb - sv, 0.0)[open_cells & zero]
    upper[open_cells & ~positive] = np.minimum(sb, 1.0)[open_cells & ~positive]
    lower[open_cells & (c0 < 0)] = 0.0
    fractions[rule] = lower
    rule_cells = np.flatnonzero(rule)
    undetermined = rule_cells[open_cells & (upper > lower)]
    return CutCellFractions(
        fractions=fractions,
        undetermined_cells=undetermined.astype(np.int64),
        undetermined_upper=upper[open_cells & (upper > lower)],
        cell_volume_m3=cell_volume_m3,
        overlap_cells=count_sum - float(fractions.sum()),
        count_out_of_range=out_of_range,
    )


def _shell_fractions(
    corners: NDArray[np.float64],
    weights: NDArray[np.float64],
    shape: tuple[int, int, int],
    band: Band,
) -> NDArray[np.float64]:
    """The integral of the weighted crossing count over every cell, unclipped.

    ``corners`` are the triangle corners in voxel units of a grid of ``shape`` cells. The
    cells that no piece of a triangle cuts (by more than the coordinate ``band``, in voxels
    per axis) get the nearest integer of their value.
    """
    nx, ny, nz = shape
    # frac(k) = cumsum(slope)(k) + constant(k) (see _add_pieces).
    slope = np.zeros(shape, dtype=np.float64)
    constant = np.zeros(shape, dtype=np.float64)
    # Cut cells, as differences along z: +1 at the first cut cell of a piece, -1 after it.
    cut = np.zeros((nx, ny, nz + 1), dtype=np.int32)
    if nx == 0 or ny == 0 or nz == 0 or len(corners) == 0:
        return slope
    for tri, ci, cj in _column_pairs(corners, nx, ny):
        _add_pieces(corners[tri], weights[tri], ci, cj, band, (slope, constant, cut))
    np.cumsum(slope, axis=2, out=slope)
    slope += constant
    del constant
    np.cumsum(cut, axis=2, out=cut)
    uncut = cut[:, :, :nz] == 0
    np.rint(slope, out=slope, where=uncut)
    return slope


def _column_pairs(
    corners: NDArray[np.float64], nx: int, ny: int
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]]:
    """The (triangle, column) pairs to clip, in chunks of at most ``_PAIR_CHUNK`` pairs.

    Yields the triangle indices and the column indices ``(ci, cj)`` of the pairs. Each
    triangle is paired with the columns of the grid that its ``(x, y)`` projection touches:
    per x strip ``[i, i + 1]`` of its bounding box, the columns from the floor of the
    lowest to the ceiling of the highest y of the projection within the strip
    (:func:`_strip_y_range`). Every other column of its bounding box gives an empty piece.
    A triangle whose bounding box spans at most ``_NARROW_ROWS`` rows is paired with all
    of its columns.
    Up to rounding: where the projection reaches a grid line ``y = j`` within rounding, the
    column beyond it may be left out, and its piece there has an area of the order of the
    rounding.
    """
    x, y = corners[:, :, 0], corners[:, :, 1]
    i0 = np.clip(np.floor(x.min(axis=1)), 0, nx).astype(np.int64)
    i1 = np.clip(np.ceil(x.max(axis=1)), 0, nx).astype(np.int64)
    j0 = np.clip(np.floor(y.min(axis=1)), 0, ny).astype(np.int64)
    j1 = np.clip(np.ceil(y.max(axis=1)), 0, ny).astype(np.int64)
    strips = np.where(j1 > j0, np.maximum(i1 - i0, 0), 0)
    candidates = np.flatnonzero(strips)
    # Neighboring triangles first, so each chunk touches a compact range of the arrays.
    candidates = candidates[np.argsort(i0[candidates] * ny + j0[candidates], kind="stable")]
    for owner, strip in _ranges(strips[candidates], _PAIR_CHUNK):
        tri = candidates[owner]
        ci = i0[tri] + strip
        first, end = j0[tri], j1[tri]
        wide = np.flatnonzero(end - first > _NARROW_ROWS)
        if wide.size:
            low, high = _strip_y_range(corners[tri[wide]], ci[wide])
            row0, row1 = first[wide], end[wide]
            first[wide] = np.clip(np.floor(low), row0, row1).astype(np.int64)
            end[wide] = np.clip(np.ceil(high), row0, row1).astype(np.int64)
        for pair_strip, column in _ranges(np.maximum(end - first, 0), _PAIR_CHUNK):
            yield tri[pair_strip], ci[pair_strip], first[pair_strip] + column


def _strip_y_range(
    triangles: NDArray[np.float64], strip: NDArray[np.int64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The lowest and highest y of each triangle's projection within ``strip <= x <= strip + 1``.

    They are reached at a corner within the strip or where an edge crosses a side of the
    strip. The crossing is interpolated as in :func:`_clip` and kept within the y range of
    its edge. A strip that the projection does not reach gives ``(inf, -inf)``.
    """
    x, y = triangles[:, :, 0], triangles[:, :, 1]
    left = strip.astype(np.float64)[:, None]
    right = left + 1.0
    inside = (x >= left) & (x <= right)
    low = np.where(inside, y, np.inf).min(axis=1)
    high = np.where(inside, y, -np.inf).max(axis=1)
    x_next = np.roll(x, -1, axis=1)
    y_next = np.roll(y, -1, axis=1)
    x_lo, x_hi = np.minimum(x, x_next), np.maximum(x, x_next)
    y_lo, y_hi = np.minimum(y, y_next), np.maximum(y, y_next)
    slanted = x != x_next  # an edge along x = const has both ends in the strip or neither
    run = np.where(slanted, x_next - x, 1.0)
    for side in (left, right):
        crosses = slanted & (x_lo <= side) & (side <= x_hi)
        at = np.clip(y + (side - x) / run * (y_next - y), y_lo, y_hi)
        low = np.minimum(low, np.where(crosses, at, np.inf).min(axis=1))
        high = np.maximum(high, np.where(crosses, at, -np.inf).max(axis=1))
    return low, high


def _ranges(
    counts: NDArray[np.int64], chunk: int
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """The items of consecutive ranges ``0 .. counts[q] - 1``, in chunks of at most ``chunk``.

    Yields the range ``q`` of each item and its position in the range; empty ranges give
    no items.
    """
    starts = np.cumsum(counts) - counts
    total = int(counts.sum())
    for low in range(0, total, chunk):
        high = min(low + chunk, total)
        a = int(np.searchsorted(starts, low, side="right")) - 1
        b = int(np.searchsorted(starts, high, side="left"))
        first = starts[a:b]
        length = np.minimum(first + counts[a:b], high) - np.maximum(first, low)
        length = np.maximum(length, 0)
        owner = np.repeat(np.arange(a, b, dtype=np.int64), length)
        local = np.arange(int(length.sum()), dtype=np.int64)
        begin = np.maximum(first, low) - first
        local += np.repeat(begin - (np.cumsum(length) - length), length)
        yield owner, local


def _add_pieces(
    triangles: NDArray[np.float64],
    weights: NDArray[np.float64],
    ci: NDArray[np.int64],
    cj: NDArray[np.int64],
    band: Band,
    targets: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.int32]],
) -> None:
    """Clip each triangle to its column ``(ci, cj)`` and add the piece to the targets.

    For a piece below the face ``k`` (all its corners at ``z <= k``), its share of ``F(k)``
    is ``w * M(k)`` with ``M(k)`` the integral of ``z - k`` over its signed projection, and
    ``F(k + 1) - F(k)`` gets ``-w * A`` (``A`` its signed projected area) for every cell
    ``k`` from ``ceil(z_max)`` on: ``slope`` holds ``-w * A`` at that cell and
    ``constant`` holds ``w * M(ceil(z_max))`` in the cell below it. At each face the piece
    straddles, the part below the face gives ``F(k)`` directly: ``+F(k)`` in cell ``k - 1``
    and ``-F(k)`` in cell ``k``.

    A piece cuts the cells it reaches into by more than ``band`` (see the module docstring);
    its contributions to the values count in full either way.
    """
    slope, constant, cut = targets
    _, ny, nz = slope.shape
    # Column-local coordinates in x and y: the column is [0, 1] x [0, 1].
    pieces = triangles.copy()
    pieces[:, :, 0] -= ci[:, None]
    pieces[:, :, 1] -= cj[:, None]
    n = np.full(len(triangles), 3, dtype=np.int64)
    for axis, bound, below in ((0, 0.0, False), (0, 1.0, True), (1, 0.0, False), (1, 1.0, True)):
        pieces, n = _clip(pieces, n, axis, np.full(len(n), bound), below=below)
    valid = np.arange(pieces.shape[1])[None, :] < n[:, None]
    # A piece that lies in one side plane of the column does not reach into its cells.
    inner = n > 0
    for axis, bound in ((0, 0.0), (0, 1.0), (1, 0.0), (1, 1.0)):
        inner &= ~np.all((pieces[:, :, axis] == bound) | ~valid, axis=1)
    if not inner.any():
        return
    pieces, n, valid = pieces[inner], n[inner], valid[inner]
    w, ci, cj = weights[inner], ci[inner], cj[inner]
    z = pieces[:, :, 2]
    z_min = np.where(valid, z, np.inf).min(axis=1)
    z_max = np.where(valid, z, -np.inf).max(axis=1)
    column = ci * ny + cj

    # Cut cells: k + band < z_max and k + 1 - band > z_min, unless the piece lies within the
    # band of a side plane of the column.
    in_side_band = np.zeros(len(n), dtype=bool)
    for axis, bound in ((0, 0.0), (0, 1.0), (1, 0.0), (1, 1.0)):
        near = np.abs(pieces[:, :, axis] - bound) <= band[axis]
        in_side_band |= np.all(near | ~valid, axis=1)
    first_cut = np.clip(np.floor(z_min + band[2]), 0, nz).astype(np.int64)
    end_cut = np.clip(np.ceil(z_max - band[2]), 0, nz).astype(np.int64)
    flat_cut = cut.reshape(-1)
    has_cut = (end_cut > first_cut) & ~in_side_band
    cut_column = column[has_cut] * (nz + 1)
    ones = np.ones(int(has_cut.sum()), dtype=np.int32)
    _scatter_add(
        flat_cut,
        np.concatenate([cut_column + first_cut[has_cut], cut_column + end_cut[has_cut]]),
        np.concatenate([ones, -ones]),
    )

    # Whole piece below the faces from ceil(z_max) on.
    full_face = np.ceil(z_max)
    area, moment = _area_and_moment(pieces, n, full_face)
    face = np.clip(full_face, 0, nz).astype(np.int64)
    below_grid = face < nz
    flat_slope = slope.reshape(-1)
    _scatter_add(
        flat_slope, column[below_grid] * nz + face[below_grid], -w[below_grid] * area[below_grid]
    )
    flat_constant = constant.reshape(-1)
    in_grid = (full_face >= 1) & (full_face <= nz)
    _scatter_add(
        flat_constant,
        column[in_grid] * nz + full_face[in_grid].astype(np.int64) - 1,
        w[in_grid] * moment[in_grid],
    )

    # Faces the piece straddles: z_min < k < z_max, 0 <= k <= nz.
    first_face = np.clip(np.floor(z_min) + 1, 0, nz + 1).astype(np.int64)
    last_face = np.clip(np.ceil(z_max) - 1, -1, nz).astype(np.int64)
    straddled = np.maximum(last_face - first_face + 1, 0)
    owners = np.flatnonzero(straddled)
    if owners.size == 0:
        return
    for owner_index, local in _ranges(straddled[owners], _PAIR_CHUNK):
        owner = owners[owner_index]
        k = first_face[owner] + local
        part, part_n = _clip(pieces[owner], n[owner], 2, k.astype(np.float64), below=True)
        _, value = _area_and_moment(part, part_n, k.astype(np.float64))
        value *= w[owner]
        cell = column[owner] * nz + k
        above = k < nz
        lower = k >= 1
        _scatter_add(
            flat_constant,
            np.concatenate([cell[above], cell[lower] - 1]),
            np.concatenate([-value[above], value[lower]]),
        )


def _scatter_add(
    target: NDArray[np.float64] | NDArray[np.int32],
    index: NDArray[np.int64],
    values: NDArray[np.float64] | NDArray[np.int32],
) -> None:
    """``target[index] += values`` with repeated indices, in memory of the size of ``index``.

    The values of each index are summed (a stable sort, then ``np.add.reduceat``) and
    added to the target once, without temporaries of the size of the range of the indices,
    as binning them with ``np.bincount`` over that range would need: the indices of one box
    face span the whole grid (issue #1578). The float sums equal those of ``np.bincount``
    or ``np.add.at`` up to rounding only, because ``np.add.reduceat`` may group the
    additions differently; integer values are summed as integers, exactly.
    """
    if index.size == 0:
        return
    order = np.argsort(index, kind="stable")
    sorted_index = index[order]
    first = np.flatnonzero(np.concatenate(([True], sorted_index[1:] != sorted_index[:-1])))
    target[sorted_index[first]] += np.add.reduceat(values[order], first)


def _clip(
    polygons: NDArray[np.float64],
    n: NDArray[np.int64],
    axis: int,
    bound: NDArray[np.float64],
    *,
    below: bool,
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Clip convex 3D polygons to ``coordinate <= bound`` (``below``) or ``>= bound``.

    ``polygons`` has shape ``(p, m, 3)`` with ``n[q]`` valid corners in polygon ``q``. A new
    corner is interpolated along the edge it cuts, its clipped coordinate set to the bound
    exactly and every other coordinate kept within the range of the edge's two ends, so a
    piece never reaches beyond the triangle it came from. Returns the clipped polygons,
    shape ``(p, m', 3)`` with ``m'`` the largest corner count (``m + 1`` for convex
    polygons), and their corner counts (0 when nothing is left).
    """
    count, size, _ = polygons.shape
    k = np.arange(size)[None, :]
    valid = k < n[:, None]
    following = np.where(k + 1 < n[:, None], k + 1, 0)
    nxt = np.take_along_axis(polygons, following[:, :, None], axis=1)
    sign = 1.0 if below else -1.0
    s_current = sign * (polygons[:, :, axis] - bound[:, None])
    s_next = sign * (nxt[:, :, axis] - bound[:, None])
    current_in = s_current <= 0.0
    keep = valid & current_in
    crossing = valid & (current_in != (s_next <= 0.0))
    # Every corner k emits itself if it is kept, then the crossing on its edge to k + 1.
    emitted = np.empty((count, 2 * size, 3), dtype=np.float64)
    emitted[:, 0::2] = polygons
    c, d = polygons[crossing], nxt[crossing]
    s_c = s_current[crossing]
    t = s_c / (s_c - s_next[crossing])  # in (0, 1]: the ends lie on opposite sides
    point = c + t[:, None] * (d - c)
    np.clip(point, np.minimum(c, d), np.maximum(c, d), out=point)
    point[:, axis] = np.broadcast_to(bound[:, None], crossing.shape)[crossing]
    crossings = np.zeros((count, size, 3), dtype=np.float64)
    crossings[crossing] = point
    emitted[:, 1::2] = crossings
    emit = np.empty((count, 2 * size), dtype=bool)
    emit[:, 0::2] = keep
    emit[:, 1::2] = crossing
    out_n = emit.sum(axis=1).astype(np.int64)
    width = int(out_n.max()) if count else 0
    out = np.zeros((count, width, 3), dtype=np.float64)
    row, _ = np.nonzero(emit)
    position = np.cumsum(emit, axis=1)[emit] - 1
    out[row, position] = emitted[emit]
    return out, out_n


def _area_and_moment(
    polygons: NDArray[np.float64], n: NDArray[np.int64], reference: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Signed projected area of planar polygons and the integral of ``z - reference``.

    Both come from the fan of triangles over the corners: the signed area of each fan
    triangle in ``(x, y)`` (counterclockwise positive) and, as z is linear over a planar
    polygon, the mean z of its three corners. No division, so a polygon seen edge-on from
    above (a vertical or near-vertical facet) gives its tiny area and moment without blowing
    up.
    """
    count, size, _ = polygons.shape
    rows = np.arange(count)
    x0 = polygons[:, 0, 0]
    y0 = polygons[:, 0, 1]
    z0 = polygons[:, 0, 2] - reference
    area = np.zeros(count, dtype=np.float64)
    moment = np.zeros(count, dtype=np.float64)
    for k in range(1, size - 1):
        valid = k + 1 < n
        if not valid.any():
            break
        b = polygons[rows, k]
        c = polygons[rows, k + 1]
        twice = (b[:, 0] - x0) * (c[:, 1] - y0) - (c[:, 0] - x0) * (b[:, 1] - y0)
        twice = np.where(valid, twice, 0.0)
        area += 0.5 * twice
        moment += twice * (z0 + (b[:, 2] - reference) + (c[:, 2] - reference)) / 6.0
    return area, moment
