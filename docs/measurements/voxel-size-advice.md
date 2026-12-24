# Can the modulus tell the right voxel size before a run?

Measurement for issue #2472. A coarse grid makes the solidification times of the solver too long, and the check of a
finished run says so. This page asks what can be said **before** the run, for castings with walls of different
thickness. The advice of `mrfoundry.workflow.voxel_size_advice` rests on it.

**All materials are fictitious.** These are numerical results of this solver, not properties of an alloy or a sand.

## Answer

- **For the last solidification time, yes.** The modulus of the whole casting (volume over cooling area), counted in
  voxels, tells how wrong it can be:

  | Modulus | Error of the last solidification time, set used for the choice | Separate test set |
  |---|---|---|
  | 2.25 voxels or less | up to 66 % | up to 93 % |
  | above 2.25 voxels | at most 8.1 % (105 runs) | at most 7.8 % (136 runs) |
  | above 4 voxels | at most 3.3 % (39 runs) | at most 2.7 % (24 runs) |

  The advice names the limits as 10 % and 5 %. All times were too long, none too short.
- **For the times of the single walls, no.** Above 4 voxels, a 12 mm fin on an 84 mm block was still 34 % too long.
  A thin wall next to a thick one raises neither the modulus nor the last time.
- **The modulus of a feeding zone is no better.** In 25 of the 32 castings all walls drain into one hot spot. There is
  then one zone, which is the whole casting. With two zones, the smaller zone modulus gave the same limits. (Zones from
  `find_hot_spots` at 2 mm in a separate script; the tool below does not repeat this point.)
- **The number of voxels across the thinnest wall is worse.** To catch every error above 10 %, it also flags 178 of the
  210 good runs of the test set. The modulus flags 42.

## Method

- **Castings:** 32 long bodies of rectangular walls, 12 to 84 mm thick, calculated as one layer of cells with insulated
  ends. All faces lie on voxel faces, so every grid has the right volume.
- **Set used for the choice:** 15 castings (steps, a block with a fin, two blocks with a neck), with the materials of
  issue #2409 and three contacts: 400 and 3000 W/(m2 K) and practically perfect contact. 180 runs.
- **Test set:** 17 castings of other shapes (T, L, hollow box, plate with two ribs, three steps), with 3000 W/(m2 K) and
  three other sets of materials: a light metal, a wide freezing range, a heavy sand. 272 runs.
- **Order:** both sets were calculated first. The measure and the two limits, which come from the plain bodies of issue
  #2409, were written down after the first set was evaluated and before the test set was. No limit was changed after that.
- **Grids:** 12, 6, 4 and 3 mm. The reference is t = t(1.5 mm) - (t(3 mm) - t(1.5 mm)) / 2. The divisor 2 belongs to
  the order of 1.6 measured in issue #2409. The 1.5 mm grid itself is at most 3.3 % away from the reference.
- **Local time:** the time in the middle of each rectangular wall.

## Thin walls

Half the thickness of the wall itself, in voxels, says something about its own time. In both sets, every wall that was
more than 10 % off had 5 voxels or less from its surface to its middle. This is no advice yet: it was found on the
first set and flags 392 of the 492 good walls of the test set. The program does not use it.

## Limits

- **No bound.** The numbers are the worst of 452 runs. The largest errors that passed a limit are not far below it.
- **The advice is cautious.** At 2.25 voxels or less, 74 of the 136 runs of the test set were right within 10 %.
- **Few runs above 4 voxels:** 63 in both sets together.
- **Not measured here:** curved and oblique walls, chills, sleeves, bodies that are short in all three directions. For
  short bodies, issue #2409 has plain cubes, cylinders and spheres, and the two limits come from there.
- **The reference is the same solver** on a finer grid. An error that does not shrink with the voxel does not show.
- A grid that gives the casting a wrong volume adds an error of its own (issue #2408).

So the check of the finished run decides, not this advice.

## Repeat it

```
uv run python tools/measure_voxel_size_advice.py          # a quick look, one or two minutes
uv run python tools/measure_voxel_size_advice.py --full   # these tables, over an hour
```
