"""Voxel grid generator with controlled spacing and alignment (ADR 0007).

:func:`generate_voxel_grid` is the one entry point that analyses use to get a voxel grid:

1. **Spacing.** Either given explicitly, or chosen from the thinnest wall (given, or
   estimated with automatic refinement) so that at least ``min_voxels_across_wall`` voxels
   span it (see below).
2. **Layout.** The extent is the bounding box of the surface mesh plus at least one empty
   voxel layer on every side, with an integer number of cells per axis; the origin is
   snapped so that the requested :class:`~mrfoundry.mesh.alignment.Alignment` holds.
3. **Fill.** Voxel-center sampling (:func:`~mrfoundry.mesh.voxelization.voxelize`); bodies that
   overlap give their union, voids stay empty.
4. **Checks.** Warnings (rule 11) when the thinnest wall gets fewer voxels than required,
   when the thinnest-wall estimate did not settle, when the cell limit forces a coarser
   grid than requested, when the grid has fewer voxels across the whole model (its
   smallest bounding-box extent) than required across the thinnest wall or a given
   thinnest wall exceeds that extent (issue #327; the voxel count across the model is not
   repeated when a thinnest wall no thicker than the model already has too few voxels),
   or when part of the solid is not resolved by the grid: a wall thinner than about one
   voxel can vanish from it and a gap narrower than about one voxel can close on it
   (:mod:`mrfoundry.mesh.fill_check` compares the voxel volume with the mesh volume and
   looks for surface with no inside, or no outside, voxel near it);
   when part of the surface lies on a section with fewer voxels across it than required
   that the estimate does not see (a short web between thicker sections; unless the
   thinnest wall is given, or the estimate already has too few voxels), with a proposal of
   a denser grid, for which the measure is taken again; when the surface shows a section
   thinner than the estimate allows that has no ridge for the estimate to take (a web
   shorter than it is thick; reported like a hidden ridge); or when the model lies so far
   from the origin, measured in voxels, that float32 rounding of its coordinates (an STL
   file) may change the mask (the coordinate band of :mod:`mrfoundry.mesh.alignment`
   exceeds its cap).

The thinnest wall is decided here, once: :attr:`GeneratedVoxelGrid.thinnest_wall_m` is the
given thickness, or the estimate of the grid that the search settled on, with its stated
uncertainty (:attr:`GeneratedVoxelGrid.thinnest_wall_uncertainty_m`, two voxels of that grid,
which is the returned one unless that is finer than the wall needs,
see :mod:`mrfoundry.mesh.resolution`; a given thickness has none, and neither has an estimate
of fewer than four voxels, which may come from a step of the voxelized surface and comes
with the warning that the grid is too coarse, nor an estimate with a warning that names a
thinner section it does not count: it can be too large by far more than two voxels, issue
#1060). An estimate on a grid
that does not resolve the whole solid is not a thinnest wall: a wall that vanished from the
grid cannot be seen by it, so the thinnest wall is then *not determined* (``None``), and
the fill-check warnings say why. The analysis
(``mrfoundry.analysis``) carries this value unchanged, so the desktop app and the ``mrf``
command show the same number. It lives in ``mrfoundry.mesh`` because ADR 0007 makes the
grid generator choose the spacing from the thinnest wall, and the analysis layer sits
above the mesh layer.

Automatic spacing. The thinnest-wall estimate (:mod:`mrfoundry.mesh.resolution`) depends on
the grid it is taken from, so the grid is refined until the estimate settles. Each pass
lays out and voxelizes the grid exactly as it would be returned (same alignment, padding
and cell limit) and estimates the thinnest wall on it: the central estimate ``t``, the
smallest ridge value ``D_max``, and any hidden ridge (a thinner section next to a thicker
one that the ridge test rejected). Both leave out the flanks of acute edges, which the
generator tells by the surface mesh ("Acute edges" in :mod:`mrfoundry.mesh.resolution`, issue
#2034). The first pass uses ``min(bounding-box extent) / 8``.
From an estimate on a grid with largest voxel edge ``h`` the next spacing is

* ``s = (2 D_max - h) / (N + 1)`` with ``N = min_voxels_across_wall``; because
  ``2 D_max - h < t + h`` for a flat wall of thickness ``t``, a grid with ``h <= s`` gives
  that wall at least ``N`` voxels. A reference plane combined with the bounding-box
  alignment can make the voxels half as long on its axis, and then a wall one voxel thick
  there leaves only a rounding residue in ``2 D_max - h`` (issue #2248). No distance is
  below the shortest voxel edge ``h_min``, so the formula with the edge across the wall in
  place of ``h`` never gives less than ``h_min / (N + 1)``. Where such planes make it give
  less, the next spacing is ``h /`` :data:`HIDDEN_RIDGE_REFINEMENT_RATIO` instead;
* at most ``h / 2`` (:data:`HIDDEN_RIDGE_REFINEMENT_RATIO`) while a hidden ridge is less
  than :data:`HIDDEN_RIDGE_RESOLVED_VOXELS` voxels deep, so that it either becomes a ridge
  on the finer grid or is shown to end in the thicker section;
* from the third pass on, at most ``h /`` :data:`MIN_REFINEMENT_RATIO` (only
  :data:`CONFIRMED_REFINEMENT_RATIO` when the estimate is already confirmed and the grid is
  just slightly too coarse): the passes only refine, so the search cannot oscillate. The
  second pass may be coarser than the first, whose estimate may rest on very few voxels.
  Where the planes bring it back to within that ratio of the first grid, it is finer by the
  ratio instead, so that a grid never confirms itself (issue #2249);
* at most ``h /`` :data:`UNRESOLVED_REFINEMENT_RATIO` while the grid does not resolve the
  whole solid (:func:`~mrfoundry.mesh.fill_check.check_fill`): a wall that vanished from
  the grid or a gap that closed on it cannot be seen by the estimate, so only a finer
  grid can bring it back (issue #239: a 5 mm slot between two 30 mm arms closed on the
  11.4 mm grid that used to be accepted, with a distance-field maximum of 32.5 mm instead
  of 15 mm). Surface with no metal on either side does not count, such as that of a part
  turned inside out (issue #2751). Where the triangles are not consistently oriented, the
  common face of two overlapping bodies does not count here
  (:func:`~mrfoundry.mesh.fill_check.finer_grid_finds_surface`): it is empty on both sides at
  any spacing, so the search ended at the cell limit (issue #2571: two overlapping blocks
  with a longest edge of 120 mm took 99 million cells). The fill check still reports it, and
  the thinnest wall is then not determined. Two faces count as one within the offset of the
  test points (:func:`~mrfoundry.geometry.surface_mesh.contact_tolerance_m`). Faces a
  little farther apart, by design or by rounding far from the origin, and thin overlaps are
  still searched for, up to the cell limit. The unresolved share itself does not tell whether
  to go on: a wall can stay lost for several passes, with a rising share, before one brings
  it back (a 5 mm fin on a 200 mm block: 6.2 %, 7.2 % and 7.7 %, then 0);
* at most ``t / N``, and at most ``h /`` :data:`CONFIRMED_REFINEMENT_RATIO`, while more
  than the tolerated share of the surface lies on sections with fewer than ``N`` voxels
  across them (the thin-section measure of :mod:`mrfoundry.mesh.fill_check`, threshold
  ``N h``; ``t`` is the section thickness at the tolerated share,
  :attr:`~mrfoundry.mesh.fill_check.FillCheck.thin_section_target_m`): the ridge test of
  the estimate does not see a short thin web between thicker sections (issue #239: an
  8 mm web 12 mm tall between two 30 mm flanges stayed at 1.4 voxels and the flange was
  reported as the thinnest wall). Where the triangles are not consistently oriented,
  the measure is taken inside each closed shell on its own (issue #2660: two blocks with a 3 mm
  fin settled at 7.7 mm voxels without it).

**Gaps between separate bodies.** A riser drawn 0.2 mm above its casting closes on every grid that
the cell limit allows for most castings, so the search ended at the limit with a wall that had
settled long before (issue #3156: 100 million cells instead of 3 million). From
:data:`BODY_GAP_SEARCH_CELLS` cells on, a closed gap between two separate bodies therefore asks for
no finer grid. The grid joins the bodies, and the warning of :mod:`mrfoundry.mesh.near_bodies`
counts every such pair and names those with the narrowest gaps. A closed slot within one body still
asks. Two bodies that the grid joins can hide a wall: a thin plate under a thick block counts as a
part of the block. When the grid joins bodies and the surface of the model shows a place thinner
than the estimate allows, the search is therefore made again with these gaps, as for any other gap.
That place can lie anywhere: a pointed hole far from the riser repeats the search too, because the
mesh search names only the narrowest place and a hidden wall can be a second one. A pin or rib
clearly lower than it is wide does not repeat it. The triangles
must be consistently oriented; without that the mesh search cannot look, and every gap asks for a
finer grid. A given spacing or wall is not concerned.

A pass is accepted when (1) its estimate differs by at most
:data:`ESTIMATE_STABILITY_VOXELS` voxels of the coarser grid from the reference estimate,
the last earlier one with at least ``N`` voxels across it on a grid that resolves the whole
solid (so never from an estimate on the same grid, on a too coarse one or on one that lost
part of the solid), (2) no hidden ridge is too shallow, (3) ``h <= s``, and (4) the grid
resolves the whole solid and every section with ``N`` voxels (in this module, "resolves
the whole solid" for a pass means both, leaving out what no grid resolves, as above).
When the accepted grid is finer than needed (``h`` more than :data:`MAX_OVERRESOLUTION`
below ``s``) and shows no hidden ridge, one more pass at ``s`` is tried; it is kept when it
confirms the estimate with at least ``N`` voxels, otherwise the finer grid is kept. To
confirm, its estimate must lie within :data:`ESTIMATE_STABILITY_VOXELS` voxels *of the finer
grid* from the finer estimate: a coarser grid replaces a finer one only when it gives the
same wall to the finer grid's resolution. (Measured in voxels of the coarser grid, as for
the acceptance above, the tolerance let a curved wall near the minimum resolution drift by
almost a whole coarse voxel: the box with a 60 mm tall cylinder below gave 32.2 mm on
6.9 mm voxels, 1.14 voxels below the 40 mm diameter, instead of 38.3 mm on the finer grid.
A curved wall is estimated too small by up to about one voxel on any grid, see
:mod:`mrfoundry.mesh.resolution`, so the coarsest grid that still has ``N`` voxels across it
is where that error weighs most.) The
estimate is always the one taken on the accepted grid. These comparisons
allow the rounding of the single-precision distance field
(:data:`~mrfoundry.mesh.resolution.DISTANCE_FIELD_RTOL`), so an estimate that meets a limit
exactly gives the same decision at any size of the model. When no pass is
accepted, the passes stop after :data:`MAX_ESTIMATE_PASSES` or when the cell limit prevents
a finer grid, and the last grid is returned with a warning (rule 11) that the estimate is
unreliable and that the thinnest wall or the spacing should be given explicitly (at the cell
limit only the wall, as no spacing can be finer), plus a warning when that grid does not
resolve the whole solid. A grid
with fewer than ``N`` voxels across the estimate gets such a warning too, and so does an
estimate with a hidden ridge that stayed rejected on a fine grid: that thinner section is
not counted as a wall (see :mod:`mrfoundry.mesh.resolution`). A settled estimate ``t`` with
the stated uncertainty ``u`` gets the same warning when more than the tolerated share of
the surface lies on sections thinner than ``t - u``
(:func:`~mrfoundry.mesh.fill_check.sections_thinner_than`): the estimate shows no ridge there.

Finer than the wall needs. The search settles the wall with at most
:data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels across it. A larger ``N`` and
``refine_to_cells`` then take one step from the settled grid: to ``t / N``, and to a grid of about
that many cells, because the hot spots can need a finer grid than the wall. So asking for more never
gives a coarser grid. (A search that aims at the larger ``N`` itself can end on a coarser one: its
last try, on a coarser grid, confirms the estimate for one number and not for another.)

The thinnest wall, its uncertainty and the warnings about the search and about thinner sections stay
those of the settled grid. Only what such a warning says about the voxels across the section is told
for the grid that is returned, and all other checks are those of that grid. A second
estimate on the finer grid has a smaller error, but on a grid much finer than the wall it takes the
slope of a draft or the edge around a round boss for a thinner section, and names sections that do
not exist in the demo model and in a box with a boss. In 480 runs it was right in
411 of 432 cases instead of 416, wrong without a warning in 7 instead of 4, and named a hidden
section in 20 instead of 7 (``docs/measurements/data/thinnest-wall-2026-12-29``).

Sections without a ridge. On the grid of a settled pass a thinner section can have too few
voxels to count as a hidden ridge, or none of its voxels is a local maximum. When the measure
above finds one, of thickness ``t_1`` at the tolerated share, the passes go on once with
``t_1 / (N +`` :data:`SECTION_EXTRA_VOXELS` ``)``, where that is a refinement of at least
:data:`COARSEST_REPEAT_RATIO`. The finer grid is kept when its estimate is below ``t - u``;
otherwise the earlier one is, with the warning, because more voxels did not help (two
overlapping bodies, whose edges look thin at any spacing). A 12 mm web 6 mm tall between two
30 mm flanges is found this way.

A thinner section that the estimate does not count is named by a warning, and the estimate then
states no uncertainty (issue #1060). Three things show one: a hidden ridge, the measure above, and
a wall that an earlier pass found with ``N`` voxels across it.

A place that is narrow only at a point or along a line, or between small faces, is searched on the
mesh (:mod:`mrfoundry.mesh.narrow_places`). Where one is thinner than ``t - 2 h``, a warning names
it and the estimate states no uncertainty. A pin or rib too low for the grid is left out. The
grid that counts there is the returned one, which can be much finer than that of the estimate.

Measured accuracy with the default parameters, each number checked by the tests of
``mrf-mesh``: the T0 plate and L, T and X junctions with a 20 mm wall, axis-aligned and in
four oblique orientations, get 5 to 6.6 voxels across the wall and an estimate within 0.75
voxels of it; axis-aligned, the estimate is exact for the plate and the L junction, whose
wall faces lie on voxel faces. (An L junction of another size can have wall faces between
voxel faces: with legs of 100 mm, a 20 mm wall is estimated at 20.0 mm when the junction is
80 mm deep, and at 21.4 mm when it is 100 mm deep.)
The T0 cube gets 6 voxels across, whatever its edge length, and
an exact estimate; the cylinder and the sphere of 100 mm diameter get 7 voxels and an
estimate at most 0.6 voxels too small (a curved ridge is missed by voxel centers by up to
``sqrt(3) / 2 h``, so the bound tested for curved walls on any grid is 2 voxels, the
stated uncertainty of an estimate of at least four voxels). A box of
100 x 80 x 50 mm with a cylinder of 40 mm diameter and height on top gets 7.3 mm
voxels and its cylinder is estimated as 40.8 mm, 0.1 voxels above 40 mm; with a 60 mm tall
cylinder it is refined to 2.9 mm voxels and estimated as 38.3 mm, 0.6 voxels below. A 40 mm
square boss 35, 40 or 60 mm tall on the same box is found without a warning. An open housing
of 300 x 200 x 150 mm with 6 mm walls and a 100 mm boss, whose walls fall between the voxel
centers of the first passes, and a 200 mm block with a 5 mm fin are refined until the thin
wall is on the grid and estimated (see the tests).

A 50 mm wedge of 45 degrees (right isosceles) settles without a warning and below 10,000
cells in each of 24 random orientations; without the edge test 10 of them end at a limit of
1 million cells. Two kinds of solids can still refine to the limit, with warnings. Edges
below 45 degrees do because the thin-section measure counts them as sections with too few
voxels at any spacing. Corners of three or more faces can, even when every edge opens by more
than 45 degrees, because the edge test does not reach all of them: a tetrahedron with three
50 mm legs at right angles does in each of 24 random orientations (what "Acute edges" does
not cover, in :mod:`mrfoundry.mesh.resolution`).

Cell limit. :data:`MAX_CELLS` is a software limit on the number of cells, not a physical
constant. Automatic spacing is coarsened to respect it, with a warning (or is an error when
no grid within the limit is found that takes the padding and the reference planes); an explicit
spacing that exceeds it is an error, so a requested resolution is never changed silently.

Memory. The working memory of a pass that grows with the grid is bounded by
:data:`PEAK_BYTES_PER_CELL` bytes per cell, derived from the array types of its steps
(``c`` is the share of the cells that are local maxima of the distance field, at most 1):

* fill (:mod:`mrfoundry.mesh.voxelization`): the int64 crossing counts on ``nz + 1`` layers,
  at most 4/3 of 8 bytes per cell since ``nz >= 3`` (a cell and a padding layer on each
  side), and the 8-byte bins of one chunk of crossings, which span at most the same
  ``nx * ny * (nz + 1)`` cells: at most 2 * 8 * 4/3 = 21.3;
* distance field: the copy of the mask and the float32 field of the ``edt`` package, with the
  grid mask: 6;
* ridge test of the thinnest-wall estimate (:mod:`mrfoundry.mesh.resolution`): the
  field and the grid mask (at most 9: a field given by a caller is float64, the one computed
  here is float32, which takes 4 less) plus either the maximum filter, of the type of the
  field, a mask and one float64 layer of the grid (at most 9 and 8 / nx) or four
  8-byte arrays of the candidates while they are sorted (``32 c``): at most 41.

So 1e8 cells need at most 4.1 GB. Measured with ``tracemalloc`` (the larger of the fill and
the thinnest-wall estimate, their fixed parts included): 17 bytes per cell for a 128-voxel
cube, 19 for a plate 8 voxels thick (grid 802 x 802 x 10) and 29 for a plate one voxel
thick (1002 x 1002 x 3). A grid kept from an earlier pass of the automatic spacing adds a
byte per cell of its own. The rest does not grow with the grid: the (triangle, column)
pairs of the fill and the ridge candidates handled at once (a few tens of MB each), and
the surface samples of the fill check, at most 2e6 (293 MB measured at that cap,
with and without thin sections). This fits a 16 GB workstation with room for the rest of
the application. The volume fractions that the modulus takes from the same grid later are
computed a tile at a time in memory that does not grow with the grid, so they are not part of
this bound (:mod:`mrfoundry.mesh.volume_attribution`, "Memory").
Before issue #239 (finding 4) a large face triangle of a plate was filled in one piece and
every ridge candidate held its own index arrays: 76 to 198 bytes per cell on plate-like
grids, three to five times the 25 bytes per cell then documented.
"""

from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal, Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import PLAIN_DECIMAL_MAX, m_to_mm, mm_text
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.shells import (
    MaterialBoundary,
    ParitySurface,
    ShellRole,
    ShellStructure,
    find_shells,
)
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.geometry.triangle_orientation import shell_sides
from mrfoundry.mesh.alignment import (
    COUNT_RTOL,
    MAX_COORDINATE_BAND_VOXELS,
    Alignment,
    GridLayout,
    _aligned_spacing,
    _fewest_cells,
    _integer,
    _real_as_float,
    _real_triple,
    coordinate_band_voxels,
    layout_voxel_grid,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.errors import CellLimitError, NegativeMaterialError
from mrfoundry.mesh.fill_check import (
    SECTION_GROWTH_RATE,
    BoundaryTest,
    FillCheck,
    LocatedFillCheck,
    OrderedTriangles,
    SectionShare,
    ShellSections,
    _rounded_down,
    check_fill,
    fill_check_warnings,
    finer_grid_finds_surface,
    locate_fill_check,
    sections_thinner_than,
    thin_section_warnings,
)
from mrfoundry.mesh.medial_growth import SurfaceContacts
from mrfoundry.mesh.narrow_places import (
    BALL_TOLERANCE,
    NARROW_PLACE_QUANTITY,
    NarrowPlace,
    narrow_place_warning,
    narrow_place_warning_on,
    narrowest_low_place,
    narrowest_place,
)
from mrfoundry.mesh.near_bodies import (
    NearBodies,
    closed_gap_share_within_bodies,
    gap_spacing_exceeds_limit,
    narrowest_gap_mm,
    near_bodies,
    near_bodies_warning,
)
from mrfoundry.mesh.resolution import (
    DISTANCE_FIELD_RTOL,
    EDGE_GROWTH_RATE,
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    HIDDEN_SECTION_QUANTITY,
    MIN_VOXELS_ACROSS_WALL,
    VOXELS_ACROSS_WALL_QUANTITY,
    WALL_ESTIMATE_UNCERTAINTY_VOXELS,
    WallEstimate,
    estimate_thinnest_wall,
    given_wall_exceeds_extent,
    hidden_section_warning_on,
    hidden_section_warnings,
    model_extent_warnings,
    thinner_section_warning,
    wall_count_band_voxels,
    wall_resolution_check,
)
from mrfoundry.mesh.surface_distance import require_mesh_in_grid
from mrfoundry.mesh.voxel_grid import GRID_CHECKS_VERSION, VoxelGrid
from mrfoundry.mesh.voxelization import MaterialFill, fill_material, require_watertight

__all__ = [
    "CELL_LIMIT_QUANTITY",
    "CONFIRMED_REFINEMENT_RATIO",
    "DEFAULT_ALIGNMENT",
    "ESTIMATE_STABILITY_VOXELS",
    "FILL_BYTES_PER_CELL",
    "HIDDEN_RIDGE_REFINEMENT_RATIO",
    "HIDDEN_RIDGE_RESOLVED_VOXELS",
    "MAX_CELLS",
    "MAX_ESTIMATE_PASSES",
    "MAX_OVERRESOLUTION",
    "MIN_REFINEMENT_RATIO",
    "PEAK_BYTES_PER_CELL",
    "UNRESOLVED_REFINEMENT_RATIO",
    "WALL_ESTIMATE_QUANTITY",
    "EstimatePass",
    "GeneratedVoxelGrid",
    "finer_spacing_possible",
    "generate_voxel_grid",
    "locate_grid_quality",
]

MAX_CELLS = 100_000_000
"""Software limit on the number of cells of a generated voxel grid (see the module
docstring). Not a physical constant."""

BODY_GAP_SEARCH_CELLS = 1_000_000
"""From this number of cells on, a closed gap between two separate bodies asks for no finer grid
("Gaps between separate bodies" in the module docstring). A software parameter, not a physical
constant: the size of the first grid of an analysis, so that no analysis of a casting of one body
has more cells than one of the same casting with a small gap. Below it a gap is still searched for,
as a coarse grid can close one of several millimeters."""

PEAK_BYTES_PER_CELL = (
    np.dtype(np.float64).itemsize + np.dtype(np.bool_).itemsize + 4 * np.dtype(np.int64).itemsize
)
"""Upper bound on the working memory of one pass that grows with the grid, in bytes per
cell (41): the ridge test with every cell a candidate, the largest step (module docstring,
"Memory"). Derived from the array types, not a physical constant."""

FILL_BYTES_PER_CELL = np.dtype(np.int64).itemsize + np.dtype(np.float64).itemsize
"""Least working memory of a pass, in bytes per cell (16): the two arrays of the fill (module
docstring, "Memory"), without their one layer more than the grid. The thinnest-wall estimate can
take more, but how much is not known before the pass. Not a physical constant."""

DEFAULT_ALIGNMENT = Alignment(bounding_box=True)
"""Default placement: bounding-box faces on voxel faces."""

ESTIMATE_STABILITY_VOXELS = 1.0
"""Largest change of the thinnest-wall estimate between two automatic-spacing passes, in
voxels of the coarser of the two grids, for the estimate to count as settled. A numerical
tolerance, not a physical constant."""

MIN_REFINEMENT_RATIO = 1.25
"""Smallest ratio of successive spacings from the third automatic-spacing pass on. A
numerical parameter, not a physical constant."""

CONFIRMED_REFINEMENT_RATIO = 1.05
"""Smallest ratio of successive spacings when a confirmed estimate only needs a finer grid
(it keeps the passes from creeping towards ``s``). A numerical parameter, not a physical
constant."""

SECTION_EXTRA_VOXELS = 2.0
"""Voxels across a section named by the thin-section measure, beyond the required number, from
which on the grid is not refined for it any more. Two is the uncertainty of an estimate in voxels,
so on such a grid the estimate counts the section as a wall unless it has no ridge at all. A
numerical criterion, not a physical constant."""

COARSEST_REPEAT_RATIO = 1.1
"""Least refinement worth another pass for such a section."""

HIDDEN_RIDGE_REFINEMENT_RATIO = 2.0
"""Ratio of successive spacings while a hidden ridge is too shallow. A numerical parameter,
not a physical constant."""

HIDDEN_RIDGE_RESOLVED_VOXELS = 8.0
"""Depth ``D / h`` from which a hidden ridge counts as resolved: if the ridge test still
rejects it, the section ends in a thicker one within about ``D + 3 h`` and a finer grid would
not change that. A numerical parameter, not a physical constant."""

MAX_OVERRESOLUTION = 1.25
"""A settled pass whose spacing is more than this factor below ``s`` is finer than needed:
one coarser pass at ``s`` is tried and kept if it confirms the estimate. A numerical
parameter, not a physical constant."""

UNRESOLVED_REFINEMENT_RATIO = 2.0
"""Smallest ratio of successive spacings while the grid does not resolve the whole solid. A
numerical parameter, not a physical constant."""

MAX_ESTIMATE_PASSES = 8
"""Upper bound on automatic-spacing passes. A software limit, not a physical constant."""

WALL_ESTIMATE_QUANTITY = "thinnest_wall_estimate_change_voxels"
"""Quantity of the warning that the automatic thinnest-wall estimate did not settle."""

CELL_LIMIT_QUANTITY = "spacing_m"
"""Quantity of the warning that the cell limit forces a coarser voxel spacing; its value is the
spacing used. A finer one is then not possible, so no other warning may advise it."""


# Cells across the smallest bounding-box extent in the first automatic-spacing pass.
_FIRST_PASS_CELLS_ACROSS_MIN_EXTENT = 8
_CELL_LIMIT_SCAN_RATIO = 1.01
"""Step between the spacings tried when growing by the cell count finds no grid within the
limit: the grid found is at most about this much coarser than the finest one that fits."""

# Growth factor margin when coarsening the spacing to meet the cell limit.
_CELL_LIMIT_MARGIN = 1.001
_MAX_CELL_LIMIT_STEPS = 200

SpacingMode = Literal["explicit", "auto"]
WallSource = Literal["given", "estimated"]


@dataclass(frozen=True)
class EstimatePass:
    """One pass of the automatic spacing (see the module docstring).

    Attributes:
        spacing_m: Largest voxel edge of the pass grid.
        shape: Number of cells per axis of the pass grid.
        thinnest_wall_m: Central thinnest-wall estimate, or ``None`` without inside voxels.
        hidden_thickness_m: Thickness estimate of the hidden ridge, if any.
        change_voxels: Change of the estimate since the reference estimate (the last one
            with at least ``min_voxels_across_wall`` voxels), in voxels of the coarser
            grid, or ``None`` without a reference.
        fill_check: Whether the pass grid resolves the whole solid.
        selected: Whether this pass grid is the one returned.
    """

    spacing_m: float
    shape: tuple[int, int, int]
    thinnest_wall_m: float | None
    hidden_thickness_m: float | None
    change_voxels: float | None
    fill_check: FillCheck
    selected: bool = False

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the pass."""
        return {
            "spacing_m": self.spacing_m,
            "shape": list(self.shape),
            "thinnest_wall_m": self.thinnest_wall_m,
            "hidden_thickness_m": self.hidden_thickness_m,
            "change_voxels": self.change_voxels,
            "fill_check": self.fill_check.to_provenance(),
            "selected": self.selected,
        }


@dataclass(frozen=True)
class GeneratedVoxelGrid:
    """A generated voxel grid with its generation parameters and warnings.

    Attributes:
        grid: The voxel grid.
        spacing_mode: ``"explicit"`` when the spacing was given, ``"auto"`` otherwise.
        requested_spacing_m: The spacing given or chosen before alignment and cell limit.
        min_voxels_across_wall: Required voxels across the thinnest wall.
        max_cells: Cell limit used.
        thinnest_wall_m: The one authoritative thinnest wall thickness: the given one, or
            the central estimate (taken on :attr:`grid`, or on the coarser grid that
            the search settled on); ``None`` when it could not be
            estimated, or is not determined because :attr:`grid` does not resolve the whole
            solid (see :attr:`fill_check`). The analysis and every report show this value.
        thinnest_wall_source: Where ``thinnest_wall_m`` comes from (``"estimated"`` also
            when the estimate is not determined).
        voxels_across_thinnest_wall: ``thinnest_wall_m`` over the largest voxel edge.
        warnings: Resolution, estimate and cell-limit warnings (rule 11).
        wall_estimate: The estimate of the thinnest wall, with the spacing of the grid it was
            taken on (coarser than :attr:`grid` when that was refined), or ``None`` when the
            thickness was given or no voxel lies inside the solid.
        refined_to_cells: The ``refine_to_cells`` that set the spacing; ``None`` when that was not
            asked for, or when the thinnest wall or the cell limit set the spacing.
        estimate_passes: The automatic-spacing passes; the selected one is :attr:`grid`, or the
            coarser grid that :attr:`thinnest_wall_m` was estimated on when the grid was refined;
            empty for an explicit spacing or a given thickness.
        estimate_stable: Whether the automatic spacing settled; ``None`` when the spacing
            was not chosen from an estimate.
        fill_check: Whether :attr:`grid` resolves the whole solid (voxel volume against
            mesh volume, surface with no inside voxel near it).
        thinnest_wall_uncertainty_m: Stated uncertainty of an estimated
            ``thinnest_wall_m`` (:attr:`~mrfoundry.mesh.WallEstimate.uncertainty_m`);
            ``None`` for a given thickness, without a value, or for an estimate of fewer
            than :data:`~mrfoundry.mesh.resolution.WALL_ESTIMATE_BOUNDED_MIN_VOXELS`
            voxels (not stated), or for one with a warning that names a thinner section it
            does not count.
        located_fill_check: :attr:`fill_check` located on the triangles of the surface
            mesh, as :func:`locate_grid_quality` gives it; ``None`` unless
            :func:`generate_voxel_grid` was asked for it (``locate_quality=True``). Not part
            of the provenance, and left out of equality, hash and ``repr``: a result
            compares as its grid and parameters alone.
        surface_mesh: The surface mesh the grid was generated from, for the analyses that
            measure to the surface itself (:func:`~mrfoundry.mesh.surface_distance.
            surface_distance`); ``None`` for a result built without it. Not part of the
            provenance, and left out of equality, hash and ``repr``.
        denser_spacing_m: Largest voxel edge of the denser grid that the thin-section
            warning in :attr:`warnings` proposes, exactly as its message states it (rounded
            down to six significant digits); ``None`` when no denser grid is proposed.
        denser_spacing_confirmed: Whether the thin-section measure was taken for the grid of
            ``denser_spacing_m`` and is within its tolerance there; ``False`` when that grid
            may need a further refinement, ``None`` without a proposal.
    """

    grid: VoxelGrid
    spacing_mode: SpacingMode
    requested_spacing_m: tuple[float, float, float]
    min_voxels_across_wall: float
    max_cells: int
    thinnest_wall_m: float | None
    thinnest_wall_source: WallSource | None
    voxels_across_thinnest_wall: float | None
    warnings: tuple[RuleWarning, ...] = ()
    wall_estimate: WallEstimate | None = None
    estimate_passes: tuple[EstimatePass, ...] = ()
    estimate_stable: bool | None = None
    fill_check: FillCheck | None = None
    thinnest_wall_uncertainty_m: float | None = None
    located_fill_check: LocatedFillCheck | None = dataclasses.field(
        default=None, compare=False, repr=False
    )
    surface_mesh: SurfaceMesh | None = dataclasses.field(default=None, compare=False, repr=False)
    denser_spacing_m: float | None = None
    denser_spacing_confirmed: bool | None = None
    refined_to_cells: int | None = None

    @property
    def has_warnings(self) -> bool:
        """Whether the generation produced at least one warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable grid parameters plus how the grid was generated."""
        provenance = self.grid.to_provenance()
        provenance["generation"] = {
            "checks_version": GRID_CHECKS_VERSION,
            "spacing_mode": self.spacing_mode,
            "requested_spacing_m": list(self.requested_spacing_m),
            "min_voxels_across_wall": self.min_voxels_across_wall,
            "max_cells": self.max_cells,
            "refined_to_cells": self.refined_to_cells,
            "thinnest_wall_m": self.thinnest_wall_m,
            "thinnest_wall_source": self.thinnest_wall_source,
            "thinnest_wall_uncertainty_m": self.thinnest_wall_uncertainty_m,
            "voxels_across_thinnest_wall": self.voxels_across_thinnest_wall,
            "estimate_stable": self.estimate_stable,
            "estimate_passes": [p.to_provenance() for p in self.estimate_passes],
            "fill_check": None if self.fill_check is None else self.fill_check.to_provenance(),
            "denser_spacing_m": self.denser_spacing_m,
            "denser_spacing_confirmed": self.denser_spacing_confirmed,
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


def _isotropic(value: float) -> tuple[float, float, float]:
    return value, value, value


def _requested_spacing(spacing_m: ArrayLike) -> tuple[float, float, float]:
    spacing = _real_triple(spacing_m, "spacing_m")
    if not all(math.isfinite(s) and s > 0.0 for s in spacing):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    return spacing


def _fit_cell_limit(
    bounds: NDArray[np.float64],
    spacing_m: float,
    alignment: Alignment,
    padding_voxels: int,
    max_cells: int,
) -> tuple[GridLayout, float]:
    """Layout at ``spacing_m``, coarsened isotropically until it has at most ``max_cells``.

    Where the reference planes cannot be laid out at a spacing, a finer one is taken
    (:func:`~mrfoundry.mesh.alignment._aligned_spacing`), and a coarser one only when no finer
    grid fits.

    Returns:
        The layout and the spacing it was laid out for.
    """

    def fitting(spacing: float) -> tuple[GridLayout | None, float]:
        """The layout for ``spacing`` or its planes, ``None`` when no finer one can fit."""
        aligned = _aligned_spacing(bounds, spacing, alignment, max_cells)
        if aligned is None:
            return None, spacing
        layout = layout_voxel_grid(
            bounds, _isotropic(aligned), alignment, padding_voxels=padding_voxels
        )
        return layout, aligned

    extents = [float(e) for e in bounds[1] - bounds[0]]
    spacing = spacing_m
    for _ in range(_MAX_CELL_LIMIT_STEPS):
        layout, used = fitting(spacing)
        if layout is None:
            cells = _fewest_cells(extents, spacing)
            if cells <= max_cells:  # the spacing itself would do, but not for the planes
                break
        elif layout.cell_count <= max_cells:
            return layout, used
        else:
            cells = layout.cell_count
        spacing *= _cube_root_of_ratio(cells, max_cells) * _CELL_LIMIT_MARGIN
    # That growth is too slow where the padding makes up most of the cells (issue #2246), and
    # it has no cell count to go by where the planes fit no finer grid. Whether they fit does
    # not change evenly with the spacing, so try one after the other, up to one voxel per axis
    # or as few as the planes allow.
    coarsest = max(extents)
    while True:
        spacing = min(spacing * _CELL_LIMIT_SCAN_RATIO, coarsest)
        layout, used = fitting(spacing)
        if layout is not None and layout.cell_count <= max_cells:
            return layout, used
        if spacing >= coarsest:
            break
    planes = "".join(
        f" and the reference plane {p.name!r} at {p.axis} = {p.coordinate_m} m"
        for p in alignment.planes
    )
    advice = "drop a reference plane or the bounding-box alignment, " if planes else ""
    raise CellLimitError(
        f"no grid of at most max_cells={max_cells} cells was found that takes the padding "
        f"of {padding_voxels} voxels{planes}; {advice}raise max_cells or use less padding"
    )


def _cube_root_of_ratio(cells: int, max_cells: int) -> float:
    """``(cells / max_cells) ** (1/3)``, also for a cell count beyond the float range.

    An absurdly fine target spacing (a given wall of 1e-300 m) gives a cell count that is
    an exact integer of hundreds of digits; dividing it by ``max_cells`` raises an
    OverflowError, so such a ratio is taken through logarithms instead.
    """
    try:
        return float((cells / max_cells) ** (1.0 / 3.0))
    except OverflowError:
        return math.exp((math.log(cells) - math.log(max_cells)) / 3.0)


def _count_above_limit_text(cells: int, max_cells: int) -> str:
    """The cell count ``cells``, which is above ``max_cells``, as written in a message.

    In full below :data:`~mrfoundry.core.units.PLAIN_DECIMAL_MAX`, from there on with up to
    six significant digits in exponent notation: a spacing of 1e-303 m gives a count of about
    900 digits (issue #2204). Such a count can be beyond the float range, so it is formatted as a
    ``Decimal`` and not with ``format_significant``. It gets more digits only where six would
    round it to the limit or below it.
    """
    if cells < PLAIN_DECIMAL_MAX:
        return str(cells)
    digits = 6
    while Decimal(text := f"{Decimal(cells):.{digits}g}") <= max_cells:
        digits += 1
    # Trailing zeros dropped as in format_significant; "g" keeps them for a Decimal.
    return re.sub(r"\.?0+e", "e", text)


@dataclass(frozen=True)
class _Pass:
    """A pass grid of the automatic spacing with its estimate."""

    grid: VoxelGrid
    estimate: WallEstimate | None
    fill: FillCheck
    requested_m: float
    used_m: float
    limited: bool
    index: int


@dataclass(frozen=True)
class _Refinement:
    """Outcome of the automatic spacing: the selected pass and all passes."""

    selected: _Pass
    passes: tuple[EstimatePass, ...]
    stable: bool


# Rounding in the comparisons of the automatic spacing. On faces that lie on voxel faces the
# distance field takes whole multiples of the voxel edge, so an estimate often meets a limit
# exactly (a cube on N + 2 voxels has h = s). A comparison with a value of the field therefore
# allows DISTANCE_FIELD_RTOL, the precision of the single-precision field; with less, rounding
# decides, and with it the absolute size of the model (issue #2203). COUNT_RTOL stays where
# both sides are spacings in double precision (the cell limit).


def _hidden_ridge_open(estimate: WallEstimate) -> bool:
    depth = estimate.hidden_voxels_deep
    resolved = HIDDEN_RIDGE_RESOLVED_VOXELS * (1.0 - DISTANCE_FIELD_RTOL)
    return depth is not None and depth < resolved


def _flat_wall_spacing(estimate: WallEstimate, min_voxels: float) -> float:
    """``s = (2 D_max - h) / (N + 1)`` (see the module docstring)."""
    return (2.0 * estimate.max_distance_m - estimate.spacing_m) / (min_voxels + 1.0)


def _stable(estimate: WallEstimate, change_voxels: float | None) -> bool:
    """Whether the estimate agrees with the reference estimate (see the module docstring)."""
    if change_voxels is None:
        return False
    rounding_voxels = DISTANCE_FIELD_RTOL * estimate.voxels_across
    return change_voxels <= ESTIMATE_STABILITY_VOXELS + rounding_voxels


def _settled(
    estimate: WallEstimate,
    change_voxels: float | None,
    min_voxels: float,
    *,
    coarser_try: bool = False,
) -> bool:
    """Acceptance test of a pass (see the module docstring).

    The coarser try after a settled but finer than needed pass only has to confirm the
    estimate with at least ``min_voxels`` voxels across it.
    """
    if not _stable(estimate, change_voxels):
        return False
    if _hidden_ridge_open(estimate):
        return False
    if coarser_try:
        return estimate.voxels_across >= min_voxels * (1.0 - DISTANCE_FIELD_RTOL)
    return estimate.spacing_m <= _flat_wall_spacing(estimate, min_voxels) * (
        1.0 + DISTANCE_FIELD_RTOL
    )


def _confirms_finer(coarser: WallEstimate, finer: WallEstimate) -> bool:
    """Whether the coarser try reproduces the finer estimate (see the module docstring).

    The tolerance is :data:`ESTIMATE_STABILITY_VOXELS` voxels of the finer grid: a coarser
    grid replaces a finer one only when it gives the same wall to the finer grid's
    resolution.
    """
    allowed = ESTIMATE_STABILITY_VOXELS * finer.spacing_m
    rounding = DISTANCE_FIELD_RTOL * finer.thickness_m
    return abs(coarser.thickness_m - finer.thickness_m) <= allowed + rounding


def _next_spacing(
    estimate: WallEstimate,
    min_voxels: float,
    *,
    finest_edge_m: float | None,
    refining: bool,
    confirmed: bool,
) -> float:
    """Spacing of the next pass (see the module docstring).

    Args:
        estimate: The estimate of the current pass.
        min_voxels: Required voxels across the thinnest wall.
        finest_edge_m: The shortest voxel edge of the grid where reference planes make the
            edges differ, else ``None``.
        refining: Whether an earlier pass had enough voxels, so that passes must refine.
        confirmed: Whether the estimate already agrees with the reference estimate and only
            the spacing is too coarse; the next pass then goes to ``s``, but at least
            :data:`CONFIRMED_REFINEMENT_RATIO` finer.
    """
    h = estimate.spacing_m
    target = _flat_wall_spacing(estimate, min_voxels)
    # With strongly anisotropic voxels the formula can leave zero or a residue of it.
    lowest = 0.0 if finest_edge_m is None else finest_edge_m / (min_voxels + 1.0)
    if not target > 0.0 or target < lowest * (1.0 - DISTANCE_FIELD_RTOL):
        target = h / HIDDEN_RIDGE_REFINEMENT_RATIO
    if confirmed:
        return min(target, h / CONFIRMED_REFINEMENT_RATIO)
    if _hidden_ridge_open(estimate):
        target = min(target, h / HIDDEN_RIDGE_REFINEMENT_RATIO)
    if refining:
        target = min(target, h / MIN_REFINEMENT_RATIO)
    coarser_limit = h * MIN_REFINEMENT_RATIO * (1.0 - DISTANCE_FIELD_RTOL)
    # At the lower limit both outcomes are the same spacing, so it needs no tolerance.
    if h / MIN_REFINEMENT_RATIO < target < coarser_limit:
        # A grid this close to the current one would not be an independent check.
        target = h / MIN_REFINEMENT_RATIO
    return target


def _unit_normals(triangles_m: NDArray[np.float64]) -> NDArray[np.float64]:
    """Unit normal of every triangle, zero for one without area, which carries no sample."""
    edges = triangles_m[:, 1:] - triangles_m[:, :1]
    normals = np.cross(edges[:, 0], edges[:, 1])
    lengths = np.linalg.norm(normals, axis=1)
    lengths[lengths == 0.0] = 1.0
    unit: NDArray[np.float64] = normals / lengths[:, None]
    return unit


def _narrow_limit_m(estimate: WallEstimate) -> float:
    """What is thinner than this is thinner than the estimate allows. The limit of an estimate
    without a stated uncertainty is that of one with it."""
    return estimate.thickness_m - WALL_ESTIMATE_UNCERTAINTY_VOXELS * estimate.spacing_m


def _shell_sections(surface_mesh: SurfaceMesh, parity: ParitySurface) -> ShellSections | None:
    """The inside of each shell of a mesh that is not consistently oriented; ``None`` where the
    shells do not tell it."""
    sides = shell_sides(surface_mesh)
    if sides is None:
        return None
    outward = sides.outward

    def has_inside(points: NDArray[np.float64], index: NDArray[np.int64]) -> NDArray[np.bool_]:
        return parity.has_inside_behind(points, index, outward)

    inward = -outward[:, None] * _unit_normals(surface_mesh.triangles_m)
    return ShellSections(inward, sides.face_shell, has_inside)


@dataclass(frozen=True)
class _FillSource:
    """The surface mesh as the fill and the fill check need it."""

    triangles_m: NDArray[np.float64]
    face_weights: NDArray[np.int8] | None
    mesh_volume_m3: float | None
    inward_normals: NDArray[np.float64] | None
    on_boundary: BoundaryTest | None
    structure: ShellStructure
    surface_mesh: SurfaceMesh
    between_voids: BoundaryTest | None = None
    has_material: BoundaryTest | None = None
    by_shell: ShellSections | None = None
    """The inside of each shell, where the material side of the triangles is not known; ``None``
    also when the shells do not tell theirs."""
    check_cell_count: Callable[[int], None] | None = None
    """Called with the number of cells before every fill."""
    ignore_body_gaps_from_cells: int | None = None
    """On a grid of at least so many cells, :meth:`check` leaves out the closed gaps between
    separate bodies; ``None``: on none."""

    @cached_property
    def body_of_face(self) -> NDArray[np.int64] | None:
        """The separate body of every triangle; ``None`` for a model of one shell or without
        known bodies."""
        if len(self.structure.shells) < 2:
            return None
        return separate_bodies(self.surface_mesh, self.structure)

    @cached_property
    def contacts(self) -> SurfaceContacts | None:
        """The surface for the edge test; ``None`` when the material side is not known."""
        if self.inward_normals is None:
            return None
        # From the ordered triangles: at a corner whose growth rate lies on a limit the rounding
        # decides, and it must not depend on the list.
        triangles, position = self.ordered.triangles_m, self.ordered.position
        inward = _unit_normals(triangles)
        given = self.inward_normals[position]
        inward *= np.sign(np.einsum("ij,ij->i", inward, given))[:, None]
        test = self.on_boundary
        if test is None:
            return SurfaceContacts(triangles, inward)

        def on_boundary(points: NDArray[np.float64], index: NDArray[np.int64]) -> NDArray[np.bool_]:
            return test(points, position[index])

        return SurfaceContacts(triangles, inward, on_boundary)

    @cached_property
    def ordered(self) -> OrderedTriangles:
        """The triangles in the order of their coordinates, for the surface samples."""
        return OrderedTriangles.of(self.triangles_m)

    @classmethod
    def of(cls, surface_mesh: SurfaceMesh) -> _FillSource:
        structure = find_shells(surface_mesh)
        weights = structure.face_weights
        triangles = surface_mesh.triangles_m
        # With known roles the reference volume counts every body once, overlaps included,
        # as the stacked voxel volume does. Otherwise there is none: the signed volume of
        # triangles that face both ways means nothing, and no finer grid would come closer.
        volume = structure.material_volume_m3 if weights is not None else None
        inward: NDArray[np.float64] | None = None
        if weights is not None:
            # The material lies behind the normal times the weight (ShellStructure).
            inward = -weights[:, None] * _unit_normals(triangles)
        on_boundary: BoundaryTest | None = None
        between_voids: BoundaryTest | None = None
        has_material: BoundaryTest | None = None
        by_shell: ShellSections | None = None
        if weights is None:
            parity = ParitySurface(surface_mesh)
            on_boundary = parity
            by_shell = _shell_sections(surface_mesh, parity)
        else:
            crossed = crossed_shells(surface_mesh, structure)
            if len(structure.shells) > 1 or crossed.any():
                boundary = MaterialBoundary(surface_mesh, structure, self_crossing=crossed)
                on_boundary = boundary
                between_voids, has_material = boundary.between_voids, boundary.has_material
        return cls(
            triangles,
            weights,
            volume,
            inward,
            on_boundary,
            structure,
            surface_mesh,
            between_voids,
            has_material,
            by_shell,
        )

    def fill(self, layout: GridLayout, largest_coordinate_m: float = 0.0) -> MaterialFill:
        if self.check_cell_count is not None:
            self.check_cell_count(layout.cell_count)
        return fill_material(
            self.triangles_m, layout, self.face_weights, largest_coordinate_m=largest_coordinate_m
        )

    def estimate(self, grid: VoxelGrid, parallel: int) -> WallEstimate | None:
        """The thinnest-wall estimate on ``grid``, without the flanks of acute edges.

        See "Acute edges" in :mod:`mrfoundry.mesh.resolution`. When the material side of
        the triangles is not known, or a voxel center has no contact, the ridge test on the
        grid alone decides.
        """
        contacts = self.contacts
        if contacts is None:
            return estimate_thinnest_wall(grid, parallel=parallel)
        origin_m, spacing_m = np.asarray(grid.origin_m), np.asarray(grid.spacing_m)

        def is_edge(index: tuple[int, int, int]) -> bool:
            center_m = origin_m + (np.asarray(index) + 0.5) * spacing_m
            return contacts.grows_faster(center_m, grid.max_spacing_m, EDGE_GROWTH_RATE)

        def taper_fall(index: tuple[int, int, int]) -> float | None:
            center_m = origin_m + (np.asarray(index) + 0.5) * spacing_m
            return contacts.taper_fall_m(center_m, grid.max_spacing_m, SECTION_GROWTH_RATE)

        return estimate_thinnest_wall(
            grid, parallel=parallel, is_edge=is_edge, taper_fall=taper_fall
        )

    def check(self, filled: MaterialFill, thin_section_m: float | None) -> FillCheck:
        """The fill check; ``thin_section_m`` as in :func:`check_fill`. It accepts the closed gaps
        between bodies as :attr:`ignore_body_gaps_from_cells` says."""
        fill = self._check(filled, thin_section_m)
        grid, least = filled.grid, self.ignore_body_gaps_from_cells
        if least is None or grid.cell_count < least or fill.gaps_resolved or not grid.mask.any():
            return fill
        if self.body_of_face is None:
            return fill
        within = self.closed_gap_share_within(self.body_of_face, grid)
        return dataclasses.replace(
            fill, accepted_gap_fraction=fill.unresolved_gap_fraction - within
        )

    def closed_gap_share_within(
        self, body_of_face: NDArray[np.int64], grid: VoxelGrid, parallel: int = 1
    ) -> float:
        """The part of the closed gaps of :meth:`check` that lies within single bodies."""
        return closed_gap_share_within_bodies(
            self.surface_mesh,
            grid,
            body_of_face,
            self.on_boundary,
            between_voids=self.between_voids,
            has_material=self.has_material,
            material_known=self.inward_normals is not None,
            ordered=self.ordered,
            parallel=parallel,
        )

    def joined_bodies_hide_a_wall(
        self, grid: VoxelGrid, estimate: WallEstimate, parallel: int
    ) -> bool:
        """Whether the grid joins separate bodies and the model has a thinner place than the
        estimate allows, such as a plate that counts as a part of the block above it. A pin or
        rib clearly lower than it is wide does not count here. It has a warning of its own, unless
        it is too low for the grid."""
        if self.body_of_face is None:
            return False
        near = near_bodies(self.surface_mesh, grid, self.body_of_face, parallel=parallel)
        if not any(pair.joined for pair in near):
            return False
        return self.narrow_place(_narrow_limit_m(estimate), parallel) is not None

    def _check(self, filled: MaterialFill, thin_section_m: float | None) -> FillCheck:
        if (
            self.mesh_volume_m3 is not None
            and self.mesh_volume_m3 <= 0.0
            and any(shell.role is ShellRole.VOID for shell in self.structure.shells)
        ):
            raise NegativeMaterialError
        return check_fill(
            filled.grid,
            self.triangles_m,
            self.mesh_volume_m3,
            voxel_volume_m3=filled.stacked_volume_m3,
            inward_normals=self.inward_normals,
            on_boundary=self.on_boundary,
            between_voids=self.between_voids,
            has_material=self.has_material,
            thin_section_m=thin_section_m,
            ordered=self.ordered,
            by_shell=self.by_shell,
        )

    def narrow_place(self, limit_m: float, threads: int) -> NarrowPlace | None:
        """A place of the mesh that is thinner than the limit, other than a low pin or rib."""
        if self.inward_normals is None:
            return None
        return narrowest_place(
            self.surface_mesh,
            limit_m,
            self.inward_normals,
            on_boundary=self.on_boundary,
            threads=threads,
        )

    def narrow_places(
        self, estimate: WallEstimate, spacing_m: tuple[float, float, float], threads: int
    ) -> tuple[NarrowPlace | None, NarrowPlace | None]:
        """A place of the mesh that is thinner than the estimate allows, and a thinner pin or rib
        that is narrow only at its foot (:mod:`mrfoundry.mesh.narrow_places`)."""
        if self.inward_normals is None:
            return None, None
        limit_m = _narrow_limit_m(estimate)
        place = self.narrow_place(limit_m, threads)
        if place is not None:
            # Within the tolerance of the ball it would be the same place, or one just as narrow.
            limit_m = (1.0 - BALL_TOLERANCE) * place.thickness_m
        low = narrowest_low_place(
            self.surface_mesh,
            limit_m,
            self.inward_normals,
            spacing_m,
            on_boundary=self.on_boundary,
            threads=threads,
        )
        return place, low

    def finer_grid_helps(self, grid: VoxelGrid, fill: FillCheck) -> bool:
        """Whether the grid lost part of the solid or a gap that a finer grid can bring back."""
        if fill.resolved:
            return False
        if self.face_weights is not None or not fill.gaps_resolved:
            return True
        assert self.on_boundary is not None  # the parity test, without face weights
        return finer_grid_finds_surface(grid, self.triangles_m, self.on_boundary, self.ordered)

    def locate(self, grid: VoxelGrid, thin_section_m: float | None) -> LocatedFillCheck:
        """The fill check located on the triangles; arguments as in :meth:`check`."""
        return locate_fill_check(
            grid,
            self.triangles_m,
            inward_normals=self.inward_normals,
            on_boundary=self.on_boundary,
            between_voids=self.between_voids,
            has_material=self.has_material,
            thin_section_m=thin_section_m,
            ordered=self.ordered,
            by_shell=self.by_shell,
        )

    def thinner_section(
        self, grid: VoxelGrid, estimate: WallEstimate, min_voxels: float
    ) -> SectionShare | None:
        """A section thinner than the estimate allows, which its ridges do not show.

        The estimate states that the thinnest wall lies within its uncertainty ``u`` of
        ``t`` (:attr:`~mrfoundry.mesh.resolution.WallEstimate.uncertainty_m`). When more
        than the tolerated share of the surface lies on sections thinner than ``t - u``
        (:func:`~mrfoundry.mesh.fill_check.sections_thinner_than`), a thinner section has no
        ridge the estimate takes: a web shorter than it is thick between two thicker
        sections has none, since the distance field rises from it into both (in the review
        of #306 a 12 mm web 6 mm tall between two 30 mm flanges was reported as a 30.6 mm
        thinnest wall without a warning).

        The surface is sampled as for a grid with ``(t - u) / min_voxels`` voxels (but not
        finer than ``grid``): the threshold then spans ``min_voxels`` of them, so the samples
        are as dense relative to it as those of the thin-section measure of the fill check
        relative to its threshold of ``min_voxels`` voxels of the grid. On a large threshold
        that is too few points for a share near the tolerance, so a minimum number is taken,
        and the order of the triangles in the file does not matter (issue #2618). Sampling
        as densely as the grid would only add cost: on the 0.3 mm grid of a 12 mm web it
        took 1.2 s.

        Args:
            grid: The grid the estimate was taken on.
            estimate: The thinnest-wall estimate.
            min_voxels: Required voxels across the thinnest wall.

        Returns:
            The share of the surface on sections thinner than ``t - u``, with the section
            thickness at the tolerated share, or ``None`` when the share is tolerated, the
            estimate states no uncertainty (it then has too few voxels and is warned about) or
            neither the material side of the triangles nor the inside of their shells is known.
        """
        uncertainty = estimate.uncertainty_m
        if (self.inward_normals is None and self.by_shell is None) or uncertainty is None:
            return None
        lower = estimate.thickness_m - uncertainty
        if not lower > 0.0:
            return None
        sample_m = max(lower / min_voxels, grid.max_spacing_m)
        share = sections_thinner_than(
            self.triangles_m,
            self.inward_normals,
            lower,
            (sample_m, sample_m, sample_m),
            on_boundary=self.on_boundary,
            between_voids=self.between_voids,
            has_material=self.has_material,
            for_warning=True,
            ordered=self.ordered,
            by_shell=self.by_shell,
        )
        return None if share.within_tolerance else share


def _denser_spacing(
    fill_source: _FillSource,
    bounds: NDArray[np.float64],
    alignment: Alignment,
    fill: FillCheck,
    min_voxels: float,
) -> tuple[float, bool]:
    """The voxel edge to propose where the grid does not resolve the thin sections.

    The edge that puts ``min_voxels`` voxels across the section measured at the tolerated
    share. Next to a sharp edge that section is measured too thick on a coarse grid
    (:attr:`~mrfoundry.mesh.fill_check.FillCheck.thin_section_target_m`), so the
    thin-section measure is taken for the grid of the proposed edge, as the fill check of
    that grid would take it, and the edge follows from the section measured there until the
    share is within the tolerance. This needs the surface and the layout only, not the
    grid. It is bounded like the passes of the automatic spacing.

    Returns:
        The edge, rounded down, and whether the measure passes on its grid.
    """
    section_m = fill.thin_section_target_m
    assert section_m is not None  # the share exceeds the tolerance
    for _ in range(MAX_ESTIMATE_PASSES):
        spacing = _rounded_down(section_m / min_voxels)
        try:
            spacings = layout_voxel_grid(bounds, spacing, alignment).spacing_m
        except ValueError:  # no grid of this edge takes the alignment
            return spacing, False
        share = sections_thinner_than(
            fill_source.triangles_m,
            fill_source.inward_normals,
            min_voxels * max(spacings),
            spacings,
            on_boundary=fill_source.on_boundary,
            between_voids=fill_source.between_voids,
            has_material=fill_source.has_material,
            ordered=fill_source.ordered,
            by_shell=fill_source.by_shell,
        )
        if share.within_tolerance:
            return spacing, True
        assert share.section_m is not None  # set whenever the share exceeds the tolerance
        section_m = share.section_m
    return _rounded_down(section_m / min_voxels), False


def _thinner(found: _Pass, before: _Pass) -> bool:
    """Whether a pass shows a wall thinner than an earlier estimate allows."""
    if found.estimate is None or before.estimate is None:
        return False
    uncertainty_m = before.estimate.uncertainty_m or 0.0
    return found.estimate.thickness_m < before.estimate.thickness_m - uncertainty_m


def _thinner_earlier(
    passes: tuple[EstimatePass, ...], estimate: WallEstimate, min_voxels: float
) -> float | None:
    """The thinnest wall that a pass up to the selected one found with ``min_voxels`` voxels
    across it, when it is thinner than the estimate allows. A later pass was tried and rejected.

    A narrow place under a pointed tip, such as the end of a drilled hole, is a ridge on some
    grids only, so the pass that ends the search can miss it.
    """
    uncertainty_m = estimate.uncertainty_m
    if uncertainty_m is None:
        return None
    enough = min_voxels * (1.0 - DISTANCE_FIELD_RTOL)
    found = [
        each.thinnest_wall_m
        for each in passes[: next((i + 1 for i, p in enumerate(passes) if p.selected), None)]
        if each.thinnest_wall_m is not None and each.thinnest_wall_m >= enough * each.spacing_m
    ]
    thinnest_m = min(found, default=math.inf)
    return thinnest_m if thinnest_m < estimate.thickness_m - uncertainty_m else None


def _auto_spacing(
    fill_source: _FillSource,
    bounds: NDArray[np.float64],
    alignment: Alignment,
    min_voxels: float,
    padding_voxels: int,
    max_cells: int,
    parallel: int,
) -> _Refinement:
    """Refine the grid until the thinnest-wall estimate settles (see the module docstring)."""
    extents = bounds[1] - bounds[0]
    # Together the two alignments can make the voxels half as long on the axis of a plane.
    planes_shape_voxels = alignment.bounding_box and bool(alignment.planes)

    def largest_edge(spacing: float) -> float:
        """The largest voxel edge that the planes leave of ``spacing``; 0 if none fits."""
        if not planes_shape_voxels:
            return spacing
        aligned = _aligned_spacing(bounds, spacing, alignment, max_cells)
        if aligned is None:
            return 0.0
        return max(layout_voxel_grid(bounds, aligned, alignment).spacing_m)

    spacing = float(extents.min()) / _FIRST_PASS_CELLS_ACROSS_MIN_EXTENT
    records: list[EstimatePass] = []
    # The last estimate that had at least min_voxels voxels across: only such an estimate
    # can confirm the next one.
    reference: WallEstimate | None = None
    reference_grid: tuple[tuple[int, int, int], tuple[float, float, float]] | None = None
    # Whether an earlier pass gave an estimate: from then on the passes only refine.
    estimated_before = False
    # A settled pass finer than needed, kept while one coarser pass is tried.
    finer: _Pass | None = None
    selected: _Pass | None = None
    # A settled pass whose estimate leaves out a thinner section, kept while finer grids are
    # tried for that section ("Sections without a ridge" in the module docstring).
    before_section: _Pass | None = None
    stable = False
    for index in range(MAX_ESTIMATE_PASSES):
        layout, used = _fit_cell_limit(bounds, spacing, alignment, padding_voxels, max_cells)
        limited = used > spacing * (1.0 + COUNT_RTOL)
        filled = fill_source.fill(layout)
        grid = filled.grid
        estimate = fill_source.estimate(grid, parallel)
        fill = fill_source.check(filled, min_voxels * grid.max_spacing_m)
        lost = fill_source.finer_grid_helps(grid, fill)
        resolved = not lost and fill.sections_resolved
        current = _Pass(grid, estimate, fill, spacing, used, limited, index)
        change: float | None = None
        laid_out = (grid.shape, grid.spacing_m)
        # The cell limit can lead back to the grid of the reference estimate, which then
        # confirms nothing.
        if estimate is not None and reference is not None and laid_out != reference_grid:
            coarser = max(estimate.spacing_m, reference.spacing_m)
            change = abs(estimate.thickness_m - reference.thickness_m) / coarser
        records.append(
            EstimatePass(
                spacing_m=grid.max_spacing_m,
                shape=grid.shape,
                thinnest_wall_m=None if estimate is None else estimate.thickness_m,
                hidden_thickness_m=None if estimate is None else estimate.hidden_thickness_m,
                change_voxels=change,
                fill_check=fill,
            )
        )
        settled = (
            estimate is not None
            and resolved
            and _settled(estimate, change, min_voxels, coarser_try=finer is not None)
        )
        if finer is not None:
            # The coarser try: keep it if it confirms the finer pass, else keep the finer.
            assert finer.estimate is not None  # a settled pass has an estimate
            confirms = (
                settled and estimate is not None and _confirms_finer(estimate, finer.estimate)
            )
            selected, stable = (current if confirms else finer), True
            break
        if estimate is None:
            selected = current
            if limited:
                break
            spacing = used / HIDDEN_RIDGE_REFINEMENT_RATIO
            continue
        if settled and before_section is None and not limited and index + 1 < MAX_ESTIMATE_PASSES:
            section = fill_source.thinner_section(grid, estimate, min_voxels)
            if section is not None and section.section_m is not None:
                needed = section.section_m / (min_voxels + SECTION_EXTRA_VOXELS)
                if largest_edge(needed) < grid.max_spacing_m / COARSEST_REPEAT_RATIO:
                    before_section = selected = current
                    reference, reference_grid = None, None
                    spacing, estimated_before = needed, True
                    continue
        elif settled and before_section is not None and not _thinner(current, before_section):
            # The finer grid does not show the section as a wall either: back to the earlier one.
            current = before_section
            assert current.estimate is not None  # a settled pass has an estimate
            grid, estimate = current.grid, current.estimate
            laid_out = (grid.shape, grid.spacing_m)
        if settled:
            target = _flat_wall_spacing(estimate, min_voxels)
            # A coarser grid would hide a hidden ridge again, so keep the grid that shows it.
            coarsen = (
                estimate.spacing_m * MAX_OVERRESOLUTION * (1.0 + DISTANCE_FIELD_RTOL)
                < largest_edge(target)
                and estimate.hidden_max_distance_m is None
                and index + 1 < MAX_ESTIMATE_PASSES
            )
            if coarsen:
                finer, reference, spacing = current, estimate, target
                reference_grid = laid_out
                continue
            selected, stable = current, True
            break
        selected = current
        if limited:
            break
        confirmed = _stable(estimate, change) and not _hidden_ridge_open(estimate) and resolved
        spacing = _next_spacing(
            estimate,
            min_voxels,
            finest_edge_m=min(grid.spacing_m) if planes_shape_voxels else None,
            refining=estimated_before,
            confirmed=confirmed,
        )
        if lost:
            # A wall that vanished from the grid or a gap that closed on it: only a finer
            # grid can bring it back.
            spacing = min(spacing, grid.max_spacing_m / UNRESOLVED_REFINEMENT_RATIO)
        elif not resolved:
            # Sections with too few voxels across them that the estimate does not see:
            # the spacing that gives them the required voxels, and at least a refinement.
            section_m = fill.thin_section_target_m
            assert section_m is not None  # set whenever the share exceeds the tolerance
            spacing = min(
                spacing, section_m / min_voxels, grid.max_spacing_m / CONFIRMED_REFINEMENT_RATIO
            )
        elif estimate.voxels_across >= min_voxels * (1.0 - DISTANCE_FIELD_RTOL):
            reference, reference_grid = estimate, laid_out
        h = grid.max_spacing_m
        if spacing > h and h / MIN_REFINEMENT_RATIO < largest_edge(spacing) < (
            h * MIN_REFINEMENT_RATIO * (1.0 - DISTANCE_FIELD_RTOL)
        ):
            # The planes bring the coarser grid back to this one, or close to it: such a grid
            # would not be an independent check (issue #2249).
            spacing = h / MIN_REFINEMENT_RATIO
        estimated_before = True
    assert selected is not None  # the loop runs at least once
    if not stable and before_section is not None and not _thinner(selected, before_section):
        selected, stable = before_section, True
    if selected.estimate is None:
        raise CellLimitError(
            "no voxel center lies inside the solid even at the finest spacing allowed by "
            "the cell limit; give spacing_m explicitly or raise max_cells"
        )
    passes = tuple(
        dataclasses.replace(record, selected=i == selected.index)
        for i, record in enumerate(records)
    )
    return _Refinement(selected=selected, passes=passes, stable=stable)


def _spacing_for_cells(
    bounds: NDArray[np.float64], alignment: Alignment, padding_voxels: int, cells: int
) -> float | None:
    """Spacing of a grid with about ``cells`` cells and no more, ``None`` when there is none."""
    # The bounding box alone would have this many cells. With the padding there are more, and
    # _fit_cell_limit goes back to the first grid that has few enough.
    start = float(np.prod(np.cbrt(bounds[1] - bounds[0]))) / math.cbrt(cells)
    if not (math.isfinite(start) and start > 0.0):
        return None
    try:
        return _fit_cell_limit(bounds, start, alignment, padding_voxels, cells)[1]
    except CellLimitError:
        return None


def _unsettled_warning(refinement: _Refinement, max_cells: int) -> RuleWarning:
    """Warning that the automatic thinnest-wall estimate is unreliable (rule 11)."""
    estimate = refinement.selected.estimate
    assert estimate is not None  # _auto_spacing raises otherwise
    change = refinement.passes[refinement.selected.index].change_voxels
    advice = EXPLICIT_INPUT_ADVICE
    if refinement.selected.limited:
        advice = EXPLICIT_WALL_ADVICE
        stop = f"the cell limit of {max_cells} cells stopped the grid refinement"
    else:
        stop = f"it did not settle in {len(refinement.passes)} grid refinement passes"
    details = [
        f"the thinnest-wall estimate ({mm_text(estimate.thickness_m)} mm on "
        f"{mm_text(estimate.spacing_m)} mm voxels) is unreliable: {stop}"
    ]
    if change is not None:
        change_text, allowed_text = outside_limit_texts(
            change, ESTIMATE_STABILITY_VOXELS, side="above", value_spec=".2f"
        )
        details.append(
            f"it changed by {change_text} voxels in the last pass (at most {allowed_text} allowed)"
        )
    hidden = estimate.hidden_thickness_m
    if hidden is not None and _hidden_ridge_open(estimate):
        details.append(
            f"a section of about {mm_text(hidden)} mm next to a thicker one is resolved by too "
            "few voxels to tell whether it is a thinner wall"
        )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=WALL_ESTIMATE_QUANTITY,
        value=change,
        valid_range=ValidityRange(min=0.0, max=ESTIMATE_STABILITY_VOXELS, unit="1"),
        message="; ".join(details) + f"; {advice}",
    )


_NO_FINER_ONE = "a finer one is not possible for this model"
"""End of the cell limit warning."""


class _Warning(Protocol):
    """A warning of a grid, or one stored with an analysis."""

    @property
    def quantity(self) -> str | None: ...

    @property
    def message(self) -> str: ...


def finer_spacing_possible(warnings: Iterable[_Warning]) -> bool:
    """Whether a grid with these warnings could have a finer voxel spacing: not when the cell limit
    set it.

    Also ``True`` for an analysis stored by an earlier version, whose cell limit warning does not
    say so. The other warnings stored with it advise a finer spacing, and the same warning of an
    analysis made now must have the same text to be listed once.
    """
    return not any(
        w.quantity == CELL_LIMIT_QUANTITY and w.message.endswith(_NO_FINER_ONE) for w in warnings
    )


def _cell_limit_warning(used_m: float, target_m: float, max_cells: int) -> RuleWarning:
    used_text, target_text = outside_limit_texts(m_to_mm(used_m), m_to_mm(target_m), side="above")
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=CELL_LIMIT_QUANTITY,
        value=used_m,
        valid_range=ValidityRange(min=0.0, max=target_m, unit="m"),
        message=(
            f"the cell limit of {max_cells} cells forces a voxel spacing of "
            f"{used_text} mm instead of {target_text} mm; {_NO_FINER_ONE}"
        ),
    )


def _coordinate_band_warning(
    bounds_m: NDArray[np.float64], spacing_m: tuple[float, float, float]
) -> RuleWarning | None:
    """Warning that float32 rounding of the coordinates may change the mask (rule 11)."""
    largest = max_abs_coordinate_m(bounds_m)
    band = float(np.max(coordinate_band_voxels(largest, spacing_m, capped=False)))
    if band <= MAX_COORDINATE_BAND_VOXELS:
        return None
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity="coordinate_band_voxels",
        value=band,
        valid_range=ValidityRange(min=0.0, max=MAX_COORDINATE_BAND_VOXELS, unit="1"),
        message=(
            f"the model reaches {mm_text(largest)} mm from the origin, which is large compared "
            f"with the voxel spacing of {mm_text(min(spacing_m))} mm: rounding its coordinates to "
            "float32 (as an STL file stores them) may move a face to the other side of a "
            "voxel center, so the same model stored with other precision may give a "
            "different mask; move the model nearer the origin"
        ),
    )


def generate_voxel_grid(
    surface_mesh: SurfaceMesh,
    spacing_m: ArrayLike | None = None,
    *,
    alignment: Alignment = DEFAULT_ALIGNMENT,
    min_voxels_across_wall: float = MIN_VOXELS_ACROSS_WALL,
    thinnest_wall_m: float | None = None,
    padding_voxels: int = 1,
    max_cells: int = MAX_CELLS,
    parallel: int = 1,
    locate_quality: bool = False,
    finer_possible: bool = True,
    refine_to_cells: int | None = None,
    check_cell_count: Callable[[int], None] | None = None,
) -> GeneratedVoxelGrid:
    """Generate a voxel grid of a closed surface mesh (see the module docstring).

    Args:
        surface_mesh: Watertight surface mesh in meters (ADR 0008: the one surface-mesh
            type, as returned by the model import or built for T0 solids).
        spacing_m: Voxel edge length, one value or one per axis, or ``None`` to choose it
            from the thinnest wall. The bounding-box alignment may reduce it per axis.
        alignment: Grid placement; by default the bounding-box faces lie on voxel faces.
        min_voxels_across_wall: Required voxels across the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest relevant wall. When given it is
            used as given, both for choosing and for checking the spacing, and no estimate
            is made.
        padding_voxels: Empty voxel layers on each side; an integer, at least 1.
        max_cells: Software limit on the number of cells; an integer.
        parallel: Number of threads, an integer, at least 1. The distance transforms of the
            thinnest-wall estimate do not use it
            (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        locate_quality: Also locate the fill check on the triangles of the surface mesh
            (:attr:`GeneratedVoxelGrid.located_fill_check`). The result is that of
            :func:`locate_grid_quality` for ``surface_mesh`` and the returned grid, but
            taken from the surface data the generator has already prepared: the shell
            search and the watertightness check are not repeated (issue #1433). Every
            other field of the result is the same as without it.
        finer_possible: ``False`` when a limit of the caller allows no finer spacing than the
            given one: no warning then advises it, as when ``max_cells`` sets the spacing.
        refine_to_cells: For the automatic spacing: refine a grid that needs fewer cells for its
            thinnest wall up to about this many, padding included ("Finer than the wall needs"
            in the module docstring). An integer, at least 1. It has no effect on a given spacing
            and never takes the grid above ``max_cells``.
        check_cell_count: Called with the number of cells before each pass of the grid, for
            example to refuse it for its memory (:data:`FILL_BYTES_PER_CELL`); raises to stop. A
            pass of the automatic spacing can have many times the cells of the returned grid.

    Returns:
        The grid with its generation parameters, thinnest wall and warnings.

    Raises:
        TypeError: If a spacing value, ``min_voxels_across_wall`` or ``thinnest_wall_m`` is
            not a real number or is a bool, or ``padding_voxels``, ``max_cells`` or
            ``parallel`` is not an integer or is a bool (a float such as ``1e8`` or NaN
            included). The result records the reals as ``float`` and the integers as ``int``.
        ValueError: For an open mesh, invalid parameters (including a
            ``thinnest_wall_m / min_voxels_across_wall`` that underflows to zero or
            overflows, or a ``thinnest_wall_m`` that is not a finite number of voxels of
            the explicit spacing), an alignment that cannot be satisfied, or an explicit
            spacing that exceeds ``max_cells`` (:class:`~mrfoundry.mesh.errors.CellLimitError`,
            also when no grid within ``max_cells`` is found for the automatic spacing). Also
            when the thinnest wall is estimated (no ``thinnest_wall_m`` is given) and the grid
            is outside the float32 range of the distance transform (see
            :func:`~mrfoundry.mesh.resolution.check_edt_float32_range`).
    """
    require_watertight(surface_mesh)
    # The arguments are used and recorded as the float or int they convert to, so the
    # provenance is plain JSON; a bool, a string or a float count is refused (issue #1667).
    min_voxels = _real_as_float(min_voxels_across_wall, "min_voxels_across_wall")
    if not (math.isfinite(min_voxels) and min_voxels > 0.0):
        raise ValueError(
            f"min_voxels_across_wall must be positive and finite, got {min_voxels_across_wall!r}"
        )
    given_wall_m: float | None = None
    if thinnest_wall_m is not None:
        given_wall_m = _real_as_float(thinnest_wall_m, "thinnest_wall_m")
        if not (math.isfinite(given_wall_m) and given_wall_m > 0.0):
            raise ValueError(
                f"thinnest_wall_m must be positive and finite, got {thinnest_wall_m!r}"
            )
    min_voxels_across_wall, thinnest_wall_m = min_voxels, given_wall_m
    padding_voxels = _integer(padding_voxels, "padding_voxels")
    if padding_voxels < 1:
        raise ValueError("padding_voxels must be at least 1 (an empty layer around the solid)")
    max_cells = _integer(max_cells, "max_cells")
    if max_cells < (1 + 2 * padding_voxels) ** 3:
        raise ValueError(f"max_cells={max_cells} is too small for any grid")
    parallel = _integer(parallel, "parallel")
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    if refine_to_cells is not None:
        refine_to_cells = _integer(refine_to_cells, "refine_to_cells")
        if refine_to_cells < 1:
            raise ValueError("refine_to_cells must be at least 1")
    fill_source = dataclasses.replace(
        _FillSource.of(surface_mesh), check_cell_count=check_cell_count
    )
    corners = fill_source.triangles_m.reshape(-1, 3)
    bounds = np.stack([corners.min(axis=0), corners.max(axis=0)])

    warnings: list[RuleWarning] = []
    thickness: float | None = thinnest_wall_m
    source: WallSource | None = "given" if thinnest_wall_m is not None else None
    estimate: WallEstimate | None = None
    passes: tuple[EstimatePass, ...] = ()
    stable: bool | None = None
    fill: FillCheck | None = None
    filled: MaterialFill | None = None
    # The grid to return when it is finer than the one that the wall is estimated on.
    finer: GridLayout | None = None
    finest_m: float | None = None
    if refine_to_cells is not None and spacing_m is None:
        cells = min(refine_to_cells, max_cells)
        finest_m = _spacing_for_cells(bounds, alignment, padding_voxels, cells)

    if spacing_m is not None:
        mode: SpacingMode = "explicit"
        requested = _requested_spacing(spacing_m)
        extent = bounds[1] - bounds[0]
        if not all(math.isfinite(float(e) / h) for e, h in zip(extent, requested, strict=True)):
            # Too fine to even count the cells (e.g. 1e-310 m): certainly above the limit.
            raise CellLimitError(
                f"the grid would have more cells than a float can count, more than "
                f"max_cells={max_cells}; use a coarser spacing or raise max_cells"
            )
        layout = layout_voxel_grid(bounds, requested, alignment, padding_voxels=padding_voxels)
        if layout.cell_count > max_cells:
            raise CellLimitError(
                f"the grid would have {_count_above_limit_text(layout.cell_count, max_cells)} "
                f"cells, more than max_cells={max_cells}; use a coarser spacing or raise max_cells"
            )
        filled = fill_source.fill(layout)
        grid = filled.grid
        if thickness is None:
            estimate = fill_source.estimate(grid, parallel)
    elif thickness is not None:
        mode = "auto"
        target = thickness / min_voxels_across_wall
        if not (math.isfinite(target) and target > 0.0):
            raise ValueError(
                f"thinnest_wall_m / min_voxels_across_wall = {thickness!r} / "
                f"{min_voxels_across_wall!r} m is not a usable voxel spacing (it must be "
                "positive and finite)"
            )
        # Of a wall far thicker than the model the voxels of a fine grid can be too many to count.
        if finest_m is not None and math.isfinite(thickness / finest_m):
            target = min(target, finest_m)
        requested = _isotropic(target)
        layout, used = _fit_cell_limit(bounds, target, alignment, padding_voxels, max_cells)
        if used > target * (1.0 + COUNT_RTOL):
            warnings.append(_cell_limit_warning(used, target, max_cells))
        filled = fill_source.fill(layout)
        grid = filled.grid
    else:
        mode = "auto"
        # More voxels are one step from the settled grid, below: the search does not aim at them.
        search_voxels = min(min_voxels_across_wall, MIN_VOXELS_ACROSS_WALL)
        every_gap = fill_source
        # Without the material side of the triangles no search on the mesh can tell a hidden wall.
        if every_gap.inward_normals is not None:
            fill_source = dataclasses.replace(
                every_gap, ignore_body_gaps_from_cells=BODY_GAP_SEARCH_CELLS
            )

        def search(source: _FillSource) -> _Refinement:
            return _auto_spacing(
                source, bounds, alignment, search_voxels, padding_voxels, max_cells, parallel
            )

        refinement = search(fill_source)
        selected = refinement.selected
        if (
            fill_source is not every_gap
            and selected.estimate is not None
            and selected.grid.cell_count >= BODY_GAP_SEARCH_CELLS
            and fill_source.joined_bodies_hide_a_wall(selected.grid, selected.estimate, parallel)
        ):
            fill_source = every_gap
            refinement = search(fill_source)
            selected = refinement.selected
        grid, estimate, passes = selected.grid, selected.estimate, refinement.passes
        assert estimate is not None  # _auto_spacing raises otherwise
        fill = selected.fill
        stable = refinement.stable
        requested = _isotropic(selected.requested_m)
        if selected.limited:
            warnings.append(_cell_limit_warning(selected.used_m, selected.requested_m, max_cells))
        else:
            target = math.inf if finest_m is None else finest_m
            if stable and min_voxels_across_wall > search_voxels:
                target = min(target, estimate.thickness_m / min_voxels_across_wall)
            if target * (1.0 + DISTANCE_FIELD_RTOL) < grid.max_spacing_m:
                layout, used = _fit_cell_limit(bounds, target, alignment, padding_voxels, max_cells)
                if used > target * (1.0 + COUNT_RTOL):
                    warnings.append(_cell_limit_warning(used, target, max_cells))
                if max(layout.spacing_m) < grid.max_spacing_m:
                    finer, requested = layout, _isotropic(target)
        if not refinement.stable:
            warnings.append(_unsettled_warning(refinement, max_cells))

    if fill is None:
        assert filled is not None  # the explicit and the given-thickness paths fill once
        # A given thickness is the thinnest relevant wall: thinner sections are taken as
        # irrelevant, so the thin-section measure is left out.
        thin = None if source == "given" else min_voxels_across_wall * grid.max_spacing_m
        fill = fill_source.check(filled, thin)
    # A grid at the cell limit cannot be refined, so no warning may advise that.
    finer_possible = finer_possible and finer_spacing_possible(warnings)
    if finest_m is not None and refine_to_cells is not None and refine_to_cells >= max_cells:
        largest_m = max(grid.spacing_m if finer is None else finer.spacing_m)
        finer_possible = finer_possible and largest_m > finest_m * (1.0 + COUNT_RTOL)
    needed_voxels = min_voxels_across_wall
    if mode == "auto":
        needed_voxels = min(needed_voxels, MIN_VOXELS_ACROSS_WALL)
    uncertainty: float | None = None
    if estimate is not None:
        source = "estimated"
        # A grid that lost part of the solid cannot show its thinnest wall: not determined,
        # the fill-check warnings below say why.
        if fill.resolved:
            thickness, uncertainty = estimate.thickness_m, estimate.uncertainty_m
            named_before = len(warnings)
            # An unsettled automatic estimate already names a shallow hidden ridge.
            if not (stable is False and _hidden_ridge_open(estimate)):
                warnings.extend(
                    hidden_section_warnings(
                        estimate, min_voxels=min_voxels_across_wall, finer_possible=finer_possible
                    )
                )
            # A section without a ridge of its own.
            if not (stable is False and _hidden_ridge_open(estimate)) and not any(
                w.quantity == HIDDEN_SECTION_QUANTITY for w in warnings
            ):
                share = fill_source.thinner_section(grid, estimate, needed_voxels)
                if share is not None and share.section_m is not None:
                    warnings.append(
                        thinner_section_warning(
                            share.section_m,
                            estimate,
                            share_text=share.limit_text,
                            min_voxels=min_voxels_across_wall,
                            finer_possible=finer_possible,
                        )
                    )
                elif (earlier_m := _thinner_earlier(passes, estimate, needed_voxels)) is not None:
                    warnings.append(
                        thinner_section_warning(
                            earlier_m,
                            estimate,
                            min_voxels=min_voxels_across_wall,
                            finer_possible=finer_possible,
                        )
                    )
            # A named thinner section that is not counted: the estimate can be too large by more
            # than the voxels tell, so it states no uncertainty (issue #1060).
            if (stable is False and _hidden_ridge_open(estimate)) or any(
                w.quantity == HIDDEN_SECTION_QUANTITY for w in warnings[named_before:]
            ):
                uncertainty = None
            # A low pin is left out where the grid does not contain it: the grid that is returned.
            returned_m = grid.spacing_m if finer is None else finer.spacing_m
            place, low = fill_source.narrow_places(estimate, returned_m, parallel)
            for narrow in (place, low):
                if narrow is None:
                    continue
                # A section of the same thickness is the same place: the warning that also says
                # where it is replaces the other one. Any other section keeps its warning. Beside a
                # low pin that is too small for the grid, the thickness has to agree more closely:
                # within the error of the grid there could be any other section.
                same_m = WALL_ESTIMATE_UNCERTAINTY_VOXELS * estimate.spacing_m
                if (
                    narrow is low
                    and narrow.thickness_m < min_voxels_across_wall * estimate.spacing_m
                ):
                    same_m = 2.0 * BALL_TOLERANCE * narrow.thickness_m  # each can be off by it
                warnings = [
                    w
                    for w in warnings
                    if w.quantity != HIDDEN_SECTION_QUANTITY
                    or w.value is None
                    or abs(w.value - narrow.thickness_m) > same_m
                ]
                warnings.append(
                    narrow_place_warning(
                        narrow,
                        estimate.thickness_m,
                        grid.max_spacing_m,
                        min_voxels=min_voxels_across_wall,
                    )
                )
                uncertainty = None
    if finer is not None:
        # From here on the grid that is returned; the wall stays that of the settled one, also when
        # this grid closes a gap between bodies that the settled one kept open.
        if fill_source.ignore_body_gaps_from_cells is not None:
            fill_source = dataclasses.replace(fill_source, ignore_body_gaps_from_cells=0)
        filled = fill_source.fill(finer)
        grid = filled.grid
        fill = fill_source.check(filled, needed_voxels * grid.max_spacing_m)
        if not fill.resolved:
            thickness = uncertainty = None
        # Whether a section or a place is resolved is told for this grid.
        warnings = [
            hidden_section_warning_on(
                w,
                grid.spacing_m,
                min_voxels=min_voxels_across_wall,
                finer_possible=finer_possible,
            )
            if w.quantity == HIDDEN_SECTION_QUANTITY
            else narrow_place_warning_on(w, grid.max_spacing_m, min_voxels=min_voxels_across_wall)
            if w.quantity == NARROW_PLACE_QUANTITY
            else w
            for w in warnings
        ]
    count: float | None = None
    band_voxels = wall_count_band_voxels(grid)
    wall_too_coarse = False
    if thickness is not None and source is not None:
        check = wall_resolution_check(
            thickness,
            grid.spacing_m,
            source,
            min_voxels=min_voxels_across_wall,
            band_voxels=band_voxels,
            finer_possible=finer_possible,
        )
        count = check.value
        wall_too_coarse = check.has_warnings
        warnings.extend(check.warnings)
    # The wall check passes a given wall thicker than the model on the coarse grid built
    # for it (issue #327). A wall no thicker than the model that has too few voxels already
    # has the wall warning, which then covers the model too, so it is not repeated. A given
    # wall thicker than the model is always reported, even when the wall check also warns:
    # that warning counts voxels across the given wall, more than there are across the model.
    min_extent_m = float(np.min(bounds[1] - bounds[0]))
    if not wall_too_coarse or (
        thinnest_wall_m is not None
        and given_wall_exceeds_extent(
            thinnest_wall_m, min_extent_m, grid.spacing_m, band_voxels=band_voxels
        )
    ):
        warnings.extend(
            model_extent_warnings(
                min_extent_m,
                grid.spacing_m,
                given_wall_m=thinnest_wall_m,
                min_voxels=min_voxels_across_wall,
                band_voxels=band_voxels,
                finer_possible=finer_possible,
            )
        )
    denser: float | None = None
    confirmed: bool | None = None
    body_of_face = fill_source.body_of_face
    near: tuple[NearBodies, ...] = ()
    if grid.mask.any():
        if body_of_face is not None:
            near = near_bodies(surface_mesh, grid, body_of_face, parallel=parallel)
        # The gap between two bodies has a warning of its own, below: this one leaves it out.
        warned = fill
        if near and body_of_face is not None and not fill.gaps_resolved:
            within = fill_source.closed_gap_share_within(body_of_face, grid, parallel)
            warned = dataclasses.replace(
                fill, unresolved_gap_fraction=within, accepted_gap_fraction=0.0
            )
        warnings.extend(fill_check_warnings(warned, finer_possible=finer_possible))
        # A section thinner than the required voxels that the estimate did not see; when
        # the estimate itself has too few voxels, its own warning already says so.
        if (
            fill.resolved
            and not fill.sections_resolved
            and not any(w.quantity == VOXELS_ACROSS_WALL_QUANTITY for w in warnings)
        ):
            if finer_possible:
                denser, confirmed = _denser_spacing(
                    fill_source, bounds, alignment, fill, min_voxels_across_wall
                )
            warnings.extend(
                thin_section_warnings(
                    fill,
                    denser_spacing_m=denser,
                    confirmed=bool(confirmed),
                    finer_possible=finer_possible,
                )
            )
    else:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity="inside_cells",
                value=0.0,
                valid_range=ValidityRange(min=1.0, max=math.inf, unit="1"),
                message="no voxel center lies inside the solid; the spacing is too coarse",
            )
        )

    near_warning = near_bodies_warning(
        near,
        grid.spacing_m,
        finer_possible=finer_possible,
        gap_spacing_possible=not near
        or not gap_spacing_exceeds_limit(
            narrowest_gap_mm(near),
            bounds,
            alignment,
            padding_voxels=padding_voxels,
            max_cells=max_cells,
        ),
    )
    if near_warning is not None:
        warnings.append(near_warning)

    band_warning = _coordinate_band_warning(bounds, grid.spacing_m)
    if band_warning is not None:
        warnings.append(band_warning)

    # The threshold of the fill check, as locate_grid_quality takes it.
    located = fill_source.locate(grid, fill.thin_section_m) if locate_quality else None

    return GeneratedVoxelGrid(
        grid=grid,
        spacing_mode=mode,
        requested_spacing_m=requested,
        min_voxels_across_wall=float(min_voxels_across_wall),
        max_cells=max_cells,
        thinnest_wall_m=thickness,
        thinnest_wall_source=source,
        voxels_across_thinnest_wall=count,
        warnings=tuple(warnings),
        wall_estimate=estimate,
        estimate_passes=passes,
        estimate_stable=stable,
        fill_check=fill,
        thinnest_wall_uncertainty_m=uncertainty,
        located_fill_check=located,
        surface_mesh=surface_mesh,
        denser_spacing_m=denser,
        denser_spacing_confirmed=confirmed,
        refined_to_cells=refine_to_cells if requested[0] == finest_m else None,
    )


def locate_grid_quality(
    surface_mesh: SurfaceMesh, generated: GeneratedVoxelGrid
) -> LocatedFillCheck:
    """Where on the model the generated grid is too coarse (issue #1147).

    The fill check of :attr:`GeneratedVoxelGrid.fill_check` located on the triangles of the
    surface mesh (:func:`~mrfoundry.mesh.fill_check.locate_fill_check`): surface with no
    inside voxel nearby (a thin wall lost), surface with no outside voxel nearby (a gap
    closed), and surface on sections with fewer voxels across than required (the
    thin-section measure, with the threshold of the fill check: ``min_voxels_across_wall``
    times the largest voxel edge, left out for a given thinnest wall). The same sample
    points, definitions and constants as that fill check, so the located counts sum to its
    shares.

    The thin-section measure is not taken for a given thinnest wall, nor when neither the
    material side of the triangles nor the inside of their shells is known (as in the fill check):
    its flags are then ``None``.
    The flags are ``False`` on triangles without a sample (see
    :class:`~mrfoundry.mesh.fill_check.LocatedFillCheck`).

    ``generated`` must come from ``surface_mesh``: the located counts mean nothing for the
    grid of another mesh. Only a mesh that does not fit in the grid is caught (every
    generated grid has empty voxel layers around the bounding box of its mesh).

    This function prepares the surface mesh again, shell search included. When the grid is
    generated for this purpose, ``generate_voxel_grid(..., locate_quality=True)`` gives the
    same result without that repetition (:attr:`GeneratedVoxelGrid.located_fill_check`).

    Args:
        surface_mesh: The surface mesh the grid was generated from.
        generated: The result of :func:`generate_voxel_grid` for ``surface_mesh``.

    Returns:
        The sample counts and flags of each triangle of ``surface_mesh``.

    Raises:
        ValueError: For an open mesh, or a mesh that does not fit in the grid.
    """
    require_watertight(surface_mesh)
    grid = generated.grid
    require_mesh_in_grid(surface_mesh, grid)
    fill = generated.fill_check
    if fill is not None:
        thin_section_m = fill.thin_section_m
    elif generated.thinnest_wall_source == "given":
        thin_section_m = None
    else:
        thin_section_m = generated.min_voxels_across_wall * generated.grid.max_spacing_m
    return _FillSource.of(surface_mesh).locate(grid, thin_section_m)
