# A freezing zone measure weighted by heat

Study for [#2708](https://github.com/mrapp-pl/mrfoundry/issues/2708). The rule, the measure and the new cases were
committed before any new case was run, and so was the limit (commits `docs(solid): plan the study` and `fix the limit`).

## Result

**The new measure misses the rule, so the present one stays.** It never missed a bad run, but it is not silent often
enough on the new cases:

| Cases | Runs | Good runs with the present warning | New measure silent in | Needed | Bad runs | Missed |
|---|---|---|---|---|---|---|
| Old | 90 | 15 | 9 | 8 | 45 | 0 |
| New | 36 | 10 | **2** | 5 | 16 | 0 |

- **No other limit passes on both sets.** 1 % and 2 % are silent in 1 and 3 of the 10 new runs. From 3 % on it is 6, but
  then at least 4 bad runs of the old cases are missed.
- **It does what #2708 asked for where the share of the narrow step is small.** It is silent for 7 of the 8 good runs
  with 1 to 50 % of the heat in the last 0.1 K. With a step of 30 or 40 % in a range of 60 K it still warns.
- **It ranks the cells better.** The rank correlation with the error, over 15 094 cells, is 0.88 against 0.69 today.
- **The rule asks for silence where some cells are still wrong.** In 6 of the 8 new good runs that still warn, some
  cells are 6 to 12 % too long although 9 of 10 are within 5 %. In the other 2, a plate with the peritectic-like step,
  no cell is more than 3.2 % too long: there the measure is simply too strict.

The errors are against 32 voxels across the wall, so for narrow parts of the curve they are too small.

## Small shares of the metal

All 126 runs. The present warning came in 110, in 47 of them without another grid warning.

| Share of the metal named today | Runs | Bad runs | Largest error in the named cells (%) |
|---|---|---|---|
| up to 1 % | 2 | 0 | +10 |
| 1 to 5 % | 2 | 0 | +4 |
| 5 to 10 % | 2 | 0 | +26 |
| 10 to 25 % | 8 | 0 | +16 |
| 25 to 50 % | 15 | 8 | +66 |
| above 50 % | 81 | 51 | +484 |

Hiding the warning up to 1 % would remove 2 of 110 warnings, so it does not solve the problem. Two runs are also too few
to call such a warning useless: their named cells were up to 8 and 10 % too long. This table was made after the runs and
tests no rule.

## Rule, fixed in advance

A run is *good* if 9 of 10 metal cells have a local solidification time within 5 % of the reference, and *bad* if more
than 1 of 10 cells is more than 15 % too long. A run warns if at least one cell is above the limit of the measure. The
new measure replaces the present one only if, on the old and on the new cases:

- it is silent for at least half of the good runs in which the present warning comes, and
- it is never silent for a bad run.

## Measure

`excess` in `tools/freezing_zone_by_heat_study.py`: the expected error of the local time, from the whole enthalpy curve
and the temperature step per voxel. It has no fitted factor. Only its limit is chosen, on the old cases.

## New cases

The 12 cases of `new_cases` in the tool, each with 4, 8 and 16 voxels across the wall: a peritectic-like step (plate,
cube, chill), a eutectic share of 5, 15 and 40 % (plate, T joint, cube, chill), a long tail (cube, chill) and an even
range of 30 K. All are fictitious.

## Limit, chosen on the old cases

**1.5 %**, before any new case was run. With it the new measure is silent in 9 of the 15 good runs in which the present
warning comes, and in none of the 45 bad ones. The choice is narrow: 1 % is silent in only 7, and 2 % misses a bad run.
