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

## `v1_cube_import.mrcast`

A real project file written by the schema-1 code: an imported casting model and no
analysis. `test_mrcast_stored_v1.py` loads it with the current code, so the whole migration
chain from schema 1 runs on it. Like the schema-2 file, it is committed as generated and
must never be rewritten by current code.

- Source commit: `ff470412bf66f11d1925fa364cd357ed85436417` (`CURRENT_SCHEMA_VERSION = 1`;
  its child `a317a47` raised the schema to 2). The commit is not in the history of `main`:
  the first commit of `main` that holds `mrf-project` (`9d575a7`, a squash) already writes
  schema 2. It is reachable from the remote branches `feat/app-orientation` and
  `integration/b-gui-stack`.
- No analysis: the schema-1 command-line tool had only `mrf import` and `mrf info`, and
  `project.json` of schema 1 has no `analyses` list. The test checks the fields it did
  store: the project, the casting model reference, the import provenance step and the
  model file.
- Content: the same 20 mm ASCII STL cube as in `v2_with_analysis.mrcast`
  (`input/cube_20mm.stl`, byte-for-byte the same file, SHA-256 `89e9e458...b8000c`),
  `project.json` (schema version 1, name "Cube 20 mm", original unit `mm`, scale 0.001 m)
  and `provenance.json` (one `import` step). About 1 kB.
- Generated in a throwaway worktree of the source commit; nothing from it is committed:

  ```
  git worktree add --detach <dir> ff47041
  cd <dir>
  uv sync --all-packages --locked
  # copy input/cube_20mm.stl out of v2_with_analysis.mrcast as cube_20mm.stl
  uv run mrf import cube_20mm.stl --unit mm --name "Cube 20 mm" -o v1_cube.mrcast
  ```

  `mrf import` exits with code 0. The file was generated as `v1_cube.mrcast` and renamed
  when it was copied here; the name is not stored in the file.
- The timestamps in the file are those of the generating run (2026-12-09), so regenerating
  gives different values; the test holds literals copied from this file.

## `v3_with_analysis.mrcast`

A real project file written by the schema-3 code, with the mold top, the parting plane, an alloy
and one stored distance-field analysis. `test_mrcast_stored_versions.py` loads it with the current
code. Like the other two, it is committed as generated and must never be rewritten by current code.

- Source commit: `1ea161d2093ae97a3d612fb883ae7093198678ce` of `main` (`CURRENT_SCHEMA_VERSION = 3`).
- Content: the same 20 mm cube, mold top +z, a parting plane 10 mm along it, the alloy id
  `fictitious_steel_a` of the test profile `tests/fixtures/profiles/fictitious_foundry_a`, and an
  analysis with the options of `v2_with_analysis.mrcast`. About 3 kB.
- Generated in a throwaway worktree of the source commit, from `input/cube_20mm.stl` of
  `v2_with_analysis.mrcast`:

  ```
  uv run mrf import cube_20mm.stl --unit mm --name "Cube 20 mm" -o v3_cube.mrcast
  uv run mrf set-mold v3_cube.mrcast --top +z --parting-height 10
  uv run mrf set-alloy v3_cube.mrcast --alloy fictitious_steel_a --profile tests/fixtures/profiles/fictitious_foundry_a
  uv run mrf analyze v3_cube.mrcast --spacing-mm 8 --thinnest-wall-mm 20
  ```

These paths are outside `tests/fixtures/geometry/` and `tests/golden/`, so the manifest guard
(`tools/check_fixtures_manifest.py`) and the golden-file rule do not apply. The models are
synthetic (a cube), so there is no license question.
