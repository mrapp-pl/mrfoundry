# Do the hot spots of the geometry freeze last in the simulation?

Measurement for issue #2436. The fast analysis takes the places farthest from the surface as the last to freeze. A
solidification run calculates where metal really freezes last in the model. This page compares the two on 15 simple
shapes in three sands. It is there to judge how far the fast analysis can be trusted.

**All materials are fictitious.** The sands differ far more than real molding sands do. Neither side is the truth, and
agreement says nothing about whether a casting is sound.

## Answer

- **For one thick, compact body in even sand, the two agree.** So they do for two bodies far apart (50 mm of sand).
  In a cube both must give the middle, by symmetry, so that case only shows that the comparison works.
- **They disagree where something next to the metal changes the cooling:** a chill, hot sand in a narrow gap, a thick
  section next to a thinner one, or a sand core. The last metal then lies about 0.5 to 0.95 of the inscribed radius R
  away from the hot spot. The geometry cannot see any of these.
- **It depends on the sand.** The stepped plate disagrees in conductive sand only. The dumbbell agrees in two sands; in
  insulating sand its smaller end has no last-to-freeze region of its own.
- **For plates, bars and the T junction the comparison cannot decide.** The geometry gives a whole middle plane or axis
  there. The metal did freeze last deep inside the wall, but **where along the wall** is not known from the geometry.
  A chill at one edge moves that place without changing the hot spot.

**Rows that remain undecided:**

| Cells | Rows | Undecided | Undecided on the exact distance field |
|---|---|---|---|
| 5 mm | 45 | **33** | 25 of 36 |
| 2.5 mm | 45 | **27** | 19 of 36 |

At 2.5 mm, 18 of the 27 are plates, bars and T junctions. A finer grid will not decide those. The other 9 are distances
close to the tolerance. No row changed from "agrees" to "disagrees" or back when the cells were halved.

Do not turn the rows into a success rate. The shapes were chosen to show where the methods differ, not to represent real
castings.

## Results

A single verdict holds for both cell sizes; an arrow shows a change from 5 mm to 2.5 mm. R is the radius of the largest sphere that
fits into the metal at the hot spot.

| Case | conductive sand | medium sand | insulating sand | Distance over R at 2.5 mm (conductive; medium; insulating) |
|---|---|---|---|---|
| cube | agrees | agrees | agrees | 0.07; 0.07; 0.07 |
| plate | undecided | undecided | undecided | only depth in the wall |
| plate, chilled edge | undecided | undecided | undecided | only depth in the wall |
| plate, tilted | undecided | undecided | undecided | only depth in the wall |
| bar | undecided | undecided | undecided | only depth in the wall |
| bar, tilted | undecided | undecided | undecided | only depth in the wall |
| square block, round bore | undecided | undecided → **disagrees** | disagrees | 0.63; 0.75; 0.82 |
| stepped plate | disagrees | undecided | undecided | 0.87; 0.45; 0.53 |
| dumbbell | undecided → **agrees** | undecided → **agrees** | disagrees | 0.07, 0.27; 0.22, 0.27; 0.71, 6.50 |
| T junction | undecided | undecided | undecided | only depth in the wall |
| cube, weak chill | undecided | disagrees | undecided | 0.46; 0.88; 0.63 |
| cube, strong chill | undecided | disagrees | undecided | 0.54; 0.88; 0.63 |
| cube, strong chill, mirrored | undecided | disagrees | undecided | 0.54; 0.88; 0.63 |
| two cubes, 10 mm sand | disagrees | disagrees | disagrees | 0.95; 0.95; 0.95 |
| two cubes, 50 mm sand | undecided → **agrees** | undecided → **agrees** | undecided → **agrees** | 0.09; 0.09; 0.09 |

- **Cube with a chill:** the last metal moves away from the chill by 14 to 26 mm (R is 30 mm). In insulating sand the
  strong chill moves it less than in medium sand, probably because this chill is only 20 mm thick and heats up. The mirrored chill gives
  the mirrored result.
- **Two cubes with 10 mm of sand between them:** the sand in the gap gets hot, and the last metal of each cube moves
  toward it by about 24 mm (R is 25 mm).
- **Square block with a round bore:** the sand in the bore heats up, while each outer corner cools on two sides. The
  last metal lies between the two and nearer to the bore than the hot spots do.
- **Connectivity:** whether liquid cells are joined over faces only (6) or over corners too (26) changes the findings
  in 2 rows at 5 mm and in 3 at 2.5 mm, all of them tilted bodies or the bore block in insulating sand.
- **Order by size:** only the dumbbell tests it. Where both ends had a region, the thicker end froze later.

## How it works

- **Same place:** a hot spot and a region are a pair when they lie within half of R, or within the reach of the cells if
  that is larger. This is a choice, not a physical limit. The full tables give the pairs for half and for twice that
  distance too.
- **Agrees:** every hot spot and every region has a partner, the cells do not decide it, and at most half of the metal
  would have counted as a pair.
- **Disagrees:** something lies beyond the tolerance even with the error of the cells taken off, or a larger hot spot
  froze earlier.
- **Undecided:** everything else.
- **Model:** metal of 1000 kg/m3, 100 J/(kg K), 10 W/(m K) and 50 kJ/kg, freezing from 800 to 700 K and poured at 900 K
  into a mold at 300 K. Sands of 1.0, 0.2 and 0.05 W/(m K) with the density and specific heat of the metal. Contact
  1000 W/(m2 K), at the strong chill 5000. At least 30 mm of sand on every side.
- **Distance field:** the tables use the field of the bare voxel grid. The app uses the exact distance to the surface.
  For the 36 rows whose faces are voxel faces, that field gives the same verdicts at 5 mm. At 2.5 mm the dumbbell goes
  from "agrees" to "undecided" in two sands (its ends are 60 and 40 mm wide, and the exact field gives R = 28.8 and
  18.8 mm), and the three chilled cubes in insulating sand go from "undecided" to "disagrees".

## What it does not show

- Nothing about real alloys and sands, risers, gating, sleeves, filling or porosity.
- The run is an approximation too. At these cell sizes its times are too long (issue #2409); how much that moves the
  place of the last metal was not measured, apart from the two cell sizes here.
- Only simple shapes. A real casting has many hot spots that influence each other.

## Repeat it

```
uv run python tools/measure_hot_spot_check.py                # 5 mm, minutes
uv run python tools/measure_hot_spot_check.py --cell-mm 2.5  # hours
uv run python tools/measure_hot_spot_check.py --exact        # on the exact distance field
```

Full tables with all distances and circumstances: [5 mm](data/hot-spot-check-2026-12-24/cells-5mm.md),
[5 mm, exact field](data/hot-spot-check-2026-12-24/cells-5mm-exact.md),
[2.5 mm](data/hot-spot-check-2026-12-24/cells-2.5mm.md),
[2.5 mm, exact field](data/hot-spot-check-2026-12-24/cells-2.5mm-exact.md).
