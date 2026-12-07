# Hot spots and feeding zones

This page explains the hot spot and feeding zone analysis: what it computes from the distance
field of a casting, how to read its table, and what each warning means. It describes what the
code on `main` does. **The desktop app does not show this analysis yet** (see
[Not yet](#not-yet)). You can run it with the [`mrf hot-spots`](../cli.md#mrf-hot-spots)
command, which prints the zones, their moduli and the necks, or by calling the Python
packages. Read the numbers on this page as the behavior of that code, not as a feature of the
window you see after [getting started](getting-started.md).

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
   of the largest sphere that can move from one zone to the other.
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
here means "thickest place in the geometric sense". Whatever you decide from it, keep that
label in mind; the report will have to carry it too (see [Not yet](#not-yet)).

## How to read the table

For each zone the step gives:

| Quantity | Meaning |
| --- | --- |
| Zone | Label 1, 2, ... in the order of decreasing inscribed radius `r`. Ordering by `r` is not ordering by modulus. |
| Position | The reported place of the hot spot: the core voxel nearest to the core centroid. The core is the set of voxels of the zone that cannot be told from the peak on this grid (within the prominence threshold of the peak). On a plate or the axis of a bar the single highest voxel is arbitrary, which is why a core is used. |
| `r` (inscribed radius) | The distance field at the hot spot: the radius of the largest sphere inscribed there. |
| Prominence | How far the field has to descend from this hot spot before a higher one can be reached. Empty for the highest hot spot of each connected body. |
| Volume | Voxel volume of the zone. |
| Cooling area | Casting surface attributed to the zone. |
| Contact area | Area of the sections shared with neighboring zones. Not cooling surface. |
| `M` | Modulus `V / A` of the zone. Empty when it is undefined, and a warning says why. |
| `k = r / M` | Shape factor, see below. |

### The shape factor `k` is a number for comparison only

For the ideal solids `k` is exact: 1 for an infinite plate, 2 for an infinite cylinder and 3
for a sphere. A real zone is none of these, so read `k` as a rough hint of how compact the
zone is, and only to compare zones with each other. Do not use it to classify a zone as a
plate, a bar or a block: a finite cylinder has a larger `k` than an infinite one because its
end faces add cooling area, and a cube has `k = 3` like a sphere. No threshold is applied to
`k` anywhere in the code, and none is offered here.

`k` also carries the errors of the voxel grid. The inscribed radius `r` is a voxel value and
lies within one voxel diagonal of the true radius; the sign of the error depends on where the
grid falls. The modulus carries the voxel-volume error of its zone. The errors shrink in
proportion to the voxel size. Examples measured by the code's authors at 10 voxels per
inscribed radius: a sphere of radius 50 mm gave `k = 2.76` against 3.0, and a plate 20 mm
thick gave `k` exact.

## Settings

There is one setting, the **prominence threshold**: how prominent a maximum must be to count as
a hot spot. The default is one voxel diagonal, a numerical tolerance tied to the grid and not
a physical constant. It was checked by measurement: on 120 solids with random orientation the
largest spurious prominence was 0.45 of the default threshold. A larger threshold gives fewer
hot spots, and a smaller one risks hot spots that are only grid noise. The value used is
recorded in the provenance of the result. In [`mrf hot-spots`](../cli.md#mrf-hot-spots) the
threshold is set with `--min-prominence-mm`, and the value used is printed.

## Warnings

Every result outside what the grid can resolve produces a warning, never a silent number.
The texts below are the English texts of the app's warning panel.

**A hot spot is too small for the grid.** The inscribed diameter of a hot spot is less than 4
voxels. "A hot spot has an inscribed diameter of only N voxels (at least 4 are needed); its
position and its existence depend on the grid. Give a finer voxel spacing."

**A zone holds a maximum just below the threshold.** A maximum whose prominence is above half
of the threshold, but not above the threshold, is not a hot spot. It may still be a real one
that the grid does not resolve, for example a thick section joined to an equally thick one by
a neck only slightly thinner. "A feeding zone holds a local maximum N mm high that is below
the hot spot threshold; it may be a separate hot spot that the grid does not resolve. Repeat
the analysis with a finer voxel spacing." The zone, and its modulus, may then cover two hot
spots.

**The voxel volume does not match the model.** The zone moduli take their volume from voxels
and their cooling area from the surface. If the voxel volume of all zones together differs
from the volume enclosed by the surface by more than 8 %, the moduli and `k` are unreliable.
"The solidification modulus is unreliable: the voxel volume differs from the volume of the
model by N % (at most 8 % allowed), and the modulus carries this error. Give a finer voxel
spacing." If the surface is open or inverted, the volume cannot be checked at all: "The moduli
of the feeding zones cannot be checked: the surface mesh is open or inverted ... Repair the
model."

**Surface without a zone.** "The solidification modulus may be too large: N % of the casting
surface has no voxel of the casting nearby, so its cooling area is not counted. Give a finer
voxel spacing." Two further messages say that the modulus is undefined because a zone
touches no casting surface or contains no voxel.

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
spots are paired by position, and the comparison warns in these cases:

- **The number of hot spots changes** when the spacing is halved. "The number of hot spots
  changes when the voxel spacing is halved; the hot spots depend on the grid. Use the finer
  voxel spacing."
- **A hot spot has no counterpart** on the other grid. "A hot spot found at one voxel spacing
  has no counterpart at the other; the hot spots depend on the grid. Use the finer voxel
  spacing."
- **A position moves.** "When the voxel spacing is halved, a hot spot lies N mm from where
  the finer grid places it, more than the two voxel sizes allow; its position depends on the
  grid. Use the finer voxel spacing."

All three mean the same thing: the result depends on the grid, so **use the finer voxel
spacing** and check again. A comparison without these warnings means that the set of hot spots
did not change between `h` and `h / 2`; it does not prove that the hot spots are where a
casting engineer would put them.

## Feeding routes and the Heuvers check

When some zones carry a riser, a further analysis finds for every other zone the route through
the zone graph with the widest narrowest neck, and compares the thickness along the route. The
Heuvers criterion says that the radii of inscribed spheres must grow toward the riser: a
section can only be fed through a section at least as thick as itself. A riser is given as a
zone, not as a position, and it is assumed to feed its whole zone from the hot spot. The
routes are our own choice, with no literature for how to pick the route. The module names the
criterion but takes no number from the literature. TODO(source): add the reference for the
Heuvers criterion once its BibTeX key is in `docs/theory/refs.bib`.

It gives two warnings:

- **Unfed zone.** "A feeding zone whose hot spot has an inscribed radius of N mm is in a part
  of the casting without a riser, so it is not fed. Add a riser to it."
- **Isolated hot spot.** "A feeding zone without its own riser is an isolated hot spot: it can
  only be fed through necks thinner than the hot spot behind them, here by up to N mm of
  inscribed radius, so the inscribed spheres do not grow toward the riser (Heuvers
  criterion). Give the zone its own riser, pad the necks by that much, or put a chill on
  it." This warning is given for every fed zone, because two touching zones are always two
  hot spots whose neck is thinner than the lower one. It is not a pass/fail test; its number
  is how much padding the weakest neck would need.

## Time and memory

Measured on generated models (an axis-aligned block, a tilted plate and a tilted cylinder),
natively on Windows (AMD Ryzen 5 4600H, 16 GB RAM), on a machine shared with other test runs, so
the times are indicative. Memory is the highest working set polled during the step, so it is
a lower bound. Full table, conditions and command lines:
[measurements/hot-spots.md](../measurements/hot-spots.md).

- Block, 1.0e7 inside voxels: 5.66 s, 700 MiB added by the step (73 bytes per inside voxel).
- Tilted plate, 5.0e6 inside voxels (2 015 regional maxima): 12.50 s, 752 MiB added
  (157 bytes per voxel). Tilted cylinder, 5.0e6: 9.65 s, 828 MiB (172 bytes per voxel).
- The time grows faster than the voxel count when the field has many spurious maxima.
- Larger sizes were not measured: the grid generation before the step already passed the
  2 GB cap of the measurement at 1.0e7 inside voxels for the tilted shapes and at 3e7 for the block.

The decision record (ADR 0011) estimated about 30 bytes per inside voxel plus 8 per grid cell
(up to 70 per voxel), and 3 to 5 s and 0.8 GB at 1.56e7 inside voxels. The measurement agrees
roughly with the memory for a plain block and does not agree for tilted shapes or for the time.

## Not yet

What exists on `main` is the analysis code. Not available to a user yet:

- **The desktop app does not show it yet.** No menu item, button or panel starts the analysis
  or shows zones. The app already has the English and Polish texts of the warnings above,
  ready for when it does.
- **Only the `mrf` command shows the result.** [`mrf hot-spots`](../cli.md#mrf-hot-spots)
  prints it and changes nothing in the project. The names of the future menu entries are not
  settled, so none are given here.
- **Not stored in the `.mrcast` project.** The project file (schema 3) has no place for hot
  spots or zones, so a result lives only in memory and is lost when the program ends. Storing
  them needs a schema change.
- **Not in the report.** [report.md](../report.md) has no section for them, so the "geometric
  method" label has not been added to a report yet.
- **No risers.** A function for sizing a cylindrical riser from a zone modulus exists in
  `mrf-rules`, but it is not connected to the zones or to the app, and riser placement is not
  done. Feeding routes (above) take the zones that carry a riser as an input from the caller.
- **No validation against a casting engineer's hot spots** yet: the acceptance of the method
  (the share of hot spots found where the engineer indicated, within a distance) is still open.
- **Plate and bar distinction** per zone for feeding-distance rules is not done; it needs
  thresholds with a source (TODO(source)).
