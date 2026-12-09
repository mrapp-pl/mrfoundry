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

Run on 2026-12-08 in a Linux cloud container, at commit `00f8276` (branch `tools/bn4-report-source-audit`, on top of `main` at `e829606`). The sample project is the T0 plate (100 x 100 x 20 mm, a demo solid of `tools/make_t0_models.py`, not a validation case), imported from its STEP file. From an empty directory:

```sh
uv run python tools/make_t0_models.py . --solids plate
uv run mrf import plate.step -o plate.mrcast
uv run mrf set-mold plate.mrcast --top +z --parting-height 0
uv run mrf analyze plate.mrcast
uv run python tools/report_number_audit.py plate.mrcast --json audit.json --markdown audit.md
```

(`uv run --project <repo>` from outside the repository.) The analysis is `mrfoundry.analysis.distance_field` v4 with the modulus method `mrfoundry.analysis.modulus.region_volume_over_cooling_area` v2, automatic spacing, no warnings. Timestamps and hashes in the table below are those of this run; a new run gives other timestamps and timings, and so other hashes of the project and results files.

## Result

| Class | Count |
|---|---:|
| a measured (data-si) | 9 |
| b method result (source row) | 5 |
| c identifier | 48 |
| d unclassified | 93 |
| total | 155 |

### Findings

1. **The bibliography is empty.** `docs/theory/refs.bib` has 0 entries (only its header comment), and `SOURCE_KEYS` in `packages/mrf-report/src/mrfoundry/report/html.py` has 0 entries. `data/constants/` and `data/materials/` hold only their `README.md`, which say that every value cites a key of `refs.bib`; no data file cites one yet. So no number in the report can have a literature source key today. No source was added or guessed here.
2. **Class b (5 numbers):** the largest distance (11.4286 mm) and the solidification modulus (7.14286 mm) show `TODO(source): no source recorded`. The estimated thinnest wall (20 mm) and its uncertainty (6.45161 mm, shown twice: in the analysis and in "Assumptions") are marked as our own method (`mrfoundry.mesh.resolution`), so no literature source applies. Every source row says "none recorded" for the validity range.
3. **Class a (9 numbers):** the parting plane offset, the three voxel spacings, the modulus volume, cooling, contact and unattributed areas, and the reference model volume. They carry their SI value in `data-si`. The report's sources section says that volume, area, grid size, spacings and hashes are measured from the stored geometry and are not method results; it does not name the parting plane offset.
4. **Class d (93 numbers), by where they stand:**
   - 64 in the grid provenance JSON (`<details>`): stored values printed as JSON without `data-si` (lengths and volumes in SI, fractions, voxel counts and grid shapes); its versions and hashes are class c.
   - 11 parameters of the stored import step (scale to meters, the STEP reader deflections, two reader counters, vertex and triangle count, extents in m).
   - 5 timings, 3 grid dimensions (voxels; the report calls grid size measured, but it has no `data-si`), 3 components of the mold top unit vector.
   - 2 "voxels required across the wall" (analysis and "Assumptions"), 1 "voxels across" the thinnest wall.
   - 2 scales to meters (model import and analysis input), 2 counts in the project summary.

   None of these has a `data-si` value or a source row. Whether each needs one (for example the voxels across the wall, a ratio of two stored lengths, or the stored values in the grid provenance) is a decision for the report owner; this audit only lists them.
5. **Class c (48 numbers):** 24 versions, 10 SHA-256 hashes, 7 analysis numbers or row keys, 5 timestamps, 1 heading number and 1 row label.

6. **Not counted:** digits after a hyphen or running into letters (`rev-2`, `10mm`) are part of a word. This sample report has no such form outside names and labels, but a project name, a file name or a warning message could hide a number this way.

## Every number of the sample report

The table is the `audit.md` output of the run above, from its per-number table on.

| # | Number | Class | Section | Context | Detail |
|---:|---|---|---|---|---|
| 1 | `3` | c | Project | Schema version | version |
| 2 | `2026-12-08T18:35:09.782881+00:00` | c | Project | Created | timestamp |
| 3 | `2026-12-08T18:35:12.955447+00:00` | c | Project | Modified | timestamp |
| 4 | `1` | d | Project | Stored analyses | no data-si and no source row |
| 5 | `0` | d | Project | Warnings in all analyses | no data-si and no source row |
| 6 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Model import | Model file SHA-256 | SHA-256 hash |
| 7 | `0.001` | d | Model import | Scale to meters | no data-si and no source row |
| 8 | `0` | d | Model import | Mold top direction | no data-si and no source row |
| 9 | `0` | d | Model import | Mold top direction | no data-si and no source row |
| 10 | `1` | d | Model import | Mold top direction | no data-si and no source row |
| 11 | `0` | a | Model import | Parting plane | data-si 0.0 m |
| 12 | `22abbc0e79342bbae5583b17602694ffce6f1a68b5b6ced1b0c9f33ef7bdb8a7` | c | Model import | CAD solid | SHA-256 hash |
| 13 | `2026-12-08T18:35:09.782715+00:00` | c | Model import | import | timestamp |
| 14 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Model import | import, parameter source_sha256 | SHA-256 hash |
| 15 | `0.001` | d | Model import | import, parameter scale_to_m | no data-si and no source row |
| 16 | `0.00014282887663256337` | d | Model import | import, parameter reader_linear_deflection_m | no data-si and no source row |
| 17 | `0.5` | d | Model import | import, parameter reader_angular_deflection_rad | no data-si and no source row |
| 18 | `0.001` | d | Model import | import, parameter reader_relative_linear_deflection | no data-si and no source row |
| 19 | `0` | d | Model import | import, parameter reader_collapsed_triangles_removed | no data-si and no source row |
| 20 | `0` | d | Model import | import, parameter reader_touching_body_edges_separated | no data-si and no source row |
| 21 | `8` | d | Model import | import, parameter vertex_count | no data-si and no source row |
| 22 | `12` | d | Model import | import, parameter triangle_count | no data-si and no source row |
| 23 | `0.1` | d | Model import | import, parameter extent_x_m | no data-si and no source row |
| 24 | `0.1` | d | Model import | import, parameter extent_y_m | no data-si and no source row |
| 25 | `0.02` | d | Model import | import, parameter extent_z_m | no data-si and no source row |
| 26 | `2026-12-08T18:35:12.955447+00:00` | c | Model import | analysis | timestamp |
| 27 | `4` | c | Model import | analysis, parameter analysis_version | version |
| 28 | `2` | c | Model import | analysis, parameter modulus_method_version | version |
| 29 | `1` | c | Analysis 1: mrfoundry.analysis.distance_field | <h2> | heading or title |
| 30 | `v4` | c | Analysis 1: mrfoundry.analysis.distance_field | Analysis | version |
| 31 | `2026-12-08T18:35:12.955447+00:00` | c | Analysis 1: mrfoundry.analysis.distance_field | Run at (UTC) | timestamp |
| 32 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Analysis 1: mrfoundry.analysis.distance_field | Input model SHA-256 | SHA-256 hash |
| 33 | `0.001` | d | Analysis 1: mrfoundry.analysis.distance_field | Input length unit | no data-si and no source row |
| 34 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | Grid | no data-si and no source row |
| 35 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | Grid | no data-si and no source row |
| 36 | `9` | d | Analysis 1: mrfoundry.analysis.distance_field | Grid | no data-si and no source row |
| 37 | `3.22581` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.0032258064516129032 m |
| 38 | `3.22581` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.0032258064516129032 m |
| 39 | `2.85714` | a | Analysis 1: mrfoundry.analysis.distance_field | Voxel spacing (x, y, z) | data-si 0.002857142857142857 m |
| 40 | `20` | b | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | Thinnest wall, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 41 | `6.45161` | b | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | Thinnest wall uncertainty, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 42 | `6.2` | d | Analysis 1: mrfoundry.analysis.distance_field | Thinnest wall | no data-si and no source row |
| 43 | `11.4286` | b | Analysis 1: mrfoundry.analysis.distance_field | Largest distance | Largest distance, analysis 1: TODO(source): no source recorded (method: mrfoundry.analysis.distance_field v4) |
| 44 | `7.14286` | b | Analysis 1: mrfoundry.analysis.distance_field | Solidification modulus | Solidification modulus, analysis 1: TODO(source): no source recorded (method: mrfoundry.analysis.modulus.region_volume_over_cooling_area v2) |
| 45 | `v2` | c | Analysis 1: mrfoundry.analysis.distance_field | Modulus method | version |
| 46 | `200` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus volume V | data-si 0.0002 m3 |
| 47 | `280` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus cooling area A | data-si 0.027999999999990817 m2 |
| 48 | `0` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus contact area | data-si 0.0 m2 |
| 49 | `0` | a | Analysis 1: mrfoundry.analysis.distance_field | Modulus unattributed area | data-si 0.0 m2 |
| 50 | `200` | a | Analysis 1: mrfoundry.analysis.distance_field | Model volume (reference) | data-si 0.00020000000000000006 m3 |
| 51 | `4` | d | Analysis 1: mrfoundry.analysis.distance_field | Voxels required across the wall | no data-si and no source row |
| 52 | `0.012` | d | Analysis 1: mrfoundry.analysis.distance_field | Timings | no data-si and no source row |
| 53 | `0.125` | d | Analysis 1: mrfoundry.analysis.distance_field | Timings | no data-si and no source row |
| 54 | `0.023` | d | Analysis 1: mrfoundry.analysis.distance_field | Timings | no data-si and no source row |
| 55 | `0.009` | d | Analysis 1: mrfoundry.analysis.distance_field | Timings | no data-si and no source row |
| 56 | `0.001` | d | Analysis 1: mrfoundry.analysis.distance_field | Timings | no data-si and no source row |
| 57 | `ea177ca778ff4dada41391bc8e84ff9763be46b72d2aa4e3dbf0a8f8ad0ad40d` | c | Analysis 1: mrfoundry.analysis.distance_field | Results file | SHA-256 hash |
| 58 | `0.00020000000000000006` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key mesh_volume_m3 | no data-si and no source row |
| 59 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_fraction | no data-si and no source row |
| 60 | `0.01` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_m | no data-si and no source row |
| 61 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_gap_fraction | no data-si and no source row |
| 62 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_surface_fraction | no data-si and no source row |
| 63 | `-1.35525271560688e-16` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key volume_deviation | no data-si and no source row |
| 64 | `0.00020000000000000004` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key voxel_volume_m3 | no data-si and no source row |
| 65 | `42` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 66 | `42` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 67 | `10` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 68 | `0.0025` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 69 | `0.019999999552965164` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thinnest_wall_m | no data-si and no source row |
| 70 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key change_voxels | no data-si and no source row |
| 71 | `0.00020000000000000006` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key mesh_volume_m3 | no data-si and no source row |
| 72 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_fraction | no data-si and no source row |
| 73 | `0.013793103448275864` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_m | no data-si and no source row |
| 74 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_gap_fraction | no data-si and no source row |
| 75 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_surface_fraction | no data-si and no source row |
| 76 | `1.35525271560688e-16` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key volume_deviation | no data-si and no source row |
| 77 | `0.0002000000000000001` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key voxel_volume_m3 | no data-si and no source row |
| 78 | `31` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 79 | `31` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 80 | `8` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 81 | `0.003448275862068966` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 82 | `0.019999999552965164` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thinnest_wall_m | no data-si and no source row |
| 83 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key change_voxels | no data-si and no source row |
| 84 | `0.00020000000000000006` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key mesh_volume_m3 | no data-si and no source row |
| 85 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_fraction | no data-si and no source row |
| 86 | `0.012903225806451613` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_m | no data-si and no source row |
| 87 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_gap_fraction | no data-si and no source row |
| 88 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_surface_fraction | no data-si and no source row |
| 89 | `-2.71050543121376e-16` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key volume_deviation | no data-si and no source row |
| 90 | `0.0002` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key voxel_volume_m3 | no data-si and no source row |
| 91 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 92 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 93 | `9` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 94 | `0.0032258064516129032` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 95 | `0.019999999552965164` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thinnest_wall_m | no data-si and no source row |
| 96 | `0.00020000000000000006` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key mesh_volume_m3 | no data-si and no source row |
| 97 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_fraction | no data-si and no source row |
| 98 | `0.012903225806451613` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thin_section_m | no data-si and no source row |
| 99 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_gap_fraction | no data-si and no source row |
| 100 | `0.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key unresolved_surface_fraction | no data-si and no source row |
| 101 | `-2.71050543121376e-16` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key volume_deviation | no data-si and no source row |
| 102 | `0.0002` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key voxel_volume_m3 | no data-si and no source row |
| 103 | `100000000` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key max_cells | no data-si and no source row |
| 104 | `4.0` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key min_voxels_across_wall | no data-si and no source row |
| 105 | `0.0032840722495894913` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key requested_spacing_m | no data-si and no source row |
| 106 | `0.0032840722495894913` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key requested_spacing_m | no data-si and no source row |
| 107 | `0.0032840722495894913` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key requested_spacing_m | no data-si and no source row |
| 108 | `0.019999999552965164` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thinnest_wall_m | no data-si and no source row |
| 109 | `0.0064516129032258064` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key thinnest_wall_uncertainty_m | no data-si and no source row |
| 110 | `6.199999861419201` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key voxels_across_thinnest_wall | no data-si and no source row |
| 111 | `0.0.0` | c | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key package_version | version |
| 112 | `7` | c | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key version | version |
| 113 | `6727` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key inside_cells | no data-si and no source row |
| 114 | `0d0db35103c7eabc55bd9defdf1915cfef76479c0d30b9a552d122d06dcd6e6b` | c | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key mask_sha256 | SHA-256 hash |
| 115 | `-0.05322580645161291` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key origin_m | no data-si and no source row |
| 116 | `-0.05322580645161291` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key origin_m | no data-si and no source row |
| 117 | `-0.012857142857142857` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key origin_m | no data-si and no source row |
| 118 | `1` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key padding_voxels | no data-si and no source row |
| 119 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 120 | `33` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 121 | `9` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key shape | no data-si and no source row |
| 122 | `0.0032258064516129032` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 123 | `0.0032258064516129032` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 124 | `0.002857142857142857` | d | Analysis 1: mrfoundry.analysis.distance_field | grid provenance JSON, key spacing_m | no data-si and no source row |
| 125 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 126 | `6.45161` | b | Assumptions | Thinnest wall: given or estimated | Thinnest wall uncertainty, analysis 1: Our own method, not taken from the literature; no literature source applies (documented in the mrfoundry.mesh.resolution module docstring) (method: mrfoundry.analysis.distance_field v4, thinnest wall estimated) |
| 127 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 128 | `1` | c | Assumptions | row key | row key (analysis number or step) |
| 129 | `4` | d | Assumptions | Voxels required across the wall | no data-si and no source row |
| 130 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 131 | `v4` | c | Sources and validity ranges | Largest distance | version |
| 132 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 133 | `v4` | c | Sources and validity ranges | Thinnest wall | version |
| 134 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 135 | `v4` | c | Sources and validity ranges | Thinnest wall uncertainty | version |
| 136 | `1` | c | Sources and validity ranges | row key | row key (analysis number or step) |
| 137 | `v2` | c | Sources and validity ranges | Solidification modulus | version |
| 138 | `3` | c | Software and schema versions | Project schema version | version |
| 139 | `0.0.0` | c | Software and schema versions | Report generator (mrf-report) | version |
| 140 | `3.1.2` | c | Software and schema versions | Tool: edt | version |
| 141 | `0.0.0` | c | Software and schema versions | Tool: mrf-analysis | version |
| 142 | `0.0.0` | c | Software and schema versions | Tool: mrf-core | version |
| 143 | `0.0.0` | c | Software and schema versions | Tool: mrf-geometry | version |
| 144 | `0.0.0` | c | Software and schema versions | Tool: mrf-mesh | version |
| 145 | `0.0.0` | c | Software and schema versions | Tool: mrf-project | version |
| 146 | `0.0.0` | c | Software and schema versions | Tool: mrf-workflow | version |
| 147 | `2.5.5` | c | Software and schema versions | Tool: numpy | version |
| 148 | `1.18.1` | c | Software and schema versions | Tool: scipy | version |
| 149 | `5.2.2` | c | Software and schema versions | Tool: trimesh | version |
| 150 | `1` | c | Software and schema versions | row label | row or column label |
| 151 | `v4` | c | Software and schema versions | Analysis 1 version | version |
| 152 | `4007a52b305347dc5755ffbedcf7ccbfd8fde5948df7f0d2ffb3dbc170325b32` | c | Hashes | Project file (.mrcast) SHA-256 | SHA-256 hash |
| 153 | `22abbc0e79342bbae5583b17602694ffce6f1a68b5b6ced1b0c9f33ef7bdb8a7` | c | Hashes | File cad/plate.step SHA-256 | SHA-256 hash |
| 154 | `493c9706c22a77bf65e888380eb3919a8e5cee845936118e32cfdd6eebc53468` | c | Hashes | File input/plate.step SHA-256 | SHA-256 hash |
| 155 | `ea177ca778ff4dada41391bc8e84ff9763be46b72d2aa4e3dbf0a8f8ad0ad40d` | c | Hashes | File results/distance_field_001.npz SHA-256 | SHA-256 hash |
