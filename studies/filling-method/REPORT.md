# Filling of a mold: comparison of three numerical methods

The result on one page is [README.md](README.md). This report explains how it was reached. Details, all
equations and all tuning numbers are in the `NOTES.md` of each prototype; `REVIEW.md` beside it was written by
another author. **Where the two disagree, the review counts**, except for defects marked as repaired. Prototypes, reviews and this report were
written by AI agents; no engineer has checked them yet.

All material values are **fictitious**. `n` is the number of voxels across a wall of 12 mm, so n = 4, 8, 16 means
voxels of 3, 1.5 and 0.75 mm. "Fill time" in a percentage is the time without losses.

**Terms.** *Open cell*: a voxel that metal may fill. *Head*: energy of the metal as a height; one *velocity head* is u² / (2 g). *Slip wall*: a wall without friction.
*Checkerboard*: neighboring voxels that are alternately full and empty. *Share of an ingate*: its part of the total flow. *Runs full*: metal covers the
whole section. *Pressure projection*: the step that finds the pressure which keeps the volume constant. TODO(source) for the names of the methods.

## 1. What a filling method must deliver

| Answer | Why it matters | Can a calculation without air and heat give it? |
|---|---|---|
| Order in which the parts fill | cold metal, last places to fill | yes |
| Velocity at each ingate, and the split between ingates | too fast an ingate breaks the surface of the metal | yes, if losses are right |
| Time to fill | freezing before the mold is full | only with a pressure at the inlet; with a given flow it is volume over flow |
| Places where air is enclosed | gas defects | place and moment only, never the pressure or whether the air escapes |
| Places where metal fronts meet | cold shuts | place yes; whether they join needs temperature |
| Temperature at the end of filling | start of the solidification | not yet: needs heat carried with the metal |

The method has to work on the voxels of `mrf-mesh` (cells of equal width, one material per cell) and at about 4 voxels per wall.

## 2. Size of the problem

With a velocity U = 0.5 m/s, a wall L = 12 mm and ν = 1e-6 m²/s (fictitious) the Reynolds number is U L / ν = 6000. A
layer slowed down by the wall has the thickness √(ν t): 0.15 mm after the metal has passed one wall
thickness (t = L / U) and 1 mm after 1 s. A voxel at n = 4 is 3 mm. So **the layer at the wall is never
resolved**, and what a simulation shows as friction is made by the grid and the scheme. A finer grid does not
cure this at a usable cost. The flow is also sensitive: once metal splashes, a tiny change grows. Large-scale answers
can still be good; single splashes cannot.

An explicit method needs steps of about C Δx / u. With Δx = 1 mm, C = 0.4 and u = 1 to 2 m/s, a pour of 5 s takes 12,000 to
25,000 steps. The lattice Boltzmann method is bound to its own speed of sound and needs several times more.

## 3. The candidates

**A. Volume of fluid with projection (`vof/`).** Unknowns: the liquid fraction F of each cell and the
velocities on its faces.

    div u = 0,   dF/dt + div(F u) = 0,   du/dt + (u·grad) u = −grad p / ρ + ν lap u + g,   p = 0 at the surface

Each step moves the velocities, solves one linear system for the pressure so that no volume appears, and moves the
liquid with planes that represent the surface in the cells. Volume is exact to rounding.

**B. Free-surface lattice Boltzmann (`lbm/`).** Unknowns: 19 populations of particles per cell that stream and relax.
Density and velocity are their moments; pressure is cs² (ρ − ρ0), so the liquid is slightly compressible. No linear
system. Mass is exchanged between surface cells along the links, exact to rounding.

**C. Quasi-static (`quasistatic/`).** No inertia. Metal lies in pools with level surfaces; with a given volume it
is geometry alone. The pools form a tree: they start at the lowest points and join at the rims, and the volume below
each level is exact. Variants: `pools` (this; the variant recommended as a first step), `combined` (the default of the code; the surface also drops toward the front by one critical depth
(q²/g)^(1/3), an assumption) and `potential` (front driven by pressure; about 20 to 170 times slower, no better).

Not tested: particles (moving or on a grid), an artificially compressible finite volume method, flow of metal and air together.

## 4. How they were tested

`common/` holds the cases, the runner and the measures; a prototype sees only the case. The answers of the known cases were derived by
hand and derived again independently before use; all eight held, several measures were corrected (that check left no record in the repository). Each prototype was written from
the equations by one author and then repeated and attacked by another: 155 of 156 repeated records agreed in every
digit apart from times; the start of the other one depends on the number of threads of a library. That
was before some code was repaired. **This code was only tested by its own author, mainly on the cases that had failed; no second author reviewed it again:**

| Repaired after the review | Tested with |
|---|---|
| A, `vof/solver.cpp`: the pressure inlet, which lost one velocity head, and the speeds along its opening | `python -m vof.study ducts` |
| A, `vof/solver.cpp`: the new option `void_time_s` (off by default) | energy of the collapsing column, `vof/NOTES.md` |
| A, `vof/study.py`: the new duct check itself | hand values |
| C, `quasistatic/`: defects 1, 2, 7 and 8 of its review, and the new error for defect 9 (not tested for several pools over a drain) | `python -m quasistatic.traps` |
| C, `quasistatic/`: the new option `flow="energy"` (off by default) | `python -m quasistatic.gates`, hand values only |

`report/preview.py`, written after an independent reading of this report, was not reviewed by a second author either.

Three measures compare fill times between grids and methods: the mean change of the time at which metal comes to stay, the rank correlation,
and the common part of the last tenth to fill (0.1 by chance). All are taken on blocks of 3 mm. **This hides differences inside
a block**, which is why the checkerboard of B was seen in the pictures and not in the numbers.

## 5. Cases with a known answer

n = 4 / 8 / 16; "-" means not run or not in the model. The first cases test pressure (rest), gravity and transport (falling block), wall friction of a slow flow (slot),
inertia and damping (swinging column), impact (jet), outflow (drain) and communicating vessels. The last three rows are extra tests of the reviews, not part of `common/cases.py`.

| Case | Measure (exact) | A | B | C |
|---|---|---|---|---|
| rest | largest speed, m/s (0) | 3e-6 / 4e-6 / 4e-6 | 1e-14 in this case; other levels start to move, up to 0.3 | 0 |
| falling block | error of the fall over the way fallen | 0.2 / 0.01 / 0.001 % | 13 / 2.8 / 0.7 % | arrives at once |
| slot | error of the profile | 6.7 / 1.6 / 0.39 % | 2.3 / 0.62 / 0.16 % | no motion |
| swinging column | error of the period | 0.7 / 0.3 / 0.2 % | 2.4 / 1.8 / 1.1 % | level at once |
| | amplitude lost per period (0) | 4.7 / 5.4 / 6.0 % | 10 / 10 / 16 % at n = 8 / 16 / 32 (review) | |
| jet on a plate | force / exact | 0.78 / 0.93 / 0.98 | 0.63 / 0.65 / 0.94 | none |
| drain | speed of the jet / exact | 0.97 / 0.96 / - | 0.90 / 0.84 to 0.87 / - | loss-free by definition |
| U-shaped vessel | mean level, with metal lost at the top | exact | 0.92 to 1.0 without it, volume exact | exact |
| all | volume error over liquid | 4e-12 | 4e-13 | 1e-13 |
| box filled evenly from below | flat surface | flat, error at most 0.17 cell | checkerboard | flat |
| full duct, metal viscosity | friction settles with the grid | no: 0.0009 / 0.0019 / 0.0047 after 2 s, too low | no: 0.23 / 0.06 / 0.02 with a smooth start, about 15 times more at n = 8 after a disturbance of 1e-6 m/s | - |
| collapsing column | growth of the energy (0) | 3 / 1 / 0.5 % | 2.1 / 4.9 / 1.7 % | - |
| closed periodic box without drive | the energy falls | not run | grows, up to 1.67 times the start | - |

- **A.** The loss of the swinging column is a corner loss: it is proportional to the amplitude and vanishes without corners. Its size does not settle.
  The growth of energy by 3 and 1 % has no known cause. A second defect adds to it when the steps are made smaller: small voids close in a fixed number of steps, and the
  column then gains up to 3.4 times its energy. Closing them in a fixed *time* cures that part; it is an option and off by default.
- **B.** A separate program written from the equations alone gave the same growth of energy to four digits, so it is the scheme and not a slip.
  27 instead of 19 velocities cured it in the box, but not in ducts with walls. Other collision rules were not tried.
- **C.** Everything that needs inertia is outside the model.

## 6. Castings

Sections through the middle, colored by the time at which metal comes to stay; C is shown with `pools`.

![plate](report/images/arrival_plate_n8.png)
![two ingates](report/images/arrival_plate_two_ingates_n8.png)
![steps](report/images/arrival_steps_n8.png)
![ring](report/images/arrival_ring_n8.png)
![sprue](report/images/arrival_sprue_plate_n8.png)

Mean change of the fill times over the fill time, and the common part of the last tenth to fill:

| Casting | A 4, 8 | A 8, 16 | B 4, 8 | B 8, 16 | A, B at 8 | A, B at 16 | A, C `pools` at 8 | A, C `combined` at 8 |
|---|---|---|---|---|---|---|---|---|
| plate | 2.7 % / 0.84 | 2.3 % / 0.93 | 3.2 % / 0.84 | 1.6 % / 0.92 | 3.2 % / 0.93 | 2.2 % / 0.89 | 3.9 % / 0.98 | 4.9 % / 0.79 |
| steps | 2.1 % / 0.90 | - | 4.2 % / 0.73 | - | 3.6 % / 0.87 | - | 4.7 % / 0.97 | 6.7 % / 0.77 |
| plate_two_ingates | 6.4 % / 0.75 | 6.9 % / 0.59 | 5.6 % / 0.80 | - | 8.4 % / 0.57 | - | 11.0 % / 0.53 | 11.2 % / 0.50 |
| ring | 7.2 % / 0.87 | 8.5 % / 0.55 | 13.6 % / 0.12 | 9.9 % / 0.45 | 15.4 % / 0.16 | 9.0 % / 0.59 | 22.7 % / 0.49 | 21.0 % / 0.00 |
| sprue_plate | 24.2 % / 0.78 | - | 25.3 % / 1.00 | - | 28.2 % / 0.67 | - | 71.4 % / 0.50 | 66.8 % / 0.49 |

- **Upright, one ingate, given flow** (plate, steps): A and B agree within 3 to 4 %, and A changes by 2 to 3 % per halving of the voxel. C is 4 to 5 % away with `pools`
  and 5 to 7 % with `combined`.
- **Two ingates:** see section 7. **Flat ring:** no method is converged. The metal shoots over the floor as a thin layer, and C has no such layer.
- **Where fronts meet.** The search for ridges in the arrival time finds splashes: the metal does not arrive with one closed front but in
  layers. Only the first layer on the floor of the ring has a clear meeting place, and A and B find it opposite the ingate on every
  grid, after 0.41, 0.31, 0.32 s (A) and 0.68, 0.52, 0.46 s (B) at n = 4, 8, 16. The last places to fill are the better question.

![moments](report/images/moments_plate_n8.png)

### When is the order of filling without inertia good enough?

`python -m report.preview`: mean change of the fill times over the fill time / rank correlation. `S = u² / (2 g H)` compares the height to which the ingate jet could rise with the
height H of the casting.

| Casting | n | u, m/s | S | `pools` - A | `pools` - B | sorting by height - A | A - B |
|---|---|---|---|---|---|---|---|
| plate | 4 | 0.25 | 0.03 | 1.7 % / 1.00 | 4.3 % / 0.99 | 1.7 % / 1.00 | 4.3 % / 0.99 |
| plate | 4 | 0.5 | 0.13 | 4.7 % / 0.98 | 5.3 % / 0.98 | 4.7 % / 0.98 | 4.7 % / 0.98 |
| plate | 4 | 0.6 | 0.19 | 7.4 % / 0.95 | 6.0 % / 0.97 | 7.4 % / 0.95 | 6.8 % / 0.95 |
| plate | 4 | 0.75 | 0.29 | 14.9 % / 0.81 | 8.3 % / 0.94 | 14.9 % / 0.81 | 11.9 % / 0.84 |
| plate | 4 | 0.9 | 0.42 | 25.6 % / 0.74 | 10.3 % / 0.91 | 25.6 % / 0.74 | 23.1 % / 0.71 |
| plate | 4 | 1.0 | 0.52 | 26.2 % / 0.84 | 12.1 % / 0.88 | 26.2 % / 0.84 | 24.4 % / 0.82 |
| plate | 4 | 1.5 | 1.17 | 48.0 % / 0.38 | 20.2 % / 0.66 | 48.0 % / 0.38 | 40.2 % / 0.61 |
| steps | 4 | 0.25 | 0.04 | 1.8 % / 1.00 | 5.0 % / 0.98 | 1.8 % / 1.00 | 4.9 % / 0.98 |
| steps | 4 | 0.5 | 0.17 | 4.9 % / 0.98 | 5.9 % / 0.97 | 4.9 % / 0.98 | 5.2 % / 0.97 |
| steps | 4 | 0.6 | 0.25 | 6.6 % / 0.96 | 7.5 % / 0.95 | 6.6 % / 0.96 | 6.6 % / 0.96 |
| steps | 4 | 0.75 | 0.39 | 10.1 % / 0.91 | 9.9 % / 0.92 | 10.1 % / 0.91 | 7.8 % / 0.94 |
| steps | 4 | 0.9 | 0.56 | 15.5 % / 0.80 | 13.6 % / 0.84 | 15.5 % / 0.80 | 9.7 % / 0.91 |
| steps | 4 | 1.0 | 0.69 | 24.0 % / 0.53 | 15.4 % / 0.80 | 24.0 % / 0.53 | 14.9 % / 0.77 |
| ring | 4 | 0.15 | 0.09 | 8.3 % / 0.87 | 21.9 % / 0.55 | 8.3 % / 0.87 | 19.7 % / 0.62 |
| ring | 4 | 0.25 | 0.26 | 12.1 % / 0.79 | 24.1 % / 0.43 | 12.1 % / 0.79 | 21.7 % / 0.55 |
| ring | 4 | 0.5 | 1.04 | 21.5 % / 0.55 | 27.3 % / 0.29 | 21.5 % / 0.55 | 22.3 % / 0.51 |
| two_basins | 4 | 0.25 | 0.03 | 5.7 % / 0.94 | 8.9 % / 0.92 | 14.0 % / 0.80 | 4.5 % / 0.97 |
| two_basins | 4 | 0.5 | 0.13 | 8.7 % / 0.90 | 12.8 % / 0.84 | 16.5 % / 0.74 | 8.0 % / 0.90 |
| two_basins | 8 | 0.25 | 0.03 | 5.8 % / 0.94 | 7.8 % / 0.94 | 14.1 % / 0.80 | 3.2 % / 0.99 |
| two_basins | 8 | 0.5 | 0.13 | 9.3 % / 0.92 | 11.2 % / 0.89 | 16.2 % / 0.78 | 5.4 % / 0.96 |

- **With one basin `pools` is the same as sorting the voxels by height.** The model is worth its code only with separate basins (`two_basins`: two chambers joined above a rim),
  where its error is about half of that of sorting. Even there it is 6 to 9 % away from A, because metal that falls over the rim splashes.
- Upright with one basin: up to S = 0.2 `pools` is 2 to 7 % away from A, A and B are 4 to 7 % away from each other. From 0.2 to 0.4 it is 7 to 15 %; above that 15 to 48 %, which is useless.
- S does **not** detect flat castings: the ring fails already at S = 0.09, where A and B disagree too.
- u must be the *peak* velocity. The limit 0.2 rests on these runs at n = 4 only and is no more than a proposal (TODO(source)); a limit for "flat" is missing.

## 7. Two ingates on a runner

Hand calculation (`quasistatic/REVIEW.md`, section 3), `v` ingate and `u` runner velocities, `K` loss at the ingate, `R` loss of the runner between the
ingates, `K_f` the part of the runner's velocity head that does not drive the ingate:

    K_f u1² + K v1² = (R + K_f) u2² + K v2²

Behind the first ingate the runner is slower and its pressure higher, which favors the far one; losses favor the near one. With K = 1, K_f from 0 to 1
and R from 0 to 0.5 the near share is 0.27 to 0.55. **K, K_f and R have no source (TODO(source))**, so this checks sign and size only.

| Near share, both ingates full | hand | A, n = 4 / 8 / 16 | B, n = 4 / 8 | C, n = 4 / 8 |
|---|---|---|---|---|
| runner 12 mm high | 0.27 to 0.55 | 0.23 / 0.29 / **0.39** | 0.38 / 0.39 | 0.747 / 0.750 |
| runner 24 mm high | 0.42 to 0.52 | 0.411 / 0.411 / - | 0.443 / 0.451 | 0.660 / 0.663 |

First row: both ingates more than 99 % full, before 97 % of the fill time; the reviews used slightly different windows and give 0.246 / 0.300 for A. A and B
move toward an equal split with the larger runner, as the hand calculation says. **The share of A has not settled**: it grows by 0.06 and then by 0.09, and at
n = 16 it meets the value that B gives on all its grids. That the two agree there is encouraging, not a proof. At n = 4 A lies below the corridor, and with the large runner slightly below it.
Which of them is closer to a real casting is open. C with the energy balance as an option gives 0.500, 0.354 and 0.268 for K_f = 0, 0.5 and 1; it then only repeats the hand
calculation, needs marked ingates and cannot tell an ingate from a branch of the runner.

A at n = 4 and 8 fills a valley between the two jets last; at n = 16 mostly the top layer, as in C (common part of the last tenth, A and `combined`: 0.50 at n = 8, 0.87 at n = 16).

## 8. Filling through a sprue from a given pressure

The only case in which the filling time is a result. Without losses it is 0.86 s, with one velocity head lost 1.21 s.

| | A, n = 4 | A, n = 8 | A, frictionless walls, n = 4 / 8 | B, n = 4 / 8 | C |
|---|---|---|---|---|---|
| 50 / 80 / 95 % full, s | 0.74 / 1.44 / not in 2 s | 0.75 / 1.21 / 1.60 | 0.83 / 1.33 / - and 0.95 / 1.39 / - | 78 and 95 % full after 2 s | 95 % at 0.88 |
| mean ingate velocity from 20 to 90 % full, m/s | 0.97 | 0.81 | 1.00 / 0.91 | 0.44 / 0.51 | 1.05 |
| metal lost through the vent when 80 % full | 42 % | 17 % | 38 / 34 % | not separated | none |

A's inlet first lost one velocity head too many, a mistake in the code. The review found it with a straight duct; it is repaired, the duct is now a
check, and these are the new values. B at n = 4 ends at 78 %, so its mean stops there.

- **The filling time of A is not a usable number yet.** The metal shoots across the plate and out of the vent, so a harmless change of the step
  moves the time to 80 % between 1.25 and 1.51 s at n = 4. The inflow falls from 0.97 to 0.81 m/s between the grids.
- **B** cannot be used: its friction depends on the grid and on disturbances. **C** gives the loss-free time (`pools` 0.862 s) or, with one
  head assumed, 1.31 s (`combined`).
- **A** shows that the flow at n = 4 and at n = 8 is not the same: at 4 voxels the metal stays attached in the bend by suction, at 8 it separates and leaves an empty
  space behind the inner edge. Four voxels are too few there. In a sprue and runner alone the speed had not settled at n = 16;
  the whole case was not run there.
- None of the methods predicts wall friction. For this short sprue it is small beside the bend and the jet; in long, thin runners it is not.

## 9. Thin walls and 4 voxels per wall

- A stream needs about 8 voxels to press correctly on a wall (A: force 0.78 at 4, 0.93 at 8). Liquid thinner than half a cell feels no pressure.
- Slots of 1, 2 and 3 cells carry 3.0, 1.5 and 1.2 times the exact laminar flow in A.
- Slanted walls are stairs. Without any friction the duct at 26.6 degrees loses 0.31 (n = 4) and 0.18 (n = 8) velocity heads per 12 mm in A,
  at 45 degrees 2.5 and 0.51.
- C does not care about the thickness: levels stay equal however narrow a passage is. That is right for slow metal, not for a wall in which it freezes.

## 10. Enclosed air

Air is empty space with gauge pressure 0 in all three. In principle they can find the place and the moment at which metal cuts a region off from the vents.
They cannot know the pressure in it, whether the air leaves through the sand, whether it holds the metal back, or the bubble that remains: a pocket
simply fills. This was not tested against a known answer: the largest enclosed volume in A changes up to three times with the grid (two ingates 31, 11 and 10 % of the
cavity), and in C no air was ever cut off in the four castings with a given flow. **"No air left" says nothing about the casting.** In B the checkerboard makes about a thousand false pockets in the plate, so not even the place can be used during filling.

## 11. Cost

| Casting | n | open cells | A: steps, s, MB | B: steps, s, MB | C: s, MB |
|---|---|---|---|---|---|
| plate | 4 | 5,184 | 2,084, 3.1, 2.4 | 11,277, 7.1, 5.8 | 0.096, 1.5 |
| plate | 8 | 41,472 | 3,977, 80, 13 | 22,257, 111, 31 | 0.38, 9.9 |
| plate | 16 | 331,776 | 8,133, 1,938, 88 | 44,213, 1,607, 192 | 2.6, 72 |
| steps | 4 | 4,096 | 1,833, 3.5, 2.3 | 7,922, 4.9, 6.1 | 0.087, 1.6 |
| steps | 8 | 32,768 | 3,313, 47, 14 | 15,579, 79, 35 | 0.45, 11 |
| steps | 16 | 262,144 | - | - | 2.3, 79 |
| plate_two_ingates | 4 | 5,824 | 2,109, 5.7, 3 | 7,854, 5.5, 7.1 | 0.091, 1.8 |
| plate_two_ingates | 8 | 46,592 | 4,741, 144, 16 | 15,573, 117, 38 | 0.45, 12 |
| plate_two_ingates | 16 | 372,736 | 10,640, 3,663, 108 | - | 2.6, 85 |
| ring | 4 | 2,080 | 1,054, 1.1, 1.9 | 2,336, 0.97, 5 | 0.049, 1.2 |
| ring | 8 | 16,480 | 2,113, 17, 10 | 4,393, 16, 27 | 0.33, 8 |
| ring | 16 | 132,032 | 4,171, 426, 63 | 8,554, 238, 170 | 1.6, 58 |
| sprue_plate | 4 | 5,824 | 3,704, 8.8, 3.1 | 10,833, 5.7, 7.7 | 0.18, 1.9 |
| sprue_plate | 8 | 46,592 | 7,465, 209, 18 | 21,665, 137, 41 | 0.94, 13 |
| sprue_plate | 16 | 372,736 | - | - | 5.4, 90 |

Time per open cell and step at n = 8: A 0.43 to 0.65 µs (0.7 to 0.9 µs at n = 16), B 0.12 to 0.22 µs. A spends about half of it on the pressure, whose iterations grow
with the grid (22, 34, 60 at n = 4, 8, 16 in the half-full plate).

**5 to 20 million open cells, 5 s pour, one thread.** Only the values marked "measured" are; the others are extrapolated over one to two orders of magnitude.

| | A | B | C |
|---|---|---|---|
| steps, 5 million cells | 13,000 to 24,000 | 100,000 | none; follows events |
| 5 million | 15 to 49 h, 3 GB | 18 h, 7 GB | 7 to 17 s and 2.5 to 4.5 GB, **measured** before its repairs |
| 10 million | 34 to 113 h, 6 GB | 46 h, 15 GB | - |
| 20 million | 3 to 11 days, 12 GB | 115 h, 29 GB | 24 to 52 s, about 24 GB |

The case with two ingates and the repaired sprue need more steps than assumed here, 28,000 to 32,000 for 5 million cells, so the upper values of A can grow by a third.
Two to four threads made A only 1.0 to 1.7 times faster, and its result changed with them; its preconditioner is not built for more. B ran 1.8 to 2.0 times faster on two threads with the
same result: this is its real advantage. One flow field of C costs 10 to 29 s at 5 million cells.

## 12. How hard is it to write in C++?

| | A | B | C |
|---|---|---|---|
| Prototype, lines of C++ | 900 | 1000 | 930, of which about 450 for `pools`; plus 870 lines of Python for geometry and time |
| Easy | momentum, transport | streaming and collision | the tree of pools |
| Hard | pressure solver that scales; same result on any number of threads; rules for voids and drops | the surface; stable collision at metal viscosity; walls | shelves and ties; telling gates from runners |
| Missing before use | wall friction, closing time for voids, multigrid | a stable scheme, then all that A misses | warnings and limits of validity |

**Temperature later.** In A and B each volume that crosses a face takes its heat along; heat is then conserved like volume, and the open point is smearing in thin walls. C has no velocities
that could carry heat, so it can only give the time at which each place filled.

## 13. What cannot be trusted

- Any filling time from a given pressure, any friction, any loss in a bend, from any of the three.
- Single splashes, largest speeds in the field, pressure peaks at impact.
- A result at 4 voxels per wall wherever a stream turns, separates or thins out.
- The agreement of two grids or two methods as proof. It shows consistency, not truth.
- The limit `S` = 0.2 for C: a few runs on one coarse grid, judged against A, not against metal.
- The large-casting costs of A and B.

## 14. How to repeat

From `studies/filling-method`, after `uv sync --all-packages --locked` in the repository. A C++20 compiler is needed.

    uv run python -m common.run vof --n 4 8            # minutes
    uv run python -m common.run lbm --n 4 8
    uv run python -m common.run quasistatic --n 4 8 16 --set model=combined --tag _combined
    uv run python -m common.run quasistatic --n 4 8 16 --set model=pools --tag _pools
    uv run python -m common.run vof --case plate plate_two_ingates ring --n 16      # two hours
    uv run python -m common.run lbm --case plate ring --n 16                        # half an hour
    uv run python -m vof.study ducts       # the pressure inlet
    uv run python -m quasistatic.traps     # the repaired defects of C
    uv run python -m quasistatic.gates     # the split between ingates in C
    uv run python -m report.evaluate       # data/summary.json
    uv run python -m report.preview        # data/preview.json
    uv run python -m report.tables         # the tables of sections 6 and 11
    uv run python -m report.pictures 8     # report/images/

The known cases at n = 16 run the same way with `--case`. The tests of the reviews that are not listed here were done with scripts that are not in the repository.

Raw records are not in git; `data/summary.json` holds the numbers of every run.
