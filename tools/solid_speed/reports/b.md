# (b) Local time steps

> **Corrected by [review-b.md](review-b.md).** The speeds below compare with the native step before
> #2662. Against the new one the gain is about 1.5 times in ordinary castings and 10 times with a
> copper chill. The physics was confirmed.

Every cell steps by its own limit, rounded down to a power of two of the smallest one. All materials are fictitious
(`cases.py`). Code: `tools/solid_speed/local_steps.{py,cpp}`, with the derivation in the docstring of `local_steps.py`.

**In short.** It works. The recommended variant needs 0.19 to 0.21 of the cell updates of the present step (0.03 with a
copper-like chill, 0.29 in a tight box). The heat balance closes to rounding, the maximum principle holds with the present
step limits, and the time errors are of the size of those of the present solver at its default safety factor. Metal is seen
in every step as today; sand is not.

## Method

- A **tick** is the safety factor times the smallest limit. A cell of level `l` steps with `2^l` ticks. The levels follow
  from the bounds of the step limit: from the problem alone, never from the state, the threads or a block.
- A **face belongs to its finer cell** and is computed once in each step of that cell. The finer cell takes the heat at
  once, the coarser one collects the same number.
- **What the coarser cell shows** to the finer one during its step: `held`, its temperature at the start of its step, or
  `live`, that of its enthalpy so far (collected heat plus the elapsed share of its other faces). `live` finds the
  temperature of 1.3 to 3.2 % of the cells again per tick (6 % in thin sand).
- **`graded`:** the levels of two neighbors differ by one at most. Sand beside metal takes 2, 4, then 8 ticks.
- **Recommended: `live, graded`.** `live` alone needs 4 to 16 % fewer updates; only the first sand cells are worse.

**Maximum principle** (proof in the docstring). It holds for `held` and `live` if each cell keeps its **own** limit, for any
levels of the neighbors: a coarser cell sums `dt_j * K_j` over the short steps, and these add up to its own step. The proof
needs that a cell shows a temperature it **had** during its step. One **predicted** from its last step breaks it.
Tested on 300 random problems (blocks of alloy, sand, chill and empty cells; random tables, contacts, start temperatures and
levels up to the own limit): with `held` and `live` at 0.5 and 1.0 of the own limit no cell left the range of its neighbors. At 1.2
of it 12 runs left their table; `predicted` left the range in 52 runs, by up to 85 K. The balance stayed within 2e-14 throughout.
**Swinging:** the least eigenvalue of a cycle on 300 random networks with constant properties is -0.0004 for `live` and -0.12 for
`held` at a factor of 0.5 (the present scheme: not below 0), and no mode grows.

## Cost

Cell updates over those of the present step at 4 mm (in brackets 2 mm), from `counts`:

| Case | live or held | graded | 2 fine layers | levels per block of 4 | of 8 |
|---|---:|---:|---:|---:|---:|
| plain, half | 0.177 (0.178) | 0.191 (0.185) | 0.229 (0.203) | 0.234 (0.189) | 0.29 to 0.30 (0.234) |
| copper chill | 0.026 (0.026) | 0.031 (0.028) | 0.032 (0.029) | 0.043 (0.028) | 0.091 (0.043) |
| sleeve and open top | 0.189 (0.190) | 0.207 (0.199) | 0.252 (0.221) | 0.256 (0.204) | 0.304 (0.256) |
| chill | 0.180 (0.181) | 0.195 (0.189) | 0.231 (0.206) | 0.240 (0.193) | 0.315 (0.240) |
| all | 0.193 (0.194) | 0.211 (0.203) | 0.254 (0.224) | 0.264 (0.209) | 0.344 (0.264) |
| thin sand | 0.252 (0.254) | 0.288 (0.271) | 0.380 (0.316) | 0.320 (0.280) | 0.601 (0.336) |

`plain` at 1 mm needs 0.181 graded. Levels per cell beat blocks: runs of equal cells along z vectorize them, 0.04 per cell at 2 mm.

**Rough speed** of the step alone (2 mm, 832 000 cells, 1 thread, processor time, **other programs were running**):

| Step | plain: ns per cell and tick | ns per cell update | over present | copper chill: over present |
|---|---:|---:|---:|---:|
| present | 28 | 28 | 1 | 1 |
| this kernel, all levels 0 | 16 | 16 | 0.58 to 0.61 | 0.55 |
| live | 4.4 | 25 | 0.16 | 0.023 |
| live, graded | 5.7 | 31 | 0.20 to 0.21 | 0.034 |

With all levels 0 the kernel gives the bits of the present step and is faster, because it keeps `d / k` of each cell and looks up
no material in the inner loop. The present step could take that over. Metal and interface cells lie in short runs and cost more.
**Memory** per cell: 32 B (H, T, `d / k`, heat rate), plus runs and interfaces, about 8 B at 2 mm and 4 B at 1 mm. The prototype
holds this besides the two states of the caller (32 B).

## Accuracy

Errors against the **present solver with small steps** on the same grid (safety factor 0.05 for `plain`, 0.1 for the others, 0.25
for `copper chill` and at 2 mm, which hides part of the error of "present"). Times in %, curves in K. The sand column is the
largest error of the three sand thermocouples; it falls in the first 10 s. Not shown:
`half` is like `plain`, `all` at 4 mm like `chill`. "present" is at most as in `chill` everywhere, and a tenth of it with
`copper chill`, where all cells now take 8.5 times shorter steps than the metal needs.

| Case | Scheme | Last solid | Cell time: mean | p99 | max | Gradient p99 | Niyama median / p99 | Metal | Sand |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| plain | present | 0.007 | -0.05 | 0.27 | 0.40 | 0.94 | 0.06 / 0.93 | 0.39 | 0.9 |
| | held | -0.079 | -0.30 | 1.37 | 2.06 | 0.88 | 0.11 / 0.98 | 2.62 | 8.0 |
| | live | 0.062 | 0.10 | 0.23 | 0.37 | 0.83 | 0.06 / 1.01 | 1.29 | 2.9 |
| | **live, graded** | 0.032 | -0.01 | 0.18 | 0.31 | 0.88 | 0.06 / 1.03 | 0.40 | 1.2 |
| chill | present | 0.006 | -0.05 | 0.35 | 0.43 | 1.05 | 0.06 / 1.05 | 0.87 | 0.8 |
| | live, graded | 0.028 | -0.02 | 0.35 | 0.43 | 1.03 | 0.06 / 1.00 | 0.86 | 1.0 |
| copper chill | live, graded | 0.030 | -0.01 | 0.18 | 0.31 | 1.14 | 0.06 / 1.06 | 0.56 | 1.2 |
| sleeve, open top | live, graded | 0.022 | 0.00 | 0.10 | 0.25 | 0.75 | 0.04 / 0.86 | 0.39 | 1.1 |
| thin sand | live, graded | 0.027 | 0.00 | 0.15 | 0.27 | 0.78 | 0.05 / 0.91 | 0.24 | 1.1 |
| plain, 2 mm | present | 0.001 | -0.01 | 0.05 | 0.12 | 0.09 | 0.01 / 0.11 | 0.12 | 0.4 |
| | live, graded | 0.012 | 0.02 | 0.06 | 0.17 | 0.08 | 0.01 / 0.09 | 0.33 | 0.6 |
| all, 2 mm | held | -0.001 | -0.06 | 0.40 | 0.76 | 0.20 | 0.02 / 0.33 | 0.50 | 12.4 |
| | live, graded | 0.008 | 0.01 | 0.07 | 0.17 | 0.15 | 0.01 / 0.19 | 0.19 | 0.6 |

- In every run and every step the balance is open by at most 1e-15 of the latent heat and no temperature is outside the initial
  range. One isolated region each, as the reference. In `plain` and `all` no cell melts again, as at
  present. 1, 2 and 3 threads give the same bits.
- **Plate against the one-dimensional solution on the same cells** (4 voxels of 4 mm, h = 800 / 3000 W/(m2 K)), so only the time
  error: last solid -0.06 / -0.07 % at present, -0.20 / -0.25 % `held`, -0.004 / -0.008 % `live, graded`. First sand cell: 2.0 / 2.6 K,
  7.9 / 10.5 K, 2.5 / 3.2 K.
- **The level of the sand beside the metal matters** for the first seconds in that sand: 8 to 12 K with `held`,
  3 K with `live`, 1 K with graded levels or fine layers. `held` also makes cell times 0.3 % too short: not good enough.

## Contract

1. **A call is one step of the metal; the heat of the sand is pending inside** (prototyped, recommended).
2. A call is a whole cycle with a synchronous state at its end. The metal takes 8 steps inside, so crossings, Niyama, liquid
   regions and thermocouples would have to be recorded in C++: a rewrite of all observers.

All metal cells get the level of the most limited one (costs at most 0.3 % of the work). A chill with a smaller limit takes several
ticks inside a call. What the caller sees:

| | Now | With local steps |
|---|---|---|
| Metal in `old`, `new` | every step | **the same**, one linear piece per call; crossings, Niyama, regions unchanged |
| Sand, sleeve | every step | as of the **end of its last own step**, up to 7 calls old (15 at a few outer faces) |
| Stored minus entered heat | rounding | up to 3e-3 of the latent heat between two cycles; rounding after `complete()` |
| Length of a call | from the smallest limit | from the limit of the metal: 8 times longer with the copper-like chill |
| State | arrays of the caller | in the object; `old` is read in the first call only |

`UpdateStep` needs: **`limit_s`**, from which `solver.py` takes the length of a call (the prototype replaces `step_limit`);
**`complete(state)`**, every cell as of now, without changing the run, for outputs (at both ends of a step with an output time) and
the end; **cells to watch**, written as of now in every call, because sand curves would be stairs; and the rule that `new` comes
back as `old`. A call of another length works: all cells are first brought to the present. The provenance needs tick and levels.
`material_domain` and the results file do not change. For 100 million cells the caller must hold `old` and `new` for the metal
only; about 38 B per cell remain, plus a buffer for `complete()`.
**Real code, a guess:** 700 lines of C++, 150 to 250 in `solver.py` and `update_step.py`, a NumPy reference with levels, tests like
`checks` and `random`. `SOLVER_VERSION` rises. Risk: medium, mostly code that reads sand from `new` and expects it to be current.

## Dynamic levels, by counting only

The longest step of each cell that cannot leave the range of the cells within 1 / 3 rings, from its enthalpy (latent heat included)
and the conductivities in that range, at most 64 ticks. Mean work over a run at 4 mm:

| Case | static | solid metal only | all metal | all cells |
|---|---:|---:|---:|---:|
| plain | 0.177 | 0.162 / 0.169 | 0.140 / 0.159 | 0.070 / 0.094 |
| thin sand | 0.252 | 0.215 / 0.232 | 0.161 / 0.207 | 0.104 / 0.156 |

- **Better first: one longer step for all metal.** The bounds of the metal go down to 300 K, where this alloy conducts best and
  stores least, but no metal got near that while it froze. With the bounds from the coldest metal cell **now**, its limit is 3.1 times
  longer at the start and 2.0 at the end. I estimate 0.13 instead of 0.18 for `plain` and 2.2 times fewer calls. **The present
  solver and the other prototypes could use it too.** For the proof: assume a floor temperature, step, and repeat the step if
  a metal cell ended below it. Not tested; it depends on the alloy.
- Sand could save up to half of all work while it is cold and even, but needs levels from the state and a guard. Sand at 11 ticks
  instead of 8 needs no state and gives 0.145 instead of 0.177 (before grading).

## Decisions for partner A, limits, commands

1. Is a change of the last solidification time by about 0.03 % (0.01 % at 2 mm) and of single cells by up to 0.4 % acceptable as a new version?
2. `live, graded`, or `live` with 3 K in the first sand cell and 4 to 16 % fewer updates?
3. May `new` hold late sand between two steps, with `complete()` for whoever needs it?

Prototype: cubic cells, one alloy. Defect in a shared tool: `profile_run.own_limits_s` leaves out the outer faces (harmless here).

```text
export SOLID_SPEED_SCRATCH=<a scratch directory>; P="uv run --no-sync python tools/solid_speed/local_steps.py"
$P speed --voxel-mm 2 --threads 1 --cycles 20 --case plain --case "copper chill"   # alone; then --threads 4
$P checks; $P counts --voxel-mm 2; $P random; $P plate; $P dynamic; $P accuracy --case half --reference 0.1
```
