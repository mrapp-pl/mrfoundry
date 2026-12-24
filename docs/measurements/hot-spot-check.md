# Do the hot spots of the geometry freeze last in the simulation?

Measurement for issue #2436. The fast analysis takes the places farthest from the surface as the last to freeze. A
solidification run calculates where metal freezes last in the model. This page compares the two on 15 simple shapes in
three sands. It is there to judge how far the fast analysis can be trusted.

**All materials are fictitious.** The sands differ far more than real molding sands do. Neither side is the truth, and
agreement says nothing about whether a casting is sound.

## Answer

- **The hot spot freezes late, but often not last.** Where the hot spots are points, the largest one was solid after 88
  to 100 % of the total time, in insulating sand after 98 % or more. Even so, up to a third of the metal was solid later
  still. A smaller hot spot can be solid much earlier: that in the thin end of the dumbbell after about half the time.
- **The place can be far off.** A chill, a narrow sand gap, a sand core or a section of another thickness moved the last
  metal by up to about R, the radius of the largest sphere that fits into the metal at the hot spot. In the 10 mm gap
  the last metal is at the surface of the casting itself, as far as the cells can show.
- **The geometry cannot tell the direction, and the sand can reverse it.** In the stepped plate the last metal moves
  toward the thinner section in conductive and medium sand and away from it in insulating sand.
- **Agreement is hardly tested.** The only clear agreements are cubes, alone or 50 mm apart, where symmetry forces the
  result or nearly does, and the dumbbell in two sands. On the distance field that the app uses the dumbbell is
  undecided too. So this page does not show that the fast analysis is right for an ordinary compact casting.
- **For plates, bars and the T junction there is no verdict.** The geometry gives a whole middle plane or axis there.
  The metal did freeze last deep inside the wall, but **where along the wall** is not known from the geometry. A chill
  at one edge moves that place by 9 to 51 mm without changing the hot spot. In the T junction the last metal was at the
  junction.

**Rows that remain undecided:**

| Cells | Rows | Agree | Disagree | Undecided | Undecided on the distance field of the app |
|---|---|---|---|---|---|
| 5 mm | 45 | 3 | 9 | **33** | 25 of 36 |
| 2.5 mm | 45 | 8 | 10 | **27** | 19 of 36 |

At 2.5 mm, 18 of the 27 are plates, bars and T junctions. A finer grid will not decide those. The other 9 are distances
close to the tolerance. No row changed between "agrees" and "disagrees" when the cells were halved.

Do not turn the rows into a success rate. The shapes were chosen to show where the methods differ, not to represent real
castings.

## Results

A single verdict holds for both cell sizes; an arrow shows a change from 5 mm to 2.5 mm. The numbers are those at 2.5 mm
for conductive; medium; insulating sand. Several distances in one sand belong to several hot spots. The last two columns
are for the largest one. They are empty where the hot spot is a plane or an axis: the place that the geometry reports
can be anywhere on it, and the metal along it froze at very different times.

| Case | conductive sand | medium sand | insulating sand | Distance over R | Hot spot solid at, share of the total time | Metal solid later |
|---|---|---|---|---|---|---|
| cube | agrees | agrees | agrees | 0.07; 0.07; 0.07 | 1.000; 1.000; 1.000 | 0 %; 0 %; 0 % |
| plate | undecided | undecided | undecided | only depth in the wall | - | - |
| plate, chilled edge | undecided | undecided | undecided | only depth in the wall | - | - |
| plate, tilted | undecided | undecided | undecided | only depth in the wall | - | - |
| bar | undecided | undecided | undecided | only depth in the wall | - | - |
| bar, tilted | undecided | undecided | undecided | only depth in the wall | - | - |
| square block, round bore | undecided | undecided → **disagrees** | disagrees | 0.63; 0.75; 0.82 | 0.944; 0.973; 0.992 | 7 %; 24 %; 29 % |
| stepped plate | disagrees | undecided | undecided | 0.87; 0.45; 0.53 | 0.885; 0.985; 0.995 | 13 %; 5 %; 6 % |
| dumbbell | undecided → **agrees** | undecided → **agrees** | disagrees | 0.07, 0.27; 0.22, 0.27; 0.71, 6.50 | 0.999; 0.998; 0.990 | 0 %; 0 %; 13 % |
| T junction | undecided | undecided | undecided | only depth in the wall | - | - |
| cube, weak chill | undecided | disagrees | undecided | 0.46; 0.88; 0.63 | 0.924; 0.905; 0.986 | 7 %; 32 %; 14 % |
| cube, strong chill | undecided | disagrees | undecided | 0.54; 0.88; 0.63 | 0.900; 0.902; 0.987 | 10 %; 32 %; 13 % |
| cube, strong chill, mirrored | undecided | disagrees | undecided | 0.54; 0.88; 0.63 | 0.900; 0.902; 0.987 | 10 %; 32 %; 13 % |
| two cubes, 10 mm sand | disagrees | disagrees | disagrees | 0.95; 0.95; 0.95 | 0.899; 0.947; 0.985 | 11 %; 26 %; 27 % |
| two cubes, 50 mm sand | undecided → **agrees** | undecided → **agrees** | undecided → **agrees** | 0.09; 0.09; 0.09 | 1.000; 1.000; 1.000 | 0 %; 0 %; 0 % |

- **Distances of 0.07 and 0.09 are half a cell diagonal:** no shift that these cells can show.
- **Cube with a chill:** the last metal moves away from the chill by 15 to 26 mm (R is 30 mm). In insulating sand it
  moves less than in medium sand, because the chill of 20 mm heats up: with the strong chill three times as thick, one
  run on 5 mm cells gave a shift of about 28 mm and not 18 mm (not produced by the tool). The mirrored chill gives the
  mirrored result.
- **Two cubes with 10 mm of sand between them:** the thin sand can take up only little heat, so the last metal of each
  cube lies at the face toward the gap.
- **Square block with a round bore:** the last metal lies nearer to the bore than the hot spots do. A likely reason is
  that heat flowing into the bore converges there, while each outer corner cools on two sides.
- **Stepped plate:** the last metal moves by 26 mm toward the step in conductive sand and by 14 mm the other way in
  insulating sand. Perhaps the thin section acts as a cooling fin there. That was not tested.
- **Dumbbell in insulating sand:** the last metal of the thick end is 21 mm away from the hot spot, on the side away
  from the neck. The thin end has no last-to-freeze region of its own: its liquid metal stays connected to the rest
  until the end is solid. The hot spot of the thick end froze only 1 % before the last metal, so the place is weakly
  determined.
- **Connectivity:** whether liquid cells are joined over faces only (6) or over corners too (26) changes the findings
  in 2 rows at 5 mm and in 3 at 2.5 mm, all of them tilted bodies or the bore block in insulating sand.
- **Order by size:** only the dumbbell tests it. Where both ends had a region, the thicker end froze later.

## How it works

- **Same place:** a hot spot and a region are a pair when they lie within half of R, or within the reach of the cells if
  that is larger. This is a choice, not a physical limit. The full tables give the pairs for half and for twice that
  distance too.
- **Agrees:** every hot spot and every region has a partner, the cells do not decide it, and at most half of the metal
  would have counted as a pair. **"Agrees" still allows a shift of almost half of R.** The weak chill in conductive sand
  moves the last metal by 0.46 R and is undecided only because of the size of the cells.
- **Disagrees:** something lies beyond the tolerance even with the error of the cells taken off, or a larger hot spot
  froze earlier.
- **Undecided:** everything else.
- **Model:** metal of 1000 kg/m3, 100 J/(kg K), 10 W/(m K) and 50 kJ/kg, freezing from 800 to 700 K and poured at 900 K
  into a mold at 300 K. Sands of 1.0, 0.2 and 0.05 W/(m K) with the density and specific heat of the metal. Contact
  1000 W/(m2 K), at the strong chill 5000. At least 30 mm of sand on every side, insulated on the outside.
- **Distance field:** the tables use the field of the bare voxel grid. The app uses the exact distance to the surface.
  For the 36 rows whose faces are voxel faces, that field gives the same verdicts at 5 mm. At 2.5 mm the dumbbell goes
  from "agrees" to "undecided" in two sands (its ends are 60 and 40 mm wide, and the exact field gives R = 28.8 and
  18.8 mm), and the three chilled cubes in insulating sand go from "undecided" to "disagrees".

## What it does not show

- Nothing about real alloys and sands, risers, gating, sleeves, filling or porosity.
- The run is an approximation too. At these cell sizes its times are too long (issue #2409); how much that moves the
  place of the last metal was not measured, apart from the two cell sizes here.
- Nothing about sand gaps between 10 and 50 mm.
- Only simple shapes. A real casting has many hot spots that influence each other.

## Repeat it

```
uv run python tools/measure_hot_spot_check.py                # 5 mm, minutes
uv run python tools/measure_hot_spot_check.py --cell-mm 2.5  # hours
uv run python tools/measure_hot_spot_check.py --exact        # on the exact distance field
```

Full tables with all distances, circumstances and the way from the hot spot to the last metal:
[5 mm](data/hot-spot-check-2026-12-24/cells-5mm.md),
[5 mm, exact field](data/hot-spot-check-2026-12-24/cells-5mm-exact.md),
[2.5 mm](data/hot-spot-check-2026-12-24/cells-2.5mm.md),
[2.5 mm, exact field](data/hot-spot-check-2026-12-24/cells-2.5mm-exact.md).
