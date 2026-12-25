# The implicit step: is it worth building?

One page for partner A. All materials are fictitious. Settings were frozen before these runs (code
d4223fb1). "Native" is the explicit step of PR #2662, on the same machine and the same 4 threads. It
stays the reference and the default in any case.

**DRAFT, not ready for a decision.** The independent review was cut short. What it found so far is in
[review-d3.md](review-d3.md); it refuted three statements of the first draft, corrected here. The outside review of
session A5 also stopped early (branch `study/implicit-step-outside-review`, 7d0c511a,
`review-outside.md`); its results are used below.

## What it gives

The explicit step may not be longer than the grid allows: half the voxel, four times the steps. The
implicit step has no such limit. It takes about 500 steps on every grid.

| Casting | Cells | Native, whole run | Implicit, whole run | Gain | Last time | Cell times, p99 | Niyama, p99 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Bracket, 1 mm**, with Niyama and regions | 6.7 M | **1392 s** | **102 s** | **13.6** | +0.09 % | 1.0 % | 1.3 % |
| Bracket, 2 mm (3 rounds, no observers) | 0.83 M | 28 to 30 s | 5.9 to 6.7 s | **4.6** | +0.06 % | 0.6 % | |
| Bracket, 2 mm, with Niyama and regions | 0.83 M | 45 s | 8.1 s | 5.6 | +0.06 % | 0.6 % | 2.4 % |
| With copper-like chill, 2 mm, no observers | 0.83 M | 247 s | 8.7 s | 28 | +0.07 % | 0.6 % | |
| With chill, sleeve and open top, 2 mm | 0.34 M | 42 s | 4.8 s | 8.8 | +0.01 % | 0.8 % | 4.4 % |
| Bracket, 0.7 mm, no observers | 19.9 M | *about 1.7 h* | 5.3 min | *about 19* | | | |
| Bracket, 0.4 mm, no observers | 104 M | *about 26 h* | **35 min** | *about 45* | | | |

*Italics are estimated*: the number of explicit steps times the 4.3 ns per cell and step measured at
1 mm. Nobody ran them. Differences are against the native step on the same grid. All rows but the
second are single runs on a shared cloud machine.

**The stop rule was missed at 2 mm.** It asked for 5 times in wall time at 2 mm or finer, with the last
time within 0.5 %. The plain bracket gives 4.6. The rule is met at 1 mm. It was set when rough gains
were already known, and the solver was repaired after it. A faster setting (steps of 3 % near the end
instead of 1 %, first step fixed) passes at 2 mm with 5.7, but at 1 mm cells beside copper warmed by
up to 2.6 K more than in the explicit run.

## Which error is larger?

The bracket at 1 mm freezes in 220 s.

| | Last time | Single cells, median | Single cells, p99 |
|---|---:|---:|---:|
| Implicit instead of explicit step, 1 mm | 0.20 s | 0.13 s | 0.23 s |
| Grid of 2 mm instead of 1 mm | 1.5 s | 2.7 s | 5.3 s |
| Grid of 4 mm instead of 1 mm | 5.7 s | 11.6 s | 15.5 s |

What the 1 mm grid itself still has is not measured by an explicit run. The implicit run at 0.4 mm ends
0.6 s earlier than that at 1 mm, so it is at least about that much. **For this bracket the grid error is
the larger one, by about three times or more in the last time.** That is not a rule: in an exact half
space at 0.5 mm the implicit step is off by 1.8 to 5.2 % and the explicit one by 0.3 to 2.5 %. In
the 100 s that the implicit step needs for 1 mm, the native step manages about 1.7 mm (estimated: its
time grows with the fifth power of the fineness).

## Memory

90 to 95 bytes per cell at the peak, against 72 to 74 of the native step: 1.9 GB for 20 million cells,
**9.4 GB for 104 million**. A PC with 16 GB holds that, with little to spare for output fields.

## What it does not do yet

- **It can stop with a `ValueError`**, because an enthalpy may lie a hair outside its table: with output
  times (17 of 60 random runs), and without them in runs that go on until the metal is cold. **To be
  repaired before anything else.**
- **The stopping test is not a bound.** Residuals up to 1.09 K were seen in whole runs, but up to 27 K
  in single steps from made-up states with narrow freezing ranges. The repair is known, not made.
- **Observers** work, but see only the ends of the steps. Isolated regions were the same as in the
  native runs; their starts differed by up to 0.6 s.
- **Niyama is wrong for an alloy that freezes at one temperature, and nothing says so:** 16 to 20 % off
  in the median, p99 109 to 149 % (outside review, 2.5 mm; halving the explicit step moves the median by
  0.15 to 1.9 %). The cause is not known. With a range of 2 K: median 0.25 %, p99 5 to 6 %, single cells
  up to 40 %.
- **Not tested: cells that freeze within one or two steps.** The fewest steps in a cell were 9.
- **Niyama with a wide range:** in the brackets its tail moves by 1 to 4 %. At 1 mm at most 0.4 %
  of the cells change side of a threshold (quantiles, not values from a source).
- **Range of temperatures:** guaranteed for the first-order formula only. Sand was up to 0.3 K colder
  than its start.
- **Estimate of the run time** before the run: needs a new way. **Checkpoints:** neither step has them.
- Only the prototype exists, on Linux: not on Windows, not with real materials or voxelizer grids.

## What else was tried

| Idea | Result against the native step | Verdict |
|---|---|---|
| Faster native step (#2662) | 1.5 to 2.6 times against the one before, same bits | in a pull request |
| Coarser sand far away (`8,4`) | 1.05 times at 4 mm, 2.2 at 2 mm; 36 bytes per cell of the uniform grid instead of 74 on a large box | second candidate; largest change of the code |
| Local time steps | about 1.4 to 2 times, 10 with a copper-like chill | not built: the state contract would have to change |
| Stabilized explicit steps | 1.04 at 4 mm, 1.43 at 2 mm | dropped by its stop rule |

## Recommendation

**Build the implicit step as an option, in the six small parts of [the design](implicit-design.md), and
offer it when the explicit run would take more than about 10 000 steps.** The program knows that
number before the run. In terms of the casting (scaled from the runs at 2 mm):

| | Voxel at 10 000 steps | Voxels across the 16 mm rib / the 45 mm riser | Cells |
|---|---:|---:|---:|
| Bracket in sand | 1.85 mm | 9 / 24 | 1 million |
| The same with a copper-like chill | 5 mm | 3 / 8 | 50 thousand |

So in sand: more than about 24 voxels across the thickest part. This should hold for larger castings
too, because the time to freeze and the explicit step both grow with the square of the size (reasoned,
not run). With a copper-like chill: always. Below that the explicit step is fast enough and closer to
the reference. It stays the reference and the default.

**Before that:** repair the `ValueError` and the stopping test, find the cause of the Niyama error at 0 K, measure again on cases nobody has seen,
and finish the independent review.

For partner A to decide:

1. Are two time schemes in one product acceptable, if every result says which one made it? This needs
   an ADR.
2. Is a Niyama tail that moves by up to about 4 % acceptable for wide freezing ranges? For alloys that
   freeze at one temperature Niyama has to ask for the explicit step until the cause is found.
3. Does the option come now, or after the area of voxel walls (#2408), which changes results by more?
