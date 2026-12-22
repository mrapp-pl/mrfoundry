# Sources of the numbers in the HTML report (N4)

Audit of the rule "every number has a source" on the HTML report of a sample project. Every number shown in the report text is put in one of four classes by `tools/report_number_audit.py` (the classes and the extraction rules are in its docstring):

| Class | Meaning |
|---|---|
| a | measured: a converted value with its exact stored SI value in `data-si`, not a method result |
| b | method result: a `data-si` value whose quantity has a row for the same analysis in "Sources and validity ranges" |
| c | identifier: hash, timestamp, version, file name or path, row label, analysis number, heading |
| d | unclassified: every other number (no `data-si` and no source row) |

Nothing in the report code was changed. Only the default HTML is audited; the print variant used for the PDF (`for_print=True`) is not.

## How it was run

Run on 2026-12-17 in a Linux cloud container, on `main` at commit `4f5e892`. The sample project is the T0 plate (100 x 100 x 20 mm, a demo solid of `tools/make_t0_models.py`, not a validation case), imported from its STEP file. From an empty directory:

```sh
uv run python tools/make_t0_models.py . --solids plate
uv run mrf import plate.step -o plate.mrcast
uv run mrf set-mold plate.mrcast --top +z --parting-height 0
uv run mrf analyze plate.mrcast
uv run python tools/report_number_audit.py plate.mrcast --json audit.json --markdown audit.md
```

(`uv run --project <repo>` from outside the repository.) The analysis is `mrfoundry.analysis.distance_field` v4 with the modulus method `mrfoundry.analysis.modulus.region_volume_over_cooling_area` v3, automatic spacing (settled after 3 grid passes), no warnings. Timestamps and hashes in the table below are those of this run; a new run gives other timestamps and timings, and so another hash of the project file; the results file and its hashes did not change between two runs of the recipe.

This page replaces the first run of 2026-12-08 (commit `00f8276`, 155 numbers, 93 of them in class d). Since then the report prints the grid provenance as a table instead of JSON and gives a `data-si` value to most of the stored numbers that had none; the 3 components of the mold top direction became class c, and the modulus method went from v2 to v3. So the counts below differ.

## Result

| Class | Count |
|---|---:|
| a measured (data-si) | 98 |
| b method result (source row) | 6 |
| c identifier | 102 |
| d unclassified | 0 |
| total | 206 |

### Findings

1. **The bibliography is empty.** `docs/theory/refs.bib` has 0 entries (only its header comment), and `SOURCE_KEYS` in `packages/mrf-report/src/mrfoundry/report/html.py` has 0 entries. `data/constants/` and `data/materials/` hold only their `README.md`, which say that every value cites a key of `refs.bib`; no data file cites one yet. So no number in the report can have a literature source key today. No source was added or guessed here.
2. **Class d is empty.** Every number of the sample report is either an identifier or has a `data-si` value.
3. **Class b (6 numbers):** the largest distance (11.4286 mm) and the solidification modulus (7.14286 mm) show `TODO(source): no source recorded`. The estimated thinnest wall (20 mm), its uncertainty (6.45161 mm, shown twice: in the analysis and in "Assumptions") and the 6.2 voxels across it are marked as our own method (`mrfoundry.mesh.resolution`), so no literature source applies. The 6.2 voxels across stand in the "Thinnest wall" row, so the tool gives them that row's source. Every source row says "none recorded" for the validity range.
4. **Class a (98 numbers), by where they stand:**
   - 64 in the grid provenance table: the stored lengths and volumes in SI, fractions, voxel counts, grid shapes, the origin, the padding and the cell limit of the final grid and of its 3 estimate passes.
   - 13 in the model import: the scale to meters, the parting plane offset and the 11 parameters of the stored import step (scale to meters, the STEP reader deflections, two reader counters, vertex and triangle count, extents in m).
   - 18 in the analysis: the input length unit, 3 grid dimensions, 3 voxel spacings, the modulus volume, cooling, contact and unattributed areas, the reference model volume, the voxels required across the wall and 5 timings.
   - 2 counts in the project summary and 1 "voxels required across the wall" in "Assumptions".

   Class a means only that the number carries its stored value in `data-si` and has no source row. It also holds stored settings (the voxels required across the wall, the requested spacing, the cell limit), timings and counts, not only quantities measured from the geometry. The grid provenance table also repeats method results without a source row: the thinnest wall of the final grid and of each of the 3 estimate passes (4 values), its uncertainty and the voxels across it (rows 85, 114, 143, 156, 157 and 158). The same quantities are class b where the analysis shows them (finding 3); here they are class a. The report's sources section says that volume, area, grid size, spacings and hashes are measured from the stored geometry and are not method results; it does not name the other kinds. Whether they need more than their stored value is a decision for the report owner; this audit only lists them.
5. **Class c (102 numbers):** 49 row labels (48 estimate pass indices in the grid provenance table and 1 in "Software and schema versions"), 27 versions, 10 SHA-256 hashes, 7 analysis numbers or row keys, 5 timestamps, 3 components of the mold top unit vector and 1 heading number.
6. **Not counted:** digits after a hyphen or a dot, or joined to letters or an underscore (`rev-2`, `10mm`, `field_001`), are part of a word. In this sample report such forms stand only in units (`cm3`, `m2`), grid provenance and workflow step parameter keys (`mesh_volume_m3`, `source_sha256`), the results file name (`results/distance_field_001.npz`, 3 times: in the outputs of the analysis step under "Workflow steps", in the "Results file" row of "Analysis 1" and under "Hashes"), the git commit in the "Build commit" row of "Software and schema versions" (40 hexadecimal characters, so not a SHA-256 hash) and `SHA-256`. The SHA-256 hashes and the timestamps are counted (finding 5). A project name, another file name or a warning message could hide a number the same way.

## Every number of the sample report

The table is the `audit.md` output of the run above, from its per-number table on.

| # | Number | Class | Section | Context | Detail |
|---:|---|---|---|---|---|
| 1 | `3` | c | Project | Schema version | version |
| 2 | `2026-12-17T10:24:16.968463+00:00` | c | Project | Created | timestamp |
| 3 | `2026-12-17T10:24:20.233802+00:00` | c | Project | Modified | timestamp |
| 4 | `1` | a | Project | Stored analyses | data-si 1 |
| 5 | `0` | a | Project | Warnings in all analyses | data-si 0 |
| 6 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Model import | Model file SHA-256 | SHA-256 hash |
| 7 | `0.001` | a | Model import | Scale to meters | data-si 0.001 m |
| 8 | `0` | c | Model import | Mold top direction | unit vector component (a direction in model coordinates) |
| 9 | `0` | c | Model import | Mold top direction | unit vector component (a direction in model coordinates) |
| 10 | `1` | c | Model import | Mold top direction | unit vector component (a direction in model coordinates) |
| 11 | `0` | a | Model import | Parting plane | data-si 0.0 m |
| 12 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Model import | CAD solid | SHA-256 hash |
| 13 | `2026-12-17T10:24:16.968252+00:00` | c | Model import | import | timestamp |
| 14 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Model import | import, parameter source_sha256 | SHA-256 hash |
| 15 | `0.001` | a | Model import | import, parameter scale_to_m | data-si 0.001 m |
| 16 | `0.00014282887663256337` | a | Model import | import, parameter reader_linear_deflection_m | data-si 0.00014282887663256337 m |
| 17 | `0.5` | a | Model import | import, parameter reader_angular_deflection_rad | data-si 0.5 rad |
| 18 | `0.001` | a | Model import | import, parameter reader_relative_linear_deflection | data-si 0.001 |
| 19 | `0` | a | Model import | import, parameter reader_collapsed_triangles_removed | data-si 0 |
| 20 | `0` | a | Model import | import, parameter reader_touching_body_edges_separated | data-si 0 |
| 21 | `8` | a | Model import | import, parameter vertex_count | data-si 8 |
| 22 | `12` | a | Model import | import, parameter triangle_count | data-si 12 |
| 23 | `0.1` | a | Model import | import, parameter extent_x_m | data-si 0.1 m |
| 24 | `0.1` | a | Model import | import, parameter extent_y_m | data-si 0.1 m |
| 25 | `0.02` | a | Model import | import, parameter extent_z_m | data-si 0.02 m |
| 26 | `2026-12-17T10:24:20.233802+00:00` | c | Model import | analysis | timestamp |
| 27 | `4` | c | Model import | analysis, parameter analysis_version | version |
| 28 | `3` | c | Model import | analysis, parameter modulus_method_version | version |
| 29 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | <h2> | heading or title |
| 30 | `v4` | c | Analysis 1: mrfoundry.analysis.distance_field | Analysis | version |
| 31 | `2026-12-17T10:24:20.233802+00:00` | c | Analysis 1: mrfoundry.analysis.distance_field | Run at (UTC) | timestamp |
| 32 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Analysis 1: mrfoundry.analysis.distance_field | Input model SHA-256 | SHA-256 hash |
| 33 | `0.001` | a | Analysis 1: mrfoundry.analysis.distance_field | Input length unit | data-si 0.001 m |
| 34 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | Grid | data-si 33 |
| 35 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | Grid | data-si 33 |
| 36 | `9` | a | Analysis 1: mrfoundry.analysis.distance_field | Grid | data-si 9 |
| 37 | `3.22581` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.0032258064516129032 m |
| 38 | `3.22581` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.0032258064516129032 m |
| 39 | `2.85714` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.002857142857142857 m |
| 40 | `20` | b | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | Thinnest wall, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 41 | `6.45161` | b | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | Thinnest wall uncertainty, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 42 | `6.2` | b | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | Thinnest wall, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 43 | `11.4286` | b | Analysis 1: mrfoundry.analysis.distance_field | Largest distance | Largest distance, analysis 1: TODO(source): no source recorded (method: mrfoundry.analysis.distance_field v4) |
| 44 | `7.14286` | b | Analysis 1: mrfoundry.analysis.distance_field | Solidification modulus | Solidification modulus, analysis 1: TODO(source): no source recorded (method: mrfoundry.analysis.modulus.region_volume_over_cooling_area v3) |
| 45 | `v3` | c | Analysis 1: mrfoundry.analysis.distance_field | Modulus method | version |
| 46 | `200` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus volume V | data-si 0.0002 m3 |
| 47 | `280` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus cooling area A | data-si 0.027999999999990817 m2 |
| 48 | `0` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus contact area | data-si 0.0 m2 |
| 49 | `0` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus unattributed area | data-si 0.0 m2 |
| 50 | `200` | a | Analysis 1: mrfoundry.analysis.distance_field | Model volume (reference) | data-si 0.00020000000000000006 m3 |
| 51 | `4` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxels required across the wall | data-si 4.0 |
| 52 | `0.902` | a | Analysis 1: mrfoundry.analysis.distance_field | Timings | data-si 0.9019256810000087 s |
| 53 | `0.107` | a | Analysis 1: mrfoundry.analysis.distance_field | Timings | data-si 0.10715305199998681 s |
| 54 | `0.018` | a | Analysis 1: mrfoundry.analysis.distance_field | Timings | data-si 0.01777270600000236 s |
| 55 | `0.008` | a | Analysis 1: mrfoundry.analysis.distance_field | Timings | data-si 0.00789699400000643 s |
| 56 | `0.000` | a | Analysis 1: mrfoundry.analysis.distance_field | Timings | data-si 0.0004768959999950084 s |
| 57 | `ea177ca778ff4dada41391bc8e84ff9763be46b72d2aa4e3dbf0a8f8ad0ad40d` | c | Analysis 1: mrfoundry.analysis.distance_field | Results file | SHA-256 hash |
| 58 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 59 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 60 | `0.00020000000000000006` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.mesh_volume_m3 | data-si 0.00020000000000000006 m3 |
| 61 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 62 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 63 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 64 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.thin_section_fraction | data-si 0.0 |
| 65 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 66 | `0.01` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.thin_section_m | data-si 0.01 m |
| 67 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 68 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 69 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.unresolved_gap_fraction | data-si 0.0 |
| 70 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 71 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.unresolved_surface_fraction | data-si 0.0 |
| 72 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 73 | `-1.35525271560688e-16` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.volume_deviation | data-si -1.35525271560688e-16 |
| 74 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 75 | `0.00020000000000000004` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].fill_check.voxel_volume_m3 | data-si 0.00020000000000000004 m3 |
| 76 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 77 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 78 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 79 | `42` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].shape | data-si 42 |
| 80 | `42` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].shape | data-si 42 |
| 81 | `10` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].shape | data-si 10 |
| 82 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 83 | `0.0025` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].spacing_m | data-si 0.0025 m |
| 84 | `0` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 85 | `0.019999999552965164` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[0].thinnest_wall_m | data-si 0.019999999552965164 m |
| 86 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 87 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].change_voxels | data-si 0.0 |
| 88 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 89 | `0.00020000000000000006` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.mesh_volume_m3 | data-si 0.00020000000000000006 m3 |
| 90 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 91 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 92 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 93 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.thin_section_fraction | data-si 0.0 |
| 94 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 95 | `0.013793103448275864` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.thin_section_m | data-si 0.013793103448275864 m |
| 96 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 97 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 98 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.unresolved_gap_fraction | data-si 0.0 |
| 99 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 100 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.unresolved_surface_fraction | data-si 0.0 |
| 101 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 102 | `1.35525271560688e-16` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.volume_deviation | data-si 1.35525271560688e-16 |
| 103 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 104 | `0.0002000000000000001` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].fill_check.voxel_volume_m3 | data-si 0.0002000000000000001 m3 |
| 105 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 106 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 107 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 108 | `31` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].shape | data-si 31 |
| 109 | `31` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].shape | data-si 31 |
| 110 | `8` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].shape | data-si 8 |
| 111 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 112 | `0.003448275862068966` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].spacing_m | data-si 0.003448275862068966 m |
| 113 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 114 | `0.019999999552965164` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[1].thinnest_wall_m | data-si 0.019999999552965164 m |
| 115 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 116 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].change_voxels | data-si 0.0 |
| 117 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 118 | `0.00020000000000000006` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.mesh_volume_m3 | data-si 0.00020000000000000006 m3 |
| 119 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 120 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 121 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 122 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.thin_section_fraction | data-si 0.0 |
| 123 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 124 | `0.012903225806451613` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.thin_section_m | data-si 0.012903225806451613 m |
| 125 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 126 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 127 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.unresolved_gap_fraction | data-si 0.0 |
| 128 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 129 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.unresolved_surface_fraction | data-si 0.0 |
| 130 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 131 | `-2.71050543121376e-16` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.volume_deviation | data-si -2.71050543121376e-16 |
| 132 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 133 | `0.0002` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].fill_check.voxel_volume_m3 | data-si 0.0002 m3 |
| 134 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 135 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 136 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 137 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].shape | data-si 33 |
| 138 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].shape | data-si 33 |
| 139 | `9` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].shape | data-si 9 |
| 140 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 141 | `0.0032258064516129032` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].spacing_m | data-si 0.0032258064516129032 m |
| 142 | `2` | c | Analysis 1: mrfoundry.analysis.distance_field | row label | row or column label |
| 143 | `0.019999999552965164` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.estimate_passes[2].thinnest_wall_m | data-si 0.019999999552965164 m |
| 144 | `0.00020000000000000006` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.mesh_volume_m3 | data-si 0.00020000000000000006 m3 |
| 145 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.thin_section_fraction | data-si 0.0 |
| 146 | `0.012903225806451613` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.thin_section_m | data-si 0.012903225806451613 m |
| 147 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.unresolved_gap_fraction | data-si 0.0 |
| 148 | `0.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.unresolved_surface_fraction | data-si 0.0 |
| 149 | `-2.71050543121376e-16` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.volume_deviation | data-si -2.71050543121376e-16 |
| 150 | `0.0002` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.fill_check.voxel_volume_m3 | data-si 0.0002 m3 |
| 151 | `100000000` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.max_cells | data-si 100000000 |
| 152 | `4.0` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.min_voxels_across_wall | data-si 4.0 |
| 153 | `0.0032840722495894913` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.requested_spacing_m | data-si 0.0032840722495894913 m |
| 154 | `0.0032840722495894913` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.requested_spacing_m | data-si 0.0032840722495894913 m |
| 155 | `0.0032840722495894913` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.requested_spacing_m | data-si 0.0032840722495894913 m |
| 156 | `0.019999999552965164` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.thinnest_wall_m | data-si 0.019999999552965164 m |
| 157 | `0.0064516129032258064` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.thinnest_wall_uncertainty_m | data-si 0.0064516129032258064 m |
| 158 | `6.199999861419201` | a | Analysis 1: mrfoundry.analysis.distance_field | generation.voxels_across_thinnest_wall | data-si 6.199999861419201 |
| 159 | `0.0.0` | c | Analysis 1: mrfoundry.analysis.distance_field | generator.package_version | version |
| 160 | `7` | c | Analysis 1: mrfoundry.analysis.distance_field | generator.version | version |
| 161 | `6727` | a | Analysis 1: mrfoundry.analysis.distance_field | inside_cells | data-si 6727 |
| 162 | `0d0db35103c7eabc55bd9defdf1915cfef76479c0d30b9a552d122d06dcd6e6b` | c | Analysis 1: mrfoundry.analysis.distance_field | mask_sha256 | SHA-256 hash |
| 163 | `-0.05322580645161291` | a | Analysis 1: mrfoundry.analysis.distance_field | origin_m | data-si -0.05322580645161291 m |
| 164 | `-0.05322580645161291` | a | Analysis 1: mrfoundry.analysis.distance_field | origin_m | data-si -0.05322580645161291 m |
| 165 | `-0.012857142857142857` | a | Analysis 1: mrfoundry.analysis.distance_field | origin_m | data-si -0.012857142857142857 m |
| 166 | `1` | a | Analysis 1: mrfoundry.analysis.distance_field | padding_voxels | data-si 1 |
| 167 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | shape | data-si 33 |
| 168 | `33` | a | Analysis 1: mrfoundry.analysis.distance_field | shape | data-si 33 |
| 169 | `9` | a | Analysis 1: mrfoundry.analysis.distance_field | shape | data-si 9 |
| 170 | `0.0032258064516129032` | a | Analysis 1: mrfoundry.analysis.distance_field | spacing_m | data-si 0.0032258064516129032 m |
| 171 | `0.0032258064516129032` | a | Analysis 1: mrfoundry.analysis.distance_field | spacing_m | data-si 0.0032258064516129032 m |
| 172 | `0.002857142857142857` | a | Analysis 1: mrfoundry.analysis.distance_field | spacing_m | data-si 0.002857142857142857 m |
| 173 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 174 | `6.45161` | b | Assumptions | Thinnest wall: given or estimated | Thinnest wall uncertainty, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 175 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 176 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 177 | `4` | a | Assumptions | Voxels required across the wall | data-si 4.0 |
| 178 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 179 | `v4` | c | Sources and validity ranges | Largest distance | version |
| 180 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 181 | `v4` | c | Sources and validity ranges | Thinnest wall | version |
| 182 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 183 | `v4` | c | Sources and validity ranges | Thinnest wall uncertainty | version |
| 184 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 185 | `v3` | c | Sources and validity ranges | Solidification modulus | version |
| 186 | `3` | c | Software and schema versions | Project schema version | version |
| 187 | `0.0.0` | c | Software and schema versions | Report generator (mrf-report) | version |
| 188 | `0.0.0` | c | Software and schema versions | App version (mrf-app) | version |
| 189 | `8.0.1.1.0` | c | Software and schema versions | Tool: cadquery-ocp-novtk | version |
| 190 | `3.1.2` | c | Software and schema versions | Tool: edt | version |
| 191 | `0.0.0` | c | Software and schema versions | Tool: mrf-analysis | version |
| 192 | `0.0.0` | c | Software and schema versions | Tool: mrf-cad | version |
| 193 | `0.0.0` | c | Software and schema versions | Tool: mrf-core | version |
| 194 | `0.0.0` | c | Software and schema versions | Tool: mrf-geometry | version |
| 195 | `0.0.0` | c | Software and schema versions | Tool: mrf-mesh | version |
| 196 | `0.0.0` | c | Software and schema versions | Tool: mrf-project | version |
| 197 | `0.0.0` | c | Software and schema versions | Tool: mrf-workflow | version |
| 198 | `2.5.5` | c | Software and schema versions | Tool: numpy | version |
| 199 | `1.18.1` | c | Software and schema versions | Tool: scipy | version |
| 200 | `5.2.2` | c | Software and schema versions | Tool: trimesh | version |
| 201 | `1` | c | Software and schema versions | row label | row or column label |
| 202 | `v4` | c | Software and schema versions | Analysis 1 version | version |
| 203 | `a2ae68fa0a3f661670a0128b4766327139e22a766cb5555b11a9fbf500c3e071` | c | Hashes | Project file (.mrcast) SHA-256 | SHA-256 hash |
| 204 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Hashes | File cad/plate.step SHA-256 | SHA-256 hash |
| 205 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Hashes | File input/plate.step SHA-256 | SHA-256 hash |
| 206 | `ea177ca778ff4dada41391bc8e84ff9763be46b72d2aa4e3dbf0a8f8ad0ad40d` | c | Hashes | File results/distance_field_001.npz SHA-256 | SHA-256 hash |
