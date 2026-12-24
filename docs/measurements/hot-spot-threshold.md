# Threshold of a hot spot on the exact distance field

Measurement for issue #1069: how prominent a maximum of the distance field must be to count as a hot spot when the
field is the distance to the surface of the casting. Prominence is how far the field must fall on the way to a higher
maximum. All prominences are in voxel diagonals `g`; `h` is the voxel edge.

**Result.** With a threshold of 0.5 `g` no run gave a false hot spot. The runs that miss a real one fell from 124 to 60
of 672 (solids) and from 321 to 150 of 528 (necks), compared with the threshold of 1 `g` used before. On cubic voxels
the largest prominence on the exact field that comes only from the grid was 0.41 `g`. The warning about a possible
second hot spot starts at 0.85 of the threshold, 0.425 `g`, just above that value. On the exact field it was never false
on cubic voxels; on uneven voxels it can be.

This page is the evidence for the constants `SURFACE_MIN_PROMINENCE_DIAGONALS` (0.5) and
`SURFACE_UNRESOLVED_PROMINENCE_FRACTION` (0.85) in `packages/mrf-analysis/src/mrfoundry/analysis/hot_spots.py`. They are
numerical tolerances of the voxel grid, not material data and not physical constants. Whether so small a hot spot
matters in the foundry is not measured here.

## Machine and method

- **Machine:** one Linux container, Ubuntu 24.04.5 LTS, Intel Xeon Processor @ 2.30GHz, 4 virtual cores. Python 3.13.18,
  NumPy 2.5.5, SciPy 1.18.1. Measured on 2026-12-24.
- **Script:** `tools/measure_hot_spot_threshold.py`. Raw output, one line per run, and the printed tables:
  [`data/hot-spot-threshold-2026-12-24`](data/hot-spot-threshold-2026-12-24/report.txt).
- **Solids** (fictitious, wall 12 mm): plate, bar, cylinder, sphere, L, T and X junction, stepped bar, dumbbell, hub with
  rim, taper, and a T, L or X junction beside a section twice as thick. The true hot spots, their radii and prominences
  are known from the geometry.
- **Grids:** 4, 6, 8 and 12 voxels per wall, with a random offset. Per solid and grid 3 poses along the grid, 4 tilted by
  up to 3 degrees about each axis, and 5 freely turned. That gives 672 runs. All solids get the same poses and offsets,
  so the runs of a set share 48 different grid settings.
- **Necks:** two equal cubes of edge 2 walls, joined by a bar that is thinner by 0.05 to 0.5 wall on each side; 4 and 8
  voxels per wall, 8 poses each along the grid, tilted and turned, 528 runs.
- **Uneven voxels:** the solids with edge ratios 1 : 1 : 0.5 and 1 : 0.6 : 1.4; 4 and 6 voxels per wall, 6 tilted
  and 6 turned poses, 672 runs.
- **Bare grid:** the 672 runs of the solids on the field of a bare voxel grid, which keeps the threshold of 1 `g`.
- A maximum belongs to a true hot spot when it lies closer to it than its radius. Every other maximum, and every second
  one at the same hot spot, comes only from the grid.
- The script reads all prominences above 0.04 `g` once and applies each threshold and fraction to them. For the constants of the
  program it also calls `find_hot_spots` with its default threshold and stops if the number of hot spots or the warning
  differs. That did not happen in any run.

## Prominence that comes only from the grid

| Set | Runs | Largest, in `g` | Where |
|---|---:|---:|---|
| Solids, exact field | 672 | 0.331 | cylinder, 12 voxels, turned |
| Necks, exact field | 528 | 0.265 | every neck, 8 voxels, tilted |
| Solids, uneven voxels, exact field | 672 | 0.374 | plate, 4 voxels, tilted |
| Solids, bare grid | 672 | 0.577 | taper, 12 voxels, tilted |

Random poses do not hit the worst case, so two more measurements look for it.

**A constructed case.** A cylinder of 10 voxels diameter and 70 voxels length leaves the grid axis by one step across
the diagonal of a voxel face in 60 voxels, a tilt of 1.35 degrees. Midway its axis runs between four columns of voxel
centers, `h / sqrt(2)` from the nearest of them. No axis along the grid can be farther from the nearest column. In voxel diagonals
this distance is 0.408 for cubic voxels, 0.471 for a voxel height of 0.5 `h` and 0.492 for 0.25 `h`; the measured values
lie just below.

| Voxel height | Largest prominence from the grid, in `g` | Hot spots found | Warning |
|---|---:|---:|---|
| 1 `h` (cubic) | 0.407 | 1 | no |
| 0.5 `h` | 0.462 | 1 | yes, false |
| 0.25 `h` | 0.487 | 1 | yes, false |

**A search (independent check).** Differential evolution changes the size, pose, offset and, for uneven voxels, the edge
ratio (down to 1 : 4) of a plate, a bar and a cylinder. All are convex and have one true hot spot. The search has its own
distance field, the smallest distance to the planes of the faces, so it does not use the distance query of the program.
The worst case of each search was then repeated with the field of the program and gave the same number.

| Solid | Voxels | Cases tried | Largest, in `g` |
|---|---|---:|---:|
| Plate | cubic | 2080 | 0.284 |
| Bar | cubic | 2080 | 0.352 |
| Cylinder | cubic | 2080 | 0.391 |
| Plate | uneven | 2704 | 0.468 |
| Bar | uneven | 2704 | 0.467 |
| Cylinder | uneven | 2704 | 0.468 |

On the exact field the largest values are therefore 0.41 `g` on cubic voxels and 0.49 `g` on uneven ones. None exceeds 0.5 `g`, the bound
derived in the docstring of `mrfoundry.analysis.hot_spots` ("Threshold").

## Missed and false hot spots

"Missed" is a run in which at least one true hot spot is not reported. "Warned" is how many of those runs carry the
warning `hot_spot_unresolved_prominence`. A false warning is that warning in a run that misses nothing. The settings of
the program are in bold.

| Set | Threshold | Fraction | Missed | of them warned | False warnings | Runs with a false hot spot |
|---|---:|---:|---:|---:|---:|---:|
| Solids, 672 runs | 1 | 0.5 | 124 | 64 | 0 | 0 |
| | 0.5 | 0.5 | 60 | 46 | 124 | 0 |
| | 0.5 | 0.75 | 60 | 26 | 0 | 0 |
| | **0.5** | **0.85** | **60** | **18** | **0** | **0** |
| Necks, 528 runs | 1 | 0.5 | 321 | 171 | 0 | 0 |
| | 0.5 | 0.5 | 150 | 104 | 19 | 0 |
| | 0.5 | 0.75 | 150 | 48 | 0 | 0 |
| | **0.5** | **0.85** | **150** | **31** | **0** | **0** |
| Uneven voxels, 672 runs | 1 | 0.5 | 141 | 54 | 0 | 0 |
| | 0.5 | 0.5 | 87 | 81 | 144 | 0 |
| | 0.5 | 0.75 | 87 | 37 | 0 | 0 |
| | **0.5** | **0.85** | **87** | **21** | **0** | **0** |
| Bare grid, 672 runs | **1** | **0.5** | **117** | **78** | **2** | **2** |

- **Runs missed without any warning** fell from 60 to 42 (solids), from 150 to 119 (necks) and from 87 to 66 (uneven
  voxels), compared with the threshold 1 and fraction 0.5.
- **The fraction is a trade.** With 0.5 the warning is false in 124 of the 672 runs of the solids. With 0.75 (0.375 `g`)
  these runs have no false warning, and it names more of the missed hot spots than 0.85. But the constructed cylinder
  (0.407) and the worst cylinder of the search (0.391) would warn falsely. 0.85 lies above every value found on cubic
  voxels.
- The 2 runs with a false hot spot on the bare grid are the taper at 4 voxels per wall: its highest voxel lies away from
  the true hot spot, so the same run counts as missed too.

True hot spots reported, by how prominent they are (solids and necks):

| True prominence, in `g` | Hot spots | Reported, threshold 1 | Reported, threshold 0.5 |
|---|---:|---:|---:|
| 0 to 0.25 | 84 | 0 | 0 |
| 0.25 to 0.5 | 156 | 0 | 32 |
| 0.5 to 0.75 | 132 | 0 | 130 |
| 0.75 to 1 | 96 | 23 | 96 |
| above 1 | 300 | 300 | 300 |

A junction beside a section twice as thick (issue #2208) is still easy to miss on a coarse grid. Runs of 12 that miss it,
with the threshold 1 and with 0.5:

| Junction | 4 voxels per wall | 6 | 8 | 12 |
|---|---|---|---|---|
| T | 12, 12 | 12, 6 | 12, 2 | 7, 0 |
| L | 12, 12 | 12, 10 | 12, 9 | 12, 0 |
| X | 12, 9 | 12, 0 | 9, 0 | 0, 0 |

## Limits

- Simple fictitious solids, no casting. The shares above depend on this choice of solids and prominences.
- The search is not a proof. It covers three convex shapes, one run each, and a cylinder with 32 sides. It stopped below
  the constructed cylinder, so it does not find every worst case.
- With uneven voxels a false warning is possible: the largest values found, 0.46 to 0.49 `g`, are above 0.425 `g`.
- Solids that the grid breaks into pieces (thin walls, sharp edges) were not measured. Each piece has a hot spot of its
  own, whatever the threshold.

## Repeat

```
uv run python tools/measure_hot_spot_threshold.py run solids --out solids.jsonl
uv run python tools/measure_hot_spot_threshold.py report solids.jsonl
```

The other sets are `bare`, `necks`, `uneven`, `search` and `cases`; `report` takes all files at once. `--part 1/3` runs a
third of a set, so that three processes can share it. Shared by three processes, `solids` took about a minute and a half
and `search` more than 6 minutes.
