"""Solidification modulus M = V/A of a region of the voxel grid (ADR 0005).

ADR 0005 proposes two ways to get a modulus from the voxel analysis:

1. **V/A of a region** (the basis). A region is a set of voxels inside the solid, given as
   a label array on the grid: the whole casting in M0, a feeding zone once the zones are
   segmented (M1). :func:`region_modulus` computes

   * ``V``: the sum of the volume fractions of the voxels of the region times the voxel
     volume (:func:`mrfoundry.mesh.volume_attribution.attribute_volume`). A voxel that the
     surface cuts counts with the part of it that is metal; one whose center lies outside the
     metal belongs to the region of the nearest voxel inside, of the same body when the model has
     several separate ones. So ``V`` is the volume of the model and not of a voxel
     staircase, wherever the grid lies. For a model whose fractions are not known, ``V`` is
     the number of voxels times the voxel volume, for all regions
     alike (see "Volume" below). Both are called the *voxel volume* of the region;
   * ``A``: the **cooling surface** of the region, the part of the casting surface that
     belongs to the region. It is taken from the surface mesh, not counted from voxel
     faces: the faces of a voxel staircase overestimate the area of an oblique or curved
     surface (by up to a factor of ``sqrt(3)``), however fine the grid. A point of the
     surface belongs to the region of the nearest labeled voxel center in the 3 x 3 x 3
     voxel neighborhood of the voxel that contains it, among those of the same separate
     body (see "Surface attribution" below). Surface with no labeled voxel there, that of a wall
     thinner than a voxel, belongs to the region that has its metal (issue #2528).
   * Only surface on the **boundary of the material** enters ``A``. Where separate bodies
     of the model touch (a riser standing on a face of the casting, a plate split into two
     bodies) or overlap, the faces that lie against or inside another body are surface of
     the mesh but not of the casting: the metal does not cool through them. The same holds for
     a body that runs through itself. See "Internal surface" below.
   * The **contact sections** with neighboring regions are not part of the casting
     surface, so they never enter ``A``: a zone does not cool through the section it shares
     with a neighboring zone. Their area is reported (``contact_area_m2``) for information,
     counted from the voxel faces between the region and another labeled region, so it
     carries the staircase overestimate of an oblique section.

   :func:`casting_modulus` is the M0 case: the whole casting is one region, so ``A`` is the
   area of the casting surface and the contact area is zero.

2. **Shape factor** (a comparison only, never the reported modulus):
   :func:`shape_factor_modulus_m` gives ``r / k`` with ``k`` = 1 for a plate, 2 for a
   cylinder and 3 for a sphere, ``r`` being the radius of the largest inscribed sphere
   (:mod:`.inscribed_radius`). These factors are not literature
   constants: they follow from ``V/A`` of the ideal solids. An infinite plate of thickness
   ``2 r`` has ``V/A = (2 r S) / (2 S) = r``; an infinite cylinder of radius ``r`` has
   ``V/A = (pi r^2 L) / (2 pi r L) = r / 2``; a sphere of radius ``r`` has
   ``V/A = (4/3 pi r^3) / (4 pi r^2) = r / 3``.

Volume
------

:mod:`mrfoundry.mesh.volume_attribution` describes how the volume is split among the regions,
that the regions add up to the casting (up to the estimated error where bodies overlap), and when
the volume is counted in whole voxels instead. The result says which was used
(``RegionModulus.volume_method``) and why (``volume_fallback``), and so do its provenance and a
warning on every region.

**A model drawn as several bodies that overlap, with surfaces that pass through the same voxel**
(a riser that reaches into the casting) is common in practice. The metal in such a voxel is
measured on sample lines (:mod:`mrfoundry.mesh.volume_attribution`, "Bodies that overlap"). A
warning gives the estimated error (``volume_uncertain_share``) above
:data:`MODULUS_VOLUME_SAMPLED_TOLERANCE`. Bodies joined into one in the CAD program do not have
it.

What the exact volume leaves is the place of the border between two regions. Measured on two
cubes joined by a bar (issue #2481; 60 and 62 mm, 60 and 61 mm, automatic spacing and six others
from 4 to 1.5 mm), with the bar along a grid axis: the modulus of a zone is within 0.53 % of
``V/A`` of the geometry with the bar halved, where the voxel count was up to 6.7 % off and gave
the smaller cube the larger modulus on six of the nine grids. Turned against the grid (two random
orientations, 4, 3 and 2 mm voxels), the same cubes still had their zone border up to 39 mm from
the middle of the 82.5 mm bar, because the distance field is the same all along a bar and does not
say where to cut it (issue #2209). The volumes are those of the two parts it was cut into, but a
zone modulus was then up to 6.6 % from the halved bar, and the order of the two moduli could be
reversed.

Surface attribution
-------------------

The part of the casting surface that belongs to a region is found by
:func:`mrfoundry.mesh.surface_attribution.attribute_surface`: the surface mesh is split into
sample points, each with its share of the area, and each point goes to the region of the
nearest labeled voxel center of the same separate body around it. The areas add up to the
area of the surface mesh exactly, so a region that owns the whole surface gets exactly the
mesh area.

A wall thinner than a voxel can lie between the voxel centers, so that no labeled voxel is near
its surface. When ``V`` comes from the volume fractions, its metal is in ``V``, and its surface goes
to the same region: that of the nearest voxel of the casting, at any distance
(``SurfaceAttribution.far_area_by_label_m2``). Both the modulus of the whole casting and, up to the
place of the border between two zones, that of a zone are then those of the model. When the volume
is counted in voxels, the metal of such a wall is not in ``V``, or the mesh does not belong to the
grid (another unit, a shifted model); its surface then stays unattributed and gives a warning.

The method is described in :mod:`mrfoundry.mesh.surface_attribution`; the names
of it used here can also be imported from this module.

Internal surface
----------------

The faces where separate bodies of the model touch or overlap are surface of the mesh but
not of the casting; their area is *internal* (``internal_area_m2``) and enters neither ``A``
nor the unattributed area. So is the area of the inner faces of a body or a void that runs through
itself. Example: a 100 mm cube with a riser of the same footprint, 50 mm
high, as a second body: ``A`` is 800 cm2, as for the fused 100 x 100 x 150 mm block, not the
1000 cm2 of both surfaces. How such surface is recognized, coinciding faces of overlapping
bodies included, is described in :mod:`mrfoundry.mesh.surface_attribution`, "Internal
surface".

Two bodies that touch along a curved face get facets that do not match, and slits stay open between
them. For a model from a STEP file the error of the facets is known, and gaps up to
:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m` wide count as contact (issue #2673). For
other models no gap does, and :mod:`mrfoundry.analysis.closed_gaps` gives a warning.

Warnings (rule 11)
------------------

* The volume of the region deviates from a given reference volume (for the whole
  casting: the volume enclosed by the surface mesh, see "Reference volume of overlapping
  bodies" below) by more than the modulus tolerance :data:`MODULUS_VOLUME_DEVIATION_RTOL`
  (see "Accuracy" below).
* There is no reference volume to compare with (:func:`reference_volume_warning`, given by
  the caller that looked for one), so a wrong volume would not be noticed.
* The volume is counted in whole voxels (:data:`MODULUS_VOLUME_COUNTED_QUANTITIES`), with the
  reason and what to do about it.
* The bodies of the model overlap, and the volume of the region can be off by more than
  :data:`MODULUS_VOLUME_SAMPLED_TOLERANCE` (:data:`MODULUS_VOLUME_SAMPLED_QUANTITY`).
* Casting surface that belongs to no region (``unattributed_area_m2``, ``U``; with a volume
  counted in voxels also all surface that has no labeled voxel near it) is
  missing from the cooling areas, and it could matter for this region. Nothing says how much of
  ``U`` belongs to the region, so its modulus lies between ``V/(A + U)`` and ``V/A``, and the
  warning gives both ends when ``V`` comes from the volume fractions. It is given when the lower
  end is more than :data:`mrfoundry.mesh.fill_check.UNRESOLVED_SURFACE_TOLERANCE` below the
  upper one, that is when ``U/(A + U)`` exceeds it. For the whole casting that is the share of
  the casting surface; for a small zone it is much larger than that share.
  When the triangles of the model are not consistently oriented, the voxel grid is empty where
  bodies overlap, whatever its spacing. ``V`` then misses metal as well, so the modulus can be
  too large or too small; the warning says so and asks to repair the orientation, not for a
  finer spacing (:data:`MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY`, issue #2571).
  Where a part is turned inside out, a second body has a face in two voids that overlap, or a void
  reaches the outside of its body, there is no metal on either side of the surface. ``U`` in the
  interval and in the warning is then the rest, which a finer grid can bring back, and a warning of
  its own gives the surface without metal
  (:data:`MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY`, issue #2751). Each comes only when its own
  share is above the tolerance.
* More than the same tolerance of the cooling area is on walls without a voxel near them
  (:data:`MODULUS_UNRESOLVED_WALLS_QUANTITY`). ``V/A`` is right, but it is no safe basis of a riser:
  the thick part beside such a wall freezes later, and the zones and their thick parts
  (:mod:`mrfoundry.analysis.zone_block`) are found without the wall. The warning names the
  modulus without the surface of these walls first and then ``V/A``. That of the whole casting
  names none: it is an average, and the zones give the moduli for risers. A zone with too much
  metal that has no voxel gets another warning in its place, without a modulus for a riser
  (:data:`MODULUS_FOR_RISER_UNKNOWN_QUANTITY`).
* The limit on the surface samples makes the borders of the regions on the surface coarser
  than the grid (:func:`mrfoundry.mesh.surface_attribution.coarse_samples_warning`).
* The region has surface in gaps between two bodies that count as contact (see "Internal
  surface"), and with it the modulus would be lower by more than the tolerance
  :data:`~mrfoundry.mesh.fill_check.UNRESOLVED_SURFACE_TOLERANCE`. The warning gives the area and
  that modulus (:data:`MODULUS_CONTACT_GAPS_QUANTITY`), also where no other surface is left and
  the modulus is undefined. Surface in such a gap with no voxel near it is part of that area only
  where its metal is part of the volume: not with a volume counted in voxels, and not for a body
  without a voxel. There the modulus with the gaps can be lower still, and no warning says so.
* The bodies of the surface cannot be told apart, so faces inside the casting may count as
  cooling surface (:func:`mrfoundry.mesh.surface_attribution.unknown_bodies_warning`).
* The region has no voxel, or touches no casting surface: the modulus is undefined
  (``modulus_m`` is ``None``). The value of the warning (0 voxels, 0 m2) lies below the
  range it gives (at least one voxel, a positive cooling area).

Reference volume of overlapping bodies
--------------------------------------

The volume of the casting is the volume of the *union* of its bodies. The volume enclosed by a
surface mesh whose bodies overlap counts the overlap once per body, so the two are not the same
quantity (issue #1941). The reference is the enclosed volume minus the overlap, and the overlap
is taken as the volume itself was (:func:`region_reference_volume_m3`):

* from the volume fractions, it is as exact as the volume (where bodies overlap it contains the same
  estimate, so it does not check it). The reference then equals the volume
  for every surface that lies on the grid, up to rounding;
* counted in voxels (:func:`union_reference_volume_m3`), it is the stacked voxel volume (every
  voxel once per body that covers it) minus the voxel volume of the union. With ``V`` the
  enclosed volume, ``S`` the stacked and ``U`` the union voxel volume the reference is
  ``V - (S - U)``, so the deviation is ``(S - V) / (V - (S - U))``: the volume error of the
  bodies on the grid, over the volume of the casting. The overlap is known only as well as the
  grid resolves it. Its own error goes into the reference, so the deviation differs from the
  true deviation of the union by about the error of the overlap over the volume of the casting:
  an error of the overlap alone is not seen, and where bodies lie largely inside each other the
  error of each of them counts. That difference shrinks with the voxel size. So a false warning
  is still possible on a coarse grid.

Without an overlap the reference is ``V`` itself.

Accuracy
--------

The cooling area is the area of the surface mesh, so for the whole casting, with the whole
surface attributed, the relative error of the modulus against ``V/A`` of the mesh is the
relative deviation of the volume, sign included:

* **From the volume fractions** both vanish up to rounding, at every spacing. Measured on the T0
  solids of ``tests/test_modulus.py`` (100 mm cube, cylinder and sphere; 20 mm plate and L, T
  and X junctions) from 25 mm to 2.5 mm voxels and on the default grids:
  modulus error at most 2e-12. Surface far from every voxel is in ``A`` as well: a housing with
  6 mm walls and a solid boss has 3.409 mm at 15 mm voxels, where 88 % of its surface is far from
  every voxel, as at 3 mm.
* **Counted in voxels** the modulus carries the full voxel-volume error. Measured on the same
  solids with the default (bounding-box) alignment, modulus error in percent: at 16.67 mm (6
  voxels across 100 mm) sphere +20.51, cylinder +13.19, T junction +23.46, X junction +54.32; at
  6.25 mm T junction +8.51, X junction +21.53; on the default grids and half their spacing at
  most 6.29 (the L, T and X junctions at the default spacing).

:data:`MODULUS_VOLUME_DEVIATION_RTOL` bounds the deviation for both, and its value comes from
the voxel count. For the fractions it can only catch a surface that is not the one of the grid
or reaches beyond it. A tighter value for them is not set here. The looser fill-check tolerance
(:data:`mrfoundry.mesh.fill_check.VOLUME_DEVIATION_RTOL`, 30 %) only tells whether a wall is
missing from the grid; that check stays on the voxel count.

Memory
------

The attribution keeps no array of the surface samples, only a running sum of the area per
region. The sample points, their areas, their voxels, the labels around them and the test for
second copies of a face are computed for at most ``_CHUNK`` samples at a time (a parameter of
:mod:`mrfoundry.mesh.surface_attribution`), and the 27 voxels around a point are visited one
after the other. The label array is used as given, without a copy (a boolean mask as a
``uint8`` view, so :func:`casting_modulus` copies nothing); checking it and counting the
contact area take a few one-byte arrays of the grid.
So the memory is about 4 bytes per grid cell, plus the block of ``_CHUNK`` samples and the strips of
long, thin triangles (some 20 MB), plus, for several bodies, the surface mesh rebuilt and cut where
they meet, which grows with the triangles and with the pieces of faces that overlap in one plane,
not with the samples (and the pairs of triangles of different shells in one plane, 8 bytes each and
some 40 during the search, found and tested at most ``_CHUNK`` pairs at a time). Measured with
``tracemalloc`` on a plate of 300 x 300 x 4 voxels (1.4e6 samples, 0.55e6 cells): 14 MB; the same
plate as two touching bodies of 150 x 300 x 4 voxels, so that the surface is cut: 32 MB. Two balls
of 8,096 triangles each in one place, whose facets all cross: 240 MB.

The volume takes the memory of some arrays of about a million cells, whatever the size of the
grid (:mod:`mrfoundry.mesh.volume_attribution`, "Memory").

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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.core.limit_text import percent_above_limit_text
from mrfoundry.core.units import format_significant, m2_to_cm2, m_to_mm
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_gap_m
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.fill_check import (
    FINER_NOT_POSSIBLE,
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_RTOL,
)
from mrfoundry.mesh.surface_attribution import (
    MAX_SURFACE_SAMPLES,
    SURFACE_SAMPLES_PER_VOXEL_EDGE,
    SurfaceAttribution,
    attribute_labels,
    attribute_surface,
    checked_labels,
    coarse_samples_warning,
    unknown_bodies_warning,
)
from mrfoundry.mesh.volume_attribution import (
    VolumeAttribution,
    VolumeFallback,
    VolumeMethod,
    attribute_volume,
)

__all__ = [
    "CASTING_NAME",
    "CASTING_REGION",
    "MAX_SURFACE_SAMPLES",
    "MODULUS_CONTACT_GAPS_QUANTITY",
    "MODULUS_CONTACT_GAPS_ZONES_QUANTITY",
    "MODULUS_FOR_RISER_UNKNOWN_QUANTITY",
    "MODULUS_METHOD",
    "MODULUS_METHOD_VERSION",
    "MODULUS_REFERENCE_VOLUME_QUANTITY",
    "MODULUS_SURFACE_QUANTITY",
    "MODULUS_UNATTRIBUTED_SURFACE_QUANTITY",
    "MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY",
    "MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY",
    "MODULUS_UNRESOLVED_WALLS_QUANTITY",
    "MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY",
    "MODULUS_VOLUME_COUNTED_QUANTITIES",
    "MODULUS_VOLUME_DEVIATION_QUANTITY",
    "MODULUS_VOLUME_DEVIATION_RTOL",
    "MODULUS_VOLUME_QUANTITY",
    "MODULUS_VOLUME_SAMPLED_QUANTITY",
    "MODULUS_VOLUME_SAMPLED_TOLERANCE",
    "SHAPE_FACTORS",
    "SURFACE_SAMPLES_PER_VOXEL_EDGE",
    "RegionModulus",
    "Shape",
    "SurfaceAttribution",
    "VolumeAttribution",
    "VolumeFallback",
    "VolumeMethod",
    "attribute_surface",
    "attribute_volume",
    "casting_modulus",
    "is_volume_sampled",
    "reference_volume_warning",
    "region_modulus",
    "region_reference_volume_m3",
    "shape_factor_modulus_m",
    "surface_contact_gap_m",
    "union_reference_volume_m3",
    "volume_deviation_warning",
    "with_least_riser_modulus",
    "without_riser_modulus",
]

MODULUS_METHOD: Final = "mrfoundry.analysis.modulus.region_volume_over_cooling_area"
"""Name of the modulus method (ADR 0005, option 1) recorded in the provenance."""

MODULUS_METHOD_VERSION: Final = "22"
"""Version of the modulus method. Bump it whenever the same grid and surface mesh would
give a different modulus. Version 2 leaves out the internal surface of touching or
overlapping bodies (module docstring, "Internal surface"); version 3 counts the coinciding
outer faces of overlapping bodies once; version 4 counts the surface of a void as cooling
surface when all normals of the model are inverted; version 5 samples long, thin triangles
of the surface by their area; version 6 keeps bodies that share a complete edge apart; version 7
gives the right area for more bodies that were joined and separated the wrong way round;
version 8 takes the volume from the exact volume fractions of the voxels instead of their number
(module docstring, "Volume"); version 9 keeps the metal and the surface of separate bodies with
their own voxels (:mod:`mrfoundry.mesh.body_parts`); version 10 cuts the surface
of bodies that overlap or touch exactly where they meet, instead of testing it at sample points;
version 11 leaves out the inner faces of a body or a void that runs through itself; version 12
counts nearly equal copies of a face once, also where they are about the contact tolerance apart or
tilted by a hair; version 13 finds the contact of bodies far from the origin, too, where the
coordinates of an STL file are coarser; version 14 leaves out the surface of a void inside another
void; version 15 counts the shared curved surface of long, thin bodies once also where rounding
tilts their narrow facets, if the facets of both line up; version 16 also cuts coinciding faces of
overlapping bodies where the overlap ends, so that each sample point stands for a piece that lies
wholly on a second copy or not at all; version 17 counts the shared curved surface of bodies near
the origin once also where the facets of both do not line up; version 18 takes the exact volume of
bodies that touch, also where the rounding of an STL file lets them cross, instead of counting
voxels; version 19 counts gaps between bodies that are no wider than the recorded error of the
facets of a STEP import as contact; version 20 takes the volume of overlapping bodies from the
volume fractions and sample lines (module docstring, "Volume"); version 21 gives the
surface far from every voxel to the region that has its metal, instead of leaving it out;
version 22 takes up to 40 million samples of the surface instead of 4 million, so the borders of
the regions on the surface are finer on large grids."""

CASTING_REGION: Final = 1
"""Label of the whole casting in :func:`casting_modulus` (one region, M0)."""

CASTING_NAME: Final = "the casting"
"""What the warnings of :func:`casting_modulus` call it. Zone 1 has the same label (#2641)."""

Shape = Literal["plate", "cylinder", "sphere"]
"""Ideal solids of the shape-factor comparison (ADR 0005, option 2)."""

SHAPE_FACTORS: Final[dict[Shape, int]] = {"plate": 1, "cylinder": 2, "sphere": 3}
"""``k`` in ``M = r / k``: exact ``V/A`` ratios of the ideal solids (module docstring), not
literature constants."""

MODULUS_VOLUME_DEVIATION_RTOL: Final = 0.08
"""Largest relative deviation of the region's volume from its reference volume
without a warning; for the whole casting this is the relative error of the modulus itself
(module docstring, "Accuracy"). The value was set for volumes counted in voxels, which are
still used for some models: the largest deviation measured on the default grids of the
T0 solids and on half their spacing is 6.29 %; the tolerance leaves a margin of about a
quarter above it, so the default path of the T0 solids stays without a warning while a
coarser explicit spacing (the sphere at 6 voxels across, +20.5 %) warns. With the volume
fractions the deviation is at the rounding level there. A numerical
acceptance criterion, not a physical constant."""

MODULUS_VOLUME_DEVIATION_QUANTITY: Final = "modulus_voxel_volume_deviation"
"""Quantity of the warning that the region's volume deviates from its reference by
more than :data:`MODULUS_VOLUME_DEVIATION_RTOL`."""

MODULUS_REFERENCE_VOLUME_QUANTITY: Final = "modulus_reference_volume"
"""Quantity of the warning that the volume cannot be checked, because the surface mesh
gives no reference volume (:func:`reference_volume_warning`)."""

MODULUS_UNATTRIBUTED_SURFACE_QUANTITY: Final = "modulus_unattributed_surface_fraction"
"""Quantity of the warning that casting surface without a labeled voxel near it may be missing
from the cooling area of the region. Its value is the largest share of that area that can be
missing, ``U/(A + U)`` (module docstring, "Warnings"); where the modulus is undefined, the share
of the casting surface."""

MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY: Final = (
    "modulus_unattributed_surface_unknown_orientation"
)
"""Quantity of the same warning, with the same value, for a model whose triangles are not
consistently oriented. It has its own name because the advice differs, so that a stored warning
tells which one holds without its text."""

MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY: Final = "modulus_unattributed_surface_without_metal"
"""Quantity of the warning about missing surface that has no metal on either side: a part that is
turned inside out, a face of a second body in two voids that overlap, or a void that reaches the
outside of its body. The value is the share of that surface alone; a finer grid does not change it.
"""

MODULUS_UNRESOLVED_WALLS_QUANTITY: Final = "modulus_unresolved_walls"
"""Quantity of the warning that the modulus counts walls that the voxel grid does not resolve. Its
value is the modulus without the surface of these walls, the safer one for a riser, in meters (for
a feeding zone at least that of its thick part,
:func:`mrfoundry.analysis.zone_block.with_riser_moduli`), and its range ends at the modulus
``V/A``. That of the whole casting has no value (module docstring, "Warnings")."""

MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY: Final = "modulus_unresolved_walls_zones"
"""Quantity of the one warning for the unresolved walls of many zones
(:data:`~mrfoundry.analysis.hot_spots.MAX_SEPARATE_ZONE_WARNINGS`). Its value is the largest excess
of the modulus for a riser over ``V/A`` of its zone, as a fraction; none when no zone has one."""

MODULUS_FOR_RISER_UNKNOWN_QUANTITY: Final = "modulus_for_riser_unknown"
"""Quantity of the warning that takes the place of :data:`MODULUS_UNRESOLVED_WALLS_QUANTITY` for a
feeding zone with too much metal that has no voxel (:func:`without_riser_modulus`). Its value is
the share of that metal, and its range ends at
:data:`~mrfoundry.mesh.fill_check.VOLUME_DEVIATION_RTOL`."""

MODULUS_CONTACT_GAPS_QUANTITY: Final = "modulus_with_contact_gaps"
"""Quantity of the warning that surface in gaps between two bodies counts as contact, because the
gaps are no wider than the error of the tessellation. Its value is the modulus with that surface,
which holds when the gaps are real, and the lower end of its range is the modulus of the result (no
range where that is undefined, because the region has no other surface)."""

MODULUS_CONTACT_GAPS_ZONES_QUANTITY: Final = "modulus_with_contact_gaps_zones"
"""Quantity of the one warning about surface in such gaps for many feeding zones
(:func:`mrfoundry.analysis.hot_spots.contact_gap_zones_warning`). Its value is the largest share of
that surface in the surface of a zone without its necks, among the zones that have a modulus; 1 when
none has one."""

MODULUS_VOLUME_COUNTED_QUANTITIES: Final[Mapping[VolumeFallback, str]] = {
    VolumeFallback.OPEN_SURFACE: "modulus_volume_counted_open_surface",
    VolumeFallback.UNKNOWN_ORIENTATION: "modulus_volume_counted_unknown_orientation",
    VolumeFallback.UNDETERMINED_CELLS: "modulus_volume_counted_undetermined_cells",
    VolumeFallback.COUNT_OUT_OF_RANGE: "modulus_volume_counted_count_out_of_range",
    VolumeFallback.OTHER_SOLID: "modulus_volume_counted_other_solid",
}
"""Quantity, per reason, of the warning that the volume is counted in whole voxels. One for each
reason, so that a stored warning tells the reason without its text."""

_COUNTED_REASONS: Final[Mapping[VolumeFallback, str]] = {
    VolumeFallback.UNDETERMINED_CELLS: (
        "overlapping bodies or voids of the model have surfaces in the same voxel, and how much "
        "metal it holds is not known; join them into one in the CAD program"
    ),
    VolumeFallback.COUNT_OUT_OF_RANGE: (
        "a body of the model encloses part of the space twice or inside out; join the bodies into "
        "one in the CAD program, or repair a body that crosses itself"
    ),
    VolumeFallback.OPEN_SURFACE: (
        "the surface of the model is not closed, or bodies that share edges cannot be told "
        "apart; repair the model, or join the bodies into one in the CAD program"
    ),
    VolumeFallback.UNKNOWN_ORIENTATION: (
        "the triangles of the model are not consistently oriented; repair the model"
    ),
    VolumeFallback.OTHER_SOLID: (
        "the surface mesh is not the one the voxel grid was made from; run the analysis again "
        "on this model"
    ),
}
"""The reason and the advice of that warning."""

MODULUS_VOLUME_SAMPLED_QUANTITY: Final = "modulus_volume_uncertain_share"
"""Quantity of the warning that the volume of the region is sampled where bodies of the model
overlap. Its value is the estimated error of the volume, and so of the modulus, as a share of
it."""

MODULUS_VOLUME_SAMPLED_TOLERANCE: Final = 1e-3
"""Largest such share without a warning: a tenth of a percent, far below what the choice of a
riser needs. A numerical acceptance criterion, not a physical constant."""

MODULUS_SURFACE_QUANTITY: Final = "modulus_cooling_area"
"""Quantity of the warning that the region touches no casting surface."""

MODULUS_VOLUME_QUANTITY: Final = "modulus_region_cells"
"""Quantity of the warning that the region has no voxel."""

_SMALLEST_AREA_M2: Final = math.nextafter(0.0, 1.0)
"""Lower end of the cooling-area range of the warning that a region touches no casting
surface: the smallest positive float, so that the value 0 of that warning lies outside its
range. Not a tolerance."""
_SMALLEST_VOLUME_M3: Final = math.nextafter(0.0, 1.0)
"""Lower end of the range of a reference volume: the smallest positive float, as for the
cooling area. Not a tolerance."""
# Grid cells per slab of the label array when the voxels and contact faces of several
# regions are counted in one pass (module docstring, "Memory"): the temporary arrays of the
# pass are those of one slab, not of the grid. A software parameter.
_SLAB_CELLS: Final = 1 << 20


@dataclass(frozen=True)
class RegionModulus:
    """Modulus of one region (:func:`region_modulus`).

    Attributes:
        region: Label of the region.
        modulus_m: ``volume_m3 / cooling_area_m2``; ``None`` when the region has no voxel
            or touches no casting surface (a warning says which).
        volume_m3: Volume of the region (module docstring, "Volume").
        cooling_area_m2: Area of the casting surface attributed to the region.
        contact_area_m2: Area of the voxel faces shared with other labeled regions
            (excluded from the cooling area; staircase count, for information).
        voxel_count: Number of voxels of the region.
        reference_volume_m3: The volume ``volume_m3`` was compared with, if given.
        unattributed_area_m2: Casting surface area attributed to no region (whole label
            array, not only this region).
        surface_area_m2: Area of the whole surface mesh.
        internal_area_m2: Area of the surface mesh that is not casting surface: faces
            where separate bodies touch or overlap, and the second copy of a face that two
            overlapping bodies share (module docstring, "Internal surface").
        volume_method: Whether ``volume_m3`` is the sum of the volume fractions or a voxel count.
        volume_fallback: Why it is a voxel count; ``None`` when it is not.
        volume_uncertain_share: Estimated error of ``volume_m3``, either way, as a share of it,
            because bodies of the model overlap; 0 when it is exact, and for a voxel count, which
            does not tell.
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
    volume_method: VolumeMethod = VolumeMethod.CUT_CELL_FRACTIONS
    volume_fallback: VolumeFallback | None = None
    volume_uncertain_share: float = 0.0
    warnings: tuple[RuleWarning, ...] = ()

    @property
    def volume_deviation(self) -> float | None:
        """``(V - V_reference) / V_reference``, or ``None`` without a reference."""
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
            "volume_method": self.volume_method.value,
            "volume_fallback": None if self.volume_fallback is None else self.volume_fallback.value,
            "volume_uncertain_share": self.volume_uncertain_share,
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


def is_volume_sampled(modulus: RegionModulus) -> bool:
    """Whether the warning :data:`MODULUS_VOLUME_SAMPLED_QUANTITY` was given for ``modulus``."""
    return any(warning.quantity == MODULUS_VOLUME_SAMPLED_QUANTITY for warning in modulus.warnings)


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
    surface: SurfaceMesh | ArrayLike,
    *,
    reference_volume_m3: float | None = None,
    attribution: SurfaceAttribution | None = None,
    volumes: VolumeAttribution | None = None,
    finer_possible: bool = True,
    name: str | None = None,
    whole_casting: bool = False,
) -> RegionModulus:
    """Modulus ``V/A`` of one region of the voxel grid (ADR 0005, option 1).

    Args:
        grid: The voxel grid.
        labels: Integer array of the grid shape: 0 outside every region, otherwise the
            region of the voxel (for M0, ``grid.mask`` itself: the whole casting is region
            1). Labeled voxels must lie inside the solid.
        region: The label of the region; a positive integer.
        surface: The closed surface mesh of the casting, or its triangles, shape
            ``(n, 3, 3)``, in meters. A mesh keeps its bodies apart
            (:func:`~mrfoundry.mesh.surface_attribution.attribute_surface`).
        reference_volume_m3: Volume the volume of the region should match (for the
            whole casting, the volume enclosed by the surface mesh, where bodies overlap
            that of :func:`region_reference_volume_m3`); a deviation beyond
            :data:`MODULUS_VOLUME_DEVIATION_RTOL` gives a warning.
        attribution: A precomputed :func:`attribute_surface` of the same grid, labels and
            surface, to share between the regions of one label array.
        volumes: A precomputed :func:`attribute_volume` of the same three, likewise.
        finer_possible: Whether a warning may advise a finer voxel spacing: not when the cell
            limit set the spacing of the grid.
        name: What the warnings call the region, e.g. ``"zone 2"``; ``None`` for its label,
            ``"region 2"``.
        whole_casting: The region is the whole casting (:func:`casting_modulus`): its modulus is an
            average, so its warning about unresolved walls names no modulus for a riser.

    Returns:
        The modulus with its volume, cooling area, contact area and warnings.

    Raises:
        ValueError: Invalid labels, region (not a positive integer), triangles or reference
            volume, or a region volume that is not finite (issue #1600).
    """
    region = _region_number(region)
    _check_reference_volume(reference_volume_m3)
    label_array = checked_labels(grid, labels)
    if attribution is None:
        attribution = attribute_labels(
            grid, label_array, surface, contact_gap_m=surface_contact_gap_m(surface)
        )
    if volumes is None:
        volumes = attribute_volume(grid, label_array, surface)
    count = int(np.count_nonzero(label_array == region))
    contact = _contact_area_m2(grid, label_array, region)
    return _region_result(
        region,
        count,
        contact,
        attribution,
        volumes,
        reference_volume_m3,
        finer_possible,
        name,
        whole_casting=whole_casting,
    )


def _region_number(region: int) -> int:
    """``region`` as a Python ``int``, checked to be a positive integer."""
    if isinstance(region, bool) or not isinstance(region, int | np.integer):
        raise ValueError(f"region labels are integers, got {region!r}")
    region = int(region)
    if region <= 0:
        raise ValueError(f"region labels are positive, got {region!r}")
    return region


def _region_name(region: int) -> str:
    return f"region {region}"


def _region_moduli(
    grid: VoxelGrid,
    labels: ArrayLike,
    regions: Iterable[int],
    surface: SurfaceMesh | ArrayLike,
    attribution: SurfaceAttribution | None = None,
    volumes: VolumeAttribution | None = None,
    *,
    finer_possible: bool = True,
    names: Sequence[str] | None = None,
    with_far_surface: bool = True,
) -> tuple[RegionModulus, ...]:
    """:func:`region_modulus` of each of ``regions`` (no reference volume), in their order.

    ``with_far_surface`` false leaves the surface far from every voxel out of the cooling area.
    ``names`` are what the warnings call the regions, in the same order (``None``: by label).

    The results equal those of :func:`region_modulus` with shared attributions, but the
    labels are checked once and the voxels and contact faces of all regions are counted in
    one pass over the label array (module docstring, "Memory"), so the time does not grow
    with the number of regions times the grid cells. ``attribution`` is that of ``labels``,
    when the caller has it. The counts take one bin per label up
    to the largest region asked for, so the regions should be small labels, as the feeding
    zones (1 to the number of zones) are; for a large region number (say ``2**31``) the
    bins alone would not fit in memory, where :func:`region_modulus` still works.

    Raises:
        ValueError: Invalid labels, a region that is not a positive integer, invalid
            triangles, or a region volume that is not finite (issue #1600).
    """
    numbers = [_region_number(region) for region in regions]
    label_array = checked_labels(grid, labels)
    if attribution is None:
        attribution = attribute_labels(
            grid, label_array, surface, contact_gap_m=surface_contact_gap_m(surface)
        )
    if not numbers:
        return ()
    if volumes is None:
        volumes = attribute_volume(grid, label_array, surface)
    counts, faces = _region_counts(label_array, max(numbers))
    sx, sy, sz = grid.spacing_m
    face_areas = (sy * sz, sx * sz, sx * sy)
    results = []
    if names is None:
        names = [_region_name(region) for region in numbers]
    complete = attribution.with_far_surface()
    for region, name in zip(numbers, names, strict=True):
        # The same sum, in the same order, as _contact_area_m2.
        contact = 0.0
        for axis, face in enumerate(face_areas):
            contact += int(faces[axis, region]) * face
        results.append(
            _region_result(
                region,
                int(counts[region]),
                contact,
                attribution,
                volumes,
                None,
                finer_possible,
                name,
                with_far_surface=with_far_surface,
                complete=complete,
            )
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
    region: int,
    count: int,
    contact: float,
    attribution: SurfaceAttribution,
    volumes: VolumeAttribution,
    reference_volume_m3: float | None,
    finer_possible: bool = True,
    name: str | None = None,
    *,
    with_far_surface: bool = True,
    whole_casting: bool = False,
    complete: SurfaceAttribution | None = None,
) -> RegionModulus:
    """The :class:`RegionModulus` of a region of ``count`` voxels, with its warnings.

    The warnings call the region ``name`` (``None``: by its label). ``complete`` is
    ``attribution.with_far_surface()``, for a caller with many regions.

    Raises:
        ValueError: If the volume of the region is not finite (issue #1600).
    """
    if name is None:
        name = _region_name(region)
    volume = volumes.region_volume_m3(region)
    # The surface far from every voxel goes to a region where its metal does (module docstring).
    far = 0.0
    if with_far_surface and volumes.method is VolumeMethod.CUT_CELL_FRACTIONS:
        far = attribution.far_area_by_label_m2.get(region, 0.0)
        attribution = attribution.with_far_surface() if complete is None else complete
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
                message=f"{name} has no voxel; its modulus is undefined",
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
                    f"{name} touches no casting surface, so it has no cooling "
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
            subject=f"the modulus is unreliable: the voxel volume of {name}",
            consequence="the modulus V/A carries this error",
            finer_possible=finer_possible,
        )
        if deviation_warning is not None:
            warnings.append(deviation_warning)
    for warning in (coarse_samples_warning(attribution), unknown_bodies_warning(attribution)):
        if warning is not None:
            warnings.append(warning)
    gap_warning = _contact_gap_warning(name, volume, cooling, attribution, region)
    if count > 0 and gap_warning is not None:
        warnings.append(gap_warning)
    if volumes.fallback is not None:
        warnings.append(_counted_volume_warning(volumes.fallback))
    uncertain_share = volumes.region_uncertain_share(region)
    if modulus is not None and uncertain_share > MODULUS_VOLUME_SAMPLED_TOLERANCE:
        warnings.append(_sampled_volume_warning(name, uncertain_share))
    warnings.extend(
        _unattributed_surface_warnings(name, modulus, cooling, attribution, volumes, finer_possible)
    )
    if modulus is not None and far > UNRESOLVED_SURFACE_TOLERANCE * cooling:
        share = far / cooling
        warnings.append(
            _unresolved_walls_of_casting_warning(share, finer_possible)
            if whole_casting
            else _unresolved_walls_warning(name, modulus, share, finer_possible)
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
        volume_method=volumes.method,
        volume_fallback=volumes.fallback,
        volume_uncertain_share=uncertain_share,
        warnings=tuple(warnings),
    )


def surface_contact_gap_m(surface: SurfaceMesh | ArrayLike) -> float:
    """Width up to which a gap between two bodies of ``surface`` counts as contact for the modulus:
    :func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`, and 0 for bare triangles."""
    return contact_gap_m(surface) if isinstance(surface, SurfaceMesh) else 0.0


def _contact_gap_warning(
    name: str, volume_m3: float, cooling_m2: float, attribution: SurfaceAttribution, region: int
) -> RuleWarning | None:
    """The warning that surface in narrow gaps counts as contact (rule 11), or ``None``."""
    gap_m2 = attribution.contact_gap_area_by_label_m2.get(region, 0.0)
    if gap_m2 <= 0.0 or gap_m2 / (cooling_m2 + gap_m2) <= UNRESOLVED_SURFACE_TOLERANCE:
        return None
    open_m = volume_m3 / (cooling_m2 + gap_m2)
    with_gaps = format_significant(m_to_mm(open_m), 4)
    valid_range = None
    result = (
        f"it has no other surface, so its modulus is undefined; if the gaps are real, it is "
        f"{with_gaps} mm"
    )
    if cooling_m2 > 0.0:
        given_m = volume_m3 / cooling_m2
        valid_range = ValidityRange(min=given_m, max=math.inf, unit="m")
        given = format_significant(m_to_mm(given_m), 4)
        result = (
            f"if the gaps are real, the modulus of {given} mm is too large: with that surface it "
            f"is {with_gaps} mm"
        )
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=MODULUS_CONTACT_GAPS_QUANTITY,
        value=open_m,
        valid_range=valid_range,
        message=(
            f"{format_significant(m2_to_cm2(gap_m2), 3)} cm2 of the surface of {name} lies in gaps "
            f"at most {format_significant(m_to_mm(attribution.contact_gap_m), 2)} mm wide between "
            f"bodies, no wider than the error of the facets of this model; they count as contact, "
            f"so this surface is not in the cooling area; {result}; bodies that touch are better "
            f"joined into one in the CAD program"
        ),
    )


def _finer_advice(finer_possible: bool) -> str:
    return "give a finer voxel spacing" if finer_possible else FINER_NOT_POSSIBLE


def _finer_or_automatic(finer_possible: bool) -> str:
    """The advice for walls without a voxel, where no figure for a finer spacing is known: without a
    given spacing the program looks for the thinnest wall and chooses one."""
    if not finer_possible:
        return FINER_NOT_POSSIBLE
    return (
        "give a finer voxel spacing, or none, so that the program chooses it from the thinnest wall"
    )


def _counted_volume_warning(reason: VolumeFallback) -> RuleWarning:
    """The warning that the volumes are counted in whole voxels, the same for every region."""
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=MODULUS_VOLUME_COUNTED_QUANTITIES[reason],
        message=(
            f"the volume V of the modulus V/A is counted in whole voxels, so the modulus of a "
            f"feeding zone can be several percent too large or too small: "
            f"{_COUNTED_REASONS[reason]}"
        ),
    )


def _sampled_volume_warning(name: str, share: float) -> RuleWarning:
    """The warning that the volume of the region ``name`` is sampled."""
    share_text = percent_above_limit_text(share, MODULUS_VOLUME_SAMPLED_TOLERANCE)
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_VOLUME_SAMPLED_QUANTITY,
        value=share,
        valid_range=ValidityRange(min=0.0, max=MODULUS_VOLUME_SAMPLED_TOLERANCE, unit="1"),
        message=(
            f"the volume V of {name}, and with it the modulus V/A, is typically right "
            f"within {share_text}, not exact: bodies of the model overlap, and the metal in the "
            f"voxels that the surfaces of several bodies pass through is estimated from sample "
            f"lines; join the bodies into one in the CAD program for the exact volume"
        ),
    )


def _unattributed_surface_warnings(
    name: str,
    modulus_m: float | None,
    cooling_area_m2: float,
    attribution: SurfaceAttribution,
    volumes: VolumeAttribution,
    finer_possible: bool,
) -> list[RuleWarning]:
    """The warnings that cooling surface of the region may be missing (module docstring,
    "Warnings"): none, one, or one for each of two causes."""
    unattributed = attribution.unattributed_area_m2
    share = attribution.unattributed_fraction
    if modulus_m is not None:
        share = unattributed / (cooling_area_m2 + unattributed)
    if share <= UNRESOLVED_SURFACE_TOLERANCE:
        return []
    share_text = percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)
    allowed = f"(at most {UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed)"
    valid_range = ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1")
    if volumes.fallback is VolumeFallback.UNKNOWN_ORIENTATION:
        surface = (
            f"{share_text} of the casting surface"
            if modulus_m is None
            else f"up to {share_text} of the cooling surface of {name}"
        )
        return [
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
                value=share,
                valid_range=valid_range,
                message=(
                    f"the modulus is unreliable: {surface} has no voxel of a region within one "
                    f"voxel {allowed} and is not counted; the triangles of the model are not "
                    "consistently oriented, so the voxel grid is empty where bodies overlap, "
                    "whatever its spacing, and the modulus can be too large or too small; repair "
                    "the orientation in CAD"
                ),
            )
        ]
    # The share again, without the surface that has no metal on either side: a large part that is
    # turned inside out must not hide a wall that is missing from a small zone.
    without_metal = attribution.unattributed_without_metal_m2
    recoverable = unattributed - without_metal
    cooling = (
        attribution.casting_area_m2 - without_metal
        if modulus_m is None
        else cooling_area_m2 + recoverable
    )
    total = attribution.casting_area_m2 if modulus_m is None else cooling_area_m2 + unattributed
    warnings = []
    if without_metal > UNRESOLVED_SURFACE_TOLERANCE * total:
        warnings.append(_without_metal_warning(name, modulus_m, without_metal / total))
    if recoverable <= UNRESOLVED_SURFACE_TOLERANCE * cooling:
        return warnings
    # Only this part can come back on a finer grid, and only this part cools the casting.
    share = recoverable / cooling
    share_text = percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)
    if modulus_m is None:
        text = (
            f"the modulus may be too large: {share_text} of the casting surface has no voxel of "
            f"a region within one voxel {allowed}, so its cooling area is not counted"
        )
    else:
        text = (
            f"the modulus may be too large: up to {share_text} of the cooling surface of {name} "
            f"has no voxel of a region within one voxel {allowed} and is not counted"
        )
        if volumes.method is VolumeMethod.CUT_CELL_FRACTIONS:
            low, high = (
                format_significant(m_to_mm(value), 4)
                for value in (modulus_m * (1.0 - share), modulus_m)
            )
            text += f", so the modulus lies between V/(A+U) = {low} mm and V/A = {high} mm"
    lost = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        value=share,
        valid_range=valid_range,
        message=f"{text}; {_finer_advice(finer_possible)}",
    )
    return [lost, *warnings]


def _unresolved_walls_warning(
    name: str, modulus_m: float, share: float, finer_possible: bool
) -> RuleWarning:
    """The warning that ``share`` of the cooling surface is far from every voxel. The first
    number is the one for a riser, so that nobody who reads only that one is on the unsafe side.

    The whole casting (:data:`CASTING_REGION` named :data:`CASTING_NAME` by :func:`casting_modulus`)
    gets no number, :func:`_unresolved_walls_of_casting_warning`.
    """
    with_walls = f"V/A = {format_significant(m_to_mm(modulus_m), 4)} mm"
    without_m = modulus_m / (1.0 - share) if share < 1.0 else math.inf
    known = math.isfinite(without_m)
    advice = (
        f"size a riser for {name} from {format_significant(m_to_mm(without_m), 4)} mm or more, "
        f"not from its modulus {with_walls}"
        if known
        else f"size no riser for {name} from its modulus {with_walls}"
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE if known else WarningCode.LOW_CONFIDENCE,
        quantity=MODULUS_UNRESOLVED_WALLS_QUANTITY,
        value=without_m if known else None,
        valid_range=ValidityRange(min=0.0, max=modulus_m, unit="m") if known else None,
        message=(
            f"{advice}: {_walls_text(share)}; beside many such walls the first value can be less "
            f"than half of the right one; {_finer_or_automatic(finer_possible)}"
        )
        if known
        else f"{advice}: {_walls_text(share)}; {_finer_advice(finer_possible)}",
    )


def _unresolved_walls_of_casting_warning(share: float, finer_possible: bool) -> RuleWarning:
    """The same for the whole casting. Without a value: a modulus of the whole casting is an average
    over thick and thin parts, and also without the surface of the walls it can be far below that of
    the thickest part (40 % in a test model of a block with a large plate)."""
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=MODULUS_UNRESOLVED_WALLS_QUANTITY,
        message=(
            f"size no riser from the modulus of {CASTING_NAME}: {_walls_text(share)}; the feeding "
            f"zones give a modulus for each riser where the grid allows it; "
            f"{_finer_advice(finer_possible)}"
        ),
    )


def _walls_text(share: float) -> str:
    return (
        f"{percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)} of its cooling surface "
        f"is on walls that the voxel grid does not resolve (at most "
        f"{UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), and a thick part beside them freezes later "
        "than V/A says"
    )


def with_least_riser_modulus(modulus: RegionModulus, least_m: float) -> RegionModulus:
    """``modulus`` with at least ``least_m`` as the modulus for a riser in the warning about
    unresolved walls.

    The modulus without the surface of the walls still counts their metal and the part of them near
    the voxels, so it can be below that of the thick part. The feeding zones know more
    (:func:`mrfoundry.analysis.zone_block.with_riser_moduli`). Unchanged without that warning, or
    when its value is as large already.
    """

    def raised(warning: RuleWarning) -> RuleWarning:
        value = warning.value
        if warning.quantity != MODULUS_UNRESOLVED_WALLS_QUANTITY or value is None:
            return warning
        if least_m <= value:
            return warning
        old, new = (f" from {format_significant(m_to_mm(v), 4)} mm" for v in (value, least_m))
        message = warning.message.replace(old, new, 1)
        return warning.model_copy(update={"value": least_m, "message": message})

    return replace(modulus, warnings=tuple(raised(w) for w in modulus.warnings))


def without_riser_modulus(
    modulus: RegionModulus, lost_share: float, name: str, *, finer_possible: bool = True
) -> RegionModulus:
    """``modulus`` with a warning that the grid gives no modulus for a riser in the place of the one
    about unresolved walls, because ``lost_share`` of the metal of the region has no voxel."""
    modulus_m = modulus.modulus_m
    with_walls = "" if modulus_m is None else format_significant(m_to_mm(modulus_m), 4)
    lost_text = percent_above_limit_text(lost_share, VOLUME_DEVIATION_RTOL)
    unknown = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
        value=lost_share,
        valid_range=ValidityRange(min=0.0, max=VOLUME_DEVIATION_RTOL, unit="1"),
        message=(
            f"size no riser for {name} on this voxel grid, also not from its modulus "
            f"V/A = {with_walls} mm: {lost_text} of its metal has no voxel (at most "
            f"{VOLUME_DEVIATION_RTOL:.0%} allowed), so the grid cannot tell the modulus of its "
            f"thick part; {_finer_or_automatic(finer_possible)}"
        ),
    )
    return replace(
        modulus,
        warnings=tuple(
            unknown if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY else w
            for w in modulus.warnings
        ),
    )


def _without_metal_warning(name: str, modulus_m: float | None, share: float) -> RuleWarning:
    share_text = percent_above_limit_text(share, UNRESOLVED_SURFACE_TOLERANCE)
    surface = (
        f"{share_text} of the casting surface"
        if modulus_m is None
        else f"up to {share_text} of the cooling surface of {name}"
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
        value=share,
        valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
        message=(
            f"{surface} has no voxel of a region within one voxel (at most "
            f"{UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed) and is not counted, because it has no "
            "metal on either side, whatever the voxel spacing: a part of the model is turned "
            "inside out, voids overlap, or a void reaches the outside of its body; the modulus is "
            "wrong where a part is turned inside out: repair such a part in CAD"
        ),
    )


def _check_reference_volume(reference_volume_m3: float | None) -> None:
    if reference_volume_m3 is not None and not (
        math.isfinite(reference_volume_m3) and reference_volume_m3 > 0.0
    ):
        raise ValueError(
            f"reference volume must be positive and finite, got {reference_volume_m3!r}"
        )


def union_reference_volume_m3(
    enclosed_volume_m3: float, stacked_volume_m3: float, grid: VoxelGrid
) -> float:
    """The volume the inside voxels of ``grid`` should have, each part of the solid once.

    For a volume counted in voxels (:func:`region_reference_volume_m3` otherwise).

    The enclosed volume minus the overlap of the bodies as the grid counts it (module
    docstring, "Reference volume of overlapping bodies").

    Args:
        enclosed_volume_m3: Volume enclosed by the surface mesh, overlaps counted once per
            body (:attr:`mrfoundry.geometry.shells.ShellStructure.material_volume_m3`).
        stacked_volume_m3: Voxel volume counted the same way
            (:attr:`mrfoundry.mesh.voxelization.MaterialFill.stacked_volume_m3`) on ``grid``.
        grid: The voxel grid; its inside voxels are the union.

    Returns:
        The reference volume: ``enclosed_volume_m3`` itself, bit for bit, when no voxel
        counts twice. It is not positive when the grid counts more overlap than the bodies
        have volume; there is then no reference (:func:`reference_volume_warning`).
    """
    # In whole voxels, so that rounding of the two volumes does not look like an overlap.
    overlap_voxels = round(stacked_volume_m3 / grid.voxel_volume_m3) - grid.inside_count
    if overlap_voxels == 0:
        return enclosed_volume_m3
    return enclosed_volume_m3 - overlap_voxels * grid.voxel_volume_m3


def region_reference_volume_m3(
    enclosed_volume_m3: float, volumes: VolumeAttribution
) -> float | None:
    """The volume that all regions together should have, each part of the solid once.

    The enclosed volume minus the overlap of the bodies (module docstring, "Reference volume of
    overlapping bodies").

    Args:
        enclosed_volume_m3: Volume enclosed by the surface mesh, overlaps counted once per
            body (:attr:`mrfoundry.geometry.shells.ShellStructure.material_volume_m3`).
        volumes: The volume of the casting (:func:`attribute_volume`).

    Returns:
        The reference volume; ``None`` for a voxel count, which does not tell the overlap
        (:func:`union_reference_volume_m3` then).
    """
    overlap_m3 = volumes.overlap_volume_m3
    return None if overlap_m3 is None else enclosed_volume_m3 - overlap_m3


def reference_volume_warning(
    *, subject: str, reason: str, value_m3: float | None = None
) -> RuleWarning:
    """The warning that a volume has no reference volume to be compared with (rule 11).

    Args:
        subject: What cannot be checked, e.g. ``"the modulus"``.
        reason: Why the surface mesh gives no reference volume, a clause.
        value_m3: The reference volume that is not positive, if one was calculated.
    """
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_REFERENCE_VOLUME_QUANTITY,
        value=value_m3,
        valid_range=ValidityRange(min=_SMALLEST_VOLUME_M3, max=math.inf, unit="m3"),
        message=(
            f"{subject} cannot be checked: {reason}, so the voxel volume has no reference "
            f"volume, and an error of it would not be noticed"
        ),
    )


def volume_deviation_warning(
    volume_m3: float,
    reference_volume_m3: float,
    *,
    subject: str,
    consequence: str,
    finer_possible: bool = True,
) -> RuleWarning | None:
    """The warning that a volume deviates from its reference volume (rule 11).

    Args:
        volume_m3: The volume of a region, or of several regions together.
        reference_volume_m3: The volume it should match: the volume enclosed by the surface
            mesh, overlaps of bodies counted once (:func:`region_reference_volume_m3`).
        subject: Start of the message up to the volume, e.g. ``"the modulus is unreliable:
            the voxel volume of region 2"``.
        consequence: What the deviation does to the result, e.g. ``"the modulus V/A carries
            this error"``.
        finer_possible: As for :func:`region_modulus`.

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
    deviation_text = percent_above_limit_text(deviation, MODULUS_VOLUME_DEVIATION_RTOL, sign="+")
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_VOLUME_DEVIATION_QUANTITY,
        value=deviation,
        valid_range=ValidityRange(
            min=-MODULUS_VOLUME_DEVIATION_RTOL, max=MODULUS_VOLUME_DEVIATION_RTOL, unit="1"
        ),
        message=(
            f"{subject} differs from the volume of the model by {deviation_text} (at most "
            f"{MODULUS_VOLUME_DEVIATION_RTOL:.0%} allowed), and {consequence}; "
            f"{_finer_advice(finer_possible)}"
        ),
    )


def casting_modulus(
    grid: VoxelGrid,
    surface: SurfaceMesh | ArrayLike,
    *,
    reference_volume_m3: float | None = None,
    volumes: VolumeAttribution | None = None,
    finer_possible: bool = True,
) -> RegionModulus:
    """Modulus of the whole casting as one region (M0): its volume over the area of the
    casting surface.

    Args:
        grid: The voxel grid of the casting.
        surface: Its closed surface mesh, or the triangles, as for :func:`region_modulus`.
        reference_volume_m3: The volume enclosed by the surface mesh, for the volume check;
            where bodies overlap, that of :func:`region_reference_volume_m3`.
        volumes: A precomputed :func:`attribute_volume` of the grid, its mask and the surface.
        finer_possible: As for :func:`region_modulus`.

    Raises:
        ValueError: As :func:`region_modulus`.
    """
    # The mask is the label array itself, without a copy: True is label 1, CASTING_REGION.
    labels = grid.mask
    return region_modulus(
        grid,
        labels,
        CASTING_REGION,
        surface,
        reference_volume_m3=reference_volume_m3,
        volumes=volumes,
        finer_possible=finer_possible,
        name=CASTING_NAME,
        whole_casting=True,
    )
