# Independent review of the repaired implicit step: UNFINISHED

The reader did not write the prototype. They tested code d4223fb1 with the frozen settings, with tests
written before any run. A usage limit stopped them after 17 minutes of runs, before they wrote a report.
**This text was put together by the author of the repairs from the reader's log and outputs**
(`data/implicit/reader_*.txt`, scripts in `data/implicit/scripts.txt`). The reader has not checked it.
All materials are fictitious.

## Confirmed

- **Threads:** the same bits on 1 to 4 threads in all 10 domains. Five of these runs ended with the
  same `ValueError` on every thread count, see below.
- **Balance**, calculated a second way for every material: open by at most 4e-16 of the heat of the metal.
- **First step:** in a half space, cells that freeze in the first 1.5 s are off by at most 0.8 %. The
  largest error, 1.8 %, is a cell that freezes after 1.8 ms.
- **Warming of frozen cells:** in five castings (1 and 2 mm, iron-like and copper-like chill, perfect
  contact, a range of 2 K) no cell warmed by more than 0.12 K above the explicit run.
- **A casting nobody had used** (wheel with three spokes, 2 mm, 0.49 million cells): last time +0.05 %,
  cell times p99 0.53 %, all 12 last zones in the same order, Niyama p99 3.2 % and at most 14 %, fields
  within 4 K. 8 s against 37 s; the machine was not kept quiet, and the observers looked less often in
  the explicit run.
- **Nearly equal pairs of zones:** 1 of 48 changed its order, with a gap of 0.01 s.
- **Isolated regions in chains:** 43 of 44 found. The missed one lived 0.12 s.

## Refuted or weaker than claimed

1. **The stopping test is not a bound.** In whole runs the true residual was at most 1.09 K instead of
   1 K, in 3 cells of a block with a range of 0.5 K. In 600 single steps from made-up states it was over
   the tolerance in 76, up to **26.9 K**, always in the black cells. The correction after the last sweep
   uses the sensible capacity where a cell is freezing in a narrow range. Repair: check the black cells
   as the red ones are checked. Not done.
2. **The `ValueError` does not need output times.** Runs that go on until the metal is as cold as its
   surroundings can end with it: 4 of 6 long runs with an outer surface. With 40 output times 17 of 60
   random runs ended with it; 23 of 60 had an enthalpy outside the table, by at most 0.21 K. It is loud,
   and it makes the prototype unfit for use until it is repaired.
3. **The warming is not physical in the half space.** The exact solution has none. The explicit step
   warms the first cell by 3.3 K (range 50 K) and 16.7 K (range 2 K), the implicit step by about 1.8 and
   10.7 K. So it is an effect of the grid that both share, not something the implicit step adds.
4. **On fine grids the time error is not always the smaller one.** Against the exact half space at
   0.5 mm, median error of the freezing times:

   | Mold, freezing range | Explicit | Implicit |
   |---|---:|---:|
   | Cold wall, 50 K | 0.7 % | 2.5 % |
   | Cold wall, 2 K | 2.5 % | 4.7 % |
   | Conductive mold, 50 K | 0.3 % | 1.8 % |
   | Conductive mold, 2 K | 1.9 % | 5.2 % |

   At 4 mm the two differ by less than 1 point. The brackets showed 1 % at most between the steps.
5. **One run did not solve a step** in 200 cycles: copper-like plate at 0.25 mm, long after the metal was
   solid. It ends with a `RuntimeError`; with more cycles allowed it needed 235.

The explicit step at its default is itself 5 to 8 % early in the first cell at a wall (against steps
fifty times smaller); the implicit step is off by at most 2.1 % there.

## Not checked

The wheel at 1 mm; warm castings beyond the five; a conductive mold with a perfect contact in the exact
solution (the script ended with an error of its own); a freezing temperature without a range against an
exact solution; real voxelizer grids; Windows. The outside review of session A5 (0 and 2 K, energy at
the worst moment, thin wall beside a thick block, cells warmer than their neighbors, the warning of
#2707) had not reported when this was written.
