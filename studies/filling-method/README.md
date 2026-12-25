# How to simulate the filling of a mold: a study for ADR 0009

**Status: a study with prototypes. Nothing here is part of the program, and nothing is decided.** The
choice belongs to partner A. This page is the result; [REPORT.md](REPORT.md) holds the method, tables and
pictures. All material values are **fictitious** (density 7000 kg/m³, kinematic viscosity 1e-6 m²/s,
gravity 10 m/s²). No result was compared with a real casting, a water model or a book.

`n` is the number of voxels across a wall of 12 mm. "Fill time" is the time without losses.

## Recommendation

1. **Method for the flow: volume of fluid with a pressure projection (candidate A, `vof/`).** It is the only
   candidate that computes inertia, passes the known cases and stays stable. It needs a wall friction model
   and a faster pressure solver before it is worth a place in a package.
2. **First runner-up: the quasi-static model (candidate C, `quasistatic/`).** It has no inertia, so it is not a
   flow simulation. But it answers "in which order do upright walls fill" in seconds. It is the
   smallest useful first step (below) and stays useful as a preview beside A.
3. **Second runner-up: free-surface lattice Boltzmann (candidate B, `lbm/`), not as it stands.** This scheme
   creates motion from nothing, and its rising surface breaks up into a checkerboard of full and empty
   cells. That does not show that every lattice Boltzmann method fails.

| What the engineer asks | A | B | C |
|---|---|---|---|
| Order of filling, upright casting with one ingate: mean change of the fill times from n = 4 to 8 | 2 to 3 % of the fill time | 3 to 4 % | about 0 %, but 5 to 7 % away from A |
| Order of filling, flat ring | 7 % (n = 8 to 16: 9 %) | 14 % (10 %) | 20 % away from A |
| Part of the last tenth to fill that n = 4 and 8 share, plate and steps (chance: 0.1) | 0.84 to 0.90 | 0.73 to 0.84 | 1.0; shares 0.77 to 0.79 with A |
| Split of a given flow between two ingates | plausible, but **not settled** with the grid | plausible | wrong by default |
| Filling through a sprue from a given pressure | not a usable number yet: inflow 0.97 and 0.81 m/s at n = 4 and 8 | not usable | loss-free time only |
| Where metal fronts meet | not reliable as one place | no | only where symmetry forces it |
| Enclosed air | place and moment, never the pressure | no, false pockets | place, never the pressure |

## What each method gets wrong with two ingates on a runner

A hand calculation (energy and momentum along the runner, coefficients without a source, so it checks sign and size
only) gives the near ingate 27 to 55 % of the flow. Values while both ingates run full:

| | Near share, n = 4 / 8 / 16 | What is wrong |
|---|---|---|
| A | 23 / 29 / 39 % | **The share still climbs with the grid**, so it cannot be used as a number at 4 or 8 voxels per wall. The fill times change by 6 to 7 % at each step. Friction in the runner is far too low |
| B | 38 / 39 / not run | Share steady and plausible, but the last tenth to fill has only 57 % in common with A, and the metal between the jets is a checkerboard |
| C | 75 / 75 / 75 % | The wrong ingate leads. Missing inertia explains the sign; the 3 to 1 comes from a loss rule that grows with the length of the way. With an energy balance (an option) it is 27 to 50 %, depending on a coefficient `K_f` that needs a source. The surface stays level, so the region between the jets that fills last is missed |

## Time and memory

| Plate, given inflow, one thread | A | B | C |
|---|---|---|---|
| Measured, n = 8 (41 thousand open cells) | 80 s, 13 MB | 111 s, 31 MB | 0.4 s, 10 MB |
| Measured, n = 16 (332 thousand) | 32 min, 88 MB | 27 min, 192 MB | 3 s, 72 MB |
| 5 million open cells, 5 s pour | **15 to 49 h**, 3 GB (extrapolated) | 18 h, 7 GB (extrapolated) | **7 to 17 s, 2.5 to 4.5 GB (measured)** |
| 20 million open cells | 4 days or more, 12 GB (extrapolated) | 115 h, 29 GB (extrapolated) | 24 to 52 s, about 24 GB (extrapolated) |

The machine was shared, so times scatter by up to 40 %. In A about half of the time is the pressure solver, whose
iterations grow with the grid; a multigrid method and many threads are the way to hours or less. Neither was tried.

## Still unknown

- **Whether any of this is right for metal.** Nothing was compared with a measurement.
- **Friction and bend losses.** At metal viscosity the layer at the wall is thinner than a voxel. Neither A nor B
  predicts friction, so no pressure-fed filling time can be trusted. A wall friction model needs a source.
- **How A scales** to many threads and to millions of cells.
- **Air.** All candidates treat it as empty space. They can say where air is cut off, not what it then does.
- **Slanted and round walls.** The stairs of the voxels brake the flow in A even without friction.
- Surface tension, oxide films, heat and freezing: not in any prototype. Methods not tested: particles, two-phase flow.

## Smallest useful first step

**Candidate C with level surfaces (`pools`) and a given volume flow**, as a result named "order of filling, preview".

- *Gives:* a fill time per voxel, the region that fills last, places cut off from the vents. In seconds, with exact volume.
- *Needs from the user:* ingates, vents and the volume flow that the gating calculation already gives. **No
  coefficient without a source.** The core is about 400 lines of C++ (a merge tree).
- *Must refuse or warn* (AGENTS.md rule 11): several ingates; metal that falls; flat castings; and
  `S = u² / (2 g H)` above about 0.2 (`u` ingate velocity, `H` height of the casting). In ten coarse runs C was as close
  to A and B as they are to each other below 0.2, and not usable from 0.5. The limit needs partner A's approval.
- *Must not show:* ingate velocities or a filling time as results. They are inputs here.
- *Why first:* it fixes the inputs, the result format and the display that A needs later, and it gives A a baseline.

**Second step, separately decided:** A with a wall friction model, checked against one measured pour or water model.

## Decisions and sources that partner A would have to give

1. Is an "order of filling" without inertia useful enough to show, with these warnings?
2. Which answers must the flow simulation give first, and what computing time is acceptable for a casting?
3. A source for: wall friction, bend loss, junction coefficients `K` and `K_f`; viscosity, density and surface tension per alloy
   and temperature; how air leaves through the mold. All are TODO(source).
4. One measured filling, or a water model, to compare with. Without it the size of every loss stays a guess.
5. The limits of validity: `S`, the least number of voxels per wall (4 are too few for A in a sprue bend), and the size of grid change that is acceptable.
