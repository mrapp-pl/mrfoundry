# Eleven old questions for partner A

Checked on `main` at 5adc230 (2026-12-25). **Two are answered by later work; nine need your word.** All castings and values are invented.
`uv run python studies/open-decisions/examples.py` repeats today's numbers in about ten minutes; numbers from before come from the issues or an old version.
No program code was changed. *Voxel:* one small cube of the calculation grid. *Facet:* one flat triangle of the model surface.

| | Question | Recommendation | Effect in the example | Source needed? |
|---|---|---|---|---|
| #2210 | Does a tiny gap between two bodies cool the metal? | Yes as drawn, but show both moduli | modulus 9.0 or 11.25 mm | No; yes for a largest gap |
| #2213 | Warn when a separate casting has no ingate? | Yes | choke 0.50 instead of 0.10 cm², no warning | No |
| #2257 | From which depth do two bodies overlap? | Principle only: rounding of the file is no overlap | gating refused for a correct model | No |
| #2321 | Is the material in a sharp corner a wall? | Principle only: no | wall 0.12 instead of 21 mm, 20 s instead of 3 s | No, your definition |
| #2256 | What is the thinnest wall of a tapering body? | Principle only: the thin end | 28.5 instead of 40 mm, sometimes silent | No, your definition |
| #2215 | Show the exact CAD volume of a STEP model? | Yes, beside the calculated one | volume up to 1.2 % off, silent | Only for a warning limit |
| #2214 | Smoothing a cooling curve with uneven time steps? | Average the time as well | cooling at 7.4 instead of 2 K/s | No |
| #2212 | Is a level typed at the casting edge "at the edge"? | Yes, within rounding | false warnings, results right | No |
| #2216 | Store the program version with each analysis? | Yes, in the step | no number | No |
| #2211 | Check the volume of each body? | **Answered, can be closed** | error was 23.5 %, now 0.01 % | - |
| #2255 | Thinnest wall on very unequal voxels? | **Answered, can be closed** | 16 false warnings, now 0 | - |

## Needs your decision, largest effect first

**#2210 Tiny gap.** A 60 mm cube with a riser on it: touching, the modulus is 11.25 mm; with a gap of 0.01 mm left in CAD it is 9.0 mm.
*Today:* both faces of the gap count as cooling surface. No warning names the modulus.
*Options:* keep it; count small gaps as contact, which needs a largest gap (TODO(source)); or keep it and show both values.
*Recommendation:* the third: "if the bodies touch there, the modulus is 11.25 mm instead of 9.0 mm".
*For the engineer:* no number changes, but a modulus that is 20 % too low, and so perhaps a riser that is too small, is noticed.
*Decide with* #2673 (round necks), which proposes the same warning. #2666 (open PR) does not cover it.

**#2213 Casting without an ingate.** Two separate castings in one model, one ingate on the small one.
*Today:* "100 % filled", and the choke (the narrowest place of the gating) is 0.50 cm². The small casting alone needs 0.10 cm². No warning about it.
*Options:* warn, refuse, or document it. *Recommendation:* warn; name the casting and its share of the volume; bodies that touch count as one.
*For the engineer:* a forgotten ingate is noticed. No number changes.

**#2257 Touching or overlapping.** A riser that only stands on a block, turned in space, from a normal STL file.
*Today:* reported as overlapping in 12 of 12 positions. The volume is withheld and **the gating calculation is refused**. The modulus is right within 0.5 %.
*Options:* ignore the rounding of the file; ignore everything up to the facet error, which hides real overlaps; or only explain it.
*Recommendation:* the first as a principle. **No single limit does it:** 0.0001 % of the model size is right for two boxes, but a round riser on an 800 mm plate is still
reported in about half of the positions; the 0.001 % of the issue leaves a few. The depth has to be measured where the bodies meet.
*For the engineer:* correct models are no longer refused, once the method exists.

**#2321 Sharp corner.** A tetrahedron with legs of 50 mm. The largest ball inside is 21 mm wide.
*Today:* the program takes steps of the grid in a corner for a wall of 0.12 mm and refines to 100 million voxels. It warns, and the modulus is right.
*Options:* leave it, or say that a sharp corner is not a wall. *Recommendation:* the second as a principle; the method is still open.
A lower limit for the opening angle (23 instead of 39 degrees) repairs this example only: with one leg of 30 mm it still gives 0.5 instead of 17 mm. It also silences warnings about real ribs.
*For the engineer:* until a method is found, entering the wall by hand gives the result in 3 s.

**#2256 Slow taper.** An ellipsoid of 40 x 80 x 140 mm, 40 mm thick in the middle.
*Today:* 28.5 to 37 mm depending on its position. 17 of 30 positions give a warning; 2 are outside the stated uncertainty without one.
*Options:* A, follow the section to its thickest point; B, state a larger uncertainty for such bodies; C, keep the value and warn.
*Recommendation:* **not A, which the issue proposes.** A rib 10 mm at the root and 6 mm at the top gives about 6 mm today, which is what you want to know; A would run
into the block behind it and give about 40 mm. So: the thin end counts, and B where it can be calculated. C would warn on every rib with draft.
*For the engineer:* ribs stay as they are. Decide with #2321: both define what a wall is.

**#2215 Round STEP models.** Flat facets replace round surfaces: outer ones come out too small, bores too narrow.
*Today:* torus -1.2 %, long rod -1.0 %, sphere -0.5 %, a block with a 50 mm bore +0.7 %; the modulus of the torus is 9.92 instead of 10 mm. No message.
*Options:* show the exact volume, or warn above a limit (TODO(source)). *Recommendation:* show it beside the calculated one; that needs no limit.
*For the engineer:* the error of the mass is visible. Partner B must agree, because the import is theirs.

**#2214 Uneven time steps.** A curve that cools at 2 K/s all the time.
*Today:* with smoothing and one missing point the rate rises to 2.33 K/s, which looks like a thermal event; with steps of 1 s and then 10 s, to 7.4 K/s. No warning.
*Options:* average the time too, refuse such curves, or warn. *Recommendation:* average the time too; every case then gives 2.00 K/s.
*For the engineer:* nothing yet, no window or command uses it.

**#2212 Level at the edge.** The gate level is typed as 20.1 mm, exactly the bottom of the casting.
*Today:* "lies below the bottom", and for the metal level "cannot fill" at 99.999999 %. The results are right.
*Options:* one rounding tolerance for all levels, or explain it in the text. *Recommendation:* the tolerance that ingate levels already have, 0.0001 % of the largest coordinate.
*For the engineer:* fewer false warnings.

**#2216 Version of each analysis.** Each analysis stores the version of its method, but the version of the program is stored once per file.
*Today:* after a second analysis the first seems to come from the newer program.
*Options:* leave it; a new field in the file format; or write version and commit among the parameters that each step already has.
*Recommendation:* the third. Old and new programs read such a file (tried). Tell partner B; the format description needs one sentence.
*For the engineer:* an old result shows which program made it. No number changes.

## Answered by later work: proof

- **#2211:** the modulus now uses the exact volume of each voxel (#2550). The boxes of the issue give 6.657 and 5.309 mm, both exact, and 24 random pairs are within
  0.01 %. *Still open elsewhere:* bodies closer than about one voxel (#2598, fix in the open PR #2683).
- **#2255:** the change for sharp edges (#2320) also removed these false warnings. A 20 mm cube, voxel edges 1 to 5, the same 100 positions: 16 false warnings on the old
  version, 0 now. *What remains:* from 1 to 5 on, a wrong wall without a warning in about 1 of 60 positions for some shapes. Only Python scripts can ask for such voxels, so one sentence in the documentation is enough.

## Your answer

**"As recommended" is enough**, or the numbers where you decide otherwise. For #2257, #2321 and #2256 it means only the principle; the method would come back to you
with new examples. #2210 also answers the warning of #2673, and #2215 needs partner B.
