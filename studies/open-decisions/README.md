# Eleven old questions for partner A

Checked on `main` at 5adc230 (2026-12-25). **Two are answered by later work; nine need your word.** All castings and values
are invented. `uv run python studies/open-decisions/examples.py` repeats every number (about seven minutes). No program code was changed.

| | Question | Recommendation | Effect in the example | Source needed? |
|---|---|---|---|---|
| #2210 | Does a tiny gap between two bodies cool the metal? | Yes as drawn, but show both moduli | modulus 9.0 or 11.25 mm | No; yes for a largest gap |
| #2213 | Warn when a separate casting has no ingate? | Yes | choke 0.50 instead of 0.10 cm², no warning | No |
| #2257 | From which depth do two bodies overlap? | Ignore rounding of the file only | gating refused for a correct model | No |
| #2321 | Is the material in a sharp corner a wall? | No | wall 0.12 instead of 21 mm; 23 instead of 3 s | No, your definition |
| #2256 | What is the thinnest wall of a tapering body? | Keep the value, add a warning | 28.5 instead of 40 mm, sometimes silent | No, your definition |
| #2215 | Show the exact CAD volume of a STEP model? | Yes, beside the calculated one | volume up to 1.2 % low, silent | Only for a warning limit |
| #2214 | Smoothing a cooling curve with uneven time steps? | Average the time as well | -7.4 instead of -2 K/s | No |
| #2212 | Is a level typed at the casting edge "at the edge"? | Yes, within rounding | false warnings, results right | No |
| #2216 | Store the program version with each analysis? | Yes, in the step | none | No |
| #2211 | Check the volume of each body? | **Answered, can be closed** | error was 23.5 %, now 0.01 % | - |
| #2255 | Thinnest wall on very unequal voxels? | **Answered, can be closed** | 16 false warnings, now 0 | - |

## Needs your decision, largest effect first

**#2210 Tiny gap.** A 60 mm cube with a riser on it: touching, the modulus is 11.25 mm; with a gap of 0.01 mm left in CAD it is 9.0 mm.
*Today:* both faces of the gap count as cooling surface. Warnings speak of the grid, not of the modulus.
*Options:* keep it; count small gaps as contact; or keep it and show both values.
*Recommendation:* keep it and warn: "if the bodies touch there, the modulus is 11.25 mm instead of 9.0 mm".
*For the engineer:* no number changes, but a drawing error of 20 % becomes visible. "Contact up to a largest gap" needs a limit: TODO(source).
*Decide with* #2673 (round necks), which proposes the same warning. #2666 (open PR) names the bodies that are too close, not the modulus.

**#2213 Casting without an ingate.** Two separate castings in one model, one ingate on the small one.
*Today:* 100 % filled, choke 0.50 cm², no warning about it. The small casting alone needs 0.10 cm².
*Options:* warn, refuse, or only document it. *Recommendation:* warn, and name the casting and its share of the volume; bodies that touch count as one.
*For the engineer:* a forgotten ingate is noticed. No number changes.

**#2257 Touching or overlapping.** A riser that only touches a block, turned in space, from a normal STL file.
*Today:* 12 of 12 positions are reported as overlapping. The volume is withheld and **the gating calculation is refused**; the modulus is right.
*Options:* ignore the rounding of the file; ignore everything up to the facet error of a STEP import; or only explain it in the text.
*Recommendation:* the first. With a limit of 0.0002 mm (1e-6 of the model size) no touching pair was reported, and every real overlap from 0.001 mm on was found.
The audit still saw false reports at that limit, so it should grow with the distance from the origin. Curved STEP bodies need a check on the exact CAD solids: separate work.
*For the engineer:* correct models are no longer refused. The same tolerance can answer #2212.

**#2321 Sharp corner.** A tetrahedron with legs of 50 mm. Its largest inner ball is 21 mm.
*Today:* the program takes voxel steps in a corner for a wall of 0.12 mm and refines to 100 million voxels. It warns. The modulus is right.
*Options:* leave it, or say that material which opens by more than some angle is not a wall. The limit is 39 degrees today.
*Recommendation:* the second, with about 23 degrees. The example then gives 19 to 21 mm on 7,000 voxels, and ribs with up to 8 degrees between their faces keep their values.
*For the engineer:* a usable wall and a faster analysis for wedges and corners. Tried on these shapes only.

**#2256 Slow taper.** An ellipsoid of 40 x 80 x 140 mm, 40 mm thick in the middle.
*Today:* 28.5 to 37 mm depending on its position; 2 of 30 positions are outside the stated uncertainty without a warning.
*Options:* A, follow the section to its thickest point; B, state a larger uncertainty; C, keep the value and warn.
*Recommendation:* **C, not A as the issue proposes.** A rib with draft, 10 mm at the root and 6 mm at the top, gives about 6 mm today, which is what you want to know. A would move toward 10 mm.
*For the engineer:* a warning "the wall grows to 40 mm nearby". Decide with #2321: both define what a wall is.

**#2215 Round STEP models.** Flat facets replace the round surface, so the volume is always too small.
*Today:* torus -1.2 %, long rod -1.0 %, sphere -0.5 %; modulus of the torus 9.92 instead of 10 mm. No message.
*Options:* show the exact volume, or warn above a limit. *Recommendation:* show it beside the calculated one; that needs no limit.
*For the engineer:* the error of the mass is visible. Partner B must agree, because the import is theirs. A warning limit: TODO(source).

**#2214 Uneven time steps.** A curve that cools at 2 K/s all the time.
*Today:* with smoothing and one missing point it shows 2.33 K/s, which looks like a thermal event; with steps of 1 s and then 10 s, 7.4 K/s. No warning.
*Options:* average the time too, refuse such curves, or warn. *Recommendation:* average the time too; every case then gives 2.00 K/s.
*For the engineer:* nothing yet, no window or command uses it. The rates belong to slightly shifted times.

**#2212 Level at the edge.** The gate level is typed as 20.1 mm, exactly the bottom of the casting.
*Today:* "lies below the bottom", and for the metal level "cannot fill" at 99.999999 %. The results are right.
*Options:* one rounding tolerance for all levels, or explain it in the text. *Recommendation:* the tolerance that ingate levels already have, 0.0001 % of the largest coordinate.
*For the engineer:* fewer false warnings. It is a rounding limit, not physics.

**#2216 Version of each analysis.** *Today:* each analysis stores the version of its method, but the version of the program is stored once per file. After a second analysis
the first seems to come from the newer program.
*Options:* leave it; a new field in the file format (both partners); or write the version among the parameters that each step already has.
*Recommendation:* the third; the file format allows it as it is. *For the engineer:* an old result shows which program made it. No number changes.

## Answered by later work: proof

- **#2211:** the modulus now uses the exact volume of each voxel (#2550). The boxes of the issue give 6.657 and 5.309 mm, both exact, and 24 random pairs are within
  0.01 %. *Still open elsewhere:* bodies closer than about one voxel (#2598, fix in the open PR #2683).
- **#2255:** the change for sharp edges (#2320) also removed these false warnings. A 20 mm cube, voxel edges 1 to 5, 100 positions: 16 false warnings before, 0 after.
  A block, a cylinder and an L shape: 0 of 60 each. *What remains:* at 1 to 8, a wrong wall without a warning for 2 of 60 cylinders. Only Python scripts can ask for
  such voxels, so I would close it with a sentence in the documentation.

## Your answer

**"As recommended" is enough**, or the numbers where you decide otherwise. #2210 also answers the warning of #2673; #2321 and #2256 belong together; #2215 needs partner B.
