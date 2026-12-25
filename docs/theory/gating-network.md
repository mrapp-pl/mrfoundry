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
- **"The last ingate is the fastest" is true only sometimes.** For equal ingates on a one-sided runner the ratio of the
  junction loss to the loss of one part of the runner decides, together with the number of ingates. The area of the
  runner decides only how large the difference is.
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

*The proof below holds for this form of the losses: constant coefficients that are not negative, one by the own
velocity of the segment and one by the velocity in the feeding segment.* The next section widens it.

Let `e(h, F)` be the flow that is left over at the far end of a branch when `F` flows in at the head `h` and every
ingate takes what the head in front of it drives through it. For `F < 0` define `e(h, F) = F + e(h, 0)`.

*Claim: `e` is continuous, rises strictly with `F` and does not rise with `h`.* For one ingate,
`e = F - sqrt(max(0, h - z) / C)`. For a segment with branches behind it and `F >= 0`, the head in front of a branch,
`h_j = h - (K + lambda L / D) F^2 / (2 g A^2) - k_j F^2`, does not rise with `F`, because no coefficient is
negative. The flow `d_j` that a branch draws is the zero of its own `e_j` in `F`; by the claim for the smaller branch
there is exactly one, and it does not fall when `h_j` rises. So what is left for the last branch, `F - sum(d_j)`,
rises strictly with `F`, its head does not rise, and `e` is the `e_j` of that branch. With `h` it is the same in the
other direction. The claim follows by induction.

Therefore:

- **There is exactly one solution**, for a given level in the basin and for a given flow.
- **It is bracketed.** No flow is below 0, and none is above what the whole head would drive through the
  ingates without losses in front of them. A given flow `Q` needs at most the head that would drive all of
  `Q` along the cheapest path.
- **The search ends.** Every step keeps the solution between the two ends, and in any three steps that do not halve
  the bracket by the secant, one step halves it.
- The flow rises with the metal level in the basin and falls with every loss and with the metal level in the casting.

The bracket is one of exact arithmetic. In floating point the code recalculates the energy balance from its result and
gives an error, not a result, when it is off by more than `1e-6` of the driving head. Searches are nested where several
branches of a junction have ingates at different levels, so the time grows fast with the depth of such a tree: 50
ingates at 50 levels on one runner take 0.03 s, but a binary tree with 32 ingates at 32 levels is refused.

### A junction loss that depends on the ratio of the flows

Let the junction loss of branch `j` be any function `phi_j(Q_j, Q_f)` of its own flow and that of the feeding segment,
in meters. **One solution remains when both conditions hold:**

1. `phi_j` does not fall when `Q_f` rises at a fixed `Q_j`;
2. the own loss, plus `phi_j`, plus the head that everything behind it needs, rises strictly with `Q_j` at a fixed `Q_f`.

*Proof.* Let `H_j(d)` be the head that the part of the tree behind branch `j` needs for the flow `d`. It rises strictly.
At a head `h'` in front of the junction, branch `j` takes the `d_j` with `own_j(d_j) + phi_j(d_j, F) + H_j(d_j) = h'`, or
nothing if `h'` is too low. By 2 there is one such `d_j`, and it does not fall with `h'`; by 1 it does not rise with `F`.
So `sum(d_j) = F` has one solution `F` at a given `h'`, and the `h'` it needs rises strictly with `F`. The rest is
induction. With the constant coefficients of the code both conditions hold.

For `phi = k(q) Q_f^2` with `q = Q_j / Q_f`, and `a Q_j^2` for all that goes with the own flow behind the junction,
condition 1 says that `k(q) / q^2` does not rise and condition 2 that `k(q) + a q^2` rises. Both can be checked at the
points of a table before it is used. They are sufficient, not necessary. Outside them there can be several solutions:

- **A negative coefficient**, such as a recovery of pressure in the straight way. Head 1 in front of a junction; one
  branch takes 1 at the level 0; the other discharges at 1.6, takes `sqrt(h - 1.6)` and has `k = -0.5`. Then
  `F = 1`, `F = 2 - sqrt(0.8)` and `F = 2 + sqrt(0.8)` all solve the network (`g = 0.5`, flows without a unit). An
  example with `k = -0.064` was found too. All ingates must lie at one level for a negative constant to be harmless.
- **Positive coefficients that violate condition 2.** Two identical branches with `k(q) = 0.4 (1 - q)^2` and
  `a = 0.25` can divide a flow as 0 : 1, 1/2 : 1/2 or 1 : 0. A symmetric system would have an asymmetric solution.

### Filling

At each level of the fill volume profile the network is solved as a steady flow. The flow does not rise
with the level in the casting, so a layer of the volume `V` between two levels fills in a time between
`V / Q_lower` and `V / Q_upper`. The result has both sums. The time itself uses `2 V / (Q_lower + Q_upper)`,
which is exact where `Q^2` falls linearly with the level and the cross-section is constant: `Q` then falls
linearly with time. The flow has a kink where the metal reaches an ingate, so these levels are added to the profile;
the largest velocity of an ingate is often there. The volumes through each ingate use the same mean and have no bracket. For one ingate this is the integral behind the effective head of today.

## When the model does not hold

| Case | What happens in reality | What the code does |
|---|---|---|
| The pressure head in a segment is negative | The metal leaves the wall, or gas is drawn in through the sand; the segment does not run full, and the flow is set by the part before it | `out_of_range` warning with the name of the segment |
| The head does not reach the level of an ingate | Air is drawn in, or metal flows back | Flow 0 and an `out_of_range` warning |
| The runner fills for the first time | The first metal may run past the near ingates to the far end | Not modeled |
| Change of the flow in time | The inertia of the metal in the runner | Not modeled: steady flow at each level |
| Coefficients of a junction | They depend on the ratio of the flows and on the angle | Constant inputs; see the conditions for one solution above |
| Friction at a low Reynolds number | `lambda` depends on the velocity and the viscosity | Constant input; the Reynolds number is not checked, because the viscosity is not an input |
| Filter | Its resistance rises as it clogs | A constant `K` |
| Freezing, gas pressure in the mold | Less flow | Not modeled |
| An ingate that is partly covered | The level of its exit changes over its height | One level per ingate |
| A sharp entry | The stream contracts behind it, with a lower pressure than calculated | The pressure is that of the full section |
| Several castings, or a casting whose parts fill at different levels | Every cavity has its own back pressure | One metal level for all ingates |
| Ring runners, two sprues | A loop, or two sources | Refused: the network is a tree |
| A tapered segment | Friction follows the local area | Friction with the area at the end; pressure at both ends, which is where it is lowest for a straight taper |

## How far the equal split is off

`uv run python tools/study_gating_network.py` prints these tables. The numbers `4:8:8` are the areas of the
sprue bottom, the runner and all ingates in cm2; ingates are 0.1 m apart. The scan takes every combination
of `K` of the ingates in {0, 0.5, 1, 2}, `K_f` of the ingates in {0, 0.5, 1}, `K` of the runner behind a
junction in {0, 0.25, 0.5} and `lambda` of the runner in {0, 0.03, 0.06}: 108 choices. **The ranges are
examples, not limits of what is possible.** A deviation is that of the velocity from the one the program
gives today.

| System | First ingate | Last ingate | Fastest, worst case | Slowest, worst case |
|---|---|---|---|---|
| A one-sided, 4:8:8 | -26 % to +17 % | -9 % to +21 % | +21 % | -26 % |
| B one-sided, 4:8:4 | -7 % to +5 % | -3 % to +5 % | +5 % | -7 % |
| C one-sided, 4:8:2 | -2 % to +1 % | -1 % to +1 % | +1 % | -2 % |
| D as A, runner 8-6-4-2 | 0 % to +35 % | -36 % to 0 % | +35 % | -36 % |
| E central, 4:8:8, arms of 4 | -17 % to +5 % | -5 % to +17 % | +17 % | -17 % |
| F one-sided, 4:8:8, 2 ingates | -17 % to +4 % | -4 % to +17 % | +17 % | -17 % |
| G as A, 8 ingates | -31 % to +39 % | -18 % to +21 % | +39 % | -31 % |

One coefficient at a time shows that the two groups work against each other, so that the middle of the scan
looks harmless while the corners do not. An average result would hide this.

| Coefficient | Value | Gate 1 | Gate 2 | Gate 3 | Gate 4 |
|---|---|---|---|---|---|
| gate | 0.5 | 0 % | 0 % | 0 % | 0 % |
| gate | 2.0 | 0 % | 0 % | 0 % | 0 % |
| gate_feeding | 0.5 | -13 % | -3 % | +5 % | +10 % |
| gate_feeding | 1.0 | -26 % | -6 % | +10 % | +21 % |
| run | 0.25 | +7 % | 0 % | -3 % | -4 % |
| run | 0.5 | +12 % | 0 % | -6 % | -7 % |
| friction | 0.03 | +3 % | 0 % | -1 % | -2 % |
| friction | 0.06 | +6 % | 0 % | -3 % | -3 % |

In the middle of the scan (`K` 1 and 0.25, `K_f` 0.5, `lambda` 0.03):

| System | First ingate | Last ingate |
|---|---|---|
| A one-sided, 4:8:8 | -2 % | +2 % |
| B one-sided, 4:8:4 | 0 % | +1 % |
| C one-sided, 4:8:2 | 0 % | 0 % |
| D as A, runner 8-6-4-2 | +11 % | -12 % |
| E central, 4:8:8, arms of 4 | -3 % | +3 % |
| F one-sided, 4:8:8, 2 ingates | -3 % | +3 % |
| G as A, 8 ingates | +6 % | -1 % |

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

| Ingates | n (2 n - 1) / (6 (n + 1)) | Runner / ingates = 1 | Runner / ingates = 2 | Runner / ingates = 4 |
|---|---|---|---|---|
| 2 | 0.33 | 0.33 | 0.33 | 0.33 |
| 3 | 0.62 | 0.62 | 0.62 | 0.62 |
| 4 | 0.93 | 0.93 | 0.93 | 0.93 |
| 6 | 1.57 | 1.57 | 1.57 | 1.57 |
| 8 | 2.22 | 2.22 | 2.22 | 2.22 |
| 12 | 3.54 | 3.54 | 3.54 | 3.54 |

So **the ratio of `K_f` to the loss of one part of the runner and the number of ingates decide the sign; the area
of the runner decides only the size.** More ingates favor the first one: the limit rises nearly as `n / 3`, because
the losses add up along the runner and the recovery does not. A `K_f` for the straight way works like `R`, and an
ingate at the far end that takes the whole flow without a turn has another coefficient than the others; both move
the limit.

`K` of the ingates is 1. Each column gives the loss of a runner part and `K_f`; each cell the velocity of the first
and the last ingate against the mean.

| Ingates | Runner / ingates (area) | Runner loss 0.2, K_f 0 | 0.2, 0.2 | 0.2, 1 |
|---|---|---|---|---|
| 2 | 0.5 | +2 %, -2 % (fastest: 1) | -5 %, +5 % (fastest: 2) | -26 %, +26 % (fastest: 2) |
| 2 | 1.0 | +1 %, -1 % (fastest: 1) | -1 %, +1 % (fastest: 2) | -8 %, +8 % (fastest: 2) |
| 2 | 2.0 | 0 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 2) | -2 %, +2 % (fastest: 2) |
| 2 | 4.0 | 0 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 2) | -1 %, +1 % (fastest: 2) |
| 4 | 0.5 | +10 %, -6 % (fastest: 1) | +1 %, +2 % (fastest: 4) | -33 %, +32 % (fastest: 4) |
| 4 | 1.0 | +3 %, -2 % (fastest: 1) | 0 %, 0 % (fastest: 4) | -10 %, +9 % (fastest: 4) |
| 4 | 2.0 | +1 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 4) | -3 %, +2 % (fastest: 4) |
| 4 | 4.0 | 0 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 4) | -1 %, +1 % (fastest: 4) |
| 8 | 0.5 | +25 %, -11 % (fastest: 1) | +15 %, -5 % (fastest: 1) | -21 %, +24 % (fastest: 8) |
| 8 | 1.0 | +7 %, -3 % (fastest: 1) | +4 %, -1 % (fastest: 1) | -7 %, +6 % (fastest: 8) |
| 8 | 2.0 | +2 %, -1 % (fastest: 1) | +1 %, 0 % (fastest: 1) | -2 %, +2 % (fastest: 8) |
| 8 | 4.0 | 0 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 1) | 0 %, 0 % (fastest: 8) |

The statement "the last ingate is the fastest" is therefore true in the model for a short, smooth runner with few
ingates and a clear junction loss, and false for a long or rough runner with many ingates. Between the two, the
slowest ingate can lie inside the row, because near the start of a long row the velocity in the runner hardly
changes from one ingate to the next (the losses win) and near its end it changes much (the recovery wins).

### The sprue base

A flow at full speed out of the sprue bottom has the velocity head `H`. If the rest of the system, running
full, needs less head than that, the difference must be lost at the sprue base; otherwise the pressure at
the sprue bottom is below that of the air. The table gives this loss as a `K_f` by the velocity in the sprue
bottom.

| System | Without losses behind the sprue | Over the scan |
|---|---|---|
| A one-sided, 4:8:8 | 0.75 | 0.00 to 0.75 |
| B one-sided, 4:8:4 | 0.00 | 0.00 to 0.00 |
| C one-sided, 4:8:2 | 0.00 | 0.00 to 0.00 |
| D as A, runner 8-6-4-2 | 0.75 | 0.00 to 0.75 |
| E central, 4:8:8, arms of 4 | 0.75 | 0.00 to 0.75 |
| F one-sided, 4:8:8, 2 ingates | 0.75 | 0.01 to 0.75 |
| G as A, 8 ingates | 0.75 | 0.00 to 0.75 |

For 4:8:8 without other losses it is `1 - (4 / 8)^2 = 0.75`. This loss does not change the *split*, because
it lies before the first junction.

### Ingates at two levels

A casting 0.2 m high with a constant cross-section, basin level 0.3 m, two ingates of 1 cm2 with `K = 1`, a
wide sprue. The deviation is that of the largest velocity during the pour from the mean velocity that the
split by area gives for the same fill time.

| Upper ingate (mm) | Share of the lower one at the start | Share of the lower one in the volume | Peak velocity, lower | Peak velocity, upper |
|---|---|---|---|---|
| 0 | 50.0 % | 50.0 % | +27 % | +27 % |
| 20 | 50.9 % | 50.0 % | +27 % | +23 % |
| 50 | 52.3 % | 50.3 % | +27 % | +16 % |
| 100 | 55.1 % | 51.4 % | +30 % | +6 % |
| 150 | 58.6 % | 53.6 % | +35 % | -5 % |

The first row is the peak that today's `peak_to_mean_flow_ratio` already describes. The other rows show what the
levels add: the lower ingate carries more, and only until the upper one is submerged.

### The split while the casting fills

The coefficients are those of the middle of the scan (`K` 1 and 0.25, `K_f` 0.5, `lambda` 0.03), only as an example.

| System | Metal at 0 mm | Metal at 50 mm | Metal at 100 mm | Metal at 150 mm | Metal at 200 mm |
|---|---|---|---|---|---|
| Two ingates at 0 and 100 mm | 54 / 46 % | 52 / 48 % | 48 / 52 % | 48 / 52 % | 48 / 52 % |
| Four on the runner of A, all at 0 | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % |
| Four on the runner of A, the last at 100 mm | 26 / 26 / 27 / 21 % | 25 / 26 / 26 / 23 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % |
| Four on the runner of A, at 0, 50, 100, 150 mm | 29 / 27 / 24 / 20 % | 27 / 28 / 24 / 21 % | 26 / 26 / 26 / 22 % | 25 / 25 / 25 / 26 % | 25 / 25 / 25 / 26 % |

- With all ingates at one level the split is the same at every level of the metal, as proved above; only the flow
  falls.
- With ingates at several levels the split changes until the metal covers the highest one, and is then that of one
  level. The ingates that are still open discharge at their own levels, the submerged ones at the level of the metal.

## What the engineer would have to give

| Input | Does the program have it? |
|---|---|
| Points of the ingates, their levels | Yes (the points are moved to the surface of the casting) |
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

- **By hand**, in `packages/mrf-rules/tests/test_gating_network.py`: one ingate against the choke formula and the
  effective head of today, sums of losses, splits with a known answer, two levels, submerged ingates, symmetry, the
  order of the segments, a very large loss, conservation of mass and energy, and monotonic behavior.
- **A second solver**, written by an agent that did not know the first one:
  `uv run python tools/check_gating_network.py --seed 1 --count 1500 --fills 5`. It solves for all ingate flows at once,
  by a semismooth Newton method and by the motion of the metal in time until it is steady, and judges itself by its own
  residual. Over the seeds 1 to 11, **16 500 random networks** of 1 to about 30 segments:

  | | Metal level given | Flow given |
  |---|---|---|
  | Refused by the first solver | 0 | 0 |
  | Newton did not converge (the other method did) | 3 | 0 |
  | Largest difference of an ingate flow, over the total flow | 9.8e-8 | 1.4e-9 |
  | Largest difference of the metal level, over the driving head | | 2.4e-7 |

  Every tenth network was also solved from many random starts; no second solution was found. The 55 fill times of its
  own integration lay between the two bounds.
- **An attempt to break it**, by another agent with a reference of 60 digits. It confirmed nine defects in the first
  version, among them lost digits behind a very large loss, a peak velocity missed between two levels, an ingate outside
  the casting that was accepted, and a gap in the proof. The second solver then found a wrong refusal where the head is
  exactly at the level of an ingate. All were corrected, most with a test. With areas over eight decades and losses up to
  1e12, the result is now within 1e-6 of the reference or there is an error instead of a result (239 networks, 10 errors).

These checks show that the equations are solved correctly. They do not show that the equations describe a real pour.

## Proposal: three steps into the program

Each step is useful alone and can be the last one.

**Step 1: say when the equal split matters.** No new coefficient. The inputs get the runner type
(`one-sided` or `central`), an optional field. The workflow calls the existing `check_series_runner_split`
and shows `sum(A_i) / A_runner`, from the areas it already has, next to the velocities. *Contract:* one
optional field in `GatingInputs` and in the input file, no change of a number. *Warnings:* the existing
`series_runner_split`. *Window:* one choice list in the input panel, one row in the result.

**Step 2: an optional split from the network.** The engineer describes the runner and gives the
coefficients with their sources, each as a range `min` to `max`. The program keeps `Q`, the choke and the
pour time, calls `network_split_of_flow` for the corners of the ranges (not proved to be the extremes, see above), and shows for each ingate the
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

### Step 1: what the app and the report still need

The branch `feat/gating-runner-type` has step 1 in the calculation, the input file and `mrf gating`. It
is not part of the program until these places know the field `runner_type` too:

- **Input panel** (`gating_input_panel.py`). Now it loses the key: loading a file that has it and saving
  the file drops it without a word, and the panel calculates without it. It needs the field in `_content`,
  `_cannot_show` and `_show_content`, with its translations. The smallest safe step is to refuse to load such
  a file. The test `test_the_example_leaves_no_field_of_the_inputs_at_its_default` fails until then.
- **Report** (`gating_section.py`). Rows for the runner type and the area ratio. The list of limits says
  that the one-sided runner is not checked, which is false when the type is given; `docs/user/gating.md`
  has the same sentence. `_check_same_calculation` does not notice another runner type.
- **Result panel** (`gating_result_panel.py`). A translated sentence for the `series_runner_split`
  warning, a row for the area ratio, and the set `not_called` in its test.
- **Assistant** (`read_tools.py`). The entered inputs leave out the runner type, so the warning would
  arrive without the input that caused it. The area ratio is missing too.

## Questions for partner A

Each with a recommendation: [nine questions for partner A](gating-network-decisions.md).

1. Is the deviation worth a new input at all? Where the runner has at least twice the total ingate area
   it was a few percent over the scan; step 1 alone may be enough.
2. Which source gives the coefficients of junctions, bends, sprue base and filters for metal in sand? Without
   one, may the program accept the engineer's own ranges with a `missing_source` warning, as it does for `mu`?
3. Should a junction coefficient be a constant or a table over the ratio of the flows? A table is closer to
   measurements. It keeps one solution only under the two conditions above, and measured negative values can break
   them: should such a table be refused, or used with a warning?
4. What should happen where a segment does not run full: a warning beside the result, no result, or a second
   model with a free surface?
5. In step 2, may the network change only the split while `mu` sets the flow (no double counting, but two
   descriptions of the same losses side by side)?
6. In step 3, does the network replace `mu`, or does `mu` stay as a calibrated factor on its result?
7. Which velocity is compared with the limit: the mean over the pour as today, or the largest during it?
8. What is measured to validate it: the volume through each ingate, or the time at which the metal reaches a point?
9. On a central runner, is the runner part of the gating ratio the area of one arm or of both arms together?
   No rule says it. Step 1 reads it as both together; if it is one arm, the area ratio it shows is twice the
   right one.
