# Mutation testing of the calculation packages: state of the work

Working notes, state of 2026-12-25. Remove this file, `mutation_survivors.txt`
and the three `*.py.txt` files before the branch becomes a pull request.

Method: one small change of the source at a time (sign, factor, limit, `<` / `<=`, missing term,
dropped warning), held in memory only, then the tests that run the changed line. A change that no
test notices is equivalent, concerns only a text, or is a gap. A gap gets a test whose expected
value is calculated by hand or by an independent method. The script is a throwaway: `mut.py.txt`,
`surv.py.txt` and `onlyfiles.py.txt` in this directory (remove `.txt` to run them), or the branch
`wip/a13-mutation-script`, whose README says how to use it.

## Done

- mrf-rules: #2604. mrf-core: #2605. Both merged. `core/profile.py` and `profile_check.py` were
  not checked.

## Branches without a pull request

| branch | state |
|---|---|
| `claude/a13-mutation-mesh` | first seven modules reviewed; the review fixes and the tests of alignment and voxelization are not reviewed |
| `claude/a13-mutation-geometry` | five modules finished; the review was started, not finished |
| `claude/a13-mutation-analysis` | work in progress, not reviewed |
| `claude/a13-mutation-workflow` | work in progress, not reviewed |

## Judged harmless

"Left" are changes that no test notices after the new tests. They were judged by reading; some
were not run again.

| module | tried | noticed at first | closed | left |
|---|---|---|---|---|
| mesh.surface_distance | 90 | 62 | 9 | 19 |
| mesh.shell_gaps | 197 | 126 | 25 | 46 |
| mesh.voxel_grid | 112 | 95 | 13 | 4 |
| mesh.fill_check | 687 | 509 | 36 | 142 |
| mesh.resolution | 705 | 564 | 75 | 66 |
| mesh.medial_growth | 269 | 172 | 33 | 64 |
| mesh.boundary_surface | 207 | 180 | 0 | 27 |
| geometry.mesh_cleanup | 275 | 201 | 36 | 38 |
| geometry.separate_bodies | 400 | 226 | about 92 | about 82 |
| geometry.model_readers | 168 | 132 | 6 | 30 |
| geometry.t0 | 726 | 518 | 179 | 29 |
| geometry.material_surface | 544 | 382 | 35 | 127 |

Reasons: code that only saves time (broad phase, median cut, batches), limits that differ only at
one exact float, symmetric arguments, dtype keywords, error texts without a number. In t0 most of
the closed ones were noticed by existing tests all along (see the limits of the method).

Not proven harmless:

- geometry.material_surface: judged by group, not one by one. The rounding noise far from the
  origin and the triangle of zero area are open. The return for "no material left" seems
  unreachable.
- geometry.t0: the default number of subdivisions has no test.
- geometry.surface_mesh and shells: some hand-made changes differ only for an inverted or a
  self-crossing body. They were left alone because that behavior is about to change.
- mesh.shell_gaps: the answer of `shells_face_across_gap` can depend on the order of the triangles
  when the nearest point lies on a shared edge. The documentation does not settle it; no test
  pins it.

## Results that are not judged, or only in part

The unnoticed changes are in `mutation_survivors.txt`. The counts are from before the new tests on
the branches, except for the three geometry modules. Line numbers belong to commit fd6b0c7a, and
for the three geometry modules to 746828c1.

| module | tried | noticed | unnoticed | timeout | not covered |
|---|---|---|---|---|---|
| analysis.modulus | 398 | 341 | 52 | 0 | 5 |
| analysis.zone_block | 263 | 219 | 40 | 3 | 1 |
| analysis.convergence | 160 | 133 | 27 | 0 | 0 |
| analysis.hot_spot_convergence | 566 | 465 | 100 | 0 | 1 |
| analysis.feeding_convergence | 280 | 241 | 39 | 0 | 0 |
| analysis.distance_analysis | 133 | 100 | 32 | 0 | 1 |
| analysis.edt_field | 124 | 90 | 34 | 0 | 0 |
| analysis.feeding | 540 | 452 | 80 | 8 | 0 |
| workflow.gating | 452 | 397 | 46 | 9 | 0 |
| workflow.project_merge | 113 | 88 | 25 | 0 | 0 |
| workflow.hot_spots | 192 | 154 | 36 | 0 | 2 |
| workflow.distance_analysis | 304 | 222 | 65 | 3 | 14 |
| workflow.model_import | 194 | 163 | 30 | 0 | 1 |
| workflow.hot_spot_check | 977 | 845 | 131 | 0 | 1 |
| workflow.solidification | 907 | 743 | 153 | 11 | 0 |
| workflow.solidification_file | 39 | 38 | 1 | 0 | 0 |
| mesh.alignment | 405 | 291 | 79 | 35 | 0 |
| mesh.voxelization | 553 | 424 | 129 | 0 | 0 |
| mesh.volume_attribution | 340 | 251 | 89 | 0 | 0 |
| mesh.volume_fractions | 818 | 551 | 257 | 0 | 10 |
| geometry.surface_mesh | 270 | 218 | 50 | 0 | 2 |
| geometry.shells | 1536 | 1192 | 344 | 0 | 0 |
| geometry.self_crossing | 718 | 512 | 203 | 1 | 2 |

`mesh.volume_fractions` was stopped before its end. The new tests of analysis, workflow,
`mesh.alignment` and `mesh.voxelization` already close a part of their lists; which part was not
recorded, so run the changes again.

Not started: mesh.generate, body_contacts, surface_attribution, material_domain; analysis.hot_spots
(by machine), gating_inputs, fill_profile, thermal_analysis, calibration; the parts of mrf-solid
that changed since its own check.

## Limits of the method

- A line that runs only while the test files are imported (values in `parametrize` lists) counts
  as not covered by those tests, so a change there can be reported as unnoticed although a test
  notices it. Run it against the whole test file first.
- Large modules were run on a sample of the tests of a line, so a reported gap can be false.

## Tests to watch

- `test_gaps_and_thin_sections.py::test_a_plate_partly_inside_a_block_is_thin_only_outside_it`:
  the total area includes faces buried in the other body. A share measured over the material
  surface only would rightly change the value.
- Geometry tests with overlapping shapes, to be judged in the review:
  `test_a_shell_that_crosses_itself_is_cut_along_its_own_surface`,
  `test_the_volume_of_overlapping_bodies_is_named_and_not_trusted`,
  `test_the_least_overlap_is_a_fraction_of_the_size_of_the_model`,
  `test_coincident_copies_of_a_body_are_not_separated`.

No error in the program was found.
