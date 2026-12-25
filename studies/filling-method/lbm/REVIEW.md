# Review of candidate B (free-surface lattice Boltzmann, D3Q19)

A second person's check of `solver.cpp`, `solver.py`, `study.py` and the claims in `NOTES.md`. All material values are
fictitious. No book value was used: every reference is a balance, a symmetry or a solution computed here. `n` = cells
across 12 mm (or the reference length of a case). "Disturbed": small irregularities were added to the starting velocity.

## 1. Result in short

1. **The scheme makes motion out of nothing.** In a full periodic box, without walls, surface or gravity, the
   kinetic energy of decaying vortices rises to 1.67 times its start (n=8, lattice speed 0.05). In a closed full
   duct without any drive a disturbance grows and does not die out. The notes do not mention this.
2. **The published duct friction holds only for a perfectly smooth start.** A disturbance of 1e-6 m/s takes the
   n=8 duct from f = 0.058 to about 0.9, by a zigzag from cell to cell and step to step, not by turbulence.
3. **"Rest is exact" is true only for the tested level.** With the surface below the middle of a cell the pool
   starts to move by itself and reaches 0.2 to 0.3 m/s.
4. **The 1.80 s of `sprue_plate` with slip walls is not a loss of head.** The metal poured equals the cavity after
   0.99 s (n=4) and 1.17 s (n=8), but 36 and 26 % of what was poured by the end left through the vent.
5. **A rising surface breaks up into a checkerboard** of full and empty cells, in every casting at n=8 (section 3f). It
   makes false front meetings and about a thousand false air pockets. The filling-order comparison averages it away.
6. The records repeat bit for bit, except one, and volume is conserved. The collision code does what the equations say.

## 2. Repeated numbers

Harness unchanged, one thread, tag `_check`, records kept outside the repository. 29 of 30 records (13 cases at
n=4 and 8; rest, slot, falling_block, column_collapse at n=16) have **bitwise the same history**.

| Quantity | Claimed | Repeated |
|---|---|---|
| Sections 6, 8: all at n=4, 8 except drain n=8; the four cases at n=16 | tables | identical |
| drain n=8: jet speed / exact | 0.843 | **0.870** |
| drain n=8: discharge coefficient | 0.823 | 0.817 |
| duct, C=0.1, n=4, 8, 16, smooth start: f | 0.227, 0.058, 0.017 | 0.227, 0.058, 0.0165 (n=16 at half the Mach number) |
| sprue_plate slip: last arrival, s | 1.80, 1.81 | cavity full after 1.80, 1.75 |
| plate_two_ingates near / far, m/s | n=4 0.356 / 0.542; n=8 0.348 / 0.548 | identical |
| castings: ns per open cell and step (section 11) | 90 to 224 | 90 to 188, load average about 3 |

Drain n=8 differs because the starting pressure depends in its last digits on the number of threads of the
linear algebra library: with 4 threads the author's first sample is met exactly, with 1 or 2 it is not. A
difference of 1e-15 at the start becomes 0.03 in the mean jet speed. Read this row as 0.84 to 0.87.

## 3. The five claims

### a. Friction in a full duct: numbers right, explanation half right

- Balance of forces: in the steady state wall stress x perimeter = push x area, so f = 2gD/U² is measured
  correctly. n=4 and 8 are steady; n=16 still accelerates with 4.6 % of the push after 2 s.
- The smooth flow is the solution of the Smagorinsky law nu + (C dx)²|S|. Solved separately on a
  48 x 48 cross-section: f = 0.220, 0.057, 0.015. Hence f ~ (C dx/D)², 4 times per halving.
- "Without limit" is wrong: the limit is laminar flow of the metal itself, U = 20.3 m/s and f = 0.0002 here.
- **This smooth flow is unstable.** The author's start is uniform along the duct and nothing breaks that:

| n | C | disturbance, m/s | f | mean speed, m/s |
|---|---|---|---|---|
| 4 | 0.1 | none / 0.3 | 0.227 / **3.57** | 0.65 / 0.16 |
| 8 | 0.1 | none / 1e-6 to 0.3 | 0.058 / **0.57 to 0.88** | 1.29 / 0.33 to 0.41 |
| 16 | 0.1 | none / 0.001 (1.5 s) / 0.3 | 0.0165 / **0.30 / 0.45** | 2.41 / 0.56 / 0.46 |
| 8 | 0.05 | none (notes) / 0.3 | 0.017 / **1.15** | 2.38 / 0.29 |

  It is not turbulence: neighbor cells along the duct move against each other (correlation -0.5 to -0.9) and
  single velocities change by about 1 m/s in **one step**. The wall function the notes propose does not address this.

### b. `sprue_plate` with slip walls: the head is not lost on the way

- Flow-weighted total head over the head of the basin stays near 1 (0.93 to 1.12) from the inlet to the first bend at n=8
  and is 0.86 to 1.09 at the ingate (n=4: 0.76 to 1.02 at the ingate).
- What is missing is **cross-section, not energy**: after the bend a fast stream runs beside slow metal. The mean speed at the
  gate is about 0.7 of the loss-free one: (ideal/actual)² is about 2 at n=8 and 1.4 to 2.2 at n=4.
- Sprue and runner alone, full from the start, slip walls: U / exact = 0.78, 0.66, 0.58 at n = 4, 8, 16. **The flow through a
  frictionless bend does not converge** on these grids. A straight duct is right: 0.996, 0.993 (n=4, 8).
- The end time is set by the vent:

| | n=4 | n=8 |
|---|---|---|
| Metal poured equals the cavity volume at | 0.99 s | 1.17 s |
| Part of the metal poured that has left through the vent when the cavity is full | 36 % | 26 % |
| Cavity full at | 1.80 s | 1.75 s |

  The inflow is thus near the 1.21 s estimate or faster; the grids differ by 18 %, not by 0.

### c. Drain: in part this implementation, in part the measure

- The core of the jet has the exact speed one hole width below the floor (0.97 at n=4, 1.00 at n=8). The harness
  takes the mean over all liquid in the layer; slow outer cells pull it down. The harness is not at fault.
- The rule `light_neighbors` causes part of it: switched off, the mean rises from 0.90 to 0.97 (n=4) and from 0.87 to 0.93
  (n=8), without cells at the speed cap. The rest does not improve with the grid; cause not found.
- A jet that leaves an inlet and falls freely (exact: U² = U0² + 2gz) has 1.14, 0.99, 0.91 of the exact mean speed after 6
  widths at n = 4, 8, 16; without the rule 1.00 at n=8 and 16.

### d. Wave: the loss is not "8 to 9 % on every grid"

- U-vessel, 3 mm amplitude, peaks in windows: 0.90, 0.90, **0.84** kept per period at n = 8, 16, 32. It gets worse.
- It grows with the amplitude (n=16): loss 7.7, 7.5, 9.7, 15 % for 0.75, 1.5, 3, 6 mm.
- A standing wave of 3 mm in a plain box without bends loses 10, 3.9, 3.5, 3.0, 2.7 % per period at n = 4, 8, 16, 24, 32. So at
  n >= 8 more than half of the loss comes with the bends of the U (inferred by comparison), the rest from surface and collision.
- Eddy viscosity has no effect on the box wave (0.965 for C = 0, 0.05, 0.1). `surface_correction=0` keeps only 0.84.

### e. Split between two ingates

Repeated bit for bit. The raw means include the time before both gates carry metal. While both run full (wet share above 0.99):

| n | window | near, m/s | far, m/s | near/(near+far) |
|---|---|---|---|---|
| 4 | 0.16 to 1.13 s | 0.374 | 0.623 | 0.375 |
| 8 | 0.32 to 1.12 s | 0.387 | 0.611 | 0.388 |

The 2 % is agreement between two grids, not accuracy. No independent value was derived here.

### f. Checkerboard on the rising surface (first seen in the study's pictures)

Measure: fill minus the mean of the lateral neighbors, near the surface; "anti" is its correlation between neighbors (-1 = checkerboard).
Published `plate` n=8: rms 0.4 to 0.7 of a cell and anti -0.76 to -0.95 from 10 to 80 % of the run.
**Which part makes it.** Box with slip walls filled evenly through its floor; exact: a flat rising plane. A perfectly flat start stays flat.
Level differences of 0.05 cell at the start grow. At n=8, at 0.02 m/s: rms 0.64, anti -0.92, five layers partly filled (ny=8).

| Changed | box, 0.02 m/s, ny=4: rms, anti | plate n=8 at half time: rms, anti, closed pockets |
|---|---|---|
| nothing | 0.37, -0.62 | 0.73, -0.95, 1051 |
| `aimed_excess=0` | 0.28, -0.36 | 0.40, -0.61, **5** |
| `light_neighbors=0` / `wet_links=0` | 0.36, -0.64 / 0.32, -0.54 | not run |
| `surface_correction=0` / `loose_spray=0` | 0.41, -0.72 / 0.41, -0.69 | not run |
| all surface rules off | 0.30, -0.39 | not run |
| viscosity 0.009 in lattice units | **0.02**, -0.65 | 0.59, -0.94, 327 |

- Two things act together. The trigger is the undamped motion of findings 1 to 3: with viscosity the box stays flat. The amplifier is
  `aimed_excess` (surplus of a full cell goes along the local normal): without it the plate loses the pockets even at metal viscosity.
  Filter of the gradient, link weights, the light-cell rule and a wider `fill_margin` (0.05) are not the cause; none removes it alone.
- Without `surface_correction` a resting checkerboard keeps its full height for 0.3 s: the populations do not feel the difference in fill
  (parity decoupling at the surface). With it the pattern levels in 0.1 s, until the growth of defect 3 takes over.
- **Belongs to:** the strong form to this implementation (`aimed_excess`). A weaker tendency (anti -0.4 to -0.6) stays with every rule off,
  so it comes from the scheme at this viscosity. No setting tested removes it in the plate.

**What it does to the answers** (published n=8 fields):

| | plate | plate_two_ingates | steps | sprue_plate | ring |
|---|---|---|---|---|---|
| spread of `settled_s` inside 2 x 2 x 2 cells, rms / ideal time | 3.2 % | 4.2 % | 3.5 % | 8.8 % | 7.7 % |
| of this, the part that alternates with x+y+z | 2.6 % | 2.7 % | 2.7 % | 7.5 % | 3.3 % |
| front meetings: groups, raw / after a 2 x 2 x 2 mean | 406 / 70 | 464 / 85 | 252 / 42 | 582 / 93 | 121 / 27 |
| closed pockets in the snapshot at 50 % | 1051 | 1060 | 421 | 1227 | 148 |

- The metal front is a zone several cells thick, not a surface. Films and pockets of a few cells in it are artifacts, so
  enclosed air **during** filling is unusable: 3,500 mm³ in `plate` at half time. Growth from n=4 (40 pockets) to n=8 (1051): no convergence.
- **The harness partly hides it.** Volume is exact; `compare` averages 2 x 2 x 2 fine cells, where an alternating part cancels exactly, so 2.8 %
  for `plate` does not contain it. The harness also shows it (meeting groups, `enclosed_air_m3` over time), but the notes blame splashes and
  report enclosed air only at the end.

## 4. Defects, with the input that shows each

| # | Input | Exact | Measured | Belongs to |
|---|---|---|---|---|
| 1 | Periodic full box 24 mm, n=8, vortices 0.5 m/s, noise 1e-3 | energy falls | rises from 0.34 to 0.41 of the start; lattice speed 0.05: up to 1.67 | **choice of 19 velocities** with this collision |
| 2 | Closed full duct, no drive, disturbance 0.3 m/s | dies out | slip n=8: cross speed 0.18 to 0.25 m/s for 2 s; stick n=8: grows from 0.03 to 0.10 | scheme at metal viscosity; no cure found |
| 3 | `rest(8, offset)` run for 4 s | no motion | offset 0.05: 0.2 m/s after 0.5 s; 0.25: 0.2 after 2 s; 0.5: 0.008 after 4 s; 0.6 to 0.95: 1e-14. n=16, 0.25: 0.2 after 0.5 s | implementation (surface formula) |
| 4 | Cube 20 mm, 0.15 s of free fall | speed gt | 1.00, 0.85, **0.71** of exact at n = 4, 8, 16; `light_neighbors=0`: 1.00, 1.00, 0.97 | implementation |
| 5 | Two ducts with a pressure inlet each, one closed at its end | open duct 1.0 m/s | 0.76 (both open: 1.00) | implementation, known weakness 7 |
| 6 | The same, second inlet facing another way | 1.0 | 0.58; the code keeps the direction of the last inlet only | implementation |
| 7 | Smoothly sloped surface at the start | a start | `ArithmeticError: starting pressure not found` (box wave n=16, 1.5 mm) | implementation |
| 8 | Wall of 1 cell (2 mm), stick, inlet 0.4 m/s, 80 mm long | about 700 Pa, laminar balance | 260,000 Pa, fill up to 3.3 | coarse grid, and velocity inlet into a compressible liquid |

On 1: an independent program, written from equations (10) to (16) and not from the code, gives the same energies to four digits
(0.9220, 0.8842, 0.9096, 1.6699, 1.1741). The same program with 27 velocities and otherwise equal rules
decays steadily (0.9220, 0.8842, 0.8259, 0.7730, 0.7248).
On 2: with walls, 27 velocities alone did **not** cure the zigzag (n=4 and 8, own program; its 27-velocity walls were not verified
separately). The step-to-step part is in the castings too: deep in the metal the velocity changes by 0.004 to 0.09 m/s rms in one
step but by only 0.0005 to 0.006 in two, at rms speeds of 0.3 to 0.9 m/s.
On 3: a viscosity of 0.01 in lattice units stops the growth, and so mostly does `surface_correction=0`, at the price of 1 to 10 %
pressure error. Four other surface formulas slowed or changed it but did not stop it.

**Passed:** closed full box (hydrostatic after damping), plug flow without gravity, cube moving at 0.5 to 2 m/s in three directions
(momentum within 4e-4, no dependence on speed), shear wave viscosity (+0.6 to +2.8 %, also with mean flow), straight frictionless duct,
volume balance with outflow, 1, 2 and 3 threads (same bits: plate, ring, drain at n=4). Tilted gravity: rms false speed 0.002 m/s at 45 degrees, 0.007 to 0.026 at 10 and 26.6 degrees.

## 5. Method or implementation

- **Implementation, repairable in principle:** 3 (no cure known), 4, 5, 6, 7, part of the drain, the strong checkerboard (3f).
- **Choice within the method:** 1. 27 velocities store 27/19 of the populations.
- **This scheme at metal viscosity on coarse grids:** 2. The viscosity is about 1e-4 in lattice units, where almost nothing damps short
  waves. Other collision rules were not tested, so this does not prove that no lattice Boltzmann method can do it.
  It does show that this one cannot, and that **stability of the full flow comes before a wall function**.

## 6. Corrections needed in NOTES.md

1. "Rest is exact": only for a level at or above mid-cell and for 0.5 s.
2. "The free fall converges": only over the 30 mm of the harness. Over 0.15 s the error grows with refinement.
3. Section 7, "without limit", "f depends on C dx only", "the flow stays smooth": only for a smooth start.
4. Section 7, "losses in the two bends are the likely reason" and "the filling time agrees between the grids": see 3b.
5. Section 6, drain 0.843: give 0.84 to 0.87. "The cause was not found": `light_neighbors` is one, as the notes' own sweep shows.
6. Section 6, "8 to 9 % per period on every grid", "the surface treatment is the likely cause": see 3d.
7. Section 10, the column under a closed lid "in an earlier version": the present version still hangs (n=4 and 8).
8. Section 9, "splashes make many false ones": most come from the checkerboard; five in six vanish in a 2 x 2 x 2 mean. Section 10,
   "can be found: pockets of a few cells": not with this surface.
9. Section 12: add growth of energy, the zigzag, the checkerboard, and the direction of the pressure inlet.

## 7. Not checked

- jet, u_oscillation, u_vessel and ring at n=16; symmetry runs; option sweep; section 9 (`compare`); lattice-speed table; memory; extrapolated cost.
- Duct with C = 0, and with C = 0.05 and a smooth start; the friction met inside a real casting at n=8; the 2-thread timing;
  the plate with `aimed_excess=0` beyond half time and the effect of that on other cases.
- The cause of the growth in 3, a cure for 2, whether 27 velocities keep the free-surface cases stable.
- True friction and bend loss: TODO(source). Uneven inflow: the case format has one inlet velocity.
