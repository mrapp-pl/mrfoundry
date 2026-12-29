# Study: where the time of the solidification solver goes

Study only: not meant for main, no change to the solver. Invented castings and materials, 40 mm of sand, 4-CPU cloud machine, `NativeUpdateStep`, one thread unless stated.

## Result

At one thread, 3 to 5 times faster looks realistic with an explicit solver (estimate, see below), with times that differ by about 0.02 % at the last point to freeze and 0.05 % in the mean. No implicit step is needed for that. Two levers give it:

1. **A longer time step.** Runs use half of the stable step (`DEFAULT_SAFETY_FACTOR` = 0.5).
2. **Steps of different length.** The metal sets the step for all cells, but only 4 to 10 % of the cells are metal. The sand could take steps about 12 times as long (with this alloy and sand).

## Profile (about 0.5 M cells, one thread)

| Casting | Metal cells | Run | Steps | Step itself | Records between steps | Preparation |
| --- | --- | --- | --- | --- | --- | --- |
| box | 7.9 % | 55 s | 11,075 | 89 % | 11 % | 1.4 s |
| neck | 9.8 % | 67 s | 12,045 | 87 % | 13 % | 0.5 s |
| flanged hub | 6.0 % | 32 s | 5,730 | 88 % | 12 % | 0.4 s |

There is no output during these runs, only the state at the end.

**Threads:** 4 threads make the step 1.7 to 2.2 times faster in a run, and up to 2.4 times on its own (4.1 to 1.7 ms). Little of the rest is waiting: four separate one-thread processes slow each other down as much (4.1 to 7.0 ms each). Below about 50,000 cells threads gain almost nothing. The result has the same bits with any number of threads, but the default of `mrf solidify` is 1.

**Quiet sand:** averaged over the run, 4 to 10 % of the sand cells keep exactly the same enthalpy in a step, nearly all of them at the start. 18 to 43 % change by less than 0.001 K/s. Skipping cells is therefore worth little, and only the first group keeps the same bits. Not prototyped.

## What a faster step brings

Against today's solver on the same grid. "Times" are the last solidification time, the mean over all metal cells, and the difference that 99 % of the cells stay below.

| Casting | Variant | Run | Expected in C++ | Last | Mean | 99 % of cells |
| --- | --- | --- | --- | --- | --- | --- |
| box | today | 60 s | | | | |
| | factor 0.75 | 37 s | 37 s | 0.000 % | −0.004 % | 0.05 % |
| | factor 0.75, sand 11 times as long | 16 s | 12 s | −0.021 % | −0.048 % | 0.24 % |
| neck | today | 65 s | | | | |
| | factor 0.75 | 44 s | 44 s | 0.000 % | −0.004 % | 0.06 % |
| | factor 0.75, sand 11 times as long | 23 s | 17 s | −0.014 % | −0.035 % | 0.19 % |
| flanged hub | today | 37 s | | | | |
| | factor 0.75 | 26 s | 26 s | +0.001 % | −0.007 % | 0.07 % |
| | factor 0.75, sand 11 times as long | 16 s | 12 s | −0.019 % | −0.041 % | 0.20 % |

"Expected in C++" is the measured run without the time that the prototype spends in Python on copying and on the heat between the two regions. It is an estimate, not a measurement.

Thin castings, with sand steps 11 times as long at today's factor 0.5: plate (1.5 M cells, whole run) 77 to 30 s, last time −0.05 % and the last point two voxels further; cast bracket (1.7 M cells, first 60 s of the casting only) 75 to 36 s, 99 % of the cells within 0.14 %.

**Heat balance:** closed to rounding in every run on box, neck and flanged hub at factor 0.5, where I checked it. The prototype takes the heat through the faces between both regions from the short steps and gives it to the sand in the long one. A run that stops within a long step holds a little heat that the sand has not received yet; a real implementation has to finish that step.

**Memory:** 2 to 11 MB more in the prototype, for the second copy of the box around the metal.

**With one step each, the prototype gives the times of today's solver** (differences 0.000 %).

## Limits

- **Factor close to 1 is not safe.** In the solver test with one hot cell among cold ones, the cell swings by 31 K at 0.9 and by 72 K at 0.95, and not at all up to 0.8. The solidification times do not show it (0.95: last time within 0.01 %). Above 0.5 the argument in the docstring of `DEFAULT_SAFETY_FACTOR` no longer rules a swing out.
- The factor 12 comes from this alloy and this sand. It follows the ratio of their diffusivities, so another alloy has another one.
- The short steps cover the box around all metal, 7 to 22 % of the cells here. For a spread-out casting it is larger and the gain smaller. A region that follows the metal more closely would help.
- Sand at a temperature sensor, chills, cores, open tops and outer conditions were not tested. The prototype refuses outer conditions.
- Runs of the same case differed by up to about 20 % in time.

## Implicit step

Not prototyped. After the two levers, the short steps in the metal box take about 40 to 60 % of the expected time, so an implicit step in the metal could save at most that part. It would need an iteration for the latent heat, and long steps make the time at which a cell freezes less exact.

## Files

`lts.py` is the prototype, `prof.py` and `thr.py` the profile, `limits.py` the step limits and the quiet sand, `run_lts.py`, `sf.py`, `sf8.py` and `final.py` the comparisons, `swing.py` the swing. They read castings and a fictitious profile from `study_data`, which is not in the repository.
