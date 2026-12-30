# Accuracy of the Niyama value

How far the gradient, the cooling rate and the Niyama value of `mrfoundry.solid.niyama` are from the right ones on the
reference solver. This measurement is the origin of four numerical parameters of that module:
`MAX_CELL_STEP_OVER_FREEZING_WIDTH = 1`, `SURFACE_LAYER_COUNT = 4`, `MAX_SLOPE_CHANGE = 1.5` and
`LOOK_BACK_CELL_STEPS = 0.5`. None is a physical constant. All materials are
fictitious, so the page says nothing about a real alloy, and nothing about porosity.

```
uv run python tools/measure_niyama.py
```

It takes about a minute. The run below is from 2026-12-24, the cylinder from 2026-12-29.

## A flat casting

A half-infinite casting is cooled from one face held at a temperature. Its temperature depends on
x / sqrt(t) alone, so the exact Niyama value follows from an ordinary differential equation and is the same at every
depth. The cell width is no parameter of this case: length and time scale out of it.

`ratio` is the temperature difference from cell to cell over the freezing width of the alloy, where

    freezing width = (H_liquid - H_solid) / (largest dH/dT between solid and liquid)

`point` is the solid fraction at which the value is taken. The ratio tables leave out the cell at the cooled face; its
error is in the last column of the case tables. "No warning" covers the cells up to a ratio of 1 whose cooling rate is not
mixed, "mixed rate" those of `NiyamaResult.mixed_rate` at any ratio.

A sand mold keeps the metal at its face warm, so the gradients are small. A face held just below the end of freezing
does the same here and keeps the exact solution. It stands in for sand with these mild curves only.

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

| solid fraction | point | face (K) | poured (K) | width (K) | no warning | mixed rate | outermost cell |
|---|---|---|---|---|---|---|---|
| 600 K: 1, 800 K: 0 | 0.5 | 400 | 1000 | 200 | -7% to +1% | none | -44% |
| 600 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 200 | -2% to +2% | none | -46% |
| 700 K: 1, 800 K: 0 | 0.5 | 400 | 1000 | 100 | -6% to +3% | +19% | -37% |
| 700 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 100 | +2% to +7% | none | -46% |
| 750 K: 1, 800 K: 0 | 0.5 | 400 | 1000 | 50 | -7% to +7% | +7% to +60% | -23% |
| 750 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 50 | +5% to +11% | +11% to +31% | -38% |
| 780 K: 1, 800 K: 0 | 0.5 | 400 | 1000 | 20 | -7% to -0% | +3% to +146% | +11% |
| 780 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 20 | +14% | +15% to +101% | -16% |
| 795 K: 1, 800 K: 0 | 0.5 | 400 | 1000 | 5 | none | +73% to +384% | +113% |
| 795 K: 1, 800 K: 0 | 0.9 | 400 | 1000 | 5 | none | +53% to +296% | +56% |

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

| solid fraction | point | face (K) | poured (K) | width (K) | no warning | mixed rate | outermost cell |
|---|---|---|---|---|---|---|---|
| 700 K: 1, 702 K: 0.6, 800 K: 0 | 0.9 | 400 | 1000 | 5.94 | none | +118% to +302% | +113% |
| 600 K: 1, 602 K: 0.5, 800 K: 0 | 0.9 | 400 | 1000 | 5.56 | none | +132% to +283% | +206% |
| 700 K: 1, 710 K: 0.8, 800 K: 0 | 0.9 | 400 | 1000 | 54.5 | none | +12% to +41% | -26% |
| 600 K: 1, 780 K: 0.95, 800 K: 0 | 0.5 | 400 | 1000 | 28.3 | -8% to +1% | +5% to +140% | +9% |
| 600 K: 1, 780 K: 0.95, 800 K: 0 | 0.98 | 400 | 1000 | 28.3 | -12% | none | -68% |
| 600 K: 1, 700 K: 0.7, 800 K: 0 | 0.9 | 400 | 1000 | 156 | -8% to +7% | +2% | -53% |
| 600 K: 1, 700 K: 0.3, 800 K: 0 | 0.5 | 400 | 1000 | 156 | -5% to +3% | +0% to +12% | -33% |

Little superheat, or a face just below the end of freezing:

| solid fraction | point | face (K) | poured (K) | width (K) | no warning | mixed rate | outermost cell |
|---|---|---|---|---|---|---|---|
| 750 K: 1, 800 K: 0 | 0.1 | 400 | 805 | 50 | +2% to +19% | +26% to +207% | -89% |
| 750 K: 1, 800 K: 0 | 0.1 | 740 | 1000 | 50 | -5% | -3% to +16% | +18% |
| 700 K: 1, 800 K: 0 | 0.1 | 400 | 805 | 100 | +0% to +15% | +25% to +111% | -87% |
| 700 K: 1, 800 K: 0 | 0.1 | 690 | 1000 | 100 | -7% to +5% | -1% to +14% | +4% |
| 700 K: 1, 800 K: 0 | 0.5 | 400 | 805 | 100 | -1% to +13% | +27% | -76% |
| 700 K: 1, 800 K: 0 | 0.5 | 690 | 1000 | 100 | +0% to +1% | none | -35% |
| 700 K: 1, 800 K: 0 | 0.9 | 400 | 805 | 100 | +1% to +8% | none | -66% |
| 700 K: 1, 800 K: 0 | 0.9 | 690 | 1000 | 100 | +0% | none | -2% |
| 700 K: 1, 710 K: 0.8, 800 K: 0 | 0.9 | 400 | 805 | 54.5 | none | +10% to +49% | -52% |
| 700 K: 1, 710 K: 0.8, 800 K: 0 | 0.9 | 690 | 1000 | 54.5 | none | none | -3% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.96 | 400 | 805 | 122 | -14% to +8% | -45% to +0% | -80% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.96 | 590 | 1000 | 122 | -24% to +5% | +4% | -65% |

At the end of freezing, and at or just below a corner of the curve:

| solid fraction | point | face (K) | poured (K) | width (K) | no warning | mixed rate | outermost cell |
|---|---|---|---|---|---|---|---|
| 600 K: 1, 800 K: 0 | 1 | 400 | 1000 | 200 | none | -46% to -4% | -67% |
| 700 K: 1, 800 K: 0 | 1 | 400 | 1000 | 100 | none | -57% to -13% | -76% |
| 750 K: 1, 800 K: 0 | 1 | 400 | 1000 | 50 | none | -66% to -7% | -81% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.95 | 400 | 1000 | 122 | none | -51% to -18% | -61% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.951 | 400 | 1000 | 122 | none | -51% to -15% | -61% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.955 | 400 | 1000 | 122 | none | -53% to +0% | -74% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.96 | 400 | 1000 | 122 | +1% to +6% | -47% to +1% | -73% |
| 600 K: 1, 700 K: 0.95, 800 K: 0 | 0.97 | 400 | 1000 | 122 | -18% to +9% | -31% to -3% | -72% |
| 600 K: 1, 700 K: 0.8, 800 K: 0 | 0.8 | 400 | 1000 | 140 | none | -36% to +4% | -60% |
| 600 K: 1, 700 K: 0.8, 800 K: 0 | 0.82 | 400 | 1000 | 140 | none | -35% to +0% | -60% |
| 600 K: 1, 700 K: 0.8, 800 K: 0 | 0.85 | 400 | 1000 | 140 | -8% to +5% | -27% to -0% | -64% |
| 600 K: 1, 700 K: 0.6, 800 K: 0 | 0.6 | 400 | 1000 | 175 | -18% to -2% | none | -48% |
| 600 K: 1, 700 K: 0.4, 800 K: 0 | 0.4 | 400 | 1000 | 175 | -2% to +11% | none | -42% |
| 600 K: 1, 700 K: 0.3, 800 K: 0 | 0.3 | 400 | 1000 | 156 | none | -7% to +29% | -42% |
| 600 K: 1, 620 K: 0.8, 800 K: 0 | 0.8 | 400 | 1000 | 117 | none | +2% to +36% | -28% |
| 700 K: 1, 710 K: 0.6, 800 K: 0 | 0.6 | 400 | 1000 | 28.6 | none | -6% to +110% | -11% |

What follows from it:

- **Up to a ratio of 1** the error of the cells without a mixed cooling rate is -24 to +19 % over all cases. With much
  superheat and a straight solid fraction curve it is -7 to +14 %. Above a ratio of 1 the error grows evenly, almost
  always upwards, which looks safe and is not. There is no second value of the ratio from which on the error is of
  another kind.
- **Alloys that release much of their heat within a few kelvin** are worse than these tables show. The tool has them
  with a cold face only, where every cell gets a warning. In a slab in sand, against a separate one-dimensional solver
  on a finer grid, single cells below the four surface layers and without a warning were up to about 60 % too low and up
  to about 45 % too high. They belong to points a few kelvin above, or some 10 K below, the steep part of the curve.
  That check is not part of the tool, and its reference is itself uncertain by up to about 35 % in some cells.
- **The width must come from the steepest part of the curve.** With the whole freezing range instead, alloys that
  release 40 to 50 % of the latent heat in 2 K were up to about 280 % too high without a warning.
- **At a corner of the curve** the cooling rate mixes two parts of the curve and the value scatters from cell to cell,
  also on a fine grid. The end of freezing is such a corner. With the change c of dH/dT in the corner, the values were at
  most about 1 - 1/sqrt(c) too low where dH/dT falls, and about sqrt(c) - 1 too high where it rises: 53 % for
  c = 4.6 (measured 51 to 53 %), 37 % for c = 2.5 (measured 36 %), 38 % for c = 1.9 upwards (measured 36 %).
- **So do not evaluate exactly at the end of freezing.** Against another [exact solution](freezing-reference.md) the
  median there was 33 to 72 % too low, on coarse and fine grids alike. A point inside the freezing range, away from both
  ends, avoids this on a grid that resolves the freezing zone. Which one is right still needs a source (TODO(source)).
- **Just below a corner** the error is still there, because a cell needs several steps to settle to its new speed. For
  most of the corners measured here it fades within 0.3 to 0.5 temperature differences from cell to cell; the -24 % and
  -18 % above are the exceptions. A sharper change reaches further. This gives `LOOK_BACK_CELL_STEPS`. A change of
  dH/dT by a factor below 1.5 gave errors of -18 to +11 %, within what cells without a corner have, and is
  `MAX_SLOPE_CHANGE`.
- **A cooling rate taken only up to the passage of the point** was tried and not adopted. It removes the error exactly at
  a corner (at the end of freezing +1 to +11 % for the straight curves, where the grid resolves the freezing zone), but
  changes nothing just below one, and at the end of freezing of alloys that release 40 to 50 % of the latent heat in the
  last 2 K it turns -78 to +13 % into +106 to +285 %, the unsafe direction.
- **The cell at the cooled face** is unreliable in both directions.

## A cylinder in sand

A long cylinder of 80 mm diameter, whose wall is a staircase on the grid. All cells at one distance from the axis should
have one value. The table gives how far cells are from the mean of their ring, one cell wide, by `surface_layer`. Cells
in the inner third of the radius are left out, because the value falls to zero at the axis. Part of the scatter, also in
the deeper cells, is the real change of the value across the width of a ring.

Since version 5 the solver [corrects the contact area](contact-area.md) of curved walls. The numbers are without ->
with this correction, at h = 1000 W/(m2 K):

| cells in the radius | surface layer | cells | lowest | highest | std. deviation |
|---|---|---|---|---|---|
| 8 | 1 | 44 | -13% -> -13% | +22% -> +22% | 13.3% -> 13.2% |
| 8 | 2 | 52 | -11% -> -11% | +16% -> +16% | 8.6% -> 8.6% |
| 8 | 3 | 44 | -7% -> -7% | +10% -> +10% | 5.1% -> 5.0% |
| 8 | 4 | 36 | -5% -> -6% | +4% -> +4% | 3.5% -> 3.5% |
| 8 | deeper | 8 | +0% -> -0% | +0% -> +0% | 0.0% -> 0.0% |
| 16 | 1 | 88 | -19% -> -19% | +24% -> +26% | 13.1% -> 13.0% |
| 16 | 2 | 116 | -10% -> -10% | +14% -> +14% | 6.1% -> 6.2% |
| 16 | 3 | 108 | -5% -> -5% | +6% -> +5% | 3.0% -> 2.9% |
| 16 | 4 | 100 | -6% -> -6% | +5% -> +5% | 3.0% -> 2.9% |
| 16 | deeper | 312 | -7% -> -7% | +6% -> +6% | 3.2% -> 3.1% |

**The correction does not change the scatter as a whole.** The highest cells of the outer layers can get higher. With 16
cells in the radius the highest cell of the outermost layer went from +23 to +26 % at h = 300 and from +20 to +25 % at
h = 100, with the same standard deviation. Too high a value is the unsafe direction.

The scatter falls over the first three layers and no further. Twice as many cells make a layer thinner, not better.
