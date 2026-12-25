# Candidate A: volume of fluid with a pressure projection

This page describes one of the methods of the filling study: how it calculates the way liquid metal
fills a mold on a voxel grid, what it gets right, what it gets wrong and what it costs. The code is
`solver.cpp` (C++20) with the wrapper `solver.py`; `study.py` holds the extra measurements. All
material values are **fictitious** (density 7000 kg/m3, kinematic viscosity 1e-6 m2/s, gravity
10 m/s2 unless a case says otherwise).

`n` is the number of cells across the characteristic length of a case. For the castings that is a
wall of 12 mm, so n = 4, 8, 16 means cells of 3, 1.5 and 0.75 mm.

> **In short**
>
> - Volume is conserved to about 1e-12 of the liquid. Nothing became unstable in any run.
> - Free fall, a liquid at rest, the slot and the swinging column agree with their exact answers.
> - Filling times, and which ingate gives more, can be used at 4 to 8 cells per wall. Speeds at
>   ingates changed by 8 to 24 % from 4 to 8 cells where the flow is a result and not given.
> - Where the metal splashes, details do not converge: a tiny change of a solver setting changes
>   the picture of the splash by up to 1 % of the metal, and in earlier versions by more.
> - It is costly: 0.5 to 1 microsecond per filled cell and step, thousands of steps, and a pressure
>   solution that gets slower on larger grids. A casting of 10 million cells would take days.

Words such as "volume of fluid", "piecewise linear interface", "staggered grid", "conjugate
gradients" and "incomplete factorization" are common names. TODO(source): a reference for each name.
Every equation below is derived here.

## Equations

The liquid has a constant density `rho` and kinematic viscosity `nu`. In a fixed box:

- **Volume.** What flows in flows out, so in the liquid `div u = 0`. The liquid fraction `F` of a
  cell changes only through its faces: `dF/dt + div(F u) = 0`.
- **Momentum.** `du/dt + div(u u) = -grad(p) / rho + nu laplace(u) + g`. As `div u = 0`,
  `div(u u) = (u . grad) u`.
- **Surface.** Air has no mass and gauge pressure 0, so `p = 0` at the surface, and no friction
  acts there. Surface tension is not modeled.
- **Walls.** No flow through them. WALL: also no sliding. SLIP: no friction.

**Pressure.** After gravity, friction and advection the velocity `u*` has sources. The pressure
removes them: `u = u* - (dt / rho) grad p` with `div u = 0` gives `div((dt / rho) grad p) = div u*`.

**Pressure at the surface.** Between a liquid cell center and the surface at a distance `theta dx`
the pressure falls from `p` to 0. So the face there gets the gradient `-p / (theta dx)` and not
`-p / dx`. With `p = 0` at the center of the air cell instead, the level would be wrong by up to one
cell.

## One step

Velocities live on faces; `F` and `p` live in cells. Velocities are stored half a step away from `F`
(`u` at `n + 1/2`, `F` at `n`). Then `F` moves with the velocity in the middle of the step, which
makes free fall exact and adds no damping to a swinging column.

1. **Time step.** `dt` is the smallest of: `cfl dx / (sum of the inflow or outflow speeds of a
   cell)`, with the gain by gravity in the step included; `wave_factor sqrt(dx / g)`; and
   `dx**2 / (8 nu)`. The harness asks for the state 1000 times per run, which shortens some steps;
   small cases take 1000 steps only because of that.
2. **Lists.** Wet cells and three rings around them. Only the list of open cells is scanned as a
   whole.
3. **Momentum** (explicit). On each face near liquid,
   `u* = u + dt (g + friction) - dt / dx sum(U_f (u_f - u))`. The sum equals `div(u u) - u div u`:
   conservative inside the liquid, where the divergence is 0, and safe at the surface, where it is
   not. `u_f` comes from upstream with a limited slope, corrected for the way traveled in the step.
   Friction at a WALL uses the wall distance `dx / 2`.
4. **Surface planes.** In each partly filled cell a plane is laid whose normal follows from the 26
   neighbors (weights 1, 2, 4) and whose position gives the liquid fraction exactly. Walls repeat
   the fraction beside them (right contact angle). The planes give the distance of cell centers to
   the surface, and two such distances give `theta`.
5. **Which cells get a pressure.** Cells with `F > 0.5`. Three special rules:
   - *Capped*: the surface looks at a wall right beside it. With `div u = 0` the last air there
     could never leave. Such a cell keeps `p = 0` until the next step would fill it, and then takes
     exactly the volume that is missing.
   - *Enclosed*: `0.5 < F < 1` and no emptier neighbor. The small void closes over about
     `void_steps` steps.
   - *Overfull*: `F > 1` pushes its excess out in the next step.
6. **Pressure.** Conjugate gradients with an incomplete triangular factorization, start value from
   the step before, until no cell gains or loses more than `tolerance` of its volume in the step.
7. **Velocities outside.** Faces without a solved cell take the mean of their known neighbors, three
   layers deep. Liquid thinner than half a cell and far from solved cells flies on its own.
8. **Move the liquid.** One direction after the other, in an order that changes from step to step.
   The volume through a face is the part of the slab `u dt` behind it that lies under the plane.
   With split directions a full cell is overfilled for a moment. So cells with `F > 0.5` get the
   term `F += dt (du/dx)` in each direction. Its sum over the directions is `dt div u`, which is
   taken out exactly at the end. Every flux leaves one cell and enters the next, so the volume is
   kept to rounding whatever the pressure solution does. If the new velocity is too fast, step 8 is
   split into shorter ones.
9. **Settle.** Liquid above `F = 1` goes to neighbors with room.

**Bounds.** Fluxes never exceed the liquid or the air in the slab. If the sum of the inflow Courant
numbers is at most 1/2, `F` stays in [0, 1] wherever `div u = 0`. It can pass 1 in capped cells. Then:

- *Moved*: excess goes to neighbors. This is conservative but not physical. 0.4 to 3 cell volumes in
  a whole casting run.
- *Left over*: if no neighbor has room, `F > 1` stays until the next pressure solution. The largest
  value inside a step was 1.33 (one cell, `ring`, n = 4); the largest one seen in the records was
  1.067. Of about 200 samples per run at most 2 had a cell above 1.001.
- *Clipped*: values closer than 1e-12 to 0 or 1 are set to 0 or 1. This is the only volume error.

**Inlets.** INLET faces carry exactly the given speed. For a PRESSURE_INLET the given pressure is read
as that of metal at rest in a basin, so the cell gets `p_inlet - rho v**2 / 2` at inflow. This choice
matters: read as a static pressure (`static_head=1`), the energy limit of `sprue_plate` would no
longer hold. In that run the first speed in the ingate rose from 0.92 to 1.15 m/s.

## Numerical diffusion

Plain upwind advection (`order=0`) acts like an extra viscosity of about `|u| dx (1 - C) / 2` with the
Courant number `C`. At 1 m/s and 1.5 mm cells this is about 5e-4 m2/s, 500 times the viscosity of the
metal. With limited slopes (the default) this holds only at extrema and jumps; smooth regions have an
error of second order. Boundary layers of metal are far thinner than a cell. So **wall friction and
the losses in bends are results of the grid, not of the viscosity**.

## Tuning numbers

No number was fitted to a case. "Effect" is the time to 80 % full in `plate_two_ingates` (0.898 s) and
`sprue_plate` (1.16 s) at n = 4.

| Number | Default | What it does | Effect of a change |
|---|---|---|---|
| `cfl` | 0.4 | Courant number of the throughflow of a cell; above 0.5 step 8 splits | 0.2: 0.879 and 1.20 s, twice the steps, 6 times less moved volume |
| `wave_factor` | 0.25 | step limit from surface waves of one cell | with `cfl` 0.2 no change of the period |
| `tolerance` | 1e-7 | rest of the pressure solution, cell volumes per step | 1e-5: 0.898 and 1.17 s, half the iterations; 1e-9: 0.892 and 1.15 s |
| `void_steps` | 10 | steps in which an enclosed small void closes | 3 or 30: 0.885 to 0.892 and 1.09 to 1.14 s |
| `capped_fill` | 0.95 | fraction up to which a cell can be capped | 0.8 or 0.99: 0.885 to 0.898 and 1.16 to 1.17 s |
| `theta_min` | 1e-4 | smallest distance to the surface, in cells | 1e-2: 0.892 and 1.17 s |
| `order` | 1 | limited slopes; 0 is plain upwind | 0: 0.879 and 1.11 s |
| `static_head` | 0 | meaning of the inlet pressure, see above | 1: 1.36 s, as metal splashes out of the vent early |
| `threads` | 1 | OpenMP threads | 2 threads change rounding and the preconditioner |

Fixed in the code: `F = 0.5` as the limit of a solved cell; 3 rings and 3 layers; `TINY_FILL` 1e-12;
`ALMOST_FULL` 1e-5 (such a cell needs no plane); `DROP_END` 1e-2 (see "What surprised me"); 97 % of
the dropped entries added to the diagonal of the preconditioner; at most 8 passes of step 9.

The scatter of the last column, about 2 % and 6 %, is as large for harmless changes as for important
ones. It is the scatter of the splash, not a trend.

## Results: cases with a known answer

Records: `data/vof/<case>_n<n>.json`. Further numbers: `python -m vof.study <name>`.

| Case | Quantity | n = 4 | n = 8 | n = 16 |
|---|---|---|---|---|
| rest | largest speed, m/s (exact 0) | 2.9e-6 | 4.0e-6 | 4.1e-6 |
| rest | largest pressure error / largest pressure | 4.9e-5 | 2.3e-5 | 9.9e-6 |
| falling_block | error of the center of mass / edge, at 90 % of the fall | 6e-4 | 2e-5 | 1e-6 |
| falling_block | error of the shape, share of the volume | 2.9e-2 | 1.2e-3 | 5.6e-5 |
| slot | largest error of the profile | 6.7 % | 1.6 % | 0.39 % |
| slot | error of the mean velocity | 12.5 % | 3.1 % | 0.78 % |
| u_oscillation | error of the period | 0.7 % | 0.3 % | 0.2 % |
| u_oscillation | amplitude lost per period | 4.7 % | 5.4 % | 6.0 % |
| u_vessel | mean level, mm (reference 36.50) | 35.75 | 34.93 | 34.63 |
| u_vessel | mean level with the lost metal added, mm | 36.500 | 36.500 | 36.500 |
| jet | force on the plate / exact | 0.781 | 0.928 | 0.982 |
| jet | stagnation pressure / exact | 0.957 | 0.991 | 1.000 |
| drain | jet speed / exact | 0.967 | 0.955 | not run |
| drain | contraction `C` from the level | 0.946 | 0.911 | not run |
| column_collapse | front at 3, 4, 6 widths, in `sqrt(a / g)` | 1.68, 2.16, 3.12 | 1.60, 2.12, 3.00 | 1.60, 2.12, 2.96 |
| column_collapse | largest growth of the energy | 2.9 % | 1.1 % | 0.5 % |
| column_collapse | energy left at the end | 0.50 | 0.70 | 0.78 |

The largest volume error over liquid in all records is 3.7e-12 (`jet`, n = 16).

- **rest.** With the surface at 0, 0.3 or 0.7 of a cell the speed is below 1e-7 m/s and follows the
  tolerance (below 1e-10 m/s with 1e-10). At exactly 0.5, the value of the case, cells switch between
  solved and not solved, and `theta_min` leaves up to 2.4e-5 m/s in longer steps than those of the
  harness.
- **slot** is second order. The error is that of the wall distance `dx / 2`.
- **u_oscillation.** The loss per period is proportional to the amplitude (6.0, 2.9 and 1.4 % for
  1/4, 1/8 and 1/16 of the width at n = 16) and hardly depends on the step. This is the mark of a
  loss that grows with the square of the speed, as in a flow that separates at the two sharp
  corners. From the energy balance the loss per period is `(4/3) zeta A / L`, which gives
  `zeta` of about 1.2 velocity heads for the bend. It is not the damping of the surface. The size of
  `zeta` has not been checked against anything.
- **u_vessel.** The goal is missed for a reason outside the solver: the metal shoots up the right arm
  and 1.8, 3.7 and 4.4 % of it leaves through the OUTFLOW cells at the top. With this metal added
  the level is exact.
- **jet.** The force lacks 22, 7 and 2 %. The sheet on the plate is thinner than one cell
  at n = 4. Sheets thinner than half a cell get no pressure, and momentum is not conserved at the
  surface. This belongs to the method: **a stream needs at least 8 cells to press correctly**.
- **drain.** The jet is 3 to 5 % too slow and does not get better from n = 4 to 8, and `C` is close to
  1. The floor is only a quarter of the hole thick, and in the solution the metal stays
  attached to the sides of the hole with a pressure below 0 there (down to -42 mm of metal at n = 8).
  A liquid cell at a wall cannot let air in, so the free contraction does not form. An experiment
  that gave cells at a wall beside air the pressure 0 when they were sucked moved `C` to 0.90 (n = 4)
  and 0.93 (n = 8) without a clear gain; it was removed. Plain upwind makes it worse (0.92).
- **Energy.** It should never grow. The remaining growth falls with the grid. Part of it can come from
  the record, as the velocity belongs to half a step before the fill; this was not separated.
- **Symmetry.** A mirrored grid gives the same column to 1e-6; a turned grid differs by 3 to 4 % of
  the metal at the end of `column_collapse`, because the directions are split. The symmetry records
  of `ring` and `plate` are near 1e-6 but say nothing, because the mold is full at the end. At 40 %
  of the run turned grids differ by 1.2 % (`ring`), 1.9 % (`steps`) and 4.8 % (`plate`). A tolerance
  of 1e-9 instead of 1e-7 alone changes the fill by 0.3 % (`plate`) and 0.9 % (`steps`).

## Results: castings

All castings ran to the end without instability. "Steps" include those the harness forces.

| Casting | n | Open cells | Steps | Time, s | Per open cell and step, s | Filled | 50 / 80 / 95 % full, s |
|---|---|---|---|---|---|---|---|
| plate | 4 | 5 184 | 2 084 | 3.1 | 2.9e-7 | 1.000 | 0.972 / 1.555 / 1.849 |
| plate | 8 | 41 472 | 3 977 | 80 | 4.8e-7 | 1.000 | 0.972 / 1.555 / 1.847 |
| plate_two_ingates | 4 | 5 824 | 2 109 | 5.7 | 4.6e-7 | 1.000 | 0.546 / 0.881 / 1.060 |
| plate_two_ingates | 8 | 46 592 | 4 741 | 144 | 6.5e-7 | 1.000 | 0.548 / 0.877 / 1.048 |
| steps | 4 | 4 096 | 1 833 | 3.5 | 4.7e-7 | 1.000 | 0.768 / 1.229 / 1.461 |
| steps | 8 | 32 768 | 3 313 | 47 | 4.3e-7 | 1.000 | 0.768 / 1.229 / 1.462 |
| ring | 4 | 2 080 | 1 054 | 1.1 | 5.1e-7 | 1.000 | 0.390 / 0.643 / 0.803 |
| ring | 8 | 16 480 | 2 113 | 17 | 4.7e-7 | 1.000 | 0.386 / 0.643 / 0.794 |
| ring | 16 | 132 032 | 4 171 | 426 | 7.7e-7 | 1.000 | 0.391 / 0.652 / 0.793 |
| sprue_plate | 4 | 5 824 | 3 304 | 7.6 | 3.9e-7 | 0.970 | 0.646 / 1.157 / 1.824 |
| sprue_plate | 8 | 46 592 | 6 502 | 201 | 6.6e-7 | 1.000 | 0.749 / 1.246 / 1.546 |

At n = 16 only `ring` ran. `plate` and `steps` were estimated at 20 to 30 minutes and were left
out, as were the two other plates and `drain`.

With a given inlet speed the filling time follows from the volume and tests nothing. Only
`sprue_plate` tests it. At n = 8 it is 95 % full after 1.55 s; without losses the case would fill in
0.86 s, with one velocity head lost in 1.21 s. In the first steady part the ingate runs at 0.92 m/s
(n = 4), where a loss-free flow would have 1.59 m/s. So three velocity heads are used, one of them the
jet itself and two in the sharp bends. A real sprue may lose more or less; nothing here was checked
against a measurement.

### What an engineer reads, and how far to trust it

| Answer | How it changes with the grid | Use |
|---|---|---|
| Order of filling | rank correlation of n = 4 and 8: 0.99 (`plate`, `steps`), 0.92 (`plate_two_ingates`), 0.91 (`sprue_plate`), 0.90 (`ring`; 8 to 16: 0.86) | good for the large picture, not where metal runs over the floor and splashes |
| Time at which metal comes to stay, per 3 mm block | mean change 2 to 3 % of the filling time (`plate`, `steps`), 7 to 11 % (others); one block in twenty is off by 8 to 35 % | sections, not single places |
| Speed at an ingate, flow given | near 0.25 and 0.31 m/s, far 0.75 and 0.69 m/s at n = 4 and 8 | the far ingate gives more on both grids; its share is good to about 10 %, that of the near one to about 25 % |
| Speed at an ingate, pressure given | 0.77 and 0.69 m/s at n = 4 and 8 (mean from 20 to 90 % full) | about 15 %, plus the unknown error of the losses in bends |
| Place where fronts meet | `plate_two_ingates`, center of the largest region: x = 62 and 51 mm, z = 79 and 85 mm | about 10 mm; see below |

The search for meeting fronts in the harness expects fronts that close a whole section. Here the metal
first runs along the floor as a layer and then rises, so in `ring` the largest region jumps around
the ring from grid to grid and does **not** show the known place opposite the ingate. The first layer
does reach that place from both sides, after 0.396, 0.325 and 0.315 s on the three grids. Mirrored
cells of `ring` fill 0.2, 13 and 22 ms apart on average: finer grids lose the symmetry, because small
differences grow in the splash.

### Enclosed air

Air is not calculated. Every empty region has gauge pressure 0, wherever it is and however small it
becomes. The method can therefore show **where** and **when** the metal cuts a region off from the
vent. It cannot give the pressure in such a region, whether the air escapes through the sand, how much
it holds the metal back, or the size of the bubble that remains. In the calculation an enclosed region
simply fills up; every mold but `sprue_plate` at n = 4 (97 %) was full at the end. A real casting can keep a pocket there. The place where a region
closes last is a warning, never a proof that the casting is sound. The opposite also holds: metal
that sucks at a wall (`sprue_plate` has -58 mm of metal in the sprue at n = 4) does not draw in air,
although it would in a permeable mold.

## Cost, and a large casting

Machine: Intel Xeon at 2.3 GHz, shared with two other programs, one thread. A repetition of `plate`
and `steps` at n = 8 gave the same results and times within 3 %; across the day the same run differed
by up to 40 % with the load of the machine.

- **Time**: 0.7 to 1.2 microseconds per *filled* cell and step in the castings. Shares at n = 8
  (`plate`): pressure 52 %, momentum 26 %, moving the liquid 15 %, the rest 5 %. Two threads: 1.2 to
  1.7 times faster.
- **Pressure iterations** per step: 21 at n = 4 and 33 at n = 8 (`plate`), so they grow with about the
  2/3 power of the length in cells.
- **Memory**: 94 bytes per cell of the whole box with its two ghost layers, and about 115 bytes per
  open cell. That is 170 to 260 bytes per grid cell in the castings.

Extrapolation. This is arithmetic, not a measurement. Assumptions: cells of 1 mm; a pour of 5 s; the
mold half full on average; steps of `0.375 dx / (1 m/s)` as in `plate` down to `0.205 dx / (1 m/s)` as
in `sprue_plate`, so 13 000 to 24 000 steps; 0.45 microseconds per filled cell and step without the
pressure and 0.52 with 32 iterations; iterations that keep growing with the 2/3 power of the length;
open cells are 20 % of the box.

| Open cells | Iterations per step | One thread | Memory now |
|---|---|---|---|
| 5 million | about 90 | 18 to 33 hours | 2.9 GB |
| 10 million | about 110 | 40 to 75 hours | 5.9 GB |
| 20 million | about 130 | 4 to 7 days | 12 GB |

With a preconditioner whose iterations do not grow, the pressure would stay near 0.5 microseconds.
The three rows would become roughly 9 to 17, 18 to 33 and 36 to 65 hours on one thread. Storage only
near open cells would bring the memory to about 250 bytes per open cell, 1.3 to 5 GB. How well the
method scales to many threads has not been measured.

## A temperature field (not implemented)

Each volume of liquid that passes a face in step 8 should carry its heat: the heat flux is the liquid
flux times `rho h` of the donor cell. The content `F rho h` is stored, not the temperature. Then heat is
conserved with the volume, and no new extrema appear as long as the directions are treated like `F`,
including the correction term. Step 9, the clipping and the void rules must move heat with the
liquid. Conduction in the metal and to the mold is a second, explicit part. Upwind transport of `h`
smears a cold front over several cells, so limited slopes are needed as for the momentum. Cells with
little liquid have almost no heat content and need care when `h` is computed as heat over volume.
Viscosity that rises with the solid fraction would need an implicit friction term, as the explicit
limit `dx**2 / (8 nu)` becomes very small.

## In a production version

`solver.cpp` has 908 lines, 804 of them code. Hard parts:

- **Pressure solver.** A multigrid preconditioner on an irregular region that changes in every step,
  with distances to the surface in its coefficients. The present one runs in sequence; each thread has
  its own block, so the iterations rise with the threads (33 to 39 with 2).
- **Same result on any number of threads.** Sums and preconditioner blocks depend on the threads now,
  and in a splash the smallest difference grows. Step 9 runs in sequence and depends on the order of
  the cells.
- **Special rules** (capped, enclosed, drops). They are most of the logic, each one was needed, and
  each one is hard to test alone.
- **Sparse storage** of the box without breaking the neighbor access.
- **Thin walls.** Below about 4 cells per wall nothing here was tested except the 6 mm step with 2.

## Known weaknesses

- Liquid thinner than half a cell feels no pressure. Films and thin jets carry too little force.
- Momentum is not conserved at the surface; an impact depends on the grid.
- Metal never lets go of a wall by suction, and cavities never keep air.
- When the last cell of a region fills, the metal stops within one step. Pressure peaks at such moments
  depend on the time step and mean nothing.
- Curved and oblique walls are stairs. Their extra loss was not measured.
- Largest speeds are often those of single drops or short impacts: up to 1.7 to 2.9 m/s in the plates with a runner or a
  sprue, where the energy limit of `sprue_plate` is 1.62 m/s. Use the speed at a gate.
- No surface tension, no turbulence model, no air, no heat.

## What surprised me

- **A level surface at exactly half a cell started to move** (1e-2 m/s). Two distances from one center
  to the surface were limited separately and contradicted each other. One common depth for all
  directions fixed it.
- **Normals in the corners** of a box were slightly wrong, because the diagonal neighbors of a corner
  cell are walls in two directions. This alone caused 5e-5 m/s in a liquid at rest.
- **Drops that hang in the air.** A remnant of 0.002 cells sat at the rear side of its cell for good,
  because the plane is laid anew in every step. Its velocity grew to 3.5 m/s and made the time step
  shorter. The rear of a falling drop is now spread over its cell, and its last hundredth goes at
  once. The first versions of this rule were worse than the fault: the energy of `column_collapse`
  grew by 8 to 12 % instead of 3 %.
- **Full cells were half of the cost.** After the pressure solution they have `F = 1 - 1e-8` and got
  a plane like a surface cell.
- **Faster than the jet.** When a flat jet hits the plate, the first sheet leaves at up to 2.3 times
  the speed of the jet and slows down later. No instability was seen; the speed at the end is 1.01.

## What must not be trusted

- Single places and times in a splash, and the exact shape of a surface that breaks.
- The place where fronts meet in layered filling, as the harness reports it.
- Pressures on walls under thin sheets, pressure peaks, and pressures below 0.
- The size of losses in bends, and so the time to fill through a sprue, without a comparison with a
  measurement.
- That a mold is filled without a pocket because the calculation says it is full.
- The time and memory of the large castings: they are extrapolated over two orders of magnitude.
