# Margin between riser and casting (study, not merged)

Scratch scripts and data of the study in issue #2480. All materials and sizes are fictitious. 2D half model, symmetric about x = 0: a block casting, an optional neck and a riser on top, sand around. The scripts are not reviewed and not in the style of the repository.

- `margin_fits.py cal 0 1`: sizes in whole voxels. `s`, `a`, `b` are the runs on the grid, on 2 times and on 4 times finer grids: last time of the casting, last time of the riser, and two values more. Reference: `b + (b - a) / 2`.
- `margin_does_not_fit.py off 0 1`: sizes `g` in quarter voxels: half width and height of casting, neck, riser. `s`: 4 positions of the grid, moved by a quarter voxel along the height only. `b`: the exact sizes on a grid 4 times finer. Each entry: time of casting, time of riser, cells of casting, cells of riser.
- `margin_rounded_reference.py off 0 1`: `q`, for each position the body that the voxels show, on a grid 4 times finer.

The numbers 0 1 mean part 0 of 1. A script writes to the current directory and skips the cases that its file already holds. The metal is not in the files: it is drawn again from the seed, so run the scripts to get it. The sets `new` (60 cases) and `offnew` (the first 50 of 80, in order) are the cases on which the three claims in the issue were judged.
