# Time and memory of the hot spot / feeding zone step

Measurement of `tools/bench_hot_spots.py`: `mrfoundry.workflow.analyze_hot_spots` (`find_hot_spots` + `zone_moduli`)
on generated models, natively on Windows. It checks the cost that ADR 0011 (proposed) states for the step and
the figures of the review of #179 (S3), and gives the input for a possible GUI warning before the step. This page only
reports numbers; it decides nothing. The convergence step (`hot_spot_convergence`) and the feeding routes are measured in the section
"Convergence step h vs h/2 and feeding routes (G2)" below.

## How to read it

- **What is timed.** Only `analyze_hot_spots`, with the distance-field analysis (`analyze_casting_model`) already
  in memory. `total_s` is the whole call; the split is `find_hot_spots` / `zone_moduli` (`timings_s` of the result).
- **Memory.** `peak +MiB` is the highest working set of the process during the step minus its working set just before
  the step (grid, distance field and mesh already loaded). The parent process polls the child's working set every 5 ms
  from outside (`GetProcessMemoryInfo`), so a short spike between two polls would be missed: values are lower bounds.
  It is the working set (RSS), not tracemalloc, so it includes native buffers. `B/voxel` is `peak +MiB` over the
  inside voxels, `B/cell` over all grid cells.
- Each case is a fresh process, one model, 3 runs of the step in it. Cells are `median [min-max]` for time; the memory of
  the 3 runs differed by under 3 %.
- Models are generated, nothing is committed (rule 7). Sizes are set by the spacing so that the solid holds about the
  target number of inside voxels; the real count is in the table.
  - `block`: axis-aligned box 200 x 150 x 100 mm (one maximum, flat ridge).
  - `tilted_plate`: box 240 x 240 x 80 mm rotated 23 deg about x and 31 deg about y (the ADR names a tilted plate as the
    worst case for spurious maxima).
  - `tilted_cylinder`: cylinder of radius 50 mm and length 200 mm, 128 sections, same rotation.
  - The dimensions are bench values, not castings. `max.` is the number of regional maxima found (before the
    prominence threshold); every case ended with a single zone and hot spot.

## Machine and conditions

- Windows 11 Home 10.0.26300, AMD Ryzen 5 4600H (6 cores), 16 GB RAM (15.4 GB visible). Python 3.13.18,
  NumPy 2.5.5, SciPy 1.18.1, repository at 4418255 (`origin/main`, 2026-12-07).
- **The machine was loaded** by other agents: 16 to 26 `python.exe` processes were running at the start of every case,
  16 to 22 of them running pytest, free physical memory 2.1 to 3.8 GB. The `load` column gives the reading at the start
  of each case. Timings are therefore **indicative** (the 3-run ranges are the honest statement); the memory figures
  are far less sensitive to load. The wait for fewer pytest runs was not possible in the time available.
- Cap: the child was killed when its whole working set passed 2.0 GB (`--limit-gb 2.0`), so that the shared machine was
  not starved.

## Result

Time in seconds, median [min-max] of 3 runs, memory in MiB.

| Shape | Inside voxels | Cells | Max. | Total s | find_hot_spots s | zone_moduli s | Peak +MiB | B/voxel | B/cell | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---|
| block | 1 021 650 | 1 086 264 | 1 | 0.87 [0.83-0.89] | 0.52 | 0.34 | 137 | 140 | 132 | 22 / 20, 2384 |
| block | 3 000 000 | 3 131 808 | 1 | 1.80 [1.74-2.12] | 1.18 | 0.64 | 296 | 103 | 99 | 22 / 18, 2722 |
| block | 10 091 250 | 10 385 704 | 1 | 5.66 [5.62-5.71] | 4.17 | 1.50 | 700 | 73 | 71 | 22 / 20, 2137 |
| tilted_plate | 1 009 714 | 4 468 156 | 157 | 2.13 [2.08-2.30] | 1.65 | 0.47 | 220 | 228 | 52 | 22 / 20, 2298 |
| tilted_plate | 3 023 973 | 13 238 784 | 51 | 5.75 [5.34-6.15] | 4.57 | 1.16 | 509 | 176 | 40 | 21 / 18, 3796 |
| tilted_plate | 5 023 517 | 21 917 348 | 2 015 | 12.50 [11.87-12.83] | 10.84 | 1.64 | 752 | 157 | 36 | 22 / 20, 2635 |
| tilted_cylinder | 1 010 137 | 4 553 440 | 27 | 4.42 [3.60-4.55] | 2.02 | 2.38 | 570 | 592 | 131 | 22 / 20, 2270 |
| tilted_cylinder | 3 023 308 | 13 476 650 | 44 | 8.55 [7.67-12.04] | 5.72 | 2.49 | 682 | 237 | 53 | 22 / 18, 3500 |
| tilted_cylinder | 5 037 498 | 22 365 200 | 47 | 9.65 [9.65-9.82] | 7.17 | 2.46 | 828 | 172 | 39 | 20 / 18, 3064 |

Peak +MiB is the median of 3 runs; the three runs agreed within 3 % (for example block 1.0e6: 133, 137, 137).

### Not run (skipped, not failed)

Each of these ended because the working set passed 2.0 GB **before the step started** (in the grid generation and
distance field of `analyze_casting_model`, which are not the subject here), so the step itself was not measured:

| Case | Inside voxels (target) | Reason |
|---|---:|---|
| tilted_plate | 1e7 (about 4.5e7 cells) | upstream passed 2.0 GB |
| tilted_cylinder | 1e7 (about 4.5e7 cells) | upstream passed 2.0 GB |
| block | 3e7 | upstream passed 2.0 GB |

So the 3e7 size of the task was **not reached**, and 1e7 only for the block. At 1.0e7 inside voxels the whole process
peaked at about 1.0 GiB for the block (`process peak` of the child, upstream included); the largest process peak of a
completed case was 1.38 GiB (tilted_cylinder, 5.0e6).

## Comparison with ADR 0011 and with the review of #179

ADR 0011 states: about 30 B per inside voxel plus 8 B per grid cell, up to about 70 B per voxel with many spurious
maxima; 1.56e7 inside voxels take 3 to 5 s and 0.8 GB; 6.4e7 inside voxels take 18 to 20 s and 2.9 GB. The review of
#179 (S3) measured 192 B per inside voxel (NumPy allocation peak, tracemalloc, a sphere of 4.2e6 voxels, before the fixes).

What these runs show, with the caveats that the step here includes `zone_moduli` (the ADR figures are for the
analysis step; the split is in the table) and that the machine was loaded:

- **Axis-aligned block (one maximum): the ADR memory figure is roughly right.** 73 B/voxel at 1.0e7 inside voxels
  (0.7 GiB), falling with size (140, 103, 73 B/voxel at 1.0e6, 3.0e6, 1.0e7) because of a fixed cost. That is about
  twice the 30 + 8 B of the ADR text and just above its 70 B ceiling. ADR's 0.8 GB at 1.56e7 was not run; the block
  at 1.0e7 needs 0.70 GiB, so the 1.56e7 figure is plausible but **not measured**.
- **Tilted shapes (many maxima): the review's S3 magnitude holds, the ADR's 70 B ceiling does not.** 157 to 237 B per
  inside voxel at 3e6 to 5e6 voxels (176 and 157 for the plate, 237 and 172 for the cylinder), against 192 in S3. Per
  grid cell it is 36 to 53 B. These shapes have bounding boxes much larger than their volume (cells 4 to 5 times the
  inside voxels); even with the ADR's 8 B per cell added (30 + 8 x 4.4 = 65 B per voxel) the measured values are
  two to three times higher.
- **Time: not confirmed.** The ADR says 3 to 5 s at 1.56e7; the block took 5.7 s already at 1.0e7 and the tilted plate
  12.5 s at 5.0e6, where `find_hot_spots` alone took 10.8 s. The time grows faster than the voxel count when the
  field has many maxima (plate: 5.75 s at 3.0e6 with 51 maxima, 12.5 s at 5.0e6 with 2 015 maxima, with only 1.7 times
  more voxels). The load on the machine may add to this; the 3-run ranges of the plate are narrow (11.9-12.8 s).
- **PLAN section 4 trigger (15 to 30 s):** no completed case reached 15 s (largest 12.5 s). Whether larger tilted
  models cross it is **not measured**: they did not fit the 2 GB cap upstream.
- Verdict: the data do **not** confirm the ADR's per-voxel bound or its times for geometries with many spurious
  maxima, and do agree with review S3 for those; for the plain block the memory is near the ADR value and the time is
  higher than stated. TODO(source): the ADR's own measurement setup (machine, shape) is not documented, so a
  like-for-like comparison is not possible.

## For a GUI warning threshold

A suggestion for the humans, not a decision. The step costs time more than memory in the range reached: the model
sizes that fit (up to 1.0e7 inside voxels for a plain solid, 5e6 for tilted ones) took 5 to 13 s and under 0.85 GiB for
the step itself. If the GUI warns before running the step, the measured basis is: **5.7 to 12.5 s at or above
5e6 inside voxels (9.65 and 12.50 s for the tilted shapes at about 5e6, 5.66 s for the block at 1.0e7), and 0.7 GiB at
1.0e7 plain-block voxels**; a warning at 5e6 inside voxels would not be early on this machine.
The warning should use the inside voxel count (known before the step from the grid), not the cell count.
Memory per voxel varies between shapes by about 4x at 1.0e6 inside voxels (140 B for the block, 592 B for the tilted
cylinder) and by about 2.3x at 3.0e6 (103 to 237 B); at 5.0e6 the two tilted shapes are close (157 and 172 B), so a single B/voxel figure is not reliable; use the
highest measured value, 592 B per inside voxel (tilted cylinder at 1.0e6), if memory is the criterion; about 240 B
per inside voxel is the upper value only for 3e6 to 5e6 and would give about 231 MiB at 1.0e6, where 570 MiB was
measured. These are measured peaks polled every 5 ms, so they are lower bounds of the true peak.

## Not measured

- Real castings (not in the repository), inside voxel counts of 1.5e7 and above for tilted shapes, and 3e7 at all.
- The convergence step above 1e6 inside voxels at h for the tilted shapes and above 3e6 for the block, and
  the feeding routes on larger zone counts (see the G2 section for what was measured).
- The peak between two polls (5 ms); a native spike shorter than that would be missed.
- An unloaded machine.

## Reproduce

```
uv run python tools/bench_hot_spots.py --shape block --voxels 1e6 3e6 1e7 --out result.json
uv run python tools/bench_hot_spots.py --shape tilted_plate tilted_cylinder --voxels 1e6 3e6 5e6 --out result.json
```

Each case runs in a fresh process; check the free memory and the number of running pytest processes first. A case is
aborted at `--limit-gb` (default 2.0) working set.

## Convergence step h vs h/2 and feeding routes (G2)

Measurement of `tools/bench_hot_spots.py --step convergence` (`mrfoundry.analysis.hot_spot_convergence`, the call
behind the on-demand background job) and `--step routes` (`mrfoundry.analysis.feeding_routes`). The figures of the
sections above are unchanged. This section reports numbers only; it states no conclusion and no threshold.

- **What is timed (`convergence`).** The whole call from the surface mesh: the grids and distance fields at h and at h/2
  (h/2 holds about eight times as many voxels), `find_hot_spots` on both, and the comparison. Nothing is built upstream,
  so `peak +MiB` (working set during the call minus the working set just before it, mesh only) includes both grids
  and both fields. The target voxel count sets h, the coarse grid; the table gives the real counts at h and h/2.
  Memory is read as in the section above (polled every 5 ms, a lower bound). Each case is a fresh process with 3 runs;
  time is `median [min-max]`, memory the median of 3.
- Shapes and dimensions as above. Windows 11 Home 10.0.26300, AMD Ryzen 5 4600H, 16 GB RAM, Python 3.13.18, NumPy 2.5.5,
  SciPy 1.18.1. The first four convergence rows were measured with the repository at 9a54679 (`origin/main` when the
  work began) plus the `--step` option; the rows added later (convergence tilted_plate 3e5 and 1e6, tilted_cylinder,
  block 3e6, and all `routes` rows) with `origin/main` at d894121 plus the same `--step` option. Cap
  `--limit-gb 2.0` working set; a case starts only with at least 3 GB free (`--min-free-gb 3`, else skipped).
- **Machine load.** Shared with other agents; the last column gives, at the start of each case, the `python.exe`
  processes, those of them running pytest, and the free physical memory (read by the tool itself). Timings are indicative.

### Result: `--step convergence`

| Shape | Inside voxels at h | Inside voxels at h/2 | Cells at h/2 | Hot spots at h / h/2 (matched) | Total s | Peak +MiB | Process peak MiB | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---:|---|---|---:|---:|---|
| block | 105 105 | 813 345 | 868 923 | 1 / 1 (1) | 0.61 [0.59-0.66] | 42 | 147 | 4 / 2, 3326 |
| block | 305 970 | 2 421 720 | 2 536 120 | 1 / 1 (1) | 1.56 [1.53-1.67] | 140 | 244 | 4 / 2, 3335 |
| block | 1 021 650 | 8 076 178 | 8 330 280 | 1 / 1 (1) | 4.41 [4.39-4.80] | 475 | 580 | 4 / 2, 3067 |
| block | 3 000 000 | 24 000 000 | 24 523 608 | 1 / 1 (1) | 14.82 [14.55-15.83] | 1442 | 1547 | 8 / 4, 5001 |
| tilted_plate | 102 383 | 807 648 | 3 586 440 | 1 / 1 (1) | 2.12 [1.94-2.67] | 114 | 210 | 4 / 2, 2967 |
| tilted_plate | 304 249 | 2 404 430 | 10 542 945 | 1 / 1 (1) | 5.65 [5.55-5.88] | 268 | 368 | 4 / 2, 6253 |
| tilted_plate | 1 009 714 | 8 052 394 | 34 997 832 | 1 / 1 (1) | 20.37 [18.67-25.30] | 896 | 1012 | 6 / 4, 5319 |
| tilted_cylinder | 101 913 | 809 839 | 3 660 036 | 1 / 1 (1) | 1.98 [1.91-2.00] | 185 | 286 | 8 / 4, 4632 |
| tilted_cylinder | 306 621 | 2 420 132 | 10 808 685 | 1 / 1 (1) | 4.94 [4.78-5.32] | 431 | 537 | 6 / 4, 5512 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 35 535 700 | 1 / 1 (1) | 18.39 [16.19-24.02] | 1064 | 1170 | 6 / 4, 5402 |

No case produced a warning. Peak +MiB of the three runs: block 1e5 42, 51, 42; 3e5 140, 141, 137; 1e6 477, 475, 471;
3e6 1442, 1449, 1433; tilted_plate 1e5 115, 114, 109; 3e5 273, 268, 267; 1e6 896, 887, 906; tilted_cylinder 1e5 184, 185,
190; 3e5 440, 431, 428; 1e6 1064, 1064, 1060. No case was skipped by the 3 GB gate or aborted at the 2.0 GB cap; the
largest process peak was 1547 MiB (block 3e6).

### Result: `--step routes`

`feeding_routes` called on the hot spots of one untimed `analyze_hot_spots`, with the first zone as the only riser
zone (the tool's method). The step's input (grid, distance field, hot spots, zones) is built before the timer and is not
part of the time. In every case `analyze_hot_spots` returned 1 zone, so the call returned 0 routes and 0 unfed zones.

| Shape | Inside voxels | Cells | Zones | Routes / unfed zones | Total (microseconds) | Peak +MiB | Process peak MiB | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---:|---|---|---:|---:|---|
| block 1e6 | 1 021 650 | 1 086 264 | 1 | 0 / 0 | 107 [75-135] | 0 | 255 | 10 / 8, 5539 |
| block 3e6 | 3 000 000 | 3 131 808 | 1 | 0 / 0 | 86 [80-226] | 0 | 454 | 10 / 8, 5503 |
| tilted_plate 1e6 | 1 009 714 | 4 468 156 | 1 | 0 / 0 | 92 [77-107] | 0 | 409 | 10 / 8, 5361 |
| tilted_plate 3e6 | 3 023 973 | 13 238 784 | 1 | 0 / 0 | 87 [83-92] | 0 | 874 | 12 / 8, 5451 |
| tilted_cylinder 1e6 | 1 010 137 | 4 553 440 | 1 | 0 / 0 | 79 [62-132] | 0 | 753 | 10 / 8, 5490 |
| tilted_cylinder 3e6 | 3 023 308 | 13 476 650 | 1 | 0 / 0 | 96 [93-106] | 0 | 1052 | 10 / 8, 5499 |

Peak +MiB is 0 in all 18 runs (no change in working set seen at the 5 ms poll during a call of about 0.1 ms).
Process peak MiB is the whole child process, dominated by the untimed input build.

### Result: `--step routes` and `--step zones` on `bulbs_row` (several zones)

The single-zone shapes above give no route. The shape `bulbs_row` (added to the tool) is a row along x of five boxes:
cubes of 100, 70 and 50 mm joined by 20 mm x 20 mm bars (100 mm, 70 mm and 50 mm long; 390 mm in total), built with
`mrfoundry.geometry.t0.boxes_union_mesh`. The geometry is fixed in millimeters; the target voxel count sets the voxel
edge, so the zones grow in voxels with the target. `analyze_hot_spots` returned 3 zones in every case. The riser zone is
`zones[0]`, the largest zone, the end bulb at x = 0 (the tool's method); the other two zones are then fed through the
bars, giving 2 routes and 0 unfed zones. The input of `routes` is built before the timer. The `zones` rows are the
same shape and sizes, for context. Measured with `origin/main` at f41b455 plus the `bulbs_row` shape, same machine
and settings as above (3 runs, `--limit-gb 2.0`, `--min-free-gb 3`; no case skipped or aborted).

| Step | Inside voxels | Cells | Zones | Routes / unfed | Total (ms) | Peak +MiB | Process peak MiB | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---:|---|---|---:|---:|---|
| routes | 105 197 | 293 991 | 3 | 2 / 0 | 11.6 [11.5-14.9] | 0 | 149 | 8 / 4, 6304 |
| routes | 307 187 | 852 109 | 3 | 2 / 0 | 27.4 [26.5-29.2] | 0 | 220 | 8 / 4, 6195 |
| routes | 1 007 763 | 2 701 061 | 3 | 2 / 0 | 56.0 [52.2-60.3] | 0 | 388 | 8 / 4, 6116 |
| routes | 3 001 744 | 7 903 210 | 3 | 2 / 0 | 158.6 [103.7-171.9] | 0 | 772 | 6 / 4, 6146 |
| zones | 105 197 | 293 991 | 3 | | 156.2 [155.7-161.9] | 40 | 150 | 8 / 4, 6129 |
| zones | 307 187 | 852 109 | 3 | | 384.9 [369.2-390.7] | 97 | 219 | 6 / 4, 6198 |
| zones | 1 007 763 | 2 701 061 | 3 | | 1040.8 [1007.8-1064.0] | 233 | 388 | 8 / 4, 6129 |
| zones | 3 001 744 | 7 903 210 | 3 | | 2624.2 [2597.1-2624.5] | 511 | 772 | 6 / 4, 6132 |

Stages of `zones` (ms, median): `find_hot_spots` 56.8, 168.9, 492.2, 1485.7 and zone moduli 97.1, 212.5, 542.4, 1129.0
for the four sizes; regional maxima 3 in every case. Peak +MiB of the three `zones` runs: 39, 44, 40; 94, 97, 99; 233,
236, 227; 507, 513, 511. For `routes` the working set rose by at most 1 MiB in the first run of each case and was 0 in
the others (5 ms poll; the call lasts 10 to 170 ms).

### Not run

None: every case listed as not run in the earlier version of this section has now been run. No case was skipped by the
tool's gate or aborted at the cap.

### Reproduce

```
uv run python tools/bench_hot_spots.py --step convergence --shape block tilted_plate --voxels 1e5 3e5 1e6 --min-free-gb 3 --out result.json
uv run python tools/bench_hot_spots.py --step convergence --shape tilted_cylinder --voxels 1e5 3e5 1e6 --min-free-gb 3 --out result.json
uv run python tools/bench_hot_spots.py --step convergence --shape block --voxels 3e6 --min-free-gb 3 --out result.json
uv run python tools/bench_hot_spots.py --step routes --shape block tilted_plate tilted_cylinder --voxels 1e6 3e6 --min-free-gb 3 --out result.json
uv run python tools/bench_hot_spots.py --step routes --shape bulbs_row --voxels 1e5 3e5 1e6 3e6 --limit-gb 2.0 --min-free-gb 3 --out result.json
uv run python tools/bench_hot_spots.py --step zones --shape bulbs_row --voxels 1e5 3e5 1e6 3e6 --limit-gb 2.0 --min-free-gb 3 --out result.json
```
