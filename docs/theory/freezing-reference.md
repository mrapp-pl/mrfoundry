# An exact solution of freezing, by choosing the material after the solution

All symbols SI. Constant density; `H` is the enthalpy per volume, `C = dH/dT` its slope (latent heat
included), `k` the conductivity. Nothing here is taken from literature: every step is a substitution.

## 1. One half space

`x > 0` starts at the uniform temperature `T_inf`; the face `x = 0` is held at `T_0 < T_inf` from
`t = 0` on. Heat conduction with freezing is

    dH(T)/dt = d/dx ( k(T) dT/dx ).                                                     (1)

Try `T(x, t) = T(eta)` with `eta = x / sqrt(t)`. Then `d/dt = -(eta / 2t) d/deta` and
`d/dx = t^(-1/2) d/deta`, so (1) becomes, with `'` for `d/deta` and the flux function `F = k T'`,

    -(eta / 2) H' = F'.                                                                 (2)

Usually the material is given and (2) is solved for `T`. Turned round: **choose two functions of
`eta`**, the slope `C(eta)` and the conductivity `K(eta)`, both positive, bounded, and bounded away
from zero. With `H' = C T' = C F / K` equation (2) is linear in `F` and integrates at once:

    F(eta) = F_0 exp(-P(eta)),      P(eta) = integral from 0 to eta of  s C(s) / (2 K(s)) ds,  (3)
    T(eta) = T_0 + F_0 J(eta),      J(eta) = integral from 0 to eta of  exp(-P(s)) / K(s) ds,  (4)
    F_0 = (T_inf - T_0) / J(inf),                                                       (5)
    H(eta) = H_0 + integral from 0 to eta of  C(s) T'(s) ds.                            (6)

The material follows: `T(eta)` rises strictly, so it has an inverse, and `C(T) = C(eta(T))`,
`k(T) = K(eta(T))`, `H(T) = H(eta(T))` are functions of the temperature alone. With this material the
profile (4) solves (1) exactly.

**Conditions.** All of them hold by the choice of `C` and `K`; nothing has to be tuned.

- `H` increases with `T`, and `dH/dT = C > 0` everywhere, in and out of the freezing range.
- `eta = 0`: `T = T_0`, and `F(0) = F_0` is finite. The heat through the face is `F_0 / sqrt(t)` per
  area and time, `2 F_0 sqrt(t)` in total.
- `eta = inf`: `C / K >= m > 0` gives `exp(-P) <= exp(-m eta^2 / 4)`, so `J(inf)` is finite and `T`
  reaches `T_inf` faster than any power. This is the start value for `t -> 0` at each `x > 0`.
- Where `C` or `K` jumps, `F`, `T` and `H` stay continuous. No heat is made or lost there, so the
  solution holds across the jump in the sense of the heat balance of any slice.

**Freezing.** Pick `0 < eta_s < eta_l` and let `C = c` outside and `C = c + b(eta)`, `b >= 0`, between.
Then `T_s = T(eta_s)` is the solidus, `T_l = T(eta_l)` the liquidus and
`L = integral of b T' from eta_s to eta_l` the latent heat per volume.

*Exact table.* For constant `c`, `k` and constant `b` the slope is `L / (T_l - T_s)`: `H(T)` is
piecewise linear and the solid fraction falls linearly from `T_s` to `T_l`. The solver's tables are
linear between their points, so it gets this material **without any table error**. In each of the
three zones `P = p + eta^2 / (4 a)` with `a = k / C`, so `T` is a piece of an error function.

*Smooth table.* A smooth bump `b` makes `H(T)` smooth. It has to be tabulated, which costs an error of
its own that can be made as small as wanted with more points.

*Limit of no range.* From (2), `eta_s * L = 2 (F_- - F_+)` as `eta_l -> eta_s` with `L` fixed: the
heat balance of a sharp front at `x = eta_s sqrt(t)`.

## 2. Metal against sand, perfect contact

Metal `x > 0` starts at `T_p`, sand `x < 0` at `T_m < T_p`. Section 1 holds on each side with a contact
temperature `T_c` in place of `T_0`; for the sand the coordinate is `-x`. Write `J_metal`, `J_sand` for
`J(inf)` of each side. Constant properties give `J_sand = sqrt(pi / (k c))`, because `P = c eta^2 / (4 k)`.
Heat out of the metal enters the sand at all times when `F_0` is the same on both sides:

    (T_p - T_c) / J_metal = (T_c - T_m) / J_sand
    T_c = (T_p J_sand + T_m J_metal) / (J_sand + J_metal).                              (7)

`T_c` lies between `T_m` and `T_p` and does not depend on time. `J_metal` depends only on the chosen
`C(eta)` and `K(eta)`, so (7) is explicit; `T_s`, `T_l` and `L` follow afterwards.

A finite heat transfer coefficient `h` has no solution of this kind, because `1 / h` does not scale
with `sqrt(t)`. Its share of the resistance is `1 / (h sqrt(t) (J_metal + J_sand))`.

## 3. What is exact for a casting

- Local time at a temperature `T_x = T(eta_x)`: `t = (x / eta_x)^2`; solidus and liquidus alike.
- Local solidification time: `x^2 (1 / eta_s^2 - 1 / eta_l^2)`.
- At the solidus, at depth `x`: gradient `G = eta_s T'(eta_s) / x`, cooling rate
  `R = eta_s^3 T'(eta_s) / (2 x^2)`, and `G / sqrt(R) = sqrt(2 T'(eta_s) / eta_s)`, the same at every
  depth. `T'` is continuous where `k` is, so `G` and `R` have one value although `C` jumps there.

## 4. Finite domain

Cut at `x = D`. With an adiabatic end the run is colder than the half space, with the end held at
`T_inf` it is warmer (comparison of two solutions of (1) with ordered data). The exact solution lies
between the two, so their difference bounds the error of the cut without any estimate of reflection.
The disturbance starts from `T_inf - T(D / sqrt(t)) = F_0 (J(inf) - J(D / sqrt(t)))`.

## 5. What the solver should do (stated before any run)

Cells of width `h`, step `dt = r h^2` with fixed `r`. The start and the end conditions have no length,
so the numbers of the run depend on cell `i` and step `n` only, not on `h`: the error at a fixed `eta`
is a function of `sqrt(t) / h` alone. Halving `h` at a fixed time and waiting four times longer on the
same grid are the same thing. This is a check of its own.

| Case | Expected order in `h` (error at fixed `eta`) |
|---|---|
| smooth `H(T)`, range many cells wide | 2 |
| piecewise linear `H(T)`, range many cells wide | 2 far from the kinks; 1.5 to 2 with ripples at them |
| range narrower than a cell | about 1, with ripples of the period of one cell |

Reason for the kinks: the enthalpy at the mean temperature of a cell differs from its mean enthalpy.
At a kink of `H` this defect is `O(h)` in one cell, so `O(h^2)` of heat per area, taken and given back
while the front crosses the cell, a time `O(h)`. Such a pulse spreads over `O(h^(1/2))` and disturbs
the temperature by `O(h^(3/2))`. For a jump of `H` the defect is `O(1)` in one cell, `O(h)` of heat, and
the same estimate gives `O(h^(1/2))` for the ripple of the temperature near the front, while the front
itself is misplaced by a part of a cell, `O(h)`. What counts is the number of cells in the range,
`(eta_l - eta_s) sqrt(t) / h`: a very narrow range starts in the last row of the table and moves up.

The time of local solidification at depth `x` then has the relative error `O((h / x)^p)`.
