# Study: a hydraulic network of the gating system

Today `mrf gating` gives every ingate the same velocity. This study calculates the flow through each
ingate from the mass balance and the energy balance with losses, from the sprue through the runner.

> **Status.** A study on a branch. The code is
> `packages/mrf-rules/src/mrfoundry/rules/gating_network.py`, and **nothing in the program calls it**.
> It is not validated against measured pours. All systems and all numbers on this page are
> **fictitious**, `g = 9.81 m/s2` is a test input, and no loss coefficient on this page is a
> recommendation: we have no source for any of them, so each is scanned over an example range.

## What the study shows

- **The runner matters only when it is not wide.** The error of the equal split goes with
  `(total ingate area / runner area)^2`. Over the same scan of coefficients it was up to 26 % at a
  ratio of 4:8:8, 7 % at 4:8:4 and 2 % at 4:8:2 (four ingates on a one-sided runner).
- **The coefficients decide even its sign.** With losses along the runner alone, the nearest ingate is
  the fastest. With a junction loss that goes with the velocity in the runner, the farthest one is.
  Without sourced junction coefficients the network cannot say which ingate is the fastest.
- **A stepped runner is not safe by itself.** Where the steps match the ingates, the calculated error
  was larger (up to 36 %) than with a runner of constant area, for some of the coefficients.
- **An unpressurized system is where the model is weakest.** Without a loss at the sprue base the
  pressure at the sprue bottom is below that of the air, so the metal does not fill the section and a
  network that runs full does not hold there.
- **When all ingates discharge at one level, the split needs no flow, no pour time and no `g`.** It
  could be added to the present calculation without changing the choke, the flow or the pour time.

## What the program assumes today

From `mrfoundry.workflow.gating` and `mrfoundry.rules.gating`:

1. The flow is the mean of the pour, `Q = m / (rho tau)`. It comes from the poured mass and the pour
   time, not from the head and the resistance of the system.
2. **Areas.** Without entered areas, the choke and the gating ratio give the total ingate area, which
   is divided into *equal* parts. The workflow never passes another split of the area.
3. **Flow.** `Q_i = Q A_i / sum(A)`, so that **all ingates have one velocity** `Q / sum(A)`. With
   equal areas this is the equal split; with entered areas the *velocities* are equal, not the flows.
   Or the engineer gives fractions of the flow (`flow_split`).
4. An ingate at the metal level or above it is left out and the others share `Q`, by their areas or by
   the given fractions scaled up to 1. Any other difference in level changes nothing in the split; a
   warning says only that the head is that of the reference gate level.
5. The losses of the whole system are in one number, `mu`, at the choke. `mu` sizes the choke and does
   not enter the split. The runner has an area from the ratio, but no length, no shape and no order of
   the ingates.
6. The split is the same during the whole pour. The peak of the flow is given as one ratio
   (`peak_to_mean_flow_ratio`) and does not raise the velocities.
7. `check_series_runner_split` warns that the farthest ingate may be the fastest, but the workflow does
   not call it, because the type of the runner is not an input. The guide says so.

The split by area is the network without losses, with all ingates at one level (proved below). No error
was found in the present calculation; it does what its documentation says.

## The equations

| Symbol | Meaning | Unit |
|---|---|---|
| `Q`, `A`, `v = Q / A` | flow, cross-section at the end of a segment, mean velocity there | m3/s, m2, m/s |
| `h` | total head: level + pressure head + velocity head | m |
| `z` | level at which an ingate discharges | m |
| `K` | loss coefficient by the own velocity of the segment | 1 |
| `K_f` | loss coefficient by the velocity `v_f` in the feeding segment | 1 |
| `lambda`, `L`, `D` | friction factor, length, hydraulic diameter | 1, m, m |

**The network** is a tree. The root is fed by the basin, whose metal level `H` is constant and whose
surface is at rest, so the head there is `H`. A segment without a segment after it is an ingate.

**Mass.** The metal is incompressible and the segments are full, so at every junction the flow of the
feeding segment is the sum of the flows behind it.

**Energy.** Along a stream the total head changes only by losses. The shear stress on the wall of a
rough channel at high Reynolds number goes with `rho v^2`. A balance of forces on a length `L` with the
area `A` and the wetted perimeter `U` gives a loss of head that goes with `L U / A` and `v^2 / (2 g)`;
with `D = 4 A / U` the factor is called `lambda`. Entries, bends, filters and junctions lose head in a
short length, and for the same reason with the square of a velocity. Which velocity a coefficient
belongs to is a convention, and both are needed at a junction:

```
h_start - h_end = (K + lambda L / D) v^2 / (2 g) + K_f v_f^2 / (2 g)
```

**Ingates.** An open ingate discharges into air at its own level, `z = z_i`. When the metal in the
casting stands higher, at `z_m`, the pressure at the exit is that of the metal above it, so
`z = z_m`. In short `z = max(z_i, z_m)`: this is the back pressure of the filling casting. The jet has
the velocity head `v^2 / (2 g)`, which is lost in the casting:

```
h_end = z + v^2 / (2 g)
```

**No flow back.** If the head in front of an ingate does not reach `z`, its flow is zero. In reality an
open ingate would draw in air and a submerged one would let metal flow back into the runner.

**Pressure.** Inside a segment the pressure head is `h - v^2 / (2 g) - level`. It is lowest at the top of
the section, so the levels of the runner are those of its top. It is checked at both ends of every
segment with flow, behind the local losses.

### One ingate is the calculation of today

For one path all terms go with `Q^2`:

```
H - z = Q^2 / (2 g) * (1 / A_i^2 + sum over the segments of (K + lambda L / D) / A^2 + K_f / A_f^2)
```

This is the choke formula `Q = mu A_ch sqrt(2 g H_eff)` with `H_eff = H - z` and

```
mu = 1 / (A_ch sqrt(1 / A_i^2 + sum(...)))
```

So `mu` is the sum of all losses *and* of the areas. For a single ingate with only a loss `K` it is
`1 / sqrt(1 + K)`. **A network with its own losses and a calibrated `mu` count the same losses twice**;
only one of them may set the flow. The tests check the flow, the velocity and, against
`effective_head_from_fill_profile`, the time to fill a profile.

### Ingates at one level share the flow in fixed parts

Let all ingates discharge at one level, and let a set of flows solve the network. If every flow is
multiplied by `s`, every loss and every head above that level is multiplied by `s^2`, and the equations
still hold. So the branch behind any segment is one resistance, `h = z + C Q^2`:

- ingate: `C = (K + lambda L / D + 1) / (2 g A^2)`;
- junction with branches `j`: `k_j = K_f,j / (2 g A_f^2)`, and the `C'` in front of it is the solution
  of `sum_j sqrt(max(0, C' - k_j) / C_j) = 1`. The left side is 0 at the smallest `k_j`, at least 1 at
  the smallest `k_j + C_j`, and rises strictly between them, so there is one solution. The terms of
  the sum are the fractions of the flow;
- segment in front of it: `C = C' + (K + lambda L / D) / (2 g A^2)`.

The fractions depend on neither `Q` nor `g`. Without losses in the runner and with equal `K` at the
ingates, `C_j` goes with `1 / A_j^2` and the fractions with `A_j`: the split of today.

**Size of the error.** With small losses in the runner, the velocity of an ingate differs from the mean by
about half of the difference in head in front of it, relative to its own `(1 + K) v_i^2 / (2 g)`. The head
lost in the runner goes with `v_runner^2`, and `v_runner / v_i` is at most `sum(A_i) / A_runner`. The error
goes with the square of that ratio, which the gating ratio already states.

### Ingates at several levels: one solution, always in a bracket

Let `e(h, F)` be the flow that is left over at the far end of a branch when `F` flows in at the head `h`
and every ingate takes what the head in front of it drives through it.

*Claim: `e` rises strictly with `F` and does not rise with `h`.* For one ingate,
`e = F - sqrt(max(0, h - z) / C)`. For a segment with branches behind it, the head in front of each branch,
`h - (K + lambda L / D) F^2 / (2 g A^2) - k_j F^2`, does not rise with `F`, because no coefficient is
negative. The flow `d_j` that a branch draws is the zero of its own `e_j` in `F`. By the claim for the
smaller branch there is exactly one, and it does not fall when the head rises. So what is left for the
last branch, `F - sum(d_j)`, rises strictly with `F`, its head does not rise, and `e` is the `e_j` of
that branch. The claim follows by induction. With `h` it is the same in the other direction.

Therefore:

- **There is exactly one solution**, for a given level in the basin and for a given flow.
- **It is bracketed.** No flow is below 0, and none is above what the whole head would drive through the
  ingates without losses in front of them. A given flow `Q` needs at most the head that would drive all of
  `Q` along the cheapest path.
- **The search ends.** Every step keeps the solution between the two ends; at least once in every three
  steps the bracket is halved unless the secant steps did as well.
- The two monotone behaviors carry over: the flow rises with the metal level in the basin and falls with
  every loss and with the metal level in the casting.

A **negative** coefficient breaks the claim. Measured coefficients of the straight way through a junction
can be negative by their definition, so this is a real limit; the code refuses them.

### Filling

At each level of the fill volume profile the network is solved as a steady flow. The flow does not rise
with the level in the casting, so a layer of the volume `V` between two levels fills in a time between
`V / Q_lower` and `V / Q_upper`. The result has both sums. The time itself uses `2 V / (Q_lower + Q_upper)`,
which is exact where `Q^2` falls linearly with the level and the cross-section is constant: `Q` then falls
linearly with time. For one ingate this is the integral behind the effective head of today.

## When the model does not hold

| Case | What happens in reality | What the code does |
|---|---|---|
| The pressure head in a segment is negative | The metal leaves the wall, or gas is drawn in through the sand; the segment does not run full, and the flow is set by the part before it | `out_of_range` warning with the name of the segment |
| The head does not reach the level of an ingate | Air is drawn in, or metal flows back | Flow 0 and an `out_of_range` warning |
| The runner fills for the first time | The first metal may run past the near ingates to the far end | Not modeled |
| Change of the flow in time | The inertia of the metal in the runner | Not modeled: steady flow at each level |
| Coefficients of a junction | They depend on the ratio of the flows and on the angle | Constant inputs. With coefficients as functions of the ratio, one solution is no longer proved |
| Friction at a low Reynolds number | `lambda` depends on the velocity and the viscosity | Constant input; the Reynolds number is not checked, because the viscosity is not an input |
| Filter | Its resistance rises as it clogs | A constant `K` |
| Freezing, gas pressure in the mold | Less flow | Not modeled |
| Several castings, or a casting whose parts fill at different levels | Every cavity has its own back pressure | One metal level for all ingates |
| Ring runners, two sprues | A loop, or two sources | Refused: the network is a tree |
| A tapered segment | The pressure can be lowest inside it, and the friction follows the local area | Pressure at both ends; friction with the area at the end |

## How far the equal split is off

`uv run python tools/study_gating_network.py` prints these tables. The numbers `4:8:8` are the areas of the
sprue bottom, the runner and all ingates in cm2; ingates are 0.1 m apart. The scan takes every combination
of `K` of the ingates in {0, 0.5, 1, 2}, `K_f` of the ingates in {0, 0.5, 1}, `K` of the runner behind a
junction in {0, 0.25, 0.5} and `lambda` of the runner in {0, 0.03, 0.06}: 108 choices. **The ranges are
examples, not limits of what is possible.** A deviation is that of the velocity from the one the program
gives today.

@@SCAN@@

One coefficient at a time shows that the two groups work against each other, so that the middle of the scan
looks harmless while the corners do not. An average result would hide this.

@@ONE@@

The step from 108 choices to a range is not proved. In each of these systems 3000 random choices inside
the ranges gave no velocity outside those of the corners of the scan.

### A long runner: which ingate gets the most, the first or the last?

It is often said that the last ingate is the fastest. We have no source for it, so this section derives when
the model says so. Take `n` equal ingates at one level on a one-sided runner of constant area, with `K_f` at
the ingates, no `K_f` for the straight way, and `R = K + lambda L / D` for each part of the runner. Let `u_i` be
the velocity in the runner in front of ingate `i`.

- In front of ingate `i + 1` the total head is lower by `R u_{i+1}^2 / (2 g)`. This favors the first ingate.
- An ingate loses `K_f u_i^2 / (2 g)` at its junction. With `K_f = 1` it is driven by the static pressure in the
  runner alone. The metal in the runner slows down behind every ingate, so its velocity head turns back into
  static pressure (recovery of pressure). This favors the last ingate.

The last is faster than the first when what `K_f` takes from the first one more than from the last is larger than
the losses between them: `K_f (u_1^2 - u_n^2) > R (u_2^2 + ... + u_n^2)`. At the point where all flows are nearly
equal, `u_i` goes with `n + 1 - i`, and the sums of squares give

```
K_f / R > n (2 n - 1) / (6 (n + 1))
```

@@THRESHOLD@@

So **the ratio of `K_f` to the loss of one part of the runner and the number of ingates decide the sign; the area
of the runner decides only the size.** More ingates favor the first one: the limit rises nearly as `n / 3`, because
the losses add up along the runner and the recovery does not. A `K_f` for the straight way works like `R`, and an
ingate at the far end that takes the whole flow without a turn has another coefficient than the others; both move
the limit.

@@LONG@@

The statement "the last ingate is the fastest" is therefore true in the model for a short, smooth runner with few
ingates and a clear junction loss, and false for a long or rough runner with many ingates. Between the two, the
slowest ingate can lie inside the row, because near the start of a long row the velocity in the runner hardly
changes from one ingate to the next (the losses win) and near its end it changes much (the recovery wins).

### The sprue base

A flow at full speed out of the sprue bottom has the velocity head `H`. If the rest of the system, running
full, needs less head than that, the difference must be lost at the sprue base; otherwise the pressure at
the sprue bottom is below that of the air. The table gives this loss as a `K_f` by the velocity in the sprue
bottom.

@@FULL@@

For 4:8:8 without other losses it is `1 - (4 / 8)^2 = 0.75`. This loss does not change the *split*, because
it lies before the first junction.

### Ingates at two levels

A casting 0.2 m high with a constant cross-section, basin level 0.3 m, two ingates of 1 cm2 with `K = 1`, a
wide sprue. The deviation is that of the largest velocity during the pour from the mean velocity that the
split by area gives for the same fill time.

@@LEVELS@@

The first row is the peak that today's `peak_to_mean_flow_ratio` already describes. The other rows show what the
levels add: the lower ingate carries more, and only until the upper one is submerged.

### The split while the casting fills

The coefficients are those of the middle of the scan (`K` 1 and 0.25, `K_f` 0.5, `lambda` 0.03), only as an example.

@@DURING@@

- With all ingates at one level the split is the same at every level of the metal, as proved above; only the flow
  falls.
- With ingates at several levels the split changes until the metal covers the highest one, and is then that of one
  level. The ingates that are still open discharge at their own levels, the submerged ones at the level of the metal.

## What the engineer would have to give

| Input | Does the program have it? |
|---|---|
| Points of the ingates, their levels | Yes (moved to the surface of the casting) |
| Areas of the ingates | Yes, entered or from the gating ratio |
| Metal level, reference gate level, fill volume profile | Yes |
| Total flow | Yes, from the mass and the pour time |
| Area of the sprue bottom and of the runner | Only one of each, from the gating ratio |
| Which segment feeds which (one-sided, central, order of the ingates) | **No.** The rules have a runner type, the inputs do not |
| Length of each part of the runner | **No.** The distance between two ingates is only a lower limit |
| Area of each part of the runner, when it is stepped | **No** |
| Shape of the cross-sections (for `D`) and level of the top of the runner | **No** |
| Level and area of the sprue entrance | **No** |
| `K`, `K_f`, `lambda` with their sources | **No.** `data/` has none and we know no source we could cite |

## Checks

@@CHECKS@@

## Proposal: three steps into the program

Each step is useful alone and can be the last one.

**Step 1: say when the equal split matters.** No new coefficient. The inputs get the runner type
(`one-sided` or `central`), an optional field. The workflow calls the existing `check_series_runner_split`
and shows `sum(A_i) / A_runner`, from the areas it already has, next to the velocities. *Contract:* one
optional field in `GatingInputs` and in the input file, no change of a number. *Warnings:* the existing
`series_runner_split`. *Window:* one choice list in the input panel, one row in the result.

**Step 2: an optional split from the network.** The engineer describes the runner and gives the
coefficients with their sources, each as a range `min` to `max`. The program keeps `Q`, the choke and the
pour time, calls `network_split_of_flow` for the corners of the ranges, and shows for each ingate the
smallest and the largest velocity next to the one of today. The limit is checked against the largest.
*Contract:* an optional `runner` table (segments as in `NetworkSegment`); a result beside `velocities`, not
in its place; not together with `flow_split`. *Warnings:* `missing_source` for the losses, `out_of_range` for
a segment that does not run full and for an ingate without flow, `low_confidence` always, until there is a
comparison with measured pours. *Window:* a table of the segments (name, fed by, area, length, shape), a
sketch of the tree to check it, and the range columns in the result.

**Step 3: the network during the pour.** `fill_through_network` with the fill volume profile gives the
velocity of every ingate over time, the volume through each, and the fill time. Here the network would also set
the flow, so `mu` must go or be reduced to what the network does not contain. *Contract:* a second flow
method beside the choke formula, with its own calibration. *Warnings:* as in step 2, and the difference from the
pour time of today. *Window:* a plot of the velocities over the level or the time. This step needs measured
pours first.

## Questions for partner A

1. Is the deviation worth a new input at all? For pressurized systems with a wide runner it was a few percent
   over the scan; step 1 alone may be enough.
2. Which source gives the coefficients of junctions, bends, sprue base and filters for metal in sand? Without
   one, may the program accept the engineer's own ranges with a `missing_source` warning, as it does for `mu`?
3. Should a junction coefficient be a constant or a table over the ratio of the flows? A table is closer to
   measurements, but one solution is then no longer proved, and negative values must be allowed.
4. What should happen where a segment does not run full: a warning beside the result, no result, or a second
   model with a free surface?
5. In step 2, may the network change only the split while `mu` sets the flow (no double counting, but two
   descriptions of the same losses side by side)?
6. In step 3, does the network replace `mu`, or does `mu` stay as a calibrated factor on its result?
7. Which velocity is compared with the limit: the mean over the pour as today, or the largest during it?
8. What is measured to validate it: the volume through each ingate, or the time at which the metal reaches a point?
