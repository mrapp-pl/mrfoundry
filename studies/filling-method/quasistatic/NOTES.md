# Candidate C: quasi-static filling

A model without inertia. It answers "where does the metal collect, in which order, and when is the
mold full" in seconds. It does not know jets, waves, oscillation or splashing, and it does not
pretend to: where a question needs them, this page says so. Every material value is **fictitious**.
Everything is derived here. Measured on 2026-12-24/25 with one thread on a 4-CPU machine that two
other studies used at the same time, so times scatter by up to about 40 %.

> **In short**
>
> - **Good for:** order of filling by height, fill time at a given volume flow, final levels, which
>   basin fills before which, places where air can be shut in, mean speed at a single ingate.
> - **Wrong, not just rough, by default:** the split between two ingates on a runner. The model gives
>   the near ingate three times as much as the far one; both flow solvers of this study give the far
>   one more. The cause is the linear loss of the flow field. `flow="energy"` uses an energy balance
>   instead, but needs two loss numbers that have no source, and a runner without branches.
> - **Too fast:** filling through a sprue from a given pressure (0.94 s; flow solver `vof` 1.8 s).
> - **Default:** `combined`, for the sake of the ring only; for upright castings `pools` is slightly
>   better and has fewer assumptions ("The default" below). `potential` costs 20 to 80 times
>   as much, gives nearly the same answer, and its nonlinear step can fail.
> - **Second round:** a review (`REVIEW.md`) found defects. "Repaired and open" lists what became of
>   each; `quasistatic/traps.py` holds the cases.

## Models

| `model` | What decides | Options |
|---|---|---|
| `combined` (default) | gravity, plus a head that the front needs to advance | `front_head=1`, `loss_heads=0`, `flow="least_loss"`, `"path"` or `"energy"` |
| `pools` | gravity alone; every surface is level (`front_head=0`) | `loss_heads`, `flow` |
| `potential` | pressure and weight against resistance | `loss_length=20`, `front_step_cells=1`, `tolerance=1e-6` |

`threads` is accepted and ignored: nothing here is parallel. The core is C++ (`solver.cpp`) because
the merge tree, the distance field and the linear solver are loops over single cells, which Python
does about a hundred times slower (an estimate, not measured). `solver.py` holds geometry and time.

### The default

`combined` is the default because with level surfaces the whole lying ring fills at once: no front,
no place where fronts meet. The front head gives both in about the same computing time. It is not free:

- Two drops of unequal distance get all or nothing. Four equal pits under a runner and metal for a
  quarter of their volume: `pools` fills each to 0.25, `combined` 0.99, 0, 0, 0 (`REVIEW.md`, defect 4).
  Moving the inlet by one cell can send everything to the other side.
- The head `y_c` is 15 to 24 mm at the given flows, more than the 12 mm height of the runner. A
  critical depth needs a free surface, and that channel runs full.
- The tilt depends on the length of the whole way. The same flow on the same floor falls by 7.1, 3.7
  and 1.9 mm over the first 60 mm when the channel is 120, 240 and 480 mm long. A real front does not
  know how long the mold is.
- In upright castings the arrival times are farther from `vof` than those of `pools`: at n=8
  `plate` 0.048 against 0.039, `steps` 0.069 against 0.048 of the fill time. Better only in `ring`
  (0.216, 0.238) and `sprue_plate` (0.658, 0.685).

So for upright castings with one ingate, and for any question about sharing between basins, take
`pools`. Its old handicap, that it could refuse metal, is repaired.

## Equations

Symbols: `z` height, `g` gravity, `rho` density, `nu` kinematic viscosity, `Q` volume flow,
`dx` cell width, `D` distance from the inlet through the cavity, `h` half thickness of a wall.

### Pools

Without inertia and friction the pressure in connected metal is `p = rho g (L - z)` with one level
`L` per pool, because the surface has the pressure 0. A pool at level `L` is a connected part of
the cells below `L`. When `L` grows, parts appear (at local lowest points) and join (at rims). This
is a tree. The volume of a part is the sum over its cells of `dx**3 * clamp((L - z_c) / dx, 0, 1)`,
`z_c` the bottom of the cell. It is piecewise linear in `L`, so its inverse is exact.

### Front head (`combined`)

A stream of the depth `y` and the flow `q` per width has the head `E = y + q**2 / (2 g y**2)`.
`dE/dy = 0` gives the least head that carries `q`, at the depth `y_c = (q**2 / g)**(1/3)`. The model
takes `y_c` as the height of the front on a dry floor. The width follows from the geometry: the
floor cells between `D` and `D + dx`, times `dx**2`, over `dx`. The surface then falls from the
inlet to the front by

    T(D) = front_head * integral from 0 to D of y_c(D') dD' / D_max

and a cell starts to fill at the level `z_c + T(D)` instead of `z_c`. Everything else is as in
`pools`. **This is an assumption about scale, not a solution of the flow**: that the drop over the
whole way is one `y_c`, spread evenly, is chosen, not derived. When the inlet stops, `Q = 0` gives
`T = 0`, and the metal takes its level again.

### Speed from the energy balance

For a drain or a pressure inlet the volume flow is `Q = a * sqrt(2 g s / (1 + loss_heads))`, `a` the
narrowest section and `s` the fall from the upper level to the exit of that section, or to the
level behind it when that is higher. This neglects the contraction of the jet, friction, losses in
bends, the inertia of the start, and air drawn into a sprue. It is therefore an upper bound of the
flow **for the level it is given**. The fill time of `pools` is thus close to a lower bound for the assumed
loss; that of `combined` is not, because the front head raises the level behind the throat and slows
the filling by about 10 %. In a tank with the section `A` the root of the depth falls linearly in time,
`d sqrt(s) / dt = -(a / A) sqrt(g / 2)`, which `_Tank.drain` uses exactly in every layer of cells.

### Potential

A viscous layer between walls at `y = -h` and `y = h` in the steady state: `rho nu u'' = dP/dx`,
`P = p + rho g z`, so `u = -(h**2 - y**2) / (2 rho nu) dP/dx`, with the mean
`-h**2 / (3 rho nu) dP/dx`. The mobility is `m = (h**2 - y**2) / (2 rho nu)`; it grows with
`h**2`. With `div(u) = 0` this gives `div(m grad(P)) = 0` in full cells.

For the fictitious metal in a 12 mm wall this mobility lets gravity move metal at 120 m/s. The
friction of a laminar layer is thus not what limits the flow; inertia is. Two consequences:
the plain viscous model is only `pools` with stiff equations, and a second resistance is needed.
I take a loss of one velocity head `rho u**2 / 2` on a way of `loss_length * h`, made linear with
the reference speed `u0`: the resistance `rho u0 / (2 loss_length h)` adds to `1 / m`.
TODO(source) for a value of `loss_length`.

### Velocity field

The runner needs velocities. The change of the filling between two calls gives sinks of volume in
the cells, the inlet is the source. `least_loss` solves `div(h grad(phi)) = source` once, in the
cells that hold metal, which spreads the flow over the section. `path` sends each volume back
along the distance field; it costs less but squeezes the flow into single cells at corners, with
speeds that grow as `1 / dx`. Both conserve volume in every cell. **They are mean volume flows over
sections, not velocities that a momentum balance has seen.** Metal in free fall is not shown: it
counts as arrived at once, and cells it crosses stay empty.

### Split between ingates

**Why the default gives 3:1.** Not because inertia is missing alone: without any recovery of speed, and
with losses in velocity heads at equal ingates, both get 0.5. The 3:1 comes from `least_loss`. Its loss is
proportional to the flow and to the length of the way, so the runner between the ingates
acts as six squares in series with the far one. Real losses in a short runner go with the square
of the speed, and the length hardly counts. Also, the split is computed **after** the filling, from
the change of the fill. In `pools` and `combined` it changes no fill and no arrival time.

**Energy balance** (`flow="energy"`, not the default). Gates `i = 1..N` in a row on one runner; `Q_i` flow in
the runner in front of gate `i`, `q_i` flow through it, `A_i` and `a_i` the sections, `u_i = Q_i / A_i`,
`v_i = q_i / a_i`, `Q_(i+1) = Q_i - q_i`. Let `H_i` be the total head in the runner at gate `i`, above the common level
of the metal behind the gates. Only when all gates run full and one body of metal stands behind them is
this level the same for all.

- Metal turns into the gate and loses `K_f` heads of the speed it had in the runner. `K_f = 1`: the whole speed
  is lost, only the static head drives the gate; `K_f = 0`: the whole head does.
- In the gate and behind it `K` heads of its own speed are lost: `H_i = (K_f u_i**2 + K v_i**2) / 2g`.
- Along the runner `R` heads: `H_(i+1) = H_i - R u_(i+1)**2 / 2g`.

Together, quadratic in the speeds:

    K_f u_i**2 + K v_i**2 = (R + K_f) u_(i+1)**2 + K v_(i+1)**2

`g` and the size of the flow cancel; the shares depend on ratios only. The code picks `v_1`, marches
along the gates, and bisects until the shares add up to 1. A square that comes out negative means that metal
runs back out of a gate; that gives a warning. **`K`, `K_f` and `R` have no source: TODO(source).** They are not
fitted to `vof` or `lbm`, and `K` and `K_f` have no default, so the option refuses to run without them.

`uv run python -m quasistatic.gates 4 8`; share of the near ingate, `K = 1`, `R = 0`, equal at n = 4 and 8 to
0.001 for `energy`:

| Casting | `least_loss`, n = 4 / 8 | `K_f` = 0 | 0.5 | 1 | by hand |
|---|---|---|---|---|---|
| `plate_two_ingates`, both gates full | 0.748 / 0.750 | 0.500 | 0.354 | 0.268 | 0.500, 0.354, 0.268 |
| the same, whole pour | 0.748 / 0.750 | 0.504 | 0.360 | 0.275 | - |
| runner 24 mm high, both gates full | 0.659 / 0.661 | 0.500 | 0.456 | 0.417 | 0.500, 0.456, 0.417 |
| the same, whole pour | 0.660 / 0.663 | 0.504 | 0.460 | 0.423 | - |

That the numbers equal the hand values shows that the code solves the equation, not that the equation
is right. The answer runs from 0.27 to 0.50 with a number nobody has given: **the option replaces a wrong
answer by an open one.**

**What a voxel field cannot tell.** The balance needs three things. (a) The gate sections: marked in
`case.gates`. (b) The runner: the part of the cavity that the marked gates cut off from the casting, on the side
of the inlet. (c) The section of the runner in front of each gate: the median number of runner cells per step of
the distance between two gates, since the stubs of the ingates and the blind end lie in some of the steps.
It gives 144 and 288 mm2 in the two castings, which is right. Without marked gates there is no (b)
and no balance, so the option raises an error. And **a runner that branches looks the same as a runner with an
ingate**: both are places where the cells at one distance part. A trunk that feeds two arms off its middle is
taken for a row (near share 0.268 when the trunk stands 36 mm from one end of a 180 mm runner), although no
gate lies on the way to the other. A trunk near the middle is refused. So the option always warns when there are
several gates, and prints the sections it used. A general method needs the runner as a network that somebody marks or
draws. That is the result of this attempt.

The shares enter the flow field like this: the gate cells are closed, each gate is a sink of `q_i` in front and a
source behind, and `least_loss` spreads the flow on each side. Continuity holds in every cell to 1.3e-6
of the flow. Until all gates run full the filling decides the split and `least_loss` is used.

## Algorithm

`pools` and `combined`:

1. `eikonal`: distance `D` from the inlet (or from the metal at time 0), front by front with a heap.
2. Key of each cell: `z_c + T(D)`, rounded to `dx / 2**20`, so that equal heights are equal.
3. `Pools::build`: cells in order of the key. A cell without neighbors that were there before starts
   a leaf; one that touches several parts closes them and starts their parent; the cell is stored
   as a contact of each part. All cells of one level are taken together, so that joins at one level
   go into one node and no cell number decides anything. An outflow cell is a node that never fills.
4. `Pools::add`: metal runs from each source down the steepest fall of the key, in equal parts where
   several neighbors are equally low. Joined cells of one level with no way down are a **shelf**: it
   gives its metal over its whole edge, in equal parts per cell. A full pool spills the same way: from its
   contacts over the level of the rim, across shelves and full neighbors, to the first cells that stand
   over a pool that is not full. Metal without such a place is refused, with a warning. When all
   children of a node are full, the node takes over. The next event is the first pool that gets full; volumes are added up to it.
5. Fill of a cell from the level of its pool; pressure from the depth under it.
6. Pressure inlet: `Q` from the level behind the throat, steps of at most 1/2000 of the cavity.
   Drain: the exact formula above on the layers of the tank.

The result depends on the volume only, not on the number of calls (except step 6).

`potential`: one implicit step finds `p >= 0` and `fill <= 1` such that a cell has pressure only when
it is full. Loop: contents of the partly filled cells along gravity; pressure of the full cells
(conjugate gradients, incomplete factorization); cells with `p < 0` leave the set of full
cells, overfilled ones join; until nothing changes. Then each face flow is subtracted on one side
and added on the other. That bookkeeping is exact even when the loop did not converge.

## Tuning numbers

| Number | Value | Effect |
|---|---|---|
| `front_head` | 1 | Tilt of the surface in units of `y_c`. 0 is `pools`. Table below. |
| `loss_heads` | 0 | Velocity heads lost in the throat. `sprue_plate` at n=8: 0, 0.5, 1 give 0.94, 1.14, 1.31 s. |
| `LARGEST_TILT` | 0.5 | Cap of the slope of `T`, so that down stays down. |
| `THROAT_SLACK` | 1.25 | Sections up to this multiple of the smallest one belong to the throat; it sets where the throat ends. |
| share beyond the throat | 0.5 | The throat is looked for before half of the volume is passed. |
| `STEP_SHARE` | 1/2000 | Largest volume per step with a pressure inlet, as a share of the cavity. `sprue_plate` n=8 at 0.7 s: 0.8173, 0.8171, 0.8170, 0.8170 full with 1/500, 1/1000, 1/2000, 1/16000. |
| `gate_loss_heads`, `junction_loss_heads` | none | `K` and `K_f` of `flow="energy"`, TODO(source). They must be given. |
| `LEAST_WET` | 0.1 | Lower bound of the fill when a flow is turned into a speed. |
| `FLOW_TOLERANCE` | 1e-6 | Largest error of a cell in the flow field, as a share of the whole flow. |
| `loss_length` | 20 | `potential`: half thicknesses per lost velocity head. Below 20 the surface tilts more; at 80 and without it the step failed (below). |
| `front_step_cells` | 1 | `potential`: way of the inlet metal per step, in cells. |
| `tolerance` | 1e-6 | `potential`: allowed excess of a fill per step. |

Effect of `front_head` at n=4: mean difference of the arrival times from `vof` over the ideal fill
time (fields of that study from about 23:55 UTC on 2026-12-24, before its later reruns).

| Case | 0 | 0.5 | 1 | 2 | 4 |
|---|---|---|---|---|---|
| `plate` | 0.049 | 0.053 | 0.059 | 0.073 | 0.101 |
| `plate_two_ingates` | 0.127 | 0.128 | 0.128 | 0.131 | 0.137 |
| `steps` | 0.048 | 0.057 | 0.066 | 0.086 | 0.112 |
| `ring` | 0.216 | 0.205 | 0.198 | 0.198 | 0.223 |

I kept the value 1, which follows from `y_c`, and did not fit it to these numbers.

## Results: cases with a known answer

Records: `data/quasistatic/<case>_n<n>_<model>.json`. `combined` and `pools` agree in this table.

| Case | Reference | `combined`, n = 4, 8, 16 | `potential` | Verdict |
|---|---|---|---|---|
| `rest` | `p = rho g depth` | error 2e-16 of the largest pressure | 1e-7, 5e-8, 3e-8 | right |
| `u_vessel` | mean level 36.5 mm | 36.5000 mm, both arms | 36.5000 mm; at n=8 and 16 single cells held up to 5 and 20 times their volume for a while | level right; no swing |
| `drain` | level at the end from `Q = a sqrt(2 g s)`: 34.82 mm | 34.77 mm (0.05 mm lower: the metal that fills the hole at the start) | 29.88, 28.44 mm, not run at 16 | right for the assumed law only; `vof` keeps 36.4 and 37.7 mm at n = 4 and 8 |
| `falling_block` | center falls by `g t**2 / 2` from 40 mm | at the floor (2.5 mm) from the first moment | at 27 mm after 1/200 of the run | outside the model |
| `u_oscillation` | swing of 3 mm | level at once, amplitude error 100 % | same | outside the model |
| `column_collapse` | none closed | level at once, front at the far wall from time 0 | level after some steps | outside the model |
| `jet` | force `rho U**2 b**2` | force 0, stagnation pressure 0 (error 100 %) | same | outside the model |
| `slot` | parabola | no motion (error 100 %) | mean -3.8, -6.2, -6.7 %; profile 8 to 9 % | see below |

`slot` with `loss_length=0`, thus only the derived viscous mobility: profile exact to rounding at the
cell centers, mean +3.1, +0.8, +0.2 % (the sum of a parabola at cell centers). The error in the table
is the added loss term. This run is not in `data/`.

Volume error over the liquid: at most 3e-14 (`combined`, `pools`) and 6e-12 (`potential`).

## Results: castings

`Q` or the pressure is given, `t_ideal` is cavity over inflow (for `sprue_plate` the loss-free 0.86 s).
Time is that of 1000 calls of `advance` in the runner, without the flow fields.

| Case | n | open cells | advance, s | last arrival, s | t_ideal, s | mean flow at the ingates until full, m/s | meeting (x, y, z), mm |
|---|---|---|---|---|---|---|---|
| `plate` | 4 | 5 184 | 0.10 | 1.931 | 1.944 | 0.494 | none |
| | 8 | 41 472 | 0.38 | 1.939 | 1.944 | 0.494 | none |
| | 16 | 331 776 | 2.57 | 1.942 | 1.944 | 0.494 | none |
| `plate_two_ingates` | 4 | 5 824 | 0.09 | 1.080 | 1.092 | near 0.666, far 0.225 | none |
| | 8 | 46 592 | 0.45 | 1.087 | 1.092 | near 0.668, far 0.223 | none |
| | 16 | 372 736 | 2.64 | 1.090 | 1.092 | near 0.669, far 0.222 | none |
| `steps` | 4 | 4 096 | 0.09 | 1.533 | 1.536 | 0.493 | none |
| | 8 | 32 768 | 0.45 | 1.535 | 1.536 | 0.493 | none |
| | 16 | 262 144 | 2.31 | 1.536 | 1.536 | 0.492 | none |
| `ring` | 4 | 2 080 | 0.05 | 0.772 | 0.780 | 0.492 | 108, 51, 9 |
| | 8 | 16 480 | 0.33 | 0.772 | 0.772 | 0.492 | 106, 50, 8 |
| | 16 | 132 032 | 1.60 | 0.774 | 0.774 | 0.492 | 105, 49, 7 |
| `sprue_plate` | 4 | 5 824 | 0.18 | 0.931 | 0.86 | 1.017, peak 1.40 | none |
| | 8 | 46 592 | 0.94 | 0.941 | 0.86 | 1.008, peak 1.40 | none |
| | 16 | 372 736 | 5.44 | 0.946 | 0.86 | 1.003, peak 1.39 | none |

The ring should close on its line of symmetry (y = 51, 49.5 and 48.75 mm on the three grids: half
the width with one wall layer) and does. The mean at a single ingate is just the given flow, so
that it is right says nothing about the model.

`pools` fills with the same cost. It finds no meeting in the ring, and in `sprue_plate` it leaves the
top of the sprue empty (filled share 0.989). `potential`:

| Case | advance, s, n = 4 / 8 / 16 | last arrival, s | ingates, m/s | meeting, mm |
|---|---|---|---|---|
| `plate` | 2.6 / 62.7 / not run | 1.917 / 1.932 | 0.496 / 0.495 | none |
| `plate_two_ingates` | 4.6 / 68.9 / not run | 1.080 / 1.087 | near 0.665 / 0.668, far 0.228 / 0.225 | 84, 9, 30 / 82, 8, 28 |
| `steps` | 3.6 / 58.5 / not run | 1.516 / 1.532 | 0.494 / 0.494 | none |
| `ring` | 1.2 / 14.9 / 265 | 0.746 / 0.762 / 0.771 | 0.495 / 0.494 / 0.494 | 107, 50, 5 / 105, 49, 4 / 104, 49, 3 |
| `sprue_plate` | 5.3 / 147 / not run | 1.335 / 1.377 | 0.714 / 0.698 | none |

Four castings were not run with `potential` at n=16: going from n=8 to 16 cost the ring a factor of
18, so I expected 15 to 45 minutes each for an answer that `combined` gives in seconds.

Turned and mirrored grids (n=4; `u_vessel`, `ring`, `plate`): difference at most 1.3e-16 for `combined` and
`pools`, at most 1.4e-7 for `potential`. In the first version this proved less than it seemed: none of these
cases has metal that falls on an obstacle, and there the cell number decided. Now 239 random cavities per
model, 40 % full, turned and mirrored, differ by at most 6e-15 (`traps.py`).

**The exact volume balance hides refused metal.** Metal that finds no room never enters, so it is missing
on both sides of the balance. The first version of `pools` left 35 of these 239 cavities partly empty while
its balance stayed exact. Refused metal is now counted (`refused_m3`) and gives a warning.

## What an engineer needs, and how wrong it is

There is no exact answer for the castings. The only measure is the difference from the two flow
solvers of this study, `vof` and `lbm`, taken from their records of 2026-12-25 00:55 UTC. They were still
work in progress and they differ from each other, so read the last column too.

**Order of filling.** Mean difference of the time at which metal comes to stay, over the ideal fill
time, and rank correlation of these times, at n=8:

| Case | `combined` - `vof` | `combined` - `lbm` | `lbm` - `vof` |
|---|---|---|---|
| `plate` | 0.048, 0.976 | 0.057, 0.968 | 0.043, 0.982 |
| `plate_two_ingates` | 0.116, 0.920 | 0.083, 0.940 | 0.096, 0.897 |
| `steps` | 0.069, 0.960 | 0.079, 0.946 | 0.047, 0.980 |
| `ring` | 0.216, 0.576 | 0.157, 0.785 | 0.160, 0.708 |
| `sprue_plate` | 0.658, 0.733 | 0.732, 0.759 | 0.243, 0.910 |

Upright castings at a given flow: about as close as the flow solvers are to each other. Single
places are off by up to 0.25 to 0.4 of the fill time. Flat castings: poor, since the metal shoots
along the floor there and comes back as a wave.

**Velocity at each ingate.** One ingate with a given flow: known in advance. Several ingates:

| `plate_two_ingates`, mean until full, m/s | near | far |
|---|---|---|
| `combined`, n = 4 / 8 | 0.666 / 0.668 | 0.225 / 0.223 |
| `vof`, n = 4 / 8 | 0.219 / 0.264 | 0.678 / 0.630 |
| `lbm`, n = 4 / 8 | 0.356 / 0.347 | 0.539 / 0.546 |

The order is reversed, because the flow field takes a loss that is linear in the flow and in the length
("Split between ingates"). Without inertia but with losses in velocity heads, the answer would be equal
shares; the recovery of the speed in the runner then favors the far one. `flow="energy"` gives
0.27 to 0.50 for the near share, depending on `K_f`, for which there is no source. **Do not use this model
to balance ingates** until there is one. Peak speeds, which matter for erosion
and oxide films, are not available either.

**Speed under a given head.** `sprue_plate` fills in 0.94 s, `vof` needs 1.8 s, `lbm` is 94.5 % full at the
end, 2.0 s. One lost velocity head gives 1.31 s, still too fast. The model has a full sprue from
time 0; the start of the flow is missing.

**Where fronts meet.** Only meetings that geometry and symmetry force, as in the ring. In
`plate_two_ingates` `combined` finds none, because the way through the runner and the way over
the floor of the plate are equally long, and `potential` finds one at x = 82 to 84 mm. `vof` and
`lbm` give x = 58 to 79 mm, at another height. Not reliable with more than one ingate.

## Enclosed air

Air has the constant pressure 0 here, as in the task. So the model can find **places**: a region
without metal that the metal has cut off from every vent (`common.post.enclosed_air` finds it from
the fill), and when that happens. In the overhang test the pocket is cut off after 8 of 24 cells
of metal. It cannot find **pressures**: the pocket then fills with metal as if it had a vent,
while real air would be compressed, hold the metal back, or leave through the sand. The volume at
the moment of cutting off is the useful number, the later history is not. Bubbles that a
jet or a wave carries in do not exist in the model. With level pools hardly any air is ever cut off
in the castings, which must not be read as "no air".

In `sprue_plate` the record shows up to 13.8 cm3 of enclosed air. That is the empty sprue between the
inlet cells and the level, an effect of drawing metal in free fall as already arrived.

## Cases meant to fool the models

`uv run python -m quasistatic.check` draws them and prints the volumes, in cells.

| Case | Result |
|---|---|
| Ingate above a pool, then a rim (basin of 16 cells) | `pools`: 16.0 cells, then all goes over the rim. `combined`: 16.7 stay for good, the tilt. `potential`: spills only after 20, a whole layer of cells late, because a cell passes metal on sideways only when it is full. |
| Two drops at equal distance | `combined`, `pools`: exactly equal. `potential`: nothing has reached them after 18 cells, for the same reason. |
| The same, one farther by one cell | `combined` gives **everything** to the nearer drop until that is full (1.8 and 0 cells). `pools` gives equal shares. Neither is right: a real stream splits by speed and width. The answer of `combined` jumps with the grid. |
| Overhang without a vent | fills with metal (6 of 6 cells); see "Enclosed air" |
| Closed cavity | `combined`, `pools`: the inlet stops at 24 of 24 cells, with a warning. `potential` presses 40 cells of metal into 24 and warns. |
| Two chambers joined by a passage of one cell | `pools`: always equal levels, thus 0.24 m/s through the passage without any difference of level. Real levels differ by at least `u**2 / 2g`, here 3 mm, and more in thin gaps, where metal can freeze. `combined` shows a difference, but from the distance, not from the narrowness. |

The cases that the review broke are in `quasistatic/traps.py`, which `check.py` runs, too; see the next section.

Not covered at all: surface tension (thin walls that do not fill), and an inlet stream with sideways
speed that lands farther away than straight below.

## Repaired and open

Numbers of the defects as in `REVIEW.md`; "before" was reproduced with the first version.

| # | Defect | Before | Now |
|---|---|---|---|
| 1 | metal in the middle of an obstacle split by cell number | wall 6 mm: 0.75 left at n = 4, 8, 16; core 36 mm: 0.50, 0.88, 0.81 | **repaired**: 0.500 in all, mirrored too, both models |
| 2 | `pools` refuses metal, silently | shelf: 1 of 26 cells enters; 35 of 239 cavities partly empty | **repaired**: 26 of 26, 0 of 239; refused metal warns |
| 3 | ingates 3:1 | 0.75 | default unchanged; option `energy`, open without sources |
| 4 | two drops, all or nothing in `combined` | yes | **open**, a property of the front head |
| 5 | filled from below or above: the same | yes | **open**, the model has no falling metal |
| 6 | front head: scale chosen, depends on the whole way | yes | **open** |
| 7 | pressure step depends on `end_time_s` | `sprue_plate` n=8 at 0.7 s: 0.8172, 0.8192, 0.8400 for 2, 20, 200 s | **repaired**: 0.8170 in all |
| 8 | metal at time 0 in a chamber without inlet vanishes | 8 cells become 0 | **repaired**: 8.0 |
| 9 | drain ignores an inlet, silently | 0 of 10 cells enter | **not modeled, now an error**; also for several separate pools over a drain |

Equal parts per cell of an edge are a rule of symmetry, not of physics: a real stream splits by speed and width.

## Cost

`uv run python -m quasistatic.timing 4 8 16 32`, `combined`, two runs each, seconds. "Direct" is set-up
and one call to the end. For n = 16 and 32:

| Case | n | open cells | set-up | 1000 fill fields | one flow field | direct |
|---|---|---|---|---|---|---|
| `plate` | 16 | 331 776 | 0.41, 0.39 | 1.4, 1.4 | 0.26, 0.26 | 0.40, 0.39 |
| `plate_two_ingates` | 16 | 372 736 | 0.46, 0.46 | 1.7, 1.7 | 0.36, 0.37 | 0.47, 0.48 |
| `steps` | 16 | 262 144 | 0.42, 0.41 | 1.7, 1.7 | 0.20, 0.20 | 0.42, 0.40 |
| `ring` | 16 | 132 032 | 0.24, 0.24 | 1.1, 1.1 | 0.15, 0.15 | 0.25, 0.27 |
| `sprue_plate` | 16 | 372 736 | 0.48, 0.58 | 5.5, 5.8 | 0.97, 0.94 | 3.7, 3.0 |
| `plate` | 32 | 2 654 208 | 4.3, 3.2 | 15.5, 16.6 | 4.6, 4.4 | 3.4, 3.2 |
| `plate_two_ingates` | 32 | 2 981 888 | 3.9, 4.1 | 18.8, 21.0 | 6.8, 6.8 | 4.3, 4.0 |
| `steps` | 32 | 2 097 152 | 3.5, 4.3 | 19.7, 19.4 | 3.8, 3.3 | 3.7, 3.8 |
| `ring` | 32 | 1 052 992 | 2.2, 2.2 | 13.1, 13.3 | 2.5, 2.4 | 2.2, 2.7 |
| `sprue_plate` | 32 | 2 981 888 | 4.1, 4.3 | 33.9, 40.9 | 17.7, 15.8 | 26.2, 21.5 |

Measured again after the repairs, when the machine was less busy than in the first round (then
3.5 to 3.8 s for 1000 fill fields of `plate` at n=16); how much of the difference is the code was not separated.

The runner's
`wall_clock_s` covers `advance` only. The flow fields, which `velocity_m_per_s` computes on demand,
are not in it: 200 of them take 30 to 180 s at n=16.

Arrays that stay: 144 to 177 bytes per grid cell (`memory_bytes`). The flow field needs more for a
moment, and set-up has its own lists. Measured growth of the process at n=24 (`plate`, 1.34 million
grid cells, 1.12 million open): 222 bytes per grid cell without, 384 with a flow field.

**Extrapolated to a casting of 5 to 20 million open cells and a pour of several seconds.**
Assumptions: given volume flow; the open cells fill 20 % of the grid box; time per open cell as at
n=32 (set-up and direct run 1.2 to 2.6 microseconds, a fill field 6 to 13 ns); iterations of
the flow field grow with the number of cells across, as between n=16 and 32 (factor 1.6 to 1.9 per
halving of `dx`); about 200 bytes per grid cell plus 200 per open cell for the peak; one thread.
The length of the pour does not matter, because the steps follow events and requested fields, not
time.

| | 5 million | 20 million |
|---|---|---|
| set-up and run to the end | 6 to 13 s (first version, measured in `REVIEW.md`: 7 to 17 s) | 24 to 52 s |
| 100 fill fields | 3 to 7 s | 12 to 26 s |
| one flow field | 10 to 25 s | 60 to 150 s |
| peak memory | about 6 GB | about 24 GB |

With a pressure inlet add at least 2000 steps, about a minute (21 to 26 s in all at 3 million cells). Fields over the empty part of the box dominate the memory; storing open cells only would
bring it to 2 and 8 GB. `potential` at n=16 needed 2 microseconds per open cell and step in the ring
and growing, so thousands of steps on 5 million cells take many hours: not a cheap method.

## Known weaknesses

- No inertia: see the ingates, the sprue, the ring. This is the model, not the program.
- Falling metal arrives at once. A fall of 100 mm really takes 0.14 s.
- `front_head` spreads one critical depth over the longest way. In a system of several basins the
  first ones get too little tilt. The tilt also stays after a basin has filled.
- One throat, looked for along the distance from the inlet. Several parallel sprues, a filter, or a
  throat after a branch are not recognized.
- The tank with a drain has one opening and no inlet (an error says so), and its level is one for all cells of a layer.
  A drain that opens under a pool during the filling takes all metal at once.
- Gravity must point along a grid axis in `pools` and `combined`; anything else raises an error.
- `potential` fails when gravity can move metal many cells per step. `plate` at n=4: `loss_length` 20
  is fine, at 80 a cell held 12.6 times its volume, without the loss term 1950 times and the times
  are useless. In `u_vessel` it happened with the default, too (up to 20 times). The loop over
  the set of full cells then does not settle. The sum of the volume stays exact, so **an exact
  volume balance proves nothing here**; the solver warns from an excess of 0.1 % on.

## What surprised me

- The laminar mobility allows 120 m/s. The classic picture of a front in a thin gap is, for metal in
  a 12 mm wall, just "gravity wins", and the pools solve that without any equation system.
- `potential` and `combined` give the same split of the ingates to 1 %. Both follow the least loss, and
  both are wrong in the same direction. Two methods that agree are not a proof.
- Turned grids gave no hint of an error that only showed at n=12 and 16: NumPy had returned some
  arrays in another memory order, and the drain had no flow. All arrays are now checked before
  they go to C++, and all records of `combined` and `pools` were made again after that.
- With a front head the arrival times of upright castings get slightly worse, not better.

## Toward production

936 lines of C++ and 874 of Python with comments, without checks; about 330 lines of the C++ are
`potential`, but the flow field uses its linear solver. Hard parts:

- Splits between several drops and rims need a law with speed and width, not equal shares or all
  or nothing. That is where the grid decides today.
- Gravity in any direction and tilt pouring: keys that change in time mean a new tree per step.
- Several inlets with their own flows, throats and stop times; drains during the filling.
- Storage of open cells only. The tree is sequential; sorting and the flow field can be parallel.
- Exact integers for levels (done), tests on random cavities for symmetry and complete filling (done), and
  against a slow, simple flood (not done).

**Temperature** (not implemented). Each cell would carry the enthalpy `H` of its metal. For every
output step the volume flows of the faces are known and conserve volume, so
`H_new f_new = H f + dt / dx**3 * sum(flow * H_upwind)` is conservative and keeps `H` between the values of
its neighbors as long as less than its content leaves a cell per step; larger steps need substeps.
Heat to the mold and conduction would go into the same balance as in the solidification solver.
Two gaps: the heat lost in free fall and in thin fast streams is missing since those are not
resolved, and the real mixing in the pool is stronger than these flows. The coldest place would come
out where the paths are longest, which is only as good as the flow field above.

## Do not trust

- the split between ingates, and any meeting of fronts that depends on it; with `flow="energy"` it is as
  good as `K` and `K_f`, which have no source;
- the fill time under a given pressure. With `pools` it is close to a lower bound for the assumed loss
  (0.862 s at n=16; by hand 0.860 to 0.884 s). With `combined` it is not one: 0.946 s is that time plus about 10 %
  from the front head;
- an exact volume balance as a proof: it hides refused metal and overfilled cells;
- single speeds in the flow field, the largest speed (in `sprue_plate` it moves by up to 11 m/s in single samples
  when the time step changes), and kinetic energy;
- "no enclosed air";
- arrival times in flat, wide castings;
- narrow passages and thin walls: the model always fills them.

## Harness

- `CASTINGS` have no reference, so errors above are differences between methods.
- `enclosed_air` counts empty cells under an inlet as enclosed (see `sprue_plate`).
- `.gitignore` of the study ignores `data/*/`, although the records are meant to be kept.
- `inlet_pressure_pa` is a total pressure (`common/case.py`), and this solver takes it so.
- `--symmetry` runs no case with metal falling on an obstacle, so it cannot see a split by cell number.
