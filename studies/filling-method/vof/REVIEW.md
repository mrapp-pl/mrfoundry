# Review of candidate A (volume of fluid with a pressure projection)

Independent check of `solver.cpp` (md5 d0908e89), `solver.py`, `study.py` and `NOTES.md`, made on 2026-12-25 on a machine
shared with other programs. All material values are fictitious. "Heads" are velocity heads `U**2 / 2g` of the mean speed in the
12 mm square section; `D` = 12 mm; `n` = cells per `D`. Test scripts are not in the repository; each finding names its input.

> **State after this review:** the author repaired the pressure inlet (item 1), reran `sprue_plate` and added a closing time
> for voids as an option (item 4); see "Repaired and open" in `NOTES.md`. The text below describes the code *before* that.

## 1. In short

1. **The pressure inlet takes one velocity head too many. Implementation, one missing rule.** In a straight frictionless
   duct the metal reaches 0.71 of the exact speed on every grid. `sprue_plate` is the only case of the study with this inlet, so all its
   numbers are wrong. Corrected, the flow there rises by 24 % (n = 4) and 17 % (n = 8).
2. **Friction in a duct is not predicted.** At metal viscosity it is the wall formula of the first cell and grows with `n`
   (section 5). Candidate B errs the other way, 0.227, 0.058, 0.017. **Method**, for both: a wall function is
   missing. In A the core adds no friction of its own: without wall friction the drive is lost nowhere.
3. **Walls at an angle to the grid brake strongly**, even without friction: 0.31 and 0.18 heads per `D` at 26.6 degrees for
   n = 4 and 8. **Method** (any voxel wall of stairs; B was not tested). At these grids this is more than friction and comparable to bends.
4. **Small voids close in 10 steps, not in a time. Implementation.** The speeds this causes grow as `1 / dt`; at small steps the
   collapsing column gains up to 3.4 times its energy. The result therefore has no limit for `dt -> 0`.
5. **Splash scatter is several percent of the metal, not "up to 1 %"**, and grows with the grid. **Method** (the flow itself is sensitive),
   made larger by the ad hoc rules. Global answers (filling times, gate shares) stand it; single places do not.
6. The rest holds: volume, rest, free fall, laminar friction, swinging column, surface without checkerboard, records.

**For the choice of the method:** items 1 and 4 can be repaired without touching the method. Items 2, 3 and 5 come with any
free-surface solver on voxels of this size.

## 2. What was repeated

The harness was run from a copy with the output elsewhere: all known cases and castings at n = 4 and 8, and `rest`, `slot`,
`falling_block`, `u_oscillation` at n = 16. **All 30 records are identical in every number except the wall clock** (steps, history, gates,
energies). Own code then read the tables of `NOTES.md` from the records.

| Claim | Claimed | Repeated |
|---|---|---|
| rest, slot, u_vessel, jet, drain, column_collapse, castings tables | as in NOTES | same to the last digit given (n = 16 of `jet`, `u_vessel`, `column_collapse`, `ring`: only read from the records) |
| falling_block, center and shape, n = 4, 8, 16 | 6e-4, 2e-5, 1e-6; 2.9e-2, 1.2e-3, 5.6e-5 | same |
| u_oscillation, loss per period, n = 4, 8, 16 | 4.7, 5.4, 6.0 % | 4.8, 5.4, 6.0 % |
| turned grids at 40 % (`ring`, `steps`, `plate`) | 1.2, 1.9, 4.8 % | same; `steps` only mirrored: 2.1 % |
| order of filling n = 4 to 8; largest volume error | 0.99, 0.92, 0.91, 0.90; 3.7e-12 | same |
| time per filled cell and step | 0.7 to 1.2 us | records give 0.51 (`plate` 4) to 1.40 (`ring` 16) |

## 3. Code against text

- Agrees: time staggering, momentum sum, limited slopes, wall distance `dx / 2`, volume correction, order of directions, stop
  of the pressure solution. All runs whose counter was read converged in every step.
- **Pressure inlet.** The text gives the inlet cell `p_inlet - rho v**2 / 2`, that is, the metal already moves there. But the face
  behind the inlet cell borders on a wall, `value()` returns speed 0 for it, and the momentum advection accelerates the metal
  from rest a second time. Loss: exactly `v**2 / 2`. See section 4.
- **Faces between two cells that are not OPEN** (kind `DEAD`) get a value once and are never reset, so their first value
  stays. This hid the first attempt to correct the inlet. No effect in other cases was looked for.
- The time step ignores acceleration by an inlet pressure; without gravity a full duct took one step per sample at first.
- Rules missing in "One step": distances to the surface are cut at 1.5 cells; the rear of a drop below 0.01 leaves at once (only
  under "What surprised me"). "Enclosed: no emptier neighbor" is in the code "no neighbor with `F <= 0.5`".

## 4. Pressure inlet (implementation)

Input: duct 6 D long, slip walls, full, no gravity, pressure inlet 700 Pa, outflow at the other end. Exact:
`u = U tanh(U t / 2L)`, `U = sqrt(2 dp / rho)`.

| Version | u / U at 0.4 s (exact 0.846) | u / U at 2 s (exact 1) |
|---|---|---|
| as delivered, n = 4 / 8 | 0.663 / 0.664 | 0.707 / 0.706 (n = 2: 0.707, n = 16: 0.705) |
| `static_head=1`, n = 4 / 8 | 0.838 / 0.841 | 0.999 / 0.998 |
| corrected copy, n = 4 | 0.839 | 1.000 |

The corrected copy treats the face behind the inlet cell as moving with the metal and resets `DEAD` faces in every step. In the
present code `static_head=1` gives the right total head, by two errors that cancel. NOTES says the opposite.

## 5. Friction in a full duct

12 mm square, periodic, 4 D long, drive 4 m/s2, viscosity 1e-6 m2/s, start 0.5 m/s as for candidate B, plus random speeds of up to
0.1 m/s. `f = 2 g D / U**2` with `g` less the remaining acceleration.

| n | B: U, f | A at 1.5 to 2 s: U, f | A at 5 to 7 s: U, f | `16 n u_wall / (U Re)`, last run |
|---|---|---|---|---|
| 4 | 0.65 m/s, 0.227 | 6.2 m/s, 0.0009 | 13.4 m/s, 0.0004 | 0.0004 |
| 8 | 1.29 m/s, 0.058 | 5.2 m/s, 0.0019 | 8.7 m/s, 0.0012 | 0.0012 |
| 16 | 2.38 m/s, 0.017 | 4.0 m/s, 0.0047 | not run | 0.0048 |

- The last column follows from the code: wall stress `rho nu u_wall / (dx / 2)`. With a flat profile `f = 16 n / Re`. It explains
  all of the friction. At 1 m/s it would be 0.005, 0.011, 0.021 for n = 4, 8, 16: proportional to `n`, no sign of settling.
- No run was fully steady. The metal reaches 5 to 13 m/s because almost nothing holds it back. Without the random speeds the flow stays smooth, f = 0.0008 to 0.0015.
- Smaller steps change nothing; plain upwind gives 0.0003 and 0.0008. With slip walls it accelerates by exactly 4.000 m/s2:
  numerical viscosity adds no wall friction.
- **Resolved viscosity is right.** At 1e-4 m2/s the mean speed exceeds the series solution (0.2024 m/s) by 22, 5.6 and 1.3 % at n = 4, 8,
  16 (order 2). Slots of 1, 2, 3 cells follow `1 + 2 / n**2`: 3.0, 1.5, 1.22 times the exact flow.

**A against B.** Neither can be trusted. A loses too little; B at coarse grids loses far more than A. For the 11 to 12 D
of `sprue_plate` A's friction is about 0.06 to 0.12 heads (n = 4, 8), small beside bend and jet. The true value needs a source (TODO(source)). A wall
function can be added in both.

## 6. Losses in `sprue_plate`

Head flux through sections, mean while the plate is 20 to 40 % full, in heads `U**2 / 2g`:

| Run | U in the sprue, m/s | lost at the inlet | friction, sprue | bend | not lost: jet and pressure |
|---|---|---|---|---|---|
| as delivered, n = 4 | 0.92 | **1.01** | 0.04 | 0.40 | 1.68 |
| as delivered, slip, n = 4 | 0.93 | **1.00** | 0.00 | 0.39 | 1.67 |
| as delivered, slip, n = 8 | 0.85 | **1.00** | 0.01 | 0.29 | 2.39 |
| corrected, n = 4 | 1.15 | 0.01 | 0.03 | 0.39 | 1.60 |
| corrected, n = 8 | 0.91 | 0.01 | 0.08 | 0.34 | 2.77 |

The basin lies 11 D above the floor. The claim "three heads: one the jet, two in the bends" is wrong. One is the inlet defect, 0.3 to 0.4 are dissipated in the
**one** bend before the ingate, the rest is still in the metal. As delivered, the flow is 0.93 and 0.78 m/s at n = 4 and 8.

**Scheme or separation?** Sprue and runner alone, full at the start, open end instead of the plate, slip walls, corrected inlet:

| n | U, m/s | dissipated in the bend | metal in the runner section | total head / `U**2 / 2g` |
|---|---|---|---|---|
| 4 | 1.18 | 0.39 | 1.00 | 1.82 |
| 8 | 1.01 | 0.32 | 0.75 | 2.48 |
| 16 | 0.90 | 0.17 | 0.59 | 3.09 |

- Dissipation falls with the grid (half the step: 0.36 at n = 4; plain upwind: 0.64 and 0.57 at n = 4, 8). What throttles the flow at n = 8 and 16 is a **plausible separation**: the metal leaves the inner edge
  and runs as a narrower jet below an empty space. Speed in that jet at n = 16 is 1.53 m/s, near the limit of 1.59.
- At n = 4 the metal stays attached, sucked to the wall (-74 mm of metal). **The grids show two different flows**, so 4 cells are too few, and U has not settled at 16.
- The empty space has pressure 0, that is, perfect venting. In a tight runner this may differ. Belongs to the **method** (no air).
- Known answer for dissipation: a sudden widening (slip, 3D, area 1 : 4) must lose `(1 - A1/A2)**2` = 0.56 heads; measured 12 D
  behind it 0.33 (n = 4) and 0.54 (n = 8). Flat, 1 : 2: 0.21 and 0.20 for 0.25. So at 8 cells the size of a separation loss is right to
  about 5 to 20 %.
- **Time to 95 % full is a poor measure here**: metal shoots out of the vent. As delivered, 24 % (n = 4) and 2 % (n = 8) of the inflow
  was lost at that moment. Corrected: 80 % full at 1.23 and 1.26 s, 95 % at 2.21 and 1.70 s, 27 % lost at n = 8.

**Oblique walls.** Same duct as in section 4, turned against the grid, slip walls, corrected inlet; exact loss 0. Difference between
lengths of 12 D and 6 D, per D: 0 degrees below 0.002; 26.6 degrees 0.31 (n = 4) and 0.18 (n = 8). Over 6 D including the
entry, n = 16: 0.52 heads (n = 4, 8: 1.6, 0.93). At 45 degrees 2.5 and 0.51 heads (n = 4, 8), and n = 4 needed 78,000 steps for 2 s (cause not found). A block of
liquid on a 26.6 degree slip slope slides 0.81, 0.87, 0.91 of the exact way (n = 4, 8, 16), on a flat wall with turned gravity 1.00 to 1.01.

## 7. Ad hoc rules

Changed one at a time: `DROP_END` 0.002 and 0.05; `void_steps` 2 and 50; excess of overfull cells released to a fifth or not at all; one pass
of step 9 instead of 8; `capped_fill` 0.5 and 0.99. Beside them harmless changes: `cfl` 0.39, 0.395, 0.41 and `tolerance` 1e-8.
Order = rank correlation of `settled_s` with the default run.

| Case | Answer | default | rules changed | harmless changes |
|---|---|---|---|---|
| plate 4 | order | 1 | 0.998 to 1.000 | 0.992 to 1.000 |
| plate_two_ingates 4 | order | 1 | 0.947 to 1.000 | 0.956 to 0.983 |
| | near share, whole pour | 0.253 | 0.234 to 0.253 | 0.240 to 0.253 |
| | 95 % full, s | 1.070 | 1.047 to 1.078 | 1.057 to 1.076 |
| plate_two_ingates 8 (`DROP_END`, overfull only) | order | 1 | 0.943 to 0.956 | not run |
| | near share | 0.306 | 0.296 to 0.300 | not run |
| sprue_plate 4 | order | 1 | 0.952 to 0.969 | 0.944 to 0.955 |
| | 95 % full, s | 1.62 | 1.49 to 1.78 | 1.49 to 1.58 |

**The rules do not decide the answers**: a factor of 5 acts like a change of the step by 2 %. The step from n = 4 to 8
(share 0.25 to 0.30) is larger. The sampling interval also counts: the record of `sprue_plate` 4 gives 1.82 s, sampled half as often 1.62 s.

**The void rule is wrong in kind.** Input: `column_collapse`, n = 4, 16,000 equal steps (`cfl` 0.05, `wave_factor` 0.025). Energy growth
over the start energy by `void_steps`: 10: 3.41; 20: 0.64; 80: 0.059; 320: 0.028. At n = 8: 0.84, 0.20, 0.010, 0.010. A void
must close in a time, for example a fall time over one cell. **Implementation.** That voids must close by a rule at all, because no
air is calculated, belongs to the **method**.
A full closed box whose top layer holds 0.97 spreads the missing volume over all cells and shows a bottom pressure of -5e8 mm of metal.

## 8. Cost

`plate`, one thread, 3 programs on 4 processors:

| | n = 4 | n = 8 | n = 16 |
|---|---|---|---|
| iterations per step, 10 / 20 / 30 % full | 9 / 13 / 16 | 13 / 15 / 22 | 20 / 27 / 42 |
| same, 50 % full | 22 | 34 | 60 |
| us per filled cell and step, 50 % full | 0.51 | 0.92 | 1.3 |

- Doubling n from 8 to 16 gives 1.6 to 1.9 times the iterations, an exponent of 0.6 to 0.9; NOTES used 2/3. At n = 16 a cell and iteration
  takes 0.009 to 0.019 us (n = 4: 0.008), the rest 0.5 to 0.8 us instead of 0.45. Load and memory access are not separated.
- With the measured n = 16 values 5 million cells need 1.7 to 2.9 us per filled cell and step, so **15 to 49 h** instead of 18 to 33 h for
  13,000 to 24,000 steps. The claim has the right size, rather too low. Extrapolated, not measured.
- Threads: 2 or 4 gave a factor of only 1.0 to 1.2 on the loaded machine; iterations rise from 18 to 23 and 30 (`plate_two_ingates` 4). The
  picture changes: 1.6 to 2.3 % of the metal there, 7 % in `ring` 8. **Implementation** (blocks per thread), amplified by the splash.

## 9. Other claims

- **c. u_oscillation: confirmed, the size is not.** Loss follows amplitude over a factor of 8 (n = 8: 10.0, 5.4, 2.6, 1.2 % for 1/2 to 1/16)
  and falls to 1.9 % in a vessel 3 times as long, as `(4/3) zeta A / L` demands. The surface is innocent: a standing wave in a deep box without corners loses at most 0.7 % per period (1 cell or less of
  amplitude at 16 cells per half wave), below 0.1 % at 64, period right to 0.1 % at small amplitude. But `zeta` is 1.2, 1.35, 1.5, 2.3 at n = 4, 8, 16, 32 and amplitude D/4: it
  does not settle. A round bend of voxel stairs loses as much as the sharp one (`zeta` 1.9, 1.5, 1.2 at n = 8, 16, 32).
- **d. drain: cause partly right.** The whole deficit arises at the upper edge of the hole: 8 % (n = 4) and 10 % (n = 8) of the depth, above
  it nothing, below it no more. The jet is as slow with a floor of 1/8 D (0.957) as with 1 D (0.948); only `C` changes (0.88 to 0.94). Halving the step changes nothing. A falling jet without an edge has the exact speed within 4 % (n = 4) and 1.4 % (n = 8).
  Loss at the edge: scheme (**method**); missing detachment: rule for cells at a wall, open.
- **e. energy growth: real, not a lag.** With the velocity brought to the time of the fill, `column_collapse` still gains 2.9, 1.0 and 0.4 %
  (raw 3.0, 1.1, 0.5). `falling_block` gains 1.2, 0.9 and 0.1 % (raw 1.5, 1.4, 0.2) when every step is looked at; the 5 times coarser records show 0.4, 0.06, 0.
- **f. turned grids: the order of the directions is the cause, and harmless.** If the order is turned with the grid, `plate` 4 differs by 0.02 %
  instead of 5.9 % and `ring` 4 by 0 instead of 0.9 %. The size is that of a harmless change: `cfl` 0.39 gives 1.9 % (`plate` 4), 1.2 % (`ring` 4), 3.0 % (`steps`
  4), 2.5 % (`plate` 8), **9.4 % (`ring` 8)**; tolerance 1e-9 gives 5.1 % in `ring` 8, whose own mirror image differs by 6.5 %. Not a defect of the splitting.
- **Even filling from below** (box 4 D, inlet over the whole floor, 0.05 and 0.5 m/s): **no checkerboard**. Largest error of the time at which a cell
  is reached, in cells of rise: slip walls below 1e-4 (n = 4) and 0.006 (n = 8); sticking walls 0.04 (n = 4) and 0.17 (n = 8), next to the walls. That is at most 0.5 % of the
  filling time. Checkerboard part of the times: 1e-4 cells or less.
- **Rest.** 60 s: 2e-5 m/s, no drift. Two levels beside a wall of 1 cell: no leak. With gravity tilted by 10 to 45 degrees the pool never comes to
  rest within 2 s: 1 to 2.5 cm/s at single cells, up to 0.5 cm/s in the mean. NOTES tested only levels along the grid.
- **Moving block** without gravity, oblique, 30 edges of way: 59, 20, 13 % of the volume misplaced at n = 4, 8, 16; speed exact. Thin streams are
  carried badly. **Method** (split planes), usual smearing.
- Equal pressure at two inlets: no flow. Jet into a full box: inflow = outflow to 1e-15. Plates of 1 and 2 cells fill to 98 %.

## 10. Method or implementation

| Defect | Belongs to |
|---|---|
| one head too many at a pressure inlet; `DEAD` faces never reset | implementation, corrected in a copy with 3 lines |
| voids close per step, energy grows as steps shrink | implementation of a rule the method needs |
| result depends on the number of threads; iterations grow with the grid | implementation (preconditioner) |
| friction of a duct; losses at n = 4 | method without a wall function; needs one, as B does |
| oblique and round walls brake | method (voxel stairs); cut cells would be a different method |
| metal attached at n = 4 but not at 8 and 16; air, suction, exact picture of a splash | method |

## 11. Corrections to `NOTES.md`

1. "Three velocity heads, one the jet itself and two in the sharp bends": replace by section 6. All rows of `sprue_plate` must be run again after the correction,
   as must the tuning table (`static_head`) and "speed at an ingate, pressure given".
2. "Read as a static pressure, the energy limit would no longer hold": wrong for the present code.
3. "A tiny change changes the splash by up to 1 % of the metal": up to 9 %.
4. `zeta` "about 1.2": 1.2 at n = 4, 1.5 at n = 16, 2.3 at n = 32.
5. Energy: the growth is not the record; `falling_block` grows too. Wall friction: add `f = 16 n / Re`.
6. `void_steps`: state that it breaks convergence in time. Time per filled cell: 0.5 to 1.4 us. 5 million cells: 15 to 49 h.

## 12. Not checked

- n = 16 of any casting, `drain`, `jet`, `u_vessel`, `column_collapse` was not run again; `plate` 16 ran only to half full.
- Duct at n = 16 until steady; the elbow with sticking walls at n = 16; corrected `sprue_plate` with slip walls at n = 8. Harmless changes and `void_steps` in `plate_two_ingates` at n = 8.
- Tilted rest beyond 2 s, a scan of `DEAD` faces at outflows, speed on a free machine, any comparison with a measurement or a book.
