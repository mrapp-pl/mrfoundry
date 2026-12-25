# Notes on the new zone borders (#2209) — unfinished

Delete this folder before a PR. All castings are fictitious. Run the scripts from `wip-notes/scripts`.

## State

The branch holds the **second design**: `_split_at_narrowest_stretch` divides the solid from thick to
thin. The levels are the largest distances in the cells of all peaks and passes of the basins
(`_peaks_and_passes`); at every level the metal goes to the nearest zone. No steepest ascent, no
repeated rounds. It is **not reviewed, and the test suites were not run on it**.

The first design (up to commit 8416525b: levels at the contacts between the first zones, up to five
rounds, the rest by steepest ascent) passed its tests, but an independent review said "ok after
fixes" and found the errors below.

## Findings of the review of the first design (2 mm voxels)

1. A second bar of nearly the same radius: metal crossed a neck up to 0.3 mm thinner in radius, in
   every pose (`a5.py`: 42 % of the bar behind the neck). Second design: 0 % in all 28 runs of `a5.py`.
2. A web, rib or flange along the bar kept the old border. Spread of zone volume over 8 poses:

   | Casting | main | first design | second design |
   |---|---|---|---|
   | I-beam | 149 % | 21.3 % | 1.9 % |
   | bar with a tall web | 82 % | 13.2 % | 3.1 % |
   | plates 14 and 8 mm side by side | 38 % | 8.2 % | 1.9 % |
   | plate with a rib along it | 40 % | 6.2 % | 1.9 % |
   | open housing | 291 % | 35.9 % | 2.6 % |

   With the second design the modulus changed by 1.0 % at most. Forty rounds of the first design were
   worse than five (I-beam 23 %).
3. Bars at 45 degrees or along (1,1,1) with a neck 2 to 4 mm long: metal crossed at steps of 0.2 to
   0.3 mm (`a10.py`). Not run with the second design. Likely cause: two cells that touch at a corner
   bridge a short neck.
4. `CellDistance` counted points outside a thin wall parallel to the axes as inside (`c5.py`,
   `c7.py`). A relative margin is in the code (`_WAY_ROUNDING`); `c5.py` and `c7.py` were not repeated.
5. Next to a concave edge `is_above` can miss by up to 0.21 mm: the point is not visible in a straight
   line from the center (`c4.py`). The docstring has to say so.
6. Texts to correct: `_not_climbing` and the docstring of `zone_block.py` (zones no longer follow the
   ascent), "neck" in `docs/GLOSSARY.md`, step 2 of the user guide, `model-size-and-memory.md`.
7. The app, `mrf hot-spots`, the assistant and `hot_spot_convergence.py` do not pass `parallel`.
8. Missing tests for 1 to 4.

## Numbers of the first design that must be repeated with the second

- Ten castings whose settings and claims were fixed before the run (`a.py`, `ka`: `k.py`; six poses,
  2 mm): volume at most 4.8 %, modulus at most 1.4 % (main: up to 90 % and 30 %).
- Limit: on square bars of 4 to 15 voxels across no metal crossed a neck whose radius was at least
  0.06 voxel diagonals below that of the bar (`b.py`, one failure in 6 at 0.058 with a neck of half a
  voxel). Findings 1 and 3 show that this holds only for one neck and the poses of that script.
- Voxels of 1.5 to 4 mm: mean volumes within 5 % (6 % in one small zone), mean moduli within 1 %.
- Fair test of the second design needs new castings: all of these have been seen.

## What is missing

1. **Speed.** Seconds for `find_hot_spots`, four threads, main / first / second design:
   gear 0.4 / 1.3 / 17, tray 1.0 / 4.0 / 12, crankshaft 0.6 / 3.5 / 7, flange 0.02 / 0.2 / 0.6. The
   target was twice the time of the whole analysis. On the gear 5475 peaks and passes give 271 levels,
   and most of the time goes into `is_above`. Ideas not tried: skip levels at which nothing is
   contested, look only at voxels that two zones can reach, search a voxel once and keep its value.
2. The docstrings (module step 4, "Memory and time", the function itself, `_SAME_PASS_DIAGONALS`,
   `_BORDER_ROUNDS`), unused code (`_contact_parts`, the parameter `zone`) and the user guide still
   describe the first design.
3. Findings 3 to 8, then the full checks, a new frozen test and a new review.
