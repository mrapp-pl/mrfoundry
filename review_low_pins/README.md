Scripts of the review of the low pin search (issue #3143). Run them in this folder with the Python of
the worktree under test. All shapes are made up.

- `sq.py`: a square pin whose foot edges have one more vertex. `g.py`: round pins with split edges.
- `f.py SEED COUNT`: random pins; checks width, height limit and that the ball is free and in the metal.
- `h2.py`: `mrf analyze` with a wide and a low pin (names of two worktrees inside). `hc.py`: hot spot
  convergence. `cmp.py`: compares two outputs of the 480 wall runs.
