# One rule for the thinnest wall: today against new (issues #1060, #2702)

Measured on 2026-12-29, main c67ec5d0 against the branch `feat/one-rule-for-the-thinnest-wall`. All castings are invented. **Not for
merging before partner A has decided.**

A wall is right when the value by hand lies inside the printed range. A wall printed without a range is right only when it equals the
value by hand. Every casting was run as built, with shuffled triangles, and in random orientations. The limit was
2e7 cells instead of the 1e8 of the program, to keep the runs short.

## Automatic spacing

| | 94 castings, main | new | 49 castings built after the rule was fixed, main | new |
|---|---|---|---|---|
| Runs (with a value by hand) | 752 (576) | 752 (576) | 294 (270) | 294 (270) |
| Not right | 123 | 8 | 27 | 0 |
| ... of these, printed with a range | 123 | 4 | 27 | 0 |
| Runs with a warning | 219 | 89 | 62 | 24 |
| Mean cells | 4.87 M | 2.4 M | 4.69 M | 2.78 M |
| Time | 1144 s | 589 s | 377 s | 270 s |

The 8 on the branch:

- 4 with a range are drafted ribs for which the list has the width of the tip (4 mm). The largest sphere between two drafted faces is wider,
  `t cos(a) / (1 - sin(a))`: 4.60, 4.68 and 4.77 mm at 8, 9 and 10 degrees. With it all 4 are right (6.1 +- 1.7 mm).
- 4 have no range and a warning: two overlapping bodies ("N03_overlap", 56 to 58 mm instead of 60 mm, 3 runs) and one drafted rib ("rib 4 mm,
  draft 8", pose 7, 6.7 mm instead of 4.6 mm).

The second set has drafted ribs of 0 to 10 degrees, ribs with fillets, thin fins, inner fillets, rounded and beveled blocks, tapered
plates, wedges, a 3 mm wall far from a thick block, and hollow blocks.

## Given spacing (216 runs each)

| Voxels across the wall | Main | New |
|---|---|---|
| 6 | 158 right | 215 of 215 right |
| 3 | 48 wrong, printed with a range | 47 wrong without a range, 1 wrong with one (13.3 +- 5.3 mm for 8 mm) |
| 2 | 44 wrong, printed with a range | 44 wrong without a range |

All wrong ones carry a warning, except the one with a range.

## What gets worse

- **Hot spots.** The grids are coarser. Of 160 runs, 11 have another number of hot spots than a fine grid, 6 on main. The 5 more all carry
  the warning `hot_spot_unresolved_prominence`. The modulus of the casting does not change.
- **Share of thin sections near sharp edges.** With 15 shuffled orders, the share is off by more than 5 % in 6.3 % of the wedges on main and
  in 9.2 % on the branch, which has one order only.
- Drafted ribs can be refined more than needed, and edges under 45 degrees still go to the cell limit.

## Files

`walls_94_castings.csv` and `walls_49_new_castings.csv` have one row per run. The scripts end in `.py.txt` because they do not follow the
code style of the repository. `corpus2` builds the second set, `run` measures it, `cmp` compares two results, `given` uses a given spacing,
`hs` and `hscmp` look at the hot spots, `ordq` at the wedges. The first set is built from the shapes in
[`../automatic-grid-order-2026-12-25`](../automatic-grid-order-2026-12-25/README.md), the tests of `mrf-mesh` and the castings of the audit.
