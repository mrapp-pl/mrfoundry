# An exact solution of freezing, by choosing the material after the solution

All symbols SI. Constant density; `H` is the enthalpy per volume, `C = dH/dT` its slope (latent heat
included), `k` the conductivity. Every step is a substitution, so no source is needed. To choose the
profile first and the material after it is not claimed to be a new idea.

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
profile (4) solves (1) exactly. The material depends on `T_0` and `T_inf` and is defined between them
only; outside, any continuation will do, since no temperature leaves this range.

**Conditions.** All of them hold by the choice of `C` and `K`.

- `H` increases with `T`, and `dH/dT = C > 0` everywhere, in and out of the freezing range.
- `eta = 0`: `T = T_0`, and `F(0) = F_0` is finite. The heat through the face is `F_0 / sqrt(t)` per
  area and time, `2 F_0 sqrt(t)` in total.
- `eta = inf`: `C / K >= m > 0` gives `exp(-P) <= exp(-m eta^2 / 4)`, so `J(inf)` is finite and `T`
  reaches `T_inf` faster than any power. This is the start value for `t -> 0` at each `x > 0`.
- Where `C` or `K` jumps, `F`, `T` and `H` stay continuous. No heat is made or lost there, so the
  solution holds across the jump in the sense of the heat balance of any slice.
- It is the only bounded solution in that sense: with `u = integral of k dT`, (1) is
  `dH(u)/dt = d2u/dx2` with `H` increasing in `u`, and two solutions with ordered data stay ordered.

**Freezing.** Pick `0 < eta_s < eta_l` and let `C = c` outside and `C = c + b(eta)`, `b >= 0`, between.
Then `T_s = T(eta_s)` is the solidus, `T_l = T(eta_l)` the liquidus and
`L = integral of b T' from eta_s to eta_l` the latent heat per volume. These are results. For an
alloy given by `T_s`, `T_l` and `L`, solve for `eta_s`, `eta_l` and `b`.

*Exact table.* For constant `c`, `k` and constant `b` the slope in the range is
`c + L / (T_l - T_s)`: `H(T)` is piecewise linear and the solid fraction falls linearly from `T_s` to
`T_l`. The solver's tables are linear between their points, so with points at `T_s` and `T_l` it gets
this material **without any table error**. In each of the
three zones `P = p + eta^2 / (4 a)` with `a = k / C`, so `T` is a piece of an error function.

*Smooth table.* A smooth bump `b` makes `H(T)` smooth. It has to be tabulated, which costs an error of
its own that can be made as small as wanted with more points.

*Limit of no range.* From (2), `eta_s * L = 2 (F_- - F_+)` as `eta_l -> eta_s` with `L` fixed: the
heat balance of a sharp front at `x = eta_s sqrt(t)`, with `F_-` on the solid side. `b` grows without
bound there, so this is a limit and not a case of the conditions above.

## 2. Metal against sand, perfect contact

Metal `x > 0` starts at `T_p`, sand `x < 0` at `T_m < T_p`. Section 1 holds on each side with a contact
temperature `T_c` in place of `T_0`; for the sand the coordinate is `-x`, and `T` falls with it. Write `J_metal`, `J_sand` for
`J(inf)` of each side. Constant properties give `J_sand = sqrt(pi / (k c))`, because `P = c eta^2 / (4 k)`.
Heat out of the metal enters the sand at all times when the two `F_0` have the same size (the signs
differ, because the coordinates point away from each other):

    (T_p - T_c) / J_metal = (T_c - T_m) / J_sand
    T_c = (T_p J_sand + T_m J_metal) / (J_sand + J_metal).                              (7)

`T_c` lies between `T_m` and `T_p` and does not depend on time. `J_metal` depends only on the chosen
`C(eta)` and `K(eta)`, so (7) is explicit; `T_s`, `T_l` and `L` follow afterwards.

**Not covered: a contact resistance.** A finite heat transfer coefficient `h` has no solution of this
kind, because `1 / h` does not scale with `sqrt(t)`. For large `h sqrt(t)` its resistance is about
`1 / (h sqrt(t) (J_metal + J_sand))` of the other two.

## 3. What is exact for a casting

- Local time at a temperature `T_x = T(eta_x)`: `t = (x / eta_x)^2`; solidus and liquidus alike.
- Local solidification time: `x^2 (1 / eta_s^2 - 1 / eta_l^2)`.
- At the solidus, at depth `x`: gradient `G = eta_s T'(eta_s) / x`, cooling rate
  `R = eta_s^3 T'(eta_s) / (2 x^2)`, and `G / sqrt(R) = sqrt(2 T'(eta_s) / eta_s)`, the same at every
  depth. `T'` is continuous where `k` is, so `G` and `R` have one value although `C` jumps there.

## 4. Finite domain

Cut at `x = D`. With an adiabatic end the metal is colder than the half space, with the end held at
`T_inf` it is warmer. In the sand it is the other way round. So the solution without a cut lies

- above that with an adiabatic metal end and the sand end held at `T_m`,
- below that with the metal end held at `T_p` and an adiabatic sand end.

A step that keeps the order of temperatures, as an explicit one within its limit does, has the same
property. The difference of the two runs therefore bounds the part of the error that comes from the
cut. The error of the grid comes on top, so the exact solution need not lie between two runs.

## 5. Expected order

Cells of width `h`, step `dt = r h^2` with fixed `r`. Without a cut the start and the end conditions
have no length, so the numbers of the run depend on cell `i` and step `n` only: the error at a fixed
`eta` is a function of `sqrt(t) / h` alone. One long run therefore holds the results of all coarser
grids: the cell at depth `x` is the front seen with `x / h` cells.

| Case | Stated before the runs | After the independent check |
|---|---|---|
| smooth `H(T)`, range many cells wide | 2 | 2 for constant `k`; for `k(T)` with a face value that is not the mean of `k` over the temperature, `h^2 log(1/h)`, seen as 1.5 to 1.9 |
| piecewise linear `H(T)`, range many cells wide | 2 far from the kinks, 1.5 to 2 at them | 1.5 at them |
| range narrower than a cell | about 1 | 1 for temperature and front |

Reason for the kinks: the enthalpy at the mean temperature of a cell differs from its mean enthalpy.
At a kink of `H` this defect is `O(h)` in one cell, so `O(h^2)` of heat per area, taken and given back
while the front crosses the cell, a time `O(h)`. Such a pulse spreads over `O(h^(1/2))` and disturbs
the temperature by `O(h^(3/2))`. For a range narrower than a cell, the freezing cell stays near the
freezing temperature while the exact one differs by up to `h` times the gradient, so the error is
`O(h)`. These are estimates and no proofs.

The times at which a cell passes the solidus and the liquidus have these orders in `h / x`. Their
difference, the local solidification time, does not while the range is narrower than a cell: the cell
then takes about as long as the front needs to cross it, and the relative error is about one cell width
over the width of the range, `h eta_s / (x (eta_l - eta_s))`, which is above 1.

## 6. The times of several metal bodies

`run_solidification` gives the time at which the last cell of each metal body is solid. The solution of
section 2 checks these times: metal bodies in a row on sand are one piece of metal, so the front passes
them one after the other. The last cell of a body that ends at depth `d` has its center at `d - h / 2`
and is solid at `((d - h / 2) / eta_s)^2`.

FICTITIOUS alloy (`k = 10 W/(m K)`, `c = 1e5 J/(m3 K)`, `L = 5e7 J/m3`, 750 to 850 K, poured at 1000 K)
on sand with the same `k` and `c` at 300 K, `h = 2 mm`, contact coefficient `1e9 W/(m2 K)`:

| Body, category | Ends at | Run | Exact | Difference |
|---|---|---|---|---|
| casting | 4 cells | 25.578 s | 25.307 s | +1.07 % |
| feeder, riser | 6 cells | 62.831 s | 62.493 s | +0.54 % |
| runner, gating | 10 cells | 186.886 s | 186.446 s | +0.24 % |
| second runner, gating | 20 cells | 786.176 s | 785.551 s | +0.08 % |

- The difference falls with the order 1.5 in the number of cells between the sand and the last cell, as
  section 5 expects for a piecewise linear `H(T)`.
- With `h = 1 mm` the first three are +0.34, +0.18 and +0.08 %. A body of 20 cells has the same
  difference at both cell sizes, as section 5 says.
- The times of the categories `casting` and `riser` are the same numbers as those of their bodies.
- A row that is shorter by 40 % gives the same times to all digits shown, so the cut ends do not count.

This checks which cells belong to which body and when each is solid, in one dimension. It does not
check bodies that freeze from several sides or a contact with a real resistance. Script and output:
[bodies.py](../measurements/data/freezing-reference/bodies.py),
[bodies.txt](../measurements/data/freezing-reference/bodies.txt).
