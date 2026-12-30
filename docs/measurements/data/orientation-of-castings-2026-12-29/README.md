# Freezing time of invented castings in six orientations (working data, #2408)

Not a finished measurement; no PR. All shapes and materials are invented.

- `shapes.py.txt`: the castings (mm). `make.py.txt` turns them and writes STEP files to `models/`; `meta.json` holds the rotation matrices and the true volumes and areas.
- `ref.py.txt <corr|plain> <spacing mm> <case_pose>...` runs `mrf solidify` with the contact area correction (`corr`) or without it (`plain`). It expects `in.toml` and `materials/` in `../five`.
- Poses: 0 as drawn; 1 = 90 degrees about x; 2 = 45 about z; 3 = 10 about z; 4 = 30 about x, then 20 about z; 5 = 77 about (1, 2, 3).
- `ref_contents.py.txt`: the same as `ref.py.txt`, with a third mode `metal` for the true metal in surface cells (#3131, `feat/true-metal-in-surface-cells` at 8212ce55). `castings_runs.txt`: all runs, one JSON object for each.
- `oblique_castings.py.txt`, `slab_conductivities.py.txt`, `staircase_resistance.py.txt`: where the error left in oblique poses comes from (#3131). They run from the root of that branch; the results of the first two are in the `.txt` files of the same name.
