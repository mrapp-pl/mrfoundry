# Hot spots and feeding zones

This page explains the hot spot and feeding zone analysis: what it computes from the distance
field of a casting, how to read its table, and what each warning means. It describes what the
code on `main` does. In the desktop app you start it with **Analysis > Find hot spots** (see
[In the desktop app](#in-the-desktop-app)); the [`mrf hot-spots`](../cli.md#mrf-hot-spots)
command prints the same zones, moduli and necks. **The app does not store the result yet** (see
[Not yet](#not-yet)).

Terms follow the [glossary](../GLOSSARY.md).

## What the step computes

The step starts from the distance field of the casting, the result of **Analyze** (the distance
from every voxel inside the casting to the nearest surface, on a voxel grid; see
[desktop-app.md](../desktop-app.md#the-panels)). It then:

1. **Finds the hot spots.** A hot spot is a prominent local maximum of the distance field: a
   place farther from the casting surface than everything around it, so the last place to
   solidify in the geometric approximation. A casting with several thick sections far apart has
   several.
2. **Splits the casting into feeding zones.** A feeding zone is the part of the casting that
   drains toward one hot spot along the steepest rise of the distance field. Every voxel inside
   the casting belongs to exactly one zone, there is one zone per hot spot, and every zone is
   connected. Zones are numbered 1, 2, ... in the order of decreasing inscribed radius.
3. **Measures the necks.** Two zones that touch are joined by a neck. Its radius is the radius
   of the largest sphere that can move from one zone to the other. Separate bodies
   of the model with mold between them have no neck, and no zone or feeding route joins them. A
   gap narrower than about a voxel can be lost on the grid: the bodies then count as joined.
   A [feeding route](#feeding-routes-and-the-heuvers-check) is the way through zones and necks from a
   zone to a riser.
4. **Computes the modulus of every zone.** The modulus is `M = V / A`, the volume of the zone
   over its cooling area (the casting surface that belongs to the zone). The necks to
   neighboring zones are not cooling surface.
5. **Reports the shape factor** `k = r / M` of every zone, where `r` is the inscribed radius
   at the hot spot.

The partition into zones is our own method. No literature was found for it, so it still needs
validation on the project's test castings. Its decision record (ADR 0011) is
still **proposed**.

## "Geometric method": what is not modeled

The hot spots are found from the geometry alone. The analysis does **not** model overheated
corners, cores or chills, and it does not simulate heat flow or solidification. A hot spot
here means *thickest place in the geometric sense*. Whatever you decide from it, keep that
label in mind; the report will have to carry it too (see [Not yet](#not-yet)). The panel of the app
carries it already (see below).

**Junctions of bars can be missed.** A place where several bars meet can freeze last although it is
no thicker than the bars. The analysis may then find no hot spot there, and it gives no warning.
Look for such junctions yourself, or check them with a
[solidification simulation](solidification.md). A junction of walls is thicker than the walls, but a coarse
grid can miss it; a finer voxel spacing finds it more reliably.

A hot spot whose section is only slightly thicker than the bar around it (less than about one voxel edge in
radius) can be missed without a warning; a finer spacing finds it.

**The modulus of a zone includes its thinner parts.** Thin walls and bars pull it down, so a riser
sized from it can freeze before the thick part. The program warns about many such zones, not about
all: see [Warnings](#warnings).

## Use the whole casting, not a half model

Do not analyze a model that is cut at a plane of symmetry. This holds for the modulus of the whole
casting, the hot spots and the feeding zones. The program cannot tell a cut face from a real flat
face, so it takes the cut face for casting surface, and **no warning says so**:

- The cut face counts as cooling area, although the real casting has metal behind it. The modulus of
  the whole casting comes out too small, as does that of a zone whose hot spot lies at the cut. A
  riser sized from such a modulus can freeze too soon.
- The distance to the surface is measured to the cut face too. A hot spot on the plane of symmetry
  moves away from it, and its inscribed radius `r` comes out too small. It can also disappear: its
  metal then counts in a neighboring zone, whose modulus is wrong too, in either direction.
- The volume is that of the half. The feed volume check of a riser at the cut asks for too little
  metal, and the [gating calculation](gating.md) takes too small a casting mass.

Example: a plate of 200 x 120 x 30 mm with a block of 60 x 60 x 50 mm on its middle. The whole
casting has V = 900 cm³, A = 792 cm² and a modulus of 11.4 mm. The half, cut along the length of the
plate, has 450 cm³ and 486 cm², of which 90 cm² are the cut face, so its modulus is 9.3 mm, 18.5 %
too small. On a grid of 2 mm the inscribed radius at the hot spot falls from 29 mm to 17 mm.

If you only have a half, mirror it in CAD and join the two halves into one body before the import;
even a small gap between them makes both cut faces casting surface again. (In a STEP model, a gap no
wider than the error of its facets counts as contact, with a warning.) The same holds for a
quarter or any other sector: build the whole casting from it first.

## How to read the table

For each zone the step gives:

| Quantity | Meaning |
| --- | --- |
| Zone | Label 1, 2, ... in the order of decreasing inscribed radius `r`. Ordering by `r` is not ordering by modulus. |
| Position | The reported place of the hot spot, taken at the peak: among the voxels with the highest value, those with the most of the thick section around them (the largest sum of the field over their neighbors), and of those the one nearest to their middle. Where the highest value covers a flat area that the grid samples evenly (the mid-plane of a plate or the axis of a bar parallel to the grid axes), that is the middle of the area. On a plate, a bar or a junction of plates tilted against the grid (a tilt of 1 or 2 degrees is enough) the position lies on the mid-plane, the axis or the junction line, but not necessarily in its middle: on the test solids up to about 120 mm from it, on a plate of 200 mm x 200 mm x 20 mm. On a plate or a bar the core centroid (the middle of the voxels that cannot be told from the peak on this grid) is the better summary there. The core centroid is not used for the position because at a junction of plates the core follows the mid-planes of the plates and its centroid can lie far from the junction. |
| `r` (inscribed radius) | The distance field at the hot spot: the radius of the largest sphere around that voxel center. For the thickest place it is the value in brackets behind the maximum distance of the analysis, which is searched between the voxel centers and can be up to half a voxel diagonal larger. |
| Prominence | How far the field has to descend from this hot spot before a higher one can be reached. Empty for the highest hot spot of each connected body. |
| Volume | Volume of the metal in the zone, `V` in the modulus. A voxel that the surface cuts counts only with the part of it that is metal (see [How the volume is taken](#how-the-volume-is-taken)). |
| Cooling area | Casting surface attributed to the zone. |
| Contact area | Area of the sections shared with neighboring zones. Not cooling surface. |
| `M` | Modulus `V / A` of the zone. Empty when it is undefined, and a warning says why. |
| `k = r / M` | Shape factor, see below. |

### Size a riser from a zone

[`mrf propose-risers`](../cli.md#mrf-propose-risers) does this for all zones of a project: it chooses
the zones that need a riser and takes their values itself. The rest of this section is about one riser
by hand.

[`mrf size-riser`](../cli.md#mrf-size-riser) sizes a cylindrical riser. It reads no project, so type
the values in by hand: the modulus `M` of the zone as `--zone-modulus-mm` and, for the check of the
feed volume, its volume as `--fed-volume-cm3`. When the riser also feeds other zones, add their
volumes. Read the [warnings](#warnings) of the zone first. When it warns about its thick part, enter
the modulus of the thick part, but the volume of the whole zone. When it warns about walls that the
grid does not resolve, enter the modulus that the warning names, or more, and also the volume of the
whole zone. When it warns that its metal could belong to another zone, do not rely on its values.
The command also needs values of your alloy and foundry practice, such as the margin, and suggests
none.

**Take both values from the casting without its riser.** A riser drawn into the model is metal like
any other. When it drains toward the same hot spot as the section below it, `V` and `M` of that zone
hold the riser too, and no warning says so. Example: cubes of 50 mm and 40 mm joined by a bar of
14 x 14 x 40 mm, on the automatic grid. The zone of the larger cube has V = 129 cm³ and
M = 8.10 mm. With a riser of 50 mm diameter and 75 mm height on that cube, joined to it in CAD, the
zone has V = 276 cm³ and M = 9.96 mm.

The contact with the riser takes cooling surface from the zone, so with the riser on it the zone has a
higher modulus than the one you enter. The command does not correct for this: the real margin is
smaller than the one entered (see `--zone-modulus-mm` under
[`mrf size-riser`](../cli.md#mrf-size-riser)). `mrf propose-risers` corrects for it when the riser stands on the zone with its whole base.

### How the volume is taken

The volume of a zone is the exact volume of the metal in its voxels. A voxel that the surface cuts
counts only with the part of it that is metal. If its center lies outside the metal, that part
belongs to the zone of the nearest voxel whose center lies inside. The volumes of all zones add up
to the volume of the model, except for a separate body too thin for the grid (see below). What is
left is the place of the border between two zones. It follows the voxels, and in a long neck of the
same section all along, such as a bar, the method has no reason to put it in the middle: if the
model lies at an angle to the grid, the border can be far from it. The two zones then share the bar
unevenly, and their moduli can differ by several percent from those of an even split, without a
warning. Compare the volumes of the zones before you compare moduli that are close to each other.

Two cubes of 60 mm and 62 mm joined by a bar of 24 mm x 24 mm x 82.5 mm show what the exact volume
changes, on the automatic grid, with the bar along a grid axis. `V / A` of the geometry, with the bar cut in the middle, is 9.60 mm and 9.91 mm.
The program gives 9.64 mm and 9.86 mm. Before modulus method version 8 it counted every voxel whole
or not at all and gave 10.20 mm and 9.59 mm: up to 6 % off, and the smaller cube had the larger
modulus.

Separate bodies of a model, with mold between them, keep their own metal and their own surface (in a
STEP model without the surface in gaps no wider than the error of its facets, which count as contact:
see [troubleshooting](troubleshooting.md)), also where the gap is so narrow that one voxel holds metal of both. Before modulus method version 9 the
metal in such a voxel went to one zone: two equal 60 mm cubes with a gap of 0.5 mm had zone moduli
of 10.73 mm and 9.27 mm instead of 10 mm each. A gap that the grid loses can still join two bodies
into one zone, or put the border of two zones inside a body. The warning "Separate bodies of the
casting model nearly touch ..." points to it. A separate body so thin that no voxel center lies in
it has no zone of its own. When the model has two or more zones, its metal and its surface are in none
of them.

Bodies that overlap and share a curved surface, each with its own triangles, cool through it once.
Before modulus method version 10 the program lost or doubled a part of that surface: a ball of 30 mm
radius drawn twice, one copy turned by 90°, had a modulus of about 24 mm instead of 10 mm. Before
version 12, copies a few micrometers apart or less could both count, or both be left out; the
modulus of one box drawn twice came out 43 % too small. A sheet that is real, but so thin that it
lies with its gap within 0.001 % of the size of the model (3 micrometers for a casting of 0.3 m),
counts as such a copy. Far from the origin this limit is larger, about 0.05 mm at 10 m.

An STL file stores coordinates less precisely the farther the model lies from the origin: to about
0.001 mm at 10 m. Bodies that touch are therefore taken as touching up to about 0.005 mm apart at
that distance, and a narrower gap is closed, also in a STEP model. Place a model with finer gaps
near the origin. A text STL file with only seven significant digits rounds more, so touching bodies
can still come apart. Before modulus method version 13 this limit followed only the size of the
model. Two cubes of 60 mm side by side some meters from the origin could be refused as not
watertight, or have a modulus of 10 mm instead of 12 mm and an automatic grid with voxels of about
0.2 mm.

The same holds for one body that runs through itself, such as a swept bar whose last arm passes
through its first: the faces inside the metal do not cool. Before modulus method version 11 they
counted, and the modulus was too small. The import warns about such a body, because its volume is
wrong.

Voids that overlap or touch, such as a cavity drawn from two shells, cool the metal around them only.
Two voids that touch on a curved face whose facets do not match are an exception: the narrow slits
between the facets count in part, as they do for two such bodies in an STL model.
Before modulus method version 14 the surface of one void inside the other counted too: a void of 30 mm
radius drawn twice in a cube of 100 mm, one copy turned by 90°, gave a cooling area that was 16 % too
large and a modulus that was too small.

A wall thinner than a voxel can lie between the voxel centers. If it is part of a thicker body, its
metal and its surface go to the zone of the nearest voxel, so the modulus counts the wall. Do not size
a riser from that modulus: the thick part beside the wall freezes later than V/A says. The program
warns when more than 1 % of the cooling surface lies on such walls, and a zone then gets a larger
modulus for its riser (see [Warnings](#warnings)). Before modulus method version 21
the surface of such a wall was missing from the cooling area, and the modulus was too large, in our
test cases up to about eight times. With a volume counted in whole voxels (below) it is still missing.

**Models drawn as several bodies that overlap have an estimated part.** Where the surfaces of two
bodies pass through the same voxel, for example at a riser drawn into the casting, the metal in that
voxel is measured on lines through it. In more than 10 000 random models of plates, bars, ribs and
risers the volume of the whole casting was right within 0.1 %, or a warning said that it is an
estimate. The error was larger than estimated in 4 of 1000 models. The fewer voxels a wall has, the
larger the error can be. When the estimated error of a casting or a zone is larger than 0.1 %, a
warning gives it, and the panel, `mrf analyze`, `mrf hot-spots` and the report say that the volume is
estimated in part; below that they call it exact. Join the bodies into one in the CAD program to get
the exact volume.
Before modulus method version 20 the volume of such a model was a count of whole voxels, in measured
cases up to 13 % off.

Bodies that only touch on a flat face keep the exact volume, from a STEP file as from an STL file. A
round body that lies on a flat face touches it along a line only; from an STL file, this can still
count as an overlap, and its volume can then have an estimated part. So can any contact in a text STL
file with few decimals (four or fewer, in mm).

**Some models are still counted in whole voxels**, for all zones and for the whole casting: those
whose surface is not closed, whose triangles do not all face the same way, or with a void that
overlaps another void or a second body in the same voxel. A single zone can then be several percent
off, in measured cases up to 10 %, and of two similar zones the smaller one can get the larger
modulus. The program warns about it on the casting and on every zone, and the panel, `mrf analyze`,
`mrf hot-spots` and the report say how the volume was taken.

### The shape factor `k` is a number for comparison only

For the ideal solids `k` is exact: 1 for an infinite plate, 2 for an infinite cylinder and 3
for a sphere. A real zone is none of these, so read `k` as a rough hint of how compact the
zone is, and only to compare zones with each other. Do not use it to classify a zone as a
plate, a bar or a block: a finite cylinder has a larger `k` than an infinite one because its
end faces add cooling area, and a cube has `k = 3` like a sphere. The program does not classify by
`k` either. Its one comparison is a warning when a zone in contact with others has a modulus larger
than the radius, so `k` below 1 (see [Warnings](#warnings)).

`k` also carries the errors of the voxel grid. The inscribed radius `r` is the distance to the
surface at a voxel center, so it is never above the true radius and at most half a voxel diagonal
below it, depending on where the grid falls. The modulus carries the error of the border of its
zone, or of its voxel count (above). The errors shrink in proportion to the voxel size. Examples
measured by the code's authors: with 20 voxels across, a sphere of radius 50 mm gave `k = 2.74`
against 3.0 and a plate 20 mm thick gave `k = 1.14` against 1.2; with 19 voxels across, both gave
`k` within 0.1 %. An analysis stored by a version of mrFOUNDRY before analysis version 5 measured
the distance to the nearest voxel center outside the casting instead, so its `r` can also be too
high, by up to one voxel diagonal. The Feeding zones panel and `mrf hot-spots` then list a warning
that the distance field was stored by an older distance analysis; run **Analyze** again and use the
new analysis (the old entry stays in the list). When the project already holds a current analysis,
the warning names it instead: "The analysis in row 1 of the Project panel (2026-12-28 10:00) is
current: show that one instead." Click that row and find the hot spots again; the warning of
`mrf hot-spots` ends with `analysis 1 is current; use --analysis 1`. Until then, a field from before version 5 has two
notes next to the numbers they are about (a field of version 5 has the warning only, except after
turned triangles, see below):

- With the advice to pad the necks: "The deficits come from the old distance field, so the padding of
  the necks can be too small." On a dumbbell of a 40 mm cube, a 14 mm square bar and a 50 mm cube, a
  field of version 4 gives a padding of 11.11 mm, a new one on the same grid 13 mm. The drawing gives
  13 mm. Padding is metal added to a neck, and the deficit is how much thinner the neck is than the
  thickest hot spot it has to feed ([Heuvers check](#feeding-routes-and-the-heuvers-check)).
- With the convergence check: "The check calculates new distance fields with the current version, so
  its numbers cannot be compared with those of the stored field."

The warning names what can be wrong, also the moduli of the zones, from which a riser is sized. For a
body that runs through itself, a field from before version 6 can give zones that do not exist, with
moduli that are far too large.

An analysis of the present version can still be from before a check of the voxel grid was added. The
first warning then says: "Stored before a check of the voxel grid was added, so a warning can be
missing; the missing check does not change the numbers. Run the analysis again." The hot spots,
zones and moduli in the list stay as they are.

For an analysis from before the program turned triangles that face the wrong way at import, of a
model that has such triangles, the warning about the old distance field gives this as a second cause: the overlap of two
bodies was then empty in the voxel grid, so the necks, the radii and the modulus can be much too
small. The convergence check reads the model as it is today, so where bodies overlap or touch it looks at another
shape than such an analysis and can find no difference for other hot spots than those in the list. Next to its result
stands then: "The import now turns triangles that face the wrong way, which it did not do when the
analysis was stored, so the check can be about another shape: do not take its result for the hot
spots, necks and feeding routes of the stored analysis." `mrf hot-spots` prints the same as `result note:`,
and as `route result note:` for the routes. Check a new analysis instead, or the
current one of the project when the warning names it.

A model with separate bodies that touch on a curved face, such as a riser cut to the round of a
cylinder, is still measured the old way, and so is any model whose separate bodies face each other
across less than one voxel diagonal. The surface meshes of such bodies do not fit exactly, and the
narrow slits between them would look like cuts through the metal. With a voxel spacing close to the
width of the slits the grid itself shows them: the neck between the bodies is then too small. Merge
the bodies in CAD to avoid both. Bodies that touch on flat faces or overlap are not affected, unless
their surfaces meet in a notch sharper than about 45 degrees. At such a notch a finer voxel spacing
makes the error smaller but does not bring the distance to the surface back. The analysis warns when
it measured the old way. For bodies with a gap between them, the warning "Separate bodies of the
casting model nearly touch ..." then also says that the distances can be too large. For bodies that
touch or overlap the text is "Bodies of the model that touch or overlap meet in a sharp notch ..."
([troubleshooting.md](troubleshooting.md#analysis-warnings)).

## Settings

There is one setting, the **prominence threshold**: how prominent a maximum must be to count as
a hot spot. The default is one voxel diagonal, a numerical tolerance tied to the grid and not
a physical constant. For the distance to the surface, grid noise reaches at most half of it. The
distance to voxel centers (above) can give more: on 120 solids with random orientation the largest
spurious prominence was 0.45 of the default threshold, and on a plate tilted by 1 and 2 degrees it
was 0.58. A larger threshold gives fewer
hot spots, and a smaller one risks hot spots that are only grid noise. The value used is
recorded in the provenance of the result. In [`mrf hot-spots`](../cli.md#mrf-hot-spots) the
threshold is set with `--min-prominence-mm`, and the value used is printed. The app has no setting
for it and always uses the default.

## Warnings

Every result outside what the grid can resolve produces a warning, never a silent number.
The texts below are the English texts of the app's warning panel. When a warning is about one
zone, the panel puts the zone in front of the text, for example "Zone 1: A feeding zone holds a
local maximum 8.75 mm high ...". A warning about the whole casting has no zone in front.

The panel first lists the warnings of the analysis the zones come from, the same ones as in the
Distance field panel: those of the import of the model, of the voxel grid and of the casting
modulus. They matter for the zones too. For example, a gap narrower than a voxel that the grid
closed can join two sections into one zone, and the hot spot step cannot see that. When the text
says that separate bodies nearly touch, do not rely on a neck or a feeding route between bodies
joined by the grid: it can run through the mold. A riser that is kept apart feeds nothing. Those of
the grid and of the modulus are explained in
[troubleshooting.md](troubleshooting.md#analysis-warnings). After them come the warnings of the hot
spot step, described below. The same text is listed once. [`mrf hot-spots`](../cli.md#mrf-hot-spots)
prints the warnings of the analysis first too. When the distance field was stored by an older
analysis version, a warning about that comes before all others. When a newer version of mrFOUNDRY
stored it, one of the first warnings says so and asks you to update mrFOUNDRY; do not run the analysis again
for it. A stored warning about
the voxel volume is left out when an older modulus method gave it: it is about the stored modulus, and
the hot spot step checks the volumes of its own moduli.

**A hot spot is too small for the grid.** The inscribed diameter of a hot spot is less than 4
voxels. "A hot spot has an inscribed diameter of only N voxels (at least 4 are needed); its
position and its existence depend on the grid. Give a finer voxel spacing."

**The thinnest wall is too thin for the grid.** The thinnest wall of the casting, estimated on
the voxel grid, has fewer than 4 voxels across, also where it holds no hot spot (a fin, or a
plate that drains into a thicker section). The distance field in that wall, and so the zones,
the necks and any hot spot a finer grid would show there, depend on the grid. "Only N voxels
across the thinnest wall (at least 4 are needed); the distance field may be inaccurate. Give a
finer voxel spacing." The Distance field panel can show the same warning from the voxel grid; with
the same count, the Feeding zones panel lists it once. When you gave the thinnest wall yourself, the
count from the grid comes from your value and the one of this step from the estimate, so the two counts can
differ; the Feeding zones panel then lists each one that is below 4. A thin rib only a few voxels
long on a thicker section is not recognized as a wall and gives no warning; check such ribs with a
finer voxel spacing.

**A zone holds a maximum just below the threshold.** A maximum whose prominence is above half
of the threshold, but not above the threshold, is not a hot spot. It may still be a real one
that the grid does not resolve, for example a thick section joined to an equally thick one by
a neck only slightly thinner. "A feeding zone holds a local maximum N mm high that is below
the hot spot threshold; it may be a separate hot spot that the grid does not resolve. Repeat
the analysis with a finer voxel spacing." The zone, and its modulus, may then cover two hot
spots.

How fine? The default threshold is one voxel diagonal, about 1.73 times the spacing of a cubic voxel.
The maximum becomes a hot spot of its own once the diagonal is smaller than its height N, so give a
spacing below about 0.58 times N (N itself can change a little with the grid): in the app as
"Explicit voxel spacing (mm):" of **Analysis > Analyze**, on the command line with
`mrf analyze --spacing-mm`. Example: two cubes of 40 mm joined by a bar of 36 x 36 x 30 mm, with
N = 2 mm. At a spacing of 1.5 mm the warning comes, at 1 mm there are two zones. A lower
threshold does the same on the same grid: `mrf hot-spots --min-prominence-mm 1.9` gives two zones at
1.5 mm. It can also let grid noise through (see [Settings](#settings)).

**A zone holds a thick part and thinner ones.** The modulus of a zone counts everything that drains
into its hot spot, thin walls and bars too, and they pull it down. A plate of 120 x 120 x 8 mm with
a block of 40 x 40 mm in its middle, 40 mm high in total, is one zone with a modulus of about 4.4
mm, although the block alone has about 7.7 mm. When the thick part has a modulus more than 10 %
higher than the zone, the zone warns: "The modulus of a feeding zone includes its thinner parts
(walls, bars or a taper): the thick part alone has a modulus of about N mm. A riser sized from the
modulus of the zone can freeze before the thick part, so use the modulus of the thick part for the
riser. That is usually on the safe side and can make the riser larger than needed, much larger where
walls join the thick part on several sides. The volume to feed stays that of the whole zone. Thinner
parts between zones are divided among them by the voxel grid, so the volume of one zone can be too
small or too large; how they are divided does not change the total volume of the zones they join."
The thick part also loses heat into the thin wall, which this modulus does not count. In most of our
examples it was between 7 % below and 35 % above the value of our own solidification solver, but for
a block around the crossing of three plates it was about 20 to 120 % above it.

**No warning is no proof.** The program does not split off a wall that is more than about half as
thick as the thick part, and it finds no thick part where walls or ribs of similar thickness cross.
It does not warn then, although the modulus can be up to about 30 % too low in our examples: a pad
of 60 x 60 x 18 mm on a plate of 10 mm, or crossing ribs of 12 mm on a plate of 12 mm. For such a
casting, calculate the modulus of the thick part by hand, and do not count the area where the wall
joins it as cooling surface. Near these limits the warning also depends on the voxel size and on how
the part lies in the grid.

**The zones share metal in an arbitrary way.** Metal without a hot spot of its own, such as a wall
that joins several bosses or a bar between two blocks, can go as a whole to one zone. When it is
joined to several zones equally well, the choice is arbitrary, and equal bosses can get very
different zones. Equally well means that the radii of the narrowest places on the way differ by no
more than half a voxel diagonal. A zone with more than 10 % of such volume warns: "N % of the volume
of a feeding zone could as well belong to another zone: the grid cannot tell to which one it is
joined best. Equal parts of the casting can get different zones, so do not rely on the volume and
the modulus of these zones. A finer voxel spacing may not change that."
[`mrf hot-spots`](../cli.md#mrf-hot-spots) also names the other zones, eight at most. Their volume
and modulus depend on the choice too, although only the zone that got the metal warns. For a riser,
calculate the modulus of the thick part by hand. No warning is no proof that the zones are shared
out evenly: equal bosses on a common wall can still get zones that differ by nearly a factor of 2.

**The modulus is larger than the radius of the largest sphere.** Where a zone joins other zones or
bodies it has no cooling surface, so its modulus, and a riser sized from it, can get very large; when
the modulus is above the radius by more than the error of the grid, the zone warns and asks you to
compare it with the zones around it. If another warning gives a modulus for its thick part or its
riser, compare that one.

**Many zones with the same warning.** When more than four zones have one of the last three warnings,
the one about [walls that the grid does not resolve](#warnings), or the one about surface in gaps
between bodies that are no wider than the error of the facets, the list shows it once for all
of them, with the zones in front ("Several zones (1, 2, 3, 4, 5, 6, 7, 8 and 375 more)") and the
largest value in the text. Nothing is lost: every zone still counts its warning in the last column
of the zone table, and the text for that zone appears when you point at the number.
[`mrf hot-spots`](../cli.md#mrf-hot-spots) prints the values at every zone. The convergence check names
the hot spots with undecided metal at h/2 in the same way. These numbers belong to the finer grid,
so they can differ from those in the zone table. The command also prints the share of each of them;
the panel does not.

**The voxel volume does not match the model.** This warning is for models whose volume is counted in
whole voxels ([How the volume is taken](#how-the-volume-is-taken)); the exact volume matches the
model on any grid. If the voxel volume of all zones together differs from the volume enclosed by the
surface by more than 8 %, the moduli and `k` are unreliable.
"The solidification modulus is unreliable: the voxel volume differs from the volume of the
model by N % (at most 8 % allowed), and the modulus carries this error. Give a finer voxel
spacing." If the surface is open or inverted, the volume cannot be checked at all: "The moduli
of the feeding zones cannot be checked: the surface mesh is open or inverted, so it gives no
reference volume for the voxel volume of the zones. Repair the model."
Where separate bodies of the model overlap, the overlap counts once.
If one body lies largely inside another and the volume is counted in whole voxels, a coarse grid can
give the first warning although the voxel volume is right; a finer spacing clears it.
On such a grid the check can also be impossible: "The solidification modulus cannot be checked:
parts of the model overlap, and the voxel grid counts more overlap than the parts have volume, so
the voxel volume has no reference volume." It goes on with "Repair the model or give a finer voxel
spacing."
If only some triangles of a body face the wrong way, no spacing helps: "The solidification modulus
cannot be checked: the triangles of the surface mesh are not consistently oriented, so the volume of
the model is not known and the voxel volume has no reference volume. Repair the model."

**The volume is counted in whole voxels.** "The volume of the solidification modulus is counted in
whole voxels, so the modulus of a feeding zone can be several percent too large or too small." The
warning goes on with the reason and what to do; voids that overlap have to be joined in the CAD
program. An analysis from before modulus method version 20 has this warning for overlapping bodies
too; a new analysis is enough then. For an analysis from before the program turned triangles that face
the wrong way, the reason can be "The triangles of the model were turned after the analysis was
stored."; the new analysis that the first warning asks for is then enough. A finer voxel spacing
makes the error smaller but does not remove it. See [How the volume is
taken](#how-the-volume-is-taken).

**Walls that the grid does not resolve.** "Size a riser from N mm or more, not from the
solidification modulus V/A = M mm: more than 1 % of the cooling surface is on walls that the voxel
grid does not resolve, and a thick part beside them freezes later than V/A says. Beside many such
walls the first value can be less than half of the right one. Give a finer voxel spacing, or none:
the program then chooses it from the thinnest wall." M counts the metal and the surface of these
walls. N is the largest of three values: the modulus without that surface, the modulus of the thick
part of the zone, and a third of the inscribed radius of the hot spot, which is the least that a
compact thick part can have. A zone with this warning has none about its thick part: one riser gets
one piece of advice. The volume to feed stays that of the whole zone. When N is the modulus of the
thick part and walls join that part on several sides, N can also be much larger than needed. N is
still a value from a coarse grid. For the thick parts of our test castings with a few thin walls it
was at most 16 % too small. For a cube and two plates full of thin ribs it was nearly always more
than 10 % too small, often by more than a quarter and at worst by two thirds: do not use it there.
Beside a thin sheet it was up to 28 % too large. A finer voxel spacing gives a better value. If you
enter no spacing, the program looks for the thinnest wall and chooses the spacing itself. The
modulus of the whole casting has the same warning without N, because it is an average of thick and
thin parts.

"Size no riser on this voxel grid, also not from the solidification modulus: N % of the metal has no
voxel ..." So much of the zone lies in walls thinner than a voxel that this grid cannot tell the
modulus of the thick part; a value from it could be several times too large or much too small. Give a
finer voxel spacing, or none.

**The volume is estimated in part.** "The solidification modulus is typically right within N %, not
exact: bodies of the model overlap, and the volume where their surfaces meet is estimated. Join the
bodies into one in the CAD program for the exact volume." N is an estimate and not a proven limit. A
finer voxel spacing often makes it smaller, but not where the faces of the bodies lie almost in one
plane.

**Surface without a zone.** "The solidification modulus may be too large: up to N % of its cooling
surface has no voxel of the casting nearby and is not counted, so the modulus can be up to N % lower.
Give a finer voxel spacing." It comes with a volume counted in whole voxels, for a separate body so
thin that no voxel lies in it (its metal is then in no zone either), and from analyses stored
before modulus method version 21. The program cannot tell to which zone such surface belongs, so N is
calculated for every zone as if all of it belonged to that zone. A zone far from the thin wall can
therefore get the warning too, and a small zone gets a larger N than a big one. The warning appears
above 1 %. If the triangles of the model are not consistently oriented, the message is different:
"The solidification modulus is unreliable: ..." The voxel grid is then empty where bodies overlap,
whatever its spacing, so the modulus can be too large or too small. Repair the orientation in CAD.
Surface with no metal on either side, for example at a part that is turned inside out, is not part
of N. Where it is more than 1 %, a message of its own says so; a finer voxel spacing does not change it.
Two further messages say that the modulus is undefined because a zone touches no casting surface or
contains no voxel.

**A mesh that is not the one of the distance field.** If a voxel inside the casting lies more
than half a voxel edge outside the bounding box of the mesh, the step stops with an error
instead of a result ("the mesh is not the one the distance field was computed from"). Check
the model and its unit.

Where the message says "Give a finer voxel spacing", use the **Analysis > Analyze** dialog (or
`--spacing-mm` in [`mrf analyze`](../cli.md#mrf-analyze)) to set a smaller spacing and run
again.

## Convergence: compare h with h/2

Whether the hot spots depend on the grid is tested by finding them on two grids of the same
casting, with the voxel spacing `h` and with `h / 2`, and comparing the two sets. Matched hot
spots are paired by position, and the comparison warns in these cases (the app puts the hot spot,
its grid and its position in front of the text, for a neck its zones on both grids, and nothing for
the number of hot spots). The result also lists the warnings of the grid and of its hot spots for both grids: those about one zone start
with its hot spot, for example "Hot spot 1 at h, position X; Y; Z mm", and those about the whole
casting with "Grid at h" or "Grid at h/2". The position is always that of the named hot spot. The
comparison warnings are:

- **The number of hot spots changes** when the spacing is halved. "The number of hot spots changes
  when the voxel spacing is halved; the hot spots depend on the grid."
- **A hot spot has no counterpart** on the other grid. "A hot spot found at one voxel spacing has no
  counterpart at the other; the hot spots depend on the grid." In front of it stands, for example,
  "Hot spot 3 at h/2, position X; Y; Z mm".
- **A position moves.** "When the voxel spacing is halved, a hot spot lies N mm from where the finer
  grid places it, more than the two voxel sizes allow; its position depends on the grid." In front
  of it stands, for example, "Hot spot 1 at h, position X; Y; Z mm, matched with hot spot 2 at h/2".
- **Two hot spots are joined on one grid only.** "A neck with a radius of N mm found at one voxel
  spacing does not exist at the other; the necks depend on the grid." A thin neck can be closed on
  the coarser grid, and then its zone cannot be fed through it. There is no warning when only the
  neck between two zones is missing and the metal still joins them as widely through other zones:
  where several zones meet around a point, the position of the grid decides which of them touch. In
  front of it stands, for example, "Neck between zones 1 and 2 at h/2 (zones 1 and 3 at h)": first
  the zones on the grid that has the neck, then the same two on the other grid. The zone table shows
  the zones at `h`.
- **The radius of a neck changes too much.** "When the voxel spacing is halved, the radius of a neck
  changes by N mm, more than the two voxel sizes allow; it depends on the grid." In front of it
  stands, for example, "Neck between zones 1 and 2 at h (zones 1 and 2 at h/2)". When the widest way
  between the two zones leads through other zones, it is "Narrowest neck on the widest way between
  zones 1 and 2 at h (zones 1 and 2 at h/2)" instead.

Each of these texts ends with "Use the finer voxel spacing.", except in the case described below.

With one of the first three warnings the app says "Result: the hot spots depend on the grid."; when
only a neck differs, it says "Result: the necks depend on the grid." All of them mean the same thing:
the result depends on the grid, so **use the finer voxel spacing** and check again.

There is one exception: **a grid of the check joins separate bodies that have a gap between them in
the model.** The finer grid can join two bodies that the coarser one keeps apart. With the finer
spacing the check can then find no difference, but on one zone for two bodies. So the app does not
advise the finer spacing here. Below the result it says "The grid at h/2 joins separate bodies that
have a gap between them in the model, so this result is about the joined shape. Close the gap in CAD
or resolve it with the voxel grid: see the warning about the bodies." (or "The grid at h joins ...",
or "Both grids join ..."), also when the check finds no difference. `mrf hot-spots` prints the same
as `result note:`. If the bodies belong together, merge them in CAD; if the gap is meant, give a
voxel spacing smaller than the gap. When only the grid at h joins the bodies, h/2 can be such a
spacing: the warning about the bodies gives the width of the gap. Then check again.

A comparison
without these warnings means that the set of hot spots and the necks did not change between `h` and
`h / 2` by more than the grids allow; it does not prove that the hot spots are where a casting
engineer would put them, nor that the radius of a thin neck is accurate. The neck table of the app
and `mrf hot-spots` give next to each neck radius how much smaller or larger the true one can be, and
say so when the grid cannot tell a neck from two parts that do not touch. For a neck on a feeding
route neither is more than half a voxel diagonal, and a finer grid lowers this limit.

Both also give every compared neck on the two grids, with its radius at `h` and `h / 2`, the change and
the largest change that the grids explain, whatever the result of the check: the app in a table, and
`mrf hot-spots` in the `neck match:` lines, which add the true radii that each grid allows.

Two grids can agree and both be wrong: a hot spot that neither grid resolves, for example a junction
of walls next to a thicker section, is missing on both. When the comparison finds no difference but
the finer grid (h/2) has a warning, the app therefore says "Result: no difference found, but not
confirmed, because the check has warnings: ...", and `mrf hot-spots` prints `result: no difference
found, but not confirmed` instead of `result: converged`. Read those warnings first; `mrf hot-spots`
puts `at h/2:` in front of those about the finer grid. Warnings only about the coarser grid leave
the result as it is, because the finer grid resolves those places; their number is given with the
result. A warning that the thinnest wall may be estimated too large does not count either when the
finer grid has enough voxels across the thinner section or narrow place that it names, as is common with a riser that
is sunk into a block. Nor does one about a low pin or rib that only the finer grid names, because the
coarser grid cannot contain it. When both grids have enough voxels across the section or place, the
warning is listed for the grid at h only, and it is not in the number given with the result.

A converged result is no proof either. In a test with 55 made-up castings, each at two voxel
spacings, the check called 59 of the 110 results converged, and for 6 of these 59 a grid twice as
fine again still gave another result, mostly more hot spots. So compare the list of hot spots with
the thick sections and junctions of the drawing.

This verdict does not cover the [feeding routes](#feeding-routes-and-the-heuvers-check). When two
ways to a riser are nearly equally wide, the route and its deficit can change with the grid although
the check finds no difference. The app and `mrf hot-spots` can
[compare the routes](#compare-the-routes-at-h-and-h2) as well.

When the distances were not measured to the surface (see [the shape
factor](#the-shape-factor-k-is-a-number-for-comparison-only)), no such limit is known. The change of
the neck radius is then not checked: "The change of the neck radius between the two voxel spacings
was not checked (necks: N): ..." This does not change the result.

## Feeding routes and the Heuvers check

When some zones carry a riser, a further analysis finds for every other zone the route through
the zone graph with the widest narrowest neck, and compares the thickness along the route. The
Heuvers criterion says that the radii of inscribed spheres must grow toward the riser: a
section can only be fed through a section at least as thick as itself. A riser is given as a
zone, not as a position, and it is assumed to feed its whole zone from the hot spot. The
routes are our own choice, with no literature for how to pick the route. The module names the
criterion but takes no number from the literature. TODO(source): add the reference for the
Heuvers criterion once its BibTeX key is in `docs/theory/refs.bib`.

It gives four warnings. The app puts the zone in front of each, "Zone 1", and for an isolated hot
spot also the neck with the largest deficit on its route, "Zone 1, worst neck between zones 1 and
2, position 135; -1.25; -1.25 mm":

- **Unfed zone.** "A feeding zone whose hot spot has an inscribed radius of N mm is in a part
  of the casting without a riser, so it is not fed. Add a riser to it."
  When a separate body with a riser stands beside this part of the casting, there may be a riser
  already that does not touch. The text then reads "This feeding zone is in a part of the casting without a
  riser, so it is not fed. Zone N, which carries a riser, lies behind a gap of N mm at N; N;
  N mm between two separate bodies, which the voxel grid keeps apart. If they form one casting, merge them in CAD and
  repeat the analysis. If the gap is meant, add a riser to this zone." The words about a riser are
  left out when no riser is found this way: the program looks for one among the bodies closer than
  two voxel edges, among the bodies whose zones all carry risers and that stand nearest to this
  part, and, when neither gives any body, among all others. So a riser
  whose zones are all marked as carrying a riser is named at any distance, and a fine grid does not
  hide the gap. Mark all zones of a riser drawn as a separate body: with one left unmarked it looks
  like another casting with its own riser, and a fed zone then names it only when the gap is below
  two voxel edges. When the riser belongs to another casting of the same file, the last
  sentence holds. A body so thin that it has no feeding zone is not named.
- **Route across a gap.** "The route from this feeding zone to the riser leads across a gap between
  two separate bodies that the voxel grid joined. If they form one casting, merge them in CAD and
  repeat the analysis. If the gap is meant, no metal flows across it: give the part behind it its
  own riser or put a chill on it." The app adds where each gap is: "The neck between zones N and N
  lies in the gap between two bodies. The gap is N mm wide, at N; N; N mm.", or "Zone N runs across
  a gap of N mm at N; N; N mm." when the gap is not at a neck. The warning is given when the route
  cannot do without the gap: no way through metal is as wide on the voxel grid. A separate body that
  only stands beside the route does not count. The neck next to such a body can still read too wide,
  and its padding too small, because the grid counts both bodies as one. The warning about separate
  bodies that nearly touch then remains. The warning takes the place of the one about an isolated hot spot
  (below), because padding a neck does not close a gap. The routes and their numbers stay the same.
- **Gap at a riser.** "There is a gap of N mm between two separate bodies here. If they form one
  casting, such as a riser and the part it feeds, merge them in CAD and repeat the analysis. If the
  gap is meant, no metal flows across it." The app puts the zone and the place in front, "Riser zone
  N, position N; N; N mm" or "Zones N and N, position N; N; N mm". It is given for a gap at a riser
  zone that no route and no unfed zone names, for example when every zone carries a riser, when
  another riser feeds the zone behind the gap, or when riser and casting are one zone. The riser may
  then not touch the casting. A body whose zones all carry risers is named at any distance from the
  nearest body with a zone that has none; between other bodies the gap must be below two voxel
  edges. For a gap that the voxel grid keeps open, the zones named are those at
  the gap; the riser can be on another zone of the same part.

  In a STEP model a gap no wider than the error of its facets counts as contact in the modulus. Where
  one of the four warnings names such a gap, the app adds: "Where a gap is at most N mm wide, the
  error of the facets of this model, the modulus takes it for contact: its surface does not count as
  cooling surface, but no metal flows across it." If the gap is real, the modulus is too large. A
  warning of its own gives the other value when that surface is more than 1 % of the whole.
- **Isolated hot spot.** "A feeding zone without its own riser is an isolated hot spot: it can only
  be fed through necks thinner than the hot spot behind them, here by up to N mm of inscribed
  radius, so the inscribed spheres do not grow toward the riser (Heuvers criterion). Give the zone
  its own riser, pad the necks by that much, or put a chill on it." This warning is given for
  every fed zone whose route crosses no gap, because two touching zones are always two hot spots
  whose neck is thinner than the lower one. It is not a pass/fail test; its number is how much
  padding the weakest neck would need. `mrf hot-spots` and the assistant give one warning for all zones
  with the same worst neck: it names the zones and the neck, and its number is the largest one. Only a
  zone next to a riser that does not touch the casting keeps its own. The app lists every zone. When a riser stands at this zone without
  touching the casting, the app adds: "But zone N, which carries a riser, lies behind a gap of N mm at N; N;
  N mm between two separate bodies. If it is meant to feed this casting, do not pad a neck: merge
  them in CAD and repeat the analysis." `mrf hot-spots` says the same. When a zone farther from the riser on the route is thicker
  than a zone nearer to it (a radius inversion), the app adds: "Zone A, farther from the riser, is
  thicker than zone B by X mm, so padding the necks alone is not enough." The thinner zone needs padding too. When the grid
  cannot tell which of the two is thicker, it adds instead: "Zone A, farther from the riser,
  measures X mm thicker than zone B, too little for this voxel grid to tell which is thicker (limit
  Y mm). If it is thicker, padding the necks alone is not enough." It leaves this second sentence
  out when the difference rounds to 0.00 mm. `mrf hot-spots` says the same. The app also adds:
  "Because of the voxel grid the deficit on this route can be larger, by at most N mm." The deficit
  is the number in the first sentence of the warning. The radii are read at voxel centers, so the
  hot spot can be a little thicker, and a very short neck a little thinner, than reported. N lies
  between half a voxel diagonal and a whole one, so a finer grid makes it smaller. It holds for
  the route in the table. When two routes have necks of nearly the same radius, the grid can also
  change which one is chosen, and N does not cover that; the app and `mrf hot-spots --convergence
  --riser-zone` compare the routes with those on a finer grid
  ([below](#compare-the-routes-at-h-and-h2)). This last sentence is left out when the distances
  were not measured to the surface (see [the shape
  factor](#the-shape-factor-k-is-a-number-for-comparison-only)), because no such limit is known
  then.

### Compare the routes at h and h/2

`mrf hot-spots` with both `--convergence` and `--riser-zone` finds the routes on the grid at `h / 2`
as well and compares them zone by zone. The app does the same when the panel holds both a
convergence check and feeding routes ([in the app](#in-the-desktop-app)). The verdict, the
routes, the deficits, the limits and the zones with a warning are the same in both. A warning is
given when

- **a zone is fed on one grid and unfed on the other.** Give the zone a riser of its own. When the
  route leads across a gap between two separate bodies that only one of the grids joins, the warning
  says so: merge the bodies in CAD first if they form one casting.
- **the largest deficit of a zone changes by more than the grid error allows.** This can happen when
  two ways to a riser are nearly equally wide: a small change then turns the route to the other way,
  which can pass a much larger hot spot. The warning names both routes and both deficits. In it,
  `past hot spot N` means that the larger deficit comes from the hot spot of zone N on the way, so a
  riser on zone N can be an alternative. Plan for at least the larger deficit, or check on a finer grid.
  When one of the routes leads across a gap between two separate bodies that the grid joined, the
  warning says that instead: padding does not close a gap, so merge the bodies in CAD if they form
  one casting, or give the zone a riser of its own.

A finer grid does not always settle it. At a joint of plates, where several zones meet, a finer grid
can still change the route. Then plan for at least the larger deficit.

When the route goes through the same zones on both grids, the change may be as large as the errors
of both grids together. When it goes through other zones, the larger deficit must not exceed the
smaller one by more than the grid error of the smaller one allows. The `route limit:` line, or the
column "Limit (mm)" in the app, gives the limit in both cases. Within it, another route is shown, but
it is no warning: where several zones meet around a point, the position of the grid decides which of
them touch.

When a riser zone has no counterpart at `h / 2`, no route is compared, and a warning says so. Any
other zone that exists on one grid only is listed, and the result is then `not fully checked`. When
the distances were not measured to the surface, only the first point is checked, and a warning says
so too. An agreement does not show that there is no second way of nearly the same width.

## In the desktop app

**Start.** Open a model and run **Analyze** first, so that a distance field is shown
([Getting started](getting-started.md) shows both). Then choose **Analysis > Find hot spots**
(Polish: **Analiza > Znajdź gorące węzły**) or press Shift+F5. The menu item is
disabled until an analysis is shown and while another job runs. The status bar shows
"Finding hot spots..." (Polish: "Szukanie gorących węzłów...") and then "Computing the moduli of
the feeding zones..." ("Obliczanie modułów stref zasilania..."). The prominence threshold is the
default one ([Settings](#settings)). The step
and the convergence check below can be stopped while they run
([Canceling a job](../desktop-app.md#canceling-a-job)).

**A question before a large step.** The app asks first when the grid has at least 5 x 10^6 voxels
in the metal, or at least 2 x 10^7 cells in the whole box around the solid. The step needs memory
for every cell of the box, so a thin or turned casting can be a large step with little metal. The
dialog is titled "Find hot spots" and has the buttons Yes and No (No is the default). Its text gives:

- the size that caused the question: "The grid is large: it has N voxels in the metal.", "The grid
  is large: the box around the solid has C cells, N of them in the metal." or "The grid is large:
  it has N voxels in the metal and C cells in the box around the solid.";
- the time: "Finding hot spots took about L to H s on the measurement computer for grids large
  enough for this question." and "The longest time comes from a shape with very many triangles: a
  model with many triangles takes longer." The range is 2.9 to 35.9 s, from the
  click to the result in the panel, without the drawing of the 3D view. The upper end is a plate cut into
  1 290 432 triangles; the same plate with 8 332 triangles took 21 s, and the longest time with at most
  8 332 triangles was 29 s;
- the memory: "The memory estimate is about M GiB, from the cells of the box and the voxels in the
  metal." It is what the window and the child process that runs the step need together: 164 MiB plus
  36 bytes per cell of the box plus 19 bytes per voxel in the metal. No measured run needed more, but
  another run or computer can;
- one more sentence for a size that was not measured on every shape. "Sizes like this were measured
  only on a plain block; shapes with many maxima need more time and memory." comes above 10 022 951
  and up to 30 163 104 voxels in the metal, when the box has at most 30 772 444 cells. "The grid is
  outside the measured sizes, so these figures are an extrapolation." comes for any other grid with
  more than 10 022 951 voxels in the metal, for fewer than 1 004 897, and for more than 80 760 966
  cells in the box;
- at the end, "Each figure comes from one computer only and is a rough guide: a
  slower computer takes longer. Continue?".

All figures are software measurements on fictitious shapes, each on one of two Linux computers
([time and sizes](../measurements/hot-spots.md#box-and-metal-2026-12-25),
[memory](../measurements/hot-spots.md#the-window-and-its-child-process-2026-12-28),
[time of the step](../measurements/hot-spots.md#times-of-the-step-after-2977-and-2982-2026-12-29),
[time of the check](../measurements/hot-spots.md#times-of-the-window-2026-12-28)). Below both limits the
app does not ask.

**The panel.** When the step finishes, the **Feeding zones** panel (Polish: "Strefy zasilania")
opens at the bottom of the window. It shows:

- the note "Geometric method: hot spots are the local maxima of the distance field, found from
  the shape of the casting alone. Overheating at corners is not modeled, and neither are cores
  and chills.";
- the label "Not stored in the project yet: these results are lost when the analysis changes or
  the project is closed." (Polish: "Jeszcze nie zapisywane w projekcie: wyniki znikną po zmianie
  analizy lub zamknięciu projektu.");
- the summary "Feeding zones: \<count>. Minimum prominence of a hot spot: \<threshold> mm. \<volumes>
  Computed in \<seconds> s.", where "The volumes of the zones are exact.", "The volumes of the
  zones are estimated where bodies of the model overlap (see the warnings)." or "The volumes of the
  zones are counted in whole voxels (see the warnings)." says [how they were taken](#how-the-volume-is-taken);
  before any run: "No hot spots yet. Use Analysis > Find hot spots.";
- the check box "Show markers in the 3D view" (on by default);
- the zone table, with the columns Zone, "Hot spot x; y; z (mm)", "r (mm)", "Larger by up to (mm)"
  (how much larger than `r` the true radius can be because of the voxel grid), "Prominence (mm)",
  "V (cm³)", "M (mm)", "Cooling surface (cm²)", "Contact area (cm²)", "k = r/M" and "Warnings"
  (the number of warnings of the zone). The columns are those of
  [How to read the table](#how-to-read-the-table); a value that does not exist is an em dash.
  The Polish headers are Strefa, "Gorący węzeł x; y; z (mm)", "Większy o najwyżej (mm)", "Wysokość
  maksimum (mm)", "Powierzchnia oddawania ciepła (cm²)", "Przekrój styku (cm²)" and Ostrzeżenia. When
  it is not known how much larger the radius can be, that column has em dashes and a line below the
  table says why:
  "Uncertainty of r not known: the distances were not measured to the surface." or "Uncertainty of r not
  known for this analysis: it was stored by another version of mrFOUNDRY, or with another surface or size
  of the model.";
- the necks, "Necks between touching zones (the neck radius is the highest pass between the hot
  spots, in mm):", as a table, or "Necks: no two zones touch.". The columns are "Zone A", "Zone B",
  "Neck radius (mm)", "Smaller by up to (mm)" and "Larger by up to (mm)" (how far the true radius can
  be from the shown one because of the voxel grid) and "Note" (Polish: "Mniejszy o najwyżej (mm)",
  "Większy o najwyżej (mm)" and Uwaga). The note is "The grid cannot tell whether the zones are
  connected here" when the two parts may not touch at all, and "Uncertainty not known: the distances
  were not measured to the surface" when there is an em dash in the two columns before it;
- the warnings, as "Warnings:" and a list, or "No warnings.": those of the analysis first, then
  those of the hot spot step (see [Warnings](#warnings)). A warning that the distance field is of an
  older analysis version comes before them.

Numbers have four significant digits, with two exceptions. The coordinates of the hot spot are
rounded to at most half the voxel spacing of their axis, like the layer position in the Distance
field panel, so a model far from the origin shows more digits (12021 mm, not 12020 mm). The
computing time S in the summary always has two decimals (0.45 s, 123.45 s). The Polish interface
writes the decimal comma in all of them.

**Convergence check and feeding routes.** Under the zone and neck tables the panel has a note
"Feeding routes: select the zones that carry a riser in the zone table (Ctrl+click for more
than one); there is no default." and two buttons. Both are disabled while no zones are shown or
while another job runs. The label "Not stored in the project yet:
these results are lost when the analysis changes or the project is closed." appears with each
result (see [Not yet](#not-yet)). New zones remove both results too.

- **Check convergence (h/2)** (Polish: "Sprawdź zbieżność (h/2)") finds the hot spots again on
  a grid with half the voxel spacing and compares them with the zones shown, as described in
  [Convergence: compare h with h/2](#convergence-compare-h-with-h2). The result is a text
  below the buttons: the two voxel spacings, the numbers of hot spots at `h` and `h/2`, the
  matched pairs, the largest shift of a matched hot spot and, next to it, the largest offset
  from the position region at h/2 and its limit (all in mm), then "Result: every hot spot has a
  counterpart on the other grid and its position converged: the offset is within its limit. ...",
  "Result: no difference found, but not confirmed, because the check has warnings: ...",
  "Result: the hot spots depend on the grid." or "Result: the necks depend on the grid.", and
  the warnings of the comparison. The shift is the distance between the positions found on the
  two grids; whether the position
  converged is decided by the offset (the distance from the position at h to the nearest voxel
  center of the position region at h/2) against its limit (half the sum of the two voxel
  diagonals), not by the shift. Where the geometry does not fix one position, for example on
  the mid-plane of a plate, the shift can exceed the limit while the offset stays within it.
  Below the text, the table "Necks at h and h/2" has one row for each compared neck, also when the
  check finds no difference. Its columns are (Polish headers in parentheses) "Zones at h" (Strefy przy h),
  "Zones at h/2" (Strefy przy h/2), "Neck radius at h (mm)" (Promień przewężenia przy h (mm)), "Neck
  radius at h/2 (mm)" (Promień przewężenia przy h/2 (mm)), "Change (mm)" (Zmiana (mm)), "Limit (mm)"
  (Granica (mm)), Result (Wynik): "agrees", "differs" or "not checked", and Note (Uwaga). A radius is an
  em dash when the two zones do not touch on that grid. The change is that of the widest way between
  the zones; when it leads through other zones, the note gives it: "Widest way between the zones: N
  mm at h, N mm at h/2." The note is "Joined on one grid only." or "No limit is known." when there is
  no limit. The check finds the zones at h again, so for an analysis that another version stored their
  numbers can differ from those of the zone table. A casting with many necks has a long table, which scrolls by itself.
  The status bar shows the stage of the job.
- **Feeding routes** (Polish: "Drogi zasilania") needs at least one row chosen in the zone
  table; several rows can be chosen (Ctrl+click). The chosen zones are the riser zones;
  there is no default riser zone, and the button stays disabled with none chosen. The routes
  and the Heuvers check are those of
  [Feeding routes and the Heuvers check](#feeding-routes-and-the-heuvers-check). The panel shows
  a note ("Feeding routes for the riser zones ... (widest path on the zone graph, Heuvers
  check). A riser is assumed at the hot spot of its zone. The deficit is how much thinner a neck
  is than the thickest hot spot it has to feed: a value, not a pass/fail check."), the number of
  zones without a riser and the labels of the unfed zones ("Zones without a riser: N. Unfed
  zones: L.", where L lists the zone labels separated by commas, or is an em dash when no zone
  is unfed), the route table and the warnings. When every
  zone carries a riser, it says "Every zone carries a riser, so there is no route to check." and
  shows no table.

The route table has one row for each zone without a riser, with these columns (Polish headers in
parentheses): Zone (Strefa), Riser zone (Strefa z nadlewem), Route (Droga), "Narrowest neck
(mm)" (Najwęższe przewężenie (mm)), "Largest deficit (mm)" (Największy niedobór (mm)) and
"Inversion (mm)" (Odwrócenie (mm)). The header tooltips explain them: the riser zone is the one
the route ends at, empty for an unfed zone; the route is the zones from this zone to the riser
zone, written "2 → 1"; the narrowest neck is the radius of the narrowest neck on the route; the
largest deficit is how much thinner the worst neck of the route is than the thickest hot spot it
has to feed, the padding it would need; the inversion is how much thicker a zone farther from
the riser is than a zone nearer to it. It is empty when there is no such difference, or when it
is too small for the grid to tell: at most half a voxel diagonal, or at most the hot spot
threshold (never more than a whole diagonal) when the distances were not measured to the
surface. The grid cannot tell then which zone is thicker. The warnings below the table and those
of `mrf hot-spots` name that difference. An unfed zone shows an em dash in the last five columns.

**Comparing the routes at h and h/2.** When the panel holds both a convergence check and feeding
routes, it also [compares the routes at h and h/2](#compare-the-routes-at-h-and-h2) below them.
There is no button of its own: whichever of the two you run second makes the comparison, in the
background. It shows:

- "Feeding routes at h and h/2 for the riser zones ...", the zones that exist on one grid only ("Zones
  at h without a counterpart at h/2: ...", "Zones at h/2 without a counterpart at h: ...") and the
  result. That is "Result: every zone is fed on both grids or on none, and no largest deficit changes
  by more than its limit.", "Result: the feeding depends on the grid (zones: ...).", "Result: the
  routes were not compared, because ...", "Result: not fully checked. ..." or, with a riser on every
  zone, "Result: every zone carries a riser, so there is no route to compare.";
- a table with one row for each compared zone and the columns (Polish headers in parentheses) Zone
  (Strefa), "Zone at h/2" (Strefa przy h/2), "Route at h" (Droga przy h), "Route at h/2" (Droga przy
  h/2), "Deficit at h (mm)" (Niedobór przy h (mm)), "Deficit at h/2 (mm)" (Niedobór przy h/2 (mm)),
  "Limit (mm)" (Granica (mm)) and Result (Wynik): "agrees", "differs" or "not checked". Both routes
  have the zone numbers at `h`; a zone that exists at `h / 2` only is written "[\<zone> at h/2]"
  with its number there. A route is "unfed" when no riser reaches the zone on that grid;
- the warnings; one about a single zone has that zone in front. When the larger deficit comes from
  another hot spot on the way, the app adds: "The larger deficit comes from hot spot N on the way,
  so a riser there can be an alternative." When the grids show why the route changed, the warning
  names the cause, as `mrf hot-spots` does:
  - "The route changed because two ways to a riser are nearly equally wide.";
  - "The route changed because not every zone of the two routes exists on both grids: ...", with
    each such zone as "\<zone> only at h" or "[\<zone> at h/2]";
  - "The route changed because not all neighboring zones of the two routes touch on both grids:
    ...", with each such pair as "\<a> and \<b> only at \<grid>". Both numbers are those at `h`.

Choosing other rows in the zone table removes the routes and the comparison, because both are for
the riser zones chosen before; click **Feeding routes** again for the new ones. The same happens
when you choose other rows while the routes are being found: that result is not shown. The
convergence check does not depend on the risers and stays. New zones or a new analysis remove all
three. When the zones come from a distance field of an older analysis version, the deficits here
come from the new fields of the check, so they can differ from those in the route table, and the
panel says so.

**A question before a large convergence check.** The check at h/2 builds a grid with about
eight times as many cells (the cube of the refinement factor, 2). The app asks first when the grid
at h has at least 625 000 voxels in the metal or at least 2.5 x 10^6 cells in the box around the
solid: the limits of the step above, divided by 8. The dialog is titled "Check convergence (h/2)"
and has the buttons Yes and No (No is the default). Its text gives:

- the size that caused the question: "At h/2 the solid has about N voxels: M at h times 8, the cube
  of the refinement factor of the check.", "At h/2 the box around the solid has about C cells: D at
  h times 8, the cube of the refinement factor of the check." or "At h/2 the solid has about N voxels
  and the box around it about C cells: 8 times as many as at h, the cube of the refinement factor of
  the check.";
- the time: "The whole check took about L to H s on the measurement computer for shapes with few
  triangles and 1 million voxels or more in the metal at h." and "A model with many triangles can take
  longer, even with fewer voxels." The range is 6.3 to 52.3 s, on four threads and on one, with at
  most 8 332 triangles. The note of `mrf hot-spots --convergence` gives 5.0 to 41.4 s, because the
  command runs the check in its own process. Measured in that way, a plate with 1 290 432 triangles
  took 46.5 s at only 638 611 voxels at h (30.4 s later, on a faster computer), and a thin turned housing with only 126 440 to 302 727
  voxels in the metal at h, but 3.5 x 10^6 to 8.3 x 10^6 cells in its box, took 11 to 27 s;
- the memory: "The memory estimate for the whole check is about G GiB, from the cells of the box and
  the voxels in the metal at h." It is for the window and its child process together: 149 MiB plus
  338 bytes per cell of the box plus 461 bytes per voxel in the metal, both counted at h. The note of
  `mrf hot-spots --convergence` gives less, because the command runs the check in its own process;
- the sentences about sizes that were not measured on every shape, as for the step. The one about
  the plain block comes above 1 009 714 and up to 3 000 000 voxels in the metal at h, when the box
  has at most 3 131 808 cells. Any other grid with more than 1 009 714 voxels in the metal, with fewer than
  126 440, or with more than 9 650 330 cells in the box is outside the measured sizes;
- at the end, "Each figure comes from one computer only and is a rough guide: a
  slower computer takes longer. Continue?".

When the grid at h/2 would have more than 100 million cells, the check cannot run. The app then does
not ask: it says so at once, in a message titled "Convergence check failed".

The time and the memory were measured for the whole check: grids and distance fields at h and h/2,
the hot spots on both, and the comparison
([time and sizes](../measurements/hot-spots.md#box-and-metal-2026-12-25),
[memory](../measurements/hot-spots.md#the-window-and-its-child-process-2026-12-28),
[times of the window](../measurements/hot-spots.md#times-of-the-window-2026-12-28)).

**Markers in the 3D view.** Each hot spot gets a semi-transparent sphere with the radius of the
largest inscribed sphere there, and a label with the zone number. The color only tells the zones
apart. Choosing a row of the table highlights its sphere; with several rows chosen, the sphere of
the row you clicked or moved to last. The check box switches the markers on
and off. The markers do not show the extent of a zone, only its hot spot.

**When the step fails.** A dialog "Hot spots failed" (Polish: "Szukanie gorących węzłów nie powiodło się") shows
"The hot spots could not be found:" and the reason.

## Time and memory

Measured on 2026-12-25 on fictitious shapes, on one Linux computer (Intel Xeon at 2.10 GHz, 4 cores,
16 GB of memory) with no other measurement running. The figures are medians of 3 runs. Memory is the
highest use polled during the step, so it is a lower bound. Full tables, conditions and command
lines: [measurements/hot-spots.md](../measurements/hot-spots.md#box-and-metal-2026-12-25).

- Block, 1.0 x 10^7 voxels in the metal: 5.1 s, 350 MiB added by the step.
- Tilted plate, 5.0 x 10^6 voxels in the metal, 2.2 x 10^7 cells in the box: 8.6 s, 390 MiB. Tilted
  cylinder of the same size: 8.3 s, 420 MiB.
- Thin housing turned out of the axes, 1.6 x 10^6 voxels in the metal, 4.2 x 10^7 cells in the box:
  17 s, 693 MiB.
- Plate with 80 bosses, 5.0 x 10^6 voxels in the metal, 4.7 x 10^7 cells in the box: 24 s with 8 332
  triangles and 82 s with 1 290 432. Since then the step became faster for models with many triangles:
  on a faster computer the two took 19 and 27 s, and 20 and 34 s in a second measurement.
- The memory follows the cells of the box and the voxels in the metal together, not the metal alone.
- These figures are for the step inside one process. The desktop app runs it in a child process and
  needs a little more: 21 s and 36 s for the plate with 80 bosses, on the faster computer
  ([times](../measurements/hot-spots.md#times-of-the-step-after-2977-and-2982-2026-12-29)), and 1.3 to 1.5 GiB, window and
  child together
  ([measurement](../measurements/hot-spots.md#the-window-and-its-child-process-2026-12-28)).
- Windows and real castings were not measured this time.

The decision record (ADR 0011) estimated about 30 bytes per inside voxel plus 8 per grid cell
(up to 70 per voxel), and 3 to 5 s and 0.8 GB at 1.56e7 inside voxels. The first measurement
(2026-12-07, before #377 and #378; [comparison](../measurements/hot-spots.md#comparison-with-adr-0011-and-with-the-review-of-179))
agreed roughly with the memory for a plain block and did not agree for tilted shapes or for the time.

## Not yet

The desktop app shows the zones (see [In the desktop app](#in-the-desktop-app)). Not available
to a user yet:

- **Stored results.** The results of the step, the convergence check, the feeding routes and their
  comparison live in memory only. They disappear when you analyze again, choose another stored
  analysis in the Project panel, open another project or model, or close the project. Nothing is
  written to the `.mrcast` file: the project file (schema 3) has no place for hot spots or zones, so
  storing them needs a schema change.
- **A riser given by its position.** The app offers to pick a riser only by zone.
- **A setting for the prominence threshold** in the app (see [Settings](#settings)).
- **Not in the report.** [report.md](../report.md) has no section for hot spots or zones, so the "Geometric
  method" label has not been added to a report yet.
- **No risers in this panel.** The panel [Riser proposals](risers.md#let-the-program-propose-risers) proposes
  risers for the zones and, with a mold top, their places on the casting, as
  [`mrf propose-risers`](../cli.md#mrf-propose-risers) does. You can also size
  a riser [by hand](#size-a-riser-from-a-zone). Feeding routes (above) take the zones that carry a riser as an input from the caller.
- **No validation against a casting engineer's hot spots** yet: the acceptance of the method
  (the share of hot spots found where the engineer indicated, within a distance) is still open.
- **Plate and bar distinction** per zone for feeding-distance rules is not done; it needs
  thresholds with a source (TODO(source)).
