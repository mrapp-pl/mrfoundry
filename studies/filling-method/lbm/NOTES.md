# Candidate B: free-surface lattice Boltzmann method (D3Q19)

A prototype that fills a mold with liquid metal by moving populations of particles over a cubic
grid. This file explains the equations, the scheme, every tuning number, what was measured and
what must not be trusted. It can be read without any other text of the study.

> **Read `REVIEW.md` first.** An independent review found that this scheme makes motion out of nothing and
> that its rising surface breaks up into a checkerboard of full and empty cells. The study therefore
> does not recommend this prototype. These statements below are **wrong or too strong**; the text
> was left as its author wrote it, except for section 1:
>
> 1. "Rest is exact" (sections 1 and 6): only for a level at or above the middle of a cell and for 0.5 s.
> 2. "The free fall converges": only over the 30 mm of the case. Over 0.15 s the error grows with refinement.
> 3. Section 7: "without limit", "f depends on C dx only", "the flow stays smooth" hold only for a
>    perfectly smooth start. A disturbance of 1e-6 m/s takes the n=8 duct from f = 0.058 to about 0.9.
>    A wall function would not cure that.
> 4. Section 7, `sprue_plate` with slip walls: the head is not lost in the bends. The equal 1.80 s of the two
>    grids is a coincidence; a part of the metal leaves through the vent.
> 5. Section 6, drain at n=8: 0.84 to 0.87 instead of 0.843. `light_neighbors` is one of the causes.
> 6. Section 6, the wave loses "8 to 9 % on every grid": 10, 10 and 16 % at n = 8, 16, 32 in the review.
> 7. Section 10: a column under a closed lid still hangs in the present version.
> 8. Sections 9 and 10: most false front meetings come from the checkerboard, not from splashes, and
>    enclosed air during filling cannot be used.
> 9. Section 12 lacks the growth of energy, the zigzag in full ducts, the checkerboard, and the direction of
>    the pressure inlet.

**All material values are fictitious** (density 7000 kg/m³, viscosity 1e-6 m²/s, gravity 10 m/s²).
Names of methods that need a reference are marked TODO(source); no book or paper is cited, and no
code was copied.

Files: `solver.cpp` (996 lines, C++20, lattice units only), `solver.py` (316 lines, SI outside, the
only place that converts units), `study.py` (tables and extra measurements). Records are in
`data/lbm/`. `n` is the number of cells across 12 mm (or across the reference length of a case).

## 1. Result in short

- **Mass is conserved to rounding** in every run (error below 4e-13 of the liquid).
- **Rest is exact in the tested case only** (speeds below 1e-13 m/s; other levels start to move, see
  `REVIEW.md`), slot flow converges with order 2, the column collapse converges, the force of a jet reaches 0.94 of the exact value at n=16.
- **Friction at walls is not predictive.** In a full 12 mm duct with a smooth start the friction factor is 0.227, 0.058
  and 0.017 at n = 4, 8 and 16: it falls about 4 times per halving of the cell and does not settle.
  The gating system therefore decides over a pressure-fed filling by the grid, not by physics:
  `sprue_plate` is 78 % full after 2 s at n=4, 95 % at n=8, and full after 1.8 s without friction.
- **Order of filling is usable** in the plates and steps (mean difference between two grids 3 to 5 %
  of the filling time), **weak in the ring** (7 to 10 %).
- **Where fronts meet is not reliable** on these grids. The detector finds tens to hundreds of
  ridges made by splashes, and the largest moves by up to 31 mm between two grids.
- **Cost:** 120 to 220 ns per open cell and step in castings on one thread; the step is limited by
  the speed of sound of the lattice, not by the flow. 5 million cells and a 5 s pour: about 18 h on
  one thread.

## 2. Equations

Units from here on: cell width 1, time step 1, reference density ρ0 = 1.

**Kinetic equation.** Populations f(x, c, t) of particles with velocity c drift and relax:

    ∂f/∂t + c·∇f = −(f − f_eq)/λ + S                                              (1)

S is the effect of gravity. Integrate along the path x + c s over one step, with the trapezoidal
rule for the right side R = −(f − f_eq)/λ + S:

    f(x+c, t+1) − f(x, t) = ½ R(x+c, t+1) + ½ R(x, t)                              (2)

The new R is unknown. With g = f − ½R the scheme becomes explicit. Eliminating f:

    g(x+c, t+1) = g − (g − f_eq)/τ + (1 − 1/(2τ)) S,     τ = λ + ½                 (3)

The code stores g and calls it f, as this text does from now on.

**Velocity set.** Rest, 6 faces, 12 edges: 19 velocities. Their independent moments are
Σf (1), Σ c_a f (3), Σ c_a c_b f (6), Σ c_a² c_b f (6) and Σ c_a² c_b² f (3): 19 in all.     (4)

**Conditions on the equilibrium.** It shall have the moments of the Maxwell distribution with
density ρ, velocity u and variance cs² per axis. The axes are independent, so with

    X = cs² + u_x²,  Y = cs² + u_y²,  Z = cs² + u_z²                               (5)

the moments are ρ, ρu_a, ρu_a u_b, ρX, ρX u_y, ρXY and so on.                      (6)
On this lattice c_a³ = c_a, so the third moment Σ c_x³ f equals Σ c_x f = ρu_x, while Maxwell asks
for ρ(3cs² u_x + u_x³). Equal to first order in u only for

    cs² = 1/3                                                                       (7)

which fixes the speed of sound, 0.577 cells per step. Two defects stay: the u³ term is missing
(error of order Mach²), and there is no moment c_x c_y c_z.

**From moments to populations.** On an axis with values −1, 0, 1 and moments 1, m1, m2 the parts
are (m2 ± m1)/2 and 1 − m2. The populations of an edge need both axes, those of a face what the
edges leave, the one at rest the remainder:                                        (8)

    f(σ,τ,0) = ρ/4 (X + σu_x)(Y + τu_y)
    f(σ,0,0) = ρ/2 (X + σu_x)(1 − Y − Z)                                           (9)
    f(0,0,0) = ρ (1 − X − Y − Z + XY + XZ + YZ)

**Collision in central moments** (TODO(source) for the name). The moments are taken about the
moving liquid, k_ab = Σ (c_a−u_a)(c_b−u_b) f, so that relaxing one does not disturb the others in a
frame that moves. Steps:

    ρ = Σf,   j = Σ c f,   u = (j + F/2)/ρ,   F = ρ0 g                             (10)
    k_ab from the raw moments; split into trace and traceless part                 (11)
    traceless:  k* = (1 − 1/τ) k;    trace:  k* = k + ω_b (cs² ρ − k)              (12)
    third:      k*_aab = (1 − ω_o) k_aab + (1 − ω_o/2) cs² F_b;  fourth: k* = ρcs⁴ (13)
    first:      −F/2 before the collision, +F/2 after it                           (14)

then back to raw moments and to populations with (8). *Force term:* S must have no zeroth moment,
first moment F and, since each part of the liquid gets the same push, third central moment cs² F.
The transformation g = f − ½S makes the first moment F/2 smaller than momentum, hence (10) and (14),
and the factor (1 − ω/2) of (3) appears in (13). Check at rest: k_aab = −½cs²F before the
collision gives −½(1−ω)+1−ω/2 = +½ after it for **every** ω. F uses ρ0, not ρ, so a density that is
linear in height is an exact solution of the discrete scheme: no spurious motion at rest.
New cells start with (9) plus the half push 3w c·F/2 (w = 1/18 faces, 1/36 edges), which is the
state (14) after a collision.

**Viscosity.** Take second moments of (1) to first order in λ, with time derivatives replaced by
the Euler equations: the traceless stress is k_ab = −2ρcs²λ S_ab, S the rate of strain. So

    ν = cs² λ = cs² (τ − ½),     p = cs² (ρ − ρ0)                                 (15)

and the stored (transformed) stress is −2ρcs²τ S_ab.

**Eddy viscosity** ν_t = C² |S|, |S| = √(2 S:S) (Smagorinsky, TODO(source)), needs no difference
quotient because S sits in the stored stress. With N = √(2 k:k):  τ = τ0 + C² N/(2ρcs⁴ τ), thus

    τ = ½ (τ0 + √(τ0² + 4K)),    K = C² N / (2ρcs⁴)                                (16)

**Mass at the surface.** A cell is gas, interface or liquid. An interface cell has a mass m and a
liquid fraction ε = m/ρ. Over each link the mass that arrives minus the mass that leaves counts:

    Δm = Σ_i A_i (f_i(arriving) − f_opp(i)(leaving))                               (17)

A = 1 toward liquid, 0 toward gas. Both ends of a link see the same two populations with opposite
sign, so the sum over all cells is exact if A is the same at both ends. Between interface cells

    A = (1−a) (ε1+ε2)/2 + a max(ε1, ε2),   a = (n·c)²/c², n the mean normal        (18)

because a link along the surface is wet by the mean fraction, one across it as soon as one cell is.

**Pressure at the true surface.** The plane of the surface lies at the distance

    d = (ε − ½) max|n_a|                                                            (19)

from the cell center (exact for a plane along the axes, an approximation for others). From the cell
that lies best below the surface comes the gradient of density along the normal

    s = (ρ_below − 1)/(d + depth of that cell)                                      (20)

filtered in time. The density in the middle of link i, on the gas side, is then

    ρ_i = 1 + s (d + n·c_i/2)                                                       (21)

**Missing populations.** Pressure is even in c, momentum odd. The sum of a pair of opposite
populations is therefore set by the pressure:

    f_i = ρ_i (f_eq,i + f_eq,opp(i))(ρ=1, u) − f_opp(i)                            (22)

At a velocity inlet the odd part is set: f_i = f_opp(i) + 6w c_i·u_inlet, so the mass flow is exact.
At a no-slip wall f_i = f_opp(i).                                                   (23)
At the outer edge of a slip body: f_i = f_opp(i) + 6w c_i·u, taken from the population at rest (24)

## 3. Walls

- **No slip:** half-way bounce-back; the wall lies half a cell from the cell center.
- **Slip:** specular reflection. The normal part of c turns, the population goes on along the wall,
  so it comes from the neighbor cell along the wall. In a concave corner both parts turn, which is
  bounce-back without drag because there is nothing along which to slide.
- **Convex edge of a slip body:** has no normal. Bounce-back there acts as drag; (24) removes it.
- **Two solids that touch at an edge:** closed for the diagonal populations.
- **Velocity inlet:** (23). **Pressure inlet:** (22) with uniform inflow at the *mean* speed U of
  the whole inlet and the pressure p_inlet − ½U² plus half a cell of hydrostatic head.
- **Outflow and vent:** (22) at gauge pressure 0. A cell next to it always stays an interface cell;
  surplus mass leaves and is counted; what flows back is air.
- The outside of the grid is a slip wall unless the axis is periodic.

## 4. One step

1. Compute ε in interface cells, normals, distance (19), filtered gradient (20), density (21).
2. For each liquid or interface cell: collect the 19 incoming populations (stream, reflect or
   reconstruct); add the mass exchange (17); collide (10 to 16); write to the second array.
3. Interface cells without a liquid or without a gas neighbor return to gauge pressure 0.
4. Cells above 1+margin become liquid, below −margin gas. Neighbors become interface cells so that
   liquid never touches gas. All sets are built first, so the order of cells does not matter.
5. What a full cell has too much, or an empty one too little, goes to interface neighbors along the
   normal. Without such a neighbor it is spread over all interface cells ("mass moved far").
6. Interface cells without liquid neighbor "fly": they move as a whole, one cell whenever their
   path reaches one, and merge when they meet.

Before the first step a sparse system div(grad p − g) = 0 gives the starting pressure, so that a
pool or a falling body does not start with a pressure wave.

`fill` reports mass over reference density. It exceeds 1 by the compression, and interface cells
can be slightly negative. `geometric_fill=1` reports a clipped volume fraction instead.

## 5. Tuning numbers

One set for all cases; nothing was chosen for a single case. Effects are from
`data/lbm/sweep.json` (falling_block 8, jet 8, drain 4, u_oscillation 8, plate 4). Drain and jet
scatter by about 0.1 between variants, so smaller differences mean nothing.

| Option | Default | What it does, and what happens otherwise |
|---|---|---|
| lattice_speed | 0.1 | Velocity scale in cells per step; sets the time step. See section 7 |
| viscosity_floor | 0 | Lowest molecular viscosity in lattice units; unused |
| smagorinsky | 0.1 | C in (16). **Also sets the wall friction** (section 7). 0: plate reaches the speed cap, 2617 mm³ air left; 0.05: 201 mm³ air left; 0.17: similar to 0.1 |
| bulk_rate | 1 | ω_b, damps sound. 1.9: jet and drain blow up |
| odd_rate | −1 = automatic | ω_o: 1 if the viscosity is below `resolved_viscosity`, else from `magic`. 1.9: drain speed 0.55 of exact. From `magic` at metal viscosity: all five cases blow up |
| magic | 3/16 | (τ−½)(1/ω_o−½); puts a bounce-back wall exactly half way in slot flow (TODO(source)) |
| resolved_viscosity | 0.01 | The switch above, lattice units |
| fourth_rate | 1 | Fourth moments go to equilibrium at once |
| max_speed | 0.35 | Cap on the speed in cells per step; counted in `speed_cuts` |
| fill_margin | 1e-3 | Hysteresis of the change of type |
| surface_correction | 1 | 0: surface half way along the link; drain 0.58 instead of 0.90, wave keeps 0.77 per period instead of 0.92 |
| gradient_filter | 0.1 | Weight of the new gradient (20). 1: more noise in the jet force (0.28 instead of 0.19); an earlier version blew up |
| lonely_fill | 0.1 | Interface cell without liquid neighbor below this is emptied into others |
| total_head | 1 | 0: the inlet pressure holds in the moving liquid, not in the basin |
| hop_droplets | 1 | 0: drops hang in the air and accelerate; 225,120 speed cuts in the drain |
| wet_links | 1 | 0: mean fraction on every link instead of (18); small effect |
| aimed_excess | 1 | 0: surplus to all sides; error of the free fall 6.1 % instead of 2.8 % |
| loose_spray | 1 | 0: films keep noisy pressures, small holes never fill: 509 mm³ air left in the plate |
| light_neighbors | 0.5 | A neighbor with less than this part of the own fill acts only by its share. 0: drain 0.98 but jet force 0.47; 1: drain 0.77 |
| free_edges | 1 | 0: drag at slip edges, drain 0.63 |
| geometric_fill | 0 | Reporting only |
| start_pressure | 1 | 0: starts with a pressure wave |
| threads | 1 | OpenMP |

`light_neighbors` is a compromise without a derivation. It moves drain and jet in opposite
directions, which says that the surface model lacks something.

## 6. Measured: cases with a known answer

| Case | n=4 | n=8 | n=16 |
|---|---|---|---|
| rest: top speed, m/s | 8.7e-15 | 1.6e-14 | 7.9e-14 |
| rest: pressure error, relative | 4.7e-14 | 1.3e-13 | 1.8e-13 |
| slot: error of the profile | 2.26 % | 0.62 % | 0.16 % |
| falling_block: error of the fall / gap | 12 % | 2.8 % | 1.2 % |
| falling_block: growth of energy | 0.080 | 0.022 | 0.0006 |
| u_oscillation: period / exact | 1.024 | 1.018 | 1.011 |
| u_oscillation: amplitude kept per period | 0.909 | 0.919 | 0.912 |
| u_vessel: levels / exact | 0.924, 1.074 | 1.034, 0.858 | 0.923, 0.923 |
| u_vessel: volume lost through the open arm | 0 | 4.6 % | 6.5 % |
| column_collapse: front at time 1, 2, 3 | 1.75, 3.5, 5.5 | 1.88, 3.75, 6.0 | 1.94, 3.81, 6.0 |
| column_collapse: wall hit, time units | 3.29 | 2.92 | 2.96 |
| column_collapse: growth of energy | 0.021 | 0.049 | 0.017 |
| jet: force / exact (mean ± swing) | 0.63 ± 0.37 | 0.65 ± 0.19 | 0.94 ± 0.07 |
| jet: stagnation pressure / exact | 1.09 ± 0.32 | 1.01 ± 0.16 | 1.01 ± 0.10 |
| drain: speed of the jet / exact | 0.904 | 0.843 | not run, over 10 min |
| drain: discharge coefficient | 0.82 | 0.823 | not run |

Causes of what is missed:

- **jet at n=4 and 8:** the pressure under the jet is right; the film that runs off is one cell thick or
  thinner and carries a small negative pressure over a large area. At n=16 the film is resolved.
- **drain:** does not improve with the grid. A few cells of the falling jet sit at the speed cap
  (4.6 m/s). The largest known losses (surface position, drag at the slip edge) are repaired; the
  cause of the rest was not found.
- **falling_block:** a constant lag of a quarter to half a cell from the start, while the speed is right.
- **u_oscillation:** loses 8 to 9 % per period on every grid although the walls have no friction. This
  is not viscosity: without eddy viscosity the wave loses even more (0.87 kept). The surface treatment is
  the likely cause.
- **u_vessel:** the mean level is low by the volume that splashed out of the open arm. The volume balance is exact.
- **Top speeds:** falling_block shows 1.6, 2.3 and 2.9 m/s, above the 1.1 m/s of the fall. These are
  splash cells after a flat impact; they grow with refinement.

**Symmetry** (n=4, largest difference after mirroring or turning the grid): column_collapse 2e-14;
ring 6e-14 mirrored, up to 5e-4 with axes exchanged; plate 4e-5. The scheme has no preferred
direction, but sums are taken in another order and the splashing flow makes rounding grow. In the
ring at n=8 and 16, arrival times at mirrored places differ by up to 0.39 and 0.68 s in single cells.

## 7. Friction, viscosity and Mach number

**Effective viscosity.** The mean of (15) over all liquid cells and steps, and Re = velocity scale ×
12 mm / ν. The molecular Reynolds number is 9,000 to 22,000.

| Case | ν at n=4, m²/s | Re | ν at n=8, m²/s | Re |
|---|---|---|---|---|
| plate | 8.5e-6 | 2100 | 4.3e-6 | 4200 |
| plate_two_ingates | 1.7e-5 | 1300 | 8.7e-6 | 2600 |
| steps | 1.0e-5 | 1600 | 4.3e-6 | 3700 |
| ring | 1.2e-5 | 760 | 4.7e-6 | 1900 |
| sprue_plate | 1.3e-5 | 1500 | 5.9e-6 | 3300 |

The simulated liquid is 4 to 17 times as viscous as the (fictitious) metal. This counts only the
collision. Damping by the surface treatment comes on top and is not in the table.

**Friction in a full square duct**, 12 mm, driven by 4 m/s² (`study.py duct`), f = 2gD/U²:

| n | C | mean speed, m/s | f | Remark |
|---|---|---|---|---|
| 4 | 0.1 | 0.65 | 0.227 | steady |
| 8 | 0.1 | 1.29 | 0.058 | steady |
| 16 | 0.1 | 2.38 | 0.017 | still speeding up 5 % in 0.5 s, speed cap reached |
| 4 | 0.05 | 1.29 | 0.058 | same as n=8, C=0.1 |
| 8 | 0.05 | 2.38 | 0.017 | same as n=16, C=0.1 |
| 4 | 0 | 2.89 | 0.011 | speed cap reached |
| 8 | 0 | 0.15 | 4.1 | unstable, 8.6 million speed cuts |

f depends on C·dx only: the flow stays smooth and the eddy viscosity (C dx)²|S| acts as if it were
the metal's. Refining lowers f without limit instead of toward the true value (which one that is for
a real duct: TODO(source)). Lowering C would fit one grid and one channel width; that is tuning and
was not done. **A wall function, a stress at the wall given by the speed next to it, is needed**
before any pressure-fed result can be used. It was not written.

**Consequence for `sprue_plate`** (basin that stays full; the energy balance gives 0.86 s without
loss, 1.21 s with one velocity head lost):

| | n=4 | n=8 |
|---|---|---|
| no-slip walls: filled after 2.0 s | 0.78 | 0.95 |
| no-slip walls: mean speed at the ingate, m/s | 0.36 | 0.45 |
| slip walls: time of the last arrival | 1.80 s | 1.81 s |
| slip walls: mean speed at the ingate, m/s | 0.88 | 0.76 |

Without friction the filling time agrees between the grids but is still far above 1.21 s; losses in the
two bends are the likely reason, not checked. In the vertical sprue at n=4 the outer cells run at 0.2
to 0.4 m/s and the core at 0.9 m/s.

**Lattice speed (Mach number).** The liquid is compressible with a wrong, low speed of sound.

| lattice_speed | u_oscillation 8: period | kept per period | column 8: front | ring 4: fill at the end |
|---|---|---|---|---|
| 0.2 | 1.043 | 0.927 | 1.88, 3.75, 6.0 | 1.087 |
| 0.1 | 1.018 | 0.919 | 1.88, 3.75, 6.0 | 1.046 |
| 0.05 | 1.011 | 0.897 | 1.88, 3.87, 6.0 | 1.016 |
| 0.025 | 1.013 | 0.789 | 1.62, 3.62, 6.0 | 1.005 |

Compression falls 2 to 3 times per halving of the lattice speed. But smaller steps
do **not** simply improve the result: the wave is damped more. A likely reason is damping per *step*
in the surface treatment. 0.1 is the compromise. Density in the castings
lies between 0.93 and 1.12 of the reference.

## 8. Measured: castings

Times in seconds. "Ideal" is volume over inflow.

| Case | n | steps | wall time | filled | last arrival / ideal | ingate mean, top, m/s | air left, mm³ |
|---|---|---|---|---|---|---|---|
| plate | 4 | 11,277 | 7.1 | 1.008 | 1.084 | 0.496, 0.74 | 0 |
| plate | 8 | 22,257 | 111 | 1.009 | 1.063 | 0.496, 0.66 | 3 |
| plate_two_ingates | 4 | 7,854 | 5.5 | 1.012 | 1.040 | near 0.356, 0.59; far 0.542, 0.68 | 0 |
| plate_two_ingates | 8 | 15,573 | 117 | 1.013 | 1.033 | near 0.348, 0.64; far 0.548, 0.79 | 0 |
| steps | 4 | 7,922 | 4.9 | 1.007 | 1.119 | 0.495, 0.76 | 15 |
| steps | 8 | 15,579 | 79 | 1.008 | 1.133 | 0.495, 0.79 | 3 |
| ring | 4 | 2,336 | 1.0 | 1.046 | 1.050 | 0.496, 0.71 | 0 |
| ring | 8 | 4,393 | 16 | 1.040 | 1.088 | 0.495, 0.62 | 0 |
| ring | 16 | 8,554 | 238 | 1.036 | 1.115 | 0.494, 0.66 | 0 |
| sprue_plate | 4 | 10,833 | 5.7 | 0.781 | not full | 0.363, 0.61 | 3,184 |
| sprue_plate | 8 | 21,665 | 137 | 0.945 | not full | 0.451, 0.76 | 8,549 |

"Filled" above 1 is compression (4 % in the ring). The other castings were not run at n=16: about 16
times the time of n=8, half an hour each. In `sprue_plate` the air left is what the unfinished filling encloses.

## 9. The answers an engineer needs, and their errors

There is no exact answer for the castings. The error given is the difference between two grids
(`data/lbm/compare.json`); the true error can be larger.

**Order of filling.** Differences of the arrival time, as part of the ideal filling time:

| Case | grids | mean | largest | rank correlation |
|---|---|---|---|---|
| plate | 4, 8 | 2.8 % | 23 % | 0.992 |
| steps | 4, 8 | 3.6 % | 26 % | 0.986 |
| plate_two_ingates | 4, 8 | 5.0 % | 34 % | 0.974 |
| ring | 4, 8 | 10.3 % | 54 % | 0.898 |
| ring | 8, 16 | 7.2 % | 83 % | 0.930 |
| sprue_plate | 4, 8 | 28 % | 84 % | 0.990 |

The order is right in broad terms where the metal rises. The largest differences are splashes that
wet a cell early on one grid only. In `sprue_plate` the order agrees but the times do not (friction).
In the ring the metal first runs as a layer thinner than a few cells: it reaches the place
opposite the ingate after 0.65, 0.49 and 0.43 s at n = 4, 8 and 16. That is not converged.

**Velocity at each ingate.** With a given inflow the mean follows from the volume balance (0.495
instead of 0.5 because the gate is not full at all times). The split between two ingates is a real result:
0.356/0.542 and 0.348/0.548 m/s, 2 % between grids. The top speed in the gate changes by 4 to 15 %.
With a given pressure the mean speed is wrong by an unknown factor (0.36, 0.45, and 0.76 to 0.88 without
friction).

**Where fronts meet.** The harness marks ridges in the arrival time. Splashes make many false ones:
48 to 66 groups in the plates and steps at n=4, 252 to 464 at n=8. The largest group moves 7 mm
in `plate` (75, 68 → 69, 66 mm in x, z), 31 mm in `plate_two_ingates` (79, 64 → 65, 92 mm), 3 mm in x
and z in `steps`. In the ring the two streams must meet opposite the ingate. The arrival times along
the ring show that (they rise from the ingate to the far side on both arms), but the detector puts the largest
ridge elsewhere on every grid. Only `steps` gave a stable place.

## 10. Enclosed air: what can be known

Air is not simulated. Every gas cell has gauge pressure 0, whether it is connected to a vent or not.

- **Can be found:** places that are cut off from the vents, when that happens, and their volume at
  that moment, down to a pocket of a few cells.
- **Cannot be found:** the pressure in a pocket, how far it is compressed, whether it holds the metal
  back, whether it escapes through the sand, bubbles that rise. A pocket here shrinks to nothing
  as if vented, so *zero air at the end does not mean a sound casting*. Look at the history, not at the end.
- Holes smaller than a cell are filled on purpose (`loose_spray`).
- The opposite also fails: solid walls hold the liquid by suction without limit. A column under a closed lid
  hung there at n=4 in an earlier version. There is no lower limit of pressure and no entry of air. Suction
  of about 3 kPa (0.05 m of metal) appears in the sprue without friction (section 7).

## 11. Cost, and the size of a real casting

**Measured** on a shared 4-CPU machine, one thread, double precision, seconds per open cell of the grid
and step (empty cells included):

- cases with much liquid: 67 to 134 ns; castings 90 to 160 ns; ring 200 to 224 ns (four of
  five grid cells are not open but are visited).
- repeated once: plate n=4 121 and 131 ns, n=8 121 and 133 ns.
- two threads, plate n=8: 67 ns, 1.8 to 2.0 times as fast, same result.
- memory: 383 bytes per grid cell and 192 bytes per cell at a wall. Total per *open* cell 750 to
  1650 bytes in the castings at n=8.

**Steps** = pour time × velocity scale / (lattice_speed × dx).

**Extrapolated, not measured.** Assumptions: 5 liters of cavity and gating; pour 5 s; velocity
scale 2 m/s; lattice speed 0.1; 130 ns per open cell and step; 30 % of the grid is open; 440 bytes per
grid cell. The column for 16 threads assumes 70 % efficiency, a guess: the method moves about 0.5 kB per
cell and step, so memory bandwidth will limit it.

| Open cells | dx, mm | steps | 1 thread | 16 threads (guess) | memory |
|---|---|---|---|---|---|
| 5 million | 1.00 | 100,000 | 18 h | 1.6 h | 7 GB |
| 10 million | 0.79 | 126,000 | 46 h | 4.1 h | 15 GB |
| 20 million | 0.63 | 159,000 | 115 h | 10 h | 29 GB |

Time grows with dx to the power −4. Storing open cells only, single precision and one array instead of
two could cut memory several times; none of this was tried, and mass conservation to rounding in single
precision would have to be shown again. A 4 mm wall has only 4 to 6 cells on these grids, so sections 7
and 9 at n=4 to 8 describe what to expect there, not a better result.

## 12. Known weaknesses

1. Wall friction depends on the grid (section 7).
2. Films and drops of one cell or less are treated by rules, not equations (steps 3, 5 and 6).
3. Small time steps, 5 to 13 µs per 0.1 mm of cell in the castings: the speed of sound sets them, even when the metal hardly moves.
4. Compression up to several percent; a flat impact is a water hammer with a wrong speed of sound.
5. Cubic cells only: a slanted wall is a staircase, with drag or without, never a plane.
6. No surface tension, no contact angle, no oxide skin, no solidification, no air.
7. The pressure inlet takes one mean speed over *all* pressure inlets. Two basins would be wrong.
8. "Mass moved far" is conserved but put in the wrong place: up to 29 cell volumes in
   `plate_two_ingates` at n=8, of 46,592 open cells.

## 13. Surprises

- The collision is the easy part. Almost all the work, and every failure, was in the surface.
- The choice of the relaxation rate that is best for slot flow destroys every case at metal viscosity.
- A drag at the outer edge of slip walls took a third off the speed of the drain.
- Weights at slip walls that differed at the two ends of a link lost 9 % of the mass.
- A pressure inlet that used the speed of each cell for ½u² was unstable: a fast cell takes in more momentum
  and gets faster. With slip walls the flow choked itself from 1.2 to 0.4 m/s. The mean speed cured it.
- Smaller time steps made waves worse, not better.
- Halving C and halving dx give the same friction to within 1 %.

## 14. For a production version in C++

- **Easy:** streaming and collision (about 200 lines), which suit many cores and graphics processors.
- **Hard:** the change of cell types in parallel. Here it runs on one thread, with lists. Order-independent
  results need several passes with exchange between subdomains; spreading lost mass needs a global sum.
- **Hard:** the table of links at walls. One population can meet an inlet, a slip and a no-slip wall at once.
  Each combination needs a rule and a test.
- **Hard:** sparse storage of open cells with a stable link table; finer cells near walls (time steps differ per level).
- **Needed first:** wall function, limit of suction, pressure of enclosed air, inlets counted one by one.
- **Tests that found the errors:** mass balance, rest at any relaxation rate, mirrored and turned grids, drain, free fall.

## 15. How a temperature field would be carried along (not implemented)

Store the enthalpy H per cell. The mass exchange of (17) is known for each link and exact in its sum; move
heat with it: the net mass over a link takes the specific enthalpy of the cell it leaves (upwind), or a limited
mean for less smearing. In liquid cells the same difference of populations gives the flux. Mass that moves by
steps 4 to 6 (surplus, drops, spread mass) must take its enthalpy along, or energy is lost. Conduction in metal
and mold goes in a finite volume step on the same grid, implicit or with substeps because metal conducts well.
Energy is then conserved as exactly as mass. Difficult points: division by a small or negative mass in
interface cells (keep H, compute the temperature only above a smallest mass), upwind smearing in thin walls,
heat transfer from thin films whose wetted area is not known, and viscosity that rises on freezing.

## 16. What must not be trusted

- Filling time and speeds with a pressure inlet, on any grid tested.
- Pressure loss in runners, sprues and thin walls.
- The place where fronts meet, unless two grids agree.
- "No air left" as a statement about the casting.
- Top speeds in the field: single splash cells.
- Anything in a wall with fewer than about 4 cells, and films of one cell.
- Pressure peaks at impact.
- The extrapolated times to better than a factor of 2.

## 17. How to repeat

    uv run python -m common.run lbm --case plate --n 4 8
    uv run python -m lbm.study table | compare | duct | sweep | extra
