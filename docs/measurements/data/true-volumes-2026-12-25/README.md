# True volumes and contact areas of voxel bodies (study, not merged)

Scratch scripts and data of the study in issue #2480. All materials and sizes are fictitious. The scripts are not reviewed, are not in the style of the repository and contain paths of the machine they ran on. They need the folder `riser-margin-2026-12-24` of the branch `study/riser-margin`.

Methods: `s` whole voxels (today), `v2` true volume per body, `v3` true volume per body and true contact area per pair of bodies, `v4` surface voxels whose walls are moved to their true position. "Margin" is the riser time minus the casting time, over the longer of the two, in percentage points.

- `variants.py`: all methods on the 53 cases of `margin_does_not_fit.py`.
- `fresh.py blocks`: new cases (seed 4801), along the grid at 4 positions and turned on the grid by 3 angles. Only cases whose sand needs at most 16 voxels.
- `fresh.py round`: round bars against the radial solution of `tools/radial_solidification.py`.

## Predictions, written before `fresh.py` was run

1. **Along the grid:** today at least 5 % of the cases say "riser later" where the true margin is below -1 point. With `v3` at most 2.5 % do, and no false margin is above 2 points.
2. **Along the grid:** the median error of the margin with `v3` is at most 0.8 of that of today.
3. **Turned on the grid:** the median error of the margin with `v3` is smaller than that of today.
4. **Round bars:** the median error of the time with `v3` is smaller than that of today, and the spread over 4 positions is less than half.

## What became of the predictions

1. **Partly wrong.** Today 2 of 93 cases (2 %) have the wrong order, not at least 5 %. With `v3` also 2 of 93 (2.2 %), within the limit of 2.5 %, but the largest false margin is 2.4 points, above the limit of 2.
2. **Right.** Median error of the margin 1.6 points with `v3`, 2.5 today.
3. **Right, but by nothing that counts:** 1.09 against 1.13 points.
4. **Half wrong.** The median error of the time is 17.9 % with `v3` and 5.3 % today. The spread over the positions is less than half, as predicted (1.9 against 5.1 points).

## Added after the predictions

- `v3r` (`extra.py`): like `v3`, but the area factor acts only on the contact resistance, as in the branch `wip/solid-contact-area`.
- 3D blocks (`extra.py 3d`, `moved3d.py`): 13 cases. The runs were stopped there because of their duration.
- `volumes.py`: volume of each body and thickness of the walls on the automatic grid, 150 invented castings.
- `which_warning.py`: which warning would have named the runs with a wrong order.
- The first runs of the round bars were thrown away: the arguments of the reference were in the wrong order.
