# How the solidification solver works

This page derives the method of the reference solver in `packages/mrf-solid`
(`mrfoundry.solid.simulate_solidification`): the balance of one cell, the limit of the time step,
the proof that no temperature leaves its range, and the known errors. It is for a reader with a
foundry or engineering background and for the next developer. The decision for this method is
ADR 0014.

Everything here is derived from the heat balance in our own words. All numbers on this page belong
to **fictitious materials**. Terms follow the [glossary](../GLOSSARY.md). Names of functions are
given with their module in `packages/mrf-solid/src/mrfoundry/solid/`.

> **What this means for your run**
>
> - **Voxels.** Four voxels across a wall are coarse. In sand the last solidification time was 3 to
>   11 % too long on plates and 29 to 66 % too long on a cube at four voxels, and 1 to 3 % and 9 to
>   22 % too long at eight. The more compact the body, the finer the grid it needs. These values
>   need a wall that is a whole number of voxels thick; any other wall is up to a layer too thick
>   or too thin on the grid. The solver corrects the metal for that
>   ([below](#metal-in-the-voxels-at-the-surface)). Without this correction (`metal_contents = false`)
>   the time was between 29 % too short and 62 % too long in plates of 3.5, 3.9, 4.1 and 4.5 voxels.
> - **Curved and oblique walls.** Their contact with the mold is too good on any grid, which makes
>   the time too short: in the cases measured by up to 24 % on a sphere, 12 % on a cylinder and
>   6 % on a cube turned by 45 degrees. Where the heated layer of the sand was at least 4 voxels
>   thick, so that the warning about it did not come, it was still up to 14 %. Finer voxels do not
>   help. The two errors can hide each other.
> - **More numbers.** The [accuracy study](../measurements/solid-convergence.md) has a table for 2
>   to 48 voxels across a wall.
> - **Check.** A second run with another voxel size shows the size of the grid error. It does not
>   show the error of curved walls.
> - **Half models.** Give the cut side as a `SymmetryPlane`. The cut must lie on cell faces.
> - **Time step.** The default safety factor is fine for almost every run. Lower it when a
>   conductivity changes several times over within a few tens of kelvin and a temperature curve goes
>   up and down from step to step.

## Symbols

| Symbol | Meaning | Unit |
|---|---|---|
| `T` | temperature | K |
| `H` | enthalpy, heat per unit volume | J/m3 |
| `rho` | density | kg/m3 |
| `c_p` | specific heat | J/(kg K) |
| `C` | smallest sensible heat capacity `rho * c_p` in the range of the run | J/(m3 K) |
| `L` | latent heat | J/kg |
| `f_s` | solid fraction by mass | 1 |
| `k` | thermal conductivity | W/(m K) |
| `h` | heat transfer coefficient | W/(m2 K) |
| `R` | contact resistance, `1 / h` | m2 K/W |
| `q` | heat flow per area | W/m2 |
| `K` | conductance of a face | W/K |
| `S` | largest sum of the conductances of a cell | W/K |
| `A`, `V` | area of a face, volume of a cell | m2, m3 |
| `dx`, `d` | cell width, half of it | m |
| `dt` | time step | s |

The index `P` is the cell itself, `N` a neighbor and `b` an outer face.

## What is calculated

The solver takes a material domain: a voxel grid in which every cell is casting, riser, gating,
sand, chill, sleeve, or outside. It calculates how heat passes from the metal into the mold by
**conduction**, and from that the temperature and the solid fraction of every cell over time. The
metal is hot and liquid at time zero, and the mold is full (`InstantFill` in `conditions.py`).

The quantity that is stored and stepped is the **enthalpy** `H`, the heat per unit volume in J/m3.
The temperature follows from it. This is the enthalpy method (TODO(source): a textbook reference for
the name and the method).

**Not modeled** (`ASSUMPTIONS` in `solver.py`, `_add_model_warnings` in `run_setup.py`):

- **Flow.** The liquid does not move, neither while the mold fills nor afterwards. The heat lost
  during filling is ignored.
- **Radiation.** There is no radiation term. An open metal surface has only the condition that the
  user gives: a temperature, a heat transfer coefficient, or no heat flow.
- **A moving gap.** The gap between casting and mold counts only through a heat transfer coefficient
  that does not change during the run.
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

Each cell `P` has one material, one enthalpy and one temperature, that of its center. Heat enters it
only through its six faces. For a face to a neighbor `N` the heat flow into `P` in W is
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

```text
      cell P (metal)      contact      cell N (sand)
    +---------------+               +---------------+
    |      T_P      |               |      T_N      |
    |       o-------|---[  R  ]-----|-------o       |
    |               |               |               |
    +---------------+               +---------------+
            |<-d_P->|               |<-d_N->|
             d_P/k_P        R        d_N/k_N
```

(The gap is drawn only to show `R`; the two cells touch.)

`A` is the area of the face, `d` half the cell width across it, `k` the conductivity of each cell at
its own temperature, and `R` the contact resistance in m2 K/W
(`ConductionProblem.inner_conductances_w_per_k` in `conduction.py`).

- **Same material:** `R = 0`. With equal conductivities `K = A * k / dx`, as expected.
- **Two mold materials:** `R = 0`. The contact is perfect. The poorer conductor sets most of the
  resistance, and an arithmetic mean of the two conductivities would miss this.
- **Metal and mold:** `R = 1 / (f * h)` with the heat transfer coefficient `h` of the interface
  (`set_up_run` in `run_setup.py`). The factor `f` is 1 on a wall along the grid and smaller on a
  curved or oblique one ([below](#staircase-area-of-curved-walls)). The temperature jumps by `q * R` across the face. The two cells
  hold the temperatures at their centers. The temperatures of the two surfaces are not stored.
- **A cell outside the domain:** `R` is infinite and `K = 0`.

### Outer sides and symmetry planes

An outer face has only one half cell (`ConductionProblem.outer_conductances_w_per_k`):

```text
K_b = A / (d_P / k_P + R_b)
```

- **Prescribed temperature:** `R_b = 0`, and `T_b` is the temperature of the face.
- **Convection:** `R_b = 1 / h_b`, and `T_b` is the temperature of the environment.
- **Adiabatic:** no heat passes. This is the default for mold cells (`OuterConditions.of`).
- **Symmetry plane** (`SymmetryPlane` in `conditions.py`): no heat passes, because the model goes on
  as its mirror image behind the plane.

Behind a symmetry plane lies a mirror cell with the same temperature as `P`, so the heat flow
between the two is zero in the whole model as well. Half a casting therefore gives the same result
as the whole casting, as long as the plane lies on cell faces and both runs take **the same time
step**. The default step can differ, because the cell that sets the limit may be missing in the
half. The run cannot check that the casting is symmetric.

Plain `Adiabatic` on such a side gives the same temperatures, but the run then takes the side for an
end of the mold box: it warns falsely that metal is open and, when the sand there gets hot, that the
box is too small, and metal on the plane needs an explicit condition.

The same mirror explains the error of a mold box that is too small: the heat that would leave comes
back. The run warns when the outer mold cells warm too much (`BOX_HEATING_TOLERANCE` in
`solver.py`). Cells at a symmetry plane do not count there.

When the change stays within the temperatures given for the sides, those sides can be the cause, and
the warning says so. It then also gives the largest warming and cooling, if above the limit, of the
outer cells without a side whose given temperature is more than the limit from that of the mold.
These are values from the run and not a proof that the metal did it: a warm side also heats the mold
next to it, in a box of any size. Whether the box is large enough shows in the solidification times
of a larger one.
An estimate of how far a side can reach is not used: in a mold of layers with different materials
the real effect can be larger than in a uniform mold.

A side that is held at a temperature or cooled by convection acts the other way: it draws off heat
that the sand would have kept, and the metal freezes too soon. The outer cells then stay near the
temperature of the side, however close the metal is, so the run looks at the heat through the side as
well. It takes the face with the most heat per area until all metal is solid, and divides by what the
metal gives off until it is solid per area of its faces toward the mold. The run warns above
`SIDE_HEAT_TOLERANCE`, unless the temperature has already given the same warning. A side at a
temperature other than that of the mold passes heat in a box of any size, also through the sides beside it. The
warning then says that the conditions can be the cause.

The limit was measured with sand-like molds. A side can still be too near without a warning when the
mold takes up very little heat, or when a far heavier body that is cooled strongly from outside
shares the mold with a thin wall. The docstring of `SIDE_HEAT_TOLERANCE` gives the numbers. In such a
case compare with a larger box.

## The step limit

### The rule

`T_lo` and `T_hi` are the lowest and the highest of all initial and outer temperatures. For each
cell `step_limit` in `conduction.py` takes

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
the step. A face with a prescribed temperature counts twice, because only half a cell lies before
it.

### Proof of the maximum principle

**Claim.** With `dt <= dt_max` the new temperature of a cell lies between the lowest and the highest
of these old temperatures: its own, those of its neighbors, and those behind its outer faces. So no
temperature ever leaves `[T_lo, T_hi]`.

Assume that all temperatures lie in `[T_lo, T_hi]` at the start of a step. This is true at time
zero. Let `M` be the highest of the old temperatures named in the claim. Then `T_P <= M <= T_hi`.

1. **Heat that enters.** Each difference `T_N - T_P` and `T_b - T_P` is at most `M - T_P`, which is
   not negative. Each conductance falls when a resistance in it grows, so it is largest with the
   largest conductivities. The actual conductances at the start of the step therefore add up to at
   most `S`. The heat that enters per unit volume is at most `dt / V * S * (M - T_P)`.
2. **The step.** From `dt <= V * C / S` this is at most `C * (M - T_P)`.
3. **Heat the cell needs to get hotter than M.** Let `H_top(M)` be the highest enthalpy at which the
   cell has the temperature `M`. The slope of the curve is at least `C` between `T_P` and `M`, and a
   plateau only adds enthalpy without a change of temperature. So `H_top(M) - H_P >= C * (M - T_P)`.
   This is also true when the cell is on the plateau now. Then `H_P` is at most the liquid end of
   the plateau, and all of the way from there up to `M` still needs at least `C` per kelvin.
4. **Together.** `H_P_new <= H_P + C * (M - T_P) <= H_top(M)`. The temperature never falls when the
   enthalpy rises, so `T_P_new <= M`.

The same steps with the lowest temperature and the reversed signs give the lower bound. All new
temperatures lie in `[T_lo, T_hi]` again, so the assumption holds for the next step, and so for the
whole run. QED.

What the proof covers, and why each point matters:

- **Freezing range.** Step 3 uses the whole way from `H_P` to `H_top(M)`, not the slope at `T_P`. A
  limit from the effective heat capacity at `T_P` would be wrong. In the freezing range that
  capacity is large, but a long step can leave the range, and beyond it only the small sensible
  capacity is left. The solver uses the small one everywhere.
- **Temperature-dependent properties.** `C` and `S` are bounds over the whole range of the run, and
  the proof shows that the range is never left. So one limit, calculated before the first step,
  holds for all steps. The conductivity is taken at the start of the step; that only needs to be a
  value inside the bounds.
- **Contacts and outer sides.** They are terms of `S` like any other. A contact resistance makes its
  `K` smaller and the limit longer.
- **The tables.** `set_up_run` checks once that every table covers `[T_lo, T_hi]`. By the proof no
  later step can leave it. Rounding can, by a tiny amount, and `EnthalpyTable` accepts just that
  much (`enthalpy_rounding_j_per_m3`).

**Is the limit sharp?** For one material with constant properties it is. Take a cell at `T_hi` with
all its neighbors at `T_lo`, and a step of `factor * dt_max`. The cell ends at
`T_hi - factor * (T_hi - T_lo)`, which is below `T_lo` as soon as the factor is above 1. With
temperature-dependent properties or latent heat the limit is only on the safe side: the smallest `C`
and the largest `k` often belong to different temperatures. A longer step may then work, but nothing
guarantees it.

### The safety factor

The step is `safety_factor * dt_max`, with a factor of at most 1. The default is
`DEFAULT_SAFETY_FACTOR = 0.5` in `conditions.py`. The caller can give `time_step_s` instead;
`_time_step` in `solver.py` refuses one above the limit. All steps have the same length, only the
last one may be shorter, so that the run ends at the end time (in the mold away from the metal,
[several can be taken as one](#longer-steps-in-the-mold)). The bounds above already hold at the
full limit. The smaller factor is there against **swinging** inside the bounds.

Take an endless row of equal cells whose temperatures alternate between hot and cold. At factor 1
every cell takes the temperature of its neighbors, hot and cold change places, and the pattern never
dies. In general, let a small disturbance of the state pass through one step with the conductances
held constant. Write `g` for the share `dt * (sum of K) / (V * dH/dT)` of a cell. It is at most the
safety factor, and zero for a cell on the plateau, whose temperature does not answer to its
enthalpy. In the matrix that carries the enthalpy disturbance over the step, the column of the cell
has `1 - g` on the diagonal, and its other entries are not negative and add up to at most `g`. By
Gershgorin's theorem (TODO(source)) every eigenvalue lies within `g` of `1 - g` for one of the
cells. The matrix is a symmetric one scaled by factors that are not negative, so the eigenvalues are
real. They lie from `1 - 2 * factor` to 1. Up to a factor of 0.5 none is negative, and no pattern
can change its sign from step to step.

**This second statement is weaker than the maximum principle.** It holds the conductances constant.
When the conductivity depends on temperature, a hotter cell also conducts better or worse. The heat
flow between `P` and `N` then answers to a change of `T_P` not with `K` but with

```text
K * (1 + w * (1 / k_P * dk_P/dT) * (T_P - T_N))        w = K * d_P / (A * k_P), from 0 to 1
```

where `w` is the share of the half cell `P` in the resistance. The added term is small when the
conductivity changes little over the temperature difference of two neighboring cells. When it is
steep, a cell can swing at the default factor too. Two examples with fictitious values, each with
one sand cell of 10 mm between a hot side at 1000 K and a cold side at 300 K:

| Conductivity of the sand, W/(m K) | Contact, `h` = 200 W/(m2 K) | Factor 0.5 | Factor 0.25 |
|---|---|---|---|
| 1 up to 400 K, 10 from 420 K | on the hot side | swings between 404.5 and 410.2 K without end | settles at 407.6 K |
| 10 up to 880 K, 1 from 900 K | on the cold side | swings between 889.4 and 895.6 K without end | settles at 892.2 K |

So the conductivity only has to **change** steeply, up or down. The maximum principle holds in all
these runs. They are built to show the effect. In a review of this page, 70 plates and blocks in
sand showed no lasting swing, and with steep sand the solidification times changed by about 0.2 % at
most. The run therefore has no warning for it. If a curve does go up and down from step to step,
repeat the run with a smaller factor. A finer grid makes the difference between neighbors smaller,
and with it the added term.

## Longer steps in the mold

The step limit belongs to the cell that conducts best for its heat capacity, which is metal or a
chill. Sand allows a step about ten times as long, and most cells are sand. Since version 6 the run
therefore takes its short steps only in a **box** of cells around all metal (with one more layer,
and with every cell whose own limit is too short), and one **long step** for all cells around the box
in place of several short ones.

During a long step the box sees the cells just outside it at their temperatures from its start, and
the heat through the sides of the box is added up. Then the cells around take one step with that
heat. So no heat is lost at the sides, and the heat balance closes as before.

**The bounds of the temperatures still hold.** In every short step a cell of the box is within the
proof above, with neighbors that lie in the range. A cell `P` around the box receives in the long
step `dt` at most `dt * (sum of its largest K) * (T_hi - T_P)`, because its neighbors stay at most at
`T_hi` the whole time. From there the proof is the same, as long as `dt` is within the limit of `P`.
The run uses the same safety factor for both kinds of steps.

**The price is a small error in time:** the sand next to the box answers up to one long step late, so
the metal freezes slightly too early. It matters most early in the run, so a long step is also never
longer than 1 % of the time since pouring. The [measured](../measurements/long-mold-steps.md)
difference is below 0.06 % in 14 cases of blocks and thin plates, and up to 0.34 % for thin plates in
sand that warms through. That is less than the grid error below. No bound is proved for every
casting.

- Where long steps would save less than 10 % of the work, for example with little sand around the
  metal, the run takes equal steps as before. `RunSettings(long_mold_steps=False)` always does.
- An output time does not change the steps. It gets the state of a long step that ends there.
- The curve of a thermocouple in the sand around the box is a straight line within a long step.
- The provenance of the result (`time_step.long_mold_steps`) names the box, the number of short steps
  in a long one, and how many long steps the run took.

## Heat balance

The step calculates the heat flow through each face **once**, adds it to one cell and subtracts it
from the other (`NumpyUpdateStep.advance`). In the sum over all cells the inner faces cancel, for
any conductances, any step and any grid:

```text
V * (sum of H_new - sum of H) = dt * (sum over outer faces of K_b * (T_b - T_P))
```

The latent heat is part of `H`, so it can neither be lost nor counted twice, even when a cell passes
its whole freezing range in one step.

Each output holds both sides of this equation, summed since time zero (`OutputState` in
`result.py`):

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
voxel spacing (`test_transient_conduction_converges_to_the_series_at_second_order`). A step at a
fixed safety factor also falls about with that square, so the time error, which is proportional to
the step, keeps pace.

**In sand the last solidification time is too long**, as long as the walls lie along the grid and
are a whole number of voxels thick. The size depends strongly on the shape. The
[accuracy study](../measurements/solid-convergence.md) of issue
[#2185](https://github.com/mrapp-pl/mrfoundry/issues/2185) found, with fictitious materials and
contacts from `h` = 300 W/(m2 K) to perfect:

| Voxels across | Plate | Cube of 40 mm |
|---:|---:|---:|
| 4 | +3 to +11 % | +29 to +66 % |
| 8 | +1 to +3 % | +9 to +22 % |

A wall that does not fit the grid becomes up to one layer thicker or thinner, depending on where it
lies. A plate of 4.5 voxels had 4 or 5 layers, and its time was 12 to 14 % too short or 23 to 34 %
too long. The error is largest just beside a whole number of voxels: a plate of 4.1 voxels with 5
layers froze 44 to 62 % too slowly, and a wall still closer to 4 voxels can do so by a little more.

In practice the error falls more slowly than the square. The observed order was 1.7 to 1.9 for the
plate and 1.5 to 1.75 for the cube: halving the voxel divides the error by 2 to that power. The
cause is the sand, not the metal: at first its heated layer is thinner than a voxel, so the first
sand cells take up heat too slowly (issue
[#2409](https://github.com/mrapp-pl/mrfoundry/issues/2409)). After a run whose metal is all solid,
the solver warns when that layer is thinner than 4 voxels at the last solidification time
(`grid_check.py`). Next to a chill the metal can be the cause as well, so there the layer of metal
that the heat crosses is checked too.

The time between liquidus and solidus of a cell has a larger error, because it depends on the
freezing zone. Where that zone is thinner than a voxel, a cell freezes as a block. The solver takes
the width of the zone during the run and warns where it is below 4 voxels (`local_time_check.py`,
[measurements](../measurements/local-solidification-time.md)).

One part has no grid error at all. Assume freezing at one temperature, a held outer temperature, and
a latent heat so large that sensible heat does not count. Let `dT = T_m - T_b` be the difference
between the melting temperature and the outer temperature. In a flat wall of `n` cells the heat of
cell number `i` then passes `i - 1/2` cells and the contact. The time to freeze all cells is

```text
sum over i of rho * L * dx * ((i - 1/2) * dx / k + R) / dT = rho * L * (X**2 / (2 * k) + X * R) / dT
```

with `X = n * dx`. The sum of the odd numbers makes this the same for every `n`, and it is what a
sharp freezing front gives. So the grid error of a flat wall comes from **sensible heat**, above all
from the warming of the mold. Without sand the sign can change: with a wall held at a temperature
the time can also be too short.

The solidification time of a cell is the time at which the **whole** cell is solid. On a flat front
it belongs to the far side of the cell, not to its center. An alloy that freezes at one temperature
also shows small steps in its curves, because the front goes from cell to cell. The times of single
cells near the surface can be much less accurate than the last solidification time, above all with a
narrow freezing range; issue [#2408](https://github.com/mrapp-pl/mrfoundry/issues/2408) has a case.

### First cells at a contact

At time zero metal and sand meet with their full temperature difference. Both surfaces are still at
their initial temperatures, so the true heat flow per area is `h * (T_metal - T_sand)`. The scheme
puts the two half cells in series with the contact from the first step on:

```text
q_scheme / q_true = 1 / (1 + h * (d_metal / k_metal + d_sand / k_sand))        at time zero
```

So the first heat flow is **too small**. The sand counts most, since its conductivity is low. The
error is large for a large `h` and large cells. It is temporary: once the temperature profile is
wide against a cell, the linear profile in the half cell is a good one, and the missing share of the
heat shrinks. How fast it shrinks depends strongly on the properties. The heat that had passed after
a time, against a grid eight times as fine, for two flat bodies of 50 mm with constant fictitious
properties, cells of 10 mm and `h` = 200 W/(m2 K):

| Metal `k`, `C` | Sand `k`, `C` | After 1 s | After 5 s | After 100 s |
|---|---|---:|---:|---:|
| 30, 1e5 | 1, 1e5 | -27 % | -11 % | -0.2 % |
| 30, 4.2e6 | 1, 1.6e6 | -42 % | -35 % | -9.4 % |

`k` is in W/(m K) and `C` in J/(m3 K). The second row has heat capacities of the size of metal and
sand, so heat spreads into the sand much more slowly. Do not read the temperatures of the first
cells at a contact as surface temperatures.

### Staircase area of curved walls

Voxel faces lie only along the axes. A flat piece of wall with the unit normal `n` and the area `A`
is covered by faces with the area `A * |n_x|`, `A * |n_y|` and `A * |n_z|`. Together they have

```text
A_voxel / A = |n_x| + |n_y| + |n_z|        from 1 (along the grid) to sqrt(3)
```

times the area. **The voxel spacing does not appear in it.** For a round bar along the grid the mean
is `4 / pi`, for a sphere 3/2.

Were each of these faces to get the full `h` of the interface, the wall would pass too much heat.
When the cells are small, the temperature on each side hardly changes from one stair to the next. The
wall then passes `h * A_voxel` watts per kelvin instead of `h * A`, as if `h` were larger by the
ratio. The run converges to the solution of **another problem**, one with a contact that is too
good, and the solidification time of a curved or oblique wall becomes too short. This is how solver
versions 1 to 4 worked. The conduction in the sand and in the metal behind the contact
does not get this factor, and with a perfect contact the area error vanishes. The effect is
therefore small where the contact is a small part of the whole resistance, that is for a large `h`
and thick walls.

Since version 5 each face between metal and mold has a factor `f` for its `h`. It comes from the
surface mesh around the face (`contact_area_factors` in `mrfoundry.mesh.contact_area`):

```text
f = sum(w * A) / sum(w * A * (|n_x| + |n_y| + |n_z|))
```

The sums go over the pieces of the metal surface up to about 2 voxels away, with the normal `n` and
the area `A` of each piece and a weight `w` that falls with the distance. What follows from this:

- `f` lies between `1 / sqrt(3)` and 1.
- On a flat wall `f` is exactly the inverse of the ratio above, away from its edges.
- On walls along the grid `f` is exactly 1, unless a curved or oblique surface lies within about 2
  voxels, for example the foot of a round riser or a round core behind a thin web. A casting whose
  walls all lie along the grid gets the same bits as from version 4.
- Next to such a surface the factors of a flat wall fall below 1 and those of the other surface rise.
  The sum over both keeps the right area; only its distribution is less exact.
- A surface counts only where the domain goes on behind it: not at an open top, and not at a plane
  where the model is cut. At such a plane the surface is mirrored for the sums.
- Sand, chills, sleeves and cores are handled alike, because `f` depends on the metal surface only.
- The half cells of metal and mold do not get the factor. The staircase makes no lasting error there:
  with a perfect contact the times converge to the right ones.

`GeneratedMaterialDomain.contact_area` holds the factors. A run on a plain `MaterialDomain`, or on a
metal body whose triangles are not consistently oriented, has none, and then the error above is
there. The domain warns (`contact_area_ratio`) when the faces of a region with their factors still
differ from its surface by more than 10 %, which happens when the grid closes a gap or shows a
region too coarsely.

On a coarse grid the area error and the grid error in sand have opposite signs. Without the factors
they hid each other in part, so on such a grid the times of version 5 can be farther from the right
ones than those of version 4. They are too long, as on walls along the grid. The errors before and
after are [measured](../measurements/contact-area.md).

## Metal in the voxels at the surface

A voxel is metal as a whole or not at all, so a wall that does not fit the grid is up to one layer of
voxels too thick or too thin, and freezes too late or too early. Since version 7 a run of the workflow
gives each metal cell at the surface a **content** `c`: the metal that the model has there, in cell
volumes. The cell takes the metal in it and a share of that in the cells next to it that are not metal,
so all contents together are the metal of the model (`mrfoundry.mesh.metal_contents`).

```text
c_i * V * (H_i(new) - H_i(old)) = dt * (sum of the heat flows into cell i)
```

What follows from this:

- Only the heat of the cell changes. The grid, the heat paths between the centers and the contact stay
  those of whole voxels. The heat balance is closed with the contents.
- The largest step of a cell falls with its content. A cell with too little metal therefore takes some
  from the cells behind it (`MIN_STEP_SHARE`), which moves metal by one cell and loses none. Runs take
  about a quarter to a half more steps in the box around the metal, and two to three times as many when
  a corner of a riser fills only a small part of a voxel, also on fine grids.
- **A wall that fits the grid keeps every bit** of the result of version 6.
- Every volume of metal in the results counts the contents; every number of cells counts voxels.
- Where the surfaces of overlapping bodies pass through one voxel, their common volume is not known. The
  voxel counts as a whole, and the run warns when that can be more than 1 % of the metal
  (`metal_undecided_volume_m3`).
- Chills, sleeves and cores keep whole voxels.

`SolidificationInputs.metal_contents = False` switches it off; every metal voxel then counts as full,
as in version 6. A run of the solver on a domain that `generate_material_domain` made without
`with_metal_contents=True` has none either. The errors before and after are
[measured](../measurements/metal-contents.md).

## Times inside a step

During one explicit step all heat flows are constant. The enthalpy of a cell is therefore a
**linear** function of time inside the step, and the state at any time inside it is exactly the
state of a shorter step. Such a state keeps the heat balance and the maximum principle. The
temperature is not linear in time there, because the curve `T(H)` is not a straight line.

The run uses this twice (`solver.py`), and neither use changes its steps:

- **Output times** (`_Run._advance`). The enthalpy is interpolated, and the temperature and the
  solid fraction are read from it.
- **Crossing times** (`_Crossing.record`). A cell is fully liquid down to the enthalpy `H_l` and
  fully solid from `H_s` downwards. When `H` falls to such a threshold `H_x` in the step from `t`:

```text
t_x = t + dt * (H_old - H_x) / (H_old - H_new)
```

`H_x = H_l` gives the liquidus time, with one exception below, and `H_x = H_s` the solidification
time. The enthalpy also works for a plateau, where the temperature alone could not tell when
freezing starts and ends. A cell crosses a threshold at most once in a step, since `H` is linear, and it can cross
both in one step.

For an alloy that freezes at one temperature, the threshold of the liquidus time lies a millionth
of the latent heat below `H_l` (`FREEZING_BEGUN_SHARE` in `solver.py`). A cell between neighbors at
the melting temperature comes ever closer to `H_l` and never quite passes it, so with `H_l` itself
rounding would decide the time.

The interpolation adds no error of its own to the scheme. The error of the time step stays in the
result. A cell that melts again loses its time and gets a new one when it freezes again, so the
times belong to the last freezing. `remelted_cells` counts the cells that were fully solid in
between.

An observer (`StepObserver` in `observers.py`) sees the state before and after every step, for
results that need more than the output times, such as the Niyama value; it does not change the run.

## What was checked

The derivations were compared with the code by scripts that are not in the repository, with
fictitious materials:

- **Limit and maximum principle.** One hot cell among cold ones passes the others by 1 % of the
  temperature difference at the factor 1.01 and not at 1, as derived. In 4000 random problems, one
  step each, no cell left the range of itself and its surroundings up to the factor 1.
- **Heat balance** of the same steps: closed to about 1e-15 of the stored heat.
- **Eigenvalues** of 400 random problems: real, never below `1 - 2 * factor`.
- **Latent heat only:** 1, 2 and 4 cells gave the closed formula above within 0.02 %.

Smaller versions of several of these are in
`packages/mrf-solid/tests/test_solidification_solver.py`. `packages/mrf-solid/tests/test_freezing_reference.py`
compares it with an [exact solution of freezing](freezing-reference.md) that we derived. The Neumann
solution itself is still open: it needs a page of a handbook (TODO(source)).
