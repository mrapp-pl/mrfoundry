# A freezing zone measure weighted by heat

Study for [#2708](https://github.com/mrapp-pl/mrfoundry/issues/2708). **Plan, written before the new cases were run.**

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
