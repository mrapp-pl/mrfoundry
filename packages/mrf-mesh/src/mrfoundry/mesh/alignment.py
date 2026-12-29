"""Placement of a voxel grid relative to the casting model (grid alignment).

Where the grid lies relative to the solid changes the results: the distance field
maximum of a T0 solid is within half a voxel of the inscribed radius only when flat faces
lie on voxel faces and the center of the inscribed sphere lies on a voxel center (ADR 0005,
test 1, as amended by ADR 0007). This module turns a requested :class:`Alignment` into a
:class:`GridLayout`: origin, spacing and an integer number of cells per axis.

Alignment options:

* ``Alignment.none()``: plain bounding box. The grid starts with a voxel face at the
  minimum corner of the bounding box, uses the requested spacing exactly and covers the
  maximum corner with a whole number of cells, so the maximum face of the bounding box
  generally lies inside a voxel.
* ``Alignment.with_bounding_box()``: both faces of the bounding box lie on voxel faces on every
  axis. The spacing on each axis is reduced to the extent divided by a whole number of
  cells; it is never increased by more than the coordinate band (see below), which an
  extent that exceeds a whole number of cells only by rounding may need.
* Reference planes (:class:`ReferencePlane`): a named plane ``axis = coordinate_m`` lies on
  voxel faces or through voxel centers, e.g. a parting plane or a symmetry plane. At most
  one plane per axis. Planes can be combined with the bounding-box alignment; the number of
  cells on that axis is then the smallest one (from the requested spacing up to half of
  it) that satisfies both, and an impossible combination is an error. The automatic spacing
  (:mod:`mrfoundry.mesh.generate`) takes another spacing instead, a finer
  one where the cell limit allows it.

Every grid gets ``padding_voxels`` empty voxel layers on each side, outside the bounding
box, so the solid never touches the grid border.

**Coordinate band.** The same model may arrive with float64 coordinates (a STEP import, a
T0 solid) or rounded to float32 (an STL file), which moves every coordinate by up to half a
float32 unit in the last place (ulp). The layout therefore treats a bounding-box face or a
reference plane that lies within the *coordinate band* of a voxel face or center as lying
on it: the band is :data:`COORDINATE_BAND_ULPS` float32 ulps of the largest absolute
coordinate of the bounding box (see :func:`coordinate_band_voxels`), far above that
rounding and far below anything the grid resolves. So both versions of the model get the
same number of cells and, up to rounding, the same origin and spacing. The voxel fill uses
the same band (see :mod:`mrfoundry.mesh.voxelization`). The same holds for a spacing that
carries rounding noise of its own, such as one derived from a single-precision distance
field: an extent of 15.0000002 voxels gets 15 cells, not 16.
"""

from __future__ import annotations

import math
import numbers
import operator
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = [
    "AXES",
    "COORDINATE_BAND_ULPS",
    "MAX_COORDINATE_BAND_VOXELS",
    "Alignment",
    "GridLayout",
    "PlanePlacement",
    "ReferencePlane",
    "coordinate_band_voxels",
    "layout_voxel_grid",
    "max_abs_coordinate_m",
]

Axis = Literal["x", "y", "z"]
AXES: tuple[Axis, Axis, Axis] = ("x", "y", "z")
"""Axis names in array order."""

# Relative tolerance (in voxels) for counting cells along an axis, so that an extent of
# exactly N voxels does not become N + 1 through floating-point rounding. A numerical
# tolerance, not a physical constant.
COUNT_RTOL = 1e-9
# Tolerance (in voxels) for accepting that a plane lies on a voxel face or center.
ALIGN_TOL = 1e-9

FLOAT32_EPS = float(np.finfo(np.float32).eps)
"""Spacing of float32 numbers at 1.0 (2**-23): a coordinate ``c`` stored as float32 is
rounded by at most ``FLOAT32_EPS / 2 * |c|``. A property of IEEE 754 binary32."""

COORDINATE_BAND_ULPS = 32.0
"""Width of the coordinate band, in float32 ulps (:data:`FLOAT32_EPS`) of the largest
absolute coordinate of the model. A numerical tolerance, not a physical constant.
Rounding the vertices to float32 moves a coordinate by at most 0.5 of these units, and the
layout derived from the rounded bounding box moves a voxel center by at most 1 more (each
bounding-box face moves by at most 0.5). Measured on the stepped block of issue #48 and
the T0 solids (voxels of 2 to 5 mm), the largest change of a vertex position relative to
the voxel centers was 0.42 units. 32 units leaves a wide margin and is still about 4e-6
of the largest coordinate, far below any voxel the cell limit allows."""

MAX_COORDINATE_BAND_VOXELS = 0.01
"""Largest coordinate band, in voxels, that the layout and the fill use. A numerical
tolerance, not a physical constant: a wider band would shift the sampled voxel centers
enough to bias the voxel volume. A model whose band is wider (coordinates more than about
2600 voxels from the origin) gets a warning that float32 rounding of its coordinates may
change the mask (rule 11)."""


def _real_as_float(value: object, name: str) -> float:
    """``value`` as a ``float``; a TypeError unless it is a real number other than a bool.

    ``math.isfinite``, comparisons and NumPy read ``True`` as 1, NumPy parses ``"0.01"`` as
    a number, and a NumPy scalar kept as given does not serialize to JSON (issue #1667).
    Any ``numbers.Real`` except ``bool`` and ``numpy.bool_`` is accepted, as by the argument
    checks of the analyses, and converted exactly as ``float(value)``. A real number beyond
    the float range (``10**400``) becomes an infinity of its sign, so that the caller's
    check of a finite range refuses it with its ``ValueError``.
    """
    if isinstance(value, bool | np.bool_) or not isinstance(value, numbers.Real):
        raise TypeError(f"{name} must be a real number, got {value!r}")
    try:
        return float(value)
    except OverflowError:
        return -math.inf if value < 0 else math.inf


def _real_triple(values: ArrayLike, name: str) -> tuple[float, float, float]:
    """One value or three as three floats, each checked by :func:`_real_as_float`.

    Each value is checked before it is converted: a float64 array would read ``True`` as 1
    and parse ``"0.01"``. A value given as a 0-d array (``(np.array(0.01),) * 3``) is
    checked as the NumPy scalar it holds. The range is left to the caller.
    """
    items = np.broadcast_to(np.asarray(values, dtype=object), (3,))
    x, y, z = (
        _real_as_float(item[()] if isinstance(item, np.ndarray) and item.ndim == 0 else item, name)
        for item in items
    )
    return x, y, z


def _integer(value: object, name: str) -> int:
    """``value`` as an ``int``; a TypeError unless it is an integer other than a bool.

    Any type that ``operator.index`` accepts (``int`` and the NumPy integers) is accepted,
    except ``bool`` and ``numpy.bool_``; a float such as ``2.0``, ``1e8`` or NaN is not an
    integer (issue #1667). The range is left to the caller.
    """
    message = f"{name} must be an integer, got {value!r}"
    if isinstance(value, bool | np.bool_):
        raise TypeError(message)
    try:
        return operator.index(value)  # type: ignore[arg-type]
    except TypeError:
        raise TypeError(message) from None


def max_abs_coordinate_m(points_m: ArrayLike) -> float:
    """Largest absolute coordinate of a set of points (or a bounding box), in meters."""
    return float(np.max(np.abs(np.asarray(points_m, dtype=np.float64))))


def coordinate_band_voxels(
    max_abs_coordinate: float, spacing_m: ArrayLike, *, capped: bool = True
) -> NDArray[np.float64]:
    """Width of the coordinate band on each axis, in voxels.

    The band is :data:`COORDINATE_BAND_ULPS` float32 ulps of the largest absolute
    coordinate. Coordinates closer than this to a voxel face or center plane count as lying
    on it, so that float64 and float32 versions of the same model give the same grid.

    Args:
        max_abs_coordinate: Largest absolute coordinate of the model, in meters.
        spacing_m: Voxel spacing, one value or one per axis.
        capped: Limit the band to :data:`MAX_COORDINATE_BAND_VOXELS` (as the layout and
            the fill do); ``False`` gives the full band for the warning check.
    """
    spacing = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    band_m = COORDINATE_BAND_ULPS * FLOAT32_EPS * abs(float(max_abs_coordinate))
    # An absurdly fine spacing (1e-310 m) overflows the quotient: an infinite band is
    # capped like any wide one, or reported as too wide, so the overflow is expected.
    with np.errstate(over="ignore"):
        band = band_m / spacing
    return np.minimum(band, MAX_COORDINATE_BAND_VOXELS) if capped else band


# When a reference plane and the bounding-box alignment are combined on one axis, the
# search for a common cell count stops at this multiple of the starting count (the
# spacing then is half of the requested one).
_MAX_REFINEMENT_FACTOR = 2


class PlanePlacement(StrEnum):
    """Where a reference plane lies on the voxel grid."""

    VOXEL_FACES = "voxel_faces"
    """The plane coincides with a layer of voxel faces."""
    VOXEL_CENTERS = "voxel_centers"
    """The plane passes through a layer of voxel centers."""


@dataclass(frozen=True)
class ReferencePlane:
    """A named plane ``axis = coordinate_m`` that the grid is aligned to.

    Attributes:
        name: Name of the plane, e.g. ``"parting_plane"`` or ``"symmetry_x"``.
        axis: Normal axis of the plane: ``"x"``, ``"y"`` or ``"z"``.
        coordinate_m: Position of the plane along ``axis``; a real number other than a
            bool, kept as ``float``.
        placement: Whether the plane lies on voxel faces or through voxel centers.
    """

    name: str
    axis: Axis
    coordinate_m: float
    placement: PlanePlacement = PlanePlacement.VOXEL_FACES

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("a reference plane needs a name")
        if self.axis not in AXES:
            raise ValueError(f"axis must be one of {AXES}, got {self.axis!r}")
        # A bool, a string or a Decimal is refused, and the coordinate is kept as the float
        # it converts to (issue #1667); one beyond the float range is a ValueError.
        coordinate_m = _real_as_float(self.coordinate_m, "coordinate_m")
        if not math.isfinite(coordinate_m):
            raise ValueError(f"coordinate_m must be finite, got {self.coordinate_m!r}")
        object.__setattr__(self, "coordinate_m", coordinate_m)
        object.__setattr__(self, "placement", PlanePlacement(self.placement))

    @property
    def axis_index(self) -> int:
        """Array axis of the plane normal (0 = x, 1 = y, 2 = z)."""
        return AXES.index(self.axis)

    def to_provenance(self) -> dict[str, object]:
        """JSON-serializable description of the plane."""
        return {
            "name": self.name,
            "axis": self.axis,
            "coordinate_m": self.coordinate_m,
            "placement": self.placement.value,
        }


@dataclass(frozen=True)
class Alignment:
    """Requested placement of the voxel grid.

    Attributes:
        bounding_box: Put both faces of the bounding box on voxel faces on every axis.
        planes: Reference planes to put on voxel faces or centers, at most one per axis.
    """

    bounding_box: bool = False
    planes: tuple[ReferencePlane, ...] = field(default=())

    def __post_init__(self) -> None:
        planes = tuple(self.planes)
        axes = [plane.axis for plane in planes]
        duplicates = sorted({axis for axis in axes if axes.count(axis) > 1})
        if duplicates:
            raise ValueError(f"at most one reference plane per axis; repeated: {duplicates}")
        names = [plane.name for plane in planes]
        if len(set(names)) != len(names):
            raise ValueError(f"reference plane names must be unique, got {names}")
        object.__setattr__(self, "planes", planes)

    @classmethod
    def none(cls) -> Alignment:
        """Plain bounding box: a voxel face at the minimum corner, the spacing as requested."""
        return cls()

    @classmethod
    def with_bounding_box(cls, *planes: ReferencePlane) -> Alignment:
        """Bounding-box faces on voxel faces, optionally combined with reference planes."""
        return cls(bounding_box=True, planes=planes)

    @classmethod
    def reference_planes(cls, *planes: ReferencePlane) -> Alignment:
        """Reference planes only; the spacing stays as requested."""
        return cls(bounding_box=False, planes=planes)

    def plane_for_axis(self, axis_index: int) -> ReferencePlane | None:
        """The reference plane normal to the given axis, or ``None``."""
        for plane in self.planes:
            if plane.axis_index == axis_index:
                return plane
        return None

    @property
    def kind(self) -> str:
        """Short label: ``"none"``, ``"bounding_box"``, ``"reference_planes"`` or both."""
        parts = []
        if self.bounding_box:
            parts.append("bounding_box")
        if self.planes:
            parts.append("reference_planes")
        return "+".join(parts) if parts else "none"

    def to_provenance(self) -> dict[str, object]:
        """JSON-serializable description of the alignment."""
        return {
            "kind": self.kind,
            "bounding_box": self.bounding_box,
            "planes": [plane.to_provenance() for plane in self.planes],
        }


@dataclass(frozen=True)
class GridLayout:
    """Geometry of a voxel grid without its content.

    The center of voxel ``(i, j, k)`` is ``origin_m + (np.array([i, j, k]) + 0.5) * spacing_m``.

    Attributes:
        origin_m: Minimum corner of voxel ``(0, 0, 0)``.
        spacing_m: Voxel edge lengths along x, y and z.
        shape: Number of cells along x, y and z, padding included.
        alignment: The alignment this layout satisfies.
        padding_voxels: Empty voxel layers on each side, outside the bounding box.
    """

    origin_m: tuple[float, float, float]
    spacing_m: tuple[float, float, float]
    shape: tuple[int, int, int]
    alignment: Alignment
    padding_voxels: int

    @property
    def cell_count(self) -> int:
        """Total number of cells."""
        return math.prod(self.shape)


def _spacing_vector(spacing_m: ArrayLike) -> tuple[float, float, float]:
    spacing = _real_triple(spacing_m, "spacing_m")
    if not all(math.isfinite(s) and s > 0.0 for s in spacing):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    return spacing


def _in_voxels(length_m: float, spacing_m: float, what: str) -> float:
    """``length_m / spacing_m``; a ValueError when the quotient overflows to infinity.

    A finite spacing far below the length (e.g. 1e-310 m for a 0.05 m box) would otherwise
    fail later with an unrelated message (a NaN or infinity converted to an integer).
    """
    voxels = length_m / spacing_m
    if not math.isfinite(voxels):
        raise ValueError(
            f"the {what} of {length_m!r} m is too many voxels of {spacing_m!r} m to count; "
            "use a coarser spacing"
        )
    return voxels


def _cells_to_cover(extent_m: float, spacing_m: float, band_voxels: float) -> int:
    """Whole cells that cover the extent; an overshoot within the band does not count."""
    cells = _in_voxels(extent_m, spacing_m, "bounding-box extent")
    return max(math.ceil(cells - max(cells * COUNT_RTOL, band_voxels)), 1)


def _is_whole(value: float, band_voxels: float) -> bool:
    tolerance = max(ALIGN_TOL * max(1.0, abs(value)), band_voxels)
    return abs(value - round(value)) <= tolerance


def _plane_offset(plane: ReferencePlane) -> float:
    """Offset of the plane from the nearest voxel face, in voxels."""
    return 0.5 if plane.placement is PlanePlacement.VOXEL_CENTERS else 0.0


def _layout_axis(
    lo: float,
    hi: float,
    spacing: float,
    alignment: Alignment,
    plane: ReferencePlane | None,
    band_voxels: float,
) -> tuple[float, float, int]:
    """Start (first face inside the padding), spacing and inner cell count of one axis."""
    extent = hi - lo
    if plane is None:
        cells = _cells_to_cover(extent, spacing, band_voxels)
        if alignment.bounding_box:
            return lo, extent / cells, cells
        return lo, spacing, cells

    offset = _plane_offset(plane)
    if alignment.bounding_box:
        first = _cells_to_cover(extent, spacing, band_voxels)
        for cells in range(first, _MAX_REFINEMENT_FACTOR * first + 2):
            step = extent / cells
            position = _in_voxels(plane.coordinate_m - lo, step, "reference plane distance")
            if _is_whole(position - offset, band_voxels):
                return lo, step, cells
        raise ValueError(
            f"reference plane {plane.name!r} at {plane.axis} = {plane.coordinate_m} m cannot "
            f"lie on voxel {plane.placement.value.removeprefix('voxel_')} together with the "
            f"bounding-box faces for spacings from {spacing} m down to half of it; "
            "drop one of the two alignments"
        )

    # Grid faces lie at phase + k * spacing.
    phase = plane.coordinate_m - offset * spacing
    steps = math.floor(
        _in_voxels(lo - phase, spacing, "reference plane distance") + max(COUNT_RTOL, band_voxels)
    )
    start = phase + steps * spacing
    cells = _cells_to_cover(hi - start, spacing, band_voxels)
    return start, spacing, cells


_COUNT_BLOCK: Final = 4096
"""Cell counts that :func:`_aligned_spacing` tries at once; only the speed depends on it."""


def _fewest_cells(extents: Sequence[float], spacing_m: float) -> int:
    """A lower bound of the cells of any grid of ``spacing_m``. A Python integer: a spacing of
    1e-300 m gives more cells than a float can hold."""
    per_axis = (min(extent / spacing_m, sys.float_info.max) for extent in extents)
    return math.prod(max(math.floor(cells) - 1, 1) for cells in per_axis)


def _aligned_spacing(
    bounds: NDArray[np.float64], spacing_m: float, alignment: Alignment, max_cells: int
) -> float | None:
    """An isotropic spacing, ``spacing_m`` or finer, at which the planes can be laid out.

    A plane combined with the bounding-box alignment needs a cell count that puts it on the
    grid, and :func:`layout_voxel_grid` looks for one from the ``n`` cells of the spacing up
    to ``2 n + 1``. Where there is none, the spacing becomes the extent over the smallest
    larger ``n`` that has one (:func:`_fewest_cells_that_fit`). A finer spacing for one plane
    can put another one out of reach (through voxel centers only odd multiples of a count
    do), so the planes are searched until none changes the spacing.

    Returns:
        The spacing, or ``None`` when the grid would have more than ``max_cells`` cells, at
        ``spacing_m`` already or before the planes fit.
    """
    if not (alignment.bounding_box and alignment.planes):
        return spacing_m
    extents = [float(e) for e in bounds[1] - bounds[0]]
    # Searching for a plane among the counts of a far too fine spacing could take forever.
    if _fewest_cells(extents, spacing_m) > max_cells:
        return None
    # The band in meters: the one in voxels of 1 m.
    band_m = float(coordinate_band_voxels(max_abs_coordinate_m(bounds), 1.0, capped=False)[0])
    settled = False
    while not settled:
        settled = True
        for plane in alignment.planes:
            extent = extents[plane.axis_index]
            distance = plane.coordinate_m - float(bounds[0, plane.axis_index])
            band = min(band_m / spacing_m, MAX_COORDINATE_BAND_VOXELS)
            first = _cells_to_cover(extent, spacing_m, band)
            last = _MAX_REFINEMENT_FACTOR * first + 1
            if _counts_that_fit(plane, distance, extent, np.arange(first, last + 1), band).any():
                continue
            settled = False
            fewest = math.inf
            start = first
            while start <= _MAX_REFINEMENT_FACTOR * fewest + 1:  # one block after the other
                counts = np.arange(start, start + _COUNT_BLOCK)
                fewest = min(
                    fewest, _fewest_cells_that_fit(plane, distance, extent, counts, band_m, first)
                )
                start += _COUNT_BLOCK
                # No later count is reached from fewer cells than this.
                reached = min(fewest, math.ceil((start - 1) / _MAX_REFINEMENT_FACTOR))
                if _fewest_cells(extents, extent / reached) > max_cells:
                    return None
            spacing_m = extent / fewest
    return spacing_m


def _fewest_cells_that_fit(
    plane: ReferencePlane,
    distance_m: float,
    extent_m: float,
    counts: NDArray[np.int64],
    band_m: float,
    at_least: int,
) -> float:
    """The smallest cell number of a spacing, ``at_least`` or more, from which the layout reaches
    one of these counts with the plane on the grid; infinite if there is none.

    A count ``m`` is reached from ``ceil((m - 1) / 2)`` to ``m`` cells. The coordinate band is a
    length, so in voxels it grows with the cells: a plane rounded to a micrometer can miss the
    grid of ``m`` cells for the coarsest of these spacings and meet it for a finer one.
    """
    reached = np.maximum(np.ceil((counts - 1) / _MAX_REFINEMENT_FACTOR), at_least)
    value = distance_m / (extent_m / counts) - _plane_offset(plane)
    in_band = np.ceil(np.abs(value - np.round(value)) * (extent_m / band_m))
    fewest = math.inf
    # One cell more covers the rounding of in_band.
    for cells in (reached, np.maximum(reached, in_band), np.maximum(reached, in_band + 1)):
        bands = np.minimum(band_m / (extent_m / cells), MAX_COORDINATE_BAND_VOXELS)
        fits = _counts_that_fit(plane, distance_m, extent_m, counts, bands) & (cells <= counts)
        if fits.any():
            fewest = min(fewest, float(cells[fits].min()))
    return fewest


def _counts_that_fit(
    plane: ReferencePlane,
    distance_m: float,
    extent_m: float,
    counts: NDArray[np.int64],
    band_voxels: float | NDArray[np.float64],
) -> NDArray[np.bool_]:
    """The cell counts of an axis that put the plane, at this distance from the start, on
    the grid: :func:`_is_whole` for many counts at once, with the arithmetic of
    :func:`_layout_axis`, so that both decide alike at the edge of the band."""
    value = distance_m / (extent_m / counts) - _plane_offset(plane)
    tolerance = np.maximum(ALIGN_TOL * np.maximum(1.0, np.abs(value)), band_voxels)
    return np.asarray(np.abs(value - np.round(value)) <= tolerance)


def layout_voxel_grid(
    bounds_m: ArrayLike,
    spacing_m: ArrayLike,
    alignment: Alignment,
    *,
    padding_voxels: int = 1,
) -> GridLayout:
    """Compute the layout of a voxel grid covering a bounding box.

    Args:
        bounds_m: Bounding box as ``[[x_min, y_min, z_min], [x_max, y_max, z_max]]``.
        spacing_m: Requested voxel edge length, one value or one per axis. The bounding-box
            alignment may reduce it per axis (see the module docstring).
        alignment: Requested grid placement.
        padding_voxels: Empty voxel layers on each side; an integer, at least 1.

    Returns:
        The grid layout.

    Raises:
        TypeError: If a spacing value is not a real number or is a bool, or
            ``padding_voxels`` is not an integer or is a bool.
        ValueError: For an invalid bounding box, spacing or padding, a spacing so much
            finer than the bounding box (or than the distance to a reference plane) that
            the number of voxels overflows a float, or an alignment that cannot be
            satisfied.
    """
    bounds = np.asarray(bounds_m, dtype=np.float64)
    if bounds.shape != (2, 3) or not np.all(np.isfinite(bounds)):
        raise ValueError(f"bounds_m must be a finite 2 x 3 array, got {bounds_m!r}")
    if np.any(bounds[1] <= bounds[0]):
        raise ValueError(f"the bounding box must have a positive extent on every axis: {bounds}")
    padding_voxels = _integer(padding_voxels, "padding_voxels")
    if padding_voxels < 1:
        raise ValueError("padding_voxels must be at least 1 (an empty layer around the solid)")
    spacing = _spacing_vector(spacing_m)
    band = coordinate_band_voxels(max_abs_coordinate_m(bounds), spacing)

    origin: list[float] = []
    steps: list[float] = []
    shape: list[int] = []
    for axis in range(3):
        start, step, cells = _layout_axis(
            float(bounds[0, axis]),
            float(bounds[1, axis]),
            spacing[axis],
            alignment,
            alignment.plane_for_axis(axis),
            float(band[axis]),
        )
        origin.append(start - padding_voxels * step)
        steps.append(step)
        shape.append(cells + 2 * padding_voxels)
    return GridLayout(
        origin_m=(origin[0], origin[1], origin[2]),
        spacing_m=(steps[0], steps[1], steps[2]),
        shape=(shape[0], shape[1], shape[2]),
        alignment=alignment,
        padding_voxels=padding_voxels,
    )
