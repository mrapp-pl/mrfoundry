"""Hot spots and feeding zones of a casting from its distance field (ADR 0011, proposed).

A **hot spot** is a local maximum of the distance field (:mod:`.edt_field`): a place
that is farther from the casting surface than everything around it, so the last to
solidify in the geometric approximation. A **feeding zone** is the part of the casting
that drains toward one hot spot along the paths of steepest ascent of the field
(``lit_modulus.md`` in ``mrfoundry-internal``: hot spots as local maxima of the EDT or
modulus field, feeding zones by partitioning the field from the maxima, feeding paths as
paths of steepest ascent). The partition itself is our own method: ADR 0005 records that the
review found no literature for it, so it needs validation on the T0 and T3 castings.

Method
------

A **body** is one connected piece of metal. Every step works within one body: "neighbor" below
means one of the 26 voxels around a voxel that lies in the same body, and a voxel of another body
counts as outside (see "Bodies").

1. **Steepest ascent.** Every voxel inside the solid points to the neighbor (26-connected)
   with the steepest ascent ``(d_neighbor - d_voxel) / distance``, among the neighbors with
   a strictly larger distance. A voxel with no such neighbor lies on a plateau of equal
   values. A plateau that has a voxel next to an **exit**, an equal-valued voxel outside the
   plateau (it has a higher neighbor), drains (a shelf): every plateau voxel points to a
   plateau neighbor one step closer to the nearest exit (breadth-first, 26-connected
   steps), and the voxels next to an exit point to it. A plateau that joins two thicker
   sections (the mid-plane of a bar or a plate between them) is therefore split between
   them by proximity, whatever the orientation of the casting in the grid; only voxels at
   equal distance from two exits are assigned by the fixed neighbor order. A plateau
   without an exit is a **regional maximum**. Following the pointers from every voxel
   (pointer doubling) ends at a regional maximum: the voxels that end at the same maximum
   form its **basin**.
2. **Prominence.** On a voxel grid, the distance field has spurious maxima: along the axis
   of a cylinder or the mid-plane of a plate the values wobble with the position of the
   voxel centers. The **prominence** of a maximum is how far the field must descend from
   it before a higher maximum can be reached: ``d_peak - d_saddle``, where ``d_saddle`` is
   the highest pass (the largest ``min(d_u, d_v)`` over neighboring voxels ``u``, ``v`` of
   two basins) on the way to a higher maximum. It is computed by merging basins in the
   order of decreasing pass height, the lower maximum dying into the higher one (0-dimensional
   persistence). The highest maximum of each body never dies: its prominence is ``None``.
3. **Hot spots.** A maximum is a hot spot when its prominence is larger than
   ``min_prominence_m``, or it is the highest maximum of its body. The default threshold is
   :data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` voxel diagonals (see "Threshold").
4. **Feeding zones.** The basins are flooded from the hot spots in the order of decreasing
   pass height: a basin without a hot spot joins the zone it meets over its highest pass,
   and two zones that both hold a hot spot never merge (watershed from markers on the basin
   adjacency graph). Every voxel inside the solid belongs to exactly one zone, and every
   zone is connected. Along a bar of constant section the steepest ascent follows the grid
   error of the field, so this border can lie anywhere on the bar. On a field measured to the
   surface the borders are therefore drawn again: in the middle of the narrowest stretch
   between the zones (:func:`_split_at_narrowest_stretch`). The radius is compared there with its
   largest value in the cell of each voxel, not at the center, so that the grid error does not
   count. Parts whose radii differ by less than :data:`_SAME_PASS_DIAGONALS` belong to the same
   stretch: the border can lie past a neck that is thinner than its bar by less than that. On
   square bars with one neck, 4 to 15 voxels across, metal crossed the neck when its radius was up
   to 0.045 voxel diagonals below that of the bar, once in 12 runs at 0.058 (a neck half a voxel
   long), and never from 0.06 on: a tenth of a voxel edge. A
   branch from the middle of a bar between two equal hot spots still goes to one of them by
   chance. A field without its surface mesh, such as that of a bare grid, keeps the first borders.
5. **Necks.** Two zones that touch are connected by a neck. Its radius is the highest pass
   between them, the radius of the largest sphere that can move from one zone to the
   other. The necks belong to the first borders of step 4. Where three or more zones meet,
   the zones drawn again can touch without a neck of their own, or have a neck and no longer
   touch. A riser on one zone feeds the other only through this neck (the Heuvers
   criterion, ``lit_modulus.md``). How far the radius can be from the true one is in "Neck
   radius".

Neck radius
-----------

The radius ``k`` of a neck is read at voxel centers. This section compares it with the **true
radius** ``n``: the radius of the largest ball whose center can move from the peak voxel center of
the one hot spot to that of the other inside the solid, by whatever way, and 0 when there is no way.
The solid is the surface mesh; how far the mesh lies from the CAD model is not included, nor is the
rounding error of the field (:meth:`~mrfoundry.analysis.edt_field.DistanceField.rounding_rtol`).
``g`` is the voxel diagonal ``|spacing|``. On a field measured to the surface both sides are
bounded (own derivation). The zones here are those with the first borders of step 4:

* **The true radius can be smaller**, by at most ``k - sqrt(k^2 - g^2 / 4)``, and by ``k`` for
  ``k <= g / 2`` (:attr:`ZoneConnection.neck_radius_uncertainty_m`). The voxels of the two zones
  hold a chain of neighboring voxel centers from one hot spot to the other on which the field is
  nowhere below ``k``, because each zone was flooded in the order of decreasing pass height. Join
  the centers by straight links. Somewhere on this way is a point ``m`` with a surface point ``p``
  no farther than ``n``; otherwise a larger ball could move along it. ``m`` lies on the link of two
  centers ``u`` and ``v``, at the distances ``s`` and ``t`` from them, with ``s + t <= g``, also
  for neighbors across a voxel corner. The mean of ``|u - p|^2`` and ``|v - p|^2``, weighted by
  ``t`` and ``s``, is ``|m - p|^2 + s t <= n^2 + g^2 / 4``, and ``k^2`` is not larger than the
  smaller of the two. For ``k <= g / 2`` this leaves ``n = 0`` possible: the two centers can lie
  in parts of the solid that do not touch at all, closer together than the grid can separate, and
  the neck exists only on the grid. The
  grid cannot tell such a neck from a real one (:attr:`ZoneConnection.connection_shown`).
* **The true radius can be larger**, by at most ``b - k + g / 2``
  (:attr:`ZoneConnection.neck_radius_uncertainty_above_m`), where ``b`` is the narrowest neck on
  the widest way between the two hot spots through any zones. Follow the center of the largest ball
  and take the voxel that holds it at every moment. Voxels that follow each other share at least a
  corner, and for ``n > g / 2`` their centers lie inside the ball, so in the same piece of the
  casting: they are neighbors. The center of each is at most ``g / 2`` from the way, and the
  distance to the surface changes by no more than the distance moved, so the field on this chain
  is at least ``n - g / 2``. Hence ``b >= n - g / 2``. (For ``n <= g / 2`` the chain may leave the
  solid, but then the bound says nothing more than ``n <= g / 2``.) For a neck that is itself the
  narrowest place of the widest way, ``b = k`` and the bound is ``g / 2``. Every neck of a feeding
  route (:mod:`.feeding`) is one. Beside a wider way through other zones ``b`` is larger than
  ``k``: a ball that takes the direct way cannot be larger than one that may take any.

Both bounds also hold for the largest ball that stays on the direct way of a neck beside a wider
one: the chain of the first bound lies in the two zones, so a ball of the lower radius passes along
it, and no ball on the direct way is larger than the largest on any way. The upper bound is wide
there, because it is the bound of the wider way.

So the whole error is at most half a voxel diagonal to either side for a neck on the widest way,
and on the side where the true neck is smaller it falls as ``g^2 / (8 k)`` once ``k`` is well above
``g``. Both values are limits, not estimates, and the radius is not corrected. Not covered are:

* the field of a bare grid, also where a casting falls back to it (:mod:`.edt_field`). It can be too
  high by more than a diagonal at a re-entrant edge or in a narrow gap ("Threshold"), and a neck
  is such a place. Both values are ``None`` there;
* a real neck of at most half a diagonal that the grid closes: it is not in the list at all.

Bodies
------

Two bodies with mold between them can have voxels that touch at an edge or a corner, up to
``sqrt(3)`` voxel edges apart on a cubic grid. Up to method version 3 those voxels were
neighbors, so the analysis gave a neck, and :mod:`.feeding` a feeding route, through the mold
(issue #2190). The voxels alone do not tell such a gap from metal that is thinner than a voxel
or from the tip of a corner tilted against the grid, whose voxels touch in the same way. The
surface mesh does (:attr:`~mrfoundry.analysis.edt_field.DistanceField.surface_mesh`):

* Voxels connected through voxel faces are one body. Bodies closer together than the grid can
  separate are therefore joined, as before, and can have a neck between them. Where faces of the
  bodies lie opposite each other, the warning
  :data:`~mrfoundry.analysis.distance_analysis.BODY_GAP_QUANTITY` of the distance field names
  that gap. Where only their edges come close, nothing warns: 4 of 24 tilted grids of two cubes,
  with gaps of 0.13 to 0.5 voxels, gave such a neck (issue #2190). A finer grid tells them apart.
* Two voxels that touch only at an edge or a corner are in the same body when they lie in the
  same body of the surface mesh (:func:`mrfoundry.geometry.separate_bodies.separate_bodies`:
  shells that touch or overlap are one body, a cavity belongs to the body around it). The body
  of a voxel is that of the surface triangle nearest to its center: a straight way from the
  center into another body leaves the first one through its own surface.

No tolerance on the grid enters. This rule never splits a casting that is one body: it gives the
bodies and necks of version 3, also with voxels that touch only at an edge or a corner at a tilted
corner or in a thin tilted web. A web whose voxels do not touch at all is still lost, as in version
3: at 0.6 voxels of thickness that split 3 of the 60 tilted grids of two blocks described below.
Measured at 2 mm voxels:

* A 40 mm and a 30 mm cube 0.5 to 2 voxels apart, 60 random rotations: of the 49 grids that
  separate the cubes by faces, version 3 gave a neck on 24 and this version on none.
* 171 random rotations each of a cube, a plate and an L, T and X junction: 11 of the 855 grids
  hold a corner voxel without a face link to the rest. All 855 gave the bodies and
  necks of version 3.

**Without a surface mesh** (a bare voxel grid, or a mesh that is not watertight) a body is a part
of the solid connected through voxel faces only. The choice is between two errors. Joining voxels
at edges and corners can feed a zone through the mold, without any warning. Not joining them can
split one casting: at 0.6 voxels of web thickness, 45 of 60 tilted grids of two blocks joined by a
web lost the neck between the blocks. Each fragment is then a hot spot of its own, however small,
and an unfed zone in :mod:`.feeding`. That error can be seen, so it is the one taken. The
analyses of a casting always have the mesh; :func:`mrfoundry.workflow.analyze_hot_spots` adds it to
a field read from a file.

Threshold
---------

The field of a casting is the exact distance to its surface
(:attr:`~mrfoundry.analysis.edt_field.DistanceReference.SURFACE`; the exception, bodies that nearly
touch, is in :mod:`mrfoundry.analysis.edt_field`), so a spurious maximum (true
prominence 0) comes only from where the voxel centers lie: along a ridge that is not parallel to
the grid axes, they come nearer to it at some places than at others. Its prominence is at most
half a voxel diagonal. From a point where the true field has no maximum, a path leads to a higher
one without going down. Every point of the path lies within half a diagonal of the center of its
voxel, and the true distance changes by no more than the way, so the values at those centers are
at most half a diagonal below the start (own reasoning). This needs a solid that is thick enough:
where the grid breaks a thin wall or a sharp edge into separate pieces, each piece has a hot spot
of its own, whatever the threshold, and the warnings about too few voxels name it. The default
threshold of one voxel diagonal is twice that. It was set for the field of a bare voxel grid,
described next, and is kept until it is decided again for the exact field (issue #1069).

**Bare voxel grid.** Its field is the distance to the nearest outside voxel center
(:attr:`~mrfoundry.analysis.edt_field.DistanceReference.OUTSIDE_VOXEL_CENTER`). A voxel is
inside when its center is inside the solid, so the segment from an inside voxel center to an
outside one crosses the surface: this field never underestimates the true distance to the
surface. It overestimates it by at most one voxel diagonal
``|spacing|`` where a ball of half a diagonal fits outside the solid at the surface point
nearest to the voxel (a face, a convex edge or a convex corner): every ball of half a
diagonal holds a voxel center, and that outside center is at most one diagonal from the
surface point. Along one axis alone the overestimate already reaches almost a full voxel
edge, when the surface lies just beyond an inside center. At a re-entrant edge, or in a gap
narrower than a diagonal, the overestimate can be larger.

These bounds on the field do not bound the prominence of a spurious maximum (true
prominence 0): it depends on how much the overestimate varies between neighboring voxels,
and on how far the voxel centers along a ridge lie from it. The default threshold of one
voxel diagonal (:data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` = 1, the bound of the
overestimate) is therefore checked by measurement, not derived. Measured on 120 solids with
random orientation and position against the grid, on the field of a bare grid (40 each of
cylinders, spheres and plates with radii or half thicknesses of 2 to 20 voxels, cubic voxels;
the slow test in
``tests/test_hot_spots.py``): the largest spurious prominence was 0.78 voxel edges (0.45
diagonals), against a threshold of ``sqrt(3) = 1.73`` voxel edges. It is a numerical
tolerance, not a physical constant; a caller can pass another ``min_prominence_m``, and it
is recorded in the provenance. A real hot spot whose prominence is not larger than the
threshold is not resolved by the grid: a finer grid (the convergence study h vs h/2) shows
it, and a warning points to it when its prominence is larger than half the threshold (see
"Warnings").

Core and position
-----------------

The **core** of a hot spot is the set of voxels of its zone, connected to the peak within
the zone, whose distance is within ``min_prominence_m`` of the peak: the voxels that cannot
be told from the peak on this grid. When the zone holds an unresolved maximum (see
"Warnings") whose saddle lies in that range, the core keeps only the voxels above the
saddle, so it does not reach across the neck to that maximum. Its voxel count and centroid
are reported, and so is the highest saddle of an unresolved maximum of the zone
(:attr:`HotSpot.unresolved_saddle_m`), so that other analyses can stop at it as well.
A border drawn again (step 4) can put such a maximum into a zone whose own peak is not above the
saddle, with a threshold below one voxel diagonal; the core is then only the connected voxels with
the peak value.

The core is not a good place to look for the position. Next to a junction of plates the
true distance over the mid-planes of the plates is lower than at the junction by much less
than the threshold (by ``0.086 t`` for an L junction and ``0.125 t`` for a T junction of
plates of thickness ``t``, against one voxel diagonal, ``0.22 t`` to ``0.43 t`` at 8 to 4
voxels across the plate), so the core holds the mid-planes of all the plates, as far as
they reach. Its centroid then lies down one of the plates or outside the solid, and the
core voxel nearest to it, the position of method version 2, was 15 to 21 mm from the
junction on the T0 L and T junctions at every spacing from 2 to 5 mm, and 94 mm for an L
with 400 mm legs (review of ``main`` at 8481fe6, issue #241).

The reported **position** is therefore taken at the peak, not from the whole core:

1. The candidates are the core voxels with the peak value. On a flat maximum that the grid
   samples evenly (the mid-plane of a plate or the axis of a cylinder parallel to the grid
   axes, the corner line of an L junction along the extrusion) they are the whole flat
   part. On a coarse grid they can also be separate places with the same value, for
   example the corner of an L junction and points on the mid-planes of its legs.
2. Among them, those with the largest sum of the field over their 26 neighbors (outside
   the solid counts as 0) are kept: of two voxels with the same value, the one with more
   of the thick section around it lies deeper in the solid. At an L junction this is the
   corner and not the mid-plane of a leg, where the field falls off on both sides. The
   field of :func:`.edt_field.distance_field_m` carries single-precision values, so their
   sum in double precision is exact and equal neighborhoods tie exactly, in any order (a
   plate's mid-plane stays whole, a symmetric junction stays symmetric); a field of
   double-precision values can break such a tie by a rounding error.
3. The position is the kept voxel nearest to their centroid (ties to the lower voxel
   index). The distances are calculated from the voxel indices, and distances that differ by
   less than :data:`_POSITION_TIE_FRACTION` of a voxel edge are equal, so moving the model
   together with its grid does not change the voxel (issue #2195).

No tolerance of the field enters: the position depends only on the order of its values. Measured
on the T0 solids of ``tests/test_hot_spots.py``:

* L and T junction, at the default grid and at every requested spacing from 1.5 to 5 mm in
  steps of 0.05 mm: the position lies within 3.6 mm (L) and 4.3 mm (T, at a requested
  4.9 mm) of the axis of the largest inscribed spheres, at most 0.52 voxel diagonals,
  against 15 to 21 mm for version 2. At 4 mm, an L with 400 mm legs: 2.9 mm, a T with a
  300 mm web: 2.5 mm (version 2: 94 mm for both). All on the field of a bare grid. The slow test
  ``test_position_on_junctions_over_a_sweep_of_spacings`` repeats this; the fast tests
  check the default grid and 2.5 mm.
* Cube, sphere, cylinder, plate and X junction, at the default grid and at 5, 2.5 and 2 mm:
  the position lies as far from the center as in version 2. In 8 of these 20 cases it is
  another voxel at that distance (for example the sphere at 5 mm: version 2 reported the
  voxel centered at (+2.5, +2.5, +2.5) mm from the center, this version the one at
  (-2.5, -2.5, -2.5) mm), because the voxels at equal distance are now ordered differently.

**Limitation: a flat maximum tilted against the grid.** Where the grid does not sample a
flat maximum evenly (the mid-plane of a plate, the axis of a cylinder, the junction line of
plates, tilted against the grid axes; a tilt of 1 or 2 degrees is enough), only a few
voxels hold the peak value, where the sampling happens to come closest to the flat maximum,
and the position is one of them: it lies on the flat maximum, but anywhere along it.
Measured on the T0 cylinder, plate, L, T and X junction rotated about the center of their
bounding box by the extrinsic x, y, z angles (1, 2, 0), (5, 3, 0), (33, -12, 7) and
(10, 20, 30) degrees, at the default grid and at 2.5 mm (``test_position_on_tilted_solids``,
slow; the plate rotated by (1, 2, 0) degrees holds an unresolved maximum and warns on both
grids, see "Warnings", and is left out), on the field of a bare grid except for the
convergence check, which uses the exact field:

* The position lies within 4.7 mm of the axis of the cylinder (at its default grid, 15.8 mm
  voxels) and within 2.0 mm of the mid-plane of the plate and of the junction lines.
* It lies up to 53 mm from the middle of the axis of the cylinder, 55 mm from the center of
  the plate and 38, 34 and 31 mm from the middle of the junction line of the L, T and X
  junction. The rule of version 2 (the core voxel nearest to the core centroid) gives 14,
  3, 21, 18 and 3 mm on the same cores.
* The convergence check h vs h/2 at 4 mm (:mod:`.hot_spot_convergence`;
  ``test_convergence_on_tilted_solids``, slow): the position moves by up to 128 mm (the
  plate) and 59 mm (the cylinder). The coarse position still lies in the fine core, so the
  check does not warn. On the field of a bare grid the largest shift was 67 mm (the
  cylinder), against 30 mm (the L) with the rule of version 2.
* The core centroid lies at the middle of the cylinder, the plate and the X junction
  (within 0.1 mm), but 14.5 to 27.6 mm from the junction line of the L and T junction.

So none of the three reported points (position, peak voxel, core centroid) is the middle
of the hot spot on all of these solids. No warning is given for this case: it would fire on
almost every casting with a wall that is not parallel to the grid axes. ADR 0011 (open
question 2) asks which point, or which distance to the core, counts for the M1
acceptance.

Warnings (rule 11)
------------------

A hot spot whose inscribed diameter is less than
:data:`mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels of the largest edge (beyond
the rounding error of the field) is not resolved by the grid: its position and its
existence depend on the grid. The diameter is not ``2 d_peak``, because the peak voxel center
seldom lies on the ridge. It is counted as ``d_peak + d_1 + h``, where ``d_1`` is the value of
the neighbor across the ridge (on the axis on which the field falls fastest from the voxel, the
higher of the two face neighbors) and ``h`` the voxel edge along that axis. Across a flat wall
parallel to a grid plane the two centers lie on both sides of the mid-plane, one voxel edge
apart, so the sum is the thickness of the wall wherever its faces lie. A wall of one voxel has no
neighbor inside (``d_1 = 0``), so the sum is too large by less than ``h``. Across a wall tilted
against the grid the neighbor lies only ``h cos(t)`` further across, with ``t`` the angle between
the axis and the normal of the wall, so the sum is too large by ``h (1 - cos(t))``: 0 to
``(1 - 1/sqrt(3)) h = 0.42 h``, the most for a normal along the space diagonal of a cubic voxel. A
tilted wall of 3.6 to 4 voxels can therefore stay without this warning. On the field of a bare
grid ``d`` is measured to outside voxel centers beyond the surface, and the diameter is
``d_peak + d_1``: with
``n`` voxel centers inside a flat wall ``d_peak`` is ``n h / 2`` for even ``n`` but
``(n + 1) h / 2`` for odd ``n``, and the sum is ``n h`` for both. This is the estimate of the
thinnest wall in :mod:`mrfoundry.mesh.resolution`. When the faces lie on voxel faces, all these
give the same count. It is taken at every core voxel with the peak value and the smallest
counts: on a plateau (the mid-plane of a plate) the axis across is ambiguous at the rim of
the plateau, where the field falls as fast along the plate as across it. Since the field
changes by at most one voxel edge between face neighbors, the estimate lies between
``2 d_peak`` and ``2 d_peak + h`` (between ``2 d_peak - h`` and ``2 d_peak`` on the field of a
bare grid).

That check covers the walls that hold a hot spot only. A wall that holds none, such as a fin
or a plate whose mid-plane drains into a thicker section, is not resolved by the grid either
when it is thinner than :data:`~mrfoundry.mesh.resolution.MIN_VOXELS_ACROSS_WALL` voxels:
the field in it, and so the zones, the necks and any hot spot that a finer grid would show
there, depend on the grid (issue #983). The analysis therefore also carries the warning
:data:`~mrfoundry.mesh.resolution.VOXELS_ACROSS_WALL_QUANTITY` (the number of voxels across
the thinnest wall) when the thinnest wall of the casting is below that count. The wall is
the thinnest-wall estimate of :func:`mrfoundry.mesh.resolution.estimate_thinnest_wall`,
which is defined on the distance to the nearest outside voxel center: ``d + d_1`` as above, but
its smallest value over the ridge points of the whole field instead of over the tops of the hot
spots. The field of a bare grid is used as it is; for a field measured to the surface the
estimate computes the other one from the grid; the count and its
rounding tolerance are those of :func:`mrfoundry.mesh.resolution.wall_resolution_check`.
So this warning agrees with the thinnest-wall warning of the grid generator when the
generator estimates the wall (it uses the same estimate), except next to an acute edge: the
generator leaves out the steps of the voxelized edge by the surface mesh ("Acute edges" in
:mod:`mrfoundry.mesh.resolution`), which this analysis does not have, so it can warn of a wall
of about one voxel there that the generator does not report. A section that the estimate
leaves out gives no warning here, and neither does it in the generator: the estimate takes
ridges only, so a thin rib that is short and ends in a thicker section is not counted as a
wall (:mod:`mrfoundry.mesh.resolution`, "Hidden ridges" and "Limitations"). Measured on a
cube of 40 voxels with a rib of 3 voxels across on one face, at voxels of 1 to 5 mm: a rib
up to 5 or 6 voxels long gives no warning (the estimate is either the cube, with a hidden
ridge of 4 voxels, or 4 voxels), a longer one gives one of 3 voxels. A strict xfail test
records this gap (follow-up of issue #983). On walls oblique to the grid axes and on curved
walls the estimate can be more than a voxel too small (:mod:`mrfoundry.mesh.resolution`,
"Measured accuracy"), so a wall slightly thicker than the required count can warn as well:
of the 120 random solids of the threshold measurement (see "Threshold"), two tilted
cylinders of 5.0 and 4.6 voxels diameter do, with estimates of 3.97 and 3.65 voxels. A wall
that holds a hot spot and is also the thinnest gives both warnings, one about the hot spot
and one about the wall. The warning belongs to the analysis, not to a hot spot, because the
estimate gives no place.

A maximum whose prominence is larger than :data:`UNRESOLVED_PROMINENCE_FRACTION` (one half)
of ``min_prominence_m`` but not larger than ``min_prominence_m`` is not a hot spot. With the
default threshold it is above the bound of a spurious prominence on the exact field (half a
voxel diagonal, see "Threshold"), so it may be a real hot spot that the grid does not resolve,
for example a thick section joined to an equally thick one by a neck only slightly thinner. The
hot spot whose zone holds it carries a warning
(:data:`HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY`, the largest such prominence in meters):
its zone, and the zone modulus, may cover two hot spots.

A prominence that differs from one of these two limits by no more than the rounding of the field
(:meth:`~mrfoundry.analysis.edt_field.DistanceField.rounding_rtol`) equals it, so the voxel size
does not decide (issue #2193). The two lower limits of the core are treated alike. A threshold of 0
still gives every maximum.

On the field of a bare grid the warning can also be a false alarm, on a plate tilted slightly
against the grid. A line of voxels across it holds ``n`` centers at some places and ``n + 1``
at others, where ``n`` is the whole part of the thickness along that line in voxel edges ``h``.
Where the count stays the same over a wide enough area, the field on the mid-plane is
``ceil(k / 2) h`` for ``k`` centers: the same for both counts when ``n`` is odd, and one edge
higher where there are ``n + 1`` when ``n`` is even. Each such place is then a maximum of prominence
``h``, 0.58 voxel diagonals of a cubic voxel, which is above the limit of one half although the
plate has a single flat maximum. Measured on the T0 plate rotated by (1, 2, 0) degrees: it
warns at exactly the spacings with an even ``n``, 30 of the 101 from 1.5 to 4 mm in steps of
0.025 mm. This is not a rule for every tilt: with less tilt the count may not change across the
plate, and with more tilt the areas of one count are narrower, so the prominence can be smaller
for an even ``n``. For an odd ``n`` it can be larger than 0, also on this plate, but there it
stayed below the limit. The exact field does not have this false alarm: a spurious prominence
is at most half a voxel diagonal there (see "Threshold"), which is not above the limit. On the
same plate and spacings it was at most 0.28 voxel diagonals.

Metal without a hot spot of its own, such as a wall that joins several bosses or a bar between
two blocks, can go as a whole to the zone it reaches over the widest pass. (A bar along the grid
axes has a flat ridge and is shared by proximity, see step 1; tilted, it gets a maximum of its
own.) When other zones are reached over passes at most :data:`UNDECIDED_PASS_DIAGONALS` voxel
diagonals narrower, the grid cannot tell which one is the right one, and equal parts of a casting
can get very different zones. A zone with more than :data:`UNDECIDED_VOLUME_FRACTION` of such
undecided volume carries a warning (:data:`HOT_SPOT_UNDECIDED_VOLUME_QUANTITY`, the share) that
names the other zones. The modulus of the zone, and those of the others, then depend on the split.
No warning is no proof that the split is right: metal that the steepest ascent leads to a hot spot
directly is not checked. The metal is found with the first borders of step 4 and counted in the
zone that holds it in the end. Where the borders drawn again divide it evenly, as on a bar between
two equal blocks, the zones are reliable and the warning is a false alarm. On the field of a bare
grid a pass can be off by a whole voxel diagonal, so undecided metal can be missed there.

Memory and time
---------------

The two loops over all neighbor pairs (steepest ascent, passes between basins) run in
blocks of the grid; the rest works on the inside voxels with int32 indices. Peak memory is
about 30 bytes per inside voxel plus 8 bytes per grid cell on top of the field, more when
the field has many spurious maxima (about 70 bytes per inside voxel on a tilted plate with
one maximum per thousand voxels). One byte per inside voxel (``ascent``) stays with the
result. The thinnest-wall estimate of the warning above (see
"Warnings") runs before the loops; it needs about 9 bytes per grid cell (measured on a
sphere and a plate of 80^3 cells) plus 16 bytes per local maximum of the field, and 8 bytes
per grid cell more for a field that is not 0 outside the solid, less than the loops. It
adds about 10 to 20 % to the time of :func:`find_hot_spots` (0.08 to 0.15 s of 0.66 to
0.75 s, measured on a block, a plate and a block with a fin of 160^3 cells). For a field
measured to the surface it also runs the distance transform of the grid (13 bytes per grid cell
and the time of one ``edt`` call more). Drawing the borders again takes most of the time where
long even bars or walls lie between the hot spots, since the distance is then measured at many
points in their voxels: with four threads 4 s of 5 s on a tray with walls (0.3 million voxels
inside) and 8 s of 11 s on a housing.

The surface mesh is read only when voxels without a face link touch and the mesh has several
shells. Most of the time goes into finding the triangles of different shells whose bounding boxes
come close, so it depends on how many boxes overlap, not only on the number of triangles. On top of
the rest of the analysis:

* two tilted boxes, 24 triangles, 6.8 million cells: 0.3 s (1.7 s without);
* three nested spheres, 1 million triangles, 4.3 million cells: 10 s and a peak of 640 MB (2 s and
  115 MB without);
* a tilted cylinder in a sleeve, whose long thin triangles lie side by side: 0.5 s with 4320
  triangles. The search for the bodies alone takes 2.4 s with 12000 triangles and 9 s with 24000.

A field without its nearest triangles (one read from a file, or one of bodies that nearly touch)
takes up to 0.7 s more.

Feeding-zone moduli
-------------------

:func:`zone_moduli` gives the modulus ``V/A`` of every zone with
:func:`mrfoundry.analysis.modulus.region_modulus` (ADR 0005, option 1): the cooling area of
a zone is the casting surface attributed to it, without the necks to neighboring zones.
Given the volume enclosed by the surface mesh, it also checks the volume of all zones
together against it and puts the warning of a large deviation on every zone modulus.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import dataclasses
import heapq
import itertools
import math
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis._checks import real_number_as_float
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.edt_field import DistanceField, DistanceReference
from mrfoundry.analysis.modulus import (
    RegionModulus,
    VolumeAttribution,
    _region_moduli,
    attribute_volume,
    volume_deviation_warning,
)
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import checked_total_volume_m3
from mrfoundry.mesh.resolution import (
    MIN_VOXELS_ACROSS_WALL,
    VOXELS_ACROSS_WALL_QUANTITY,
    estimate_thinnest_wall,
    voxels_across_wall_range,
    wall_resolution_check,
)
from mrfoundry.mesh.surface_attribution import SurfaceAttribution
from mrfoundry.mesh.surface_distance import CellDistance, nearest_triangle

__all__ = [
    "DEFAULT_MIN_PROMINENCE_DIAGONALS",
    "HOT_SPOT_METHOD",
    "HOT_SPOT_METHOD_VERSION",
    "HOT_SPOT_UNDECIDED_VOLUME_QUANTITY",
    "HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY",
    "HOT_SPOT_VOXELS_ACROSS_QUANTITY",
    "UNDECIDED_PASS_DIAGONALS",
    "UNDECIDED_VOLUME_FRACTION",
    "UNRESOLVED_PROMINENCE_FRACTION",
    "BodyRule",
    "HotSpot",
    "HotSpotAnalysis",
    "ZoneConnection",
    "difference_rounding_m",
    "find_hot_spots",
    "zone_moduli",
]

HOT_SPOT_METHOD: Final = "mrfoundry.analysis.hot_spots.steepest_ascent_persistence"
"""Name of the hot spot and feeding zone method recorded in the provenance."""

_SAME_PASS_DIAGONALS: Final = 0.05
"""Passes that differ by less than this many voxel diagonals are taken as equal when the borders are
drawn again (:func:`_split_at_narrowest_stretch`): 0.17 mm for 2 mm voxels. A numerical tolerance.
Along even bars of 21 mm the largest distance in a cell varied by 0.006 mm (0.002 diagonals) in 45
poses, so 0.05 leaves a wide margin, and necks 0.35 mm smaller in radius than their bar are told
from it."""

_PASS_SLACK_DIAGONALS: Final = 0.01
"""How far below a pass a voxel may lie and still belong to its stretch, in voxel diagonals. A
numerical tolerance, about 6 times the variation that :data:`_SAME_PASS_DIAGONALS` names and more
than the error of the comparison in a cell."""

_BORDER_ROUNDS: Final = 5
"""How often the borders are drawn again at most (:func:`_split_at_narrowest_stretch`)."""

HOT_SPOT_METHOD_VERSION: Final = "6"
"""Version of the method. Bump it whenever the same field would give different hot spots
or zones."""

DEFAULT_MIN_PROMINENCE_DIAGONALS: Final = 1.0
"""Default prominence threshold of a hot spot, in voxel diagonals ``|spacing|``. A numerical
tolerance: the bound of the overestimate of the distance field of a bare grid, and more than
twice the largest spurious prominence measured on it; not a physical constant (module docstring,
"Threshold")."""

_POSITION_TIE_FRACTION: Final = 1e-9
"""Distances to a centroid that differ by less than this fraction of a voxel edge are equal. A
numerical tolerance far above the rounding of double-precision voxel indices (below 1e-11 for
grids of 10 000 voxels along an axis), not a physical constant."""

UNRESOLVED_PROMINENCE_FRACTION: Final = 0.5
"""A maximum whose prominence is larger than this fraction of ``min_prominence_m``, but not
larger than ``min_prominence_m``, is not a hot spot but may be a real one that the grid does
not resolve: the hot spot whose zone holds it carries a warning (module docstring,
"Warnings"). A numerical tolerance: with the default threshold it is half a voxel diagonal,
the bound of a spurious prominence on a field measured to the surface; on the field of a bare grid
a spurious one can exceed it. Not a physical constant."""

HOT_SPOT_VOXELS_ACROSS_QUANTITY: Final = "hot_spot_voxels_across"
"""Quantity name of the warning about a hot spot that the grid does not resolve."""

HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY: Final = "hot_spot_unresolved_prominence"
"""Quantity name of the warning about a zone that holds a maximum just below the threshold
(:data:`UNRESOLVED_PROMINENCE_FRACTION`); its value is the largest such prominence, in
meters."""

UNDECIDED_PASS_DIAGONALS: Final = 0.5
"""Two passes that differ by at most this many voxel diagonals count as equally wide in the
warning about undecided metal (module docstring, "Warnings"). A numerical tolerance: a radius
read at the voxel centers of a field measured to the surface is up to half a voxel diagonal too
small, so the difference of two of them is off by at most as much. (A very short neck can also
read too wide.) Not a physical constant."""

UNDECIDED_VOLUME_FRACTION: Final = 0.1
"""Largest share of the volume of a zone that may be undecided without a warning (module
docstring, "Warnings"). Our own choice, not a physical constant: the volume to feed is then
uncertain by up to a tenth. The modulus can change by more, since the undecided metal is mostly
thin: with a share of 15 % two equal blocks had 9.1 and 10.3 mm on the
field of a bare grid."""

HOT_SPOT_UNDECIDED_VOLUME_QUANTITY: Final = "hot_spot_undecided_volume"
"""Quantity name of the warning about metal that several zones reach equally well; its value is
the share of it in the volume of the zone that got it."""

_NAMED_ZONES: Final = 8
"""Most zones that the warning about undecided metal names; it counts the rest."""

_STRUCTURE_26: Final = np.ones((3, 3, 3), dtype=bool)
_OFFSETS: Final[tuple[tuple[int, int, int], ...]] = tuple(
    (i, j, k) for i, j, k in itertools.product((-1, 0, 1), repeat=3) if (i, j, k) != (0, 0, 0)
)
"""The 26 neighbor offsets in a fixed order; ties are broken by this order."""
_HALF_OFFSETS: Final[tuple[tuple[int, int, int], ...]] = tuple(o for o in _OFFSETS if o > (0, 0, 0))
"""13 offsets, one of each pair ``o`` and ``-o``, to visit every neighbor pair once."""
_FLAT: Final = 255
"""Steepest-ascent code of a voxel without a strictly higher neighbor (``uint8``)."""
_BLOCK_CELLS: Final = 1 << 18
"""Cells of one block of the blockwise neighbor loops: a cache size for speed, not a physical
constant. It does not change the result."""


class BodyRule(StrEnum):
    """What decides whether voxels that touch only at an edge or a corner lie in one body
    (module docstring, "Bodies")."""

    SURFACE_MESH = "surface_mesh"
    """The bodies of the surface mesh."""
    VOXEL_FACES = "voxel_faces"
    """No usable surface mesh: only voxels connected through voxel faces are one body."""


@dataclass(frozen=True)
class HotSpot:
    """One hot spot and the feeding zone that drains toward it.

    Attributes:
        zone: Label of the feeding zone in :attr:`HotSpotAnalysis.zones` (1, 2, ... in the
            order of decreasing ``inscribed_radius_m``).
        index: Voxel index of the reported position: among the core voxels with the peak
            value, those with the largest field sum over their neighbors, the one nearest
            to their centroid (module docstring, "Core and position").
        position_m: Center of that voxel, in meters.
        inscribed_radius_m: Distance field at the peak: the radius of the largest sphere
            inside the casting around the peak voxel center. On a field measured to the
            surface it is never above the inscribed radius of the hot spot, and at most half a
            voxel diagonal below it, where the peak voxel center misses the center of the
            largest inscribed sphere (by ``h / 2`` across a wall whose faces lie on voxel faces
            with an even number of voxels across, by nothing with an odd number). It is not
            corrected for that. On the field of a bare grid it is the distance to the nearest
            outside voxel center, so its grid error has either sign, depending
            on where the grid falls. It is high by up to about one voxel diagonal where the
            field overestimates the distance to the surface, more at a re-entrant edge or
            in a gap narrower than a diagonal (module docstring, "Threshold"): by 0 to
            ``h / 2`` across a wall whose faces lie on voxel faces (``h / 2`` for an odd
            number of voxels across, a third too large on a wall of 3 voxels), by almost a
            voxel edge where a face lies just beyond the outer voxel centers. It is low by
            up to half a voxel diagonal where the peak voxel center misses the center of
            the largest inscribed sphere (a sphere, or the axis of a cylinder, with an even
            number of voxels across). The voxels-across warning corrects for the high error
            (module docstring, "Warnings"); this value is not corrected.
        peak_index: Voxel index of the highest voxel of the zone.
        prominence_m: ``d_peak - d_saddle`` toward a higher hot spot; ``None`` for the
            highest hot spot of a body (module docstring, "Bodies").
        core_voxel_count: Number of voxels in the core (module docstring).
        core_centroid_m: Centroid of the core voxel centers, in meters (it can lie outside
            the core when the core is curved, and far from the hot spot when the core
            follows the mid-planes of plates that meet at a junction).
        zone_voxel_count: Number of voxels in the feeding zone.
        zone_volume_m3: Number of voxels of the feeding zone times the voxel volume. The
            volume of the zone modulus is more exact (:func:`zone_moduli`).
        unresolved_saddle_m: Highest saddle of an unresolved maximum of the zone (module
            docstring, "Warnings"): the core keeps only the voxels above it and those
            as high as the peak (module docstring, "Core and position"). That changes the core
            only when it lies within ``min_prominence_m`` of the peak. ``None`` when the
            zone holds no unresolved maximum.
        warnings: Warnings (rule 11).
    """

    zone: int
    index: tuple[int, int, int]
    position_m: tuple[float, float, float]
    inscribed_radius_m: float
    peak_index: tuple[int, int, int]
    prominence_m: float | None
    core_voxel_count: int
    core_centroid_m: tuple[float, float, float]
    zone_voxel_count: int
    zone_volume_m3: float
    unresolved_saddle_m: float | None = None
    warnings: tuple[RuleWarning, ...] = ()

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the hot spot."""
        return {
            "zone": self.zone,
            "index": list(self.index),
            "position_m": list(self.position_m),
            "inscribed_radius_m": self.inscribed_radius_m,
            "peak_index": list(self.peak_index),
            "prominence_m": self.prominence_m,
            "core_voxel_count": self.core_voxel_count,
            "core_centroid_m": list(self.core_centroid_m),
            "zone_voxel_count": self.zone_voxel_count,
            "zone_volume_m3": self.zone_volume_m3,
            "unresolved_saddle_m": self.unresolved_saddle_m,
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


@dataclass(frozen=True)
class ZoneConnection:
    """A neck between two feeding zones that touch before the borders are moved to the middle of
    the narrowest stretches (module docstring, steps 4 and 5).

    Attributes:
        zone_a: The zone with the smaller label.
        zone_b: The zone with the larger label.
        neck_radius_m: Highest pass between the zones: the largest ``min(d_u, d_v)`` over
            neighboring voxels ``u`` in one zone and ``v`` in the other, before the borders are
            moved. A value of the
            distance field, with the grid error of :attr:`HotSpot.inscribed_radius_m`. On a
            field measured to the surface it is mostly low. It can be high where the neck is
            shorter than about a voxel, because the centers of two neighboring voxels can lie on
            both sides of it. The next two attributes bound both errors. On the field of a bare
            grid the
            error has either sign: high by up to about one voxel diagonal where the field
            overestimates the distance to the surface, more at a re-entrant edge (0 to ``h / 2``
            where the faces of the neck lie on voxel faces), low by up to half a voxel diagonal
            where the voxel centers lie off the axis of the neck. Not corrected.
        neck_radius_uncertainty_m: How much smaller than ``neck_radius_m`` the true radius can
            be at most, because of the voxel grid (module docstring, "Neck radius"). Equal to
            ``neck_radius_m`` when the grid does not show that the neck exists. ``None`` on the
            field of a bare grid, which has no such bound.
        neck_radius_uncertainty_above_m: How much larger than ``neck_radius_m`` the true radius
            can be at most (same section); ``None`` on the field of a bare grid.
        voxel_a: Voxel of the neck on the side of ``zone_a``: with ``voxel_b`` the neighboring
            pair whose smaller distance is ``neck_radius_m``. It can lie in another zone when the
            border was moved to the middle of the narrowest stretch. ``None`` if not known.
        voxel_b: The other voxel, on the side of ``zone_b``.
    """

    zone_a: int
    zone_b: int
    neck_radius_m: float
    neck_radius_uncertainty_m: float | None = None
    neck_radius_uncertainty_above_m: float | None = None
    voxel_a: tuple[int, int, int] | None = None
    voxel_b: tuple[int, int, int] | None = None

    @property
    def connection_shown(self) -> bool | None:
        """Whether the grid shows that metal connects the two zones here: the true radius cannot
        be 0, as the reported one is above half a voxel diagonal. ``False`` means that the grid
        cannot tell a neck from no connection, ``None`` that no bound is known."""
        if self.neck_radius_uncertainty_m is None:
            return None
        return self.neck_radius_uncertainty_m < self.neck_radius_m

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the neck."""
        return {
            "zones": [self.zone_a, self.zone_b],
            "neck_radius_m": self.neck_radius_m,
            "voxels": None
            if self.voxel_a is None or self.voxel_b is None
            else [list(self.voxel_a), list(self.voxel_b)],
            "neck_radius_uncertainty_m": self.neck_radius_uncertainty_m,
            "neck_radius_uncertainty_above_m": self.neck_radius_uncertainty_above_m,
            "connection_shown": self.connection_shown,
        }


@dataclass(frozen=True, eq=False)
class HotSpotAnalysis:
    """Hot spots, feeding zones and necks of one distance field (:func:`find_hot_spots`).

    Attributes:
        field: The distance field the analysis was made on.
        zones: Read-only int32 array of the grid shape: 0 outside the solid, otherwise the
            label of the feeding zone of the voxel (:attr:`HotSpot.zone`).
        hot_spots: One hot spot per zone, in the order of the zone labels.
        connections: Necks between zones (:class:`ZoneConnection`), sorted by ``(zone_a, zone_b)``.
        min_prominence_m: Prominence threshold the hot spots were selected with.
        regional_maxima: Number of regional maxima of the field before the selection.
        warnings: All warnings of the hot spots, then the warning that the thinnest wall
            of the casting has too few voxels across, if it does (rule 11; module
            docstring, "Warnings").
        ascent: Read-only uint8 array with one value per voxel inside the solid, in the order of
            the grid: the steepest ascent of step 1, an index of the 26 neighbors. One byte per
            voxel, kept for :mod:`.zone_block`; ``None`` when not known.
    """

    field: DistanceField
    zones: NDArray[np.int32]
    hot_spots: tuple[HotSpot, ...]
    connections: tuple[ZoneConnection, ...]
    min_prominence_m: float
    regional_maxima: int
    warnings: tuple[RuleWarning, ...] = ()
    ascent: NDArray[np.uint8] | None = dataclasses.field(default=None, repr=False, compare=False)

    @property
    def has_warnings(self) -> bool:
        """Whether the analysis carries at least one warning."""
        return bool(self.warnings)

    @property
    def body_rule(self) -> BodyRule:
        """What told the bodies apart (module docstring, "Bodies")."""
        return _body_rule(self.field)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the method, the parameters and the results."""
        return {
            "method": HOT_SPOT_METHOD,
            "version": HOT_SPOT_METHOD_VERSION,
            "body_rule": self.body_rule.value,
            "min_prominence_m": self.min_prominence_m,
            "regional_maxima": self.regional_maxima,
            "hot_spots": [spot.to_provenance() for spot in self.hot_spots],
            "connections": [connection.to_provenance() for connection in self.connections],
            "warnings": [warning_provenance(w) for w in self.warnings],
        }


class _UnionFind:
    """Union-find over ``0..n-1`` with path halving."""

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        parent = self.parent
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i


def _blocks(shape: tuple[int, ...]) -> Iterator[tuple[int, int]]:
    """Ranges ``[i0, i1)`` of the first axis that split the grid into blocks of about
    :data:`_BLOCK_CELLS` cells."""
    rows = max(1, _BLOCK_CELLS // (shape[1] * shape[2]))
    for i0 in range(0, shape[0], rows):
        yield i0, min(shape[0], i0 + rows)


def _padded_block[T: np.generic](
    array: NDArray[T], i0: int, i1: int, fill: float | bool
) -> NDArray[T]:
    """``array[i0 - 1 : i1 + 1]`` with one cell of ``fill`` around it, also beyond the grid."""
    nx, ny, nz = array.shape
    block = np.full((i1 - i0 + 2, ny + 2, nz + 2), fill, dtype=array.dtype)
    lo, hi = max(0, i0 - 1), min(nx, i1 + 1)
    block[lo - i0 + 1 : hi - i0 + 1, 1:-1, 1:-1] = array[lo:hi]
    return block


def _shifted[T: np.generic](block: NDArray[T], offset: tuple[int, int, int]) -> NDArray[T]:
    """View of the neighbor at ``offset`` of every interior cell of a padded block."""
    i, j, k = (1 + o for o in offset)
    m, ny, nz = (size - 2 for size in block.shape)
    return block[i : i + m, j : j + ny, k : k + nz]


def _steepest_ascent_codes(
    field: DistanceField, bodies: NDArray[np.int32] | None
) -> NDArray[np.uint8]:
    """Per grid cell, the index in :data:`_OFFSETS` of the steepest ascending neighbor
    (module docstring, step 1), or :data:`_FLAT`. ``bodies`` holds the body label of every
    cell, or is ``None`` when the solid is one body. Cells outside the solid can get a code
    too; the caller ignores it."""
    grid = field.grid
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    lengths = [float(np.linalg.norm(np.asarray(offset) * spacing)) for offset in _OFFSETS]
    codes = np.full(grid.shape, _FLAT, dtype=np.uint8)
    mask = np.asarray(grid.mask, dtype=bool)
    for i0, i1 in _blocks(grid.shape):
        block = _padded_block(field.values_m, i0, i1, 0.0)
        # Outside cells count as 0, lower than every inside voxel.
        np.copyto(block, 0.0, where=~_padded_block(mask, i0, i1, False))
        center = _shifted(block, (0, 0, 0))
        best = np.zeros(center.shape, dtype=np.float64)
        slope = np.empty(center.shape, dtype=np.float64)
        better = np.empty(center.shape, dtype=bool)
        body = None if bodies is None else _padded_block(bodies, i0, i1, 0)
        code = codes[i0:i1]
        for k, (offset, length) in enumerate(zip(_OFFSETS, lengths, strict=True)):
            np.subtract(_shifted(block, offset), center, out=slope)
            slope /= length
            # Positive only toward a strictly higher neighbor; ties keep the first offset.
            np.greater(slope, best, out=better)
            if body is not None:
                better &= _shifted(body, offset) == _shifted(body, (0, 0, 0))
            np.copyto(best, slope, where=better)
            np.copyto(code, np.uint8(k), where=better)
    return codes


def _cell_distance(field: DistanceField, parallel: int) -> CellDistance | None:
    """The exact distance inside the voxel cells; ``None`` when the surface is not known."""
    if field.reference is not DistanceReference.SURFACE or field.surface_mesh is None:
        return None
    return CellDistance(field.surface_mesh, field.grid.spacing_m, parallel=parallel)


def _split_at_narrowest_stretch(
    zone: NDArray[np.int32],
    values: NDArray[np.float64],
    ascent: NDArray[np.integer[Any]],
    inside: NDArray[np.integer[Any]],
    lookup: NDArray[np.integer[Any]],
    padded_shape: tuple[int, int, int],
    spacing: NDArray[np.float64],
    peak_voxels: NDArray[np.integer[Any]],
    cells: CellDistance,
    origin_m: NDArray[np.float64],
) -> NDArray[np.int32]:
    """Divide the solid between the hot spots, with the borders in the middle of the narrowest
    stretches (issue #2209).

    The value of a voxel is here the largest distance to the surface in its cell
    (:class:`~mrfoundry.mesh.surface_distance.CellDistance`): along a bar of constant section it
    is the same everywhere, and a neck little thinner than the bar has a smaller one.

    Every contact between two zones of ``zone`` (a connected set of touching voxels) has a pass,
    the highest smaller value of two neighbors across it. All zones grow together from their hot
    spots, in steps from the highest pass to the lowest. Passes within
    :data:`_SAME_PASS_DIAGONALS` of the highest one left make one step. A step first gives every
    zone the voxels more than that above its passes, and then divides those down to its lowest
    pass, each to the zone that is nearest along the solid. So all the arms that meet at a junction
    are divided at once. The voxels below the last pass follow their steepest ascent. The borders
    of ``zone`` need not lie at the narrowest places, so the new borders among those voxels are
    then divided in the same way, up to :data:`_BORDER_ROUNDS` times. A voxel always joins the
    zone of a neighbor, so every zone is connected. The voxels must be those of one body.
    """
    n = inside.size
    diagonal = float(np.linalg.norm(spacing))
    tolerance = _SAME_PASS_DIAGONALS * diagonal
    slack = _PASS_SLACK_DIAGONALS * diagonal
    strides = (padded_shape[1] * padded_shape[2], padded_shape[2], 1)
    links = [int(np.dot(o, strides)) for o in _OFFSETS]

    def centers_m(ids: NDArray[np.integer[Any]]) -> NDArray[np.float64]:
        index = np.stack(np.unravel_index(inside[ids], padded_shape), axis=1) - 1
        return np.asarray(origin_m + (index + 0.5) * spacing, dtype=np.float64)

    # What is known of the largest distance in the cell of every voxel: it lies between these two.
    low = values.copy()
    high = values + 0.5 * diagonal
    result = np.full(n, -1, dtype=np.int32)
    result[peak_voxels] = zone[peak_voxels]

    looked_at = np.zeros(n, dtype=bool)

    def look_at(ids: NDArray[np.integer[Any]], limit: float) -> NDArray[np.integer[Any]]:
        """Find out which of the voxels ``ids`` are above the limit, and return those."""
        new = ids[~looked_at[ids]]
        looked_at[new] = True
        low_new, high_new = cells.bounds_m(centers_m(new), values[new])
        low[new], high[new] = np.maximum(low[new], low_new), np.minimum(high[new], high_new)
        unsure = ids[(low[ids] <= limit) & (high[ids] > limit)]
        above = cells.is_above(centers_m(unsure), values[unsure], limit)
        low[unsure[above]] = np.nextafter(limit, np.inf)
        high[unsure[~above]] = limit
        return ids[low[ids] > limit]

    def grow(limit: float) -> None:
        """Divide the free voxels above the limit that are connected to a zone among the zones."""
        # Only the voxels next to a zone, or to voxels above the limit, need a closer look.
        unsure = (result < 0) & (low <= limit) & (high > limit)
        ids = np.flatnonzero(unsure)
        next_to = np.zeros(ids.size, dtype=bool)
        for step_ in links:
            other = lookup[inside[ids] + step_]
            next_to |= (other >= 0) & ((result[other] >= 0) | (low[other] > limit))
        ids = ids[next_to]
        while ids.size:
            unsure[ids] = False
            found = look_at(ids, limit)
            near = np.concatenate([lookup[inside[found] + step_] for step_ in links])
            near = near[near >= 0]
            ids = np.unique(near[unsure[near]])
        free = np.flatnonzero((result < 0) & (low > limit))
        if not free.size:
            return
        part = _components(inside[free], padded_shape)
        lowest = np.full(part.max() + 1, np.iinfo(np.int32).max, dtype=np.int32)
        highest = np.full(part.max() + 1, -1, dtype=np.int32)
        for o in _OFFSETS:
            other = lookup[inside[free] + int(np.dot(o, strides))]
            near = np.where(other >= 0, result[other], -1)
            touching = near >= 0
            np.minimum.at(lowest, part[touching], near[touching])
            np.maximum.at(highest, part[touching], near[touching])
        contested = lowest < highest
        single = lowest == highest
        disputed = free[contested[part]]
        result[free[single[part]]] = lowest[part[single[part]]]
        if disputed.size:
            result[disputed] = _nearest_zone(disputed, result, inside, lookup, strides, spacing)

    basin = ascent
    while not np.array_equal(following := basin[basin], basin):
        basin = following
    ids, first, second = _peaks_and_passes(basin, values, inside, lookup, strides)
    low[ids] = np.maximum(low[ids], cells.search_m(centers_m(ids), values[ids]))
    levels = np.sort(np.concatenate([low[np.unique(basin)], np.minimum(low[first], low[second])]))
    levels = levels[::-1]
    start = 0
    while start < levels.size:
        stop = int(np.searchsorted(-levels, slack - levels[start], side="right"))
        grow(levels[start] + slack)
        grow(levels[stop - 1] - slack)
        start = stop
    grow(-np.inf)
    return result


def _peaks_and_passes(
    basin: NDArray[np.integer[Any]],
    values: NDArray[np.float64],
    inside: NDArray[np.integer[Any]],
    lookup: NDArray[np.integer[Any]],
    strides: tuple[int, int, int],
) -> tuple[NDArray[np.integer[Any]], NDArray[np.integer[Any]], NDArray[np.integer[Any]]]:
    """The voxels of all peaks and passes, and the two voxels of the highest pass between every
    two touching basins (``basin``: the peak voxel of every voxel)."""
    near, far = _contacts(basin, inside, lookup, strides)
    a, b = np.minimum(basin[near], basin[far]), np.maximum(basin[near], basin[far])
    height = np.minimum(values[near], values[far])
    order = np.lexsort((-height, b, a))
    a, b = a[order], b[order]
    pick = order[np.flatnonzero(np.r_[True, (a[1:] != a[:-1]) | (b[1:] != b[:-1])])]
    first, second = near[pick], far[pick]
    return np.unique(np.concatenate([basin, first, second])), first, second


def _contacts(
    zone: NDArray[np.integer[Any]],
    inside: NDArray[np.integer[Any]],
    lookup: NDArray[np.integer[Any]],
    strides: tuple[int, int, int],
) -> tuple[NDArray[np.integer[Any]], NDArray[np.integer[Any]]]:
    """The pairs of neighboring voxels in different zones."""
    near, far = [], []
    for o in _HALF_OFFSETS:
        other = lookup[inside + int(np.dot(o, strides))]
        at = np.flatnonzero((other >= 0) & (zone[other] != zone))
        near.append(at)
        far.append(other[at])
    return np.concatenate(near), np.concatenate(far)


def _contact_parts(
    contacts: tuple[NDArray[np.integer[Any]], NDArray[np.integer[Any]]],
    zone: NDArray[np.int32],
    values: NDArray[np.float64],
    inside: NDArray[np.integer[Any]],
    padded_shape: tuple[int, int, int],
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """The connected contact between two zones that each pair of voxels belongs to, from 0, and
    the pass of every such contact: its highest ``min(value_u, value_v)``."""
    u, v = contacts
    key = np.minimum(zone[u], zone[v]).astype(np.int64) * (int(zone.max()) + 1) + np.maximum(
        zone[u], zone[v]
    )
    number = np.empty(u.size, dtype=np.int64)
    count = 0
    order = np.argsort(key, kind="stable")
    for pair in np.split(order, np.flatnonzero(np.diff(key[order])) + 1):
        voxels = np.unique(np.concatenate([u[pair], v[pair]]))
        part = _components(inside[voxels], padded_shape)
        number[pair] = count + part[np.searchsorted(voxels, u[pair])]
        count += int(part.max()) + 1
    passes = np.full(count, -np.inf)
    np.maximum.at(passes, number, np.minimum(values[u], values[v]))
    return number, passes


def _components(
    cells: NDArray[np.integer[Any]], padded_shape: tuple[int, int, int]
) -> NDArray[np.int64]:
    """Number of the 26-connected set, from 0, that holds each of the voxels ``cells``."""
    from scipy import ndimage

    index = np.unravel_index(cells, padded_shape)
    low = [int(i.min()) for i in index]
    local = tuple(i - start for i, start in zip(index, low, strict=True))
    box = np.zeros([int(i.max()) + 1 for i in local], dtype=bool)
    box[local] = True
    labels, _ = ndimage.label(box, structure=_STRUCTURE_26)
    return np.asarray(labels[local], dtype=np.int64) - 1


def _nearest_zone(
    voxels: NDArray[np.integer[Any]],
    zone: NDArray[np.int32],
    inside: NDArray[np.integer[Any]],
    lookup: NDArray[np.integer[Any]],
    strides: tuple[int, int, int],
    spacing: NDArray[np.float64],
) -> NDArray[np.int32]:
    """The zone nearest to each of ``voxels`` (free, ``zone`` -1) along paths through them.

    Of two zones at the same distance, the one with the lower label; rounding of the summed
    lengths can decide between two different paths of the same length. The shortest paths grow
    from the zones in rounds as long as the shortest link: no link can lead back into the round,
    so every voxel is final when its round comes.
    """
    links = [
        (int(np.dot(o, strides)), float(np.linalg.norm(np.asarray(o) * spacing))) for o in _OFFSETS
    ]
    shortest = min(length for _, length in links)
    node = np.full(zone.size, -1, dtype=np.int32)
    node[voxels] = np.arange(voxels.size, dtype=np.int32)
    distance = np.full(voxels.size, np.inf)
    nearest = np.full(voxels.size, np.iinfo(np.int32).max, dtype=np.int32)

    def offer(
        to: NDArray[np.integer[Any]], length: NDArray[np.float64], label: NDArray[np.int32]
    ) -> NDArray[np.integer[Any]]:
        """Take the offers that are nearer (``to`` without repeats); return who took one."""
        better = (length < distance[to]) | ((length == distance[to]) & (label < nearest[to]))
        to = to[better]
        distance[to] = length[better]
        nearest[to] = label[better]
        return to

    waiting = []
    for step, length in links:
        other = lookup[inside[voxels] + step]
        at = np.flatnonzero((other >= 0) & (zone[other] >= 0))
        waiting.append(offer(at, np.full(at.size, length), zone[other[at]]))
    open_ = np.unique(np.concatenate(waiting))
    while open_.size:
        now = distance[open_] < distance[open_].min() + shortest
        source, waiting = open_[now], [open_[~now]]
        cells = inside[voxels[source]]
        for step, length in links:
            other = lookup[cells + step]
            to = np.where(other >= 0, node[other], -1)
            at = np.flatnonzero(to >= 0)
            waiting.append(offer(to[at], distance[source[at]] + length, nearest[source[at]]))
        open_ = np.unique(np.concatenate(waiting))
    return nearest


def _neck_voxels(
    zones: NDArray[np.int32], values: NDArray[np.float64], necks: dict[tuple[int, int], float]
) -> dict[tuple[int, int], tuple[int, int]]:
    """For every neck ``(a, b)`` (``a < b``), the flat grid indices of the voxel pair in
    zones ``a`` and ``b`` whose smaller distance is the neck radius. Among several pairs, the
    lowest index in ``a`` and then in ``b``."""
    if not necks:
        return {}
    shape = zones.shape
    # Above every label of the grid, also of zones without a neck, so that no two pairs share a key.
    zone_count = int(zones.max()) + 1
    wanted_keys = np.array([a * zone_count + b for a, b in necks], dtype=np.int64)
    wanted_values = np.array(list(necks.values()), dtype=np.float64)
    order = np.argsort(wanted_keys)
    wanted_keys, wanted_values = wanted_keys[order], wanted_values[order]
    best: dict[tuple[int, int], tuple[int, int]] = {}
    rows = max(1, _BLOCK_CELLS // (shape[1] * shape[2]))

    def span(delta: int, size: int, low: int = 0, high: int | None = None) -> tuple[int, int]:
        """Range ``[start, stop)`` of the voxels in ``[low, high)`` along one axis whose
        neighbor at ``delta`` lies inside the grid."""
        high = size if high is None else high
        start, stop = max(low, -delta), min(high, size - delta)
        return start, max(start, stop)

    for i0 in range(0, shape[0], rows):
        i1 = min(shape[0], i0 + rows)
        for offset in _HALF_OFFSETS:
            bounds = [
                span(offset[0], shape[0], i0, i1),
                span(offset[1], shape[1]),
                span(offset[2], shape[2]),
            ]
            here_slices = tuple(slice(lo, hi) for lo, hi in bounds)
            there_slices = tuple(
                slice(lo + d, hi + d) for (lo, hi), d in zip(bounds, offset, strict=True)
            )
            here, there = zones[here_slices], zones[there_slices]
            cross = (here > 0) & (there > 0) & (here != there)
            if not cross.any():
                continue
            local = np.nonzero(cross)
            za, zb = here[local].astype(np.int64), there[local].astype(np.int64)
            key = np.minimum(za, zb) * zone_count + np.maximum(za, zb)
            slot = np.clip(np.searchsorted(wanted_keys, key), 0, wanted_keys.size - 1)
            value = np.minimum(values[here_slices][local], values[there_slices][local])
            hit = (wanted_keys[slot] == key) & (value == wanted_values[slot])
            if not hit.any():
                continue
            here_coords = tuple(c[hit] + lo for c, (lo, _) in zip(local, bounds, strict=True))
            there_coords = tuple(c + d for c, d in zip(here_coords, offset, strict=True))
            fa = np.ravel_multi_index(here_coords, shape)
            fb = np.ravel_multi_index(there_coords, shape)
            swap = za[hit] > zb[hit]
            first = np.where(swap, fb, fa)  # the voxel in the zone with the smaller label
            second = np.where(swap, fa, fb)
            for k, f, s in zip(key[hit].tolist(), first.tolist(), second.tolist(), strict=True):
                pair = (k // zone_count, k % zone_count)
                if pair not in best or (f, s) < best[pair]:
                    best[pair] = (f, s)
    return best


def _body_rule(field: DistanceField) -> BodyRule:
    """What tells the bodies of ``field`` apart: its mesh, unless it has none or an open one."""
    mesh = field.surface_mesh
    if mesh is None or not mesh.is_watertight:
        return BodyRule.VOXEL_FACES
    return BodyRule.SURFACE_MESH


def _body_grid(field: DistanceField) -> NDArray[np.int32] | None:
    """Label of the body of every inside voxel, 0 outside (module docstring, "Bodies"), or
    ``None`` when no voxel has a neighbor in another body."""
    # heavy: keep them off the import path of the CLI
    from scipy import ndimage
    from scipy.sparse import coo_array
    from scipy.sparse.csgraph import connected_components

    grid = field.grid
    parts: NDArray[np.int32]
    parts, count = ndimage.label(grid.mask, output=np.int32)
    if count < 2:
        return None
    cell_a, cell_b = _touching_parts(parts)
    if cell_a.size == 0:
        return None
    first, second = parts.reshape(-1)[cell_a], parts.reshape(-1)[cell_b]
    joined = _same_mesh_body(field, cell_a, cell_b)
    links = coo_array(
        (np.ones(np.count_nonzero(joined), dtype=bool), (first[joined], second[joined])),
        shape=(count + 1, count + 1),
    )
    _, label = connected_components(links, directed=False)
    if np.array_equal(label[first], label[second]):
        return None
    # Part 0 is the outside and has no link, so its label is its own.
    bodies: NDArray[np.int32] = np.where(label == label[0], 0, label + 1).astype(np.int32)[parts]
    return bodies


def _touching_parts(
    parts: NDArray[np.int32],
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Flat grid indices of the voxel pairs that touch at an edge or a corner and lie in
    different parts (labels above 0)."""
    _, ny, nz = parts.shape
    cells_a: list[NDArray[np.int64]] = []
    cells_b: list[NDArray[np.int64]] = []
    for i0, i1 in _blocks(parts.shape):
        block = _padded_block(parts, i0, i1, 0)
        here = _shifted(block, (0, 0, 0))
        for offset in _HALF_OFFSETS:
            if sum(map(abs, offset)) == 1:
                continue  # voxels that share a face lie in one part
            there = _shifted(block, offset)
            cell = i0 * ny * nz + np.flatnonzero((here > 0) & (there > 0) & (there != here))
            cells_a.append(cell)
            cells_b.append(cell + (offset[0] * ny + offset[1]) * nz + offset[2])
    return np.concatenate(cells_a), np.concatenate(cells_b)


def _same_mesh_body(
    field: DistanceField, cell_a: NDArray[np.int64], cell_b: NDArray[np.int64]
) -> NDArray[np.bool_]:
    """Whether the two voxels of each pair (flat grid indices) lie in the same body of the
    surface mesh; ``False`` when no mesh tells (module docstring, "Bodies")."""
    mesh = field.surface_mesh
    if mesh is None or _body_rule(field) is BodyRule.VOXEL_FACES:
        return np.zeros(cell_a.size, dtype=bool)
    body_of_face = separate_bodies(mesh)
    if not body_of_face.any():
        return np.ones(cell_a.size, dtype=bool)
    # The surface point nearest to a point of the solid lies on the body that holds the point.
    cells, row = np.unique(np.concatenate([cell_a, cell_b]), return_inverse=True)
    if field.triangle is not None:
        triangle = field.triangle.reshape(-1)[cells]
    else:
        index = np.unravel_index(cells, field.grid.shape)
        centers = [field.grid.centers_m(axis)[index[axis]] for axis in range(3)]
        triangle = nearest_triangle(mesh, np.column_stack(centers))
    body = body_of_face[triangle][row]
    same: NDArray[np.bool_] = body[: cell_a.size] == body[cell_a.size :]
    return same


def _basin_passes(
    basin_grid: NDArray[np.int32], values_m: NDArray[np.float64], basin_count: int
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    """Highest pass ``max min(d_u, d_v)`` over neighboring voxels ``u``, ``v`` of every pair
    of touching basins (-1 in ``basin_grid`` is outside)."""
    pair_a: list[NDArray[np.int64]] = []
    pair_b: list[NDArray[np.int64]] = []
    pair_v: list[NDArray[np.float64]] = []
    for i0, i1 in _blocks(basin_grid.shape):
        basins = _padded_block(basin_grid, i0, i1, -1)
        values = _padded_block(values_m, i0, i1, 0.0)
        here = _shifted(basins, (0, 0, 0))
        inside = here >= 0
        for offset in _HALF_OFFSETS:
            there = _shifted(basins, offset)
            cross = inside & (there >= 0) & (there != here)
            if not cross.any():
                continue
            pair_a.append(here[cross].astype(np.int64))
            pair_b.append(there[cross].astype(np.int64))
            pair_v.append(
                np.minimum(_shifted(values, (0, 0, 0))[cross], _shifted(values, offset)[cross])
            )
        if pair_a:
            a, b, v = _pair_maxima(
                np.concatenate(pair_a), np.concatenate(pair_b), np.concatenate(pair_v), basin_count
            )
            pair_a, pair_b, pair_v = [a], [b], [v]
    if not pair_a:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty, np.empty(0, dtype=np.float64)
    return _pair_maxima(pair_a[0], pair_b[0], pair_v[0], basin_count)


def _pair_maxima(
    a: NDArray[np.int64], b: NDArray[np.int64], value: NDArray[np.float64], n: int
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    """Largest ``value`` for each unordered pair ``(a, b)`` with ``a != b``, labels below ``n``."""
    low = np.minimum(a, b)
    high = np.maximum(a, b)
    key = low * n + high
    if key.size == 0:
        empty = np.empty(0, dtype=np.int64)
        return empty, empty, np.empty(0, dtype=np.float64)

    def runs(
        key: NDArray[np.int64], value: NDArray[np.float64]
    ) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
        starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
        return key[starts], np.maximum.reduceat(value, starts)

    # Runs of equal keys first (neighboring voxels often share the pair): fewer to sort.
    key, value = runs(key, value)
    order = np.argsort(key)
    key, value = runs(key[order], value[order])
    return key // n, key % n, value


def _widest_ways_m(necks: list[tuple[int, int, float]], zone_count: int) -> list[float]:
    """For every neck ``(zone, zone, radius)``, zones from 0, the narrowest neck on the widest
    way between its two zones through any zones (module docstring, "Neck radius")."""
    widest = [radius for _, _, radius in necks]
    of_zone: list[list[int]] = [[] for _ in range(zone_count)]
    for e, (a, b, _) in enumerate(necks):
        of_zone[a].append(e)
        of_zone[b].append(e)
    group = list(range(zone_count))
    members = [[zone] for zone in range(zone_count)]
    for e in sorted(range(len(necks)), key=lambda e: -necks[e][2]):
        a, b, radius = necks[e]
        small, large = sorted((group[a], group[b]), key=lambda i: len(members[i]))
        if small == large:
            continue
        # The widest way between a zone of the one group and one of the other uses this neck.
        for zone in members[small]:
            for other in of_zone[zone]:
                if large in (group[necks[other][0]], group[necks[other][1]]):
                    widest[other] = radius
        for zone in members[small]:
            group[zone] = large
        members[large] += members[small]
    return widest


def _neck_uncertainties_m(
    field: DistanceField, neck_radius_m: float, widest_way_m: float
) -> tuple[float | None, float | None]:
    """How much smaller and how much larger than ``neck_radius_m`` the true radius of a neck can
    be at most (module docstring, "Neck radius")."""
    if field.reference is not DistanceReference.SURFACE:
        return None, None
    half_diagonal_m = math.hypot(*field.grid.spacing_m) / 2
    lowest_m = math.sqrt(max(0.0, neck_radius_m**2 - half_diagonal_m**2))
    # Exactly half a diagonal, also when the single-precision field puts it a rounding error above.
    if neck_radius_m <= half_diagonal_m * (1.0 + field.rounding_rtol(neck_radius_m)):
        lowest_m = 0.0
    return neck_radius_m - lowest_m, widest_way_m - neck_radius_m + half_diagonal_m


type _Neighbors = Callable[
    [NDArray[np.integer[Any]] | None, tuple[int, int, int]], NDArray[np.integer[Any]]
]
"""Compact index of the neighbor at an offset of some voxels (all if None), -1 outside."""


def _widest_ways(
    links: dict[int, list[tuple[int, float]]], hot: Collection[int]
) -> dict[int, float]:
    """Width of the widest way from any basin of ``hot`` to every basin without a hot spot."""
    widest: dict[int, float] = {}
    queue = [(-width, other) for b in hot for other, width in links.get(b, ())]
    heapq.heapify(queue)
    while queue:
        negative, basin = heapq.heappop(queue)
        if basin in widest or basin in hot:
            continue
        widest[basin] = -negative
        for other, width in links[basin]:
            if other not in widest:
                heapq.heappush(queue, (max(negative, -width), other))
    return widest


def _undecided_zones(
    edges: tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]],
    zone_of_hot: dict[int, int],
    basin_zone: NDArray[np.int64],
    tolerance_m: float,
) -> dict[int, int]:
    """The basins without a hot spot that could as well belong to other zones, each with those
    zones as a set of bits: bit ``z`` stands for the zone ``z`` (0-based).

    ``edges`` are the touching basins and their passes, ``zone_of_hot`` the zone of every basin
    with a hot spot. The width of a way is its narrowest pass, and a way does not lead through
    another hot spot. A zone counts for a basin when both hold:

    * Its widest way to the basin is at most ``tolerance_m`` narrower than the widest way from
      the basin to any hot spot. Without this, small steps could lead down a taper to its thin
      end.
    * Steps reach it whose passes are at most ``tolerance_m`` narrower than the widest way from
      the basin they start at. Without this, metal that hangs by a narrow root on clearly decided
      metal would count as undecided.

    Each is found in one pass over the edges for all the zones together. A zone costs one bit per
    basin, not a search of its own.
    """
    links: dict[int, list[tuple[int, float]]] = {}
    for a, b, width in zip(*(column.tolist() for column in edges), strict=True):
        links.setdefault(a, []).append((b, width))
        links.setdefault(b, []).append((a, width))
    # The least width that counts for each basin.
    least = {b: width - tolerance_m for b, width in _widest_ways(links, zone_of_hot).items()}
    wide = _zones_over_wide_ways(links, zone_of_hot, least)
    stepped = _zones_over_steps(links, zone_of_hot, least)
    undecided: dict[int, int] = {}
    for basin in least:
        found = wide[basin] & stepped[basin] & ~(1 << int(basin_zone[basin]))
        if found:
            undecided[basin] = found
    return undecided


def _zones_over_wide_ways(
    links: dict[int, list[tuple[int, float]]],
    zone_of_hot: dict[int, int],
    least: dict[int, float],
) -> dict[int, int]:
    """The zones (bits) that a way at least ``least[basin]`` wide joins to each basin: the edges
    join the basins from the widest edge to the narrowest, and each basin is read at its width."""
    number = {basin: i for i, basin in enumerate(least)}
    union = _UnionFind(len(number))
    zones = [0] * len(number)
    passes = sorted(
        (
            (width, number[basin], other)
            for basin in least
            for other, width in links[basin]
            if other in zone_of_hot or basin < other
        ),
        reverse=True,
    )
    result: dict[int, int] = {}
    done = 0
    for basin in sorted(least, key=least.__getitem__, reverse=True):
        while done < len(passes) and passes[done][0] >= least[basin]:
            _, i, other = passes[done]
            done += 1
            root = union.find(i)
            if other in zone_of_hot:
                zones[root] |= 1 << zone_of_hot[other]
            elif (joined := union.find(number[other])) != root:
                union.parent[joined] = root
                zones[root] |= zones[joined]
        result[basin] = zones[union.find(number[basin])]
    return result


def _zones_over_steps(
    links: dict[int, list[tuple[int, float]]],
    zone_of_hot: dict[int, int],
    least: dict[int, float],
) -> dict[int, int]:
    """The zones (bits) that steps reach from each basin, where a step from a basin takes a pass
    at least ``least[basin]`` wide. Basins that reach each other share their zones; the groups
    are done in an order in which every group comes after those that it leads to."""
    # heavy: keep them off the import path of the CLI
    from scipy.sparse import coo_array
    from scipy.sparse.csgraph import connected_components

    number = {basin: i for i, basin in enumerate(least)}
    direct = [0] * len(number)
    row: list[int] = []
    column: list[int] = []
    for basin, i in number.items():
        for other, width in links[basin]:
            if width < least[basin]:
                continue
            if other in zone_of_hot:
                direct[i] |= 1 << zone_of_hot[other]
            else:
                row.append(i)
                column.append(number[other])
    steps = coo_array(
        (np.ones(len(row), dtype=bool), (row, column)), shape=(len(number), len(number))
    )
    count, labels = connected_components(steps, directed=True, connection="strong")
    group: list[int] = labels.tolist()
    zones = [0] * int(count)
    for i, bits in enumerate(direct):
        zones[group[i]] |= bits
    ahead = [0] * int(count)  # steps to groups that are not done
    behind: list[list[int]] = [[] for _ in range(int(count))]
    for i, k in zip(row, column, strict=True):
        if group[i] != group[k]:
            ahead[group[i]] += 1
            behind[group[k]].append(group[i])
    ready = [g for g, left in enumerate(ahead) if left == 0]
    while ready:
        g = ready.pop()
        for before in behind[g]:
            zones[before] |= zones[g]
            ahead[before] -= 1
            if ahead[before] == 0:
                ready.append(before)
    return {basin: zones[group[i]] for basin, i in number.items()}


def _zone_numbers(bits: int) -> list[int]:
    """The zones of a set of bits, in ascending order."""
    return [z for z, bit in enumerate(reversed(f"{bits:b}")) if bit == "1"]


def _triple(index: NDArray[np.int64]) -> tuple[int, int, int]:
    return (int(index[0]), int(index[1]), int(index[2]))


def _spread(
    frontier: NDArray[np.integer[Any]],
    open_: NDArray[np.bool_],
    neighbors: _Neighbors,
    *,
    parent: NDArray[np.integer[Any]] | None = None,
    group: NDArray[np.integer[Any]] | None = None,
) -> None:
    """Breadth-first search over 26-neighbors from ``frontier`` through the open voxels.

    Every voxel reached is closed (``open_`` set to False). With ``parent``, it points to the
    voxel it was reached from: one step closer to the start. With ``group``, the search
    does not cross between voxels of different groups. Among voxels of one round, the first
    offset of :data:`_OFFSETS` wins, so the result is deterministic.
    """
    while frontier.size:
        reached: list[NDArray[np.integer[Any]]] = []
        for offset in _OFFSETS:
            other = neighbors(frontier, offset)
            ok = (other >= 0) & open_[other]  # other = -1 reads a voxel that ok masks out
            if group is not None:
                ok &= group[other] == group[frontier]
            target = other[ok]
            open_[target] = False
            if parent is not None:
                parent[target] = frontier[ok]
            reached.append(target)
        frontier = np.concatenate(reached)


def _plateau_labels(
    stuck: NDArray[np.integer[Any]], open_: NDArray[np.bool_], neighbors: _Neighbors
) -> tuple[NDArray[np.int32], int]:
    """Label (1, 2, ...) of the plateau of every voxel of ``stuck`` (the open voxels, sorted)
    and the number of plateaus. A plateau is connected through ``neighbors``, which does not
    join two bodies: labeling the voxels on the grid would, where bodies touch at an edge or
    a corner."""
    # heavy: keep them off the import path of the CLI
    from scipy.sparse import coo_array
    from scipy.sparse.csgraph import connected_components

    first: list[NDArray[np.integer[Any]]] = []
    second: list[NDArray[np.integer[Any]]] = []
    for offset in _HALF_OFFSETS:
        other = neighbors(stuck, offset)
        ok = (other >= 0) & open_[other]  # other = -1 reads a voxel that ok masks out
        first.append(np.flatnonzero(ok))
        second.append(np.searchsorted(stuck, other[ok]))
    row, column = np.concatenate(first), np.concatenate(second)
    links = coo_array(
        (np.ones(row.size, dtype=bool), (row, column)), shape=(stuck.size, stuck.size)
    )
    count, labels = connected_components(links, directed=False)
    return np.asarray(labels, dtype=np.int32) + 1, int(count)


def difference_rounding_m(field: DistanceField, larger_m: float) -> float:
    """Bound on the rounding error of the difference of two distances of ``field``, of which
    ``larger_m`` is the larger one."""
    return 2.0 * field.rounding_rtol(larger_m) * larger_m


def _zone_centroids(
    index: NDArray[np.int64], zone: NDArray[np.integer[Any]], zone_count: int
) -> NDArray[np.float64]:
    """Mean voxel index of every zone, shape ``(zone_count, 3)``; every zone must hold at least
    one voxel."""
    count = np.bincount(zone, minlength=zone_count)
    sums = np.stack(
        [np.bincount(zone, weights=index[:, axis], minlength=zone_count) for axis in range(3)],
        axis=1,
    )
    centroid: NDArray[np.float64] = sums / count[:, None]
    return centroid


def _diameters_across_ridge_m(
    field: DistanceField, index: NDArray[np.int64]
) -> NDArray[np.float64]:
    """Diameter across the ridge at the voxels ``index`` (shape ``(k, 3)``; module docstring,
    "Warnings"): ``d + d_1 + h`` on a field measured to the surface, ``d + d_1`` on one
    measured to the nearest outside voxel center.

    ``d_1`` is the value of the neighbor across the ridge: on the grid axis on which the
    field falls fastest from the voxel (the drop to the lower of the two face neighbors per
    voxel edge; the first axis on a tie), the higher of the two face neighbors. A neighbor
    beyond the grid or outside the solid counts as 0. ``h`` is the voxel edge along that axis.
    """
    grid = field.grid
    shape = np.asarray(grid.shape)
    mask = np.asarray(grid.mask, dtype=bool)
    peak = field.values_m[index[:, 0], index[:, 1], index[:, 2]]
    steepest = np.full(len(index), -np.inf)
    across = np.zeros(len(index))
    to_surface = field.reference is DistanceReference.SURFACE
    for axis in range(3):
        pair: list[NDArray[np.float64]] = []
        for step in (-1, 1):
            neighbor = index.copy()
            neighbor[:, axis] += step
            valid = (neighbor[:, axis] >= 0) & (neighbor[:, axis] < shape[axis])
            i, j, k = np.clip(neighbor, 0, shape - 1).T
            pair.append(np.where(valid & mask[i, j, k], field.values_m[i, j, k], 0.0))
        slope = (peak - np.minimum(pair[0], pair[1])) / grid.spacing_m[axis]
        steeper = slope > steepest
        steepest = np.where(steeper, slope, steepest)
        step_m = grid.spacing_m[axis] if to_surface else 0.0
        across = np.where(steeper, np.maximum(pair[0], pair[1]) + step_m, across)
    result: NDArray[np.float64] = peak + across
    return result


def _too_few_voxels_texts(count: float) -> tuple[str, str]:
    """A voxel count below :data:`MIN_VOXELS_ACROSS_WALL` and that minimum, for a message."""
    return outside_limit_texts(count, MIN_VOXELS_ACROSS_WALL, side="below", value_spec=".2f")


def _undecided_warning(zone: int, share: float, others: list[int]) -> RuleWarning:
    """The warning that ``share`` of ``zone`` could as well belong to ``others`` (0-based)."""
    names = ", ".join(str(other + 1) for other in others[:_NAMED_ZONES])
    if len(others) > _NAMED_ZONES:
        names += f" and {len(others) - _NAMED_ZONES} more"
    word = "zone" if len(others) == 1 else "zones"
    share_text, limit_text = outside_limit_texts(
        share * 100.0, UNDECIDED_VOLUME_FRACTION * 100.0, side="above", value_spec=".0f"
    )
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
        value=share,
        valid_range=ValidityRange(min=0.0, max=UNDECIDED_VOLUME_FRACTION, unit="1"),
        message=(
            f"{share_text} % of the volume of zone {zone} (at most {limit_text} % allowed) could "
            f"as well belong to {word} {names}: this metal has no hot spot of its own, and the "
            "grid cannot tell which zone it is joined to best; equal parts of the casting can get "
            "different zones, so the volume and the modulus of these zones are unreliable, and a "
            "finer grid may not change that"
        ),
    )


def _prominence_texts_mm(
    prominence_m: float, unresolved_above_m: float, min_prominence_m: float
) -> tuple[str, str, str]:
    """The largest unresolved prominence, the value it is above and the hot spot threshold, in
    millimeters, for a message: two decimals, or more where these would write the prominence
    or the threshold as the value they are above."""
    above_mm = unresolved_above_m * 1e3
    # The conversion can round a prominence just above the limit onto it.
    prominence_mm = max(prominence_m * 1e3, math.nextafter(above_mm, math.inf))
    prominence_text, above_text = outside_limit_texts(
        prominence_mm, above_mm, side="above", value_spec=".2f", limit_spec=".2f"
    )
    threshold_text, _ = outside_limit_texts(
        min_prominence_m * 1e3, above_mm, side="above", value_spec=".2f", limit_spec=".2f"
    )
    return prominence_text, above_text, threshold_text


def _thin_wall_warnings(
    field: DistanceField, inside_values_m: NDArray[np.float64]
) -> list[RuleWarning]:
    """Warning that the thinnest wall of the casting has too few voxels across (module
    docstring, "Warnings"), or none.

    The wall is the thinnest-wall estimate of :mod:`mrfoundry.mesh.resolution`, and the count
    and its tolerance are those of :func:`~mrfoundry.mesh.resolution.wall_resolution_check`,
    so the grid generator and this analysis warn for the same walls, except next to an acute
    edge (module docstring). The estimate is defined on the distance to the nearest outside
    voxel center: a field of that kind is used as it is, and for a field measured to the
    surface the estimate computes its own.

    Args:
        field: The distance field.
        inside_values_m: The values of ``field`` inside the solid (already checked to be
            finite and non-negative).
    """
    grid = field.grid
    distance_m = None if field.reference is DistanceReference.SURFACE else field.values_m
    # The field is 0 outside the solid, but find_hot_spots reads no value outside it: a field
    # with other values there (more non-zero values than inside) is masked first.
    if distance_m is not None and (
        np.count_nonzero(distance_m) != np.count_nonzero(inside_values_m)
    ):
        distance_m = np.where(grid.mask, distance_m, 0.0)
    estimate = estimate_thinnest_wall(grid, distance_m=distance_m)
    if estimate is None:
        return []
    check = wall_resolution_check(estimate.thickness_m, grid.spacing_m, "estimated")
    if not check.warnings:
        return []
    count = check.value
    count_text, min_text = _too_few_voxels_texts(count)
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=VOXELS_ACROSS_WALL_QUANTITY,
            value=count,
            valid_range=voxels_across_wall_range(MIN_VOXELS_ACROSS_WALL),
            message=(
                f"only about {count_text} voxels across the thinnest wall of the casting "
                f"(estimated {estimate.thickness_m:.6g} m, voxel {grid.max_spacing_m:.6g} m; "
                f"at least {min_text} are needed): the distance field in "
                "that wall is unreliable, so the hot spots, feeding zones and necks in it "
                "and next to it depend on the grid; give a finer voxel spacing"
            ),
        )
    ]


def find_hot_spots(
    field: DistanceField, *, min_prominence_m: float | None = None, parallel: int = 1
) -> HotSpotAnalysis:
    """Find the hot spots, feeding zones and necks of a distance field (module docstring).

    Args:
        field: Distance field of the casting from :func:`.edt_field.distance_field_m`.
        min_prominence_m: Prominence a maximum needs to be a hot spot, in meters; by
            default :data:`DEFAULT_MIN_PROMINENCE_DIAGONALS` voxel diagonals. Any real
            number is used as the ``float`` it converts to.
        parallel: Number of threads that measure distances for the borders of the zones (step
            4). It does not change the result.

    Returns:
        The hot spots with their zones, the zone label array and the necks.

    Raises:
        TypeError: If ``field`` is not a :class:`~.edt_field.DistanceField`, or
            ``min_prominence_m`` is not a real number (a ``bool`` is not one).
        ValueError: If ``min_prominence_m`` is negative or not finite, the grid has no
            voxel inside the solid, a field value inside the solid is negative, not
            finite or larger than the diagonal of the grid, or the volume of a zone is not
            finite (issue #1600).
    """
    if not isinstance(field, DistanceField):
        raise TypeError(f"find_hot_spots takes a DistanceField, got {type(field).__name__}")
    grid = field.grid
    if min_prominence_m is None:
        diagonal = math.sqrt(sum(step * step for step in grid.spacing_m))
        threshold_m = DEFAULT_MIN_PROMINENCE_DIAGONALS * diagonal
    else:
        # Issue #1662: a bool is not a threshold; 10**400 is refused below, not an
        # OverflowError.
        threshold_m = real_number_as_float(min_prominence_m, "min_prominence_m")
    if not (math.isfinite(threshold_m) and threshold_m >= 0.0):
        raise ValueError(f"min_prominence_m must be finite and >= 0, got {min_prominence_m}")
    min_prominence_m = threshold_m
    if grid.inside_count == 0:
        raise ValueError("the grid has no voxel inside the solid")

    # Compact indexing: inside voxels in C order of the grid, with a padded lookup table so
    # that neighbors of border voxels are outside. Voxel indices are int32 whenever the
    # padded grid allows it (MAX_CELLS does): 4 bytes per cell and per inside voxel.
    padded_shape = (grid.shape[0] + 2, grid.shape[1] + 2, grid.shape[2] + 2)
    cells = math.prod(padded_shape)
    index_dtype = np.int32 if cells < np.iinfo(np.int32).max else np.int64
    inside: NDArray[np.integer[Any]] = np.flatnonzero(
        np.pad(np.asarray(grid.mask, dtype=bool), 1)
    ).astype(index_dtype)
    n = inside.size
    lookup: NDArray[np.integer[Any]] = np.full(cells, -1, dtype=index_dtype)
    lookup[inside] = np.arange(n, dtype=index_dtype)
    strides = (padded_shape[1] * padded_shape[2], padded_shape[2], 1)
    values = np.asarray(field.values_m[grid.mask], dtype=np.float64)
    if not (np.all(np.isfinite(values)) and np.all(values >= 0.0)):
        raise ValueError("the distance field must be finite and >= 0 inside the solid")
    # No inside voxel center is farther than the grid diagonal from an outside voxel center
    # (the grid is padded with outside voxels), so a larger value is not a distance field of
    # this grid; the thinnest-wall estimate would size its windows from it.
    grid_diagonal_m = math.sqrt(
        sum((size * step) ** 2 for size, step in zip(grid.shape, grid.spacing_m, strict=True))
    )
    if float(values.max()) > grid_diagonal_m:
        largest_text, diagonal_text = outside_limit_texts(
            float(values.max()), grid_diagonal_m, side="above"
        )
        raise ValueError(
            f"the distance field exceeds the grid diagonal ({largest_text} m > "
            f"{diagonal_text} m), so it is not a distance field of this grid"
        )
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    # Before the steps below, so its working memory does not add to theirs.
    wall_warnings = _thin_wall_warnings(field, values)

    # Bodies: None when no two neighboring voxels lie in different bodies, and then nothing
    # below looks at them.
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    body_grid = _body_grid(field)
    body: NDArray[np.int32] | None = None if body_grid is None else body_grid[grid.mask]

    def neighbors(
        ids: NDArray[np.integer[Any]] | None, offset: tuple[int, int, int]
    ) -> NDArray[np.integer[Any]]:
        """Compact index of the neighbor at ``offset`` of the voxels ``ids`` (all if None),
        -1 outside the body of the voxel."""
        delta = offset[0] * strides[0] + offset[1] * strides[1] + offset[2] * strides[2]
        cell = inside if ids is None else inside[ids]
        found: NDArray[np.integer[Any]] = lookup[cell + delta]
        if body is not None:
            found[body[found] != (body if ids is None else body[ids])] = -1
        return found

    # 1. Steepest ascent pointers, computed blockwise on the grid.
    code = _steepest_ascent_codes(field, body_grid)[grid.mask]
    del body_grid
    step: NDArray[np.integer[Any]] = np.zeros(_FLAT + 1, dtype=index_dtype)
    step[: len(_OFFSETS)] = [
        o[0] * strides[0] + o[1] * strides[1] + o[2] * strides[2] for o in _OFFSETS
    ]
    pointer: NDArray[np.integer[Any]] = lookup[inside + step[code]]
    pointer[code == _FLAT] = -1
    code.flags.writeable = False
    flat = pointer < 0

    # Plateaus that drain: every plateau voxel points one step closer (breadth-first) to the
    # nearest exit, an equal-valued voxel outside the plateau (it has a higher neighbor).
    # Neighboring flat voxels have equal values, so the search stays on one plateau.
    open_ = flat.copy()
    flat_ids = np.flatnonzero(flat).astype(index_dtype)
    seeds: list[NDArray[np.integer[Any]]] = []
    for offset in _OFFSETS:
        ids = flat_ids[open_[flat_ids]]
        other = neighbors(ids, offset)
        exit_ = (other >= 0) & ~flat[other] & (values[other] == values[ids])
        target = ids[exit_]
        pointer[target] = other[exit_]
        open_[target] = False
        seeds.append(target)
    del flat_ids
    _spread(np.concatenate(seeds), open_, neighbors, parent=pointer)

    # Plateaus that do not drain are the regional maxima: all their voxels point to the
    # lowest voxel index of the plateau, its root.
    stuck: NDArray[np.integer[Any]] = np.flatnonzero(open_).astype(index_dtype)
    del flat
    if body is None:
        coords = np.unravel_index(inside[stuck], padded_shape)
        low = [int(c.min()) for c in coords]
        local = tuple(c - lo for c, lo in zip(coords, low, strict=True))
        box = np.zeros([int(c.max()) + 1 for c in local], dtype=bool)
        box[local] = True
        labels, plateau_count = ndimage.label(box, structure=_STRUCTURE_26, output=np.int32)
        plateau = labels[local]
        del box, labels, coords, local
    else:
        plateau, plateau_count = _plateau_labels(stuck, open_, neighbors)
    del open_
    root_of = np.full(plateau_count + 1, n, dtype=index_dtype)
    np.minimum.at(root_of, plateau, stuck)
    pointer[stuck] = root_of[plateau]
    roots = np.sort(root_of[1:]).astype(np.int64)
    del stuck, plateau, root_of

    # The borders are drawn again only where the exact distance can be asked for (step 4).
    cell_distance = _cell_distance(field, parallel)
    ascent = None if cell_distance is None else pointer.copy()

    # Pointer doubling, in two buffers (fresh allocations of this size are slow).
    following = np.empty_like(pointer)
    while True:
        np.take(pointer, pointer, out=following)
        if np.array_equal(following, pointer):
            break
        pointer, following = following, pointer
    del following
    basin_count = roots.size
    basin_of_root = np.zeros(n, dtype=np.int32)
    basin_of_root[roots] = np.arange(basin_count, dtype=np.int32)
    basin = basin_of_root[pointer]
    del basin_of_root, pointer
    peaks = values[roots]

    # Highest pass between every pair of touching basins, blockwise on the grid.
    basin_grid = np.full(grid.shape, -1, dtype=np.int32)
    basin_grid[grid.mask] = basin
    edge_a, edge_b, edge_v = _basin_passes(basin_grid, field.values_m, basin_count)
    if body is not None:
        # Every basin lies in one body: no pass between voxels of two bodies.
        same_body = body[roots[edge_a]] == body[roots[edge_b]]
        edge_a, edge_b, edge_v = edge_a[same_body], edge_b[same_body], edge_v[same_body]
    edge_order = np.lexsort((edge_b, edge_a, -edge_v))

    # Rank of the peaks: higher value first, ties by voxel order.
    peak_rank = np.empty(basin_count, dtype=np.int64)
    peak_rank[np.lexsort((roots, -peaks))] = np.arange(basin_count)

    # 2. Prominence by merging basins in the order of decreasing pass (elder rule).
    union = _UnionFind(basin_count)
    top = list(range(basin_count))
    prominence: list[float | None] = [None] * basin_count
    saddle = np.full(basin_count, -np.inf)
    for e in edge_order.tolist():
        ra = union.find(int(edge_a[e]))
        rb = union.find(int(edge_b[e]))
        if ra == rb:
            continue
        ta, tb = top[ra], top[rb]
        elder, younger = (ta, tb) if peak_rank[ta] < peak_rank[tb] else (tb, ta)
        prominence[younger] = float(peaks[younger] - edge_v[e])
        saddle[younger] = edge_v[e]
        union.parent[rb] = ra
        top[ra] = elder

    # 3. Hot spots, and the maxima below the threshold that may still be real.
    def exceeds(b: int, limit_m: float) -> bool:
        """Whether basin ``b`` has a prominence above the limit, by more than the rounding of
        the field: one that equals the limit does not exceed it on any grid. A threshold
        of 0 asks for every maximum."""
        p = prominence[b]
        if p is None or min_prominence_m == 0.0:
            return True
        return p > limit_m and p - difference_rounding_m(field, float(peaks[b])) > limit_m

    hot = [exceeds(b, min_prominence_m) for b in range(basin_count)]
    unresolved_above = UNRESOLVED_PROMINENCE_FRACTION * min_prominence_m
    absorbed = [
        (b, p)
        for b, p in enumerate(prominence)
        if p is not None and not hot[b] and exceeds(b, unresolved_above)
    ]

    # 4. Feeding zones: flood the basins from the hot spots (watershed from markers).
    union = _UnionFind(basin_count)
    marker = [b if hot[b] else -1 for b in range(basin_count)]
    for e in edge_order.tolist():
        ra = union.find(int(edge_a[e]))
        rb = union.find(int(edge_b[e]))
        if ra == rb or (marker[ra] >= 0 and marker[rb] >= 0):
            continue
        union.parent[rb] = ra
        if marker[ra] < 0:
            marker[ra] = marker[rb]
    zone_marker = np.array([marker[union.find(b)] for b in range(basin_count)], dtype=np.int64)

    hot_basins = np.array([b for b in range(basin_count) if hot[b]], dtype=np.int64)
    hot_basins = hot_basins[np.argsort(peak_rank[hot_basins], kind="stable")]
    zone_of_basin_marker = np.full(basin_count, -1, dtype=np.int64)
    zone_of_basin_marker[hot_basins] = np.arange(hot_basins.size)
    basin_zone = zone_of_basin_marker[zone_marker]
    zone = basin_zone.astype(np.int32)[basin]  # 0-based zone per inside voxel
    zone_count = hot_basins.size

    # Metal that reaches several zones equally well (module docstring, "Warnings").
    undecided = _undecided_zones(
        (edge_a, edge_b, edge_v),
        {int(b): z for z, b in enumerate(hot_basins)},
        basin_zone,
        UNDECIDED_PASS_DIAGONALS * float(np.linalg.norm(grid.spacing_m)),
    )
    is_undecided = np.zeros(basin_count, dtype=bool)
    is_undecided[list(undecided)] = True
    loose = np.flatnonzero(is_undecided[basin])
    loose_basin = basin[loose]
    del basin

    # 5. Necks between zones.
    a_zone = basin_zone[edge_a]
    b_zone = basin_zone[edge_b]
    between = a_zone != b_zone
    neck_a, neck_b, neck_v = _pair_maxima(
        a_zone[between], b_zone[between], edge_v[between], zone_count
    )

    # The voxels of the necks, while the zones still meet at them.
    zones = np.zeros(grid.shape, dtype=np.int32)
    zones[grid.mask] = zone + 1
    neck_voxels = _neck_voxels(
        zones,
        field.values_m,
        {
            (int(a) + 1, int(b) + 1): float(v)
            for a, b, v in zip(neck_a.tolist(), neck_b.tolist(), neck_v.tolist(), strict=True)
        },
    )
    del zones

    if ascent is not None and cell_distance is not None and zone_count > 1:
        # Each body alone, as if the others were mold.
        part = body
        if part is None:
            part = ndimage.label(grid.mask, structure=_STRUCTURE_26, output=np.int32)[0][grid.mask]
        hot_roots = roots[hot_basins]
        if part.min() == part.max():
            zone = _split_at_narrowest_stretch(
                zone,
                values,
                ascent,
                inside,
                lookup,
                padded_shape,
                spacing,
                hot_roots,
                cell_distance,
                np.asarray(grid.origin_m),
            )
        else:
            lookup_own = np.full_like(lookup, -1)
            for label in np.flatnonzero(np.bincount(part[hot_roots]) > 1).tolist():
                own = np.flatnonzero(part == label).astype(index_dtype)
                lookup_own[inside[own]] = np.arange(own.size, dtype=index_dtype)
                zone[own] = _split_at_narrowest_stretch(
                    zone[own],
                    values[own],
                    np.searchsorted(own, ascent[own]).astype(index_dtype),
                    inside[own],
                    lookup_own,
                    padded_shape,
                    spacing,
                    np.searchsorted(own, hot_roots[part[hot_roots] == label]),
                    cell_distance,
                    np.asarray(grid.origin_m),
                )
                lookup_own[inside[own]] = -1
            del lookup_own
        del part
    del ascent

    # The undecided metal of every zone, wherever the borders drawn again put it.
    undecided_voxels = [0] * zone_count
    undecided_with = [0] * zone_count  # zones as bits
    pairs, voxels = np.unique(
        loose_basin.astype(np.int64) * zone_count + zone[loose], return_counts=True
    )
    for pair, count in zip(pairs.tolist(), voxels.tolist(), strict=True):
        b, z = divmod(pair, zone_count)
        undecided_voxels[z] += count
        undecided_with[z] |= (undecided[b] | 1 << int(basin_zone[b])) & ~(1 << z)
    del loose, loose_basin

    # Cores: voxels of the zone, connected to the peak within the zone, within the
    # threshold of the peak and above the saddle of every unresolved maximum of the zone.
    zone_peak = peaks[hot_basins]
    floor = zone_peak - min_prominence_m
    rounding = np.array([difference_rounding_m(field, float(peak)) for peak in zone_peak])
    floor -= rounding
    cut = np.full(zone_count, -np.inf)
    for b, _ in absorbed:
        z = int(zone[roots[b]])
        cut[z] = max(cut[z], float(saddle[b]))
    candidates = np.flatnonzero(values >= floor.min())
    candidate_zone = zone[candidates]
    candidate_values = values[candidates]
    # The borders drawn again can put an unresolved maximum into a zone whose peak is not above
    # its saddle; the core then holds the peak alone.
    candidates = candidates[
        (candidate_values >= floor[candidate_zone])
        # A voxel that equals the saddle is not above it.
        & (
            (candidate_values > cut[candidate_zone] + rounding[candidate_zone])
            | (candidate_values >= zone_peak[candidate_zone] - rounding[candidate_zone])
        )
    ]
    del candidate_zone, candidate_values
    peak_voxel = roots[hot_basins]
    open_ = np.zeros(n, dtype=bool)
    open_[candidates] = True
    open_[peak_voxel] = False
    _spread(peak_voxel, open_, neighbors, group=zone)
    core_ids = candidates[~open_[candidates]]
    del open_, candidates

    # Position candidates (module docstring, "Core and position"): the core voxels with the
    # peak value, and among them those with the largest sum of the field over their 26
    # neighbors (outside the solid 0).
    summit_ids = core_ids[values[core_ids] == zone_peak[zone[core_ids]]]
    summit_zone = zone[summit_ids]
    around = np.zeros(summit_ids.size, dtype=np.float64)
    for offset in _OFFSETS:
        other = neighbors(summit_ids, offset)
        around += np.where(other >= 0, values[other], 0.0)  # other = -1 is masked out
    del other
    most_around = np.full(zone_count, -np.inf)
    np.maximum.at(most_around, summit_zone, around)
    kept = around == most_around[summit_zone]
    summit_ids = summit_ids[kept]
    summit_zone = summit_zone[kept]
    del around, most_around, kept

    origin = np.asarray(grid.origin_m, dtype=np.float64)

    def index_of(ids: NDArray[np.integer[Any]]) -> NDArray[np.int64]:
        """Grid index (unpadded), shape ``(len(ids), 3)``."""
        padded = np.stack(np.unravel_index(inside[ids], padded_shape), axis=1)
        return np.asarray(padded, dtype=np.int64) - 1

    core_index = index_of(core_ids)
    core_zone = zone[core_ids]
    core_count = np.bincount(core_zone, minlength=zone_count)
    # Centroids from the voxel indices: world coordinates carry the rounding of the origin.
    centroid = origin + (_zone_centroids(core_index, core_zone, zone_count) + 0.5) * spacing

    # Position: the kept candidate nearest to the centroid of the kept candidates.
    summit_index = index_of(summit_ids)
    summit_centroid = _zone_centroids(summit_index, summit_zone, zone_count)
    distance = np.linalg.norm((summit_index - summit_centroid[summit_zone]) * spacing, axis=1)
    nearest = np.full(zone_count, np.inf)
    np.minimum.at(nearest, summit_zone, distance)
    tied = distance <= nearest[summit_zone] + _POSITION_TIE_FRACTION * grid.max_spacing_m
    summit_ids, summit_zone, summit_index = summit_ids[tied], summit_zone[tied], summit_index[tied]
    order = np.lexsort((summit_ids, summit_zone))
    first = order[np.flatnonzero(np.r_[True, summit_zone[order][1:] != summit_zone[order][:-1]])]
    position_index = summit_index[first]
    position = origin + (position_index + 0.5) * spacing
    del summit_ids, summit_zone, summit_index, distance, tied
    peak_index = index_of(peak_voxel)
    absorbed_index = index_of(roots[[b for b, _ in absorbed]])

    # Inscribed diameter of every hot spot for the voxels-across warning: the smallest
    # diameter across the ridge over the top of its core (the voxels at the peak value; module
    # docstring, "Warnings"). On the top of a plateau (the mid-plane of a plate) the axis across the
    # ridge is ambiguous only at its rim, where d_1 is too large.
    top = values[core_ids] == zone_peak[core_zone]
    diameter = np.full(zone_count, np.inf)
    np.minimum.at(diameter, core_zone[top], _diameters_across_ridge_m(field, core_index[top]))

    zone_count_voxels = np.bincount(zone, minlength=zone_count)
    voxel_volume = grid.voxel_volume_m3
    largest_edge = grid.max_spacing_m
    hot_spots: list[HotSpot] = []
    all_warnings: list[RuleWarning] = []
    for z in range(zone_count):
        hot_basin = int(hot_basins[z])
        radius = float(zone_peak[z])
        warnings: list[RuleWarning] = []
        across = float(diameter[z]) / largest_edge
        # A diameter of exactly MIN_VOXELS_ACROSS_WALL voxels is resolved, also when the
        # single-precision field puts it a rounding error below.
        if across * (1.0 + field.rounding_rtol(radius)) < MIN_VOXELS_ACROSS_WALL:
            across_text, min_text = _too_few_voxels_texts(across)
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=HOT_SPOT_VOXELS_ACROSS_QUANTITY,
                    value=across,
                    valid_range=voxels_across_wall_range(MIN_VOXELS_ACROSS_WALL),
                    message=(
                        f"hot spot {z + 1} has an inscribed diameter of only {across_text} "
                        f"voxels (fewer than {min_text}); its position and "
                        "its existence depend on the grid"
                    ),
                )
            )
        mine = [i for i, (b, _) in enumerate(absorbed) if zone[roots[b]] == z]
        if mine:
            worst = max(mine, key=lambda i: (absorbed[i][1], -i))
            worst_prominence = absorbed[worst][1]
            where = _triple(absorbed_index[worst])
            worst_text, above_text, threshold_text = _prominence_texts_mm(
                worst_prominence, unresolved_above, min_prominence_m
            )
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
                    value=worst_prominence,
                    valid_range=ValidityRange(min=0.0, max=unresolved_above, unit="m"),
                    message=(
                        f"the zone of hot spot {z + 1} holds {len(mine)} maxima with a "
                        f"prominence between {above_text} mm and the "
                        f"threshold {threshold_text} mm (the largest, "
                        f"{worst_text} mm, at voxel {where}); they may be "
                        "separate hot spots that the grid does not resolve: repeat with a "
                        "finer grid"
                    ),
                )
            )
        share = undecided_voxels[z] / int(zone_count_voxels[z])
        if share > UNDECIDED_VOLUME_FRACTION:
            warnings.append(_undecided_warning(z + 1, share, _zone_numbers(undecided_with[z])))
        all_warnings.extend(warnings)
        hot_spots.append(
            HotSpot(
                zone=z + 1,
                index=_triple(position_index[z]),
                position_m=(float(position[z, 0]), float(position[z, 1]), float(position[z, 2])),
                inscribed_radius_m=radius,
                peak_index=_triple(peak_index[z]),
                prominence_m=prominence[hot_basin],
                core_voxel_count=int(core_count[z]),
                core_centroid_m=(
                    float(centroid[z, 0]),
                    float(centroid[z, 1]),
                    float(centroid[z, 2]),
                ),
                zone_voxel_count=int(zone_count_voxels[z]),
                zone_volume_m3=checked_total_volume_m3(
                    float(zone_count_voxels[z]), voxel_volume, "zone_volume_m3"
                ),
                unresolved_saddle_m=float(cut[z]) if math.isfinite(cut[z]) else None,
                warnings=tuple(warnings),
            )
        )

    # Zone labels on the grid.
    zones = np.zeros(grid.shape, dtype=np.int32)
    zones[grid.mask] = zone + 1
    del basin_grid
    zones.flags.writeable = False

    def grid_index(flat: int) -> tuple[int, int, int]:
        i, j, k = np.unravel_index(flat, grid.shape)
        return (int(i), int(j), int(k))

    necks = list(zip(neck_a.tolist(), neck_b.tolist(), neck_v.tolist(), strict=True))
    connections = []
    for (a, b, radius), widest in zip(necks, _widest_ways_m(necks, zone_count), strict=True):
        below_m, above_m = _neck_uncertainties_m(field, radius, widest)
        connections.append(
            ZoneConnection(
                zone_a=a + 1,
                zone_b=b + 1,
                neck_radius_m=radius,
                voxel_a=grid_index(neck_voxels[(a + 1, b + 1)][0]),
                voxel_b=grid_index(neck_voxels[(a + 1, b + 1)][1]),
                neck_radius_uncertainty_m=below_m,
                neck_radius_uncertainty_above_m=above_m,
            )
        )
    return HotSpotAnalysis(
        field=field,
        zones=zones,
        hot_spots=tuple(hot_spots),
        connections=tuple(connections),
        min_prominence_m=min_prominence_m,
        regional_maxima=basin_count,
        warnings=(*all_warnings, *wall_warnings),
        ascent=code,
    )


def zone_moduli(
    analysis: HotSpotAnalysis,
    surface: SurfaceMesh | ArrayLike,
    *,
    reference_volume_m3: float | None = None,
    attribution: SurfaceAttribution | None = None,
    volumes: VolumeAttribution | None = None,
) -> tuple[RegionModulus, ...]:
    """Modulus ``V/A`` of every feeding zone (ADR 0005, option 1).

    The casting surface is attributed to the zones once and shared between them; the necks
    between zones are not cooling surface. The zone labels are checked once and the voxels
    and necks of all zones are counted in one pass over the grid, so the time does not grow
    with the number of zones times the grid cells; every result equals that of
    :func:`~mrfoundry.analysis.modulus.region_modulus` of the zone.

    A zone has no reference volume of its own, but the zones together fill the casting: when
    the volume of all zones together deviates from ``reference_volume_m3`` by more
    than :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL`, every zone
    modulus carries the warning
    :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_QUANTITY` (rule 11), the same
    check, with the same value, as that of
    :func:`~mrfoundry.analysis.modulus.casting_modulus` on the same grid. Where the volume is
    counted in voxels, its error is not spread evenly over the zones, so the error of one zone
    modulus can be larger or smaller than the deviation of the whole.

    Args:
        analysis: Result of :func:`find_hot_spots`.
        surface: The closed surface mesh of the casting, or its triangles, as for
            :func:`~mrfoundry.analysis.modulus.region_modulus`.
        reference_volume_m3: The volume enclosed by the surface mesh, for the volume check
            (where bodies overlap, that of
            :func:`~mrfoundry.analysis.modulus.region_reference_volume_m3`); ``None`` skips
            it. The ``reference_volume_m3`` of every returned modulus stays
            ``None``: it would compare one zone with the whole casting.
        attribution: The surface attributed to :attr:`HotSpotAnalysis.zones`, when the caller
            has it; ``None`` finds it here.
        volumes: A precomputed :func:`~mrfoundry.analysis.modulus.attribute_volume` of the grid,
            the zone labels and the surface.

    Returns:
        One modulus per zone, in the order of the zone labels.

    Raises:
        ValueError: ``reference_volume_m3`` is not positive and finite, invalid
            triangles, or the voxel volume of a zone, or of all zones together, is not
            finite (issue #1600).
    """
    grid = analysis.field.grid
    if volumes is None:
        volumes = attribute_volume(grid, analysis.zones, surface)
    deviation_warning: RuleWarning | None = None
    if reference_volume_m3 is not None:
        deviation_warning = volume_deviation_warning(
            volumes.attributed_volume_m3,
            reference_volume_m3,
            subject=(
                "the zone moduli are unreliable: the voxel volume of all feeding zones together"
            ),
            consequence=(
                "every zone modulus V/A, and every value derived from it, carries the "
                "voxel-volume error of its zone (or the mesh is not the one the distance "
                "field was computed from)"
            ),
        )
    moduli = _region_moduli(
        grid,
        analysis.zones,
        [spot.zone for spot in analysis.hot_spots],
        surface,
        attribution,
        volumes,
    )
    if deviation_warning is None:
        return moduli
    return tuple(
        replace(modulus, warnings=(*modulus.warnings, deviation_warning)) for modulus in moduli
    )
