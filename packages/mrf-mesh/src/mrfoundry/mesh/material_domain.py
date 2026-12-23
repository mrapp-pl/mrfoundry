"""The domain of the solidification solver: casting and mold as material IDs (ADR 0014).

The voxel grid of :func:`mrfoundry.mesh.generate_voxel_grid` holds the metal only. A
solidification run also needs the mold around it, and it must know which material fills each
cell. :func:`generate_material_domain` builds that domain on the lattice of an existing voxel
grid, so its cells coincide with the cells of the grid and both can be compared cell by cell.
The voxel grid itself and every result computed on it stay as they are.

Terms
-----

* A **material** is an entry of the materials data, named by its ``id`` text (ADR 0010).
* A **material ID** is a number from 0 to 255 in one byte per cell. ID 0 means "not in the
  domain". The IDs belong to one run: the :class:`MaterialTable` of the domain says which
  material and which category each ID stands for.
* A **category** (:class:`MaterialCategory`) is the role of a cell: casting, riser and gating
  are metal; sand, chill and sleeve are the mold.

Two materials of one category (facing and backing sand) get two IDs, and so does one material
in two categories (the metal of the casting and of the riser). One byte limits a run to
:data:`MAX_MATERIAL_ID` IDs, a limit of the format, not a physical one. All metal cells hold
the same alloy.

The box
-------

The domain is the box of all metal cells, enlarged by the sand thickness on each side. The
thickness is a required input without a default. It is rounded up to whole cells, so the mold
is never thinner than asked for. It is counted from the outermost metal *cells*, whose faces
lie within half a voxel of the metal surface along that axis. Every cell of the box that no
body covers holds the filling sand, a closed cavity of the casting included (it can only be
made with a core); a core of another sand is given as a body of its own.

Overlapping bodies
------------------

Each body is voxelized on its own by the rule of :mod:`mrfoundry.mesh.voxelization` (the
voxel center decides; overlapping shells of one body give their union, voids stay empty).
Where bodies overlap, a fixed priority decides (:data:`CATEGORY_PRIORITY`):

1. metal; within the metal, the casting before the riser before the gating. All three hold the
   same alloy, so this order changes only the part a cell is counted with;
2. chill and sleeve;
3. sand bodies (cores, facing sand);
4. the filling sand, everywhere else.

Two bodies of the same priority with different materials (a chill and a sleeve, two sands)
have no such rule. The body given first then keeps the cells, and a warning says how many
cells were in dispute.

Voxel interface and surface
---------------------------

Heat leaves the metal through the voxel faces between metal and mold cells. On an oblique or
curved surface these faces form a staircase whose area is larger than the surface: a flat
surface with the unit normal ``n`` shows its projections on the three grid planes, so the
faces add up to ``|n_x| + |n_y| + |n_z|`` times its area. That factor is 1 for a surface
along the grid, ``sqrt(2)`` at 45 degrees to two axes and at most ``sqrt(3)``; it does not
depend on the voxel size. Averaged over all directions it is 1.5, the value of a sphere.

:class:`MetalInterface` gives both areas and their ratio for each metal region. The surface
area comes from the surface meshes of the metal bodies, split among the regions by
:func:`mrfoundry.mesh.surface_attribution.attribute_surface`: faces where metal bodies touch
or overlap do not count, since no heat enters the mold there. Along the border between two
regions the split is accurate to about one voxel. Nothing here corrects the voxel faces.

Warnings (rule 11)
------------------

* The grid does not resolve a body, or part of its surface lies on sections with fewer than
  :data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels across them: the checks of
  :mod:`mrfoundry.mesh.fill_check`, taken for every body before the overlaps are decided.
* A body has no cell in the domain.
* The domain cuts off part of a chill or a sleeve. Sand is cut without a warning, because the
  sand thickness states where the mold ends.
* Bodies of the same priority with different materials overlap.
* The triangles of a body are not consistently oriented, so the parity rule fills it and the
  surface between touching metal bodies is not recognized.
* The voxel interface of all metal together differs from its surface by more than
  :data:`INTERFACE_AREA_RTOL`, or :data:`CONTACT_AREA_RTOL` where metal bodies touch. The heat
  through the interface of a run is wrong by about the same share. How much of it is
  acceptable is not decided yet (ADR 0014), so every difference that can be told from zero is
  reported.
* The bodies lie so far from the origin that float32 rounding may change their cells.

Memory
------

The domain keeps one byte per cell. Voxelizing a body takes the memory of a voxel grid of its
own bounding box (:mod:`mrfoundry.mesh.generate`, "Memory"), not of the domain, and is released
before the next body, except for one byte per cell of the boxes of the metal bodies. Counts
and faces are taken from about ``_SLAB_CELLS`` cells at a time. So the memory that grows with
the mold is the one byte per cell.

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import (
    AXES,
    COORDINATE_BAND_ULPS,
    FLOAT32_EPS,
    Alignment,
    GridLayout,
    _cells_to_cover,
    _in_voxels,
    _integer,
    _real_as_float,
)
from mrfoundry.mesh.errors import CellLimitError, OpenSurfaceError
from mrfoundry.mesh.fill_check import FillCheck, fill_check_warnings, thin_section_warnings
from mrfoundry.mesh.generate import MAX_CELLS, _coordinate_band_warning, _FillSource
from mrfoundry.mesh.resolution import MIN_VOXELS_ACROSS_WALL
from mrfoundry.mesh.surface_attribution import SurfaceAttribution, attribute_surface
from mrfoundry.mesh.voxel_grid import (
    _NO_ALIGNMENT,
    VoxelGrid,
    _checked_spacing,
    _triple,
    checked_total_volume_m3,
    package_version,
)
from mrfoundry.mesh.voxelization import require_watertight

__all__ = [
    "BODY_CELLS_QUANTITY",
    "BODY_ORIENTATION_QUANTITY",
    "CATEGORY_PRIORITY",
    "CONTACT_AREA_RTOL",
    "CUT_BODY_QUANTITY",
    "DISPUTED_CELLS_QUANTITY",
    "DOMAIN_GENERATOR_NAME",
    "DOMAIN_GENERATOR_VERSION",
    "INTERFACE_AREA_RATIO_QUANTITY",
    "INTERFACE_AREA_RTOL",
    "MAX_MATERIAL_ID",
    "OUTSIDE_DOMAIN_ID",
    "BodyCells",
    "DomainBody",
    "GeneratedMaterialDomain",
    "MaterialCategory",
    "MaterialDomain",
    "MaterialEntry",
    "MaterialTable",
    "MetalInterface",
    "generate_material_domain",
]

DOMAIN_GENERATOR_NAME: Final = "mrfoundry.mesh.material_domain"
"""Name of the method that builds the domain, recorded in the provenance."""

DOMAIN_GENERATOR_VERSION: Final = "1"
"""Version of that method. Bump it whenever the same input would give other material IDs. The
fill of each body has its own version (:data:`mrfoundry.mesh.GENERATOR_VERSION`)."""

OUTSIDE_DOMAIN_ID: Final = 0
"""Material ID of a cell that is not in the domain."""

MAX_MATERIAL_ID: Final = int(np.iinfo(np.uint8).max)
"""Largest material ID (255): what one byte per cell holds. A format limit."""

INTERFACE_AREA_RTOL: Final = COORDINATE_BAND_ULPS * FLOAT32_EPS
"""Relative difference between the voxel interface and the metal surface that counts as
rounding (about 4e-6): the coordinate band of :mod:`mrfoundry.mesh.alignment`, within which a
face counts as lying on a grid plane. A numerical tolerance, not a physical constant."""

CONTACT_AREA_RTOL: Final = 0.01
"""The same difference where metal bodies touch or overlap (1 %). The surface is then known
only to a fraction of a voxel along the edge of the contact, because each sample point of the
attribution counts as a whole. Measured on 400 random pairs of boxes on the lattice (casting
of 8 to 39 cells per edge, riser at least 4 cells wide), whose true ratio is exactly 1: errors
of both signs, at most 0.58 %, or 0.32 voxel edges times the length of the contact edge. A
numerical tolerance backed by that measurement, not a physical constant and not a limit on the
acceptable error of the interface."""

BODY_CELLS_QUANTITY: Final = "domain_body_cells"
"""Quantity of the warning that a body has no cell in the domain."""

CUT_BODY_QUANTITY: Final = "domain_body_cells_outside"
"""Quantity of the warning that the domain cuts off part of a chill or a sleeve."""

DISPUTED_CELLS_QUANTITY: Final = "domain_body_disputed_cells"
"""Quantity of the warning that bodies of the same priority overlap."""

BODY_ORIENTATION_QUANTITY: Final = "domain_body_orientation"
"""Quantity of the warning that the triangles of a body are not consistently oriented."""

INTERFACE_AREA_RATIO_QUANTITY: Final = "voxel_interface_area_ratio"
"""Quantity of the warning that the voxel interface differs from the metal surface."""

# Cells of the domain that are counted or painted at once: it bounds the temporary arrays
# (module docstring, "Memory"). A software parameter.
_SLAB_CELLS: Final = 1 << 20

# The id of a material in the materials data (ADR 0010); a test keeps it equal to the
# pattern of mrfoundry.core.materials.
_MATERIAL_PATTERN: Final = re.compile(r"[a-z][a-z0-9_]*")


class MaterialCategory(StrEnum):
    """Role of a cell in the domain (ADR 0014)."""

    CASTING = "casting"
    """The casting itself."""
    RISER = "riser"
    """A riser; metal, reported apart from the casting."""
    GATING = "gating"
    """Sprue, runner and ingates; metal."""
    SAND = "sand"
    """Molding sand and cores."""
    CHILL = "chill"
    """A chill in the mold."""
    SLEEVE = "sleeve"
    """A riser sleeve."""

    @property
    def is_metal(self) -> bool:
        """Whether cells of this category hold the cast alloy."""
        return self in _METAL


_METAL: Final = frozenset(
    {MaterialCategory.CASTING, MaterialCategory.RISER, MaterialCategory.GATING}
)

CATEGORY_PRIORITY: Final[dict[MaterialCategory, int]] = {
    MaterialCategory.CASTING: 0,
    MaterialCategory.RISER: 1,
    MaterialCategory.GATING: 2,
    MaterialCategory.CHILL: 3,
    MaterialCategory.SLEEVE: 3,
    MaterialCategory.SAND: 4,
}
"""Which body keeps a cell that several bodies cover: the one with the lowest number (module
docstring, "Overlapping bodies"). Metal comes before chill and sleeve, which come before sand
(ADR 0014); chill and sleeve have the same priority."""


def _checked_material(material: object, what: str) -> str:
    if not isinstance(material, str) or _MATERIAL_PATTERN.fullmatch(material) is None:
        raise ValueError(
            f"{what} must be the id of a material (lowercase letters, digits and "
            f"underscores, starting with a letter), got {material!r}"
        )
    return material


@dataclass(frozen=True)
class MaterialEntry:
    """What one material ID stands for.

    Attributes:
        material_id: The number in the cells, 1 to :data:`MAX_MATERIAL_ID`.
        material: The ``id`` text of the material in the materials data (ADR 0010).
        category: The role of the cells.
    """

    material_id: int
    material: str
    category: MaterialCategory

    def __post_init__(self) -> None:
        number = _integer(self.material_id, "material_id")
        if not 1 <= number <= MAX_MATERIAL_ID:
            raise ValueError(
                f"material_id must be from 1 to {MAX_MATERIAL_ID} (0 means outside the "
                f"domain), got {number}"
            )
        object.__setattr__(self, "material_id", number)
        object.__setattr__(self, "category", MaterialCategory(self.category))
        _checked_material(self.material, "material")


@dataclass(frozen=True)
class MaterialTable:
    """The material IDs of one run.

    Attributes:
        entries: One entry per material ID, sorted by the ID.

    Raises:
        ValueError: If an ID is used twice, or the metal entries name more than one alloy.
    """

    entries: tuple[MaterialEntry, ...]

    def __post_init__(self) -> None:
        entries = tuple(sorted(self.entries, key=lambda entry: entry.material_id))
        numbers = [entry.material_id for entry in entries]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"every material ID may be used once, got {numbers}")
        alloys = sorted({entry.material for entry in entries if entry.category.is_metal})
        if len(alloys) > 1:
            raise ValueError(
                f"casting, riser and gating must share one alloy (ADR 0014), got {alloys}"
            )
        object.__setattr__(self, "entries", entries)

    @classmethod
    def of(cls, contents: Iterable[tuple[MaterialCategory, str]]) -> MaterialTable:
        """A table with one ID per distinct pair of category and material.

        The IDs count from 1 in the order of the categories in :class:`MaterialCategory`, then
        of the material ids, so they do not depend on the order of ``contents``.

        Raises:
            ValueError: If there are more than :data:`MAX_MATERIAL_ID` pairs, or an entry or
                the table is not valid.
        """
        order = list(MaterialCategory)
        pairs = sorted(set(contents), key=lambda pair: (order.index(pair[0]), pair[1]))
        if len(pairs) > MAX_MATERIAL_ID:
            raise ValueError(
                f"a domain holds at most {MAX_MATERIAL_ID} material IDs, got {len(pairs)} "
                "different pairs of category and material"
            )
        return cls(
            tuple(
                MaterialEntry(number, material, category)
                for number, (category, material) in enumerate(pairs, start=1)
            )
        )

    def __getitem__(self, material_id: int) -> MaterialEntry:
        """The entry of a material ID; a KeyError when the table does not hold it."""
        for entry in self.entries:
            if entry.material_id == material_id:
                return entry
        raise KeyError(material_id)

    def material_id(self, category: MaterialCategory, material: str) -> int:
        """The lowest ID of a category and material; a KeyError when there is none."""
        for entry in self.entries:
            if entry.category is category and entry.material == material:
                return entry.material_id
        raise KeyError((category, material))

    def ids_of(self, *categories: MaterialCategory) -> tuple[int, ...]:
        """The IDs of the given categories, ascending."""
        return tuple(e.material_id for e in self.entries if e.category in categories)

    @property
    def metal_ids(self) -> tuple[int, ...]:
        """The IDs of the metal cells, ascending."""
        return tuple(e.material_id for e in self.entries if e.category.is_metal)

    @property
    def mold_ids(self) -> tuple[int, ...]:
        """The IDs of the mold cells (sand, chill, sleeve), ascending."""
        return tuple(e.material_id for e in self.entries if not e.category.is_metal)

    @property
    def alloy(self) -> str | None:
        """The material of the metal cells, or ``None`` for a table without metal."""
        return next((e.material for e in self.entries if e.category.is_metal), None)


def _slabs(shape: tuple[int, int, int]) -> Iterator[tuple[int, int]]:
    """Ranges of planes along the first axis that hold about ``_SLAB_CELLS`` cells each."""
    planes, step = shape[0], max(1, _SLAB_CELLS // (shape[1] * shape[2]))
    for start in range(0, planes, step):
        yield start, min(start + step, planes)


@dataclass(frozen=True, eq=False)
class MaterialDomain:
    """An immutable grid of material IDs in SI units.

    The center of cell ``(i, j, k)`` is ``origin_m + (np.array([i, j, k]) + 0.5) * spacing_m``,
    as in :class:`~mrfoundry.mesh.VoxelGrid`. Build domains with
    :func:`generate_material_domain`; construct one directly only for tests or for stored data.

    Attributes:
        material_ids: Read-only ``uint8`` array of shape ``(nx, ny, nz)``. A read-only,
            C-contiguous array that owns its data is kept as it is; anything else is copied.
        origin_m: Minimum corner of cell ``(0, 0, 0)``.
        spacing_m: Cell edge lengths along x, y and z.
        table: What each material ID stands for. It may hold IDs that no cell has.
        alignment: The placement of the lattice the domain lies on.

    Raises:
        TypeError: If an origin or spacing value is not a real number or is a bool.
        ValueError: For an array that is not 3-D, is empty or is not ``uint8``, a cell with an
            ID other than 0 that the table does not hold, or an origin or a spacing that is not
            valid (the checks of :class:`~mrfoundry.mesh.VoxelGrid`).
    """

    material_ids: NDArray[np.uint8]
    origin_m: tuple[float, float, float]
    spacing_m: tuple[float, float, float]
    table: MaterialTable
    alignment: Alignment = _NO_ALIGNMENT

    def __post_init__(self) -> None:
        ids = np.asarray(self.material_ids)
        if ids.dtype != np.uint8:
            raise ValueError(f"material_ids must be a uint8 array, got {ids.dtype}")
        if ids.ndim != 3:
            raise ValueError(f"material_ids must be 3-D, got {ids.ndim} dimensions")
        if ids.size == 0:
            raise ValueError("material_ids must not be empty")
        flags = ids.flags
        if flags.writeable or not flags.owndata or not flags.c_contiguous:
            ids = np.array(ids, order="C", copy=True)
            ids.flags.writeable = False
        object.__setattr__(self, "material_ids", ids)
        object.__setattr__(self, "origin_m", _triple(self.origin_m, "origin_m"))
        object.__setattr__(self, "spacing_m", _checked_spacing(self.spacing_m))
        known = {OUTSIDE_DOMAIN_ID, *(entry.material_id for entry in self.table.entries)}
        unknown = sorted(set(np.flatnonzero(self._counts).tolist()) - known)
        if unknown:
            raise ValueError(f"cells hold material IDs that the table does not: {unknown}")

    @property
    def shape(self) -> tuple[int, int, int]:
        """Number of cells along x, y and z."""
        nx, ny, nz = self.material_ids.shape
        return int(nx), int(ny), int(nz)

    @property
    def cell_count(self) -> int:
        """Total number of cells, those outside the domain included."""
        return math.prod(self.shape)

    @property
    def cell_volume_m3(self) -> float:
        """Volume of one cell."""
        return math.prod(self.spacing_m)

    def centers_m(self, axis: int) -> NDArray[np.float64]:
        """Coordinates of the cell centers along one axis (0 = x, 1 = y, 2 = z)."""
        steps = np.arange(self.shape[axis]) + 0.5
        return np.asarray(self.origin_m[axis] + steps * self.spacing_m[axis], dtype=np.float64)

    @cached_property
    def _counts(self) -> NDArray[np.int64]:
        """Number of cells of every possible ID."""
        counts = np.zeros(MAX_MATERIAL_ID + 1, dtype=np.int64)
        for start, stop in _slabs(self.shape):
            slab = self.material_ids[start:stop].ravel()
            counts += np.bincount(slab, minlength=len(counts))
        return counts

    def cells_of(self, material_id: int) -> int:
        """Number of cells with a material ID (0 for the cells outside the domain)."""
        return int(self._counts[_checked_id(material_id)])

    def volume_of_m3(self, *categories: MaterialCategory) -> float:
        """Volume of the cells of the given categories.

        Raises:
            ValueError: If the volume is not finite.
        """
        cells = sum(self.cells_of(number) for number in self.table.ids_of(*categories))
        return checked_total_volume_m3(cells, self.cell_volume_m3)

    def mask_of(self, *categories: MaterialCategory) -> NDArray[np.bool_]:
        """A new boolean array, ``True`` in the cells of the given categories."""
        wanted = np.zeros(MAX_MATERIAL_ID + 1, dtype=bool)
        wanted[list(self.table.ids_of(*categories))] = True
        mask: NDArray[np.bool_] = wanted[self.material_ids]
        return mask

    def voxel_grid(self, *categories: MaterialCategory) -> VoxelGrid:
        """The cells of the given categories as a voxel grid on the box of the domain."""
        return VoxelGrid(
            mask=self.mask_of(*categories),
            origin_m=self.origin_m,
            spacing_m=self.spacing_m,
            alignment=self.alignment,
            generator=DOMAIN_GENERATOR_NAME,
            generator_version=DOMAIN_GENERATOR_VERSION,
        )

    @cached_property
    def _face_counts(self) -> NDArray[np.int64]:
        """``counts[axis, a, b]``: faces normal to ``axis`` between IDs ``a`` and ``b``.

        Symmetric in ``a`` and ``b``; faces between cells of one ID are not counted.
        """
        size = max((entry.material_id for entry in self.table.entries), default=0) + 1
        ids = self.material_ids
        counts = np.zeros((3, size * size), dtype=np.int64)
        for start, stop in _slabs(self.shape):
            # One plane of the next slab, for the faces between the two.
            block = ids[start : stop + 1]
            own = block[: stop - start]
            pairs = (
                (block[:-1], block[1:]),
                (own[:, :-1], own[:, 1:]),
                (own[:, :, :-1], own[:, :, 1:]),
            )
            for axis, (low, high) in enumerate(pairs):
                differ = low != high
                key = low[differ].astype(np.int64) * size + high[differ]
                counts[axis] += np.bincount(key, minlength=size * size)
        table = counts.reshape(3, size, size)
        both: NDArray[np.int64] = table + table.transpose(0, 2, 1)
        return both

    def face_area_m2(self, first_id: int, second_id: int) -> float:
        """Area of the cell faces between the cells of two different material IDs.

        ID 0 gives the faces towards cells outside the domain. The faces on the border of the
        grid have no cell on the other side and are never counted.

        Raises:
            ValueError: If the IDs are equal or not from 0 to :data:`MAX_MATERIAL_ID`.
        """
        first, second = _checked_id(first_id), _checked_id(second_id)
        if first == second:
            raise ValueError(f"the faces between cells of one material ID ({first}) have no area")
        counts = self._face_counts
        if max(first, second) >= counts.shape[1]:
            return 0.0
        sx, sy, sz = self.spacing_m
        faces = counts[:, first, second].tolist()
        areas = (sy * sz, sx * sz, sx * sy)
        return float(math.fsum(n * area for n, area in zip(faces, areas, strict=True)))

    @cached_property
    def material_ids_sha256(self) -> str:
        """SHA-256 of the shape and the material IDs, for reproducibility checks."""
        digest = hashlib.sha256(repr(self.shape).encode())
        digest.update(self.material_ids.data)
        return digest.hexdigest()

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable parameters of the domain, its material table included."""
        return {
            "kind": "material_domain",
            "generator": {
                "name": DOMAIN_GENERATOR_NAME,
                "version": DOMAIN_GENERATOR_VERSION,
                "package": "mrf-mesh",
                "package_version": package_version(),
            },
            "origin_m": list(self.origin_m),
            "spacing_m": list(self.spacing_m),
            "shape": list(self.shape),
            "alignment": self.alignment.to_provenance(),
            "materials": [
                {
                    "material_id": entry.material_id,
                    "material": entry.material,
                    "category": entry.category.value,
                    "cells": self.cells_of(entry.material_id),
                }
                for entry in self.table.entries
            ],
            "cells_outside_domain": self.cells_of(OUTSIDE_DOMAIN_ID),
            "material_ids_sha256": self.material_ids_sha256,
        }


def _checked_id(material_id: int) -> int:
    number = _integer(material_id, "material_id")
    if not 0 <= number <= MAX_MATERIAL_ID:
        raise ValueError(f"a material ID is from 0 to {MAX_MATERIAL_ID}, got {number}")
    return number


@dataclass(frozen=True, eq=False)
class DomainBody:
    """A body of the casting model or of the mold, given to :func:`generate_material_domain`.

    Attributes:
        name: Name of the body in warnings and the provenance, unique within the domain.
        category: Role of its cells.
        material: The ``id`` text of its material in the materials data (ADR 0010).
        surface_mesh: Its closed surface in meters. It may hold several shells.
    """

    name: str
    category: MaterialCategory
    material: str
    surface_mesh: SurfaceMesh

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"a body needs a name, got {self.name!r}")
        object.__setattr__(self, "category", MaterialCategory(self.category))
        _checked_material(self.material, f"the material of body {self.name!r}")


@dataclass(frozen=True)
class BodyCells:
    """What became of one body in the domain.

    Attributes:
        name: Name of the body.
        material_id: Material ID of its cells.
        voxel_count: Cells whose center lies inside the body, wherever they are.
        outside_count: Those of them outside the box of the domain.
        cell_count: Cells of the domain the body keeps. The rest of ``voxel_count`` lies
            outside the box or went to a body that comes first.
        disputed_count: Cells of the body that went to a body of the same priority with
            another material, given earlier.
        fill_check: Whether the grid resolves the body, taken before the overlaps are decided.
    """

    name: str
    material_id: int
    voxel_count: int
    outside_count: int
    cell_count: int
    disputed_count: int
    fill_check: FillCheck

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the body."""
        return {
            "name": self.name,
            "material_id": self.material_id,
            "voxel_count": self.voxel_count,
            "outside_count": self.outside_count,
            "cell_count": self.cell_count,
            "disputed_count": self.disputed_count,
            "fill_check": self.fill_check.to_provenance(),
        }


@dataclass(frozen=True)
class MetalInterface:
    """The interface between one metal region and the mold (module docstring).

    Attributes:
        material_id: Material ID of the region.
        category: Casting, riser or gating.
        voxel_area_m2: Area of the voxel faces between the region and mold cells.
        surface_area_m2: Area of the surface of the metal that belongs to the region, from the
            surface meshes.
        mold_areas_m2: ``voxel_area_m2`` split by the material ID of the mold cell, for the
            mold materials the region touches.
    """

    material_id: int
    category: MaterialCategory
    voxel_area_m2: float
    surface_area_m2: float
    mold_areas_m2: tuple[tuple[int, float], ...]

    @property
    def area_ratio(self) -> float | None:
        """``voxel_area_m2 / surface_area_m2``; ``None`` for a region without surface."""
        if self.surface_area_m2 <= 0.0:
            return None
        return self.voxel_area_m2 / self.surface_area_m2

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the interface."""
        return {
            "material_id": self.material_id,
            "category": self.category.value,
            "voxel_area_m2": self.voxel_area_m2,
            "surface_area_m2": self.surface_area_m2,
            "area_ratio": self.area_ratio,
            "mold_areas_m2": [
                {"material_id": number, "area_m2": area} for number, area in self.mold_areas_m2
            ],
        }


SidePairs = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
"""A value for the minimum and the maximum side of the x, y and z axes."""


@dataclass(frozen=True)
class GeneratedMaterialDomain:
    """A generated domain with its input, its interface areas and its warnings.

    Attributes:
        domain: The grid of material IDs.
        sand_thickness_m: The sand thickness asked for, for the minimum and the maximum side
            of each axis.
        sand_cells: The same in whole cells; the thickness used is this times the spacing.
        lattice_offset: Cell ``(i, j, k)`` of the lattice the domain was built on is cell
            ``(i, j, k) + lattice_offset`` of the domain.
        bodies: What became of each body, in the order given.
        interfaces: One entry per metal region, by material ID.
        unattributed_area_m2: Surface of the metal with no metal cell near it (a part the grid
            does not resolve); it belongs to no region.
        max_cells: Cell limit used.
        warnings: Warnings (rule 11, module docstring).
    """

    domain: MaterialDomain
    sand_thickness_m: SidePairs
    sand_cells: tuple[tuple[int, int], tuple[int, int], tuple[int, int]]
    lattice_offset: tuple[int, int, int]
    bodies: tuple[BodyCells, ...]
    interfaces: tuple[MetalInterface, ...]
    unattributed_area_m2: float
    max_cells: int
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def has_warnings(self) -> bool:
        """Whether the generation produced at least one warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable parameters of the domain plus how it was generated."""
        provenance = self.domain.to_provenance()
        provenance["generation"] = {
            "sand_thickness_m": [list(pair) for pair in self.sand_thickness_m],
            "sand_cells": [list(pair) for pair in self.sand_cells],
            "lattice_offset": list(self.lattice_offset),
            "max_cells": self.max_cells,
            "bodies": [body.to_provenance() for body in self.bodies],
            "interfaces": [interface.to_provenance() for interface in self.interfaces],
            "unattributed_area_m2": self.unattributed_area_m2,
            "warnings": [
                {
                    "code": w.code.value,
                    "quantity": w.quantity,
                    "value": w.value,
                    "message": w.message,
                }
                for w in self.warnings
            ],
        }
        return provenance


def _sand_thickness(value: ArrayLike) -> SidePairs:
    """The thickness per side, from one value or a pair per axis."""
    array = np.asarray(value, dtype=object)
    if array.shape not in ((), (3, 2)):
        raise ValueError(
            "sand_thickness_m must be one value, or a pair (minimum side, maximum side) for "
            f"each of the axes {', '.join(AXES)}; got the shape {array.shape}"
        )
    sides = [_real_as_float(v, "sand_thickness_m") for v in np.broadcast_to(array, (3, 2)).flat]
    if not all(math.isfinite(side) and side > 0.0 for side in sides):
        raise ValueError(f"sand_thickness_m must be positive and finite, got {value!r}")
    return (sides[0], sides[1]), (sides[2], sides[3]), (sides[4], sides[5])


@dataclass(frozen=True)
class _Lattice:
    """The lattice of cells shared by the domain and the voxel grid it was built on."""

    origin_m: tuple[float, float, float]
    spacing_m: tuple[float, float, float]
    alignment: Alignment

    def layout(self, low: Sequence[int], shape: Sequence[int]) -> GridLayout:
        """The layout of ``shape`` cells from the lattice cell ``low``."""
        x, y, z = (o + i * h for o, i, h in zip(self.origin_m, low, self.spacing_m, strict=True))
        nx, ny, nz = shape
        return GridLayout((x, y, z), self.spacing_m, (nx, ny, nz), self.alignment, 0)

    def cells_around(self, bounds_m: NDArray[np.float64]) -> tuple[list[int], list[int]]:
        """First cell and shape of a box around ``bounds_m`` with a spare layer per side."""
        low, shape = [], []
        for axis in range(3):
            start, end = (
                _in_voxels(
                    float(bounds_m[side, axis]) - self.origin_m[axis],
                    self.spacing_m[axis],
                    "distance of a body from the grid",
                )
                for side in (0, 1)
            )
            first = math.floor(start) - 1
            low.append(first)
            shape.append(math.ceil(end) + 1 - first)
        return low, shape


@dataclass
class _Fill:
    """The voxelized body: the box of its inside cells, on the lattice."""

    low: NDArray[np.int64]
    mask: NDArray[np.bool_]
    check: FillCheck
    oriented: bool
    triangles_m: NDArray[np.float64]
    """Triangles of the body, turned so that their normals point out of the material where
    the orientation is known."""

    @property
    def high(self) -> NDArray[np.int64]:
        """One past the last cell of the box."""
        return self.low + np.array(self.mask.shape, dtype=np.int64)


def _check_cell_limit(shape: Sequence[int], max_cells: int, what: str) -> None:
    cells = math.prod(shape)
    if cells > max_cells:
        raise CellLimitError(
            f"{what} would have {cells} cells, more than max_cells={max_cells}; use a coarser "
            "spacing, less sand or raise max_cells"
        )


def _fill_body(body: DomainBody, lattice: _Lattice, max_cells: int) -> _Fill:
    """Voxelize one body on the lattice and check that the grid resolves it."""
    try:
        require_watertight(body.surface_mesh)
    except OpenSurfaceError as error:
        raise OpenSurfaceError(f"body {body.name!r}: {error}") from None
    source = _FillSource.of(body.surface_mesh)
    low, shape = lattice.cells_around(body.surface_mesh.bounds_m)
    _check_cell_limit(shape, max_cells, f"the box of body {body.name!r}")
    filled = source.fill(lattice.layout(low, shape))
    thin_section_m = MIN_VOXELS_ACROSS_WALL * filled.grid.max_spacing_m
    check = source.check(filled, thin_section_m)
    mask = filled.grid.mask
    first = np.array(low, dtype=np.int64)
    if mask.any():
        used = [np.flatnonzero(mask.any(axis=tuple({0, 1, 2} - {axis}))) for axis in range(3)]
        box = tuple(slice(int(u[0]), int(u[-1]) + 1) for u in used)
        first += np.array([s.start for s in box], dtype=np.int64)
        mask = mask[box].copy()
    else:
        mask = np.zeros((0, 0, 0), dtype=bool)
    triangles = source.triangles_m
    weights = source.face_weights
    if weights is not None and np.any(weights < 0):
        # An inverted body: turned around, so that it is not taken for a void of another
        # body when the metal surfaces are joined.
        triangles = np.where((weights < 0)[:, None, None], triangles[:, ::-1], triangles)
    return _Fill(first, mask, check, weights is not None, triangles)


def _out_of_range(
    quantity: str, value: float, low: float, high: float, message: str
) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=quantity,
        value=value,
        valid_range=ValidityRange(min=low, max=high, unit="1"),
        message=message,
    )


def _cells_text(count: int) -> str:
    return f"{count} cell" if count == 1 else f"{count} cells"


def _body_warnings(body: DomainBody, fill: _Fill, cells: BodyCells) -> list[RuleWarning]:
    """The warnings of one body (module docstring, "Warnings")."""
    name = f"body {body.name!r}"
    warnings: list[RuleWarning] = []
    if cells.voxel_count == 0:
        reason = "no voxel center lies inside it; the spacing is too coarse"
    elif cells.outside_count == cells.voxel_count:
        reason = "it lies outside the box of the metal and the sand thickness"
    else:
        reason = "the bodies that come before it cover it"
    if cells.cell_count == 0:
        text = f"{name} has no cell in the domain: {reason}"
        warnings.append(_out_of_range(BODY_CELLS_QUANTITY, 0.0, 1.0, math.inf, text))
    elif cells.outside_count and body.category is not MaterialCategory.SAND:
        text = (
            f"the domain cuts off {_cells_text(cells.outside_count)} of the {cells.voxel_count} "
            f"cells of {name}, a {body.category.value}; give a larger sand thickness on that "
            "side"
        )
        warnings.append(
            _out_of_range(CUT_BODY_QUANTITY, float(cells.outside_count), 0.0, 0.0, text)
        )
    if cells.disputed_count:
        text = (
            f"{_cells_text(cells.disputed_count)} of {name} also lie in a body of the same "
            "priority with another material, which was given earlier and keeps them; make the "
            "bodies not overlap"
        )
        warnings.append(
            _out_of_range(DISPUTED_CELLS_QUANTITY, float(cells.disputed_count), 0.0, 0.0, text)
        )
    if not fill.oriented:
        text = (
            f"the triangles of {name} are not consistently oriented: overlapping shells in it "
            "cancel out, and the surface between touching metal bodies is counted as surface "
            "towards the mold; repair the model in CAD"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE, quantity=BODY_ORIENTATION_QUANTITY, message=text
            )
        )
    if cells.voxel_count:
        resolution = fill_check_warnings(fill.check)
        if fill.check.resolved:
            resolution += thin_section_warnings(fill.check)
        warnings += [w.model_copy(update={"message": f"{name}: {w.message}"}) for w in resolution]
    return warnings


def generate_material_domain(
    bodies: Iterable[DomainBody],
    lattice: VoxelGrid | GridLayout,
    *,
    sand_thickness_m: ArrayLike,
    sand_material: str,
    max_cells: int = MAX_CELLS,
) -> GeneratedMaterialDomain:
    """Build the casting and mold domain of a solidification run (see the module docstring).

    Args:
        bodies: The metal bodies (casting, risers, gating) and, where there are any, the
            chills, sleeves, cores and bodies of other sands. At least one is metal. The order
            matters only between overlapping bodies of the same priority.
        lattice: The voxel grid of the casting, or its layout. Only its lattice is used: the
            origin, the spacing and the alignment. The cells of the domain coincide with its
            cells; the bodies may reach beyond it.
        sand_thickness_m: Sand on each side of the box of all metal cells: one value, or a pair
            (minimum side, maximum side) for each of x, y and z. Required; there is no default.
        sand_material: The ``id`` text of the material of the filling sand.
        max_cells: Software limit on the number of cells of the domain; an integer.

    Returns:
        The domain with its bodies, interface areas and warnings.

    Raises:
        TypeError: If a thickness is not a real number or is a bool, or ``max_cells`` is not an
            integer or is a bool.
        OpenSurfaceError: If the surface of a body is not watertight.
        CellLimitError: If the domain, or the box of one body, exceeds ``max_cells``.
        ValueError: If there is no metal body, no metal cell, a name used twice, more than one
            alloy, more materials than IDs, or a thickness or a lattice that is not valid.
    """
    given = tuple(bodies)
    names = [body.name for body in given]
    if len(set(names)) != len(names):
        raise ValueError(f"every body needs a name of its own, got {names}")
    if not any(body.category.is_metal for body in given):
        raise ValueError("the domain needs at least one metal body (casting, riser or gating)")
    _checked_material(sand_material, "sand_material")
    max_cells = _integer(max_cells, "max_cells")
    thickness = _sand_thickness(sand_thickness_m)
    grid = _Lattice(
        _triple(lattice.origin_m, "origin_m"),
        _checked_spacing(lattice.spacing_m),
        lattice.alignment,
    )
    table = MaterialTable.of(
        [(body.category, body.material) for body in given]
        + [(MaterialCategory.SAND, sand_material)]
    )

    # The metal first: its cells set the box.
    metal = {
        index: _fill_body(body, grid, max_cells)
        for index, body in enumerate(given)
        if body.category.is_metal
    }
    with_cells = [fill for fill in metal.values() if fill.mask.size]
    if not with_cells:
        raise ValueError(
            "no voxel center lies inside the metal; the spacing is too coarse for its bodies"
        )
    metal_low = np.min([fill.low for fill in with_cells], axis=0)
    metal_high = np.max([fill.high for fill in with_cells], axis=0)
    sand = [
        [_cells_to_cover(side, h, 0.0) for side in pair]
        for pair, h in zip(thickness, grid.spacing_m, strict=True)
    ]
    # Python integers: the product of the shape cannot overflow before it is checked.
    low = [int(first) - before for first, (before, _) in zip(metal_low, sand, strict=True)]
    shape = [
        int(last) + after - first
        for last, (_, after), first in zip(metal_high, sand, low, strict=True)
    ]
    _check_cell_limit(shape, max_cells, "the domain")

    layout = grid.layout(low, shape)
    ids = np.zeros(layout.shape, dtype=np.uint8)
    cells: dict[int, BodyCells] = {}
    warnings: dict[int, list[RuleWarning]] = {}
    metal_triangles = [metal[index].triangles_m for index in sorted(metal)]
    # The body that comes first takes its cells first; the others get what is left.
    order = sorted(range(len(given)), key=lambda index: CATEGORY_PRIORITY[given[index].category])
    for index in order:
        body = given[index]
        fill = metal.pop(index) if index in metal else _fill_body(body, grid, max_cells)
        number = table.material_id(body.category, body.material)
        cells[index] = _paint(ids, np.array(low, dtype=np.int64), body, fill, number, table)
        warnings[index] = _body_warnings(body, fill, cells[index])
    filling = table.material_id(MaterialCategory.SAND, sand_material)
    for start, stop in _slabs(layout.shape):
        slab = ids[start:stop]
        slab[slab == OUTSIDE_DOMAIN_ID] = filling
    ids.flags.writeable = False
    domain = MaterialDomain(ids, layout.origin_m, layout.spacing_m, table, grid.alignment)

    # The metal with one layer of mold around it: the attribution needs no more of the domain.
    box = tuple(
        slice(int(a) - o - 1, int(b) - o + 1)
        for a, b, o in zip(metal_low, metal_high, low, strict=True)
    )
    attribution = _attribute_metal(
        ids[box],
        table,
        grid.layout([int(a) - 1 for a in metal_low], ids[box].shape),
        np.concatenate(metal_triangles),
    )
    interfaces = _metal_interfaces(domain, attribution)
    domain_warnings = _interface_warnings(interfaces, attribution)
    bounds = np.stack([body.surface_mesh.bounds_m for body in given])
    band = _coordinate_band_warning(bounds, grid.spacing_m)
    if band is not None:
        domain_warnings.append(band)
    (xa, xb), (ya, yb), (za, zb) = sand
    return GeneratedMaterialDomain(
        domain=domain,
        sand_thickness_m=thickness,
        sand_cells=((xa, xb), (ya, yb), (za, zb)),
        lattice_offset=(-low[0], -low[1], -low[2]),
        bodies=tuple(cells[index] for index in range(len(given))),
        interfaces=interfaces,
        unattributed_area_m2=attribution.unattributed_area_m2,
        max_cells=max_cells,
        warnings=(
            *(warning for index in range(len(given)) for warning in warnings[index]),
            *domain_warnings,
        ),
    )


def _paint(
    ids: NDArray[np.uint8],
    low: NDArray[np.int64],
    body: DomainBody,
    fill: _Fill,
    number: int,
    table: MaterialTable,
) -> BodyCells:
    """Give the body the free cells among its own; ``ids`` starts at the lattice cell ``low``."""
    voxels = int(np.count_nonzero(fill.mask))
    shape = np.array(ids.shape, dtype=np.int64)
    start = np.clip(fill.low - low, 0, shape)
    stop = np.clip(fill.high - low, start, shape)
    region = ids[tuple(slice(int(a), int(b)) for a, b in zip(start, stop, strict=True))]
    first, last = start - (fill.low - low), stop - (fill.low - low)
    mask = fill.mask[tuple(slice(int(a), int(b)) for a, b in zip(first, last, strict=True))]
    inside = int(np.count_nonzero(mask))
    free = mask & (region == OUTSIDE_DOMAIN_ID)
    # Cells of another material with the same priority: nothing decides between the two.
    priority = CATEGORY_PRIORITY[body.category]
    rivals = np.zeros(MAX_MATERIAL_ID + 1, dtype=bool)
    rivals[
        [
            entry.material_id
            for entry in table.entries
            if CATEGORY_PRIORITY[entry.category] == priority and entry.material_id != number
        ]
    ] = True
    disputed = int(np.count_nonzero(rivals[region[mask]])) if rivals.any() else 0
    region[free] = number
    return BodyCells(
        name=body.name,
        material_id=number,
        voxel_count=voxels,
        outside_count=voxels - inside,
        cell_count=int(np.count_nonzero(free)),
        disputed_count=disputed,
        fill_check=fill.check,
    )


def _attribute_metal(
    ids: NDArray[np.uint8],
    table: MaterialTable,
    layout: GridLayout,
    triangles_m: NDArray[np.float64],
) -> SurfaceAttribution:
    """The surface of the metal split among the metal IDs."""
    metal = np.zeros(MAX_MATERIAL_ID + 1, dtype=np.uint8)
    metal[list(table.metal_ids)] = table.metal_ids
    labels = metal[ids]
    return attribute_surface(VoxelGrid.from_layout(layout, labels != 0), labels, triangles_m)


def _metal_interfaces(
    domain: MaterialDomain, attribution: SurfaceAttribution
) -> tuple[MetalInterface, ...]:
    """The interface of every metal ID with the mold."""
    result = []
    for number in domain.table.metal_ids:
        areas = [(mold, domain.face_area_m2(number, mold)) for mold in domain.table.mold_ids]
        result.append(
            MetalInterface(
                material_id=number,
                category=domain.table[number].category,
                voxel_area_m2=math.fsum(area for _, area in areas),
                surface_area_m2=attribution.area_by_label_m2.get(number, 0.0),
                mold_areas_m2=tuple((mold, area) for mold, area in areas if area > 0.0),
            )
        )
    return tuple(result)


def _interface_warnings(
    interfaces: Sequence[MetalInterface], attribution: SurfaceAttribution
) -> list[RuleWarning]:
    """The warning that the voxel interface of all metal differs from its surface.

    Taken for the metal as a whole: the surface of a single region is only known to about a
    voxel along its border with the next one.
    """
    voxel = math.fsum(interface.voxel_area_m2 for interface in interfaces)
    surface = attribution.casting_area_m2
    if surface <= 0.0:
        return []
    ratio = voxel / surface
    tolerance = CONTACT_AREA_RTOL if attribution.internal_area_m2 > 0.0 else INTERFACE_AREA_RTOL
    if abs(ratio - 1.0) <= tolerance:
        return []
    side = "more" if ratio > 1.0 else "less"
    regions = ", ".join(
        f"{interface.category.value} {interface.area_ratio:.4g}"
        for interface in interfaces
        if interface.area_ratio is not None
    )
    message = (
        f"the voxel faces between metal and mold have {ratio:.6g} times the area of the metal "
        f"surface (by region: {regions}), so a run on this domain takes {side} heat through "
        "the interface than the surface would; a finer grid does not change this for an "
        "oblique or curved surface"
    )
    return [
        _out_of_range(
            INTERFACE_AREA_RATIO_QUANTITY,
            ratio,
            1.0 - tolerance,
            1.0 + tolerance,
            message,
        )
    ]
