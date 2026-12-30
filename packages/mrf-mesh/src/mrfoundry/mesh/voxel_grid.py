"""The voxel grid: an immutable computational mesh of cubic-lattice cells."""

from __future__ import annotations

import hashlib
import importlib.metadata
import math
import sys
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import is_normal_positive
from mrfoundry.mesh.alignment import Alignment, GridLayout, _integer, _real_triple

__all__ = [
    "GENERATOR_NAME",
    "GENERATOR_VERSION",
    "GRID_CHECKS_VERSION",
    "VoxelGrid",
    "checked_total_volume_m3",
    "package_version",
]

GENERATOR_NAME = "mrfoundry.mesh.voxel_center_material_count"
"""Name of the voxel fill method recorded in the provenance."""

GENERATOR_VERSION = "28"
"""Version of the voxel fill and layout method. Bump it whenever the same input and
parameters would give a different grid, so that stored provenance stays meaningful."""

GRID_CHECKS_VERSION = "4"
"""Version of the checks behind the warnings of a generated grid. Bump it when a check is added or
finds more while the grid stays the same; a new :data:`GENERATOR_VERSION` does not replace it. The
warnings are stored with an analysis and not found again, so this number tells that one can be
missing there (issue #2678). Another wording needs no new version, nor does a check that finds more
only where the stored warnings already say that it was not made (issue #2660). Grids from before
this number existed have none.

The assistant checks the grids of a grid check again and leaves the notice out there. That check
does not know a given thinnest wall or that the spacing was automatic: a new check of these needs
the notice there, too."""


_NO_ALIGNMENT = Alignment()


def package_version() -> str:
    """Installed version of the ``mrf-mesh`` distribution, or ``"unknown"``."""
    try:
        return importlib.metadata.version("mrf-mesh")
    except importlib.metadata.PackageNotFoundError:  # pragma: no cover - source checkout
        return "unknown"


def _triple(values: ArrayLike, name: str) -> tuple[float, float, float]:
    """One value or three as three finite floats.

    Raises:
        TypeError: If a value is not a real number or is a bool (issue #1667).
        ValueError: If a value is not finite.
    """
    triple = _real_triple(values, name)
    if not all(math.isfinite(v) for v in triple):
        raise ValueError(f"{name} must be finite, got {values!r}")
    return triple


def _checked_spacing(values: ArrayLike) -> tuple[float, float, float]:
    """The voxel edge lengths of a grid layout; a ValueError where they are not valid.

    The spacing must be finite and positive, and the cell volume (the product of the
    edges) must be finite, positive and normal: a spacing such as 1e-120 m, whose volume
    underflows to 0, or 1e120 m, whose volume overflows, would give a silent wrong volume
    (issue #1586). So would a spacing such as 2e-108 m, whose volume is subnormal (below
    ``sys.float_info.min``) and already off by about 24 % from gradual underflow. The
    volume is the left-to-right float product of the edges, as :class:`VoxelGrid` and
    the volume fractions compute it, so a product that overflows or underflows on the
    way is rejected even when the exact volume would fit. This is the one check, with
    one set of messages, for :class:`VoxelGrid` and the cut-cell volume fractions.
    """
    spacing = _triple(values, "spacing_m")
    if any(s <= 0.0 for s in spacing):
        raise ValueError(f"spacing_m must be positive, got {values!r}")
    cell_volume_m3 = math.prod(spacing)
    if not is_normal_positive(cell_volume_m3):
        raise ValueError(
            f"spacing_m must give a finite positive cell volume of at least "
            f"{sys.float_info.min!r} m^3, got {values!r} (cell volume {cell_volume_m3!r} m^3)"
        )
    return spacing


def _checked_volume_m3(
    volume_m3: float, cells: float, cell_volume_m3: float, name: str = "volume_m3"
) -> float:
    """A total volume of ``cells`` cells of ``cell_volume_m3``; a ValueError where not finite.

    :func:`_checked_spacing` keeps the cell volume finite, but the total can still overflow:
    an 8 x 8 x 8 grid of 1e102 m cells holds 512 * 1e306 m^3 (issue #1595). The caller
    computes ``volume_m3`` as before, so a finite total is returned unchanged, bit for bit.
    ``cells`` (an int for :class:`VoxelGrid`, the sum of the fractions for the cut-cell
    volume fractions) and ``name``, the property that is checked, only go into the message.
    This is the one check, with one message, for :attr:`VoxelGrid.volume_m3` and the volumes
    of the cut-cell volume fractions. The cut-cell fractions do not validate their fields,
    so a directly built instance with a non-finite fraction or cell volume also ends here;
    the message names that cause too.
    """
    if not math.isfinite(volume_m3):
        raise ValueError(
            f"{name} must be finite, got {volume_m3!r} m^3 for {float(cells)!r} cells of "
            f"{cell_volume_m3!r} m^3; the grid layout is too large for float64, or an input "
            "is not finite"
        )
    return volume_m3


def checked_total_volume_m3(cells: float, cell_volume_m3: float, name: str = "volume_m3") -> float:
    """The volume ``cells * cell_volume_m3`` of ``cells`` cells; a ValueError where not finite.

    The public form of the total volume check of :attr:`VoxelGrid.volume_m3`, with its
    message, for the volumes that count the voxels of a region or a zone themselves (issue
    #1600): a grid of 1e102 m cells has a finite cell volume, but 512 of them overflow. The
    product is the one those volumes computed before, so a finite total is unchanged, bit
    for bit.

    Both inputs are converted to ``float`` first, so a NumPy number gives the same plain
    float and message, and an int too large for float64 counts as an infinite number of
    cells. For an int count this is the conversion that ``int * float`` makes, so the
    product is the same, bit for bit.

    Args:
        cells: Number of cells, or a sum of cell counts or fractions; not negative.
        cell_volume_m3: Volume of one cell; not negative.
        name: Name of the checked quantity, for the message.

    Raises:
        ValueError: If ``cells`` or ``cell_volume_m3`` is negative or NaN, or the total
            volume is not finite.
    """
    try:
        count = float(cells)
    except OverflowError:
        count = math.inf
    volume_m3 = float(cell_volume_m3)
    if not (count >= 0.0 and volume_m3 >= 0.0):
        raise ValueError(
            f"{name} needs a non-negative number of cells and cell volume, got {count!r} "
            f"cells of {volume_m3!r} m^3"
        )
    return _checked_volume_m3(count * volume_m3, count, volume_m3, name)


@dataclass(frozen=True, eq=False)
class VoxelGrid:
    """An immutable boolean voxel grid in SI units.

    The center of voxel ``(i, j, k)`` is ``origin_m + (np.array([i, j, k]) + 0.5) * spacing_m``.
    Build grids with :func:`mrfoundry.mesh.generate_voxel_grid`; construct one directly
    only for tests or for data that already carries its grid parameters.

    Attributes:
        mask: Read-only array of shape ``(nx, ny, nz)``, ``True`` inside the solid.
        origin_m: Minimum corner of voxel ``(0, 0, 0)``.
        spacing_m: Voxel edge lengths along x, y and z.
        alignment: The placement the grid satisfies.
        padding_voxels: Empty voxel layers on each side of the grid.
        generator: Name of the method that filled the mask.
        generator_version: Version of that method.

    Raises:
        TypeError: If an origin or spacing value is not a real number or is a bool, or
            ``padding_voxels`` is not an integer or is a bool (issue #1667). The grid
            stores them as ``float`` and ``int``.
        ValueError: For a mask that is not 3-D or is empty, an origin that is not finite, a
            spacing that is not valid (see :func:`_checked_spacing`), or a negative
            ``padding_voxels``.
    """

    mask: NDArray[np.bool_]
    origin_m: tuple[float, float, float]
    spacing_m: tuple[float, float, float]
    alignment: Alignment = _NO_ALIGNMENT
    padding_voxels: int = 0
    generator: str = "manual"
    generator_version: str = GENERATOR_VERSION

    def __post_init__(self) -> None:
        mask = np.array(self.mask, dtype=bool, copy=True)
        if mask.ndim != 3:
            raise ValueError(f"mask must be 3-D, got {mask.ndim} dimensions")
        if mask.size == 0:
            raise ValueError("mask must not be empty")
        mask.flags.writeable = False
        spacing = _checked_spacing(self.spacing_m)
        padding_voxels = _integer(self.padding_voxels, "padding_voxels")
        if padding_voxels < 0:
            raise ValueError("padding_voxels must not be negative")
        object.__setattr__(self, "mask", mask)
        object.__setattr__(self, "padding_voxels", padding_voxels)
        object.__setattr__(self, "origin_m", _triple(self.origin_m, "origin_m"))
        object.__setattr__(self, "spacing_m", spacing)

    @classmethod
    def from_layout(
        cls, layout: GridLayout, mask: ArrayLike, *, generator: str = GENERATOR_NAME
    ) -> VoxelGrid:
        """Build a grid from a layout and a mask of the layout's shape."""
        array = np.asarray(mask, dtype=bool)
        if array.shape != layout.shape:
            raise ValueError(f"mask shape {array.shape} does not match layout {layout.shape}")
        return cls(
            mask=array,
            origin_m=layout.origin_m,
            spacing_m=layout.spacing_m,
            alignment=layout.alignment,
            padding_voxels=layout.padding_voxels,
            generator=generator,
        )

    @property
    def shape(self) -> tuple[int, int, int]:
        """Number of cells along x, y and z."""
        nx, ny, nz = self.mask.shape
        return int(nx), int(ny), int(nz)

    @property
    def cell_count(self) -> int:
        """Total number of cells."""
        return math.prod(self.shape)

    @property
    def inside_count(self) -> int:
        """Number of cells inside the solid."""
        return int(np.count_nonzero(self.mask))

    @property
    def voxel_volume_m3(self) -> float:
        """Volume of one voxel."""
        return math.prod(self.spacing_m)

    @property
    def volume_m3(self) -> float:
        """Volume of all voxels inside the solid.

        Raises:
            ValueError: If the volume is not finite (it overflows float64).
        """
        inside = self.inside_count
        voxel_volume_m3 = self.voxel_volume_m3
        return _checked_volume_m3(inside * voxel_volume_m3, inside, voxel_volume_m3)

    @property
    def max_spacing_m(self) -> float:
        """Largest voxel edge (the worst case for resolution checks)."""
        return max(self.spacing_m)

    def centers_m(self, axis: int) -> NDArray[np.float64]:
        """Coordinates of the voxel centers along one axis (0 = x, 1 = y, 2 = z)."""
        n = self.shape[axis]
        start = self.origin_m[axis]
        step = self.spacing_m[axis]
        return np.asarray(start + (np.arange(n) + 0.5) * step, dtype=np.float64)

    @cached_property
    def mask_sha256(self) -> str:
        """SHA-256 of the mask shape and content, for reproducibility checks."""
        digest = hashlib.sha256()
        digest.update(repr(self.shape).encode())
        digest.update(np.packbits(self.mask, axis=None).tobytes())
        return digest.hexdigest()

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable grid parameters for the project provenance.

        Floats are stored with full precision (``repr`` round trip), so the same input and
        parameters give an identical dictionary.
        """
        return {
            "kind": "voxel_grid",
            "generator": {
                "name": self.generator,
                "version": self.generator_version,
                "package": "mrf-mesh",
                "package_version": package_version(),
            },
            "origin_m": list(self.origin_m),
            "spacing_m": list(self.spacing_m),
            "shape": list(self.shape),
            "padding_voxels": self.padding_voxels,
            "alignment": self.alignment.to_provenance(),
            "inside_cells": self.inside_count,
            "mask_sha256": self.mask_sha256,
        }

    def same_layout(self, other: VoxelGrid) -> bool:
        """Whether both grids have the same origin, spacing, shape and alignment."""
        return (
            self.origin_m == other.origin_m
            and self.spacing_m == other.spacing_m
            and self.shape == other.shape
            and self.alignment == other.alignment
            and self.padding_voxels == other.padding_voxels
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, VoxelGrid):
            return NotImplemented
        return (
            self.same_layout(other)
            and self.generator == other.generator
            and self.generator_version == other.generator_version
            and bool(np.array_equal(self.mask, other.mask))
        )

    def __hash__(self) -> int:
        return hash((self.origin_m, self.spacing_m, self.shape, self.mask_sha256))
