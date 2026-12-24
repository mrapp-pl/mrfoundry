# How the solidification solver works

This page derives the method of the reference solver in `packages/mrf-solid`
(`mrfoundry.solid.simulate_solidification`): the balance of one cell, the limit of the time step,
the proof that no temperature leaves its range, and the known errors. It is for a reader with a
foundry or engineering background and for the next developer. The decision for this method is
ADR 0014.

Everything here is derived from the heat balance in our own words. All numbers on this page belong
to **fictitious materials**. Terms follow the [glossary](../GLOSSARY.md). Names of functions are
given with their module in `packages/mrf-solid/src/mrfoundry/solid/`.

## What is calculated

The solver takes a material domain: a voxel grid in which every cell is casting, riser, gating,
sand, chill, sleeve, or outside. It calculates how heat passes from the metal into the mold by
**conduction**, and from that the temperature and the solid fraction of every cell over time. The
metal is hot and liquid at time zero, and the mold is full (`InstantFill` in `conditions.py`).

The quantity that is stored and stepped is the **enthalpy** `H`, the heat per unit volume in J/m3.
The temperature follows from it. This is the enthalpy method (TODO(source): a textbook reference
for the name and the method).

**Not modeled** (`ASSUMPTIONS` in `solver.py`, `_add_model_warnings` in `run_setup.py`):

- **Flow.** The liquid does not move, neither while the mold fills nor afterwards. The heat lost
  during filling is ignored.
- **Radiation.** There is no radiation term. An open metal surface has only the condition that the
  user gives: a temperature, a heat transfer coefficient, or no heat flow.
- **A moving gap.** The gap between casting and mold counts only through a heat transfer
  coefficient that does not change during the run.
- **Density change.** Each material has one constant density, that of the solid. The metal does not
  shrink, and no liquid is fed.
- **Exothermic sleeves and covers.** A sleeve conducts heat but releases none.
- **Moisture.** The heat that evaporates water in the sand counts only if the tables of the sand
  include it.

## The enthalpy of a material

`build_enthalpy_table` in `enthalpy.py` builds the curve `H(T)` of each material.

**Mold material.** Only sensible heat, with the density `rho` and the specific heat `c_p`:

```text
H(T) = rho * (integral of c_p from T_0 to T)
```

`T_0` is the lowest temperature of the table. The zero of `H` is a convention, because only
differences count.

**Alloy with a freezing range.** Heating the alloy also melts it. With the latent heat `L` in J/kg
and the solid fraction by mass `f_s(T)`:

```text
H(T) = rho * (integral of c_p from T_0 to T) + rho * L * (1 - f_s(T))
```

`f_s` is 1 up to the solidus and 0 from the liquidus. It must not rise with temperature, and
`_mass_solid_fraction_table` refuses a table that does. A solid fraction by volume is converted to
mass first, because `L` is given per unit mass. The slope of the curve is the **effective heat
capacity**:

```text
dH/dT = rho * c_p + rho * L * (-df_s/dT)
```

The second part is never negative, so `dH/dT` is never below the sensible part `rho * c_p`. The step
limit below rests on this.

**Alloy that freezes at one temperature.** With `melting_temperature_k` all latent heat belongs to
one temperature `T_m`. The curve has a jump of height `rho * L` there, a **plateau**. A cell on the
plateau stays at `T_m` while its enthalpy goes from the liquid end to the solid end. Its solid
fraction is the share of the plateau that it has passed. So `T(H)` is unique everywhere, but `H(T)`
is not unique at `T_m`. This is why the solver stores `H` and not `T`.

**Alloy given by an enthalpy table.** `_enthalpy_model` takes `H = rho * h(T)` as it is. The slope
of the table then includes the latent heat, and there is no solid fraction to report.

The tables are linear between their points, so `H` is a quadratic function of `T` in each segment.
`EnthalpyTable.temperature_k` solves it for `T` in closed form. There is no iteration and no smeared
latent heat. Nothing is extrapolated: a temperature outside the tables is an error.

## The scheme

### Balance of one cell

Each cell `P` has one material, one enthalpy and one temperature, that of its center. Heat enters
it only through its six faces. For a face to a neighbor `N` the heat flow into `P` in W is
`K * (T_N - T_P)`, with the conductance `K` in W/K. For an outer face with the temperature `T_b`
behind it, it is `K_b * (T_b - T_P)`. Over a step `dt` the cell with the volume `V` stores exactly
what enters:

```text
H_P_new = H_P + dt / V * (sum of K * (T_N - T_P) + sum of K_b * (T_b - T_P))
```

`NumpyUpdateStep.advance` in `update_step.py` does this for all cells at once, and then reads
`T_P_new` from `H_P_new`. All temperatures and conductivities on the right are those at the start of
the step. The scheme is therefore **explicit**: no system of equations is solved, but the step has a
limit.

### Conductance between two cells

Heat goes from the center of `P` to the face, through the contact, and from the face to the center
of `N`. These are three resistances in series. In a steady state the same heat flow passes each of
them, and the temperature differences add up:

```text
q * d_P / k_P + q * R + q * d_N / k_N = T_N - T_P        (q: heat flow per area)
K = A / (d_P / k_P + R + d_N / k_N)
```

`A` is the area of the face, `d` half the cell width across it, `k` the conductivity of each cell at
its own temperature, and `R` the contact resistance in m2 K/W
(`ConductionProblem.inner_conductances_w_per_k` in `conduction.py`).

- **Same material:** `R = 0`. With equal conductivities `K = A * k / dx`, as expected.
- **Two mold materials:** `R = 0`. The contact is perfect. The poorer conductor sets most of the
  resistance, and an arithmetic mean of the two conductivities would miss this.
- **Metal and mold:** `R = 1 / h` with the heat transfer coefficient `h` of the interface
  (`set_up_run` in `run_setup.py`). The temperature jumps by `q * R` across the face. The two cells
  hold the temperatures on both sides, and the jump itself is not stored.
- **A cell outside the domain:** `R` is infinite and `K = 0`.

### Outer sides and symmetry planes

An outer face has only one half cell (`ConductionProblem.outer_conductances_w_per_k`):

```text
K_b = A / (d_P / k_P + R_b)
```

- **Prescribed temperature:** `R_b = 0`, and `T_b` is the temperature of the face.
- **Convection:** `R_b = 1 / h_b`, and `T_b` is the temperature of the environment.
- **Adiabatic:** no heat passes. This is the default for mold cells (`OuterConditions.of`).

An adiabatic side is also a **symmetry plane**. Behind such a plane lies a mirror cell with the same
temperature as `P`, so the heat flow between the two is zero in the whole model as well. Half a
casting with an adiabatic plane therefore gives the same result as the whole casting, as long as the
plane lies on cell faces. The same mirror explains the error of a mold box that is too small: the
heat that would leave comes back. The run warns when the outer mold cells warm too much
(`BOX_HEATING_TOLERANCE` in `solver.py`).

## The step limit

### The rule

`T_lo` and `T_hi` are the lowest and the highest of all initial and outer temperatures. For each cell
`step_limit` in `conduction.py` takes

- `C`, the smallest **sensible** heat capacity `rho * c_p` of its material from `T_lo` to `T_hi`
  (`EnthalpyTable.minimum_heat_capacity_j_per_m3_k`; for an alloy given by an enthalpy table, the
  smallest slope of the table), and
- `S`, the sum of its conductances, each with the largest conductivity of both materials in that
  range.

```text
dt_max = min over all cells of V * C / S
```

For cubic cells of one material with constant properties and `alpha = k / C`, an inner cell has
`S = 6 * k * dx`, so its limit is `dx**2 / (6 * alpha)`. Half the voxel spacing needs a quarter of
the step. A face with a prescribed temperature counts twice, because only half a cell lies before it.

### Proof of the maximum principle

**Claim.** With `dt <= dt_max` the new temperature of a cell lies between the lowest and the highest
of these old temperatures: its own, those of its neighbors, and those behind its outer faces. So no
temperature ever leaves `[T_lo, T_hi]`.

Assume that all temperatures lie in `[T_lo, T_hi]` at the start of a step. This is true at time zero.
Let `M` be the highest of the old temperatures named in the claim. Then `T_P <= M <= T_hi`.

1. **Heat that enters.** Each difference `T_N - T_P` and `T_b - T_P` is at most `M - T_P`, which is
   not negative. Each conductance falls when a resistance in it grows, so it is largest with the
   largest conductivities. The actual conductances at the start of the step therefore add up to at
   most `S`. The heat that enters per unit volume is at most `dt / V * S * (M - T_P)`.
2. **The step.** From `dt <= V * C / S` this is at most `C * (M - T_P)`.
3. **Heat the cell needs to get hotter than M.** Let `H_top(M)` be the highest enthalpy at which the
   cell has the temperature `M`. The slope of the curve is at least `C` between `T_P` and `M`, and a
   plateau only adds enthalpy without a change of temperature. So `H_top(M) - H_P >= C * (M - T_P)`.
   This is also true when the cell is on the plateau now. Then `H_P` is at most the liquid end of the
   plateau, and all of the way from there up to `M` still needs at least `C` per kelvin.
4. **Together.** `H_P_new <= H_P + C * (M - T_P) <= H_top(M)`. The temperature never falls when the
   enthalpy rises, so `T_P_new <= M`.

The same steps with the lowest temperature and the reversed signs give the lower bound. All new
temperatures lie in `[T_lo, T_hi]` again, so the assumption holds for the next step, and so for the
whole run. QED.

What the proof covers, and why each point matters:

- **Freezing range.** Step 3 uses the whole way from `H_P` to `H_top(M)`, not the slope at `T_P`. A
  limit from the effective heat capacity at `T_P` would be wrong. In the freezing range that capacity
  is large, but a long step can leave the range, and beyond it only the small sensible capacity is
  left. The solver uses the small one everywhere.
- **Temperature-dependent properties.** `C` and `S` are bounds over the whole range of the run, and
  the proof shows that the range is never left. So one limit, calculated before the first step, holds
  for all steps. The conductivity is taken at the start of the step; that only needs to be a value
  inside the bounds.
- **Contacts and outer sides.** They are terms of `S` like any other. A contact resistance makes its
  `K` smaller and the limit longer.
- **The tables.** `set_up_run` checks once that every table covers `[T_lo, T_hi]`. By the proof no
  later step can leave it. Rounding can, by a tiny amount, and `EnthalpyTable` accepts just that much
  (`enthalpy_rounding_j_per_m3`).

**Is the limit sharp?** For one material with constant properties it is. Take a cell at `T_hi` with
all its neighbors at `T_lo`, and a step of `factor * dt_max`. The cell ends at
`T_hi - factor * (T_hi - T_lo)`, which is below `T_lo` as soon as the factor is above 1. With
temperature-dependent properties or latent heat the limit is only on the safe side: the smallest `C`
and the largest `k` often belong to different temperatures. A longer step may then work, but nothing
guarantees it.

### The safety factor

The step is `safety_factor * dt_max`. The factor is at most 1, and `_time_step` in `solver.py`
refuses a given step above the limit. The default is `DEFAULT_SAFETY_FACTOR = 0.5` in
`conditions.py`. The bounds above already hold at 1. The factor is there against **swinging** inside
the bounds.

Take equal cells in a row whose temperatures alternate between hot and cold. At factor 1 every cell
takes the temperature of its neighbors, hot and cold change places, and the pattern never dies. In
general, let a small disturbance of the state pass through one step with the conductances held
constant. Write `g` for the share `dt * (sum of K) / (V * dH/dT)` of a cell. It is at most the safety
factor. In the matrix that carries the enthalpy disturbance over the step, the column of the cell has
`1 - g` on the diagonal, and its other entries are not negative and add up to at most `g`. By
Gershgorin's theorem (TODO(source)) every eigenvalue lies within `g` of `1 - g` for one of the cells.
The matrix is a symmetric one scaled by positive capacities, so the eigenvalues are real. They lie
from `1 - 2 * factor` to 1. Up to a factor of 0.5 none is negative, and no pattern can change its
sign from step to step.

**This second statement is weaker than the maximum principle.** It holds the conductances constant.
When the conductivity depends on temperature, a hotter cell also conducts better or worse. The heat
flow between `P` and `N` then answers to a change of `T_P` not with `K` but with

```text
K * (1 + w * (1 / k_P * dk_P/dT) * (T_P - T_N))        w = K * d_P / (A * k_P), from 0 to 1
```

where `w` is the share of the half cell `P` in the resistance. The added term is small when the
conductivity changes little over the temperature difference of two neighboring cells. When it is
steep, a cell can swing at the default factor too. An example with fictitious values: one sand cell of
10 mm between metal held at 1000 K (contact with `h` = 200 W/(m2 K)) and a face held at 300 K. The
conductivity of the sand rises from 1 to 10 W/(m K) between 400 and 420 K. At the factor 0.5 the cell
swings between 404.5 and 410.2 K without end. At 0.25 it settles at 407.6 K. The maximum principle
holds in both runs. Nothing in the result warns of the swing. With such a table, look at the
thermocouple curves and repeat the run with a smaller factor. A finer grid makes the difference between
neighbors smaller, and with it the added term.

## Heat balance

The step calculates the heat flow through each face **once**, adds it to one cell and subtracts it
from the other (`NumpyUpdateStep.advance`). In the sum over all cells the inner faces cancel, for any
conductances, any step and any grid:

```text
V * (sum of H_new - sum of H) = dt * (sum over outer faces of K_b * (T_b - T_P))
```

The latent heat is part of `H`, so it can neither be lost nor counted twice, even when a cell passes
its whole freezing range in one step.

Each output holds both sides of this equation, summed since time zero (`OutputState` in `result.py`):

- `stored_heat_change_j`, from the enthalpies of the cells, and
- `outer_heat_j`, from the heat through the outer faces. It is negative when the domain loses heat.

They agree up to rounding. With adiabatic sides only, both are zero up to rounding: the metal has
given to the mold exactly what the mold holds.

**What the balance shows:** the code adds and subtracts the heat correctly. It is a sharp test for a
faster implementation of the step. **What it does not show:** that the result is accurate. A coarse
grid, a wrong material table, a swinging cell and the area error below all keep the balance closed.

## Known errors

### Grid error

The grid replaces the smooth temperature by one value per cell, and the scheme takes the temperature
as linear between a center and a face. For smooth conduction the error falls with the square of the
voxel spacing (`test_transient_conduction_converges_to_the_series_at_second_order`). A step at a fixed
safety factor also falls about with that square, so the time error, which
is proportional to the step, keeps pace.

One part has no grid error at all. Assume freezing at one temperature, a held outer temperature, and
a latent heat so large that sensible heat does not count. In a flat wall of `n` cells the heat of cell
number `i` then passes `i - 1/2` cells and the contact. The time to freeze all cells is

```text
sum over i of rho * L * dx * ((i - 1/2) * dx / k + R) / dT = rho * L * (X**2 / (2 * k) + X * R) / dT
```

with `X = n * dx`. The sum of the odd numbers makes this the same for every `n`, and it is what a sharp
freezing front gives. So the grid error of a flat wall comes from **sensible heat**: the warming of
the mold and the cooling of the metal. Its sign is not fixed. In sand at four voxels per wall the
solidification time is several percent **too long**; issue
[#2409](https://github.com/mrapp-pl/mrfoundry/issues/2409) has the cases. With a wall held at a
temperature and no sand, it can also be too short.

The solidification time of a cell is the time at which the **whole** cell is solid. On a flat front it
belongs to the far side of the cell, not to its center. An alloy that freezes at one temperature also
shows small steps in its curves, because the front goes from cell to cell. The times of single cells near
the surface can be much less accurate than the last solidification time, above all with a narrow freezing
range; issue [#2408](https://github.com/mrapp-pl/mrfoundry/issues/2408) has a case.

### First cells at a contact

At time zero metal and sand meet with their full temperature difference. Both surfaces are still at
their initial temperatures, so the true heat flow per area is `h * (T_metal - T_sand)`. The scheme puts
the two half cells in series with the contact from the first step on:

```text
q_scheme / q_true = 1 / (1 + h * (d_metal / k_metal + d_sand / k_sand))        at time zero
```

So the first heat flow is **too small**. The sand counts most, since its conductivity is low. The error
is large for a large `h` and large cells. It is temporary: once the temperature profile is wide against
a cell, the linear profile in the half cell is a good one, and the missing share of the heat shrinks.
Do not read the temperatures of the first cells
at a contact during the first steps as measured surface temperatures.

### Staircase area of curved walls

Voxel faces lie only along the axes. A flat piece of wall with the unit normal `n` and the area `A` is
covered by faces with the area `A * |n_x|`, `A * |n_y|` and `A * |n_z|`. Together they have

```text
A_voxel / A = |n_x| + |n_y| + |n_z|        from 1 (along the grid) to sqrt(3)
```

times the area. **The voxel spacing does not appear in it.** For a round bar along the grid the mean is
`4 / pi`, for a sphere 3/2.

Each of these faces gets the full `h` of the interface. When the cells are small, the temperature on
each side hardly changes from one stair to the next. The wall then passes
`h * A_voxel` watts per kelvin instead of `h * A`, as if `h` were larger by the ratio. So the run
converges to the solution of **another problem**, one with a contact that is too good, and the
solidification time of a curved or oblique wall becomes too short. The conduction in the sand and in the
metal behind the contact does not get this factor, and with a perfect contact the area error vanishes. The
effect is therefore small where the contact is a small part of
the whole resistance, that is for a large `h` and thick walls.

On a coarse grid this error and the grid error in sand have opposite signs and can hide each other. Good
agreement at one voxel spacing proves nothing here. The generated domain reports the ratio
(`MetalInterface.area_ratio` in `mrfoundry.mesh`) and warns about it (`_ratio_warning` in
`material_domain.py`). The solver does not correct it.
Whether it should is open, with measurements, in issue
[#2408](https://github.com/mrapp-pl/mrfoundry/issues/2408).

## Times inside a step

During one explicit step all heat flows are constant. The enthalpy of a cell is therefore a **linear**
function of time inside the step, and the state at any time inside it is exactly the state of a shorter
step. Such a state keeps the heat balance and the maximum principle. The temperature is not linear in
time there, because the curve `T(H)` is not a straight line.

The run uses this twice (`solver.py`), and neither use changes its steps:

- **Output times** (`_Run._advance`). The enthalpy is interpolated, and the temperature and the solid
  fraction are read from it.
- **Crossing times** (`_Crossing.record`). A cell is fully liquid down to the enthalpy `H_l` and fully
  solid from `H_s` downwards. When `H` falls to such a threshold `H_x` in the step from `t`:

```text
t_x = t + dt * (H_old - H_x) / (H_old - H_new)
```

`H_x = H_l` gives the liquidus time and `H_x = H_s` the solidification time. Both work for a freezing
range and for a plateau, where the temperature alone could not tell when freezing starts and ends. A cell
crosses a threshold at most once in a step, since `H` is linear, and it can cross both in one step.

The interpolation adds no error of its own to the scheme. The error of the time step stays in the
result. A cell that melts again loses its time and gets a new one when it freezes again, so the times
belong to the last freezing. `remelted_cells` counts the cells that were fully solid in between.

## What was checked

The derivations were compared with the code by scripts that are not in the repository, with fictitious
materials:

- **Sharp limit.** One hot cell among cold ones, in one and three dimensions, with unequal spacing and
  with a contact: no excess at the factors 0.5, 0.9, 0.99 and 1. At 1.01 and 1.1 the cell passes the
  others by 1 % and 10 % of the temperature difference, as derived.
- **Maximum principle.** 4000 random problems with random tables, freezing ranges, plateaus, contacts and
  outer sides, one step from a random state: up to the factor 1 no cell left the range of itself and its
  surroundings. At 1.5 the first cells did.
- **Heat balance** of the same steps: closed to about 1e-15 of the stored heat.
- **Eigenvalues** of 400 random problems: real, never below `1 - 2 * factor`.
- **Symmetry plane:** half a bar gave the same numbers as the whole bar.
- **States inside a step:** the interpolated enthalpy equals that of a shorter step up to rounding.
- **First cells at a contact:** two bodies with constant properties and `h` = 200 W/(m2 K), against a grid
  eight times as fine. With 10 mm cells the heat that had passed was 27 % too small after 1 s, 11 % after
  5 s and 0.3 % after 100 s.
- **Latent heat only:** 1, 2 and 4 cells gave the closed formula above within 0.02 %.

The tests of the package hold smaller versions of several of these
(`packages/mrf-solid/tests/test_solidification_solver.py`), for example
`test_no_temperature_leaves_the_range_at_the_step_limit` and
`test_a_step_above_the_limit_leaves_the_range`. A comparison with an analytic solution of freezing is
still open: it needs a page of a handbook (TODO(source)).
