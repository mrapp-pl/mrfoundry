# State of the solver speed study, 2026-12-25

The study was paused on request. All materials are fictitious. Nothing here is a product feature except
the native step.

| Part | State | Report |
|---|---|---|
| Native step | merged in #2662, 1.5 to 2.6 times faster, same bits | [e.md](e.md) |
| Implicit step | prototype works; two repairs and the review are open | [implicit-step.md](implicit-step.md), [review-d3.md](review-d3.md), [design](implicit-design.md) |
| Coarser sand grid | prototype works and was reviewed; second candidate | [a.md](a.md), [review-a.md](review-a.md), [sand-grid.md](sand-grid.md) |
| Local time steps | work, not built: about 1.4 to 2 times, 10 with a copper-like chill; needs another state contract | [b.md](b.md), [ab.md](ab.md) |
| Stabilized explicit steps | dropped by its stop rule | [d2.md](d2.md), [review-d2.md](review-d2.md) |
| Exact skipping | dropped: 96 to 99 % of the cells still have to be computed | [c.md](c.md) |
| Grid for a stated accuracy | done; **the speed-up columns of section 3 are empty** | [f.md](f.md) |

## Next steps, in this order

1. Find why Niyama is 16 to 20 % off (median) for an alloy that freezes at one temperature: finding of
   session A5, `review-outside.md` on `study/implicit-step-outside-review` (7d0c511a). Also test cells
   that freeze within one or two steps, which nobody has done.
2. Repair the `ValueError` (an enthalpy slightly outside its table; how the solver reads states).
3. Repair the stopping test for the black cells: the reader's script `t8_syn.py` shows 76 of 600 steps over
   the tolerance and should show none.
4. Freeze the settings again and measure on cases nobody has seen; let an independent reader finish
   [review-d3.md](review-d3.md), including the wheel at 1 mm.
5. Fill section 3 of f.md, then give [implicit-step.md](implicit-step.md) to partner A.

## Raw material

`data/implicit/`: `final.txt` (all runs of the implicit page), `quiet_all.txt` (thread timings),
`reader_*.txt` (outputs of the reader), `scripts.txt` (their scripts and mine in one file, as they were
run; not cleaned up, and paths replaced by SCRATCH and REPOS).
