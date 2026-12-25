# Review of candidate C (quasi-static filling)

Checked on 2026-12-25, 01:07 to 01:33 UTC, by an author who did not write the code. The code was not
changed. Every material value is **fictitious**. One thread per run on 4 CPUs shared with other
studies (load 2.8 to 4.0). For about ten minutes two runs of this review overlapped by mistake; that
affects times only. The timing in "Cost" was made afterward, one run at a time.

> **State after this review:** defects 1, 2, 7 and 8 were repaired by the author and defect 9 now raises
> an error; see "Repaired and open" in `NOTES.md`. The text below describes the code *before* that.

> **In short**
>
> - The numbers of `NOTES.md` repeat: 96 of 96 records are equal in every digit, times excluded.
> - **Two bugs of the implementation were hidden by the tests.** Metal that lands on a core or a wall
>   exactly in the middle goes 3:1 up to 7:1 to one side, and the side depends on the direction of the grid
>   axes. `pools` can refuse metal for good while the mold is nearly empty, without a warning.
> - **The split of two ingates (near share 0.75) is not explained by missing inertia alone.** Without
>   inertia, a loss by velocity heads gives about 0.50 to 0.55. The rest comes from the chosen *linear* loss
>   that grows with the length of the way. The flow solvers (0.30 and 0.39) agree with a hand calculation.
> - **Method limit:** good for upright castings filled slowly. `u**2 / (2 g H)` (ingate speed `u`,
>   casting height `H`) sorted the errors; below about 0.2 upright castings were good, above 0.5 bad.

## 1. What was repeated

The harness was run unchanged, with its output sent to a scratch folder instead of a tag in `data/`.

| Set | Grids | Claimed | Repeated |
|---|---|---|---|
| 8 known cases, 5 castings, `combined` | 4, 8, 16 | records, tables | 39 of 39 identical |
| the same, `pools` | 4, 8, 16 | records | 39 of 39 identical |
| the same, `potential` | 4 | records, table | 13 of 13 identical |
| `ring`, `steps`, `potential` | 8 | last arrival 0.762, 1.532 s | identical |
| symmetry, `combined`: `u_vessel`, `ring`, `plate` | 4 | difference 0 | identical, 0 |
| `sprue_plate`, `loss_heads` 0.5 / 1 | 8 | 1.14 / 1.31 s | 1.140 / 1.309 s |
| `slot`, `loss_length=0` | 4, 8, 16 | mean +3.1, +0.8, +0.2 % | +3.13, +0.78, +0.20 % |
| arrival times against `vof`, `lbm` | 8 | five rows | all five equal |
| `quasistatic.check` | - | cascade, drops, pocket, passage | the lines compared are equal |

Times of 1000 calls of `advance` were 0.6 to 1.4 times those in the records for `combined` and `pools` (`plate` n=16: 4.2 s,
claimed 5.0 s) and 0.8 to 1.5 times for `potential`.

**Not run:** `potential` at n=8 other than `ring` and `steps`, and at n=16; symmetry of `pools` and
`potential`; the table of `front_head` 0.5, 2 and 4; `front_step_cells`, `tolerance`; the timing at n=32 except
`sprue_plate`; the growth of memory at n=24.

## 2. Defects

"Implementation" means: the method allows a right answer and the code misses it.

| # | Defect | Input and result | Belongs to |
|---|---|---|---|
| 1 | Metal that lands on an obstacle in the middle is not shared by symmetry | below | **implementation** |
| 2 | `pools` stops taking metal, silently | below | **implementation** |
| 3 | Split of ingates 3:1 toward the near one | section 3 | size: **implementation**; missing recovery: **method** |
| 4 | Two drops: all or nothing in `combined` | below | **method** as formulated |
| 5 | Filled from below or from above makes no difference | below | **method** |
| 6 | Front head: scale is a choice, depends on unrelated geometry | section 4 | **method** as formulated |
| 7 | Step under a given pressure depends on `end_time_s` | `sprue_plate` n=8, volume at 0.7 s: 0.817, 0.819, 0.840 of the cavity for `end_time_s` 2, 20, 200 s | implementation |
| 8 | Metal present at time 0 in a chamber that the inlet does not reach disappears | 8 cells at the start, `fill` sums to 0 | implementation |
| 9 | A tank with a drain ignores an inlet, silently | 10 cells should enter, 0 do | implementation; the notes state the limit, the code does not |

**Defect 1.** `Pools::leaf` walks to the neighbor with the lowest rank. Cells right under the inlet have
equal height *and* equal distance, so the cell number decides, and all metal that lands on the obstacle goes
to the lower index. Inlet 12 mm wide, obstacle in the middle, closed sides; by symmetry each side gets 0.5:

| Obstacle | Model | n = 4 | n = 8 | n = 16 |
|---|---|---|---|---|
| flat wall, 6 mm | `pools`, `combined` | 0.750 / 0.250 | 0.750 / 0.250 | 0.750 / 0.250 |
| round core, 36 mm | `pools`, `combined` | 0.500 / 0.500 | 0.875 / 0.125 | 0.813 / 0.188 |

On the mirrored grid the shares are exchanged. The symmetry test of the harness cannot see it, because
no casting there has metal falling on an obstacle. It concerns every casting poured from above over a core.
A repair looks simple: treat equal ranks as one shelf and leave it over all its rims.

**Defect 2.** `Pools::spill` looks for rims next to a full pool. When a shelf touches only cells
of the parent (`child_of` gives -1) and the pockets of the parent are joined to each other by another rim,
it finds no way and books the metal as `blocked`. `inflow_m3` leaves it out, so the volume balance stays
exact. Smallest drawn case (two streams meet on a shelf with two pockets; `I` inlet, `.` open):

    #####I#####
    #.........#
    #.#######.#      28 open cells. pools: 2 enter, then nothing for ever.
    #.#######.#                     combined: all 28 enter.
    #.#######.#
    #.........#
    ###.##.####

Random cavities (3 to 11 cells per side, 5 to 45 % solid): `pools` left 41 of 239 partly empty, `combined` 4 of
244. In 400 random castings made of 4 to 9 boxes it did not happen in either model. The code knows the
blocked volume; a warning costs nothing.

**Defect 4.** Runner above four equal pits, metal for a quarter of their volume: `pools` 0.25 each; `combined`
0.99, 0, 0, 0 (n = 4 and 8). Inlet above the middle of a table: equal; one cell off the middle at n=16 (0.75 mm):
everything to one side. The answer does not depend continuously on the geometry, so a finer grid does not help.

**Defect 5.** Chamber 48 x 12 x 96 mm fed low or high on its side: `pools` gives the same fill field at all
times (difference 0.000), `combined` differs by 0.008 on average. The difference that matters to a
foundry, quiet rise or falling metal, is not in the result.

**What held.** Hand answers met exactly by `pools`: three basins in a chain with rims at 4 and 3 cells (full
after 16, 25, 37 cells); two basins fed at once that merge; an inverted U; an outflow half way up; a one-cell
maze; a pocket without a vent. In the random cavities: fill never fell, `advance` in one or 37 calls
gave the same field (5e-14), surfaces were level (`pools`), fills stayed within 0 and 1. Slopes of 1:1, 1:4 and
1:10 as voxel stairs keep nothing in `pools`; in `combined` 0.4 to 6.5 % at n=4, halving with `dx`.

## 3. The split between two ingates, for all three methods

`plate_two_ingates`: runner, ingates and wall 12 x 12 mm, flow 1 m/s on one ingate area. Share means
near / (near + far). Late window: 0.4 to 0.97 of the fill time, when both gates run full and the plate is connected
above them. Only then both ingates have the same back pressure.

**By hand.** Let `a` be runner area over ingate area, `v1 + v2 = 1`, runner speeds `u1 = 1/a`, `u2 = v2/a`. Each
ingate is driven by the total head minus `K_f u**2 / 2g` in front of it, the way between them loses `R u2**2 / 2g`, the ingate
`K v**2 / 2g`:

    K_f u1**2 + K v1**2 = (R + K_f) u2**2 + K v2**2

For `a = 1`, `K = K_f = 1`, `R = 0` this is `v2**2 + 2 v2 - 2 = 0`, `v2 = sqrt(3) - 1`, near share **0.268**. For `K_f = 0`,
`R = 0` it is **0.5**: without recovery there is nothing that prefers either ingate. Near shares, `K = 1`:

| Runner / ingate | `K_f` | R = 0 | 0.2 | 0.5 | 1 |
|---|---|---|---|---|---|
| 1 | 1 | 0.268 | 0.297 | 0.333 | 0.382 |
| 1 | 0.5 | 0.354 | 0.383 | 0.419 | 0.465 |
| 1 | 0 | 0.500 | 0.523 | 0.551 | 0.586 |
| 2 | 1 | 0.417 | 0.425 | 0.435 | 0.450 |
| 2 | 0.5 | 0.456 | 0.463 | 0.472 | 0.487 |
| 2 | 0 | 0.500 | 0.506 | 0.515 | 0.528 |

A momentum balance along the runner, in which the metal of the branch takes its speed `u1` along, gives a rise of
pressure `rho u2 (u1 - u2)`. That is Bernoulli minus a loss `rho (u1 - u2)**2 / 2`; with it the first value becomes
`1 - 1/sqrt(2)` = 0.293. **`K`, `K_f` and `R` have no source here (TODO(source)); the ranges are examples. This checks
sign and size, not the value.** The corridor is no strict bound: it takes the same `K_f` at both ingates. If the
closed end gives the far one its whole head back, the near share can fall further, to 0 in the limit.

**Measured** (records of the study; a second casting with the runner 24 mm high, the same flow and ingates, run
2026-12-25 01:12 to 01:17 UTC, `vof/solver.cpp` md5 d0908e89, `lbm/solver.cpp` md5 2feae528):

| Method | Runner 12 mm, whole pour, n = 4 / 8 | both gates full, n = 4 / 8 | Runner 24 mm, both full, n = 4 / 8 |
|---|---|---|---|
| by hand, `K_f` 0 to 1, R 0 to 0.5 | - | 0.27 to 0.55 | 0.42 to 0.52 |
| `vof` | 0.244 / 0.295 | 0.246 / 0.300 | 0.411 / 0.411 |
| `lbm` | 0.398 / 0.389 | 0.385 / 0.388 | 0.443 / 0.451 |
| C `combined` | 0.747 / 0.750 | 0.747 / 0.750 (late 0.77) | 0.660 / 0.663 (late 0.68) |
| C `flow="path"` | 0.984 / 0.989 | 0.984 / 0.989 | 0.984 / not run |

- **Flow solvers: sign and size are plausible.** Both lie in the corridor at n=8 and move toward equal with the
  larger runner, as the hand model says. With R = 0.2, `vof` fits `K_f` near 1.0 and `lbm` near 0.5 in the first casting; the
  same values predict 0.43 and 0.46 in the second (measured 0.41 and 0.45). `vof` at n=4 (0.246) and with the large
  runner lies slightly below. Which of the two is closer to a real casting is open. With a runner 48 mm high
  (n=4) both end near equal: `vof` 0.49 to 0.50 once steady, `lbm` 0.48.
- **C is outside for every choice in the table.** With `K_f = 0` the hand model needs R = 8 velocity heads over
  six runner heights to get 0.75.
- **What makes it 3:1.** Not the front head: `pools` gives 0.738. Not the start: the share is highest late.
  It is `least_loss`: loss proportional to the flow and to the length of the way, so the runner counts as six
  squares in series with the far ingate. An independent solution of that equation gives 0.766 to 0.773 for
  the 12 mm runner and 0.67 to 0.68 for the 24 mm one. The solver thus does what the notes write; the law is the problem.
  `potential` has the same law and the same answer (0.75).
- **Method or implementation?** The share of the *velocity field* does not enter the filling at all in `pools` and
  `combined`; it is computed afterward. So a loss by velocity heads, or this small network with `K_f`, could replace it
  without touching the rest. Such a network would need `K` values with a source, and would not repair the meeting of fronts.

## 4. The front head

- **It converges.** Largest tilt at n = 4, 8, 16: `plate` 12.5, 12.6, 12.7 mm; `ring` 8.6, 8.7, 8.7 mm; `plate_two_ingates` 14.3,
  14.5, 14.6 mm.
- **It is not consistent as physics.** For the given flows `y_c` on a floor 12 mm wide is 15 to 24 mm, more than
  the 12 mm height of the runner. A critical depth needs a free surface; here the channel runs full. And because one
  `y_c` is spread over the *whole* way, the same flow on the same floor falls by 7.1, 3.7, 1.9 mm over the first 60 mm when
  the channel is 120, 240, 480 mm long. A real front does not know how long the mold is.
- **It makes some things worse.** Mean arrival error against `vof` at n=8, `pools` then `combined`: `plate` 0.039, 0.048; `steps`
  0.048, 0.069; `plate_two_ingates` 0.114, 0.116; better in `ring` 0.238, 0.216 and `sprue_plate` 0.685, 0.658. It also
  brings defect 4. In its favor: it hides defect 2 almost always, and it gives the ring a front.

## 5. Filling through the sprue

Balance by hand, `dt = dV / (a sqrt(2 g (H - z)))`, plate with sprue and runner: 0.860 s when the sprue fills first (the
value of `common/cases.py`), 0.884 s when metal stands in the sprue only as high as in the plate, as in C; 1.216 s with one
velocity head. C without the front head (`pools`) gives 0.862 s at n=16, with the sprue never quite full. **So 0.946 s is the
loss-free time plus about 10 % from the front head**, not a pure energy balance. `combined` is therefore not a lower bound
of the loss-free fill time; `pools` is close to it. One head gives 1.31 instead of 0.941 * sqrt(2) = 1.33 s, because the
tilt shrinks with the flow. Starting a column of 144 mm from rest costs about `2 L ln(2) / v` = 0.12 s more, so start-up alone
does not explain 1.8 s in `vof`: about 2.8 lost velocity heads would. The missing losses are a gap of the **input**, not of
the method.

## 6. Cost

| Casting | Open cells | Set-up and run to the end | One flow field | Peak memory |
|---|---|---|---|---|
| `plate` n=40 | 5.18 million | 7.2 s | 10, 19 s | 2.5 GB |
| `plate_two_ingates` n=39 | 5.40 million | 7.9 s | 11, 22 s | 2.8 GB |
| `ring` n=54 | 5.06 million | 16.6 s | 18, 29 s | 4.5 GB |
| `sprue_plate` n=32 | 2.98 million | 53 s (claimed 57 to 62) | 17, 23 s | 1.8 GB |

The claim of 9 to 15 s for 5 million cells holds within the scatter; it was an extrapolation and is now measured.
A flow field costs more than the filling. The claim for 20 million cells was not checked.

## 7. When is the order of filling good enough?

`S = u**2 / (2 g H)`: height to which the ingate stream could rise over the height of the casting. All inputs are known.
Mean arrival error over the fill time and rank correlation, n=4, against both flow solvers:

| Casting | u, m/s | S | C - `vof` | C - `lbm` | `lbm` - `vof` |
|---|---|---|---|---|---|
| `plate` | 0.25 | 0.03 | 0.022, 0.995 | 0.044, 0.985 | 0.043, 0.986 |
| `steps` | 0.25 | 0.04 | 0.030, 0.991 | 0.049, 0.980 | 0.049, 0.980 |
| `ring` | 0.15 | 0.09 | 0.090, 0.890 | 0.174, 0.729 | 0.197, 0.624 |
| `plate` | 0.5 | 0.13 | 0.057, 0.968 | 0.062, 0.965 | 0.047, 0.978 |
| `steps` | 0.5 | 0.17 | 0.068, 0.956 | 0.074, 0.954 | 0.052, 0.973 |
| `ring` | 0.25 | 0.26 | 0.130, 0.828 | 0.180, 0.682 | 0.217, 0.547 |
| `plate` | 1.0 | 0.52 | 0.263, 0.804 | 0.141, 0.827 | 0.253, 0.772 |
| `steps` | 1.0 | 0.69 | 0.268, 0.422 | 0.184, 0.712 | 0.149, 0.770 |
| `ring` | 0.5 | 1.04 | 0.197, 0.653 | 0.183, 0.679 | 0.223, 0.512 |
| `plate` | 1.5 | 1.17 | 0.398, 0.443 | 0.232, 0.539 | 0.324, 0.548 |

Upright, one ingate low in the wall, S up to about 0.2: C is about as close to the flow solvers as they are to each
other. From about 0.5 on it is not usable. The Froude number of the ingate alone does not sort them (`ring` at 0.43 is worse
than `steps` at 1.44); the height of the casting is needed. **The limits come from these ten runs on one coarse grid**, and
in the lying ring the flow solvers disagree so much that nothing is proved there. S says nothing about metal
falling from above, several ingates, or thin walls.

## 8. Corrections to `NOTES.md`

1. "Splits ... a model without inertia takes the shortest way": replace by section 3. Without inertia comes 0.5, not 0.75.
2. "The fill time under a given pressure, except as a lower bound": not for `combined`.
3. "`combined` gives a front for the same cost", and the default: state defect 4 and that `y_c` exceeds the channel height.
4. "Turned and mirrored grids: difference 0": true for three cases; false for metal falling on an obstacle.
5. The exact volume balance: it also does not show metal refused by the model (defect 2).

## 9. Not checked

The C++ of `potential` line by line (its known failure showed again: -0.69 of the metal on one side of the wall of defect 1,
n=4); gravity along other axes; periodic axes; `_find_throat` on other sprues; the claim for 20 million cells; how the repairs
suggested here behave, as none was tried; any real casting.
