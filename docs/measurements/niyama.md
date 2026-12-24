# Accuracy of the Niyama value

How far the gradient, the cooling rate and the Niyama value of `mrfoundry.solid.niyama` are from the right ones on the
reference solver. This measurement is the origin of two numerical parameters of that module,
`MAX_CELL_STEP_OVER_FREEZING_WIDTH = 1` and `SURFACE_LAYER_COUNT = 4`. Neither is a physical constant. All materials are
fictitious, so the page says nothing about a real alloy, and nothing about porosity.

```
uv run python tools/measure_niyama.py
```

It takes about half a minute. The run below is from 2026-12-24.

## A flat casting

A half-infinite casting, poured at 1000 K, is cooled from one face held at 400 K. Its temperature depends on
x / sqrt(t) alone, so the exact Niyama value follows from an ordinary differential equation and is the same at every
depth. The cell width is no parameter of this case: length and time scale out of it.

`ratio` is the temperature difference from cell to cell over the freezing width of the alloy, where

    freezing width = (H_liquid - H_solid) / (largest dH/dT between solid and liquid)

`point` is the solid fraction at which the value is taken. The ratio tables leave out the cell at the cooled face; its
error is in the last column of the case tables. "Error without a warning" covers the cells up to a ratio of 1.

Solid fraction linear in temperature:

| ratio | cells | lowest error | highest error |
|---|---|---|---|
| 0 to 0.25 | 17 | -2% | +2% |
| 0.25 to 0.5 | 22 | -2% | +7% |
| 0.5 to 0.75 | 13 | -6% | +8% |
| 0.75 to 1 | 11 | -7% | +14% |
| 1 to 2 | 23 | -2% | +35% |
| 2 to 4 | 14 | +23% | +86% |
| 4 to 10 | 20 | +63% | +178% |
| above 10 | 8 | +153% | +384% |

| solid fraction | point | width (K) | error without a warning | outermost cell |
|---|---|---|---|---|
| 600 K: 1, 800 K: 0 | 0.5 | 200 | -7% to +1% | -44% |
| 600 K: 1, 800 K: 0 | 0.9 | 200 | -2% to +2% | -46% |
| 700 K: 1, 800 K: 0 | 0.5 | 100 | -6% to +3% | -37% |
| 700 K: 1, 800 K: 0 | 0.9 | 100 | +2% to +7% | -46% |
| 750 K: 1, 800 K: 0 | 0.5 | 50 | -7% to +7% | -23% |
| 750 K: 1, 800 K: 0 | 0.9 | 50 | +5% to +11% | -38% |
| 780 K: 1, 800 K: 0 | 0.5 | 20 | -7% to -0% | +11% |
| 780 K: 1, 800 K: 0 | 0.9 | 20 | +14% to +14% | -16% |
| 795 K: 1, 800 K: 0 | 0.5 | 5 | none | +113% |
| 795 K: 1, 800 K: 0 | 0.9 | 5 | none | +56% |

Much heat released in a small part of the range:

| ratio | cells | lowest error | highest error |
|---|---|---|---|
| 0 to 0.25 | 8 | -8% | +3% |
| 0.25 to 0.5 | 8 | -4% | +14% |
| 0.5 to 0.75 | 10 | -8% | +22% |
| 0.75 to 1 | 7 | -12% | +25% |
| 1 to 2 | 11 | -20% | +42% |
| 2 to 4 | 9 | -27% | +125% |
| 4 to 10 | 13 | -43% | +198% |
| above 10 | 5 | +221% | +302% |

| solid fraction | point | width (K) | error without a warning | outermost cell |
|---|---|---|---|---|
| 700 K: 1, 702 K: 0.6, 800 K: 0 | 0.9 | 5.94 | none | +113% |
| 600 K: 1, 602 K: 0.5, 800 K: 0 | 0.9 | 5.56 | none | +206% |
| 700 K: 1, 710 K: 0.8, 800 K: 0 | 0.9 | 54.5 | +12% to +25% | -26% |
| 600 K: 1, 780 K: 0.95, 800 K: 0 | 0.5 | 28.3 | -8% to +13% | +9% |
| 600 K: 1, 780 K: 0.95, 800 K: 0 | 0.98 | 28.3 | -12% to -12% | -68% |
| 600 K: 1, 700 K: 0.7, 800 K: 0 | 0.9 | 156 | -8% to +7% | -53% |
| 600 K: 1, 700 K: 0.3, 800 K: 0 | 0.5 | 156 | -5% to +12% | -33% |

At the end of freezing (the run warns about the cooling rate of every cell):

| ratio | cells | lowest error | highest error |
|---|---|---|---|
| 0 to 0.25 | 5 | -44% | -9% |
| 0.25 to 0.5 | 10 | -65% | -4% |
| 0.5 to 0.75 | 7 | -66% | -30% |
| 0.75 to 1 | 3 | -47% | -25% |
| 1 to 2 | 5 | -57% | -7% |
| 2 to 4 | 1 | -57% | -57% |

| solid fraction | point | width (K) | error without a warning | outermost cell |
|---|---|---|---|---|
| 600 K: 1, 800 K: 0 | 1 | 200 | -46% to -4% | -67% |
| 700 K: 1, 800 K: 0 | 1 | 100 | -56% to -13% | -76% |
| 750 K: 1, 800 K: 0 | 1 | 50 | -66% to -25% | -81% |

What follows from it:

- **Up to a ratio of 1** the error is -7 to +14 % for a straight solid fraction curve and -12 to +25 % over all curves.
  Above it the error grows evenly, almost always upwards, which looks safe and is not. There is no second value of the
  ratio from which on the error is of another kind.
- **The width must come from the steepest part of the curve.** With the whole freezing range instead, alloys that
  release 40 to 50 % of the latent heat in 2 K were up to about 280 % too high without a warning.
- **At the very end of freezing** the value is too low by up to about 65 % and scatters from cell to cell. The step in
  which a cell becomes solid contains slow cooling before that moment and fast cooling after it, and the cooling rate
  is taken over the whole step.
- **The cell at the cooled face** is unreliable in both directions.

## A cylinder in sand

A long cylinder of 80 mm diameter, whose wall is a staircase on the grid. All cells at one distance from the axis should
have one value. The table gives how far cells are from the mean of their ring, one cell wide, by `surface_layer`. Cells
in the inner third of the radius are left out, because the value falls to zero at the axis. Part of the scatter, also in
the deeper cells, is the real change of the value across the width of a ring.

| cells in the radius | surface layer | cells | lowest | highest | std. deviation |
|---|---|---|---|---|---|
| 8 | 1 | 44 | -13% | +22% | 13.3% |
| 8 | 2 | 52 | -11% | +16% | 8.6% |
| 8 | 3 | 44 | -7% | +10% | 5.1% |
| 8 | 4 | 36 | -5% | +4% | 3.5% |
| 8 | deeper | 8 | +0% | +0% | 0.0% |
| 16 | 1 | 88 | -19% | +24% | 13.1% |
| 16 | 2 | 116 | -10% | +14% | 6.1% |
| 16 | 3 | 108 | -5% | +6% | 3.0% |
| 16 | 4 | 100 | -6% | +5% | 3.0% |
| 16 | deeper | 312 | -7% | +6% | 3.2% |

The scatter falls over the first three layers and no further. Twice as many cells make a layer thinner, not better.
