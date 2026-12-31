# How the solvers for mold filling work

This page derives the method of `mrfoundry.flow` in `packages/mrf-flow`: how it calculates the way liquid
metal fills a mold on a voxel grid. `ReferenceFillingSolver` is written to be read and checked;
`FillingSolver` does the same in C++ ([The fast solver](#the-fast-solver)). It is for a reader with a foundry or
engineering background and for the next developer. The decision for this method is ADR 0023.

Everything here is derived from the balances of mass and momentum in our own words. All numbers belong
to **fictitious materials**. The methods have common names (volume of fluid, piecewise linear interface,
staggered grid, pressure projection). TODO(source): a reference that we have read for each name.

> **What this means for a result**
>
> - **It is not validated.** It was compared with known answers and with its own finer grids, never with a
>   casting, a water model or an experiment.
> - **Walls have no friction and the metal has no viscosity.** So a time to fill through a sprue or a thin
>   channel cannot be trusted. With a given flow the time to fill is volume over flow and proves nothing.
> - **No air.** Empty space has the pressure 0, as with perfect vents. But no air gets between the metal and a
>   wall: metal that has filled a space up to a closed top can hang there by its suction
>   and drains late or not at all.
> - **No heat.** The metal neither cools nor freezes.
> - **Splashes are not predictable.** Once the metal splashes, a tiny change grows. Large-scale answers can
>   still be good, single drops cannot.

## Equations

The metal has the constant density `rho`, the velocity `u` and the pressure `p`; `g` is gravity and `F` the
share of a cell that holds metal.

```text
div u = 0                                   what flows in flows out
dF/dt + div(F u) = 0                        the metal moves with its velocity
du/dt + (u . grad) u = -grad(p) / rho + g   momentum
p = 0                                       at the surface and in empty space
```

No metal flows through a wall, and a wall does not brake metal that slides along it. An inlet is a cell
that is always full of metal with the given velocity.

**Why no viscosity.** In a fast flow of metal the layer that a wall slows down is far thinner than a voxel. A
friction calculated from the first cell would be a result of the voxel size, not of the metal. A law for the
wall needs a source (TODO(source)).

## Grid and time

`F` and `p` belong to cells, the velocities to the faces between them: each face has only the component
through it. So the flow into and out of a cell is known without interpolation.

The velocities live **half a step before** the fill. The fill then moves with the velocity in the middle of
its step, which makes free fall exact in time and adds no damping to a swinging column.

## One step

### 1. Length of the step

The step is the shorter of two:

- At most the share `COURANT_NUMBER` of a cell flows through it. With `s` the largest sum of the speeds into
  or out of a cell and `w = COURANT_NUMBER * dx`, `s dt + g dt**2 = w` gives
  `dt = 2 w / (s + sqrt(s**2 + 4 g w))`. The second term covers the speed that gravity adds. This is an
  estimate, because the pressure changes the speeds after it. The transport checks again and splits its step.
- `WAVE_STEP_FACTOR * sqrt(dx / g)`, a fraction of the time scale of waves as short as a cell.

A step also ends when an output is due, when the inlets close and when a region is full.

### 2. Gravity and advection

As `div u = 0`, `div(U v)` equals `div(U v) - v div U`. Written for the box around a face, the change of its
velocity `v` is

```text
v_new = v + dt * g - dt / dx * (sum over the sides of U_side * (v_side - v))
```

with `U_side` counted outward. In the metal, where `div u = 0`, this conserves momentum. At the surface,
where the velocities in the air are only carried on, it stays harmless. `v_side` comes from upstream, with a
slope from its neighbors, taken at the middle of the way that passes the side in the step. The slope is
limited to twice the smaller of the two differences and is 0 at an extremum, so no new extremum appears.

At a wall across `v` the metal has the velocity 0. Along a wall `v` goes on unchanged, as there is no friction.

**Metal without a pressure** (section 4) may be a trace that a much fuller cell feeds. The equation above
assumes the same amount of metal on both sides, so the trace would hardly notice what joins it, and would gain
speed as long as it is fed. There metal that slides off the edge of a wall brings the velocity 0 toward that
wall (in the bulk this would brake the flow around every corner), and the velocities mix by the amounts of metal `M` instead. With the share
`s = dt / dx * U_in * M_side / M` for each side through which metal comes in:

```text
v_new = v + dt * g + (sum of s * (v_side - v)) / (1 + sum of s)
```

### 3. Surface

In a partly filled cell the surface is a plane. Its **normal** is the direction in which the fill of the 26
neighbors falls, with the weights 4, 2 and 1 for neighbors across a face, an edge and a corner. A solid cell
repeats the fill beside it, so the metal meets a wall squarely. Its **position** follows from the fill.

With `m . x = a` for the plane, all `m >= 0`, `m1 <= m2 <= m3` and `m1 + m2 + m3 = 1`, the volume below it is a
pyramid less the corners that stick out of the cube. For `a <= 1/2`:

```text
a < m1                a**3 / (6 m1 m2 m3)
m1 <= a < m2          (3 a (a - m1) + m1**2) / (6 m2 m3)
m1 + m2 <= a          (a - (m1 + m2) / 2) / m3
otherwise             the second line less ((a - m2)**3 + max(a - m3, 0)**3) / (6 m1 m2 m3)
```

Above 1/2 the air is the smaller part, and the same formulas give its volume. The first three lines can be
solved for `a`; the last needs a short search (`surface_planes.py`).

### 4. Pressure

Gravity and advection leave velocities `u*` that would create or destroy volume. The pressure takes that
away:

```text
u = u* - dt / rho * grad(p)       with       net outflow of u = wanted outflow
```

One such equation for each cell with a pressure gives a linear system. Its matrix is symmetric. The reference
solves it directly, so no tolerance hides in the result.

**Which cells.** Those with `F > 1/2`: their center lies in the metal. The pressure falls from `p` to 0 on the
way from the center to the surface, `theta dx` long. So the slope toward an empty neighbor is
`p / (theta dx)`. `theta` comes from the depths `d` of both centers below the planes: `d1 / (d1 - d2)`. With the
surface at the center of the empty cell instead, a level would be wrong by up to one cell.

**Wanted outflow.** It is 0, except in three places where the plain equation has no way to fill the last bit
of a cell or to empty one that is too full:

- *Small voids.* A cell with `1/2 < F < 1` and no emptier cell around it closes in the time in which metal
  falls over one cell, `sqrt(2 dx / g)`.
- *Excess.* Metal above `F = 1` leaves in the same time.
- *Below a ceiling.* The last air there could never leave while `div u = 0`. Such a cell keeps the pressure 0
  until the step that fills it, and then takes exactly what is missing. Only the flow after the pressure tells
  whether a step fills it, so the pressure is calculated again when it does. The rule holds for a wall in any
  direction that the surface faces, while the cell is less than `CAPPED_FILL` full.

The first two take a **time** and not a number of steps. A fixed share per step gives speeds that grow like
`1 / dt`: in a test the last step before the mold was full was very short, and the metal reached 1e6 m/s.

**A region without a surface**, when the mold is almost full, can only take what flows in. The equations
would contradict each other if its voids asked for anything else. There the voids share the inflow, each by
its size, and the pressure is 0 at the highest void, or at the highest cell when there is none. When a cavity
is full, the inlet faces that feed it close. Faces that feed another cavity stay open.

### 5. Velocities around the metal

The next step reads velocities up to two faces away from the metal. Faces without a calculated velocity take
the mean of their known neighbors, layer by layer. Metal without a pressure flies on its own: it keeps the
velocity from section 2.

### 6. Moving the metal

The metal moves along one axis after the other, in an order that changes from step to step. Through a face
goes the part of the layer `u dt` behind it that lies below the plane. What leaves one cell enters the next.

Along a single axis the flow is not free of sources: a full cell is squeezed along `x` and stretched along
`z`, and would be over- or underfilled in between. So a cell that is more than half full at the start gets
`dt * du/dx` added in each direction. The sum over the directions is `dt * div u`, which is taken off at the
end. So the volume is kept to rounding, whatever the pressure is.

Three rules follow:

- Metal still above 1 goes to neighbors with room. All cells ask at once, so the order of the cells does not
  matter.
- Metal that falls and touches no cell with a pressure counts as spread evenly over its cell. A plane could
  lean on the metal behind it and hold it at the upper side while its speed grows. At the rear of such a drop,
  when less than `DROP_END_FILL` is left, all of it moves on. The price: a thin drop gets longer as it falls.
- A fill within 1e-12 of 0 or 1 is set to 0 or 1. This is the only change of the volume, and
  `FillingState.rounded_volume_m3` reports its sum.

## Numbers of the scheme

They belong to the method, not to a material, and stand in `scheme.py`, for both solvers. None was fitted to a
measurement. The study of filling methods varied most of them in a prototype: the effect on filling times was
as large as that of harmless changes, such as another output interval.

| Number | Value | Reason |
|---|---|---|
| `COURANT_NUMBER` | 0.4 | below 1/2, so that a cell cannot be overfilled in one direction |
| `MAX_TRANSPORT_COURANT_NUMBER` | 0.5 | the limit itself; above it the transport is split |
| `WAVE_STEP_FACTOR` | 0.25 | the period of the swinging column did not change with a shorter step |
| `SOLVED_FILL` | 0.5 | the center of the cell lies in the metal |
| `CAPPED_FILL` | 0.95 | choice |
| `ALMOST_FULL`, `ALMOST_EMPTY` | 1 - 1e-5, 1e-6 | choice; a plane would only follow rounding |
| `MIN_SURFACE_DISTANCE` | 1e-7 | avoids a division by 0; costs a pressure of 1e-7 voxel of metal |
| `MAX_SURFACE_DISTANCE` | 1.5 | the farthest surface that lies in the next cell |
| `DROP_END_FILL` | 1e-2 | choice |
| `SMALLEST_WAY` | 1e-30 | far below rounding; avoids an underflow |
| `ROUNDING_FILL`, `FULL_REGION_ROOM` | 1e-12, 1e-9 | well above the rounding of one step and of a run |
| `EXTRAPOLATED_LAYERS` | 3 | the advection reads two |
| `SETTLE_PASSES` | 8 | choice; the rest waits for the next step |
| `PRESSURE_TOLERANCE` | 1e-10 | fast solver only; see [below](#the-fast-solver) |

## Measured errors

From `packages/mrf-flow/tests/test_filling_reference.py` and the same cases by hand, with 10 m/s2 and 7000 kg/m3.
`n` is the number of voxels across the characteristic width. The limits of the tests were set from these
numbers. They say that the code does what this page says, not that it describes a casting.

| Case | Known answer | n = 4 | n = 8 | Limit of the test |
|---|---|---|---|---|
| all | volume error over volume | below 2e-11 | below 2e-11 | 1e-10 |
| level metal at rest | speed 0 | | below 1e-15 m/s | 1e-6 m/s |
| falling block | center falls by `g t**2 / 2` | 0.05 % | 0.002 % | 1 %, 0.1 % |
| swinging column | period from the length of the column | 0.7 % | 0.3 % | 0.85 %, 0.5 % |
| swinging column | no loss of amplitude | 4 % per period | 5 % per period | not tested |
| box filled evenly from below | flat surface that rises with the inlet speed | | below 1e-2 voxel | 0.05 voxel |
| thin drop, 0.4 of a cell | falls by `g t**2 / 2` until it lands | 4 % to 7 % too little | | 12 % |
| dam break | energy never grows | does not grow | does not grow | 3 % at n = 8 |

- **Swinging column.** The length of the column includes the bend. Its share follows from the flow without
  friction in the same shape, which the test calculates. The lost amplitude is a loss at the sharp corners. The
  study found that its size does not settle with the grid.
- **Dam break.** There is no closed answer. Of the energy at the start (kinetic and potential, above the
  floor), 10 % (n = 4) and 5 % (n = 8) is lost when the front has gone 6 widths, and 27 % and 14 % at the end, at
  the time `4 sqrt(width / g)`. TODO(source): the front measured in an
  experiment.
- **Flat rising surface.** When a layer of cells gets full, rounding decides which of its cells count as full
  first. That can make the surface uneven: by up to 2e-4 of a cell in the reference, and up to 6e-3
  in a comparison of the two solvers. It does not grow further, and it fades once the box is full.
- **Traces.** A trace of metal between narrow obstacles can still get faster than its fall allows. In one of 10
  boxes with random solid cells, metal of 1e-4 of a cell reached 4 m/s where a fall gives 0.6 m/s. This was not
  seen in shapes like castings. It shortens the steps and shows in the largest speed.
- **Overfilled cells.** The volume is exact, but a cell can hold a little too much for a short time. In a small
  box that a jet of 1.5 m/s filled, the largest fill was 1.014, and 1.017 in a cavity with shelves. The excess leaves in the time of a fall over one
  cell.
- **Evenly filled closed box.** With the same fill between 1/2 and 1 in all cells there is no surface to start
  from, and the metal stays as it is instead of sinking to the bottom.
- **Slanted walls** are stairs of voxels and brake the metal although they have no friction. The study measured
  this on the prototype; it was not measured again here.
- **Pressure peaks.** When metal hits a wall or closes a void, it stops within one step. The peak grows as the
  step gets shorter. It is not the pressure on a mold.

## The fast solver

`mrfoundry.flow.FillingSolver` follows the same steps in the same order, in C++
(`packages/mrf-native/src/filling_flow.cpp`). Three things differ.

**It works near the metal only.** Each step lists the cells within a few layers of the metal and the inlets.
All others hold neither metal nor a velocity.

**The pressure comes from an iteration.** The reference solves the equations of section 4 directly, which
takes too much time and memory on a large grid. The fast solver uses conjugate gradients, starting from the
last pressure. Each cycle is improved by a hierarchy of coarser grids: 2 x 2 x 2 cells become one, again
and again, and on each grid the error that is smooth there is removed. In a mold the number of
cycles hardly depends on the size of the grid. It does in a maze: a coarse cell joins what lies on both sides of
a wall thinner than itself. A winding channel two cells wide with walls of one cell took up to 241 cycles on
120 x 120 cells and 820 on 400 x 400. After 20,000 cycles the solver gives up with an error.

It stops when no cell gains or loses more than `PRESSURE_TOLERANCE` = 1e-10 of its volume in a step through
the error of the pressure. No metal is lost by this: what leaves one cell enters the next all the same.

**It uses several threads.** The lists are cut into blocks of a fixed size and sums are added block by block,
so the result has the same bits for every number of threads.

### Agreement with the reference

From `packages/mrf-flow/tests/test_filling_solver.py`; the cases with known answers run on both solvers, with
the same limits.

| Case | Largest difference of the fill of a cell |
|---|---|
| swinging column, collapsing column, metal over ledges | below 2e-9 |
| jet into a box that gets full | 3e-8 |
| random solid cells and fills, one box | below 1e-9 |
| random solid cells and fills, another box | 4e-10 up to 0.09 s, then growing to 0.2 |
| flat surface that rises | 6e-3 (see above) |
| limit of the tests | 1e-6 |

The last box shows what to expect after a splash: a difference of the size of rounding grows until single cells
have nothing in common. The volume still agrees within 1e-10.

In small boxes with random solid cells and random fills the solvers can part in the first few steps: in 10 of
219 such boxes some cell differed by 2e-6 to 2.6e-2. The iteration leaves about 1e-11 of metal in cells that are
exactly empty in the reference, and any metal counts as metal with a velocity. (Shown for 3 of the 10; the
others are likely the same.) A smaller tolerance makes
this rarer (4 of 219 at 1e-12, 2 of 219 at 1e-13). It is a sensitivity of the method, not an error of one
of the two.

How far the tolerance moves the result, against a tolerance of 1e-13 (largest difference in a cell over the
run, and cycles for one solution):

| Tolerance | Swinging column | Collapsing column | Jet | Cycles |
|---|---|---|---|---|
| 1e-12 | 3e-12 | 2e-12 | 4e-10 | 10 to 12 |
| **1e-10** | 4e-10 | 2e-10 | 3e-8 | 8 to 10 |
| 1e-8 | 3e-8 | 2e-8 | 1e-6 | 6 to 8 |
| 1e-6 | 4e-6 | 3e-6 | 7e-5 | 4 to 5 |
| 1e-4 | 0.2 | 0.05 | 0.2 | 2 to 3 |

### Time and memory

From `tools/bench_filling_solver.py` on a virtual machine with 4 cores. The shape is made up: a housing with
ribs, a runner and a sprue, 300 mm high, half full, with metal entering at 1 m/s.

| Cells of the grid | Open cells | Metal | Voxel | 1 thread | 4 threads | Cycles | Memory |
|---|---|---|---|---|---|---|---|
| 0.49 million | 0.10 million | 0.05 million | 4.3 mm | 38 ms per step | 25 ms per step | 9.9 | 50 MB |
| 2.0 million | 0.39 million | 0.20 million | 2.7 mm | 159 ms | 70 ms | 10.0 | 194 MB |
| 8.0 million | 1.66 million | 0.83 million | 1.7 mm | 648 ms | 265 ms | 9.3 | 761 MB |

The memory is that of the arrays of the solver.

Filling the smallest of these from empty took 15,830 steps and 10 minutes on 4 threads, for 11 s of pouring.
Other programs ran at the same time, so this is an upper limit. The largest speeds belonged to full
cells, so traces of metal did not shorten the steps.

Metal, not solid cells, costs time: a step takes about 0.3 microseconds for each cell with metal on 4 threads.
The step gets shorter with the voxel, so a whole filling costs about 2.5 times as many steps on 16 times as many
cells.
