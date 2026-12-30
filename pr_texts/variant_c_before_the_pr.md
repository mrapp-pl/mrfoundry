# Before the PR of variant C is opened

1. Open it from `feat/variant-c-with-m0`: variant C with branches 1 and 2 and the M0 commits (criterion 4 "at least 4", ADR 0015). From `feat/monotone-voxels-across-the-wall` alone 25 M0 tests fail.
2. Done on 4751a052 for main as of 2026-12-30 07:35 UTC (with #3210 and #3211): main merged, nine conflicts joined, fe14b155 taken over. #3187 (low pins and ribs) needed two choices:
   - Its search for low places runs after the wall estimate. A low boss that the estimate counts as the wall is not named as a narrow place too.
   - Its test at the cell limit (`test_cell_limit_advice.py`) uses lower bosses and 5,000 cells, because its bosses now count as the wall. Both are named as a hidden section; what is checked is the same.

   For reference, the edits of fe14b155: after the merge of main, 6 tests of `packages/mrf-app/tests/test_thin_wall_advice.py` (#3152, partner B) fail. The wall search now finds the block of 40 mm below the riser itself, so the warning about a hidden section is rightly gone. Edits by A20, tried on a trial merge (all 16 tests pass):
   - new after `_GIVE_THE_WALL`:

     ```python
     _SHARE = {
         "en": " 13.9 % of the surface lies on sections thinner than 74.67 mm; at most 1 % is "
         "tolerated.",
         "pl": " 13.9 % powierzchni leży na przekrojach cieńszych niż 74.67 mm; dopuszcza się najwyżej "
         "1 %.",
     }
     """The end of the text for the block with the sunk riser."""
     ```

   - `_block_with_a_sunk_riser`: docstring "round riser of 90 mm"; `cylinder(radius=0.045, height=0.25, sections=64)`; `apply_translation((0.06, 0.05, 0.155))`
   - end of `test_a_section_that_the_grid_resolves_needs_nothing`:

     ```python
     section = _SECTION[language].format(t="40")
     assert _message(warning, shown) == section + _NOTHING_TO_DO[language] + _SHARE[language]
     # What the panel advised before, the thickness as the thinnest wall, gives no finer grid.
     assert _voxels(_analysis(mesh, wall_m=0.04)) <= _voxels(shown)
     ```

   - last line of `test_a_message_of_an_earlier_version_is_judged_by_the_shown_grid`:
     `assert _message(old, shown).endswith(end[language] + _SHARE[language])`

   Name this in the PR text for partner B. One assertion cannot hold any more: that the given wall makes the grid more than 100 times coarser. With at least 1 million cells both grids are the same.
3. Raise `MODULUS_METHOD_VERSION` to the next free number, with a sentence in its docstring: the limit of the surface samples is 40 million instead of 4 million (8d701a08), so the moduli of the zones change by up to 0.05 % on grids that needed more samples. The number depends on the order of the PRs, so it is not set yet.
4. Done (d78145be): #3228 is in. It makes `mrf analyze` on the second grid 20 to 34 % faster with the same results.
   A review of the merges found that a low pin in the returned grid was not named, because the search used the voxels of the first grid. Fixed in 0d192f73.
