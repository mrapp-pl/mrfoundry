# (f) Which grid is needed, and can two coarse runs replace a fine one?

**All materials are fictitious.** Errors are of the numerical solution, not of a real casting. "Layer" is `sqrt(a t) / h` of `grid_check.py`, the thickness of the heated sand layer in voxels, at the time `t` of the part.

> **Corrected by [review-f.md](review-f.md).** The volume of a body does not show whether a pair may be
> used: castings with the right volume and a wrong wall gave errors of the pair of up to 6 %. The check
> needs the thickness of each wall, within 0.5 % on both grids, and compact bodies need at least 4
> voxels at 2h. The rows for pairs in section 3 hold only under that condition.

**In short**
- **Yes, if the walls fit the grid.** Two runs (2h, h) with the fixed order 1.75 bring the last solidification time from +4 to +7 % to within 1 % on the brackets, and to within 1.1 % on plates, at 1/32 of extra work. The fine run alone needs a voxel 1.8 times smaller for 2 %: about 18 times the work.
- **No, if a wall does not fit.** The pair is then *worse* than its fine run: plates placed anywhere on the grid with 4 to 6 fine voxels gave -23 to +42 % with one run and -63 to +52 % with two.
- **Two runs alone cannot show this.** The thickness of each wall in voxels against the CAD body can, before the run. The volume cannot.
- **On walls that miss the grid, fitting them saves more than any faster solver**: the error is about 1.5 / N for a wall of N voxels, so 5 % would need about 30 voxels per wall (an estimate from the trend, not measured).

## Did the bodies fit the grid?
`extrapolate_fit.py` compares the layers across each wall and the volume of every body with the intended ones.

| Body | Sizes that fit | Used as |
|---|---|---|
| plates 8, 20, 60 mm, 2 to 32 voxels; cube 40 mm, 4 to 32; a sample of 135 plates like those of the misfit tables | all, volume exact | regular |
| square bracket (also with chill, copper chill, sleeve), n = 1, 2, 3, 4, 6 (h = 8 mm / n) | all, volume exact | regular |
| the same x 1.1, x 10/3 and x 10 on grids scaled alike; 1200 mm with thin walls at 8 and 4 mm | all, volume exact | regular |
| 400 mm with thin walls, 8 and 4 mm | half width is 16.67 / 33.33 voxels, volume +1.4 / -0.7 % | freezing time only |
| round bracket | flat walls yes; riser +13.2, -1.0, +0.6, -1.0, +0.2 %, casting -0.8 to +0.3 % | marked: curved |
| x 1.1 on grids of 8, 4, 2.67, 2 mm ("misfit") | none, on purpose; at 8 and 2.67 mm centers lie *on* faces | marked: misfit |
| cylinder, sphere, turned cube of the published study | volume ratio in its data, -4.5 to +24 % | marked: curved |

The square bracket is that of `cases.py` with lengths that are multiples of 8 mm and a square boss and riser. The 8 mm grid of `cases.py` itself does not fit and was not used. All bracket runs are half models with 24 mm of sand, which the heat reaches (its outer cells warm by 300 to 1000 K); the box is the same on all grids of a case.

**References.** Plate, cylinder, sphere and plates between chills: one-dimensional, independent. Cube and brackets: the finest pair of the *solver itself*, (3, 6) for the square bracket, (2, 4) otherwise. A systematic error would not show there, and "(2, 4)" is zero by definition where it is the reference.

## 1. The grid for a stated accuracy, one run
From the published data, voxels per wall (layer in brackets) from which on the error stays below the target:

| Body | 10 % | 5 % | 2 % | pair (N/2, N), 2 % |
|---|---:|---:|---:|---:|
| plates, h = 300 to perfect | 3 to 5, or 8 (2.2 to 2.7) | 4 to 7, or 8 (2.7 to 3.7) | 6 to 12, or 16 (4.7 to 6.3) | 4 (2.1 to 3.1) |
| cube, h = 300 | 8 (2.1) | 12 (3.1) | 24 (6.3) | 8 (2.1) |
| cube, h = 3000, perfect | 14 (2.8) | 24 (4.9) | more than 32 | 10 (2.0) |

("or 8", "or 16": the plate measured only at 4, 8, 16, 32 voxels.) The error follows the layer: `error = c / layer^1.75` with c = 0.14 to 0.46 for plates, 0.31 to 0.63 for the cube, about 0.45 for the square bracket. **Rule of thumb for flat walls that fit: layer 3 for 10 %, 4 to 5 for 5 %, 7 for 2 %.** `grid_check.py` measured up to 8.3 % at 4 in a wider set, so the worst case needs more. The layer needs a time: a coarse run gives it for 1/32 to 1/1000 of the work.

**Parts.** Same law with the time of the *part*. Errors of the square bracket (h = 8, 4, 2 mm):

| Part | layer at 8 mm | n = 1 | n = 2 | n = 4 | pair (1,2) | pair (2,4) | order 1,2,4 |
|---|---:|---:|---:|---:|---:|---:|---:|
| last of all, in the boss | 1.7 | +17.9 % | +5.5 % | +1.6 % | +0.2 % | 0.0 % | 1.69 |
| riser | 1.6 | +21.1 % | +6.9 % | +2.0 % | +0.9 % | -0.1 % | 1.54 |
| rib / plate, next to the boss | 1.7 | +16.5 / +14.8 % | +5.0 / +4.5 % | +1.5 / +1.3 % | +0.2 % | 0.0 % | 1.69 |
| rib, only its last 24 mm | 1.3 | +12.1 % | +2.0 % | +0.1 % | -2.3 % | -0.7 % | 2.44 |
| plate, only its last 24 mm | 1.3 | +19.8 % | +5.2 % | +1.4 % | -0.9 % | -0.3 % | 1.90 |

A part whose last cell lies at an arbitrary cut has a first-order error of its own: the center of that cell moves with the grid. Take a fixed point or a real local maximum instead. *Per cell* the fine run (n = 2) is far worse than its last time: median 15 %, 95 % of the cells below 46 %.

## 2. Extrapolation
`t = t(h) + (t(h) - t(2h)) / (2^p - 1)`. Error of the pair, worst of all contacts:

| Case, layer of the fine run | pairs | one run | p = 1.5 | **p = 1.75** | p = 2 |
|---|---:|---:|---:|---:|---:|
| plate, 2 to 4 | 13 | +2.3 to +11.5 % | -4.0 to -1.5 % | **-1.1 to -0.5 %** | -0.2 to +2.1 % |
| plate, 4 and more | 50 | +0.1 to +3.4 % | -1.3 to -0.1 % | **-0.7 to 0.0 %** | -0.3 to +0.7 % |
| cube, 1.5 to 2 | 2 | +13.8 to +30.9 % | -1.5 to -1.2 % | **+3.3 to +4.2 %** | +6.8 to +8.1 % |
| cube, 2 to 4 | 12 | +3.6 to +18.0 % | -5.2 to -0.8 % | **-1.2 to +1.4 %** | +0.2 to +3.6 % |
| cylinder | 24 | -8.4 to +18 % | -17.7 to +5.3 % | **-15.3 to +7.2 %** | -13.6 to +8.6 % |
| sphere | 21 | -13.6 to +61 % | -22.6 to +3.2 % | **-19.4 to +6.2 %** | -17.1 to +8.4 % |

**Fixed or observed order?** Three runs with the observed order gave ±0.3 % on plates and -0.8 % or better on the cube. Their main use is as a test: of 21 curved triples, 17 had an order outside 1.4 to 2.2 (0.1 to 0.9, or 2.23 to 4.0) and 4 had none. Odd numbers of voxels across the wall on the coarse grid push the order up to 2.3.

Where it holds and where it fails:

| Case | Result | Can the runs show it? |
|---|---|---|
| Plates between chills (independent reference) | one run too *short*, -6 to -9 % at 4 and -1 to -2 % at 8 voxels; pairs +0.3 to +1.8 % | regular, order near 2 |
| Bracket with chill (issue #2473) | last time regular (0.0 %); plate over the chill +4.0, -2.0, -0.6 %: sand and chill errors cancel, pair (1,2) -4.5 %, worse than the fine run | yes: no order from three runs |
| Sleeve and open top, sleeve of 1, 2, 4 voxels | regular: +12.4, +4.2, +1.2 %, order 1.50, pair +0.7 % | - |
| Scale 10/3 and 10 | regular: pairs (1,2) +0.3 and +0.4 %, parts -1.5 to +1.7 % | - |
| Half model | all bracket runs are halves; fits only if the cut is a cell face on both grids | known before |
| Round boss and riser | last time +0.1 %, **riser -4.4 %** (volume +13 % and -1 %) | yes: volumes differ; order 2.8 |
| Curved or oblique with contact resistance (#2408) | the pair goes to the *wrong* limit: sphere -15.3 %, turned cube -7.6 %, cylinder -5.1 % at h = 300 (8, 16 voxels), worse than the fine run | not from two runs; from the wall area of voxels over CAD, 1.24 to 1.55 |
| the same with h divided by the area ratio (published data) | turned cube +1.0 %, sphere +0.4 %, cylinder +3.6 % (its volume is +3.5 %) | a fix of #2408 would make pairs usable |
| Walls that miss the grid | bracket x 1.1: fine run -2.0 %, pair (2,4) **-4.4 %**, parts to -8.8 %; plates below | only in part |

Plates of 20 mm placed anywhere on the grid (independent reference, h = 800):

| Fine voxels per wall | places | one run | pair | pair, each time x (true / voxel wall)^1.5 |
|---|---:|---:|---:|---:|
| 4 to 6 | 160 | -22.6 to +41.5 % | -62.9 to +52.4 % | -7.5 to +5.4 % |
| 8 to 12 | 160 | -9.4 to +24.5 % | -30.5 to +36.2 % | -4.5 to +4.8 % |
| 12 to 16 | 160 | -6.8 to +13.2 % | -20.5 to +21.4 % | -3.2 to +3.0 % |

| Filter, 340 places with 8 to 16 fine voxels | passes | error of the pair |
|---|---:|---:|
| none | 340 | -30.5 to +23.6 % |
| observed order of three runs within 1.4 to 2.2 | 70 | -11.4 to +6.9 % |
| both grids have the same volume | 140 | -11.4 to +8.1 % |
| **both grids have the volume of the CAD body within 1 %** | 100 | **-1.4 to -0.7 %** |

**So no comparison of the runs with each other is enough:** both grids can make the wall wrong by the same share, and all looks regular. The CAD volume finds it, but it must be compared *per wall or part*; a total can cancel. The exponent 1.5 in the last column of the first table was chosen once, not fitted, and lies between contact and sand control (1 and 2); it is an option for partner A, not a proposal.

**Which results can be extrapolated?** (Pair (1,2) = 8 and 4 mm on the square bracket, against (3,6).)

| Result | Fine run alone | Pair | Verdict |
|---|---|---|---|
| solidification time per 2h cell, with the mean of its 8 children | median 15 %, 95 %: 46 % | median 0.4 %, 95 %: 5.9 %, max 24 % | **useful**; inside max 1.3 %, on a face 4.4 %, edges and corners 24 % |
| the same, round bracket / chill (reference is (2,4)) | 13 / 15 %; 46 / 47 % | 0.4 / 0.8 %; 9.0 / 10.5 %, max 22 / 23 % | useful; 6 % of the round cells have a missing child |
| thermocouples, largest difference | 22 to 40 K, sand 69 K | 18 to 32 K, sand 66 K | **no**: curves shift in time |
| Niyama per 8 mm cell | median 8 %, 95 %: 22 % | median 2 %, 95 %: 10 %, **max 39 %** (chill 96 %) | **no**: cells switch sides of a threshold, 5 % before and 2 % after |
| isolated liquid regions | one region on every grid; starts at 257, 226, 215, 213 s, volume 13.8, 11.5, 11.6, 11.7 cm3 | - | take from the fine run; compare the number |

## 3. Run time for a stated accuracy (last solidification time)
`steps = t / (6481 s/m2 h^2)` (matches the runs), sand 40 mm growing with sqrt(t), 30 and 10 ns per cell update, 10 output times. Errors are those of the square bracket, **so all walls fit the grid**. Pairs carry a margin of 1 % and are never coarser than 2 voxels in the thinnest wall at 2h; that floor sets every pair below. Whole castings, not halves.

| Casting (limit of the time) | Accuracy | Runs | h, mm | Cells, M | Metal | Steps | 1 thread | 4 threads | GB | Speed-up | 4 threads with it |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| small, 120 mm, walls 16 to 24 mm (248 s) | 2 % | one | 2.2 | 0.60 | 7 % | 7 702 | 2.3 min | 46 s | 0.1 | | |
| | 2, 5, 10 % | pair | 4.0 | 0.10 | 7 % | 2 391 | 8 s | 3 s | <0.1 | | |
| | 5 / 10 % | one | 3.8 / 5.7 | 0.12 / 0.04 | 7 % | 2 664 / 1 177 | 10 / 1 s | 3 / <1 s | <0.1 | | |
| medium, 400 mm, walls 53 to 80 mm (2 471 s) | 2 % | one | 6.8 | 0.74 | 8 % | 8 342 | 3.1 min | 1.0 min | 0.2 | | |
| | 2, 5, 10 % | pair | 13.3 | 0.10 | 8 % | 2 144 | 6 s | 2 s | <0.1 | | |
| | 5 / 10 % | one | 11.3 / 17.1 | 0.16 / 0.05 | 8 % | 2 967 / 1 304 | 14 / 2 s | 5 / <1 s | <0.1 | | |
| medium, 400 mm, walls 16 to 24 mm (337 s) | 2 % | one | 2.2 | 5.34 | 6 % | 10 476 | 28 min | 9.3 min | 1.3 | | |
| | 2, 5, 10 % | pair | 4.0 | 0.92 | 6 % | 3 252 | 1.5 min | 31 s | 0.2 | | |
| | 5 / 10 % | one | 3.8 / 5.7 | 1.09 / 0.32 | 6 % | 3 624 / 1 600 | 2.0 min / 15 s | 39 / 5 s | 0.3 / 0.1 | | |
| large, 1200 mm, walls 160 to 240 mm (21 465 s) | 2 % | one | 19.6 | 0.80 | 8 % | 8 605 | 3.5 min | 1.2 min | 0.2 | | |
| | 2, 5, 10 % | pair | 40.0 | 0.09 | 8 % | 2 070 | 6 s | 2 s | <0.1 | | |
| | 5 / 10 % | one | 33.1 / 49.5 | 0.17 / 0.05 | 8 % | 3 020 / 1 350 | 15 / 2 s | 5 / <1 s | <0.1 | | |
| **large, 1200 mm, walls 16 to 24 mm (325 s)** | 2 % | one | 2.2 | **67.8** | 4 % | 10 081 | **5.7 h** | **1.9 h** | 15.9 | | |
| | 2, 5, 10 % | pair | 4.0 | 11.7 | 4 % | 3 129 | 19 min | 6.3 min | 2.8 | | |
| | 5 / 10 % | one | 3.8 / 5.7 | 13.8 / 4.0 | 4 % | 3 487 / 1 540 | 24 / 3.1 min | 8.0 / 1.0 min | 3.2 / 1.0 | | |

- **Size does not cost, thin walls do.** With scaled walls a casting of 1200 mm costs what one of 120 mm costs.
- For 10 % one run is cheaper than the pair at its floor. For every *part* within 2 % (`cost`, second table) one run needs h = 2.0 mm on thin walls (3.3 h on four threads for the large one) and a pair 2.4 mm (1.5 h).
- The thin-walled rows take the errors of the small casting. The times were measured at 8 and 4 mm (medium), 8 mm (large).
- Walls that miss the grid, curved walls with a contact resistance and fine details are **not** in this table.

## 4. Recommendation
1. **First, before any extrapolation: report the fit.** Thickness of each wall in voxels over its true thickness, and wall area over CAD area. A volume per body is not enough (review). It is known before the run and explains the largest errors seen here.
2. **Then a pair behind one button** ("check the grid": 2h, then h), about 3 % more work. Show both times, the extrapolated last time and per-cell times on the 2h grid. Even where the limit is refused, the difference helps. A hint alone ("compare two voxel sizes") exists today and leaves the user with the case where two wrong runs agree.
3. **Refuse the extrapolated value** if a wall differs by more than 0.5 % in thickness from the CAD body on either grid, if the two grids do not nest (2h cell = 8 cells, cut and top on faces), or if the coarse wall has less than 2 voxels (4 in a compact body). **Warn** for a wall area more than about 5 % too large with a contact resistance (#2408), for a chill (ask for a third run), for a layer below 2 in the fine run, and with three runs for an order outside 1.4 to 2.2. The limits of 5 % and 2 voxels are judgment, not measured thresholds.
4. **Never extrapolate** curves, Niyama, gradients or liquid regions. Show them from the fine run.
5. **Result file:** the fine run unchanged; the 2h run's provenance, voxel size and time fields; order used and whether assumed or observed; extrapolated last time and 2h field under names of their own; the fit numbers and the reasons for a refusal. Nothing in `UpdateStep`, `solver.py` or the observers changes. Size: a driver of about 200 lines, plus result file and app. Risk: low for the numbers, medium for the wording, because an extrapolated number looks more certain than it is.

**Decisions for partner A:** (a) may an extrapolated time be shown as a result, or only as an error estimate; (b) fixed order 1.75 for all materials (only one alloy and sand were extrapolated here); (c) the limits in 3; (d) correcting the contact by the area ratio (#2408); (e) correcting a wall that misses the grid by its volume, or moving the grid to the walls instead.

**Not tested:** other sands and alloys for the pair, oblique walls in a bracket, thin sleeves below one voxel, the unscaled bracket of `cases.py` at 1 mm, a finer reference than n = 6. No run time here is a benchmark: the machine was shared.

## Commands
```
uv run --no-sync python tools/solid_speed/extrapolate_fit.py
uv run --no-sync python tools/solid_speed/extrapolate_runs.py DIR square:1 square:2 square:3 square:4 square:6 ...
uv run --no-sync python tools/solid_speed/extrapolate_report.py bodies | needed | misfit-plate | detect | chill-plate
uv run --no-sync python tools/solid_speed/extrapolate_report.py parts | cells | curves | niyama | cost DIR
```
Names: square, round, chill, copper, sleeve, misfit, fit11, medium, large (n = 1 to 4, copper 1 and 2, large without 3), medium-thin (1, 2), large-thin (1).
