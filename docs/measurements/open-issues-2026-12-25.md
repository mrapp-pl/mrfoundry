# Open issues with the label agent-a, checked on 2026-12-25

43 open issues, checked on `main` at 5adc2307. Left out: #2210 to #2216, #2255 to #2257 and #2321 (checked elsewhere), issues opened after 2026-12-24 20:00 UTC, and the tracking issues #2176 and #2180.

"Repeated" means that I ran the example, or a fictitious shape of the same kind, with the `mrf` command or a test on `main`. "Read" means that I only read the code, the docs or the merged pull request. No issue was changed.

| List | Count |
|---|---|
| (a) done | 3 |
| (b) done in part | 22 |
| (c) open, no decision needed | 2 |
| (d) waits for a decision or a source | 16 |

## (a) Done

| Issue | Proof |
|---|---|
| #2491 convergence check and feeding routes | `test_a_route_that_turns_to_another_way_is_reported` passes (#2544). The app part is #2586, the choice of the route #2526. |
| #2472 voxel size advice before a run | Answered by the measurement: two measures failed on new cases, so no code. The last comment suggests closing it. |
| #241 review of modulus and hot spots | Read: 8 of the 11 findings are fixed (#307, #308, #378). The other three live on in #2208, #2209 and #1069. |

## (b) Done in part

| Issue | What is missing |
|---|---|
| #2519 surface that runs through itself | Repeated: bar of 116 cm3 with an overlap of 8 cm3. The import now names the 8 cm3 and withholds the volume (`test_the_import_names_the_crossing_and_the_volume_is_withheld`, #2587). Missing: the cooling surface still counts faces inside the metal, so the modulus is too low; a fix is being made on `fix/cooling-area-self-crossing-2`. |
| #2495 liquidus or solidus against the freezing table | The code is done: `test_a_freezing_range_that_contradicts_the_table_warns` passes (#2534). It warns from any difference above rounding. Missing: partner A's answer how large a difference should warn. |
| #2518 equal bosses, different zones | Repeated, tray with four bosses: now a warning (89 % of zone 1 could belong to the others), but the zones are still 409 against 44 cm3; the zones wait for #2209. |
| #2527 thick place on a thin wall | Repeated, block of 40 mm on a plate of 120 x 120 x 8 mm: the zone still gets 4.41 mm, but a warning now gives about 7.81 mm for the thick part. Which value sizes the riser is decided with #2209. |
| #2209 bar between two hot spots | The turns in the issue are repaired: at 2 degrees 103.5 / 104.5 cm3 (before 132.0 / 77.3), at 15 degrees 103.6 / 104.4 (before 142.5 / 65.5). The general case is not: a random turn gave 138.4 / 69.6 cm3, now with a warning, and the bar with a swelling still changes when mirrored. |
| #2190 neck between separate bodies | The example is repaired (no neck, zone 2 unfed). Bodies that the grid joins by voxel faces still get a neck: 1 of 4 random pairs with a gap of 0.3 voxels. #2666 (open) names every such pair. |
| #2469 radius of a narrow neck | The line now states the uncertainty and says that the grid cannot tell whether the zones are connected. Missing: a warning for a neck with too few voxels across, and from which number. In the example `--convergence` still says "converged". |
| #2490 junction of bars that freezes last | The user guide says it (#2537). The cross with bars of 28 mm still gets no hot spot and no warning; partner A decides whether to warn. |
| #2418 modulus of a riser on a neck | The help and `docs/cli.md` say it. Missing: the decision whether the rules calculate the ring around the neck. |
| #1060 short thin rib | No longer silent: every case I ran gives a warning (rib 5 mm long on 40 mm, 4 mm long on 196 mm, bar 15 x 20 x 100 mm in four positions). The estimate is still wrong (4 instead of 3 voxels, or the whole cube), and its strict xfail is still there. The fix changes a definition, so it needs partner A. The slow web now takes 17 s instead of 42 s. |
| #1067 exact distance field | In use since #2383, analysis version 5, oracle tests pass. The three slow cases of #2383 (33, 164 and 244 s) are fixed by #2483: measured again with 4 threads, they take about 3, 17 and 25 s. Still above the limit of 30 s near 100 million cells: a finely meshed torus (34 s) and a block with finely meshed oblique faces (59 s), both measured while other jobs ran. Also missing: models whose bodies nearly touch keep the old field. |
| #1069 hot spots on the exact field | The false warning on the tilted plate is gone. Missing: the decision on the threshold, which makes the number of hot spots depend on the grid. |
| #1070 exact volume fractions | The modulus uses them (#2550). Missing: a rule for voxels in which the surfaces of two bodies cross, where the volume is still counted in whole voxels. |
| #22 inscribed radius at junctions | L and T now meet half a voxel (-0.31 and -0.39). X is still 0.71 voxel too low; that is #1068. |
| #1147 fill check per place | The functions exist (#1296). Missing: how densely to sample, and a definition for a given thinnest wall. |
| #2185 accuracy of the solver | Script, report and theory page exist (#2468, #2517). Missing: the comparison with the Neumann solution, which needs a handbook page. #2665 (open) compares with another exact solution. |
| #2467 tools of the assistant | Feeding routes, comparison and grid check are done. The casting mass is in #2674 (open). "What if" and riser size wait for decisions or values. |
| #2457 references instead of numbers | Works in English, and the error rates were measured (#2465: 12 of 25 right answers rejected at the first try). Polish is missing: any language but English is refused. |
| #2415 answer with a number not in the log | Solved another way by #2457: the model may write no digit at all. The same gap: Polish. |
| #246 review of the riser rules | Findings 1, 2, 3, 6 and 9 are fixed. For 1, the JSON round trip, the last comment on the issue is out of date. Missing: check of source keys (4), ranges for entered parameters (5), approval of ADR 0012 (7), extreme inputs (8). |
| #720 material data | Six decisions are implemented (#1062). Missing: a source for the temperature that a heat transfer table refers to, and the decision on expansion. |
| #1055 glossary | Only the Polish term for "unresolved maximum" is missing. |

## (c) Open, can be done without a decision

In the order of use for an engineer. Both already have a pull request, so the work is to review and merge.

1. **#2520 one flipped triangle.** Repeated with a block and a sunk riser: 12.55 mm in the clean file, 9.46 mm with one flipped triangle, and still no warning that the overlap became a hole. #2679 fixes it.
2. **#2541 too many warnings.** Repeated: a tilted plate with 225 bosses gives 312 warnings, 185 of them the same one about undecided metal. #2613 fixes it.

Small parts of issues in other lists that need no decision either:

3. #2209: the module text of `hot_spots.py` still says that a bar is split evenly "whatever the orientation of the casting in the grid". Correct it, and add a test with a turned symmetric casting.
4. #2208: a test with a junction beside a thicker section, which records what the program does today.
5. #1067: make the distance step faster for finely meshed flat faces that are oblique to the grid.

## (d) Waits for a decision or a source

| Issue | Question |
|---|---|
| #2480 walls that do not fit the grid | How much thickness error may stay without a warning? (Repeated: box with walls of 10 and 7 mm on a grid of 1.25 to 1.27 mm, no warning.) |
| #2408 contact area of curved walls | Should the solver correct the contact area face by face? (Repeated: the same cube turned by 45 degrees still freezes 5 to 6 % sooner. The warning names the area, not the error of the time.) |
| #2208 junction beside a thicker section | Must one run report it, or is the comparison of two grids enough? (Repeated: 1 hot spot instead of 2 at 5 mm, and no warning about it.) |
| #2526 two nearly equal feeding routes | Which of the two should the program report? |
| #1068 inscribed radius between voxel centers | May the reported radius become the proven one? A prototype exists; 7 strict xfails wait for it. |
| #2247 two bodies with a narrow gap | Beside a neck, is a section as thick as the largest ball that fits, or as thin as the shortest line through the neck? (Repeated: the false warning about 0.01 m is still there. A fix exists for the first answer.) |
| #91 convergence on the default grid | Should the default grid look for symmetry planes, or does the criterion hold for the controlled placement only? (Repeated: cylinder, sphere and X junction still fail, and now the plate too, which #1068 covers.) |
| #1071 cell limit from the memory | Is the memory budget an upper limit or a target? The limit is still 100 million cells. |
| #985 confidence of a result | Which warnings lower the confidence, and may it be "not assessed"? Partner B has agreed to his part. |
| #558 STEP tessellation | May our own measurement be the source of the value 0.01 x voxel size? |
| #104 material data | Which sources, with page, may the values come from? `data/materials` has no values yet. |
| #27 smaller numeric points | Do numerical settings such as 4 voxels per wall need a source, and from which change should the convergence study warn? |
| #2471 what a window needs from the assistant | For partner B: is a signal with the name of the running tool enough? Stopping a run already works. |
| #571 rounding of length units | Does partner B agree to a change in `mrf-cad`? It has no effect for an engineer. |
| #509 one format for ranges | One message is left. It waits until draft #143 is merged or closed. |
| #2540 record of the audit | No question: it can be closed after #2512, #2514, #2518, #2519, #2520 and #2525. |

**One decision unlocks the most: #2209.** #2518 and #2527 wait for it too, and all three concern the size of a riser.

## Limits of this check

- Not run: the random models of #2526, the numbers of the studies, and slow tests.
- #22, #91 and #1068 come from `tools/m0_acceptance_report.py` and the oracle tests; #1055, #509 and #558 from the files on `main`.
- "Before" values are those in the issues.
