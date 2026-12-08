# Test data of `mrf-project`

## `v2_with_analysis.mrcast`

A real project file written by the schema-2 code, with one stored distance-field analysis
and its results file. `test_mrcast_stored_v2.py` loads it with the current code. The file
is committed as generated and must never be rewritten by current code (that would make it
a current-schema file and the test meaningless).

- Source commit: `2f54dd8926f46b0a6abf4344131c21d00faec5cb` (`CURRENT_SCHEMA_VERSION = 2`;
  its child `c3ffff4` raised the schema to 3).
- Content: a 20 mm cube (`input/cube_20mm.stl`, 8 vertices, 12 triangles, corners at 0 and
  20 mm, outward-facing, ASCII STL), a 5 x 5 x 5 voxel grid (an explicit 8 mm spacing
  request; the grid gets 6.67 mm voxels) and a given thinnest wall of 20 mm, so the analysis
  carries one `out_of_range` warning, plus `results/distance_field_001.npz`. About 2.7 kB.
- Generated in a throwaway worktree of the source commit; nothing from it is committed:

  ```
  git worktree add <dir> 2f54dd8
  cd <dir>
  # write cube_20mm.stl (the cube above) with a few lines of Python
  uv run mrf import cube_20mm.stl --unit mm --name "Cube 20 mm" -o v2_with_analysis.mrcast
  uv run mrf analyze v2_with_analysis.mrcast --spacing-mm 8 --thinnest-wall-mm 20
  ```

  `mrf analyze` exits with code 9 because of the warning; the file is written.
- The timestamps and timings in the file are those of the generating run (2026-12-08), so
  regenerating gives different values; the test holds literals copied from this file.

This path is outside `tests/fixtures/geometry/` and `tests/golden/`, so the manifest guard
(`tools/check_fixtures_manifest.py`) and the golden-file rule do not apply. The model is
synthetic (a cube), so there is no license question.
