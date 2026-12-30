# Partly filled metal cells (working data, #3131)

Not a finished measurement; no PR and no change of the solver. All shapes and materials are invented. The results are in issue #3131.

- `wall.py.txt`: endless wall on a voxel grid, one value for each layer of voxels. `today`: as the solver; `heat-m`: the metal cells hold the true amount of metal; `heat`: the same for the sand; `full`: also the heat path split at the wall, with the nodes at the voxel centers.
- `cut.py.txt`: the same wall with real cut cells, a metal and a sand node in each cut voxel, and merging of small parts.
- `w2`, `w3`: the tables for the walls. `core`: little sand. `q5`: gradient, cooling rate and Niyama value.
- `b3.py.txt` with `k.c.txt`: a small solver of its own for castings, with `common.py.txt` for the shapes (from the shapes of `study/orientation-of-castings`, tessellated into `orient/*.npz`, not stored here). `MAT=A17` selects the materials of that study.
- `q1234`, `two`: contents of the cells, volume, thin bodies, two bodies that touch.
