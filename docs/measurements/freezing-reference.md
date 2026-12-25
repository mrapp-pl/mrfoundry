# Freezing against an exact solution

How far the local solidification times and temperatures of `mrfoundry.solid` are from an exact solution of its equations
with freezing (issues #2180 and #2185). The solution is derived in [An exact solution of
freezing](../theory/freezing-reference.md). It needs no handbook, because the alloy is chosen after the solution.

> **All materials on this page are fictitious.** The page says how well the solver solves its equations and nothing
> about a real casting.

**In short:**

- **The solver converges to the exact solution**, for every freezing range that was tried.
- **The order depends on the enthalpy curve.** The time at the solidus has order 1.5 where the curve is made of straight
  lines and the freezing zone is several cells wide, about 1 while the zone is thinner than a cell, and 1.9 for a smooth
  curve.
- **The local solidification time needs a resolved freezing zone.** For the straight curves it is always too long. In
  this case the error is below 6 % with 4 or more cells in the zone and 13 to 38 % with 1 to 2 cells. Below half a cell
  the time is 2 to 43 times too long, although the solidus itself comes only up to about 11 % too late.
- **A Niyama value exactly at the solidus is useless here:** the median is 33 to 72 % too low, and a finer grid does not
  help. In the middle of a resolved range the median is right within a few percent. So choose a point inside the range, away
  from both ends: near the liquidus the value can be too high, which is the unsafe direction.

## The case

Metal at 1050 K is cooled from one flat face at 300 K. It has 1e5 J/(m3 K), 30 W/(m K) and a latent heat of 3e7 J/m3,
released evenly from the liquidus down to the solidus at 900 K. The grid follows the face, so there are no staircase
errors. This is steep cooling with little superheat. In a sand mold the gradients are smaller, and the freezing zone is
wider.

The error depends on the depth in cells only, so one run stands for all grids: twice the depth is half the cell width.
The first five cells are left out of all tables. The heat flow is infinite at the start, and they carry an error of
their own. This rule and the expected orders were written down before the first run. The time step is the default one.

## Local times

Root mean square of the error between two depths in cells, with the sign of its mean. The first column is the freezing
range. The last one is the order from each depth to the next.

| case | error (%) of the | 5 to 10 | 10 to 20 | 20 to 40 | 40 to 80 | 80 to 160 | order |
|---|---|---|---|---|---|---|---|
| 100 K | solidus time | +2.9 | +0.98 | +0.33 | +0.11 | +0.039 | 1.55 1.56 1.55 1.54 |
| 100 K | liquidus time | -4.1 | -1.5 | -0.5 | -0.17 | -0.058 | 1.49 1.56 1.56 1.55 |
| 100 K | local solidification time | +9.3 | +3.2 | +1.1 | +0.38 | +0.13 | 1.53 1.56 1.55 1.54 |
| 10 K | solidus time | +9.4 | +4.1 | +1.4 | +0.53 | +0.19 | 1.22 1.54 1.39 1.52 |
| 10 K | liquidus time | -8.4 | -3.1 | -1.2 | -0.51 | -0.18 | 1.43 1.38 1.23 1.53 |
| 10 K | local solidification time | +2.7e+02 | +1.1e+02 | +40 | +16 | +5.6 | 1.32 1.48 1.31 1.52 |
| 1 K | solidus time | +11 | +5.9 | +3 | +1.4 | +0.62 | 0.94 0.99 1.06 1.20 |
| 1 K | liquidus time | -11 | -5.8 | -3 | -1.4 | -0.5 | 0.87 0.98 1.13 1.45 |
| 1 K | local solidification time | +3.4e+03 | +1.8e+03 | +9.1e+02 | +4.3e+02 | +1.7e+02 | 0.90 0.98 1.09 1.31 |

- The solidus comes too late and the liquidus too early, so the errors add up in the local solidification time.
- Expected were 1.5 to 2 at the corners of the curve and about 1 for a zone thinner than a cell.
- With the safety factor of the time step from 0.1 to 1 the error of the solidus time at 5 to 10 cells was 3.1 to 2.6 %
  for the range of 100 K. The tool does not repeat this check.

## Cells in the freezing zone

The same errors of the local solidification time for ranges of 1, 3, 10, 20, 40, 70 and 100 K together, by the width of
the freezing zone at that depth:

| zone (cells) | cells | lowest error (%) | median | highest |
|---|---|---|---|---|
| 0 to 0.1 | 31 | +824 | +1.33e+03 | +4.24e+03 |
| 0.1 to 0.25 | 65 | +258 | +437 | +819 |
| 0.25 to 0.5 | 37 | +101 | +160 | +290 |
| 0.5 to 1 | 54 | +37.7 | +52.5 | +97.3 |
| 1 to 2 | 54 | +13.4 | +22.3 | +37.7 |
| 2 to 4 | 75 | +4.82 | +9.26 | +14.1 |
| 4 to 8 | 72 | +1.72 | +3.24 | +5.89 |
| 8 to 16 | 72 | +0.628 | +1.14 | +2.07 |
| 16 to 40 | 65 | +0.214 | +0.42 | +0.716 |

The width in cells orders the errors of all seven ranges. Other profiles, for example in sand, were not measured here.

## A smooth curve and its table

An alloy with a smooth enthalpy curve and a conductivity that depends on the temperature. The curve must be tabulated,
and the first column is the number of points.

| case | error (%) of the | 5 to 10 | 10 to 20 | 20 to 40 | 40 to 80 | order |
|---|---|---|---|---|---|---|
| 1501 points | solidus time | +0.26 | +0.071 | +0.019 | +0.0051 | 1.87 1.90 1.91 |
| 1501 points | liquidus time | -1.3 | -0.34 | -0.078 | -0.018 | 1.93 2.11 2.15 |
| 1501 points | local solidification time | +0.55 | +0.15 | +0.038 | +0.0094 | 1.89 1.99 2.00 |
| 151 points | solidus time | +0.26 | +0.072 | +0.02 | +0.0065 | 1.85 1.81 1.64 |
| 151 points | liquidus time | -1.2 | -0.29 | -0.041 | +0.034 | 2.09 2.82 0.26 |
| 151 points | local solidification time | +0.54 | +0.14 | +0.031 | +0.0037 | 1.95 2.19 3.07 |
| 41 points | solidus time | +0.26 | +0.093 | +0.04 | +0.026 | 1.48 1.21 0.63 |
| 41 points | liquidus time | -0.94 | +0.49 | +0.62 | +0.68 | 0.94 -0.34 -0.14 |
| 41 points | local solidification time | +0.48 | +0.056 | -0.073 | -0.099 | 3.09 -0.40 -0.43 |

- **The solidus time stays below the expected order of 2** (1.87 to 1.91). The cause is not isolated. A separate solver,
  written to check the theory page, had order 2 with a constant conductivity and lost some of it with one that depends
  on the temperature, when the conductivity between two cells was not its mean over the temperatures between them.
- **A coarse table sets a floor:** with 41 points over 750 K the liquidus time settles at an error of 0.6 to 0.7 %.

## Metal against sand

Metal at 1000 K touches sand at 300 K with 1e5 J/(m3 K) and 8 W/(m K), without a contact resistance (h = 1e12 W/(m2 K)).
The contact keeps one temperature from the start on. `cells` is the depth of the solidus at the end. The computed
contact temperature swings once while the front crosses a cell, so its error is the largest one at 21 times over the
last cell.

| range (K) | cells | contact (K) | its largest error (K) | largest error in sand (K) |
|---|---|---|---|---|
| 40 | 20 | 836.5723 | 0.0079 | 0.02 |
| 40 | 40 | 836.5723 | 0.00094 | 0.0051 |
| 40 | 80 | 836.5723 | 8.8e-05 | 0.0013 |
| 1 | 20 | 827.5612 | 0.12 | 0.065 |
| 1 | 40 | 827.5612 | 0.046 | 0.038 |
| 1 | 80 | 827.5612 | 0.0077 | 0.012 |

## Niyama value

The error in % of the Niyama value of `mrfoundry.solid.niyama`: the median and in brackets the lowest and the highest
cell between two depths. `point` is the place of the evaluation point in the freezing range, 0 % is the solidus. `exact`
is the right value in K^0.5 s^0.5/m. It is the same at every depth.

| range (K) | point | exact | 10 to 20 | 20 to 40 | 40 to 80 |
|---|---|---|---|---|---|
| 10 | 0% | 1343 | -72 (-79 to -57) | -72 (-79 to -22) | -72 (-80 to +6.6) |
| 10 | 10% | 1303 | +24 (+11 to +43) | +11 (+6.3 to +15) | +9.9 (+7.2 to +15) |
| 10 | 50% | 1126 | +44 (+28 to +67) | +6.5 (-5.2 to +25) | -2.4 (-6.7 to +9.8) |
| 10 | 90% | 916 | +84 (+59 to +1.2e+02) | +37 (+29 to +55) | +10 (+5.2 to +30) |
| 30 | 0% | 1349 | -42 (-62 to -8) | -52 (-65 to -0.0022) | -57 (-67 to +3.8) |
| 30 | 10% | 1303 | +11 (+6.9 to +13) | +6.8 (+6.1 to +8.7) | +3.9 (+1.7 to +5.9) |
| 30 | 50% | 1101 | +0.29 (-2.8 to +6) | +1.6 (-3 to +6.6) | +0.058 (-3.3 to +2.8) |
| 30 | 90% | 854 | +24 (+11 to +41) | +1.3 (-3.1 to +9.8) | -5.1 (-8.8 to +6.7) |
| 100 | 0% | 1369 | -34 (-47 to -0.62) | -33 (-47 to -9.3) | -39 (-48 to -0.28) |
| 100 | 10% | 1305 | +3.6 (+2.5 to +4.8) | -0.35 (-5.1 to +2.2) | +0.97 (-8.1 to +3) |
| 100 | 50% | 1013 | +0.75 (-0.76 to +2.7) | +0.091 (-0.54 to +1.3) | +0.023 (-0.2 to +0.59) |
| 100 | 90% | 618 | +2.6 (-4.1 to +3.9) | +0.55 (-2 to +2.1) | +0.2 (-1 to +0.82) |

- **At the solidus** the enthalpy curve has a corner, and the cooling rate mixes the slow freezing with the fast cooling
  after it. The run warns about these cells (`NiyamaResult.mixed_rate`).
- **In the middle of the range** the error falls clearly with the number of cells in the freezing zone. Near both ends it
  falls unevenly.
- **Near the liquidus** (90 %) the value is far too high while the freezing zone is thin.
- Which point is the right one for a casting is another question and has no source yet (TODO(source)). So there is no
  default. More cases are in [Accuracy of the Niyama value](niyama.md).

## Not measured

- **A contact resistance.** The exact solution does not cover it.
- Curved surfaces, corners, two and three dimensions, and real materials.

## Repeat

```
uv run python tools/freezing_reference_study.py
```

It takes about three minutes. The [output](data/freezing-reference-2026-12-25/output.txt) is from 2026-12-25, at commit
2eb144e6 of the solver.
