# Longer time steps in the mold

Since version 6 the solver takes one long step in the mold away from the metal in place of several short ones. How it
works: [How the solidification solver works](../theory/solidification-solver.md#longer-steps-in-the-mold). This page
compares it with equal steps in all cells: the times of the metal, and how long a run takes.

> **All materials on this page are fictitious.** The page says how well the solver solves its equations, not how well it
> predicts a real casting.

**In short:** the solidification times change by less than 0.06 %, always toward shorter times, and a run takes 1.9 to
3.1 times less time with one thread.

## Solidification times

Voxels of 3 mm, a safety factor of 0.5, a run until all metal is solid. "Ratio" is the largest number of short steps in
a long one. The changes are those of the last and of the mean solidification time, and the 99th percentile over the
cells of the metal, each in percent of the time with equal steps.

| Case | Last, s | Ratio | Last, % | Mean, % | 99th percentile, % |
| --- | ---: | ---: | ---: | ---: | ---: |
| block | 134.65 | 11 | -0.029 | -0.034 | 0.06 |
| chill at one end | 114.64 | 11 | -0.024 | -0.023 | 0.05 |
| core through the casting | 112.21 | 11 | -0.026 | -0.028 | 0.05 |
| open riser | 116.78 | 11 | -0.017 | -0.016 | 0.04 |
| riser that does not touch | 101.74 | 11 | -0.019 | -0.015 | 0.04 |
| narrow range, 5 K | 132.14 | 11 | -0.029 | -0.021 | 0.04 |
| freezes at one temperature | 132.01 | 11 | -0.029 | -0.020 | 0.04 |
| alloy conducts 4 times better | 54.59 | 75 | -0.030 | -0.032 | 0.04 |
| sand conducts 3 times better | 83.43 | 3 | -0.009 | -0.012 | 0.03 |
| sand conducts 3 times worse | 266.12 | 37 | -0.047 | -0.054 | 0.08 |
| thin plate, 2 voxels, thick sand | 28.54 | 9 | -0.003 | -0.001 | 0.00 |
| thin plate, no contact resistance | 6.52 | 3 | +0.000 | +0.000 | 0.00 |
| hot spot beside a small chill | 93.30 | 11 | -0.014 | -0.011 | 0.03 |
| side held cold, 2 voxels of sand | 127.96 | 9 | -0.024 | -0.028 | 0.05 |

The heat in the grid and the heat through its outer sides agreed within 1e-15 of the heat of the metal in every case,
and each run gave the same warnings as with equal steps.

## Duration

Castings of realistic size with their automatic voxel spacing or a finer one, 40 mm of sand, on a virtual machine with 4
processors. The times are those of one run each and vary by about 10 %.

| Casting | Threads | Equal steps, s | Long steps, s | Faster | Last, % | Mean, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| box | 1 | 54.4 | 17.7 | 3.1 x | -0.013 | -0.025 |
| neck | 1 | 63.2 | 24.8 | 2.5 x | -0.008 | -0.017 |
| flanged hub | 1 | 33.5 | 17.4 | 1.9 x | -0.011 | -0.017 |
| plate, 1.5 million cells | 1 | 78.3 | 28.1 | 2.8 x | -0.043 | -0.043 |
| box | 4 | 31.0 | 14.7 | 2.1 x | -0.013 | -0.025 |
| flanged hub | 4 | 19.5 | 13.8 | 1.4 x | -0.011 | -0.017 |

- **More threads help less than before.** The part of the solver that records the times of the metal runs on one thread
  and is now a larger share of the run.
- **The number of threads does not change a bit of the result.** Checked on the box and the flanged hub, and in the tests.

The scripts of this page are not in the repository. The tests compare six cases of the same kind with equal steps
(`packages/mrf-solid/tests/test_long_steps.py`).
