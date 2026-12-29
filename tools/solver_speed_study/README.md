# Study: where the time of the solidification solver goes

Study only: not meant for main, no change to the solver. Invented castings and materials, 40 mm of sand, 4-CPU cloud machine, `NativeUpdateStep`, one thread unless stated.

## Result

At one thread, about 3 to 4 times faster looks realistic with an explicit solver (estimate; part 2 has the final figures), with times that differ by about 0.02 % at the last point to freeze and 0.05 % in the mean. No implicit step is needed for that. Two levers give it:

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
- The first prototype refuses outer conditions. Part 2 covers chills, cores, open tops and other materials.
- Runs of the same case differed by up to about 20 % in time.

## Implicit step

Not prototyped. After the two levers, the short steps in the metal box take about 40 to 60 % of the expected time, so an implicit step in the metal could save at most that part. It would need an iteration for the latent heat, and long steps make the time at which a cell freezes less exact.

## Part 2: other bodies and materials, worst cases, theory

`lts2.py` chooses the region of the short steps itself: the box around all metal and around every cell whose own step limit is below the long step. "Long step" is the step of the sand.

### Stability of the split (derived)

Let every cell keep a step below its own limit, `dt <= V*C/S` with the smallest heat capacity `C` and the sum `S` of the largest conductances of the cell. The limit of the solver uses the same quantities. During a long step the sand keeps its old temperature `T` for the metal, and the heat through the faces between both regions is added up. If all temperatures are at most `M`, a sand cell receives at most `dt_long * S * (M - T)`, which is at most `V*C*(M - T)`: it cannot pass `M`. The same holds below and for the metal cells in every short step. So **no temperature leaves its range at any ratio of the steps, as long as the long step is within the limit of the sand cells**. In the 14 cases below all temperatures stayed within 300 to 1800 K.

### Accuracy of the split (measured only)

14 cases with invented materials, 3 mm voxels, small castings: block, chill, core, open riser, riser that does not touch, freezing range of 5 K, freezing at one temperature, alloy with 4 times the conductivity, sand with 3 times and a third of it, thin plate of 2 voxels in thick sand with and without contact resistance, hot spot beside a small chill, side held cold behind 2 voxels of sand.

- The split makes the times shorter. The last point to freeze is at most 0.11 long steps early, any single cell at most 0.14.
- The error against today's solver does **not** always stay below 0.1 %: 0.1 % at the last point for the thin plate and for the alloy with the high conductivity, up to 0.12 % in the mean.
- **With the long step also limited to 1 % of the time since pouring**, it stays below 0.05 % for the last point and the mean in all 14 cases (factor 0.5). It costs a few hundred more long steps. I have no proof of a bound for every casting.
- The heat balance closes to 1e-15 of the heat of the metal in all cases. The last point to freeze stays in the same voxel as today. Casting and riser separately are no worse than the last point overall.

### Factor above 0.5

- **One hot cell in a uniform material (derived).** After one step it keeps `1 - f` of its excess, after two `(1-f)^2 + f^2 * sum(w_i^2)`, with `w_i` the share of neighbor `i` in the conductances. It warms again when `f > 1 / (1 + sum(w_i^2))`: 2/3 in a row of cells, 4/5 in a sheet, 6/7 = 0.857 for cubic voxels. Measured first factor with a rise, in steps of 0.01: 0.67, 0.81, 0.86. That is why nothing happened at 0.8. For any proportions of the voxels the value is at least 2/3.
- **Any other pattern (derived, constant conductances).** A disturbance is multiplied by a number from `1 - 2f` to 1 in each step (see `DEFAULT_SAFETY_FACTOR`). Above 0.5 it can change its sign, but it shrinks at least to `2f - 1` of its size: a third at 2/3, half at 0.75. Two cells alone can already overshoot above 0.5.
- **Latent heat cannot make it worse (derived, constant conductances).** The range comes from the smallest heat capacity. A freezing cell has a larger one, or its temperature does not move at all, and this only moves the multiplier closer to 1. Measured: with latent heat the hot cell rises only from 0.90 on, or never.
- **Whole castings (measured).** In 7 of the cases no swing appeared at any factor up to 1. In two of them some metal cells warm by up to 0.06 K in a step, also at 0.5 and in proportion to the step, so that is no swing.
- **Accuracy (measured).** Factor 0.75 changed the last time by at most 0.05 % against today in 13 of the 14 cases. The exception is the thin plate without contact resistance, which freezes in 6.5 s, 90 steps: today's own step error there is 0.37 % (against steps 8 times shorter), and factor 0.75 makes it 0.58 %.
- A conductivity that changes several times over between two neighbors is not covered, as today.

### The order: with or without the longer step

About 0.5 M cells (plate 1.5 M), one thread, long step limited to 1 % of the time. "Expected" as above, an estimate for C++. Differences against today's solver.

| Casting | Today | Factor 0.75 only | Split at 0.5: measured / expected | last / mean | Split at 0.75: measured / expected | last / mean |
| --- | --- | --- | --- | --- | --- | --- |
| box | 58 s | 41 s | 30 / 20 s | −0.013 / −0.025 % | 19 / 13 s | −0.018 / −0.039 % |
| neck | 60 s | 40 s | 34 / 24 s | −0.009 / −0.018 % | 24 / 17 s | −0.012 / −0.029 % |
| flanged hub | 35 s | 22 s | 24 / 17 s | −0.011 / −0.017 % | 17 / 12 s | −0.014 / −0.028 % |
| plate | 76 s | 50 s | 41 / 27 s | −0.044 / −0.044 % | not run | |

The split at 0.5 is 2.0 to 2.8 times faster (expected) and keeps the reasoning behind today's factor. The factor 0.75 adds 1.4 times on top. The two do not depend on each other.

## Files

`lts.py` is the prototype, `prof.py` and `thr.py` the profile, `limits.py` the step limits and the quiet sand, `run_lts.py`, `sf.py`, `sf8.py` and `final.py` the comparisons, `swing.py` the swing. Part 2: `lts2.py` is the prototype, `cases.py` the cases, `gaps.py` and `gaps2.py` their runs (results in the `.txt` files), `theory.py` the factor, `big2.py` the last table. They read castings and a fictitious profile from `study_data`, which is not in the repository.
