# Time and memory of the hot spot / feeding zone step

Measurement of `tools/bench_hot_spots.py`: `mrfoundry.workflow.analyze_hot_spots` (`find_hot_spots` + `zone_moduli`)
on generated models, natively on Windows or in a Linux container; each section names its machine. It checks the cost that ADR 0011 (proposed) states for the step and
the figures of the review of #179 (S3), and gives the input for a possible GUI warning before the step. This page only
reports numbers; it decides nothing. The convergence step (`hot_spot_convergence`) and the feeding routes are measured
in their own section below.

## Times of the step after #2977 and #2982 (2026-12-29)

Three changes made the hot spot step faster on models with many triangles: shells found once (#2974), exact volume
fractions (#2977), and a mesh that keeps its shells on the way to the child process (#2982). The range in the question of the window for the step now comes
from this section, and so does the range of the step in one process. The ranges of the convergence check stay those of the
sections below: with up to 8 332 triangles, as in their rows, it did not become measurably faster.

**Results in short**

- **Step in the window: 2.9 to 35.9 s**, by the rule of the section "Times of the window (2026-12-28)", on the same nine
  rows (block, 5 069 638 voxels; plate with 1 290 432 triangles). It was 4.0 to 100.4 s.
- **Step in one process: 2.0 to 27.3 s** (block, 5 041 316 voxels; the finely divided plate), on the rows of the
  table "Step in one process". It was 2.5 to 81.6 s. The plate took longer, 34.0 s, in one process with the project file of the window
  (table "Step in the window"); why was not examined.
- Not all of that comes from the code. This computer is faster: with the code from before the changes it needed 17 to
  22 % less time than the one of "Times of the window", in all six rows of the table "Before and after".
- On this computer alone the code brought the finely divided plate from 83 to 37 s, and the plate as STEP from 24 to 22 s.
  The block and the housing changed by about 5 %, close to the spread of the runs.
- **Check of the finely divided plate in one process: 30.4 s**, against 46.5 s on the older computer (638 611 voxels at h
  there, 629 900 here). That is more than the faster computer explains, so the code probably helps there too. It was not
  compared on one computer, and the plate is in no range.

The time ranges that the app gives, and where each was measured (all: Linux container, Intel Xeon, 4 cores):

| Range | Where it is shown | Seconds | Day | Processor |
|---|---|---:|---|---|
| step, window | question before "Find hot spots" | 2.9 to 35.9 | 2026-12-29 | 2.30 GHz |
| check, window | question before "Check convergence (h/2)" | 6.3 to 52.3 | 2026-12-28 | 2.10 GHz |
| check, one process | `mrf hot-spots --convergence` | 5.0 to 41.4 | 2026-12-25 | 2.10 GHz |
| step, one process | not shown | 2.0 to 27.3 | 2026-12-29 | 2.30 GHz |

**How.** The scripts, models and commands are those of "Times of the window (2026-12-28)" and of "Box and metal
(2026-12-25)", 3 runs per row, one measurement at a time. During the first two rounds in the window files were read and
edited and a few short programs ran. For the comparison both versions ran in turn, three rounds, on the
same project files; short `git` and GitHub commands ran during it.

**Machine:** Linux container, Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon at 2.30 GHz (2.10 GHz in the sections below), 4 cores. Code:
main at c24a9a9c; "before" is main at 40a66e8a. Other changes lie
between the two as well. Raw data: [`data/step-times-2026-12-29/`](data/step-times-2026-12-29/).

Before and after on this computer, in the window, median (runs) in s:

| Job | Model | Triangles | Before | After |
|---|---|---:|---|---|
| step | block, 5 x 10^6 cells | 12 | 3.21 (3.31, 3.11, 3.21) | 3.06 (2.95, 3.06, 3.17) |
| step | plate, 80 bosses, STEP, 47 x 10^6 cells | 8 332 | 24.04 (24.47, 23.76, 24.04) | 21.89 (21.89, 21.50, 22.84) |
| step | plate, 80 bosses, STL, 47 x 10^6 cells | 1 290 432 | 82.55 (84.54, 76.88, 82.55) | 37.47 (36.71, 37.59, 37.47) |
| step | housing_turned, 81 x 10^6 cells | 1 238 | 30.17 (30.94, 29.92, 30.17) | 28.68 (28.07, 28.68, 28.77) |
| check, 4 threads | block, 1.0 x 10^6 voxels at h | 12 | 5.26 (5.37, 5.21, 5.26) | 5.21 (5.00, 5.21, 5.24) |
| check, 1 thread | plate, 80 bosses, STEP, 1.0 x 10^6 voxels at h | 8 332 | 41.46 (41.46, 41.58, 40.59) | 41.59 (40.90, 42.85, 41.59) |

Step in the window:

| Shape | Triangles | Voxels in the metal | Cells of the box | Window s, median (runs) | One process s, same project, median (runs) |
|---|---:|---:|---:|---|---|
| block | 12 | 5 069 638 | 5 256 240 | 2.92 (3.12, 2.92, 2.70) | 2.16 (2.25, 2.16, 2.00) |
| plate, 80 bosses, STL | 1 290 432 | 4 985 214 | 46 957 680 | 35.86 (37.37, 35.86, 33.54) | 34.02 (35.24, 34.02, 32.78) |
| block | 12 | 30 233 088 | 30 843 512 | 13.01 (13.37, 13.01, 12.59) | not measured |
| tilted_plate | 12 | 5 062 423 | 22 069 308 | 8.56 (9.09, 8.56, 8.40) | not measured |
| tilted_plate | 12 | 10 076 709 | 43 746 801 | 17.17 (18.28, 16.77, 17.17) | not measured |
| housing_turned | 1 238 | 1 578 820 | 42 549 834 | 16.13 (17.59, 16.12, 16.13) | not measured |
| housing_turned | 1 238 | 3 020 222 | 81 120 360 | 28.86 (30.13, 28.26, 28.86) | not measured |
| plate, 80 bosses, STEP | 8 332 | 4 971 628 | 46 957 680 | 21.31 (21.84, 21.31, 20.86) | 20.18 (20.61, 19.74, 20.18) |
| plate and 80 cylinders, 81 bodies, STL | 30 732 | 4 984 236 | 46 957 680 | 27.25 (28.23, 27.25, 26.43) | not measured |

Step in one process:

| Shape | Voxels in the metal | Cells of the box | Time s, median (runs) | Added memory MiB, median (runs) |
|---|---:|---:|---|---|
| block | 5 041 316 | 5 227 200 | 1.99 (1.99, 1.99, 1.99) | 134 (159, 134, 115) |
| block | 10 091 250 | 10 385 704 | 4.06 (4.00, 4.06, 4.06) | 350 (350, 350, 330) |
| block | 30 163 104 | 30 772 444 | 10.93 (11.06, 10.81, 10.93) | 957 (1094, 957, 956) |
| housing | 5 062 202 | 29 693 118 | 10.48 (10.38, 10.48, 10.80) | 452 (512, 438, 452) |
| housing_turned | 1 004 897 | 27 157 634 | 8.43 (8.41, 8.47, 8.43) | 394 (435, 394, 392) |
| housing_turned | 1 574 253 | 42 427 212 | 13.47 (13.56, 13.45, 13.47) | 705 (706, 705, 698) |
| housing_turned | 3 006 773 | 80 760 966 | 23.90 (23.74, 23.95, 23.90) | 1334 (1348, 1334, 1327) |
| plate_80_bosses | 5 015 329 | 47 368 776 | 19.46 (19.46, 19.38, 19.71) | 805 (820, 805, 794) |
| plate_80_bosses_fine | 5 029 102 | 47 368 776 | 27.26 (27.50, 27.26, 26.99) | 566 (708, 553, 566) |
| tilted_plate | 5 023 517 | 21 917 348 | 6.89 (7.21, 6.89, 6.75) | 372 (420, 372, 361) |
| tilted_plate | 10 022 951 | 43 506 960 | 13.99 (14.00, 13.99, 13.90) | 830 (830, 840, 822) |
| tilted_cylinder | 5 037 498 | 22 365 200 | 6.37 (6.37, 6.22, 6.42) | 375 (414, 375, 371) |
| tilted_cylinder | 10 033 651 | 44 351 142 | 12.18 (12.18, 12.53, 12.14) | 798 (798, 787, 798) |

- No run is above the memory estimate of the section "Box and metal (2026-12-25)", neither here nor in the rows of the check.
- The convergence check was measured too; its rows are in the raw data. In the window it took 5.05 to 41.68 s on the rows of its range, against
  6.31 to 52.32 s. The comparison shows that this is the computer, so the question keeps the longer times.
- **Not measured:** Windows, the window with the 3D view, real castings.

## The window and its child process (2026-12-28)

Since #2780 the window runs the hot spot step and the convergence check in a child process. The child has its own Python
and libraries, and its own copy of the mesh and of the distance field or the grids. The section below measures the job
inside one process, so its estimates left that out (#2892). The question of the window now takes its memory from this
section, its time for the check from the next one and its time for the step from the section above. `mrf hot-spots --convergence` runs the check in its own process and keeps the estimate of the section below.

**Results in short**

- Estimate for the window and its child together: **step 164 MiB + 36 B per cell of the box + 19 B per voxel in the
  metal; check 149 MiB + 338 B per cell + 461 B per voxel**, both counted at h. No run here is above it. The estimate is
  1.10 to 1.43 times the largest run of a row; another run or computer can need more.
- About 150 MiB of it is there for any model: the row "block, very coarse" has 8 505 cells.
- The estimate for one process is below the measured sum in 9 of the 10 rows of the step and in 7 of the 9 of the check.

**What is measured and what is calculated.** Measured: "Added memory" and the times. Calculated: both estimates, from the
two counts. The three figures of each job have the smallest sum of relative excess for which no run of a row is above the
estimate (`fit_window.py.txt`): 148.3 MiB, 32.43 and 17.27 B for the step, and 135.4 MiB, 306.68 and 418.94 B for the
check. The app adds 10 % and rounds up, as in the section below.

**How.** The real window, offscreen and without the 3D view, opened a project, showed its stored analysis and ran the job
(`bench_window.py.txt`). A second process read the resident memory of the window and of all its child processes every
10 ms. "Added" is the highest sum during the job minus the sum just before it. Shared libraries count once per process, and
a peak shorter than 10 ms can be missed. The `child_...` fields of the raw data count every process below the window. With
a STEP model that includes the STEP reader, which stays alive after the project was opened; it is in the sum before the
job too, so it is not in "Added". A process that was forked and has not started its own program yet is left out:
for a moment it shares all pages of the window. A first round without this rule counted the window twice in 2 of its 33
runs; that round was thrown away and every row measured again.

**Machine:** as in the section below, with kernel 6.18.44 and `main` at 258e1f5f; 4 threads. 3 runs per row, each in a new
window, one at a time; files were read and edited during the runs. All models are invented: `block`, `tilted_plate` and
`housing_turned` are those of the section below, and the plates with bosses or cylinders those of #2892. Raw data, scripts
and spacings: [`data/window-and-child-2026-12-28/`](data/window-and-child-2026-12-28/).

Hot spot step ("Find hot spots"):

| Shape | Triangles | Voxels in the metal | Cells of the box | Time s, median | Added memory MiB, median (runs) | Estimate of the window MiB | Estimate of one process MiB |
|---|---:|---:|---:|---:|---|---:|---:|
| block, very coarse | 12 | 6 175 | 8 505 | 0.7 | 149 (148, 149, 149) | 164 | 0 |
| block | 12 | 5 069 638 | 5 256 240 | 3.6 | 385 (385, 393, 384) | 436 | 293 |
| block | 12 | 30 233 088 | 30 843 512 | 16.8 | 1600 (1600, 1600, 1591) | 1771 | 1740 |
| tilted_plate | 12 | 5 062 423 | 22 069 308 | 10.4 | 785 (785, 778, 796) | 1013 | 582 |
| tilted_plate | 12 | 10 076 709 | 43 746 801 | 20.6 | 1326 (1326, 1343, 1323) | 1849 | 1155 |
| housing_turned | 1 238 | 1 578 820 | 42 549 834 | 20.8 | 1244 (1244, 1244, 1242) | 1653 | 794 |
| housing_turned | 1 238 | 3 020 222 | 81 120 360 | 36.7 | 2283 (2283, 2286, 2280) | 3004 | 1513 |
| plate, 80 bosses, STEP | 8 332 | 4 971 628 | 46 957 680 | 27.4 | 1303 (1303, 1308, 1294) | 1866 | 1005 |
| plate, 80 bosses, STL | 1 290 432 | 4 985 214 | 46 957 680 | 91.8 | 1468 (1486, 1468, 1446) | 1866 | 1006 |
| plate and 80 cylinders, 81 bodies, STL | 30 732 | 4 984 236 | 46 957 680 | 31.5 | 1681 (1680, 1682, 1681) | 1866 | 1006 |

Convergence check ("Check convergence (h/2)"), after the step in the same window:

| Shape | Triangles | Voxels in the metal at h | Cells of the box at h | Time s, median | Added memory MiB, median (runs) | Estimate of the window MiB | Estimate of one process MiB |
|---|---:|---:|---:|---:|---|---:|---:|
| block, very coarse | 12 | 6 175 | 8 505 | 0.9 | 140 (140, 140, 139) | 154 | 5 |
| block | 12 | 635 460 | 682 682 | 4.2 | 588 (589, 579, 588) | 648 | 492 |
| block | 12 | 1 029 000 | 1 093 968 | 5.9 | 794 (795, 786, 794) | 954 | 794 |
| block | 12 | 3 000 000 | 3 131 808 | 15.2 | 1801 (1819, 1801, 1795) | 2477 | 2300 |
| tilted_plate | 12 | 1 022 183 | 4 524 760 | 16.4 | 1568 (1568, 1572, 1539) | 2057 | 1608 |
| housing_turned | 1 238 | 305 706 | 8 344 314 | 30.5 | 2696 (2698, 2696, 2672) | 2973 | 2148 |
| plate, 12 bosses, STL | 193 728 | 1 011 040 | 8 273 265 | 36.4 | 2738 (2741, 2738, 2722) | 3260 | 2496 |
| plate and 12 cylinders, 13 bodies, STL | 6 156 | 1 010 964 | 8 273 265 | 38.9 | 2641 (2629, 2661, 2641) | 3260 | 2496 |
| plate, 80 bosses, STEP | 8 332 | 1 017 165 | 9 726 600 | 46.9 | 3056 (3075, 3056, 3027) | 3731 | 2846 |

**The figures of #2892**, measured the day before on 482bd1e5 and read every 20 ms. The estimates of the window cover
these too:

| Model | Job | Voxels in the metal | Cells of the box | Added memory MiB, median (smallest to largest) | Estimate of the window MiB |
|---|---|---:|---:|---|---:|
| plate, 80 bosses, STEP | step | 4 971 628 | 46 957 680 | 1306 (1302 to 1319) | 1866 |
| plate, 80 bosses, STL | step | 4 985 214 | 46 957 680 | 1457 (1446 to 1487) | 1866 |
| plate and 80 cylinders, 81 bodies, STL | step | 4 984 236 | 46 957 680 | 1679 (1679 to 1682) | 1866 |
| plate, 12 bosses, STL | check | 1 011 040 | 8 273 265 | 2680 (2658 to 2688) | 3260 |
| plate and 12 cylinders, 13 bodies, STL | check | 1 010 964 | 8 273 265 | 2664 (2657 to 2669) | 3260 |

- **Time.** The range in the question before the check comes from the next section, that before the step from the section
  above.
- **More metal than measured.** For a solid block above about 3.7 x 10^7 voxels, more than any row here, the estimate of the
  window falls below that of one process, which is far above what a block adds in one process (1736 against 1101 MiB at
  3.0 x 10^7 voxels). Such a size is an extrapolation, and the question says so.
- **Not measured:** Windows, where the child starts and shares memory in another way, the window with the 3D view, real
  castings, other numbers of threads, `tilted_cylinder` and `housing`, and the check with more than 193 728 triangles.

## Times of the window (2026-12-28)

**Newer times of the step** are in the section of 2026-12-29 above; the question of the check still uses this section.

The questions of the window gave the times of a job inside one process, 2.5 to 81.6 s for the step and 5.0 to 41.4 s for
the check, but the window runs both in a child process (#2920). They now give the times of the window. `mrf hot-spots
--convergence` runs the check in its own process and keeps 5.0 to 41.4 s.

**Results in short**

- **Step: 4.0 to 100.4 s**, the smallest and the largest median of the nine rows with at least 5 x 10^6 voxels in the metal
  or 2 x 10^7 cells (block, 5 069 638 voxels; plate with 1 290 432 triangles).
- **Check: 6.3 to 52.3 s**, the same of the ten rows from 1.0 x 10^6 voxels at h with at most 8 332 triangles, on four
  threads and on one (block on four, plate with 80 bosses on one).
- The window took longer than one process in every row where both were measured: the step by 1.1 s on the block (38 %) and
  by 4.3 s on the finely divided plate (5 %), the check by 16 to 22 %.
- Two sessions differ by more than that: the finely divided plate took 91.8 s in the window in the section above and
  100.4 s here. So only a part of the step from 81.6 s to 100.4 s comes from the child process.

**What the time is.** It goes from the call that the menu entry makes, whose question the script answers at once, until the
window has taken over the result and is idle again. So it holds the start of the child and the way of the data to it and
back. The window was offscreen and without the 3D view; the time to draw the markers is not in it. The section above
measured its times in the same way, with the same script.

**How.** `bench_times.py.txt` starts the script of the section above for every run. "One process" is the same job called
directly in a new process, right after the run in the window. Only the runs in the window had a second process that read
their memory every 10 ms, so a small part of the difference can come from that. 3 rounds over the rows, one measurement at a
time. The seven rows of the step without a figure for one process were measured less than an hour after the others, on the
same machine. During the first group files were read and edited, and `ruff` and `git` ran for a moment.

**Machine:** the same kind as above (Intel Xeon at 2.10 GHz, 4 cores, kernel 6.18.44), but another session, and slower: all
nine rows of the step took longer than in the section above. Code: the branch of #2913 at 210ae320, for the seven later rows
with the new ranges of the question. The models and spacings are those of the section above. Raw data and script:
[`data/window-times-2026-12-28/`](data/window-times-2026-12-28/).

Hot spot step; it does not use the number of threads:

| Shape | Triangles | Voxels in the metal | Cells of the box | Window s, median (runs) | One process s, median (runs) |
|---|---:|---:|---:|---|---|
| block | 12 | 5 069 638 | 5 256 240 | 4.03 (4.03, 4.21, 3.99) | 2.92 (2.92, 3.00, 2.83) |
| plate, 80 bosses, STL | 1 290 432 | 4 985 214 | 46 957 680 | 100.38 (98.30, 105.55, 100.38) | 96.04 (95.12, 96.04, 96.27) |
| block | 12 | 30 233 088 | 30 843 512 | 17.31 (18.12, 17.31, 17.10) | not measured |
| tilted_plate | 12 | 5 062 423 | 22 069 308 | 11.28 (11.52, 11.28, 11.11) | not measured |
| tilted_plate | 12 | 10 076 709 | 43 746 801 | 22.24 (21.42, 22.55, 22.24) | not measured |
| housing_turned | 1 238 | 1 578 820 | 42 549 834 | 22.63 (22.09, 22.67, 22.63) | not measured |
| housing_turned | 1 238 | 3 020 222 | 81 120 360 | 38.54 (38.54, 38.36, 38.81) | not measured |
| plate, 80 bosses, STEP | 8 332 | 4 971 628 | 46 957 680 | 30.53 (30.77, 30.30, 30.53) | not measured |
| plate and 80 cylinders, 81 bodies, STL | 30 732 | 4 984 236 | 46 957 680 | 34.78 (34.78, 35.45, 34.16) | not measured |

Convergence check, after the step in the same window:

| Shape | Triangles | Voxels in the metal at h | Cells of the box at h | Threads | Window s, median (runs) | One process s, median (runs) |
|---|---:|---:|---:|---:|---|---|
| block | 12 | 1 029 000 | 1 093 968 | 4 | 6.31 (6.31, 6.01, 6.66) | 5.44 (5.62, 5.08, 5.44) |
| plate, 80 bosses, STEP | 8 332 | 1 017 165 | 9 726 600 | 4 | 48.59 (49.08, 48.36, 48.59) | 39.87 (38.95, 40.06, 39.87) |
| block | 12 | 1 029 000 | 1 093 968 | 1 | 7.14 (7.12, 7.14, 7.64) | 6.09 (5.92, 6.10, 6.09) |
| plate, 80 bosses, STEP | 8 332 | 1 017 165 | 9 726 600 | 1 | 52.32 (52.32, 51.85, 52.92) | 44.33 (43.49, 44.57, 44.33) |
| block | 12 | 3 000 000 | 3 131 808 | 4 | 17.02 (17.02, 17.12, 16.91) | not measured |
| tilted_plate | 12 | 1 022 183 | 4 524 760 | 4 | 19.44 (19.44, 19.37, 19.55) | not measured |
| plate and 12 cylinders, 13 bodies, STL | 6 156 | 1 010 964 | 8 273 265 | 4 | 39.86 (39.86, 39.46, 43.27) | not measured |
| block | 12 | 3 000 000 | 3 131 808 | 1 | 19.62 (19.62, 19.16, 20.05) | not measured |
| tilted_plate | 12 | 1 022 183 | 4 524 760 | 1 | 19.92 (19.92, 19.50, 20.10) | not measured |
| plate and 12 cylinders, 13 bodies, STL | 6 156 | 1 010 964 | 8 273 265 | 1 | 46.48 (46.48, 45.51, 48.50) | not measured |

- **Both ranges come from this session.** That of the step was replaced on 2026-12-29 (first section of this page). Rows of two computers are not mixed in one range. The section above has no row of
  the check on one thread. None of its medians is above a range here; the block is below both, with 3.6 s for the step and
  5.9 s for the check on four threads.
- **Not measured:** Windows, the window with the 3D view, real castings, and the check in the window on a plate with
  1 290 432 triangles.

## Box and metal (2026-12-25)

The app's cost note (`hot_spot_cost.py`) takes its figures from this section, except the memory and the times in the
questions of the window and the time of the step, which come from the sections above. The hot spot step and the convergence
check were measured again on the code of the day, after the memory of the wall estimate fell (#2620), and on shapes that
fill little of their box (#2619) or have many triangles (#2688). These are software measurements of one computer on
fictitious shapes. They are not properties of castings, and another computer will differ.

**Results in short**

- The memory follows two counts: the cells of the whole box and the voxels in the metal. Bytes per voxel in the metal
  alone are no guide: from 25 to 472 B for the step on these shapes (largest run).
- Estimate of the step: **18 B per cell of the box + 42 B per voxel in the metal**. Estimate of the convergence check:
  **250 B per cell + 543 B per voxel**, both counted at h. No run of this section is above its estimate, but
  another repeat can be: the memory differs from run to run.
- The housing of #2619 (4.2 x 10^7 cells, 1.57 x 10^6 voxels in the metal) added at most 693 MiB; the estimate is
  791 MiB (132 MiB by the old formula). The plate with 80 bosses of #2688 added at most 801 MiB; the estimate is 1014 MiB
  (422 MiB by the old formula).
- The step took 2.5 to 30 s on shapes of at most 8 332 triangles from 5 x 10^6 voxels in the metal or 2 x 10^7 cells on.
  The plate cut into 1 290 432 triangles took 82 s, 3.4 times as long as with 8 332 on the same box.

**Machine:** Linux container, Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon Processor @ 2.10GHz, 4 cores, 16 087 MiB
of memory; Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1. Main at 42cd478a; the checkout also held #2744, which changes no
code of these steps. No other measurement or test run was active; files were read and edited during the runs.
3 runs per row in one process. Raw data and scripts:
[`data/cost-box-and-metal-2026-12-25/`](data/cost-box-and-metal-2026-12-25/).

**Shapes:** `block`, `tilted_plate` and `tilted_cylinder` are those of the tool ("How to read it"; 12, 12 and 512
triangles). `housing` is the open housing of #2619, 300 x 200 x 150 mm with 6 mm walls (1 254 triangles), and
`housing_turned` the same turned by 17, 29 and 41 degrees about x, y and z (1 238). `plate_80_bosses` is the plate of
#2688 as the app reads it from STEP (700 x 500 x 25 mm, turned by 17 and 11 degrees about x and y, 8 332 triangles), and
`plate_80_bosses_fine` the same solid cut into triangles more finely and then divided (1 290 432).

**Commands**, with the folder of the models in `BENCH_MODELS`; the other rows differ only in the shape, the size and
the threads:

```
uv run python docs/measurements/data/cost-box-and-metal-2026-12-25/make_models.py.txt <folder>
uv run python docs/measurements/data/cost-box-and-metal-2026-12-25/bench_models.py.txt --limit-gb 12 --shape housing_turned --voxels 1e6 1.57e6 3e6 --out zones_housing_turned.json
uv run python docs/measurements/data/cost-box-and-metal-2026-12-25/bench_models.py.txt --limit-gb 12 --step convergence --threads 4 --shape plate_80_bosses --voxels 3e5 1e6 --out convergence_plate_threads_4.json
```

Time and memory are measured as in "How to read it" (polled every 5 ms, so lower bounds of the true peak). "Estimate" is
the estimate for a job in one process, as `mrf hot-spots --convergence` gives it for the check.

**How the two figures were chosen.** They are the pair with the smallest sum of relative excess for which the estimate
is not below the *largest* run of any row, so not only the median (a linear program over the rows below, `fit.py.txt` in the data folder). It gave
16.19 and 37.43 B for the step and 226.61 and 493.21 B for the check. The app adds 10 % and rounds up to whole bytes.

The 10 % are a choice, not a measured limit. Seven rows were repeated (`repeat_*.json`; one of them, the block at 648 000
voxels, is a new size). Of the 21 runs, 4 went above the figures without the 10 %, by at most 3 %. The independent review of
the change repeated three rows of the block and saw up to 9 % more; its raw data were not kept.

Hot spot step (`analyze_hot_spots`):

| Shape | Voxels in the metal | Cells of the box | Metal in the box | Time s, median (runs) | Added memory MiB, median (runs) | Estimate MiB | Process peak MiB |
|---|---:|---:|---:|---|---|---:|---:|
| block | 1 021 650 | 1 086 264 | 94 % | 0.65 (0.67, 0.65, 0.65) | 45 (45, 53, 39) | 60 | 223 |
| block | 3 000 000 | 3 131 808 | 96 % | 1.52 (1.52, 1.51, 1.54) | 63 (71, 63, 63) | 174 | 301 |
| block | 5 041 316 | 5 227 200 | 96 % | 2.51 (2.56, 2.51, 2.50) | 142 (142, 154, 134) | 292 | 412 |
| block | 10 091 250 | 10 385 704 | 97 % | 5.07 (5.19, 5.07, 5.03) | 350 (350, 350, 350) | 582 | 670 |
| block | 30 163 104 | 30 772 444 | 98 % | 14.76 (14.76, 14.89, 14.55) | 1101 (1105, 1100, 1101) | 1736 | 1678 |
| tilted_plate | 1 009 714 | 4 468 156 | 23 % | 1.95 (1.95, 1.94, 1.95) | 51 (41, 51, 56) | 117 | 309 |
| tilted_plate | 3 023 973 | 13 238 784 | 23 % | 5.25 (5.47, 5.25, 5.19) | 203 (244, 195, 203) | 348 | 573 |
| tilted_plate | 5 023 517 | 21 917 348 | 23 % | 8.59 (8.74, 8.59, 8.49) | 390 (412, 390, 361) | 577 | 861 |
| tilted_plate | 10 022 951 | 43 506 960 | 23 % | 17.07 (17.02, 17.07, 17.35) | 815 (848, 815, 799) | 1148 | 1557 |
| tilted_cylinder | 1 010 137 | 4 553 440 | 22 % | 2.06 (2.08, 2.06, 2.05) | 106 (64, 106, 106) | 119 | 327 |
| tilted_cylinder | 3 023 308 | 13 476 650 | 22 % | 5.38 (5.29, 5.53, 5.38) | 201 (234, 177, 201) | 352 | 617 |
| tilted_cylinder | 5 037 498 | 22 365 200 | 23 % | 8.34 (8.14, 8.34, 8.40) | 420 (420, 424, 394) | 586 | 891 |
| tilted_cylinder | 10 033 651 | 44 351 142 | 23 % | 15.90 (15.90, 15.75, 16.41) | 779 (779, 795, 773) | 1163 | 1544 |
| housing | 1 588 685 | 9 392 200 | 17 % | 5.86 (5.82, 5.86, 5.88) | 184 (184, 139, 189) | 225 | 479 |
| housing | 5 062 202 | 29 693 118 | 17 % | 13.34 (13.81, 13.34, 12.86) | 417 (463, 413, 417) | 712 | 1085 |
| housing_turned | 1 004 897 | 27 157 634 | 4 % | 11.41 (11.42, 11.22, 11.41) | 392 (424, 392, 388) | 506 | 963 |
| housing_turned | 1 574 253 | 42 427 212 | 4 % | 17.14 (17.14, 18.02, 16.98) | 693 (693, 693, 691) | 791 | 1433 |
| housing_turned | 3 006 773 | 80 760 966 | 4 % | 30.33 (30.66, 30.33, 30.14) | 1343 (1355, 1338, 1343) | 1507 | 2565 |
| plate_80_bosses | 1 009 206 | 9 650 330 | 10 % | 7.25 (7.10, 7.25, 7.29) | 139 (128, 139, 147) | 206 | 451 |
| plate_80_bosses | 5 015 329 | 47 368 776 | 11 % | 24.12 (23.94, 24.12, 24.23) | 799 (801, 799, 789) | 1014 | 1607 |
| plate_80_bosses_fine | 5 029 102 | 47 368 776 | 11 % | 81.59 (83.71, 81.59, 80.85) | 575 (737, 551, 575) | 1015 | 2091 |

Convergence check (`hot_spot_convergence`), four threads:

| Shape | Voxels in the metal at h | Cells of the box at h | Metal in the box | Time s, median (runs) | Added memory MiB, median (runs) | Estimate MiB | Process peak MiB |
|---|---:|---:|---:|---|---|---:|---:|
| block | 305 970 | 335 160 | 91 % | 1.50 (1.51, 1.48, 1.50) | 192 (214, 192, 190) | 238 | 345 |
| block | 642 600 | 690 184 | 93 % | 3.16 (3.16, 3.09, 3.27) | 410 (451, 409, 410) | 497 | 592 |
| block | 1 021 650 | 1 086 264 | 94 % | 4.97 (5.15, 4.97, 4.88) | 637 (689, 626, 637) | 788 | 837 |
| block | 3 000 000 | 3 131 808 | 96 % | 13.44 (13.23, 13.44, 13.68) | 1540 (1684, 1540, 1460) | 2300 | 1822 |
| tilted_plate | 304 249 | 1 372 800 | 22 % | 4.49 (4.53, 4.47, 4.49) | 278 (396, 278, 241) | 485 | 540 |
| tilted_plate | 635 082 | 2 827 440 | 22 % | 9.52 (9.52, 9.53, 9.36) | 657 (724, 624, 657) | 1003 | 868 |
| tilted_plate | 1 009 714 | 4 468 156 | 23 % | 14.92 (14.70, 15.25, 14.92) | 1082 (1112, 1082, 1079) | 1588 | 1252 |
| tilted_cylinder | 306 621 | 1 407 132 | 22 % | 4.89 (4.89, 4.79, 4.89) | 305 (395, 246, 305) | 494 | 530 |
| tilted_cylinder | 634 162 | 2 875 904 | 22 % | 9.69 (9.69, 9.85, 9.65) | 698 (734, 698, 651) | 1014 | 897 |
| tilted_cylinder | 1 010 137 | 4 553 440 | 22 % | 16.89 (16.89, 17.08, 16.53) | 1076 (1127, 1076, 1076) | 1609 | 1301 |
| housing_turned | 126 440 | 3 486 000 | 4 % | 10.69 (10.94, 10.63, 10.69) | 641 (813, 641, 624) | 897 | 961 |
| housing_turned | 302 727 | 8 262 306 | 4 % | 25.46 (25.52, 25.46, 25.45) | 1772 (1844, 1772, 1749) | 2127 | 1973 |
| plate_80_bosses | 304 076 | 2 949 408 | 10 % | 10.62 (10.68, 10.59, 10.62) | 608 (699, 608, 588) | 861 | 854 |
| plate_80_bosses | 1 009 206 | 9 650 330 | 10 % | 35.96 (35.96, 35.63, 36.32) | 2108 (2197, 2083, 2108) | 2823 | 2371 |
| plate_80_bosses_fine | 638 611 | 6 118 000 | 10 % | 46.52 (48.92, 46.13, 46.52) | 1169 (1439, 1145, 1169) | 1789 | 1854 |

Convergence check, one thread:

| Shape | Voxels in the metal at h | Cells of the box at h | Metal in the box | Time s, median (runs) | Added memory MiB, median (runs) | Estimate MiB | Process peak MiB |
|---|---:|---:|---:|---|---|---:|---:|
| block | 305 970 | 335 160 | 91 % | 1.82 (1.83, 1.79, 1.82) | 192 (213, 192, 189) | 238 | 345 |
| block | 642 600 | 690 184 | 93 % | 3.75 (3.77, 3.75, 3.69) | 418 (448, 418, 408) | 497 | 593 |
| block | 1 021 650 | 1 086 264 | 94 % | 5.78 (5.78, 5.78, 5.80) | 641 (693, 638, 641) | 788 | 832 |
| block | 3 000 000 | 3 131 808 | 96 % | 16.32 (17.01, 16.32, 16.16) | 1532 (1678, 1532, 1462) | 2300 | 1822 |
| tilted_plate | 304 249 | 1 372 800 | 22 % | 4.93 (5.04, 4.89, 4.93) | 303 (366, 303, 299) | 485 | 515 |
| tilted_plate | 635 082 | 2 827 440 | 22 % | 10.27 (10.37, 10.27, 10.22) | 656 (726, 588, 656) | 1003 | 869 |
| tilted_plate | 1 009 714 | 4 468 156 | 23 % | 15.66 (15.66, 15.52, 15.96) | 1069 (1113, 1006, 1069) | 1588 | 1279 |
| tilted_cylinder | 306 621 | 1 407 132 | 22 % | 6.26 (6.34, 6.26, 6.18) | 303 (375, 303, 301) | 494 | 511 |
| tilted_cylinder | 634 162 | 2 875 904 | 22 % | 12.80 (12.77, 12.91, 12.80) | 709 (737, 709, 706) | 1014 | 870 |
| tilted_cylinder | 1 010 137 | 4 553 440 | 22 % | 21.70 (21.77, 21.70, 21.53) | 995 (1124, 958, 995) | 1609 | 1304 |
| housing_turned | 126 440 | 3 486 000 | 4 % | 11.19 (11.09, 11.30, 11.19) | 773 (810, 636, 773) | 897 | 957 |
| housing_turned | 302 727 | 8 262 306 | 4 % | 26.70 (26.70, 26.17, 26.85) | 1717 (1839, 1717, 1656) | 2127 | 1969 |
| plate_80_bosses | 304 076 | 2 949 408 | 10 % | 12.04 (11.66, 12.04, 12.26) | 545 (703, 545, 536) | 861 | 856 |
| plate_80_bosses | 1 009 206 | 9 650 330 | 10 % | 41.38 (41.38, 41.36, 42.18) | 2101 (2197, 2101, 2090) | 2823 | 2374 |

- **Limits of the question.** The app asks from 5 x 10^6 voxels in the metal, as before, or from 2 x 10^7 cells of the
  box. The tilted shapes have 2.2 x 10^7 cells at 5 x 10^6 voxels. For the check both are divided by 8 (625 000 and
  2.5 x 10^6 at h), because h/2 has 8 times as many cells.
- **Time ranges in one process.** The command gives that of the check; the window has its own (section above).
  Step, replaced on 2026-12-29: 2.51 s (block, 5 041 316 voxels) to 81.59 s (the finely divided plate), all medians at or above a limit. Check: 4.97 s (block, four threads) to 41.38 s (plate with 80 bosses, one thread), the medians from
  1.0 x 10^6 voxels at h. The question before the check already says that a model with many triangles takes longer, so
  the finely divided plate is not in that range: 46.52 s at only 638 611 voxels at h.
- **Not measured:** Windows, real castings, the check on `housing`, the check on the finely divided plate with one
  thread, the check below 1.2 x 10^5 voxels at h, and more than 8.1 x 10^7 cells (step) or 9.7 x 10^6 cells at h (check).

## Re-measured after #377 and #378 (2026-12-08)

The tables below ("Result" and "Result: `--step convergence`") were measured on 2026-12-07, before #377 (touching and
inverted bodies, internal area in `attribute_surface`) and #378 (bounded memory of the fill, the wall estimate and
the modulus attribution) changed the code that `zone_moduli` and the analysis run. They were re-measured twice on
2026-12-08 with the same code: first on the Windows machine of the 2026-12-07 tables (under load; kept below as
separate tables), then **completely in one cloud session**. In the cloud tables every row of
each comes from one machine and one checkout. The number of regional maxima per case equals the 2026-12-07 run and the
Windows run (1, 1, 1; 157, 51, 2 015; 27, 44, 47), so the models are the same.

`--step convergence` was measured once more on 2026-12-23, with time and memory from one Windows PC: see "Convergence
step on one Windows PC (2026-12-23)" below. That run is an additional measurement; the tables of this section are unchanged.
All of these runs used the distance field from before analysis version 5; "Convergence step with the exact distance
field (2026-12-24)" has the current one.

### Cloud session (the figures of 2026-12-08)

Machine (raw: [`cloud_machine.txt`](data/after-377-378-2026-12-08/cloud_machine.txt)): Linux container,
Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon Processor @ 2.10GHz, 4 cores (1 thread per core), 16 087 MiB RAM;
Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1. Checkout `3f189d5` (`git rev-parse HEAD`), which differs from
`origin/main` at e829606 only by the raw data and this page (`git diff e829606 3f189d5 -- tools packages` is empty), so
the code is the one of the Windows run. The tool counted 1 python and 0 pytest processes and at least 15 500 MiB
free at the start of every case. Same
method as on Windows: fresh process per case, 3 runs, resident memory polled every 5 ms, memory is `peak +MiB` over the
inside voxels. On Linux the tool reads the resident set size where Windows reads the working set, so the two machines
are not compared cell by cell. All raw outputs are in
[`data/after-377-378-2026-12-08/`](data/after-377-378-2026-12-08/) (`cloud_*.json` per case with each run, `cloud_*.log`
the console output).

Commands, run one after another from the repository root; each `--out` was given inside the data folder and the
console output was piped through `tee` into the `.log` of the same name (no case was skipped or aborted):

```
uv run python tools/bench_hot_spots.py --min-free-gb 3 --limit-gb 6 --shape block tilted_plate tilted_cylinder --voxels 1e6 3e6 --out cloud_hs_zones_1e6_3e6.json
uv run python tools/bench_hot_spots.py --min-free-gb 3 --limit-gb 6 --shape tilted_plate tilted_cylinder --voxels 5e6 --out cloud_hs_zones_t5e6.json
uv run python tools/bench_hot_spots.py --min-free-gb 3 --limit-gb 6 --shape block --voxels 1e7 --out cloud_hs_zones_b1e7.json
uv run python tools/bench_hot_spots.py --min-free-gb 3 --limit-gb 6 --step convergence --shape block tilted_plate tilted_cylinder --voxels 1e5 3e5 1e6 --out cloud_hs_conv.json
uv run python tools/bench_hot_spots.py --min-free-gb 3 --limit-gb 6 --step convergence --shape block --voxels 3e6 --out cloud_hs_conv_b3e6.json
```

#### Step (`find_hot_spots` + `zone_moduli`)

Time in seconds, median [min-max] of 3 runs; memory in MiB, median (the three runs); process peak is the whole child
process, upstream analysis included.

| Shape | Inside voxels | Cells | Max. | Total s | find_hot_spots s | zone_moduli s | Peak +MiB (runs) | B/voxel | B/cell | Process peak MiB | Load at start (python / pytest procs, free MiB) | Raw |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---|---|
| block | 1 021 650 | 1 086 264 | 1 | 0.38 [0.34-0.38] | 0.21 | 0.16 | 35 (28, 35, 35) | 36.4 | 34.2 | 171 | 1 / 0, 15651 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| block | 3 000 000 | 3 131 808 | 1 | 0.92 [0.89-0.97] | 0.61 | 0.33 | 104 (84, 104, 104) | 36.3 | 34.8 | 269 | 1 / 0, 15602 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| block | 10 091 250 | 10 385 704 | 1 | 3.29 [3.28-3.39] | 2.23 | 1.10 | 349 (349, 349, 349) | 36.2 | 35.2 | 600 | 1 / 0, 15623 | [`cloud_hs_zones_b1e7.json`](data/after-377-378-2026-12-08/cloud_hs_zones_b1e7.json) |
| tilted_plate | 1 009 714 | 4 468 156 | 157 | 1.14 [1.07-1.14] | 0.88 | 0.25 | 53 (52, 53, 53) | 55.3 | 12.5 | 234 | 1 / 0, 15500 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| tilted_plate | 3 023 973 | 13 238 784 | 51 | 3.07 [2.97-3.13] | 2.47 | 0.59 | 184 (185, 184, 180) | 63.9 | 14.6 | 470 | 1 / 0, 15592 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| tilted_plate | 5 023 517 | 21 917 348 | 2 015 | 6.01 [5.94-6.32] | 5.11 | 0.95 | 346 (346, 345, 348) | 72.2 | 16.6 | 699 | 1 / 0, 15654 | [`cloud_hs_zones_t5e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_t5e6.json) |
| tilted_cylinder | 1 010 137 | 4 553 440 | 27 | 1.67 [1.61-1.71] | 0.78 | 0.88 | 84 (85, 84, 84) | 87.4 | 19.4 | 267 | 1 / 0, 15607 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| tilted_cylinder | 3 023 308 | 13 476 650 | 44 | 3.55 [3.49-3.63] | 2.46 | 1.13 | 206 (206, 211, 205) | 71.3 | 16.0 | 495 | 1 / 0, 15599 | [`cloud_hs_zones_1e6_3e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_1e6_3e6.json) |
| tilted_cylinder | 5 037 498 | 22 365 200 | 47 | 5.30 [5.24-5.34] | 4.05 | 1.26 | 352 (310, 352, 354) | 73.2 | 16.5 | 701 | 1 / 0, 15648 | [`cloud_hs_zones_t5e6.json`](data/after-377-378-2026-12-08/cloud_hs_zones_t5e6.json) |

- Highest B/voxel: 87.4 (tilted cylinder, 1.0e6). The other rows: block 36.2 to 36.4, tilted shapes 55.3 to 73.2.
- Time of the rows at or above 5e6 inside voxels: 3.29 s (block 1.0e7) to 6.01 s (plate 5.0e6); no row reached 15 s.
- The first run of a process sometimes peaked lower (block 1.0e6: 28 against 35 MiB; cylinder 5.0e6: 310 against
  352 MiB); the median is reported.

#### `--step convergence`

| Shape | Inside voxels at h | Inside voxels at h/2 | Cells at h/2 | Hot spots at h / h/2 (matched) | Total s | Peak +MiB (runs) | B/voxel at h | Process peak MiB | Load at start (python / pytest procs, free MiB) | Raw |
|---|---:|---:|---:|---|---|---:|---:|---:|---|---|
| block | 105 105 | 813 345 | 868 923 | 1 / 1 (1) | 0.55 [0.53-0.58] | 48 (71, 47, 48) | 474 | 181 | 1 / 0, 15581 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| block | 305 970 | 2 421 720 | 2 536 120 | 1 / 1 (1) | 1.40 [1.37-1.46] | 177 (204, 177, 176) | 605 | 315 | 1 / 0, 15546 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| block | 1 021 650 | 8 076 178 | 8 330 280 | 1 / 1 (1) | 4.22 [4.10-4.38] | 584 (652, 581, 584) | 599 | 774 | 1 / 0, 15575 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| block | 3 000 000 | 24 000 000 | 24 523 608 | 1 / 1 (1) | 12.52 [12.31-12.71] | 1465 (1587, 1465, 1446) | 512 | 1704 | 1 / 0, 15605 | [`cloud_hs_conv_b3e6.json`](data/after-377-378-2026-12-08/cloud_hs_conv_b3e6.json) |
| tilted_plate | 102 383 | 807 648 | 3 586 440 | 1 / 1 (1) | 1.80 [1.77-1.82] | 90 (130, 90, 90) | 926 | 241 | 1 / 0, 15561 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| tilted_plate | 304 249 | 2 404 430 | 10 542 945 | 1 / 1 (1) | 4.31 [4.29-4.55] | 240 (301, 240, 231) | 826 | 422 | 1 / 0, 15566 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| tilted_plate | 1 009 714 | 8 052 394 | 34 997 832 | 1 / 1 (1) | 14.62 [14.51-14.66] | 941 (952, 941, 933) | 977 | 1077 | 1 / 0, 15603 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| tilted_cylinder | 101 913 | 809 839 | 3 660 036 | 1 / 1 (1) | 1.71 [1.60-1.71] | 49 (148, 49, 0) | 509 | 260 | 1 / 0, 15586 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| tilted_cylinder | 306 621 | 2 420 132 | 10 808 685 | 1 / 1 (1) | 4.43 [4.31-4.47] | 244 (307, 244, 243) | 836 | 423 | 1 / 0, 15615 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |
| tilted_cylinder | 1 010 137 | 8 028 595 | 35 535 700 | 1 / 1 (1) | 15.77 [15.62-16.30] | 932 (963, 932, 930) | 967 | 1082 | 1 / 0, 15591 | [`cloud_hs_conv.json`](data/after-377-378-2026-12-08/cloud_hs_conv.json) |

- Every case: 1 hot spot at h and at h/2, 1 matched, 0 warnings.
- From 1.0e6 inside voxels at h: 4.22 s (block 1.0e6) to 15.77 s (tilted cylinder 1.0e6), and at most 977 B per
  inside voxel at h (tilted plate 1.0e6).
- Tilted cylinder 1.0e5: the three runs read 148, 49 and 0 MiB. A reading of 0 is not a real peak, so this row's
  49 MiB and 509 B/voxel are not reliable. In the other rows the second and third run agree within 4 %.
- The first run of each case read higher than the other two (runs are listed in order; for example block 3.0e6:
  1587 against 1465 and 1446 MiB); the median is reported.

### Windows, same code, under load (separate, not mixed with the cloud tables)

Measured before the cloud run on `origin/main` at e829606 on the machine of the 2026-12-07 tables (Windows 11 Home
10.0.26300, AMD Ryzen 5 4600H, 16 GB, Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1), same method, working set polled every
5 ms. The machine was shared with other agents (2 to 16 `python.exe`, 0 to 12 running pytest; the `load` column gives
the reading at the start of each case), so timings are indicative; the memory figures are far less sensitive to load.

Raw outputs, all in [`data/after-377-378-2026-12-08/`](data/after-377-378-2026-12-08/): step rows in
`bench_hs_measure_b377_zones1e6.json` (the three shapes at 1e6), `bench_hs_measure_b377_zones3e6.json` (block and
plate at 3e6), `bench_hs_measure_b377_cyl3e6.json`, `bench_hs_measure_b377_t5e6.json` and
`bench_hs_measure_b377_b1e7.json`; convergence rows in `bench_hs_measure_b377_conv.json` and
`bench_hs_measure_b377_conv3e6.json`; the console output in `bench_hs_zones1e6.log`,
`bench_hs_zones3e6.log`, `bench_hs_cyl3e6.log`, `bench_hs_t5e6.log`, `bench_hs_b1e7.log`, `bench_hs_conv.log` and
`bench_hs_conv3e6.log`, in the same order.

Commands (the caps were lowered while the machine was busy, so a case is aborted at the given working set; none was):

```
uv run python tools/bench_hot_spots.py --shape block tilted_plate tilted_cylinder --voxels 1e6 --min-free-gb 1.8 --limit-gb 1.0
uv run python tools/bench_hot_spots.py --shape block tilted_plate --voxels 3e6 --min-free-gb 1.6 --limit-gb 1.2
uv run python tools/bench_hot_spots.py --shape tilted_cylinder --voxels 3e6 --min-free-gb 2.0 --limit-gb 1.5
uv run python tools/bench_hot_spots.py --shape tilted_plate tilted_cylinder --voxels 5e6 --min-free-gb 2.5 --limit-gb 2.0
uv run python tools/bench_hot_spots.py --shape block --voxels 1e7 --min-free-gb 2.5 --limit-gb 2.0
uv run python tools/bench_hot_spots.py --step convergence --shape block tilted_plate tilted_cylinder --voxels 1e5 3e5 1e6 --min-free-gb 2.5 --limit-gb 2.0
uv run python tools/bench_hot_spots.py --step convergence --shape block --voxels 3e6 --min-free-gb 2.8 --limit-gb 2.0
```

### Windows, step (find_hot_spots + zone_moduli)

Time in seconds, median [min-max] of 3 runs, memory in MiB. "Old" columns are the 2026-12-07 values of the tables below.

| Shape | Inside voxels | Cells | Total s | find_hot_spots s | zone_moduli s | Peak +MiB (old) | B/voxel (old) | B/cell | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---|---:|---:|---:|---:|---:|---|
| block | 1 021 650 | 1 086 264 | 1.09 [1.03-1.12] | 0.67 | 0.36 | 37 (137) | 38 (140) | 36 | 13 / 8, 2119 |
| block | 3 000 000 | 3 131 808 | 2.84 [2.80-3.21] | 1.92 | 0.97 | 105 (296) | 37 (103) | 35 | 16 / 10, 1861 |
| block | 10 091 250 | 10 385 704 | 4.62 [4.61-4.75] | 3.06 | 1.56 | 351 (700) | 37 (73) | 35 | 6 / 4, 3211 |
| tilted_plate | 1 009 714 | 4 468 156 | 3.36 [3.27-3.62] | 2.70 | 0.66 | 69 (220) | 72 (228) | 16 | 15 / 8, 2134 |
| tilted_plate | 3 023 973 | 13 238 784 | 8.47 [8.37-8.89] | 6.96 | 1.61 | 201 (509) | 70 (176) | 16 | 16 / 12, 1840 |
| tilted_plate | 5 023 517 | 21 917 348 | 10.37 [9.84-10.65] | 8.71 | 1.58 | 335 (752) | 70 (157) | 16 | 6 / 4, 3662 |
| tilted_cylinder | 1 010 137 | 4 553 440 | 5.57 [5.39-5.66] | 2.47 | 3.07 | 85 (570) | 88 (592) | 20 | 16 / 10, 1970 |
| tilted_cylinder | 3 023 308 | 13 476 650 | 5.70 [5.40-5.71] | 3.70 | 1.88 | 202 (682) | 70 (237) | 16 | 6 / 4, 5205 |
| tilted_cylinder | 5 037 498 | 22 365 200 | 8.19 [7.99-8.91] | 6.16 | 2.02 | 334 (828) | 70 (172) | 16 | 6 / 4, 3265 |

Old totals (s) for the same rows, in the same order: 0.87, 1.80, 5.66, 2.13, 5.75, 12.50, 4.42, 8.55, 9.65. Memory fell to
between 0.15 and 0.50 of the old value (tilted cylinder 1.0e6: 85 against 570 MiB; block 1.0e7: 351 against 700 MiB) and the highest B/voxel fell from 592 to 88.2
(tilted cylinder, 1.0e6). The times of the two runs differ in both directions (block 1.0e7 4.62 against 5.66 s,
plate 5.0e6 10.37 against 12.50 s, but block 1.0e6 1.09 against 0.87 s); the machine load differed, so no change of
time is claimed. The highest B/voxel of the table is now 88.2 and the time range of the rows at or above 5e6 inside
voxels is 4.62 to 10.37 s (block 1.0e7 4.62 s, cylinder 5.0e6 8.19 s, plate 5.0e6 10.37 s). B/voxel is now nearly
constant per shape (block 36.5 to 37.8, tilted 69.6 to 71.9 except the cylinder at 1.0e6, 88.2), so a single figure
is a far better guide than before; the app used the highest measured value until 2026-12-25. All figures stay lower bounds of
the true peak (5 ms poll). The table gives the median Peak +MiB; the
peak of each run is in the JSON files. The "Not run" cases below (tilted shapes at 1e7, block at 3e7) were not re-run.

### Windows, `--step convergence`

| Shape | Inside voxels at h | Inside voxels at h/2 | Total s (old) | Peak +MiB (old) | B/voxel at h | Load at start (python / pytest procs, free MiB) |
|---|---:|---:|---|---:|---:|---|
| block | 105 105 | 813 345 | 0.81 [0.77-0.82] (0.61) | 49 (42) | 486 | 6 / 4, 3140 |
| block | 305 970 | 2 421 720 | 1.92 [1.88-2.04] (1.56) | 139 (140) | 477 | 6 / 4, 3039 |
| block | 1 021 650 | 8 076 178 | 6.13 [5.98-6.48] (4.41) | 485 (475) | 497 | 6 / 4, 2913 |
| block | 3 000 000 | 24 000 000 | 20.73 [17.37-21.62] (14.82) | 1434 (1442) | 501 | 2 / 0, 3302 |
| tilted_plate | 102 383 | 807 648 | 2.36 [2.30-2.38] (2.12) | 116 (114) | 1184 | 6 / 4, 2913 |
| tilted_plate | 304 249 | 2 404 430 | 6.02 [5.96-6.18] (5.65) | 271 (268) | 933 | 6 / 4, 3147 |
| tilted_plate | 1 009 714 | 8 052 394 | 22.59 [20.30-23.53] (20.37) | 886 (896) | 920 | 6 / 4, 3353 |
| tilted_cylinder | 101 913 | 809 839 | 2.30 [2.24-2.49] (1.98) | 103 (185) | 1061 | 4 / 2, 2950 |
| tilted_cylinder | 306 621 | 2 420 132 | 6.04 [5.78-6.49] (4.94) | 269 (431) | 920 | 4 / 2, 3122 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 22.47 [21.66-31.18] (18.39) | 900 (1064) | 934 | 4 / 2, 2952 |

Every case: 1 hot spot at h and at h/2, 1 matched, no warning. The convergence check does not call `zone_moduli`
(`median_hot_spots_s` and `median_zone_moduli_s` are 0 in the tool for this step). Its memory changed little for the
block from 3e5 up (-0.7 % to +2.1 %: 139 against 140, 485 against 475 and 1434 against 1442 MiB) and for the tilted
plate (116 against 114, 271 against 268 and 886 against 896 MiB). Block 1.0e5 rose from 42 to 49 MiB. The tilted
cylinder fell at every size, by 15 to 44 % (185 to 103, 431 to 269 and 1064 to 900 MiB); this run does not show why.
The times are
higher than before in all 10 rows on a differently loaded machine, so they are indicative only. From 1.0e6 inside voxels
at h: 6.13 to 22.59 s and at most 934 B per inside voxel at h (tilted cylinder 1.0e6). Not re-run: the `--step routes`
and `--step zones` rows of the section "Convergence step h vs h/2 and feeding routes (G2)" on `bulbs_row` and the
`routes` rows of the three shapes (they time sub-second calls and were not changed by #377/#378 in the part measured; this is
not verified, so their figures stay as of 2026-12-07).

## Convergence step on one Windows PC (2026-12-23)

Time and memory of `--step convergence` from one machine and one checkout (#1128), with the distance field used before
analysis version 5. Until then the app's cost note (`hot_spot_cost.py`) took its time range (4.50 to 16.35 s) and its
bytes per voxel (933.6, rounded up to 934) from the rows of this table at 1.0e6 inside voxels at h and more (#2090);
then it took them from the next section, and since 2026-12-25 from "Box and metal (2026-12-25)".

Machine: one Windows PC, machine not published. Repository at acb2b61
(`acb2b614464f410a0d63f02bea87234578b67d62`). The figures are copied from the
[measurement comment in #1128](https://github.com/mrapp-pl/mrfoundry/issues/1128#issuecomment-7997191115), which holds
no raw JSON files, no library versions and no machine load, so none is given here. The machine
descriptions elsewhere on this page belong to the other runs; do not apply them to this one.

Commands:

```
uv run --no-sync python tools/bench_hot_spots.py --step convergence --shape block tilted_plate tilted_cylinder --voxels 1e5 3e5 1e6 --min-free-gb 3 --limit-gb 6 --out hs1.json
uv run --no-sync python tools/bench_hot_spots.py --step convergence --shape block --voxels 3e6 --min-free-gb 3 --limit-gb 6 --out hs2.json
```

Time and memory are the median of 3 runs, with the three runs in parentheses. What is
timed and what the memory includes (both grids and both distance fields) is described in the section "Convergence step
h vs h/2 and feeding routes (G2)". The memory is a polled working set, so it is a lower bound of the true peak.

| Shape | Inside voxels at h | Inside voxels at h/2 | Total s (runs) | Peak +MiB (runs) | B/voxel at h | Process peak MiB |
|---|---:|---:|---|---|---:|---:|
| block | 105 105 | 813 345 | 0.66 (0.66, 0.67, 0.65) | 45.9 (43.5, 45.9, 47.0) | 457.7 | 148 |
| block | 305 970 | 2 421 720 | 1.56 (1.58, 1.56, 1.55) | 137.5 (149.0, 134.8, 137.5) | 471.3 | 244 |
| block | 1 021 650 | 8 076 178 | 4.50 (4.50, 4.49, 4.50) | 475.3 (485.9, 472.7, 475.3) | 487.8 | 581 |
| block | 3 000 000 | 24 000 000 | 12.73 (12.73, 12.73, 12.49) | 1434.8 (1442.3, 1431.6, 1434.8) | 501.5 | 1538 |
| tilted_plate | 102 383 | 807 648 | 1.85 (1.85, 1.85, 1.85) | 115.5 (117.5, 114.3, 115.5) | 1182.7 | 211 |
| tilted_plate | 304 249 | 2 404 430 | 4.68 (4.72, 4.68, 4.62) | 270.1 (268.7, 270.1, 272.7) | 930.8 | 376 |
| tilted_plate | 1 009 714 | 8 052 394 | 14.98 (14.98, 14.82, 16.04) | 892.7 (894.5, 884.3, 892.7) | 927.1 | 995 |
| tilted_cylinder | 101 913 | 809 839 | 1.95 (1.95, 1.95, 1.96) | 103.7 (103.8, 103.7, 99.0) | 1067.0 | 198 |
| tilted_cylinder | 306 621 | 2 420 132 | 4.78 (4.80, 4.78, 4.74) | 275.8 (272.2, 276.3, 275.8) | 943.1 | 375 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 16.35 (16.57, 16.35, 16.33) | 899.3 (897.6, 899.3, 905.7) | 933.6 | 1011 |

- All 10 cases ended with `ok`: 1 hot spot at h and at h/2, 1 matched, 0 warnings.
- From 1.0e6 inside voxels at h: 4.50 s (block 1.0e6) to 16.35 s (tilted cylinder 1.0e6), and at most 933.6 B per
  inside voxel at h (tilted cylinder 1.0e6).
- Below 1.0e6 the B/voxel of the tilted shapes is higher: up to 943.1 at 3e5 (tilted cylinder) and up to 1182.7 at
  1e5 (tilted plate), where the peak itself is 115.5 MiB.

## Convergence step with the exact distance field (2026-12-24)

Since analysis version 5 the distance field is the exact distance to the surface of the casting (#1067), and it runs
on several threads. The convergence step was measured again for that on the shapes of the sections above. Until
2026-12-25 the app's cost note (`hot_spot_cost.py`) took both its time range (4.57 to 40.48 s) and its bytes per voxel
(1410.9, rounded up to 1411) from the first two tables below, from the rows at 1.0e6 inside voxels at h and more. The upper end of the
time is a row on one thread, because the user can choose one thread in the app.

Machine: Linux container, Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon Processor @ 2.30GHz, 4 cores, 16 087 MiB RAM;
Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1. Checkout 9840e584 (`feat/exact-distance-field`), with the option `--threads`
of `tools/bench_hot_spots.py`, which that commit does not have yet. The machine ran no other measurement; files were
edited and one formatter and linter run took place on it during the first table. Raw data:
[`data/convergence-exact-field-2026-12-24/`](data/convergence-exact-field-2026-12-24/).

Commands (with `--threads 4` and with `--threads 1`; the last table is one command on the older checkout):

```
uv run python tools/bench_hot_spots.py --step convergence --shape block tilted_plate tilted_cylinder --voxels 1e5 3e5 1e6 --threads 4 --min-free-gb 3 --limit-gb 6 --out threads_4.json
uv run python tools/bench_hot_spots.py --step convergence --shape block --voxels 3e6 --threads 4 --min-free-gb 3 --limit-gb 6 --out threads_4_block_3e6.json
```

Time and memory are the median of 3 runs, with the three runs in parentheses. What is timed and what the memory
includes is described in "Convergence step h vs h/2 and feeding routes (G2)".

Four threads:

| Shape | Inside voxels at h | Inside voxels at h/2 | Total s (runs) | Peak +MiB (runs) | B/voxel at h | Process peak MiB |
|---|---:|---:|---|---|---:|---:|
| block | 105 105 | 813 345 | 0.55 (0.61, 0.55, 0.55) | 69 (76, 69, 69) | 684.0 | 183 |
| block | 305 970 | 2 421 720 | 1.63 (1.73, 1.63, 1.56) | 197 (211, 197, 197) | 674.0 | 318 |
| block | 1 021 650 | 8 076 178 | 4.57 (4.64, 4.55, 4.57) | 661 (684, 661, 634) | 678.9 | 802 |
| block | 3 000 000 | 24 000 000 | 13.88 (13.88, 14.11, 13.80) | 1561 (1674, 1561, 1550) | 545.4 | 1790 |
| tilted_plate | 102 383 | 807 648 | 1.59 (1.64, 1.59, 1.55) | 144 (162, 144, 114) | 1477.4 | 267 |
| tilted_plate | 304 249 | 2 404 430 | 4.27 (4.30, 4.23, 4.27) | 347 (419, 337, 347) | 1195.3 | 525 |
| tilted_plate | 1 009 714 | 8 052 394 | 14.21 (14.21, 14.12, 15.16) | 1225 (1345, 1225, 1211) | 1272.6 | 1475 |
| tilted_cylinder | 101 913 | 809 839 | 2.62 (2.62, 2.62, 2.78) | 126 (164, 126, 126) | 1297.3 | 268 |
| tilted_cylinder | 306 621 | 2 420 132 | 6.69 (6.50, 6.69, 7.39) | 352 (428, 351, 352) | 1205.3 | 535 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 24.18 (24.18, 23.38, 24.77) | 1359 (1359, 1362, 1343) | 1410.9 | 1530 |

One thread:

| Shape | Inside voxels at h | Inside voxels at h/2 | Total s (runs) | Peak +MiB (runs) | B/voxel at h | Process peak MiB |
|---|---:|---:|---|---|---:|---:|
| block | 105 105 | 813 345 | 0.70 (0.71, 0.70, 0.64) | 69 (77, 69, 39) | 684.0 | 183 |
| block | 305 970 | 2 421 720 | 1.84 (1.86, 1.84, 1.77) | 219 (211, 229, 219) | 750.2 | 362 |
| block | 1 021 650 | 8 076 178 | 5.78 (5.60, 5.78, 5.94) | 650 (684, 650, 645) | 667.3 | 802 |
| block | 3 000 000 | 24 000 000 | 16.52 (16.19, 17.67, 16.52) | 1558 (1680, 1558, 1468) | 544.6 | 1794 |
| tilted_plate | 102 383 | 807 648 | 1.86 (1.86, 1.86, 1.78) | 133 (158, 133, 68) | 1364.1 | 276 |
| tilted_plate | 304 249 | 2 404 430 | 4.87 (4.87, 5.25, 4.83) | 342 (412, 342, 342) | 1178.8 | 527 |
| tilted_plate | 1 009 714 | 8 052 394 | 15.75 (17.09, 15.71, 15.75) | 1327 (1346, 1279, 1327) | 1378.4 | 1519 |
| tilted_cylinder | 101 913 | 809 839 | 4.26 (4.47, 4.21, 4.26) | 126 (164, 126, 126) | 1298.0 | 268 |
| tilted_cylinder | 306 621 | 2 420 132 | 11.66 (11.66, 11.64, 11.89) | 358 (423, 349, 358) | 1223.0 | 534 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 40.48 (39.65, 41.55, 40.48) | 1347 (1367, 1288, 1347) | 1397.9 | 1539 |

The older field (distance to the nearest outside voxel center) on the same machine, at d9f5d18d, the last commit of
`main` in the checkout above:

| Shape | Inside voxels at h | Inside voxels at h/2 | Total s (runs) | Peak +MiB (runs) | B/voxel at h | Process peak MiB |
|---|---:|---:|---|---|---:|---:|
| block | 1 021 650 | 8 076 178 | 4.09 (3.86, 4.09, 4.13) | 586 (660, 580, 586) | 601.7 | 766 |
| tilted_plate | 1 009 714 | 8 052 394 | 14.35 (13.96, 14.35, 15.40) | 941 (955, 941, 926) | 977.2 | 1067 |
| tilted_cylinder | 1 010 137 | 8 028 595 | 15.98 (15.98, 15.28, 16.25) | 942 (967, 942, 895) | 978.1 | 1088 |

- Every case ended with `ok`: 1 hot spot at h and at h/2, 1 matched, 0 warnings.
- From 1.0e6 inside voxels at h: 4.57 s (block 1.0e6, four threads) to 40.48 s (tilted cylinder 1.0e6, one thread), and
  at most 1410.9 B per inside voxel at h (tilted cylinder 1.0e6, four threads).
- Below 1.0e6 one figure is higher: 1477.4 B/voxel for the tilted plate at 1e5, where the peak itself is 144 MiB.
- Against the older field at 1.0e6 the tilted cylinder takes 1.5 times as long on four threads and 2.5 times as long on
  one, and adds 1.4 times the memory. The block and the plate, with 12 triangles each, take about as long on four
  threads, but add 1.1 and 1.3 times the memory.
- The time grows with the number of triangles, and these shapes have few: 12, 12 and 512. The step was not measured on
  finely triangulated models; they take longer than these rows.

## How to read it

- **What is timed.** Only `analyze_hot_spots`, with the distance-field analysis (`analyze_casting_model`) already
  in memory. `total_s` is the whole call; the split is `find_hot_spots` / `zone_moduli` (`timings_s` of the result).
- **Memory.** `peak +MiB` is the highest working set of the process during the step minus its working set just before
  the step (grid, distance field and mesh already loaded). The parent process polls the child's working set every 5 ms
  from outside (`GetProcessMemoryInfo`; on Linux `VmRSS` of `/proc/<pid>/status`), so a short spike between two polls would be missed: values are lower bounds.
  It is the working set (RSS), not tracemalloc, so it includes native buffers. `B/voxel` is `peak +MiB` over the
  inside voxels, `B/cell` over all grid cells.
- Each case is a fresh process, one model, 3 runs of the step in it. Cells are `median [min-max]` for time; the memory of
  the 3 runs differed by under 3 % on 2026-12-07 (the 2026-12-08 tables list each run).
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

Measured on 2026-12-07, **before #377 and #378**; see the section "Box and metal (2026-12-25)" above for the current figures.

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

Based on the 2026-12-07 figures, before #377 and #378; the current figures are in the section "Box and metal
(2026-12-25)". It shows that the cells of the box count as well (#2619), so the app now asks from 5e6 voxels in the metal
**or** 2e7 cells of the box, and estimates the memory from both. The text below is the older suggestion.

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

- Real castings (not in the repository), inside voxel counts above 1.0e7 for tilted shapes and above 3.0e7 for the block.
- The convergence step above 1e6 inside voxels at h for the tilted shapes and above 3e6 for the block, and
  the feeding routes on larger zone counts (the G2 section has what was measured).
- The peak between two polls (5 ms); a native spike shorter than that would be missed.
- An unloaded machine (2026-12-07 tables; the 2026-12-08 cloud tables and "Box and metal" were measured on an otherwise idle machine).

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

Measured on 2026-12-07, before #377 and #378; the re-measurement is in the section "Re-measured after #377 and #378" at the top of the page.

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
cubes of 100, 70 and 50 mm joined by two 20 mm x 20 mm bars (100 mm and 70 mm long; 390 mm in total), built with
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
