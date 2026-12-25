# How to simulate the filling of a mold: a study for ADR 0009

**Nothing here is part of the program and nothing is decided;** the choice belongs to the partner responsible for physics.
[REPORT.md](REPORT.md) holds the evidence, terms and pictures. All material values are **fictitious**, and **no
result was compared with a real casting, a water model or a book.** Percentages are shares of the filling time without
losses; in the section on two ingates, shares of the flow. `g` is gravity; "voxels per wall" refers to a wall of 12 mm.

## Recommendation

1. **Direction for the flow simulation: volume of fluid (VOF).** The liquid share of each voxel is tracked and a pressure keeps the volume
   constant. It is the only prototype that computes inertia and gives usable velocity and fill fields. It is a direction to develop, not a finished method: it has no
   usable wall friction, and the split between ingates still changes with the grid.
2. **First runner-up: a quasi-static model (`pools`).** Metal lies in level pools that spill over rims; no inertia. It takes seconds and is the first step below.
3. **Second runner-up: lattice Boltzmann (LBM), not in this form.** The scheme creates motion from nothing, and its rising surface breaks up into a
   checkerboard of full and empty voxels. This says nothing about every lattice Boltzmann method.

## Two ingates on a runner: what each gets wrong

A hand calculation, whose loss coefficients have no source, puts 27 to 55 % of the flow through the ingate nearer to the sprue.

| | Near ingate at 4 / 8 / 16 voxels per wall | Wrong |
|---|---|---|
| VOF | 23 / 29 / 39 % | not settled, and below the hand range at 4 voxels; splash differs with the grid; friction far too low |
| LBM | 38 / 39 % / not run | nearly equal on two grids, which proves nothing; friction unusable; the rising surface is a checkerboard |
| quasi-static | 75 / 75 / 75 % | far outside the hand range and opposite to both flow solvers: mainly its loss rule (linear in flow and length), also no inertia. Do not use it for ingates |

## Time and memory (one thread)

| | VOF | LBM | quasi-static |
|---|---|---|---|
| Plate, 332 thousand voxels of metal, **measured** | 32 min, 88 MB | 27 min, 192 MB | 3 s, 72 MB |
| 5 million, pour of 5 s | 15 to 49 h or more, 3 GB (extrapolated) | 18 h, 7 GB (extrapolated) | 7 to 17 s, up to 4.5 GB (**measured** before its repairs, given flow, no velocities) |

VOF needs a pressure solver that scales to large grids and many threads. Two to four threads gained at most 1.7 times; a better solver was not tried.

## Still unknown

- Whether any of it is right for metal, and how large friction and bend losses are. So **no filling time through a sprue can be trusted**.
- What enclosed air does. The methods treat air as empty space: at best they show where it is cut off (untested, and not usable in LBM), never its pressure.
- Slanted walls (voxel stairs brake the flow), many threads, heat, surface tension.

## Smallest useful first step

**`pools` with a given volume flow, shown as "order of filling, preview", together with one measured pour or water model.**

- *Gives:* a filling time per voxel and the places that fill last, in seconds.
- *Honest value:* in a casting whose metal forms one pool it equals sorting the voxels by height. The model pays off with chambers that are joined only above a rim:
  in the one such test casting it was 6 to 9 % away from VOF (8 to 13 % from LBM), sorting by height 14 to 17 % from VOF. It also fixes the inputs, result format and display that VOF needs later.
- *Warns or refuses* for several ingates, falling metal, flat castings (limit still to be set), and above `S = u² / (2 g H) = 0.2` (`u` peak ingate velocity, `H` casting height; at
  0.5 m/s this means `H` above 63 mm). Up to `S = 0.2`, upright castings were 2 to 7 % away from VOF, about as much as VOF and LBM from each other; from
  0.2 to 0.4 it was 7 to 15 %, above that 15 to 48 %. The limit comes from this study alone, on a coarse grid: **TODO(source)**.
- *Never shows* ingate velocities or the total filling time as results; both follow from the given flow.
- *The measurement* is what decides whether VOF is worth its cost. Without it every loss stays a guess.

## What is needed from the partner

Is a preview without inertia worth showing? Which answers must the simulation give first, in what computing time? Sources for wall friction, bend and
junction losses, alloy viscosity and surface tension, and venting of the mold (all TODO(source)). Approval of the limits: `S`, "flat", voxels per wall.
