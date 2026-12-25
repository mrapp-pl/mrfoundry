# Joint report on the order of riser and casting: draft, not posted

State on 2026-12-25. This is the text for one comment in #2480, written together with the author of `study/true-volumes-and-areas`.

**Before it is posted**
- The author of the 2D and round cases has agreed to the four points of the proposal, also with the final numbers, but has not checked this text and will not do so.
- All numbers are final. Those of the 2D and round cases are from commit d75c3f0f of that branch (`STATE.md`, `order_table.py`).
- The numbers of the blocks are final (`blocks_result.txt`, `blocks_ref1_result.txt`).

**After the answer of partner A:** if a warning is wanted, it belongs to the result of the solidification run, with the limit as one named value, tests and a method note.

---

**Proposal for partner A: no new warning on the automatic grid. For a voxel edge that the user gives, warn when the grid makes the riser too large against the casting.** The limit for that warning is your decision (question at the end).

The question was whether a coarse grid can say "the riser freezes last" when it does not. Two sets of fictitious castings were computed on coarse grids and compared with a much finer calculation. The rules were written down before the runs.

"Wrong" means: the order of riser and casting is reversed, and the true difference of their times is more than 2 % of the longer one. Closer cases count as ties and are left out here.

| Set | Grid | Runs, no ties | Riser wrongly later | Wrongly earlier |
|---|---|---|---|---|
| Blocks in 3D, half with a neck | automatic | 48 | 0 | 0 |
| Blocks in 3D, half with a neck | given, 2 to 6 voxels across the thinnest size | 480 | 7, in 6 castings | 0 |
| Sections in 2D and round castings | automatic | 107 | 0 | 0 |
| Round castings | given, 2 to 6 voxels across the thinnest size | 700 | 0 | 3, all with 2 voxels |

**What the two rules do**

| Rule: warn when ... | Blocks, given grids: finds | Warns on right runs | Blocks, automatic grid: warns |
|---|---|---|---|
| a size of casting, neck or riser is under 4 voxels | 7 of 7 | 341 of 473 | 35 of 60 |
| the volume error of the riser is more than 5 % above that of the casting | 7 of 7 | 146 of 473 | 11 of 60 |
| the same with 10 % | 7 of 7 | 89 of 473 | 5 of 60 |

In the 2D sections and round castings no riser was wrongly later, so every warning there is without need. On the automatic grid the 4-voxel rule never warns, the volume rule (5 %) warns in 22 of 107 runs. On the given grids the 4-voxel rule warns without need in 280 runs, the volume rule in 198, and with 10 % in 93.

**What this does not show**
- There were only 7 wrong runs, and we wanted at least 30. Finding 7 of 7 still allows a rule that misses about one in three.
- No wrong run among 48 castings on the automatic grid still allows a true rate of up to about 6 %, and none among 107 sections and round castings one of up to about 3 %. The two sets were drawn in different ways, so they are not added.
- All castings are close to simple blocks, with a riser at least about 0.6 times as wide as the casting is high. For thinner risers nothing is shown.
- No warning never means that the order is right.

**An error during the study:** the script for the blocks first left out voxels whose center lies exactly on a face. The program does not do that. It was found in the review, before the evaluation; the 8 affected castings already done were computed again, and no rule was changed.

**A separate observation, not part of the warning:** a grid fitted to casting, neck and riser, with the same cell volume within 5 %, lowers the median error of the margin on the 60 blocks from 1.12 to 0.41 points. This was tried only for flat faces along the grid and for round bodies on one axis.

**Finer references:** for the 18 blocks with a wrong run or a true margin of 1 to 4 points the reference was computed again with half the cell size. It changed by at most 0.9 points, and no count changed.

**Questions for you**
1. Should the program warn for a given voxel edge, with the volume rule? The warning would stand at the result of the solidification run.
2. If yes, with a limit of 5 % or 10 %? Both found all wrong runs of this study. With 5 % it warns without need in 31 % of the right runs, with 10 % in 19 %.

Data: [blocks](https://github.com/mrapp-pl/mrfoundry/tree/study/riser-margin/docs/measurements/data/riser-margin-2026-12-24), [round and 2D castings](https://github.com/mrapp-pl/mrfoundry/tree/study/true-volumes-and-areas/docs/measurements/data/true-volumes-2026-12-25).

---

# Other open notes from this work

- `inscribed_radius` (branch `wip/proven-inscribed-radius`, #1068): a wall under about two voxels gets a wide limit, because voxels whose center lies outside the metal are not searched. It waits for a decision before it is used in the program.
- `wip/solid-contact-area` (#2408): prototype of a correction of the contact area. It waits for a decision.
- #2472 has not been started.
- Seen, not filed as issues, and not checked again since: the yield row of the gating table reads "100 %" from about 0.99995; the paragraph "Filters" in `docs/user/gating.md` is not fully exact; an inverted hollow body beside a correct solid one is still taken as a whole in the zone volumes, without a warning (named in the module text of `body_parts.py`).
