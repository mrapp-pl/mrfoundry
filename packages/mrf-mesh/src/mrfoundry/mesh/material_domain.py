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

The domain is the box of all metal cells, enlarged by the sand thickness on each side, except
where ``mold_above_open_top_m`` says how high the mold is ("Open tops" below). The
thickness is a required input without a default; 0 means that the model is cut on that side
("Cut faces" below). It is rounded up to whole cells and counted
from the outermost metal *cells*, so between those cells and the end of the box it is never
less than asked for. The metal surface itself can reach beyond the outermost cells: by up to
half a voxel where it is flat along the grid, by more at a sharp tip or another part the grid
does not resolve. The sand over it is thinner by as much. Every cell of the box that no
body covers holds the filling sand, a closed cavity of the casting included (it can only be
made with a core); a core of another sand is given as a body of its own.

Open tops
---------

A riser, or the casting, can have a top that is open to the air. The caller names such a body in
``open_tops`` and gives the direction that is up. The cells above its highest layer of cells are
then not in the domain, up to the end of the box (:data:`OUTSIDE_DOMAIN_ID`), so the metal has
an open surface there. The mold beside this shaft stays as high as the sand thickness makes it, so
it always stands above the open top. ``mold_above_open_top_m`` replaces the sand thickness on that
side of the box: the mold then ends that far above the highest open top, rounded up to whole cells,
and 0 makes it level with that top. All other metal must lie at least one cell below the end of the
mold. What the surface gives off to the air is a condition of the run, not of the domain.

The level of the liquid is flat, so the top must be flat across the up direction, and up must lie
along an axis of the grid. The top is the part of the surface that lies at most
:data:`OPEN_TOP_DEPTH_VOXELS` below the highest point of the body and slopes by at most
:data:`OPEN_TOP_MAX_SLOPE`. The cells of the highest layer must have their centers under it, or lie
next to such a cell: under a draft or a rounded edge a center can miss the top by less than a cell.
These are errors: a sloping or domed top, a part too thin for the grid that stands higher, a top of
less than :data:`OPEN_TOP_MIN_AREA_SHARE` of its voxel faces, and a top so close to a plane of cell
centers that only part of its cells reach it. A dome whose highest point is just above such a plane
can still pass over a few cells. A lower shoulder of the body stays under mold. Parts of the body
that overlap at the top over a cell center inside a triangle are an error too, because the area
would count twice; other small overlaps are not found. Nothing else may lie above an open top, and
no other metal beside the shaft.

:class:`OpenTop` gives the area of the voxel faces and of the top itself. A run lets the heat
out through the voxel faces. The open top is no surface towards the mold, so
:class:`MetalInterface` does not count it.

Cut faces
---------

Half a casting can stand for the whole at a plane of symmetry. A sand thickness of 0 on a side of
the box says that the model is cut there: the box ends at the outermost metal cells, without mold
beside them. Every metal body with a cell in that last layer must end there with a flat face
across the axis, by the rule of an open top; otherwise it is an error, because a round or sloping
end is no cut. That includes two bodies that overlap in that layer, and a body whose sides widen
from the plane by more than about one cell per cell: the cells there can lie too far beside the
face, and it looks like the narrow facet of a round body that is not cut. A metal body that ends
before that layer has mold between it and the plane, and a
warning when that is at most :data:`CUT_GAP_LAYERS` layers of cells. This also holds for a chill, a
sleeve and a separate part of a body, such as one of two feet; a step in one face is not found. A
whole casting beside a riser that is cut looks like a casting that is cut at its own end. A warning
comes when it is the only metal that ends there, and the flat end of another metal body lies at its
middle and its centroid; a half casting can look the same by chance. Chills,
sleeves and sand bodies that reach past the side are cut there without a warning. The box ends at
the outermost metal, so a metal body that is not cut moves the side away from the others;
:attr:`GeneratedMaterialDomain.cut_faces` says which bodies are cut. An open top cannot point to a
cut side, and at least one side must have sand.

:class:`CutFace` gives the area of each cut face. It is no surface towards the mold, so
:class:`MetalInterface` does not count it. The run must give such a side a condition without heat
flow, a plane of symmetry; the domain cannot check that.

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
or overlap do not count, since no heat enters the mold there. The bodies are kept apart for
this, so they may share edges or whole faces. When a metal body has inconsistently oriented
triangles, the faces where it touches another body, or where its own shells touch, cannot be
told from the surface towards the mold; the surface areas and ratios are then ``None``.

Bodies that touch on a curved face have slits between their facets, and the grid closes nearly all
of them. As for the modulus, a gap no wider than the error that a STEP import recorded for its
facets counts as contact (:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`, issue #3046), so
neither side of it is surface where the grid closes it; :attr:`MetalInterface.contact_gap_area_m2`
says how much was left out. Where the grid has mold in the gap, the voxel faces on both sides count,
so the surface stays as well. The largest such width of the metal bodies holds for all of them: one
body with a record is enough to find the slits that its own facets leave, but not wider ones from
coarser facets of a body without a record. A real gap that narrow is left out too when the grid
closes it, also between two bodies without a record. When no body has a record, as in STL files, the
slits stay in the surface and make the ratio too small.

Along the border where a metal body meets another one and the mold, the split is accurate to
about a voxel. :attr:`MetalInterface.surface_tolerance_m2` states that uncertainty:
:data:`CONTACT_BORDER_VOXELS` voxel edges times the length of the border, counted on the
edges of the voxels.

Without a correction the ratio is an error of the contact conductance: a run then gives every
voxel face the full heat transfer coefficient of the interface, so the resistance of the
interface is too small by the ratio. The conduction through the sand and the metal does not
scale with it. In a steady state the heat flow is therefore wrong by less than the interface: by
nearly the ratio where the interface resistance dominates, and by little where the sand limits
the heat flow. :attr:`GeneratedMaterialDomain.contact_area` corrects this: a factor for the
contact conductance of every voxel face, from the surface near it
(:mod:`mrfoundry.mesh.contact_area`), which :mod:`mrfoundry.solid` applies. It is known where
the surface areas are. :attr:`MetalInterface.contact_area_m2` is the area of the faces with
these factors.

Warnings (rule 11)
------------------

* The grid does not resolve a body, or part of its surface lies on sections with fewer than
  :data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels across them: the checks of
  :mod:`mrfoundry.mesh.fill_check`, taken for every body before the overlaps are decided.
* A body has no cell in the domain.
* The domain cuts off part of a chill or a sleeve, other than at a cut side. Sand is cut
  without a warning, because the inputs state where the mold ends.
* Bodies of the same priority with different materials overlap.
* A mold body loses more than :data:`MAX_LOST_CELLS_SHARE` of its cells to metal. Bodies that only
  touch lose some, where their facets differ. In 1109 random pairs of a round riser and its sleeve,
  99 % of those with facets less than 0.1 voxels deep lost at most 5 %.
* The grid opened or closed a narrow gap between two bodies, or a body has no contact with the
  casting (:mod:`mrfoundry.mesh.body_contacts`).
* A body with an open top has a second, lower top, or metal that is connected to it stands above its
  level (:mod:`mrfoundry.mesh.body_contacts`).
* The triangles of a body are not consistently oriented, so the parity rule fills it. For a
  metal body the surface areas and ratios are then not known (see above).
* The voxel faces of a metal region, with the factors of their contact area, differ from its surface
  by more than :data:`MAX_CONTACT_AREA_DIFFERENCE` and the uncertainty of the surface (see above):
  the grid closes a gap or shows a part of it too coarsely. Each region is tested on its own,
  because the error of a small riser disappears in the area of the casting.
* The voxel faces of an open top differ in area from its flat face by more than rounding.
* A body other than sand, or a separate part of it, ends one or two layers of cells before the
  plane where metal is cut, with sand between them.
* A body other than sand reaches that plane but is too thin for a cell there. A part of a body that
  is too thin is not found.
* A metal body ends flat at the middle of the only one that counts as cut, which can be a whole one.
* The bodies lie so far from the origin that float32 rounding may change their cells.
* The limit on the surface samples makes the borders of the regions on the surface coarser
  than the grid (:func:`~mrfoundry.mesh.surface_attribution.coarse_samples_warning`).

Memory
------

The domain keeps one byte per cell. Voxelizing a body takes the memory of a voxel grid of its
own bounding box (:mod:`mrfoundry.mesh.generate`, "Memory"), not of the domain, and is released
before the next body, except for one byte per cell of the boxes of all bodies but sand. With
several metal bodies the box around all metal also takes one byte per cell for the body of
each cell (two bytes with more than 255 metal bodies). It stays as long as the
:class:`GeneratedMaterialDomain` (``body_ids``), and while the domain is built there are two of
them for a moment. Counts and faces are taken from about ``_SLAB_CELLS`` cells at a time. So the
memory that grows with the mold is the one byte per cell.

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_UP, Context
from enum import StrEnum
from functools import cached_property
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_gap_m, recorded_deflection_m
from mrfoundry.mesh.alignment import (
    AXES,
    COORDINATE_BAND_ULPS,
    COUNT_RTOL,
    FLOAT32_EPS,
    Alignment,
    GridLayout,
    _cells_to_cover,
    _in_voxels,
    _integer,
    _real_as_float,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.body_contacts import (
    BodyPart,
    PairGap,
    check_contacts,
    metal_above,
    second_tops,
)
from mrfoundry.mesh.contact_area import ContactAreaFactors, contact_area_factors
from mrfoundry.mesh.errors import CellLimitError, NegativeMaterialError, OpenSurfaceError
from mrfoundry.mesh.fill_check import FillCheck, fill_check_warnings, thin_section_warnings
from mrfoundry.mesh.generate import (
    MAX_CELLS,
    GeneratedVoxelGrid,
    _coordinate_band_warning,
    _FillSource,
)
from mrfoundry.mesh.metal_contents import MetalContents, metal_contents
from mrfoundry.mesh.resolution import MIN_VOXELS_ACROSS_WALL
from mrfoundry.mesh.surface_attribution import (
    SurfaceAttribution,
    attribute_surface,
    coarse_samples_warning,
)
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
    "BODY_GAP_CLOSED_QUANTITY",
    "BODY_GAP_OPENED_QUANTITY",
    "BODY_ORIENTATION_QUANTITY",
    "BODY_WITHOUT_METAL_QUANTITY",
    "CATEGORY_PRIORITY",
    "CONTACT_AREA_RATIO_QUANTITY",
    "CONTACT_BORDER_VOXELS",
    "CUT_BODY_QUANTITY",
    "CUT_GAP_LAYERS",
    "CUT_GAP_QUANTITY",
    "CUT_PLANE_TOLERANCE_VOXELS",
    "DISPUTED_CELLS_QUANTITY",
    "DOMAIN_GENERATOR_NAME",
    "DOMAIN_GENERATOR_VERSION",
    "INTERFACE_AREA_RATIO_QUANTITY",
    "INTERFACE_AREA_RTOL",
    "INTERFACE_RATIO_UNCERTAINTY_QUANTITY",
    "LOST_CELLS_QUANTITY",
    "MAX_CONTACT_AREA_DIFFERENCE",
    "MAX_LOST_CELLS_SHARE",
    "MAX_MATERIAL_ID",
    "METAL_ABOVE_TOP_QUANTITY",
    "OPEN_TOP_AREA_RATIO_QUANTITY",
    "OUTSIDE_DOMAIN_ID",
    "SECOND_TOP_QUANTITY",
    "THIN_CUT_END_QUANTITY",
    "WHOLE_BODY_QUANTITY",
    "BodyCells",
    "CutFace",
    "DomainBody",
    "GeneratedMaterialDomain",
    "MaterialCategory",
    "MaterialDomain",
    "MaterialEntry",
    "MaterialTable",
    "MetalInterface",
    "OpenTop",
    "fitting_spacing_m",
    "generate_material_domain",
]

_FITTING_SPACING_RTOL: Final = 1e-3
"""How exactly :func:`fitting_spacing_m` searches. A numerical tolerance, no physical constant."""

DOMAIN_GENERATOR_NAME: Final = "mrfoundry.mesh.material_domain"
"""Name of the method that builds the domain, recorded in the provenance."""

DOMAIN_GENERATOR_VERSION: Final = "2"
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

OPEN_TOP_DEPTH_VOXELS: Final = 0.5
"""How far below the highest point of a body its open top may reach, in cell heights. The grid
cannot show a smaller step. A numerical parameter, not a physical constant."""

OPEN_TOP_MAX_SLOPE: Final = 0.02
"""Steepest slope of an open top (rise over run). It tells a level top that was drawn or rounded a
little off from a side or a dome, however fine its triangles. A numerical parameter, not a physical
constant."""

OPEN_TOP_MIN_AREA_SHARE: Final = 0.5
"""Smallest area of an open top, as a share of its voxel faces. The level spot on a dome is far
smaller. A numerical parameter, not a physical constant."""

_COLUMN_EDGE_VOXELS: Final = 1e-3
"""A cell center this close to the edge of a triangle, in cells, lies on the edge. A numerical
tolerance."""

_ROWS_PER_BLOCK: Final = 1_000_000
"""Rows of cell centers that the triangles of a block cross; it bounds the memory. A software
limit."""

CONTACT_BORDER_VOXELS: Final = 1.0
"""Uncertainty of the surface of a metal region along its border with another metal body, in
voxel edges times the length of the border (module docstring, "Voxel interface and surface").
A numerical tolerance, not a physical constant.

Derived: a point of the surface goes to the nearest metal cell. The contact plane can lie up to
half a voxel from the cell faces that stand for it, and so can the sides of the part that ends
on it. Each of the two moves the line where the surface is split by half a voxel, so together
they move it by one voxel.

Measured on 900 pairs of a casting box 6 to 40 cells wide and a box or round part on or in it
(100 pairs each on and off the grid planes, along the grid and turned at random), as the error
of the surface of each of the two regions against the hand area. The largest error was 0.29
with all faces on grid planes, 0.55 with the pair turned and 1.05 with faces along the grid
but off its planes; that was the only one of the 1800 values above 1, on a casting of 6 to 13
cells, where the corners of the border count most. In every group of 100 pairs, 99 % of the
values were below 0.86."""

CUT_GAP_QUANTITY: Final = "cut_face_gap"
"""Quantity of the warning that a body ends just short of the plane where metal is cut."""

THIN_CUT_END_QUANTITY: Final = "thin_end_at_cut_side"
"""Quantity of the warning that a body reaches a cut side but is too thin for a cell there."""

WHOLE_BODY_QUANTITY: Final = "whole_body_at_cut_side"
"""Quantity of the warning that one metal body is cut where another one has its middle."""

CUT_GAP_LAYERS: Final = 2
"""Layers of sand cells between a body and a cut side up to which a run warns. A numerical
parameter: a gap this narrow is more often a cut that missed the plane than a gap that is meant."""

CUT_PLANE_TOLERANCE_VOXELS: Final = 0.01
"""Distance along the axis within which two faces lie in one plane. A numerical tolerance."""

OPEN_TOP_AREA_RATIO_QUANTITY: Final = "voxel_open_top_area_ratio"
"""Quantity of the warning that the voxel faces of an open top differ in area from it."""

BODY_CELLS_QUANTITY: Final = "domain_body_cells"
"""Quantity of the warning that a body has no cell in the domain."""

CUT_BODY_QUANTITY: Final = "domain_body_cells_outside"
"""Quantity of the warning that the domain cuts off part of a chill or a sleeve."""

DISPUTED_CELLS_QUANTITY: Final = "domain_body_disputed_cells"
"""Quantity of the warning that bodies of the same priority overlap."""

BODY_GAP_CLOSED_QUANTITY: Final = "domain_body_gap_closed"
"""Quantity of the warning about gaps between bodies that the grid does not have."""

BODY_GAP_OPENED_QUANTITY: Final = "domain_body_gap_opened"
"""Quantity of the warning about mold between bodies that touch or almost touch."""

BODY_WITHOUT_METAL_QUANTITY: Final = "domain_body_without_metal_contact"
"""Quantity of the warning about bodies that touch no (other) metal."""

LOST_CELLS_QUANTITY: Final = "domain_body_lost_cells_share"
"""Quantity of the warning about mold bodies that lose cells to metal."""

MAX_LOST_CELLS_SHARE: Final = 0.05
"""Share of its cells that a mold body can lose to metal without a warning. A numerical parameter,
not a physical constant."""

SECOND_TOP_QUANTITY: Final = "domain_second_top_cells"
"""Quantity of the warning about a lower top of a body with an open top."""

METAL_ABOVE_TOP_QUANTITY: Final = "domain_metal_layers_above_open_top"
"""Quantity of the warning about metal above the level of an open top it is connected to."""

BODY_ORIENTATION_QUANTITY: Final = "domain_body_orientation"
"""Quantity of the warning that the triangles of a body are not consistently oriented."""

INTERFACE_AREA_RATIO_QUANTITY: Final = "voxel_interface_area_ratio"
"""Quantity of a warning that stored results of solver version 4 and older can have: the voxel
interface differs from the metal surface. :mod:`mrfoundry.mesh.contact_area` corrects that now."""

INTERFACE_RATIO_UNCERTAINTY_QUANTITY: Final = "voxel_interface_area_ratio_uncertainty"
"""Quantity of a warning that stored results of solver version 4 and older can have: the two areas
of a metal region cannot be compared."""

METAL_WITHOUT_CELL_QUANTITY: Final = "metal_without_cell_volume_m3"
"""Quantity of the warning that metal lies where no cell can hold it."""

MAX_METAL_WITHOUT_CELL: Final = 1e-6
"""Share of the metal that may have no cell without a warning. It only covers rounding."""

METAL_CONTENTS_UNKNOWN_QUANTITY: Final = "metal_contents"
"""Quantity of the warning that the contents of the metal cells are not known."""

METAL_ADDED_QUANTITY: Final = "metal_added_volume_m3"
"""Quantity of the warning that nearly empty cells hold more metal than the model."""

METAL_UNDECIDED_QUANTITY: Final = "metal_undecided_volume_m3"
"""Quantity of the warning that overlapping bodies leave the metal of some cells open."""

MAX_METAL_UNDECIDED: Final = 0.01
"""Share of the metal that may be open in such cells without a warning. A numerical parameter:
about the error that whole voxels have at common voxel sizes."""

CONTACT_AREA_RATIO_QUANTITY: Final = "contact_area_ratio"
"""Quantity of the warning that the voxel faces differ from the metal surface also with the factors
of the contact area."""

MAX_CONTACT_AREA_DIFFERENCE: Final = 0.1
"""Relative difference between these two areas up to which there is no warning. The sphere, the
cylinders and the turned cubes of issue #2408 with 7 to 16 voxels across them stay below 0.09.
Provisional and not decided (ADR 0014): a software parameter, not a physical limit."""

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

    Raises:
        TypeError: If ``surface_mesh`` is not a :class:`~mrfoundry.geometry.SurfaceMesh`.
        ValueError: If the name is empty, or the category or the material id is not valid.
    """

    name: str
    category: MaterialCategory
    material: str
    surface_mesh: SurfaceMesh

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"a body needs a name, got {self.name!r}")
        if not isinstance(self.surface_mesh, SurfaceMesh):
            raise TypeError(
                f"the surface_mesh of body {self.name!r} must be a SurfaceMesh, got "
                f"{type(self.surface_mesh).__name__}"
            )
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
            surface meshes; ``None`` when it is not known (module docstring).
        surface_tolerance_m2: Uncertainty of that area from the border of the region with other
            metal bodies; 0 without such a border.
        contact_gap_area_m2: Surface of the region that is not in ``surface_area_m2`` because it
            lies in gaps between metal bodies that count as contact (module docstring); ``None``
            when that is not known.
        mold_areas_m2: ``voxel_area_m2`` split by the material ID of the mold cell, for the
            mold materials the region touches.
        contact_area_m2: Area of these faces, each times its factor in
            :attr:`GeneratedMaterialDomain.contact_area`; ``None`` without the factors.
    """

    material_id: int
    category: MaterialCategory
    voxel_area_m2: float
    surface_area_m2: float | None
    surface_tolerance_m2: float
    mold_areas_m2: tuple[tuple[int, float], ...]
    contact_gap_area_m2: float | None = None
    contact_area_m2: float | None = None

    @property
    def area_ratio(self) -> float | None:
        """``voxel_area_m2 / surface_area_m2``; ``None`` for a region without a known surface."""
        if self.surface_area_m2 is None or self.surface_area_m2 <= 0.0:
            return None
        return self.voxel_area_m2 / self.surface_area_m2

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the interface."""
        return {
            "material_id": self.material_id,
            "category": self.category.value,
            "voxel_area_m2": self.voxel_area_m2,
            "surface_area_m2": self.surface_area_m2,
            "surface_tolerance_m2": self.surface_tolerance_m2,
            "contact_gap_area_m2": self.contact_gap_area_m2,
            "area_ratio": self.area_ratio,
            "contact_area_m2": self.contact_area_m2,
            "mold_areas_m2": [
                {"material_id": number, "area_m2": area} for number, area in self.mold_areas_m2
            ],
        }


SidePairs = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
"""A value for the minimum and the maximum side of the x, y and z axes."""


@dataclass(frozen=True)
class OpenTop:
    """The open top of a metal body (module docstring, "Open tops").

    Attributes:
        name: Name of the body.
        material_id: Material ID of its cells.
        axis: Axis of the up direction (0 = x, 1 = y, 2 = z).
        upwards: Whether up is the positive direction of that axis.
        voxel_area_m2: Area of its cell faces towards the air.
        surface_area_m2: Area of the top on the surface mesh, seen from above.
    """

    name: str
    material_id: int
    axis: int
    upwards: bool
    voxel_area_m2: float
    surface_area_m2: float

    @property
    def area_ratio(self) -> float:
        """Voxel area over surface area."""
        return self.voxel_area_m2 / self.surface_area_m2

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "name": self.name,
            "material_id": self.material_id,
            "up": f"{'+' if self.upwards else '-'}{AXES[self.axis]}",
            "voxel_area_m2": self.voxel_area_m2,
            "surface_area_m2": self.surface_area_m2,
        }


@dataclass(frozen=True)
class CutFace:
    """The face of a metal body on a side of the box without sand (module docstring, "Cut faces").

    Attributes:
        name: Name of the body.
        material_id: Material ID of its cells.
        axis: Axis across the face (0 = x, 1 = y, 2 = z).
        at_maximum: Whether it is on the maximum side of that axis.
        voxel_area_m2: Area of its cell faces on the side of the box.
        surface_area_m2: Area of the face on the surface mesh.
    """

    name: str
    material_id: int
    axis: int
    at_maximum: bool
    voxel_area_m2: float
    surface_area_m2: float

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "name": self.name,
            "material_id": self.material_id,
            "side": _side_name(self.axis, self.at_maximum),
            "voxel_area_m2": self.voxel_area_m2,
            "surface_area_m2": self.surface_area_m2,
        }


def _side_name(axis: int, at_maximum: bool) -> str:
    return f"{AXES[axis]}_{'max' if at_maximum else 'min'}"


@dataclass(frozen=True)
class GeneratedMaterialDomain:
    """A generated domain with its input, its interface areas and its warnings.

    Attributes:
        domain: The grid of material IDs.
        sand_thickness_m: The sand thickness asked for, for the minimum and the maximum side
            of each axis.
        sand_cells: The sand in whole cells; the thickness used is this times the spacing. Above an
            open top it follows from ``mold_above_open_top_m`` when that is given.
        lattice_offset: Cell ``(i, j, k)`` of the lattice the domain was built on is cell
            ``(i, j, k) + lattice_offset`` of the domain.
        bodies: What became of each body, in the order given.
        interfaces: One entry per metal region, by material ID.
        unattributed_area_m2: Surface of the metal with no metal cell near it (a part the grid
            does not resolve); it belongs to no region. ``None`` when the surface areas are
            not known.
        max_cells: Cell limit used.
        warnings: Warnings (rule 11, module docstring).
        open_tops: The open tops, in the order of the bodies.
        cut_faces: The faces of the metal on the sides without sand, in the order of the bodies.
        mold_above_open_top_m: The height of the mold above the highest open top asked for; it
            replaces ``sand_thickness_m`` on that side. ``None`` when it was left out.
        metal_bodies: Names of the metal bodies in the order given. The first one is number 1 in
            ``body_ids``.
        body_ids: Which metal body each cell belongs to, read-only, on the box of the metal
            cells: the number of the body, or 0 in the mold. A cell where bodies overlap belongs
            to the body that got it (:attr:`BodyCells.cell_count`), so a body can have fewer
            cells here than its own volume holds. One byte per cell for up to 255 metal bodies,
            two or more above that. ``None`` with one metal body: all metal is its.
        body_ids_low: Cell of the domain where ``body_ids`` starts; (0, 0, 0) without it.
        contact_area: The factors of the contact conductance on curved and oblique walls. ``None``
            when the surface of the metal towards the mold is not known.
        metal_contents: How much metal the cells at the surface hold
            (:mod:`mrfoundry.mesh.metal_contents`). ``None`` unless it was asked for, and where it
            is not known.
    """

    domain: MaterialDomain
    sand_thickness_m: SidePairs
    sand_cells: tuple[tuple[int, int], tuple[int, int], tuple[int, int]]
    lattice_offset: tuple[int, int, int]
    bodies: tuple[BodyCells, ...]
    interfaces: tuple[MetalInterface, ...]
    unattributed_area_m2: float | None
    max_cells: int
    warnings: tuple[RuleWarning, ...] = ()
    open_tops: tuple[OpenTop, ...] = ()
    cut_faces: tuple[CutFace, ...] = ()
    mold_above_open_top_m: float | None = None
    metal_bodies: tuple[str, ...] = ()
    # Left out of == and hash(), which an array does not have.
    body_ids: NDArray[np.unsignedinteger[Any]] | None = field(default=None, compare=False)
    body_ids_low: tuple[int, int, int] = (0, 0, 0)
    contact_area: ContactAreaFactors | None = field(default=None, compare=False)
    metal_contents: MetalContents | None = field(default=None, compare=False)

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
            "open_tops": [top.to_provenance() for top in self.open_tops],
            "cut_faces": [face.to_provenance() for face in self.cut_faces],
            "mold_above_open_top_m": self.mold_above_open_top_m,
            "contact_area": None
            if self.contact_area is None
            else self.contact_area.to_provenance(),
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
        if self.metal_contents is not None:
            provenance["generation"]["metal_contents"] = self.metal_contents.to_provenance()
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
    if not all(math.isfinite(side) and side >= 0.0 for side in sides):
        raise ValueError(f"sand_thickness_m must be finite and not negative, got {value!r}")
    if not any(sides):
        raise ValueError(
            "sand_thickness_m is 0 on every side, but there must be a mold; 0 is only for a side "
            "where the model is cut at a plane of symmetry"
        )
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
    faces: NDArray[np.int64]
    """Triangles of the body's surface mesh, turned so that their normals point out of the
    material where the orientation is known."""

    @property
    def high(self) -> NDArray[np.int64]:
        """One past the last cell of the box."""
        return self.low + np.array(self.mask.shape, dtype=np.int64)


def _check_cell_limit(shape: Sequence[int], max_cells: int, what: str, remedy: str) -> None:
    cells = math.prod(shape)
    if cells > max_cells:
        raise CellLimitError(
            f"{what} would have {cells} cells, more than max_cells={max_cells}; use a coarser "
            f"spacing, {remedy} or raise max_cells"
        )


def _fill_body(
    body: DomainBody,
    lattice: _Lattice,
    max_cells: int,
    largest_coordinate_m: float,
    check_body_cells: Callable[[str, int], None] | None,
) -> _Fill:
    """Voxelize one body on the lattice and check that the grid resolves it.

    ``largest_coordinate_m`` is that of all bodies, so that bodies that touch agree on the cells
    whose centers lie on the plane of contact (:func:`~mrfoundry.mesh.voxelization.fill_material`).
    """
    try:
        require_watertight(body.surface_mesh)
    except OpenSurfaceError as error:
        raise OpenSurfaceError(f"body {body.name!r}: {error}") from None
    source = _FillSource.of(body.surface_mesh)
    low, shape = lattice.cells_around(body.surface_mesh.bounds_m)
    # The box of a body does not depend on the sand thickness.
    remedy = (
        "check the length unit of the body"
        if body.category.is_metal
        else "cut the body to the region around the casting"
    )
    _check_cell_limit(shape, max_cells, f"the box of body {body.name!r}", remedy)
    if check_body_cells is not None:
        check_body_cells(body.name, math.prod(shape))
    try:
        filled = source.fill(lattice.layout(low, shape), largest_coordinate_m)
        thin_section_m = MIN_VOXELS_ACROSS_WALL * filled.grid.max_spacing_m
        check = source.check(filled, thin_section_m)
    except NegativeMaterialError as error:
        raise NegativeMaterialError(f"body {body.name!r}: {error}") from None
    mask = filled.grid.mask
    first = np.array(low, dtype=np.int64)
    if mask.any():
        used = [np.flatnonzero(mask.any(axis=tuple({0, 1, 2} - {axis}))) for axis in range(3)]
        box = tuple(slice(int(u[0]), int(u[-1]) + 1) for u in used)
        first += np.array([s.start for s in box], dtype=np.int64)
        mask = mask[box].copy()
    else:
        mask = np.zeros((0, 0, 0), dtype=bool)
    faces = body.surface_mesh.faces
    weights = source.face_weights
    if weights is not None and np.any(weights < 0):
        # An inverted body: turned around, so that it is not taken for a void of another
        # body when the metal surfaces are joined.
        faces = np.where((weights < 0)[:, None], faces[:, ::-1], faces)
    return _Fill(first, mask, check, weights is not None, faces)


def _numbers(low: float, high: float) -> ValidityRange:
    """The range of a dimensionless number."""
    return ValidityRange(min=low, max=high, unit="1")


def _cells_text(count: int) -> str:
    return f"{count} cell" if count == 1 else f"{count} cells"


def _cut_by_the_box(
    fill: _Fill,
    cells: BodyCells,
    low: NDArray[np.int64],
    shape: Sequence[int],
    cut_sides: Sequence[tuple[int, bool]],
) -> int:
    """Cells of the body outside the box, without those behind a cut side: they belong to the
    other part of the model."""
    if not cut_sides or not cells.outside_count:
        return cells.outside_count
    first = np.zeros(3, dtype=np.int64)
    last = np.array(fill.mask.shape, dtype=np.int64)
    for axis, at_maximum in cut_sides:
        if at_maximum:
            last[axis] = np.clip(low[axis] + shape[axis] - fill.low[axis], 0, last[axis])
        else:
            first[axis] = np.clip(low[axis] - fill.low[axis], 0, last[axis])
    kept = fill.mask[tuple(slice(int(a), int(b)) for a, b in zip(first, last, strict=True))]
    return int(np.count_nonzero(kept)) - (cells.voxel_count - cells.outside_count)


def _body_warnings(
    body: DomainBody, fill: _Fill, cells: BodyCells, cut_off: int, finer_possible: bool
) -> list[RuleWarning]:
    """The warnings of one body (module docstring, "Warnings").

    ``cut_off`` is the number of its cells that the mold box cuts off (:func:`_cut_by_the_box`).
    Without ``finer_possible`` no warning advises a finer spacing.
    """
    name = f"body {body.name!r}"
    warnings: list[RuleWarning] = []
    if cells.voxel_count == 0:
        reason = "no voxel center lies inside it; the spacing is too coarse"
    elif cells.outside_count == cells.voxel_count:
        reason = (
            "it lies outside the box of the mold"
            if cut_off
            else "it lies behind the plane where the model is cut"
        )
    else:
        reason = "the bodies that come before it cover it"
    if cells.cell_count == 0:
        text = f"{name} has no cell in the domain: {reason}"
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=BODY_CELLS_QUANTITY,
                value=0.0,
                valid_range=_numbers(1.0, math.inf),
                message=text,
            )
        )
    elif cut_off and body.category is not MaterialCategory.SAND:
        text = (
            f"the domain cuts off {_cells_text(cut_off)} of the {cells.voxel_count} "
            f"cells of {name}, a {body.category.value}; give a larger sand thickness on that "
            "side, or a larger mold_above_open_top_m if that sets the height there"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=CUT_BODY_QUANTITY,
                value=float(cut_off),
                valid_range=_numbers(0.0, 0.0),
                message=text,
            )
        )
    if cells.disputed_count:
        text = (
            f"{_cells_text(cells.disputed_count)} of {name} also lie in a body of the same "
            "priority with another material, which was given earlier and keeps them; make the "
            "bodies not overlap"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=DISPUTED_CELLS_QUANTITY,
                value=float(cells.disputed_count),
                valid_range=_numbers(0.0, 0.0),
                message=text,
            )
        )
    if not fill.oriented:
        text = (
            f"the triangles of {name} are not consistently oriented: overlapping shells in it "
            "cancel out"
        )
        if body.category.is_metal:
            text += (
                ", and the surface of the metal towards the mold is not known, so a run does not "
                "correct the contact area of curved and oblique walls: their times can be too short"
            )
        text += "; repair the model in CAD"
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE, quantity=BODY_ORIENTATION_QUANTITY, message=text
            )
        )
    if cells.voxel_count:
        resolution = fill_check_warnings(fill.check, finer_possible=finer_possible)
        if fill.check.resolved:
            resolution += thin_section_warnings(fill.check, finer_possible=finer_possible)
        warnings += [w.model_copy(update={"message": f"{name}: {w.message}"}) for w in resolution]
    return warnings


def _checked_lattice(lattice: object) -> _Lattice:
    if not isinstance(lattice, VoxelGrid | GridLayout):
        hint = "; pass its .grid" if isinstance(lattice, GeneratedVoxelGrid) else ""
        raise TypeError(
            f"lattice must be a VoxelGrid or a GridLayout, got {type(lattice).__name__}{hint}"
        )
    return _Lattice(
        _triple(lattice.origin_m, "origin_m"),
        _checked_spacing(lattice.spacing_m),
        lattice.alignment,
    )


def generate_material_domain(
    bodies: Iterable[DomainBody],
    lattice: VoxelGrid | GridLayout,
    *,
    sand_thickness_m: ArrayLike,
    sand_material: str,
    open_tops: Collection[str] = (),
    up: ArrayLike | None = None,
    mold_above_open_top_m: float | None = None,
    max_cells: int = MAX_CELLS,
    finer_possible: bool = True,
    check_cell_count: Callable[[int], None] | None = None,
    check_body_cells: Callable[[str, int], None] | None = None,
    with_metal_contents: bool = False,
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
            0 on a side means that the model is cut there at a plane of symmetry.
        sand_material: The ``id`` text of the material of the filling sand.
        open_tops: Names of the metal bodies whose top is open to the air.
        up: The direction that is up, along an axis of the grid, of any length. Required with
            ``open_tops``; without them it is not used.
        mold_above_open_top_m: How far the mold stands above the highest open top, zero included.
            Left out, the sand thickness on that side sets the height of the mold.
        max_cells: Software limit on the number of cells of the domain; an integer.
        finer_possible: ``False`` when a cell limit set the spacing of ``lattice``: the warnings
            about how well it resolves the bodies then do not advise a finer one.
        check_cell_count: called with the number of cells of a domain within ``max_cells`` before
            its cells are filled, for example to refuse it for its memory; raises to stop.
        check_body_cells: called with the name of a body and the cells of its whole box, also of the
            part outside the domain, before the box is filled
            (:data:`~mrfoundry.mesh.generate.FILL_BYTES_PER_CELL`); raises to stop.
        with_metal_contents: also find out how much metal the cells at the surface hold
            (:mod:`mrfoundry.mesh.metal_contents`). A run of the workflow asks for it unless its
            inputs say otherwise.

    Returns:
        The domain with its bodies, interface areas and warnings.

    Raises:
        TypeError: If ``lattice`` is not a voxel grid or a layout, a thickness is not a real
            number or is a bool, or ``max_cells`` is not an integer or is a bool.
        OpenSurfaceError: If the surface of a body is not watertight.
        CellLimitError: If the domain, or the box of one body, exceeds ``max_cells``.
        ValueError: If there is no metal body, no metal cell, a name used twice, more than one
            alloy, more materials than IDs, or a thickness or a lattice that is not valid; or if
            an open top or a cut face cannot be one (module docstring, "Open tops" and "Cut
            faces").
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
    grid = _checked_lattice(lattice)
    opened = _checked_open_tops(given, open_tops)
    direction = _up_axis(up) if opened else None
    cut_sides = [
        (axis, at_maximum)
        for axis, pair in enumerate(thickness)
        for at_maximum, side in zip((False, True), pair, strict=True)
        if side == 0.0
    ]
    if direction in cut_sides:
        raise ValueError(
            f"the open top points to {_side_name(*direction)}, where the sand thickness is 0: a "
            "liquid surface is no plane of symmetry; if the mold ends level with the open top, "
            "keep the sand and set mold_above_open_top_m to 0"
        )
    mold_height = _checked_mold_height(mold_above_open_top_m, direction)
    table = MaterialTable.of(
        [(body.category, body.material) for body in given]
        + [(MaterialCategory.SAND, sand_material)]
    )

    # The metal first: its cells set the box.
    largest_m = max(max_abs_coordinate_m(body.surface_mesh.bounds_m) for body in given)
    metal = {
        index: _fill_body(body, grid, max_cells, largest_m, check_body_cells)
        for index, body in enumerate(given)
        if body.category.is_metal
    }
    with_cells = [fill for fill in metal.values() if fill.mask.size]
    if not with_cells:
        raise ValueError(
            "no voxel center lies inside the metal; the spacing is too coarse for its bodies"
        )
    metal_low = np.stack([fill.low for fill in with_cells]).min(axis=0)
    metal_high = np.stack([fill.high for fill in with_cells]).max(axis=0)
    sand = [
        [_cells_to_cover(side, h, 0.0) if side else 0 for side in pair]
        for pair, h in zip(thickness, grid.spacing_m, strict=True)
    ]
    if mold_height is not None and direction is not None:
        axis, upwards = direction
        sand[axis][int(upwards)] = _sand_above_metal(
            [
                (given[index].name, metal[index], index in opened)
                for index in sorted(
                    metal, key=lambda index: CATEGORY_PRIORITY[given[index].category]
                )
            ],
            direction,
            _cells_to_cover(mold_height, grid.spacing_m[axis], 0.0) if mold_height else 0,
        )
    # Python integers: the product of the shape cannot overflow before it is checked.
    low = [int(first) - before for first, (before, _) in zip(metal_low, sand, strict=True)]
    shape = [
        int(last) + after - first
        for last, (_, after), first in zip(metal_high, sand, low, strict=True)
    ]
    remedy = "less sand"
    if mold_height is not None:
        remedy = "less sand, a smaller mold_above_open_top_m (it is in meters)"
    _check_cell_limit(shape, max_cells, "the domain", remedy)
    if check_cell_count is not None:
        check_cell_count(math.prod(shape))

    layout = grid.layout(low, shape)
    ids = np.zeros(layout.shape, dtype=np.uint8)
    cells: dict[int, BodyCells] = {}
    warnings: dict[int, list[RuleWarning]] = {}
    # Only consistently oriented triangles tell the surface towards the mold from the faces
    # where bodies, or the shells of one body, touch.
    surface = _joined_surface([(given[index].surface_mesh, metal[index].faces) for index in metal])
    # The joined surface has no import of its own. The largest deflection holds for all bodies, so a
    # coarse one can hide a thin crossing in another one.
    deflection_m = max(
        (recorded_deflection_m(given[index].surface_mesh) for index in metal), default=0.0
    )
    gap_m = max((contact_gap_m(given[index].surface_mesh) for index in metal), default=0.0)
    surface_known = all(fill.oriented for fill in metal.values())
    tags: NDArray[np.unsignedinteger[Any]] | None = None
    if len(metal) > 1:
        tags = np.zeros(metal_high - metal_low + 2, dtype=np.min_scalar_type(len(metal)))
    tag_of = {index: tag for tag, index in enumerate(metal, start=1)}
    # The body that comes first takes its cells first; the others get what is left.
    tops: dict[int, _Top] = {}
    cuts: list[tuple[int, _Top]] = []
    reached: set[tuple[int, tuple[int, bool]]] = set()
    short_ends: dict[int, list[_ShortEnd]] = {}
    parts: dict[int, BodyPart] = {}
    lost: dict[int, int] = {}
    metal_ids = np.array(table.metal_ids)
    order = sorted(range(len(given)), key=lambda index: CATEGORY_PRIORITY[given[index].category])
    for index in order:
        body = given[index]
        fill = (
            metal.pop(index)
            if index in metal
            else _fill_body(body, grid, max_cells, largest_m, check_body_cells)
        )
        number = table.material_id(body.category, body.material)
        cells[index], free = _paint(ids, np.array(low, dtype=np.int64), body, fill, number, table)
        if tags is not None and index in tag_of:
            # A metal body lies inside the box of the metal, so nothing of it was cut off.
            at = fill.low - (metal_low - 1)
            region = tuple(slice(int(a), int(a) + n) for a, n in zip(at, free.shape, strict=True))
            tags[region][free] = tag_of[index]
        first_cell = np.maximum(fill.low, np.array(low, dtype=np.int64))
        if not body.category.is_metal:
            lost[index] = _cells_in(ids, np.array(low), fill, metal_ids)
        if body.category is not MaterialCategory.SAND:
            parts[index] = BodyPart(
                name=body.name,
                is_metal=body.category.is_metal,
                is_casting=body.category is MaterialCategory.CASTING,
                triangles_m=(body.surface_mesh.vertices_m[fill.faces] if fill.oriented else None),
                low=first_cell,
                cells=free,
            )
        cut_off = _cut_by_the_box(fill, cells[index], np.array(low), shape, cut_sides)
        warnings[index] = _body_warnings(body, fill, cells[index], cut_off, finer_possible)
        if mold_height is not None and not body.category.is_metal:
            for top in tops.values():
                top.check_not_under(fill)
        if index in opened:
            assert direction is not None
            tops[index] = _Top.of(body, fill, free, direction, grid, _OPEN_TOP)
        reached |= {
            (index, side) for side in cut_sides if _reaches(fill, side, metal_low, metal_high)
        }
        if body.category is not MaterialCategory.SAND:
            short_ends[index] = [
                end for side in cut_sides for end in _short_ends(fill, side, metal_low, metal_high)
            ]
        if index in tag_of and fill.mask.size:
            cuts += [
                (index, _Top.of(body, fill, free, side, grid, _cut_texts(*side)))
                for side in cut_sides
                if (index, side) in reached
            ]
    corner = np.array(low, dtype=np.int64)
    for top in tops.values():
        top.check_uncovered(ids, corner)
    together = _lost_cells_warnings({given[i].name: (n, cells[i]) for i, n in lost.items()})
    together += _contact_warnings(
        *check_contacts([parts[index] for index in sorted(parts)], grid.origin_m, grid.spacing_m),
        grid.spacing_m,
    )
    together += _level_warnings(
        [(top, parts[index]) for index, top in sorted(tops.items())],
        ids,
        corner,
        (metal_low, metal_high),
        metal_ids,
        grid.spacing_m,
    )
    del parts
    filling = table.material_id(MaterialCategory.SAND, sand_material)
    for start, stop in _slabs(layout.shape):
        slab = ids[start:stop]
        slab[slab == OUTSIDE_DOMAIN_ID] = filling
    sand_ids = {
        filling,
        *(
            cells[index].material_id
            for index, body in enumerate(given)
            if body.category is MaterialCategory.SAND
        ),
    }
    for index, warning in _short_of_the_cut(
        given,
        reached,
        short_ends,
        lambda end: end.beside_sand(ids, corner, sand_ids),
        cut_sides,
        grid,
        finer_possible,
    ):
        warnings[index].append(warning)
    for top in tops.values():
        top.open(ids, corner)
    ids.flags.writeable = False
    domain = MaterialDomain(ids, layout.origin_m, layout.spacing_m, table, grid.alignment)

    open_faces = tuple(
        tops[index].record(cells[index].material_id, grid.spacing_m) for index in sorted(tops)
    )
    _check_no_other_open_metal(domain, tops.values(), corner)
    cut_faces = tuple(
        cut.record_cut(cells[index].material_id, grid.spacing_m)
        for index, cut in sorted(cuts, key=lambda item: item[0])
    )

    around_metal = _with_one_layer(ids, metal_low - corner, metal_high - corner)
    border = _MetalBorder.of(around_metal, tags, table.metal_ids, layout.spacing_m)
    body_ids: NDArray[np.unsignedinteger[Any]] | None = None
    if tags is not None:
        body_ids = tags[1:-1, 1:-1, 1:-1].copy()  # without the layer that the border needs
        body_ids.flags.writeable = False
    del tags
    attribution: SurfaceAttribution | None = None
    contact_area: ContactAreaFactors | None = None
    if surface_known:
        attribution = _attribute_metal(
            around_metal,
            table,
            grid.layout([int(a) - 1 for a in metal_low], around_metal.shape),
            surface,
            deflection_m,
            gap_m,
        )
        attribution = _without_faces(attribution, (*open_faces, *cut_faces))
        contact_area = contact_area_factors(
            ids,
            table.metal_ids,
            layout.origin_m,
            layout.spacing_m,
            surface,
            mirrored=cut_sides,
            deflection_m=deflection_m,
        )
    contents: MetalContents | None = None
    if with_metal_contents and surface_known:
        # The box of the metal cells and one layer, or more where a thin part of the model reaches
        # farther without a cell.
        ends = (surface.bounds_m - np.array(grid.origin_m)) / np.array(grid.spacing_m)
        begin = np.minimum(np.floor(ends[0]).astype(np.int64), metal_low - 1)
        end = np.maximum(np.ceil(ends[1]).astype(np.int64), metal_high + 1)
        around = [
            (int(a), int(b))
            for a, b in zip(metal_low - 1 - begin, end - metal_high - 1, strict=True)
        ]
        below = begin - corner
        box_shape = [int(n) for n in end - begin]
        # A thin part far away could make the box too large to go through.
        if math.prod(box_shape) <= max_cells + around_metal.size:
            contents = metal_contents(
                np.pad(around_metal, around) if any(map(any, around)) else around_metal,
                table.metal_ids,
                grid.layout([int(a) for a in begin], box_shape),
                surface,
                box_low=(int(below[0]), int(below[1]), int(below[2])),
                shape=layout.shape,
            )
    interfaces = _metal_interfaces(domain, attribution, border, contact_area)
    domain_warnings = _contact_area_warnings(interfaces, finer_possible)
    if with_metal_contents:
        domain_warnings += _metal_contents_warnings(contents, domain, finer_possible)
    domain_warnings += [
        _open_top_warning(top, finer_possible)
        for top in open_faces
        if abs(top.area_ratio - 1.0) > INTERFACE_AREA_RTOL
    ]
    bounds = np.stack([body.surface_mesh.bounds_m for body in given])
    band = _coordinate_band_warning(bounds, grid.spacing_m)
    if band is not None:
        domain_warnings.append(band)
    coarse = None if attribution is None else coarse_samples_warning(attribution)
    if coarse is not None:
        domain_warnings.append(coarse)
    (xa, xb), (ya, yb), (za, zb) = sand
    return GeneratedMaterialDomain(
        domain=domain,
        sand_thickness_m=thickness,
        sand_cells=((xa, xb), (ya, yb), (za, zb)),
        lattice_offset=(-low[0], -low[1], -low[2]),
        bodies=tuple(cells[index] for index in range(len(given))),
        interfaces=interfaces,
        unattributed_area_m2=None if attribution is None else attribution.unattributed_area_m2,
        max_cells=max_cells,
        warnings=(
            *(warning for index in range(len(given)) for warning in warnings[index]),
            *together,
            *domain_warnings,
        ),
        open_tops=open_faces,
        cut_faces=cut_faces,
        mold_above_open_top_m=mold_height,
        metal_bodies=tuple(given[index].name for index in tag_of),
        body_ids=body_ids,
        body_ids_low=(0, 0, 0) if body_ids is None else (xa, ya, za),
        contact_area=contact_area,
        metal_contents=contents,
    )


def _cells_in(
    ids: NDArray[np.uint8], low: NDArray[np.int64], fill: _Fill, wanted: NDArray[np.int64]
) -> int:
    """Cells of a body that hold one of the IDs ``wanted``; ``ids`` starts at ``low``."""
    start = np.clip(fill.low - low, 0, ids.shape)
    stop = np.clip(fill.high - low, start, ids.shape)
    region = ids[tuple(slice(int(a), int(b)) for a, b in zip(start, stop, strict=True))]
    at = start - (fill.low - low)
    mask = fill.mask[
        tuple(slice(int(a), int(a) + n) for a, n in zip(at, region.shape, strict=True))
    ]
    return int(np.count_nonzero(np.isin(region[mask], wanted)))


def _lost_cells_warnings(lost: Mapping[str, tuple[int, BodyCells]]) -> list[RuleWarning]:
    """One warning for all mold bodies that lose more than a few cells to metal."""
    shares = {
        name: (count, count / body.voxel_count)
        for name, (count, body) in lost.items()
        if body.cell_count and count > MAX_LOST_CELLS_SHARE * body.voxel_count
    }
    if not shares:
        return []
    found = ", ".join(
        f"{name!r} ({count} of {lost[name][1].voxel_count} cells, {100.0 * share:.3g} %)"
        for name, (count, share) in shares.items()
    )
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=LOST_CELLS_QUANTITY,
            value=max(share for _, share in shares.values()),
            valid_range=_numbers(0.0, MAX_LOST_CELLS_SHARE),
            message=f"metal keeps the cells where these mold bodies overlap it: {found}. This is "
            "right for a body drawn around the metal, such as a sleeve given as a full cylinder. "
            "But a core needs its hole in the casting, and a chill must not reach into the metal",
        )
    ]


def _contact_warnings(
    gaps: Sequence[PairGap], alone: Sequence[str], spacing_m: tuple[float, float, float]
) -> list[RuleWarning]:
    """One warning per kind: gaps opened, gaps closed, bodies without contact with metal."""

    def listed(opened: bool) -> tuple[int, str]:
        pairs = [gap for gap in gaps if gap.opened == opened]
        return len(pairs), ", ".join(
            f"{gap.names[0]!r} and {gap.names[1]!r} (gap {1000.0 * gap.gap_m:.3g} mm on "
            f"{1e4 * gap.area_m2:.3g} of {1e4 * gap.facing_area_m2:.3g} cm2)"
            for gap in pairs
        )

    warnings: list[RuleWarning] = []
    count, pairs = listed(True)
    if count:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=BODY_GAP_OPENED_QUANTITY,
                value=float(count),
                valid_range=_numbers(0.0, 0.0),
                message="on the grid there is mold between bodies that touch or almost touch in "
                f"the model: {pairs}. Less heat then flows between them than through a contact. If "
                "they are meant to touch, make them touch in the model, at best on a face of "
                "the grid. If a round body is meant to be sunk into the other one by less than "
                "about three voxels, ignore this",
            )
        )
    count, pairs = listed(False)
    if count:
        edges = [f"{1000.0 * h:.3g}" for h in spacing_m]
        voxel = edges[0] if len(set(edges)) == 1 else " x ".join(edges)
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=BODY_GAP_CLOSED_QUANTITY,
                value=float(count),
                valid_range=_numbers(0.0, 0.0),
                message="bodies touch on the grid although the model has a gap narrower than a "
                f"voxel ({voxel} mm) between them: {pairs}. The simulation treats them as joined, "
                "two bodies of metal as one piece of metal, and heat flows between them as if "
                "there were no gap. If they are meant to touch, close the gap in the model. If the "
                "gap is meant, only voxels smaller than the gap are sure to show it. If a round "
                "body is meant to be sunk into the other one by less than about three voxels, "
                "ignore this",
            )
        )
    if alone:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=BODY_WITHOUT_METAL_QUANTITY,
                value=float(len(alone)),
                valid_range=_numbers(0.0, 0.0),
                message="on the grid these bodies have no contact with the casting: "
                f"{', '.join(repr(name) for name in alone)}. Check their position and the length "
                "unit",
            )
        )
    return warnings


def _level_warnings(
    tops: Sequence[tuple[_Top, BodyPart]],
    ids: NDArray[np.uint8],
    corner: NDArray[np.int64],
    metal_box: tuple[NDArray[np.int64], NDArray[np.int64]],
    metal_ids: NDArray[np.int64],
    spacing_m: tuple[float, float, float],
) -> list[RuleWarning]:
    """Lower tops of the open bodies, and metal above their levels; one warning for each kind."""
    lower: list[str] = []
    higher: list[str] = []
    lower_cells = 0
    most_layers = 0
    is_metal = np.zeros(MAX_MATERIAL_ID + 1, dtype=bool)
    is_metal[metal_ids] = True
    box_low, box_high = metal_box
    metal_view = ids[
        tuple(
            slice(int(a), int(b)) for a, b in zip(box_low - corner, box_high - corner, strict=True)
        )
    ]
    for top, part in tops:
        axis, h = top.axis, spacing_m[top.axis]
        # The mold can end level with the top: outside the box there is no metal.
        first = part.low - corner
        first[axis] += 1 if top.upwards else -1
        start = np.maximum(first, 0)
        stop = np.minimum(first + part.cells.shape, ids.shape)
        covered = np.zeros(part.cells.shape, dtype=bool)
        covered[tuple(map(slice, start - first, stop - first))] = is_metal[
            ids[tuple(map(slice, start, stop))]
        ]
        found = second_tops(part.cells, covered, axis, top.upwards)
        if found:
            face_m2 = math.prod(spacing_m) / h
            lower_cells += sum(count for _, count in found)
            lower.append(
                f"{top.name!r} ("
                + ", ".join(
                    f"{1e4 * count * face_m2:.3g} cm2 about {1000.0 * depth * h:.3g} mm lower"
                    for depth, count in found
                )
                + ")"
            )
        seed = top.low + np.argwhere(top.columns)[0] - box_low
        seed[axis] = top.layer - box_low[axis]
        layers = metal_above(
            is_metal[metal_view], seed.tolist(), axis, top.upwards, int(seed[axis])
        )
        if layers:
            most_layers = max(most_layers, layers)
            higher.append(f"{top.name!r} (up to about {1000.0 * layers * h:.3g} mm higher)")
    warnings: list[RuleWarning] = []
    if lower:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=SECOND_TOP_QUANTITY,
                value=float(lower_cells),
                valid_range=_numbers(0.0, 0.0),
                message="only the highest top of a body is open; these bodies have lower ones with "
                f"mold above them: {', '.join(lower)}. If they belong to two "
                "risers, give each as a body of its own",
            )
        )
    if higher:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=METAL_ABOVE_TOP_QUANTITY,
                value=float(most_layers),
                valid_range=_numbers(0.0, 0.0),
                message="metal that is connected to an open top stands above its level, where the "
                f"liquid would run out: {', '.join(higher)}. Check the model and the direction up",
            )
        )
    return warnings


def _with_one_layer(
    ids: NDArray[np.uint8], low: NDArray[np.int64], high: NDArray[np.int64]
) -> NDArray[np.uint8]:
    """The cells from ``low`` to ``high`` with one layer around them: the interface needs no more.

    A view, or on a side of the box without mold a copy with a layer of
    :data:`OUTSIDE_DOMAIN_ID`. The border of two metal bodies on a cut face then counts as border
    too, as it must: the split of the cut face between them is as uncertain there.
    """
    shape = np.array(ids.shape, dtype=np.int64)
    start, stop = np.maximum(low - 1, 0), np.minimum(high + 1, shape)
    view = ids[tuple(slice(int(a), int(b)) for a, b in zip(start, stop, strict=True))]
    missing = np.stack([start - (low - 1), high + 1 - stop], axis=1)
    if not missing.any():
        return view
    return np.pad(view, missing, constant_values=OUTSIDE_DOMAIN_ID)


def _reaches(
    fill: _Fill, side: tuple[int, bool], low: NDArray[np.int64], high: NDArray[np.int64]
) -> bool:
    """Whether the body has a cell in the last layer of metal cells on this side."""
    axis, at_maximum = side
    last = int(high[axis]) - 1 if at_maximum else int(low[axis])
    if not fill.mask.size or not fill.low[axis] <= last < fill.high[axis]:
        return False
    return bool(np.take(fill.mask, last - int(fill.low[axis]), axis=axis).any())


@dataclass(frozen=True, eq=False)
class _ShortEnd:
    """Where parts of a body end some layers of cells before a cut side."""

    side: tuple[int, bool]
    layers: int
    cells: NDArray[np.int64]
    """Lattice indices (n, 3) of the cells in the layer where the parts end."""

    def beside_sand(
        self, ids: NDArray[np.uint8], corner: NDArray[np.int64], sand_ids: Collection[int]
    ) -> bool:
        """Whether a column of cells from an end to the side holds nothing but sand."""
        axis, at_maximum = self.side
        cells = self.cells - corner
        cells = cells[np.all((cells >= 0) & (cells < ids.shape), axis=1)]
        only_sand = np.ones(len(cells), dtype=np.bool_)
        for _ in range(self.layers):
            cells[:, axis] += 1 if at_maximum else -1
            only_sand &= np.isin(ids[cells[:, 0], cells[:, 1], cells[:, 2]], list(sand_ids))
        return bool(only_sand.any())


def _short_ends(
    fill: _Fill, side: tuple[int, bool], low: NDArray[np.int64], high: NDArray[np.int64]
) -> list[_ShortEnd]:
    """The ends of parts of the body at most :data:`CUT_GAP_LAYERS` layers before a cut side.

    A part is what hangs together across the axis in one layer. It ends there when the next layer
    has no cell of the body beside it, so one of two feet counts, but not a step in one face.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    axis, at_maximum = side
    last = int(high[axis]) - 1 if at_maximum else int(low[axis])
    around = np.ones((3, 3))

    def layer(short_by: int) -> tuple[int, NDArray[np.bool_]] | None:
        index = last - short_by if at_maximum else last + short_by
        if not fill.mask.size or not fill.low[axis] <= index < fill.high[axis]:
            return None
        return index, np.take(fill.mask, index - int(fill.low[axis]), axis=axis)

    ends: list[_ShortEnd] = []
    for short_by in range(1, CUT_GAP_LAYERS + 1):
        here, beyond = layer(short_by), layer(short_by - 1)
        if here is None:
            continue
        index, mask = here
        parts, _ = ndimage.label(mask, around)
        ended = mask
        if beyond is not None:
            # One cell wider, because a thin foot can lean by its thickness from layer to layer.
            beside = ndimage.binary_dilation(beyond[1], around)
            ended = mask & ~np.isin(parts, np.unique(parts[beside & mask]))
        if ended.any():
            across = np.argwhere(ended) + np.delete(fill.low, axis)
            ends.append(_ShortEnd(side, short_by, np.insert(across, axis, index, axis=1)))
    return ends


def _short_of_the_cut(
    bodies: Sequence[DomainBody],
    reached: Collection[tuple[int, tuple[int, bool]]],
    ends: Mapping[int, Sequence[_ShortEnd]],
    beside_sand: Callable[[_ShortEnd], bool],
    sides: Sequence[tuple[int, bool]],
    lattice: _Lattice,
    finer_possible: bool,
) -> Iterator[tuple[int, RuleWarning]]:
    """The warnings about bodies that seem to be cut, or not cut, at another plane than the rest.

    ``reached`` names the bodies with a cell in the last layer of a side.
    """
    for side in sides:
        axis, at_maximum = side
        sign = 1.0 if at_maximum else -1.0
        heights = [sign * body.surface_mesh.vertices_m[:, axis] for body in bodies]
        cut = [
            i for i, body in enumerate(bodies) if body.category.is_metal and (i, side) in reached
        ]
        plane_m = max(float(heights[index].max()) for index in cut)
        where = _side_name(axis, at_maximum)
        for index, body in enumerate(bodies):
            if body.category is MaterialCategory.SAND:
                continue
            short = [end for end in ends[index] if end.side == side]
            layers = min((end.layers for end in short if beside_sand(end)), default=0)
            if layers:
                yield index, _cut_gap_warning(body.name, layers, where)
            end_m = float(heights[index].max())
            if (index, side) in reached:
                continue
            # Not a chill of the other half that touches the plane.
            tolerance_m = CUT_PLANE_TOLERANCE_VOXELS * lattice.spacing_m[axis]
            begins_before = float(heights[index].min()) < plane_m - tolerance_m
            if not short and begins_before and plane_m - end_m < lattice.spacing_m[axis]:
                yield index, _thin_end_warning(body.name, where, finer_possible)
            # A whole body is cut nowhere, so it is the only one that ends at the side.
            if (
                body.category.is_metal
                and len(cut) == 1
                and _has_flat_end(body, heights[index], lattice, axis)
                and _can_be_whole(bodies[cut[0]], sign * end_m, lattice, axis)
            ):
                yield index, _whole_body_warning(body.name, bodies[cut[0]].name, where)


def _cut_gap_warning(name: str, layers: int, where: str) -> RuleWarning:
    count = "one layer" if layers == 1 else f"{layers} layers"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=CUT_GAP_QUANTITY,
        value=float(layers),
        valid_range=_numbers(CUT_GAP_LAYERS + 1.0, math.inf),
        message=(
            f"body {name!r}, or a part of it, ends {count} of cells before the cut on {where}, "
            "with mold between them. If it is cut at the same plane as the other bodies, make the "
            "faces of the cut lie in one plane"
        ),
    )


def _thin_end_warning(name: str, where: str, finer_possible: bool) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=THIN_CUT_END_QUANTITY,
        message=(
            f"body {name!r} is too thin for the grid at the cut on {where}: it has no cell there"
            + (". Use a finer grid" if finer_possible else "")
        ),
    )


def _whole_body_warning(name: str, whole: str, where: str) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=WHOLE_BODY_QUANTITY,
        message=(
            f"the sand thickness on {where} is 0, where body {whole!r} ends, but body {name!r} "
            f"ends with a flat face at the middle of {whole!r}. If that face is the plane of "
            f"symmetry, the calculated times are wrong: cut {whole!r} there too. If it is not, "
            "ignore this warning"
        ),
    )


def _has_flat_end(
    body: DomainBody, heights: NDArray[np.float64], lattice: _Lattice, axis: int
) -> bool:
    """Whether the body ends with a face across the axis, and not with an edge or a point."""
    tolerance_m = CUT_PLANE_TOLERANCE_VOXELS * lattice.spacing_m[axis]
    at_end = heights >= float(heights.max()) - tolerance_m
    faces = body.surface_mesh.faces
    corners = body.surface_mesh.vertices_m[faces[at_end[faces].all(axis=1)]]
    across = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])[:, axis]
    return bool(np.any(across != 0.0))


def _can_be_whole(body: DomainBody, plane_m: float, lattice: _Lattice, axis: int) -> bool:
    """Whether the body can be its own mirror image: the middle and the centroid at the plane."""
    tolerance_m = CUT_PLANE_TOLERANCE_VOXELS * lattice.spacing_m[axis]
    low_m, high_m = body.surface_mesh.bounds_m[:, axis]
    if abs(0.5 * (low_m + high_m) - plane_m) > tolerance_m:
        return False
    # The body as tetrahedra between its triangles and its middle.
    corners = body.surface_mesh.vertices_m - body.surface_mesh.bounds_m.mean(axis=0)
    a, b, c = np.moveaxis(corners[body.surface_mesh.faces], 1, 0)
    volumes = np.einsum("ij,ij->i", a, np.cross(b, c))
    moment = float(volumes @ (a + b + c)[:, axis]) / 4.0
    return abs(moment) <= tolerance_m * abs(float(volumes.sum()))


def _checked_open_tops(bodies: Sequence[DomainBody], names: Collection[str]) -> frozenset[int]:
    """Indices of the bodies with an open top."""
    if isinstance(names, str):
        raise TypeError("open_tops must be a collection of body names, not a string")
    names = tuple(names)
    index = {body.name: number for number, body in enumerate(bodies)}
    for name in names:
        if name not in index:
            raise ValueError(f"open_tops names {name!r}, which is not a body: {list(index)}")
        category = bodies[index[name]].category
        if not category.is_metal:
            raise ValueError(f"only metal has an open top, but {name!r} is a {category.value}")
    return frozenset(index[name] for name in names)


def _up_axis(up: ArrayLike | None) -> tuple[int, bool]:
    """The axis that is up, and whether up is its positive direction."""
    if up is None:
        raise ValueError("open_tops needs up, the direction that is up; there is no default")
    array = np.asarray(up, dtype=object)
    if array.shape != (3,):
        raise ValueError(f"up must be a vector (x, y, z), got the shape {array.shape}")
    vector = np.array([_real_as_float(value, "up") for value in array])
    largest = float(np.max(np.abs(vector)))
    if not math.isfinite(largest) or largest == 0.0:
        raise ValueError(f"up must be a finite vector other than zero, got {vector.tolist()}")
    axis = int(np.argmax(np.abs(vector)))
    across = np.delete(vector, axis) / largest
    if np.any(np.abs(across) > INTERFACE_AREA_RTOL):
        raise ValueError(
            f"up must lie along an axis of the grid for an open top, got {vector.tolist()}: on an "
            "oblique liquid level the cells form a staircase. Turn the model first"
        )
    return axis, bool(vector[axis] > 0.0)


def fitting_spacing_m(
    bodies: Sequence[DomainBody],
    casting_bounds_m: NDArray[np.float64],
    *,
    sand_thickness_m: ArrayLike,
    open_tops: Collection[str] = (),
    up: ArrayLike | None = None,
    mold_above_open_top_m: float | None = None,
    max_cells: int = MAX_CELLS,
) -> float | None:
    """The finest voxel size with which :func:`generate_material_domain` stays in ``max_cells``.

    It is calculated from the boxes of the bodies, without a grid: the largest of the domain, the
    grid of the casting with its empty layers and the box of each body has at most ``max_cells``
    cells. Where a body does not end on a voxel face, its cells are rounded up, so a size a little
    finer than this one can fit too. It is rounded up to three digits.

    Args:
        bodies: As for :func:`generate_material_domain`.
        casting_bounds_m: The box whose sides the voxel faces lie on.
        sand_thickness_m: As for :func:`generate_material_domain`.
        open_tops: As for :func:`generate_material_domain`.
        up: As for :func:`generate_material_domain`.
        mold_above_open_top_m: As for :func:`generate_material_domain`.
        max_cells: As for :func:`generate_material_domain`.

    Returns:
        The voxel size in m, or ``None`` if none fits.

    Raises:
        TypeError: As :func:`generate_material_domain`, for these arguments.
        ValueError: As :func:`generate_material_domain`, for these arguments.
    """
    max_cells = _integer(max_cells, "max_cells")
    sides = np.array(_sand_thickness(sand_thickness_m))
    opened = _checked_open_tops(bodies, open_tops)
    direction = _up_axis(up) if opened else None
    above = _checked_mold_height(mold_above_open_top_m, direction)
    boxes = np.stack([body.surface_mesh.bounds_m for body in bodies])
    metal = boxes[[body.category.is_metal for body in bodies]]
    low, high = metal[:, 0].min(axis=0), metal[:, 1].max(axis=0)
    size = casting_bounds_m[1] - casting_bounds_m[0]
    # The voxel faces lie on the box of the casting; other bodies can begin and end inside a voxel.
    beyond = (low < casting_bounds_m[0]) | (high > casting_bounds_m[1])

    def covering(extent_m: NDArray[np.float64], edges_m: NDArray[np.float64]) -> Any:
        return np.ceil(extent_m / edges_m * (1.0 - COUNT_RTOL))

    def largest_cells(spacing_m: float) -> int:
        # The layout shortens the voxels until a whole number of them spans the casting.
        edges = size / covering(size, np.full(3, spacing_m))
        sand = covering(sides, edges[:, None])
        if above is not None and direction is not None:
            axis, upwards = direction
            tops = [boxes[index][int(upwards), axis] for index in opened]
            highest = high[axis] if upwards else -low[axis]
            depth = highest - max(top if upwards else -top for top in tops)
            covered = math.floor(depth / edges[axis]) - 1 if depth > 0.0 else 0
            sand[axis, int(upwards)] = max(
                0.0, float(covering(np.array(above), edges[axis])) - covered
            )
        shapes = [covering(high - low, edges) + beyond + sand.sum(axis=1)]
        # An empty layer on each side, and one cell more where an end lies in or on the border of
        # the next voxel. The grid of the casting has only the two layers.
        shapes += [covering(box[1] - box[0], edges) + 4 for box in boxes]
        return max(math.prod(int(count) for count in shape) for shape in shapes)

    coarse = float(np.max(high - low + sides.sum(axis=1)))
    if largest_cells(coarse) > max_cells:
        return None
    fine = coarse / max_cells
    while coarse / fine > 1.0 + _FITTING_SPACING_RTOL:
        middle = math.sqrt(fine * coarse)
        fine, coarse = (fine, middle) if largest_cells(middle) <= max_cells else (middle, coarse)
    return float(Context(prec=3, rounding=ROUND_UP).create_decimal(repr(coarse)))


def _checked_mold_height(value: float | None, up: tuple[int, bool] | None) -> float | None:
    if value is None:
        return None
    height = _real_as_float(value, "mold_above_open_top_m")
    if not (math.isfinite(height) and height >= 0.0):
        raise ValueError(f"mold_above_open_top_m must be finite and not negative, got {value!r}")
    if up is None:
        raise ValueError("mold_above_open_top_m needs a body with an open top; open_tops is empty")
    return height


def _sand_above_metal(
    metal: Sequence[tuple[str, _Fill, bool]], up: tuple[int, bool], above: int
) -> int:
    """Cells of sand above all metal when the mold ends ``above`` cells over the highest open top.

    ``metal`` gives the name and the cells of each metal body and whether its top is open, the body
    that keeps a shared cell first. Metal without an open top needs a cell of mold above it, unless
    the cells there belong to another body.
    """
    axis, upwards = up
    filled = [entry for entry in metal if entry[1].mask.size]
    heights = [int(fill.high[axis]) if upwards else -int(fill.low[axis]) for _, fill, _ in filled]
    levels = [height for height, (_, _, is_open) in zip(heights, filled, strict=True) if is_open]
    if not levels:
        return above  # an open body without a cell: an error with its own text follows
    end = max(levels) + above
    bare: list[str] = []
    for index, (name, fill, is_open) in enumerate(filled):
        if is_open or heights[index] < end:
            continue
        top = np.argwhere(fill.mask) + fill.low
        # The cells of the last layer of the mold and those above it.
        top = top[top[:, axis] >= end - 1 if upwards else top[:, axis] <= -end]
        for _, other, _ in filled[:index]:
            top = top[~_holds(other, top)]
        if len(top):
            bare.append(repr(name))
    if bare:
        raise ValueError(
            f"the mold ends {_cells_text(above)} above the highest open top, but the metal of "
            f"{', '.join(bare)} reaches that height without an open top; it needs mold above it, "
            "so give a larger mold_above_open_top_m, open the top of that body as well, or use a "
            "finer grid if the metal is only a little below the end of the mold"
        )
    return end - max(heights)


def _holds(fill: _Fill, cells: NDArray[np.int64]) -> NDArray[np.bool_]:
    """Which of the lattice cells (n, 3) the body has."""
    at = cells - fill.low
    held = np.all((at >= 0) & (at < fill.mask.shape), axis=1)
    held[held] = fill.mask[tuple(at[held].T)]
    return held


@dataclass(frozen=True)
class _FaceTexts:
    """What the errors call a flat face at the end of a body, and what to do about it."""

    face: str
    not_flat: str
    remedy: str


_OPEN_TOP: Final = _FaceTexts(
    face="open top",
    not_flat="is not flat across the up direction, so it cannot be the open surface of a liquid",
    remedy="cut the body at the level of the metal",
)


def _cut_texts(axis: int, at_maximum: bool) -> _FaceTexts:
    side = _side_name(axis, at_maximum)
    return _FaceTexts(
        face=f"cut face on {side}",
        not_flat=(
            f"is not flat across {AXES[axis]}, so the model is not cut there, but the sand "
            f"thickness on {side} is 0; or the body widens too steeply from that face for this grid"
        ),
        remedy="cut all metal bodies at the plane of symmetry, or give that side sand",
    )


@dataclass(frozen=True)
class _Top:
    """The last layer of cells of a body towards its open top, or towards a cut side.

    "Up" is then the direction out of the box.
    """

    name: str
    axis: int
    upwards: bool
    layer: int
    """Its index on the lattice, along the axis."""
    low: NDArray[np.int64]
    """First lattice cell of ``columns``."""
    columns: NDArray[np.bool_]
    """The cells of the layer, with length 1 along the axis."""
    surface_area_m2: float

    @classmethod
    def of(
        cls,
        body: DomainBody,
        fill: _Fill,
        free: NDArray[np.bool_],
        direction: tuple[int, bool],
        lattice: _Lattice,
        texts: _FaceTexts,
    ) -> _Top:
        """``free`` marks the cells the body got, in the box of its fill."""
        axis, upwards = direction
        if not fill.mask.size:
            raise ValueError(
                f"body {body.name!r} has no cell, so it can have no {texts.face}; the grid is too "
                "coarse for it"
            )
        last = fill.mask.shape[axis] - 1 if upwards else 0
        at = tuple(slice(last, last + 1) if a == axis else slice(None) for a in range(3))
        columns = fill.mask[at]
        if np.any(columns & ~free[at]):
            raise ValueError(
                f"another metal body holds part of the {texts.face} of {body.name!r}; join the "
                "two into one body, or cut away the part where they overlap"
            )
        layer = int(fill.low[axis]) + last
        area = _top_area_m2(body, fill, columns, layer, direction, lattice, texts)
        return cls(body.name, axis, upwards, layer, fill.low, columns, area)

    def layers(self, ids: NDArray[np.uint8], low: NDArray[np.int64]) -> Iterator[NDArray[np.uint8]]:
        """The layers of cells above the top in ``ids``, as views, on the box of ``columns``.

        ``ids`` starts at the lattice cell ``low``.
        """
        start = self.low - low
        box = [slice(int(a), int(a) + n) for a, n in zip(start, self.columns.shape, strict=True)]
        layer = self.layer - int(low[self.axis])
        above = range(layer + 1, ids.shape[self.axis]) if self.upwards else range(layer)
        for index in above:
            box[self.axis] = slice(index, index + 1)
            yield ids[box[0], box[1], box[2]]

    def check_uncovered(self, ids: NDArray[np.uint8], low: NDArray[np.int64]) -> None:
        """No body may lie above the top; ``ids`` does not hold the filling sand yet."""
        if any(np.any(cells[self.columns] != OUTSIDE_DOMAIN_ID) for cells in self.layers(ids, low)):
            raise _covered(self.name)

    def check_not_under(self, fill: _Fill) -> None:
        """The same for one body, also where the mold ends below it."""
        if not fill.mask.size:
            return
        first = self.layer + 1 - int(fill.low[self.axis])
        beyond = slice(max(first, 0), None) if self.upwards else slice(None, max(first - 1, 0))
        above = np.moveaxis(fill.mask, self.axis, 0)[beyond].any(axis=0)
        columns = np.moveaxis(self.columns, self.axis, 0)[0]
        ours, theirs = np.delete(self.low, self.axis), np.delete(fill.low, self.axis)
        start = np.maximum(ours, theirs)
        stop = np.minimum(ours + columns.shape, theirs + above.shape)
        if np.any(start >= stop):
            return
        a, b = (
            cells[tuple(slice(int(i), int(j)) for i, j in zip(start - at, stop - at, strict=True))]
            for cells, at in ((columns, ours), (above, theirs))
        )
        if np.any(a & b):
            raise _covered(self.name)

    def open(self, ids: NDArray[np.uint8], low: NDArray[np.int64]) -> None:
        """Take the cells above the top out of the domain."""
        for cells in self.layers(ids, low):
            cells[self.columns] = OUTSIDE_DOMAIN_ID

    def _voxel_area_m2(self, spacing_m: tuple[float, float, float]) -> float:
        face_m2 = math.prod(h for a, h in enumerate(spacing_m) if a != self.axis)
        return int(np.count_nonzero(self.columns)) * face_m2

    def record(self, material_id: int, spacing_m: tuple[float, float, float]) -> OpenTop:
        return OpenTop(
            name=self.name,
            material_id=material_id,
            axis=self.axis,
            upwards=self.upwards,
            voxel_area_m2=self._voxel_area_m2(spacing_m),
            surface_area_m2=self.surface_area_m2,
        )

    def record_cut(self, material_id: int, spacing_m: tuple[float, float, float]) -> CutFace:
        return CutFace(
            name=self.name,
            material_id=material_id,
            axis=self.axis,
            at_maximum=self.upwards,
            voxel_area_m2=self._voxel_area_m2(spacing_m),
            surface_area_m2=self.surface_area_m2,
        )


def _covered(name: str) -> ValueError:
    return ValueError(
        f"another body lies above the open top of {name!r}; a covered top is not open"
    )


def _top_area_m2(
    body: DomainBody,
    fill: _Fill,
    columns: NDArray[np.bool_],
    layer: int,
    direction: tuple[int, bool],
    lattice: _Lattice,
    texts: _FaceTexts,
) -> float:
    """Area of the top on the surface mesh, seen from above, after the check that it is one
    (module docstring).

    ``columns`` are the cells of the highest ``layer`` of the lattice, on the box of ``fill``.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    axis, upwards = direction
    sign = 1.0 if upwards else -1.0
    spacing = np.array(lattice.spacing_m)
    origin = np.array(lattice.origin_m)
    corners = body.surface_mesh.vertices_m[fill.faces]
    heights = sign * corners[:, :, axis]
    highest = float(heights.max())
    center = sign * (origin[axis] + (layer + 0.5) * spacing[axis])
    if highest > center + (1.0 + OPEN_TOP_DEPTH_VOXELS) * spacing[axis]:
        raise ValueError(
            f"the outermost part of body {body.name!r} is too thin for the grid, so its "
            f"{texts.face} cannot be found; use a finer grid, or {texts.remedy}"
        )
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    upright = sign * normals[:, axis]
    if not fill.oriented:
        upright = np.abs(upright)
    slope = np.linalg.norm(np.delete(normals, axis, axis=1), axis=1)
    at_top = heights.min(axis=1) >= highest - OPEN_TOP_DEPTH_VOXELS * spacing[axis]
    top = np.flatnonzero(at_top & (upright > 0.0) & (slope <= OPEN_TOP_MAX_SLOPE * upright))
    area_m2 = math.fsum((0.5 * upright[top]).tolist())

    # In cells across the axis, counted from the first column.
    across = [a for a in range(3) if a != axis]
    flat = (corners[top][:, :, across] - origin[across]) / spacing[across] - fill.low[across] - 0.5
    opened = columns.any(axis=axis)
    under, inside = _triangles_over(flat, opened.shape)
    beside = ndimage.binary_dilation(opened & (under > 0), np.ones((3, 3), dtype=bool))
    voxel_area_m2 = np.count_nonzero(opened) * float(np.prod(spacing[across]))
    if np.any(opened & ~beside) or area_m2 < OPEN_TOP_MIN_AREA_SHARE * voxel_area_m2:
        raise ValueError(f"the {texts.face} of body {body.name!r} {texts.not_flat}; {texts.remedy}")
    # A center on the edge between two triangles is strictly inside neither.
    covered = (inside > 0) | (under > 1)
    below = layer - int(fill.low[axis]) + (-1 if upwards else 1)
    if 0 <= below < fill.mask.shape[axis] and np.any(
        covered & ~opened & np.take(fill.mask, below, axis=axis)
    ):
        raise ValueError(
            f"the {texts.face} of body {body.name!r} lies so close to a plane of cell centers, "
            "or the body changes so steeply behind it, that only part of its cells reach "
            "it; change the voxel spacing a little"
        )
    if np.any((inside > 1) | ((inside > 0) & (under > 1))):
        raise ValueError(
            f"parts of body {body.name!r} overlap at its {texts.face}, so its area would count "
            "twice; join them into one solid"
        )
    return area_m2


def _triangles_over(
    triangles: NDArray[np.float64], shape: tuple[int, ...]
) -> tuple[NDArray[np.int32], NDArray[np.int32]]:
    """How many triangles each column has its center under, with their edges and without.

    ``triangles`` holds plane corners in cells; the center of column ``(i, j)`` is at ``(i, j)``.
    In every row ``i`` a triangle covers one interval of ``j``; the intervals are counted by
    their ends.
    """
    rows, width = shape
    near = _COLUMN_EDGE_VOXELS
    ends = np.zeros((2, rows, width + 1), dtype=np.int32)
    first = np.clip(np.ceil(triangles[:, :, 0].min(axis=1) - near), 0, rows).astype(np.int64)
    last = np.clip(np.floor(triangles[:, :, 0].max(axis=1) + near) + 1, first, rows)
    counts = last.astype(np.int64) - first
    used = np.flatnonzero(counts)
    cumulative = np.cumsum(counts[used])
    start = 0
    while start < len(used):
        before = int(cumulative[start - 1]) if start else 0
        end = int(np.searchsorted(cumulative, before + _ROWS_PER_BLOCK, side="right"))
        part = used[start : max(end, start + 1)]
        start += len(part)
        triangle = np.repeat(part, counts[part])
        rank = np.arange(len(triangle)) - np.repeat(
            np.cumsum(counts[part]) - counts[part], counts[part]
        )
        i = first[triangle] + rank
        corner = triangles[triangle]
        ab, ac = corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0]
        turn = np.sign(ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0])
        for kind, margin in enumerate((-near, near)):
            # Not past the tips of a sliver, where the lines of its edges stay close together.
            low = corner[:, :, 1].min(axis=1) - near
            high = corner[:, :, 1].max(axis=1) + near
            for number in range(3):
                p = corner[:, number]
                edge = corner[:, (number + 1) % 3] - p
                # The distance of (i, j) from the edge, times its length, is rise * j + rest.
                rise = turn * edge[:, 0]
                rest = -rise * p[:, 1] - turn * edge[:, 1] * (i - p[:, 0])
                rest -= margin * np.hypot(edge[:, 0], edge[:, 1])
                bound = np.divide(-rest, rise, out=np.zeros_like(rest), where=rise != 0.0)
                low = np.where(rise > 0.0, np.maximum(low, bound), low)
                high = np.where(rise < 0.0, np.minimum(high, bound), high)
                high = np.where((rise == 0.0) & (rest < 0.0), -np.inf, high)
            begin = np.clip(np.ceil(low), 0, width).astype(np.int64)
            stop = np.clip(np.floor(high) + 1, begin, width).astype(np.int64)
            np.add.at(ends[kind], (i, begin), 1)
            np.add.at(ends[kind], (i, stop), -1)
    under, inside = np.cumsum(ends, axis=2, dtype=np.int32)[:, :, :width]
    return under, inside


def _check_no_other_open_metal(
    domain: MaterialDomain, tops: Collection[_Top], low: NDArray[np.int64]
) -> None:
    """The metal must be open at the tops only, not beside a shaft.

    A top at the end of the box has no cells above it, so it has no faces to count.
    """
    if not tops:
        return
    faces = sum(
        int(domain._face_counts[axis, number, OUTSIDE_DOMAIN_ID])
        for axis in range(3)
        for number in domain.table.metal_ids
    )
    shafts = [top for top in tops if any(True for _ in top.layers(domain.material_ids, low))]
    if faces != sum(int(np.count_nonzero(top.columns)) for top in shafts):
        names = ", ".join(repr(top.name) for top in tops)
        raise ValueError(
            f"metal lies beside the air above an open top ({names}): it would stand higher than "
            "the open level without a mold wall between them"
        )


def _without_faces(
    attribution: SurfaceAttribution, faces: Sequence[OpenTop | CutFace]
) -> SurfaceAttribution:
    """The surface towards the mold: that of the metal without its open tops and cut faces."""
    areas = dict(attribution.area_by_label_m2)
    for face in faces:
        # Not below zero: near a contact, part of the face can go to the neighboring region.
        areas[face.material_id] = max(areas.get(face.material_id, 0.0) - face.surface_area_m2, 0.0)
    open_m2 = math.fsum(face.surface_area_m2 for face in faces)
    return replace(
        attribution,
        area_by_label_m2=areas,
        total_area_m2=attribution.total_area_m2 - open_m2,
    )


def _paint(
    ids: NDArray[np.uint8],
    low: NDArray[np.int64],
    body: DomainBody,
    fill: _Fill,
    number: int,
    table: MaterialTable,
) -> tuple[BodyCells, NDArray[np.bool_]]:
    """Give the body the free cells among its own; ``ids`` starts at the lattice cell ``low``.

    The second result marks the cells it got, in the part of its box inside ``ids``.
    """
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
    record = BodyCells(
        name=body.name,
        material_id=number,
        voxel_count=voxels,
        outside_count=voxels - inside,
        cell_count=int(np.count_nonzero(free)),
        disputed_count=disputed,
        fill_check=fill.check,
    )
    return record, free


def _joined_surface(
    parts: Sequence[tuple[SurfaceMesh, NDArray[np.int64]]],
) -> SurfaceMesh:
    """One surface mesh of several bodies, each with vertices of its own."""
    counts = [len(mesh.vertices_m) for mesh, _ in parts]
    first = np.cumsum([0, *counts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh, _ in parts]),
        np.concatenate([faces + n for (_, faces), n in zip(parts, first, strict=True)]),
        merge_vertices=False,
    )


@dataclass(frozen=True)
class _MetalBorder:
    """The border where a metal body meets another one and the mold, on the voxel edges."""

    length_m: float
    """Length of all of it."""
    length_by_id_m: dict[int, float]
    """Length of the part next to each metal ID."""
    voxel_m: float
    """Longest edge of a voxel."""

    @classmethod
    def of(
        cls,
        ids: NDArray[np.uint8],
        tags: NDArray[np.unsignedinteger[Any]] | None,
        metal_ids: Sequence[int],
        spacing_m: tuple[float, float, float],
    ) -> _MetalBorder:
        """The voxel edges around which cells of the mold and of two metal bodies meet.

        ``tags`` holds a number per metal body and 0 in the mold; ``None`` when there is one
        metal body. The outer layer of cells is mold, so every such edge has four cells.
        """
        edges = np.zeros(3, dtype=np.int64)
        by_id = {number: np.zeros(3, dtype=np.int64) for number in metal_ids}
        for start, stop in _slabs(ids.shape) if tags is not None else ():
            assert tags is not None
            for axis in range(3):
                # The four cells around an edge along ``axis`` differ along the other two. The
                # edges across the first axis need one plane of the next slab.
                planes = slice(start, stop if axis == 0 else stop + 1)
                cells = _around_edges(tags[planes], axis)
                low = np.minimum.reduce(cells)
                high = np.maximum.reduce(cells)
                # The lowest body: 0 minus 1 wraps around to the largest value.
                first = np.minimum.reduce([cell - 1 for cell in cells])
                found = np.nonzero((low == 0) & (high != 0) & (first != high - 1))
                edges[axis] += len(found[0])
                around = [cell[found] for cell in _around_edges(ids[planes], axis)]
                for number, count in by_id.items():
                    count[axis] += np.count_nonzero(
                        np.logical_or.reduce([cell == number for cell in around])
                    )
        return cls(
            length_m=float(edges @ np.array(spacing_m)),
            length_by_id_m={n: float(count @ np.array(spacing_m)) for n, count in by_id.items()},
            voxel_m=max(spacing_m),
        )

    def tolerance_m2(self, material_id: int | None = None) -> float:
        """Uncertainty of the surface of a metal region, or of all metal."""
        length = self.length_m if material_id is None else self.length_by_id_m[material_id]
        return CONTACT_BORDER_VOXELS * self.voxel_m * length


def _around_edges[T: np.generic](cells: NDArray[T], axis: int) -> list[NDArray[T]]:
    """The four cells around every inner cell edge along ``axis``, as views."""
    before, after = slice(None, -1), slice(1, None)
    views = []
    for one in (before, after):
        for two in (before, after):
            index = [one, two]
            index.insert(axis, slice(None))
            views.append(cells[tuple(index)])
    return views


def _attribute_metal(
    ids: NDArray[np.uint8],
    table: MaterialTable,
    layout: GridLayout,
    surface: SurfaceMesh,
    deflection_m: float,
    gap_m: float,
) -> SurfaceAttribution:
    """The surface of the metal split among the metal IDs."""
    metal = np.zeros(MAX_MATERIAL_ID + 1, dtype=np.uint8)
    metal[list(table.metal_ids)] = table.metal_ids
    labels = metal[ids]
    grid = VoxelGrid.from_layout(layout, labels != 0)
    return attribute_surface(
        grid, labels, surface, deflection_m=deflection_m, contact_gap_m=gap_m, closed_gaps_only=True
    )


def _metal_interfaces(
    domain: MaterialDomain,
    attribution: SurfaceAttribution | None,
    border: _MetalBorder,
    contact_area: ContactAreaFactors | None,
) -> tuple[MetalInterface, ...]:
    """The interface of every metal ID with the mold."""
    result = []
    lost = None if contact_area is None else _area_lost_by_factors(domain, contact_area)
    for number in domain.table.metal_ids:
        areas = [(mold, domain.face_area_m2(number, mold)) for mold in domain.table.mold_ids]
        surface = in_gaps = None
        if attribution is not None:
            surface = attribution.area_by_label_m2.get(number, 0.0)
            in_gaps = attribution.contact_gap_area_by_label_m2.get(number, 0.0)
        result.append(
            MetalInterface(
                material_id=number,
                category=domain.table[number].category,
                voxel_area_m2=math.fsum(area for _, area in areas),
                surface_area_m2=surface,
                surface_tolerance_m2=border.tolerance_m2(number),
                mold_areas_m2=tuple((mold, area) for mold, area in areas if area > 0.0),
                contact_gap_area_m2=in_gaps,
                contact_area_m2=(
                    None
                    if lost is None
                    else math.fsum(area for _, area in areas) - float(lost[number])
                ),
            )
        )
    return tuple(result)


def _area_lost_by_factors(
    domain: MaterialDomain, contact_area: ContactAreaFactors
) -> NDArray[np.float64]:
    """By how much the factors make the voxel faces of each material ID smaller, in m2."""
    ids = domain.material_ids.reshape(-1)
    strides = (domain.shape[1] * domain.shape[2], domain.shape[2], 1)
    lost = np.zeros(MAX_MATERIAL_ID + 1)
    for axis, (cells, factors) in enumerate(
        zip(contact_area.cells, contact_area.factors, strict=True)
    ):
        area = (1.0 - factors) * domain.cell_volume_m3 / domain.spacing_m[axis]
        for beside in (cells, cells + strides[axis]):
            lost += np.bincount(ids[beside], weights=area, minlength=len(lost))
    return lost


def _contact_area_warnings(
    interfaces: Sequence[MetalInterface], finer_possible: bool
) -> list[RuleWarning]:
    """One warning for each region whose faces differ from its surface also with the factors of the
    contact area."""
    warnings = []
    for region in interfaces:
        surface, area = region.surface_area_m2, region.contact_area_m2
        if surface is None or area is None or surface <= 0.0:
            continue
        ratio = area / surface
        tolerance = MAX_CONTACT_AREA_DIFFERENCE + region.surface_tolerance_m2 / surface
        if abs(ratio - 1.0) <= tolerance:
            continue
        side = "large" if ratio > 1.0 else "small"
        message = (
            f"the voxel faces between the {region.category.value} and the mold have {ratio:.6g} "
            "times the area of its surface, also after the correction for curved and oblique "
            "walls: the grid closes a gap or shows a part of it too coarsely. A run on this domain "
            f"takes the contact conductance of that interface too {side} by this factor; the heat "
            "flow changes by less, the more the sand limits it"
        )
        if finer_possible:
            message += ". Use a finer grid"
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=CONTACT_AREA_RATIO_QUANTITY,
                value=ratio,
                valid_range=_numbers(max(1.0 - tolerance, 0.0), 1.0 + tolerance),
                message=message,
            )
        )
    return warnings


def _metal_contents_warnings(
    contents: MetalContents | None, domain: MaterialDomain, finer_possible: bool
) -> list[RuleWarning]:
    """Metal that no cell holds, or contents that are not known."""
    if contents is None:
        return [
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=METAL_CONTENTS_UNKNOWN_QUANTITY,
                message=(
                    "how much metal the cells at the surface hold is not known: the triangles of a "
                    "body are not consistently oriented, a body encloses a part of space twice or "
                    "is partly inside out, or a part without a metal cell lies too far away. That "
                    "part is left out of the run. Every metal cell counts as full: a "
                    "wall that does not fit the grid freezes too early or too late"
                ),
            )
        ]
    metal_m3 = domain.cell_volume_m3 * sum(map(domain.cells_of, domain.table.metal_ids))
    finer = ". Use a finer grid" if finer_possible else ""
    warnings = []
    lost_m3, added_m3, open_m3 = (
        contents.without_cell_m3,
        contents.added_m3,
        contents.undecided_m3,
    )
    if lost_m3 > MAX_METAL_WITHOUT_CELL * metal_m3:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=METAL_WITHOUT_CELL_QUANTITY,
                value=lost_m3,
                message=(
                    f"{1e6 * lost_m3:.3g} cm3 of the metal lie in parts so thin that no cell there "
                    f"is metal. The run leaves this metal and its heat out{finer}"
                ),
            )
        )
    if added_m3 > MAX_METAL_WITHOUT_CELL * metal_m3:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=METAL_ADDED_QUANTITY,
                value=added_m3,
                message=(
                    f"{1e6 * added_m3:.3g} cm3 of metal were added in parts much thinner than a "
                    "voxel, because a nearly empty cell would need too short a time step. These "
                    f"parts freeze too late{finer}"
                ),
            )
        )
    if open_m3 > MAX_METAL_UNDECIDED * metal_m3:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=METAL_UNDECIDED_QUANTITY,
                value=open_m3,
                message=(
                    f"the metal can be off by up to {1e6 * open_m3:.3g} cm3 where the surfaces of "
                    "overlapping bodies pass through the same voxels, which count as all metal or "
                    f"no metal{finer}"
                ),
            )
        )
    return warnings


def _open_top_warning(top: OpenTop, finer_possible: bool) -> RuleWarning:
    ratio = top.area_ratio
    side = "much" if ratio > 1.0 else "little"
    message = (
        f"the voxel faces of the open top of body {top.name!r} have {ratio:.6g} times its area, so "
        f"a run on this domain loses too {side} heat through it by about this factor"
    )
    if finer_possible:
        message += "; a finer grid makes the difference smaller"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=OPEN_TOP_AREA_RATIO_QUANTITY,
        value=ratio,
        valid_range=_numbers(1.0 - INTERFACE_AREA_RTOL, 1.0 + INTERFACE_AREA_RTOL),
        message=message,
    )
