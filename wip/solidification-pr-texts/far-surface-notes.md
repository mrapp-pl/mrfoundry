For the PR of #2528:
- version: run far_surface_version.py N in the worktree after merging main; expects modulus.py at N-1.
- 55 cases repeated on main + #3095 (29 Dec): identical to 1e-9; main V/A 4 low>25 %, 8 high>25 % (-41/+246 %); branch 0 and 2 (-16/+28 %), 45 values named, 10 without a value.
- With #1070: 12 grids, castings drawn as overlapping bodies with thin walls:
  main -..+25 %, #2528 alone the same (voxel count: surface not given to regions), #1070 alone up to +30 %, both 0.0 %.
- Conflicts with #1070: 5 docs, 5 py (docstrings, imports; _nearest_labels moved to nearest_voxel.py: _regions_of of #1070 must call nearest_labels, _slabs/Iterator unused).
- Merge stack reviewed by an independent agent (29 Dec): merge right; fixed: fixture patched a removed function (3 app tests), no test for far surface via _together, guide. Known limit in the docstring: with a counted volume, gap surface with no voxel near it is not in the gap warning.
- A17 read 85a79530, b41aeace, c21c866a independently: nothing to fix (450 random box cases + targeted fins, 3 mutants caught). Version by the main session's plan: 21. Merge #1070's docs fixes before the PR.
- For partner B (name in the PR): one test in packages/mrf-cad changed, tests/test_step_reader_assemblies.py::test_modulus_of_cylinders_on_the_same_base_circle... (afa813a7): the volume is exact with #1070, so it requires CUT_CELL_FRACTIONS, no warnings, 0.3 % instead of 2 %. Allowed by the main session 29 Dec 23:48; same change on #1070 (A17).

## Merged 06:35Z: A20's fix/one-riser-advice-per-zone (0967c14d), for the PR text
- One advice per riser: a zone whose warning about unresolved walls names a modulus for a riser has no warning about its thick part (casting 40 had both, contradicting).
- More than four zones with unresolved walls: one warning (`modulus_unresolved_walls_zones`), each zone keeps its own.
- Partner B: field_panel.py, feeding_zone_panel.py, analysis_version_text.py and the Polish file change.
- Written by another agent, reviewed by one that did not write it, read by the author of this branch.
- Open: the text for a riser named from the thick part can be much too large if walls join on several sides (safe side); the longest message is 538 characters, the assistant shows 500, only the last tip is cut.
- Full suite after the merge (0967c14d): 2404 + 2641 + 14,231 + 6233 = 25,509 passed, 0 failed, mrf-cad included.
