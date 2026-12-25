# (b) Local time steps

Every cell steps by its own limit, rounded down to a power of two of the smallest limit. All materials are fictitious
(`cases.py`). Code: `tools/solid_speed/local_steps.{py,cpp}`; the derivation is in the docstring of `local_steps.py`.

**In short.** It works. The cell updates fall to 0.18 to 0.19 of the present (0.026 to 0.028 with a copper-like chill), the
heat balance closes to rounding, the maximum principle holds with the present step limits, and with the recommended variant
the time errors have the size of those of the present solver at its default safety factor. Metal is seen in every step as
today; sand is not.

## Method

- A **tick** is the safety factor times the smallest limit. A cell of level `l` steps with `2^l` ticks. The levels follow from
  the bounds of the step limit, so from the problem alone, never from the state, the threads or a block.
- A **face belongs to its finer cell** and is computed once in each step of that cell. The finer cell takes the heat at once,
  the coarser one collects it. The number is the same for both.
- **What the coarser cell shows** to the finer one during its step: `held`, its temperature at the start of its step, or
  `live`, that of its enthalpy so far (collected heat plus the elapsed share of its other faces). `live` needs T(H) of the cells at a
  level jump in the steps of the finer cell: 1.3 to 2.6 % of the cells per tick, 6 % in thin sand.
- `graded` limits the difference of two neighbors to one level: sand beside metal takes 2, 4, then 8 ticks.

**Recommended: `live, graded`.** `live` alone needs 4 to 16 % fewer updates and is still good, except in the first sand cells.

**Maximum principle** (proof in the docstring). It holds for `held` and `live` when each cell keeps its **own** limit. There is no
condition on the levels of the neighbors, because a coarser cell sums `dt_j * K_j` over the short steps, which add up to its
own step. The proof needs that the temperature a cell shows is one it **had** during its step. A temperature
**predicted** from the last step breaks it: a cell at the maximum that shows less still takes heat.

300 random problems for each row (random blocks of alloy, sand, copper-like chill, empty cells; random tables, contacts and
start temperatures; random levels up to the own limit):

| shown | step / own limit | runs beyond the range of the neighbors | by up to | open balance |
|---|---:|---:|---:|---:|
| held, live | 0.5 and 1.0 | 0 | 0 K | 7e-15 |
| held / live | 1.2 | 3 / 4, and 12 left their table | 22 K | 1e-14 |
| predicted | 0.5 / 1.0 | 2 / 52 | 1.5 / 85 K | 1e-14 |

**Swinging.** Least eigenvalue of a whole cycle on 300 random networks with constant properties, factor 0.5: -0.0004 for `live`,
-0.12 for `held` (0 or more is the present scheme). None grows. At factor 1: -0.65 and -0.68.

## Cost

Cell updates over those of the present step (4 mm; in brackets 2 mm). Count of `counts`:

| Case | live or held | graded | held, 2 fine layers | levels per block of 4 | of 8 |
|---|---:|---:|---:|---:|---:|
| plain | 0.177 (0.178) | 0.191 (0.185) | 0.229 (0.203) | 0.234 (0.189) | 0.289 (0.234) |
| chill | 0.180 (0.181) | 0.195 (0.189) | 0.231 (0.206) | 0.240 (0.193) | 0.315 (0.240) |
| copper chill | 0.026 (0.026) | 0.031 (0.028) | 0.032 (0.029) | 0.043 (0.028) | 0.091 (0.043) |
| sleeve and open top | 0.189 (0.190) | 0.207 (0.199) | 0.252 (0.221) | 0.256 (0.204) | 0.304 (0.256) |
| half | 0.177 (0.178) | 0.191 (0.185) | 0.229 (0.203) | 0.234 (0.189) | 0.297 (0.234) |
| all | 0.193 (0.194) | 0.211 (0.203) | 0.254 (0.224) | 0.264 (0.209) | 0.344 (0.264) |
| thin sand | 0.252 (0.254) | 0.288 (0.271) | 0.380 (0.316) | 0.320 (0.280) | 0.601 (0.336) |

At 1 mm (6.7 million cells) `plain` needs 0.181 graded: the levels cost less on finer grids. Levels per cell beat blocks, and
runs of equal cells along z vectorize them anyway: 0.02 to 0.04 runs per cell at 2 mm.

**Rough speed** (1 thread, 2 mm, 832 000 cells, processor time, **other programs were running**):

| Step | plain: ns per cell and tick | per cell update | time over present | copper chill: over present |
|---|---:|---:|---:|---:|
| present | 28 | 28 | 1 | 1 |
| this kernel, all levels 0 | 16 | 16 | 0.58 | 0.62 |
| held | 4.1 | 23 | 0.15 | 0.024 |
| live | 4.4 | 25 | 0.16 | 0.027 |
| live, graded | 5.7 | 31 | 0.20 | 0.028 |

- The kernel is faster per update than the present one, with the same bits, because it keeps the half-cell resistance `d / k`
  of each cell and has no material lookup in the inner loop. The present step could take that over by itself.
- Metal and interface cells are in short runs and cost more than sand: hence 31 instead of 16 ns.
- Observers are not in these numbers. They see metal as often as today, so their share of a run grows.

**Memory** per cell: H, T, `d / k` and heat rate 32 B, level 1 B (only to build), runs and interfaces 8 B at 2 mm and 4 B at 1 mm. The
prototype holds this **besides** the two states of the caller (32 B). See the contract below.

## Accuracy

Errors against the **present solver with small steps** on the same grid (safety factor 0.05 for `plain`, 0.1 for the others, 0.25 for
`copper chill` and at 2 mm). "present" is the present solver at 0.5. Times in %, curves in K:

| Case | scheme | last solid | cell time: mean | p99 | max | gradient p99 | Niyama median / p99 | metal curves | sand, all times and first 10 s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| plain | present | 0.007 | -0.05 | 0.27 | 0.40 | 0.94 | 0.06 / 0.93 | 0.39 | 0.9 |
| | held | -0.079 | -0.30 | 1.37 | 2.06 | 0.88 | 0.11 / 0.98 | 2.62 | 8.0 |
| | live | 0.062 | 0.10 | 0.23 | 0.37 | 0.83 | 0.06 / 1.01 | 1.29 | 2.9 |
| | **live, graded** | 0.032 | -0.01 | 0.18 | 0.31 | 0.88 | 0.06 / 1.03 | 0.40 | 1.2 |
| | held, 1 fine layer | -0.041 | -0.13 | 0.43 | 0.69 | 1.00 | 0.10 / 1.00 | 1.39 | 1.6 |
| | held, 2 fine layers | -0.018 | -0.07 | 0.29 | 0.40 | 0.98 | 0.07 / 1.13 | 0.70 | 0.9 |
| chill | present | 0.006 | -0.05 | 0.35 | 0.43 | 1.05 | 0.06 / 1.05 | 0.87 | 0.8 |
| | held | -0.075 | -0.28 | 1.24 | 1.85 | 0.97 | 0.10 / 1.06 | 2.47 | 7.3 |
| | **live, graded** | 0.028 | -0.02 | 0.35 | 0.43 | 1.03 | 0.06 / 1.00 | 0.86 | 1.0 |
| copper chill | present | 0.000 | 0.00 | 0.03 | 0.03 | 0.08 | 0.01 / 0.09 | 0.08 | 0.1 |
| | held | -0.076 | -0.29 | 1.30 | 1.94 | 1.12 | 0.11 / 1.12 | 2.58 | 7.5 |
| | **live, graded** | 0.030 | -0.01 | 0.18 | 0.31 | 1.14 | 0.06 / 1.06 | 0.56 | 1.2 |
| sleeve, open top | present | 0.005 | -0.03 | 0.15 | 0.33 | 0.81 | 0.05 / 0.84 | 0.33 | 0.8 |
| | held | -0.006 | -0.22 | 0.87 | 1.93 | 0.74 | 0.09 / 0.89 | 2.33 | 7.9 |
| | **live, graded** | 0.022 | 0.00 | 0.10 | 0.25 | 0.75 | 0.04 / 0.86 | 0.39 | 1.1 |
| half | present | 0.006 | -0.04 | 0.24 | 0.35 | 0.84 | 0.06 / 0.87 | 0.35 | 0.8 |
| | **live, graded** | 0.031 | 0.00 | 0.15 | 0.27 | 0.77 | 0.05 / 0.92 | 0.44 | 1.1 |
| all | present | 0.006 | -0.04 | 0.35 | 0.43 | 1.03 | 0.05 / 0.91 | 0.83 | 0.8 |
| | **live, graded** | 0.021 | -0.02 | 0.35 | 0.43 | 1.02 | 0.05 / 0.93 | 0.82 | 1.0 |
| thin sand | present | 0.006 | -0.04 | 0.24 | 0.35 | 0.83 | 0.06 / 0.93 | 0.35 | 0.8 |
| | **live, graded** | 0.027 | 0.00 | 0.15 | 0.27 | 0.78 | 0.05 / 0.91 | 0.24 | 1.1 |
@TWO@

- In every run: heat balance open by at most 1e-15 of the latent heat **in every step**, no temperature outside the
  initial range, one isolated region as in the reference. In `plain` no cell melts again, as at present (not counted elsewhere).
- **Independent reference, plate** of 4 voxels of 4 mm with h = 800 (3000) W/(m2 K), against the one-dimensional solution on the same
  cells, so without the grid error. Last solidification: present -0.056 (-0.070) %, held -0.20 (-0.25) %, live, graded -0.004
  (-0.008) %. First sand cell, first 10 s: 2.0 (2.6) K, 7.9 (10.5) K, 2.5 (3.2) K.
- **The level of the sand beside the metal matters**, almost only in the first seconds: 8.0 K with `held`, 2.9 K with `live`, about 1 K
  with one or two fine layers or graded levels. For the solidification times `live` already repairs it.
- Results have the same bits for 1, 2 and 3 threads. With all levels 0 all bits are those of the present solver
  (3 cases, `checks`).

## Contract

Two ways were compared:

1. **The call is one step of the metal, the sand steps are pending inside** (prototyped, recommended).
2. **The call is a whole cycle** of `2^top` ticks, with a synchronous state at its end. The metal takes 8 steps inside it. The
   crossing times, the cooling rate for Niyama, the liquid regions and the thermocouples would all have to be recorded in
   C++, and every Python observer would see steps 8 times as long. That is a rewrite of the observers.

With way 1 the metal cells all have the same level, that of the most limited metal cell (this costs at most 0.3 % of the
work), and a call is `2^level` ticks. A chill with a smaller limit takes several ticks inside a call. What the caller sees:

| | Now | With local steps |
|---|---|---|
| Metal in `old`, `new` | every step | **the same**: every step, one linear piece; crossings, Niyama, regions unchanged |
| Sand, sleeve | every step | as of the **end of its last own step**, up to 7 calls old (15 at the outer sides) |
| Stored minus entered heat of `new` | rounding | off by up to 3e-3 of the latent heat between two cycles; rounding after `complete()` |
| Length of a call | safety factor * smallest limit | safety factor * limit of the metal (8 times longer with the copper-like chill) |
| Outer heat returned | of the step | the same, as of now |
| State | in the arrays of the caller | in the object; `old` is read in the first call only |

So the real `UpdateStep` needs four additions:

- `limit_s`: `solver.py` must take the length of a call from the step. The prototype replaces `step_limit` for a run.
- `complete(state)`: every cell as of now. It does not change the run. Needed for an output, for the state at the end, and
  at both ends of a step in which an output time falls. Its balance closes to rounding (`checks`).
- Cells to **watch**, given at the start: written as of now in every call. The thermocouples need it, otherwise their
  sand curves are stairs.
- The rule that `new` comes back as `old`. A call of another length is allowed: all cells are first brought to the present.

The warming of the outer mold cells can use the late values during the run and `complete()` at the end. The time step
record and the provenance need the length of the tick and the levels. `material_domain` and the results file do not change. A
restart from a file would have to store the pending heat, or begin at the end of a cycle.

For 100 million cells the caller must stop holding two full states: `old` and `new` for the metal only (6 %) and one buffer
for `complete()` when needed. Then about 38 B per cell remain instead of 64 plus the buffers.

## Dynamic levels, by counting only

Steps by the actual state: the longest step of each cell that cannot leave the range of the cells within 1 or 3 rings around
it, from its real enthalpy distance (latent heat included) and the conductivities in that range. Not below the static level,
at most 64 ticks. Mean over the run at 4 mm, work over the present:

| Case | static | solid metal only, 1 / 3 rings | all metal | all cells |
|---|---:|---:|---:|---:|
| plain | 0.177 | 0.162 / 0.169 | 0.140 / 0.159 | 0.070 / 0.094 |
| chill | 0.180 | 0.164 / 0.169 | 0.144 / 0.156 | 0.073 / 0.090 |
| thin sand | 0.252 | 0.215 / 0.232 | 0.161 / 0.207 | 0.104 / 0.156 |
| copper chill | 0.026 | 0.024 / 0.025 | 0.021 / 0.023 | the cap of 64 ticks hides it |

- **Solid metal alone gives 4 to 15 %.** In these thin walls nearly every metal cell has cold sand within 3 rings, and the rounding
  to a power of two takes the rest. Not worth it as levels.
- **All metal at once is worth it, and simpler.** The bounds of the metal go down to 300 K, where this alloy conducts best and stores
  least. While it freezes no metal cell comes near that. With the bounds over the temperatures that the metal has **now**, the metal
  limit is 3.1 times longer at the start, 2.0 at the end, 2.1 to 2.3 in the mean. By my estimate the work of `plain` falls from 0.18
  to about 0.13, and calls and observers by 2.2. **It would help the present solver and every other prototype too.** A way to keep the
  proof: assume a floor temperature for the metal, step, and repeat the step if a metal cell ended below it. Not tested; it depends
  on the alloy.
- **Sand gives up to a factor of 2**, where it is still cold and even. One ring is an upper bound: heat arrives during the step.
- The price: levels from the state, runs rebuilt during the run, and a new proof with a guard (a neighbor that warms has to
  wake the cell). I would not start with it. A fixed set "sand not yet reached by heat" is simpler.
- Cheaper without any state: whole-number ratios instead of powers of two (sand 11 ticks instead of 8) give 0.145 instead of 0.177.

## Where it fails or costs

- The gain is bounded by the metal: 6 % of the cells is 1/3 of the work. In a tight box (thin sand) it is 3.5 to 4, not 5.5.
- `held` is not good enough: a systematic -0.3 % in the cell times and 8 K in the first sand cell.
- Cubic cells only (prototype). Two or more alloys would need the metal level over all of them.
- Two passes over memory per tick, so it may scale worse than the present step on many threads. Not measured alone yet.

## Real code: size and risk

About 650 lines of C++ (the prototype has them, without the checks of its inputs), 150 to 250 in `solver.py` and `update_step.py`,
a NumPy reference with levels, and tests: random problems for the maximum principle, all levels 0 against the present bits,
`complete()`, threads, a call of another length. Results change, so `SOLVER_VERSION` rises and golden files need a human.
**Risk: medium.** The kernel is well covered by bit-for-bit tests; the risk is code that reads sand from `new` and expects it to
be current.

Found in the shared tools: `profile_run.own_limits_s` leaves out the outer faces, so the limits of cells at an open top are too
long there (the smallest limit of the seven cases is not affected). This prototype has its own version.

## Decisions for partner A

1. Is a change of the last solidification time by 0.02 to 0.03 %, and of single cells by up to 0.4 %, acceptable as a new version?
2. `live, graded` (first sand cell as today) or `live` (3 K there, 4 to 16 % less work)?
3. May `new` hold late sand between two steps, with `complete()` for whoever needs it, or must every state be whole?
4. Is the safety factor to stay 0.5 for all materials? Sand alone at 0.25 costs 0.29 instead of 0.18.

## Commands

```text
export SOLID_SPEED_SCRATCH=<a scratch directory>       # library and references are kept there
P="uv run --no-sync python tools/solid_speed/local_steps.py"
$P speed --voxel-mm 2 --threads 1 --cycles 20 --case plain --case "copper chill"   # final speed, alone; then --threads 4
$P checks; $P counts; $P counts --voxel-mm 2; $P random; $P plate; $P dynamic
$P accuracy --case plain; $P accuracy --case "thin sand" --reference 0.1           # and so on for the other cases
$P accuracy --voxel-mm 2 --case all --case plain --reference 0.25
```
