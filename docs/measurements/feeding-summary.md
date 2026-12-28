# Does the riser hold enough metal? One page for partner A

Summary of [feeding-from-simulation.md](feeding-from-simulation.md), state of 2026-12-28. **Nothing of it is in the
program, and the model stays a study until you decide.** All numbers come from invented castings and fictitious materials.

## The answer in short

The program can calculate this from a finished solidification run, without a change of the solver. For a casting without
a neck, under a riser that is 1.5 times as high as wide, the times already answer it: where the riser was solid after the
casting, next to no void was left in the casting (at most 0.0001 % in 126 runs, 0.009 % in a block on a thick plate). The
new model is worth its effort where the times do not help: **behind a neck that closes**, for **a riser that runs empty**
because it is too flat, for a casting as high as its riser, and to say **how much** is missing and **how deep** the riser
sinks.

## What you would see

A cube of 60 mm with two different risers:

| | Riser 60 x 60 mm | Riser 40 x 50 mm |
|---|---|---|
| Riser solid, compared with the casting | 14 s after it | **33 s before it** |
| Metal missing in the casting | none | 0.23 to 0.45 cm3, below the riser |
| Riser sinks by | 10 to 20 mm of 60 mm | 15 to 45 mm of 50 mm |
| Shown today | the times | the times, and from #2970 on a line that the riser feeds nothing more |

A range, because the model does not know whether loose crystals sink with the liquid. It would also mark the place in
the 3D view, and always say what it does not cover: **feeding distance and centerline porosity**. With a
sufficient riser it calls a bar fed at every length tried, up to 24 times its thickness.

## What is missing

| Input | State |
|---|---|
| Shrinkage on solidification | has a place in the material files; the public library has no alloy yet, so no value with a source |
| Contraction of the liquid above the liquidus | no place in the files, TODO(source); 0.5 of the 5.5 % in the study |
| Solid fraction at which crystals stop moving | no place in the files, TODO(source); decides between the two ends of the range |
| Heat loss of the open riser top | TODO(source); with an invented value the riser froze up to 12 % sooner |

## Your decisions

| Question | Options | I recommend |
|---|---|---|
| 1. How far does the program go? | A. only the times, as now. B. also list the pockets that were cut off from every riser: when, where, how large. C. also calculate the missing volume and the sinking | **B now, C later**; only C sees a riser that runs empty |
| 2. For C: one number or a range? | one number needs the solid fraction above, with a source | the range |
| 3. For C: how much void is acceptable? | a volume, a share of the casting, or "none below the riser". In the study 0.1 % needed a riser modulus of about 1.06 times that of the casting, 0.01 % about 1.2 times | no default; the engineer gives it, and without it the program shows the volume and no verdict |
| 4. For C: a boss higher than the riser? | the variants disagree completely on where the void is | give the volume, but no place, with a warning |
| 5. For C: a riser without a cover? | refuse, warn, or couple the sinking to the heat (a change of the solver, with an ADR) | warn |

**Why B now.** The run can already follow these pockets (#2816), but `mrf solidify` does not show them. B needs no new
input and no source. Tried on 31 runs of the study's castings
([table](data/feeding-2026-12-28/regions.txt)):

| Runs | Largest pocket cut off from every riser |
|---|---|
| 15 in which the model finds 0.05 % of void or more | 5 to 34 % of the casting |
| 16 in which it finds less than 0.01 % | none in 12 runs, at most 0.9 % in 4 |

In 6 of the 15 the riser is solid **after** the casting, so the times look fine, and yet 23 to 29 % of the casting was
cut off: one riser for two blocks that a thin bar joins.

**What the table does not prove.** It is no independent test: the model and the pockets use the same temperatures and the
same regions, so a pocket that is still liquid must leave void in the model. Of the 15 runs, 9 are one riser for two
blocks. No run fell between 0.01 and 0.05 %; in the study 33 of 433 did.

**An empty list does not mean that the casting is fed.** An independent check with 141 more runs found void without a
pocket that the grid resolves in 9 of them:

| Casting | Void | Riser solid |
|---|---|---|
| Plate 150 x 150 x 20 mm, riser 50 x 50 mm but only 10 mm high (also with half the voxel size) | 0.22 % | after the casting |
| Block higher than the riser at its side, or as high | 3 to 10 % | after the casting |
| Boss as high as the riser, or higher | 2 to 5 % | just before the casting |

The flat riser runs empty while it is still connected. By hand it lacks about 1 cm3: it holds 25 cm3, and 5.5 % of the
plate and the riser is 26 cm3. The other two depend on the variant of the model (question 4). The opposite, a pocket above
5 % of the casting with next to no void, was found in 2 runs with freezing ranges of 450 and 600 K. So B shows one way in
which feeding fails, the cut connection. It does not say how much metal is missing. A pocket is a place to look at, not a
defect.

**Why C later.** Without a shrinkage value with a source it could only show numbers for materials that the user enters.
The prototype would also have to be written anew: it keeps no result for each pocket. And no result has been compared
with a real casting. Before C is trusted, a trial casting with a riser that is too small on purpose should be cut open
and measured.

## How sure this is

- All calculations of the report were repeated with the program of 2026-12-28 (main at 7565c5a9), also the 60 invented
  castings (301 runs) and the castings with thick blocks (132 runs). They give the same numbers, to the digits that are
  stored. Only the pictures were not drawn again.
- The 31 runs above are new. They are a few simple shapes chosen from the study, not a random sample. In all of them the
  riser stands on top; none is flat or lower than the casting.
- The comparison with hand calculations shows that the balance of metal is right, not that a real casting behaves so.
- `study/riser-margin` is about another question: whether a coarse grid can swap the order of riser and casting. Its
  proposal waits for you in `JOINT_REPORT_DRAFT.md` there.
