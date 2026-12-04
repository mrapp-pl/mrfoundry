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
* ``Alignment.bounding_box()``: both faces of the bounding box lie on voxel faces on every
  axis. The spacing on each axis is reduced (never increased) to the extent divided by a
  whole number of cells.
* Reference planes (:class:`ReferencePlane`): a named plane ``axis = coordinate_m`` lies on
  voxel faces or through voxel centers, e.g. a parting plane or a symmetry plane. At most
  one plane per axis. Planes can be combined with the bounding-box alignment; the number of
  cells on that axis is then the smallest one (from the requested spacing up to half of
  it) that satisfies both, and an impossible combination is an error.

Every grid gets ``padding_voxels`` empty voxel layers on each side, outside the bounding
box, so the solid never touches the grid border.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike

__all__ = [
    "AXES",
    "Alignment",
    "GridLayout",
    "PlanePlacement",
    "ReferencePlane",
    "layout_voxel_grid",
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
        coordinate_m: Position of the plane along ``axis``.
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
        if not math.isfinite(self.coordinate_m):
            raise ValueError(f"coordinate_m must be finite, got {self.coordinate_m!r}")
        object.__setattr__(self, "coordinate_m", float(self.coordinate_m))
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
    spacing = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(spacing)) or np.any(spacing <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    x, y, z = (float(v) for v in spacing)
    return x, y, z


def _cells_to_cover(extent_m: float, spacing_m: float) -> int:
    return max(math.ceil(extent_m / spacing_m * (1.0 - COUNT_RTOL)), 1)


def _is_whole(value: float) -> bool:
    return abs(value - round(value)) <= ALIGN_TOL * max(1.0, abs(value))


def _plane_offset(plane: ReferencePlane) -> float:
    """Offset of the plane from the nearest voxel face, in voxels."""
    return 0.5 if plane.placement is PlanePlacement.VOXEL_CENTERS else 0.0


def _layout_axis(
    lo: float, hi: float, spacing: float, alignment: Alignment, plane: ReferencePlane | None
) -> tuple[float, float, int]:
    """Start (first face inside the padding), spacing and inner cell count of one axis."""
    extent = hi - lo
    if plane is None:
        cells = _cells_to_cover(extent, spacing)
        if alignment.bounding_box:
            return lo, extent / cells, cells
        return lo, spacing, cells

    offset = _plane_offset(plane)
    if alignment.bounding_box:
        first = _cells_to_cover(extent, spacing)
        for cells in range(first, _MAX_REFINEMENT_FACTOR * first + 2):
            step = extent / cells
            if _is_whole((plane.coordinate_m - lo) / step - offset):
                return lo, step, cells
        raise ValueError(
            f"reference plane {plane.name!r} at {plane.axis} = {plane.coordinate_m} m cannot "
            f"lie on voxel {plane.placement.value.removeprefix('voxel_')} together with the "
            f"bounding-box faces for spacings from {spacing} m down to half of it; "
            "drop one of the two alignments"
        )

    # Grid faces lie at phase + k * spacing.
    phase = plane.coordinate_m - offset * spacing
    steps = math.floor((lo - phase) / spacing + COUNT_RTOL)
    start = phase + steps * spacing
    cells = _cells_to_cover(hi - start, spacing)
    return start, spacing, cells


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
        padding_voxels: Empty voxel layers on each side; at least 1.

    Returns:
        The grid layout.

    Raises:
        ValueError: For an invalid bounding box, spacing or padding, or an alignment that
            cannot be satisfied.
    """
    bounds = np.asarray(bounds_m, dtype=np.float64)
    if bounds.shape != (2, 3) or not np.all(np.isfinite(bounds)):
        raise ValueError(f"bounds_m must be a finite 2 x 3 array, got {bounds_m!r}")
    if np.any(bounds[1] <= bounds[0]):
        raise ValueError(f"the bounding box must have a positive extent on every axis: {bounds}")
    if padding_voxels < 1:
        raise ValueError("padding_voxels must be at least 1 (an empty layer around the solid)")
    spacing = _spacing_vector(spacing_m)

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
