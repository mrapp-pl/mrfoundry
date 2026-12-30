## What changes

On top of variant C. The automatic grid no longer goes to the cell limit only because a small gap lies between two separate bodies, such as a riser drawn 0.2 mm above its casting (#3156).

- **The rule.** From 1 million cells on, a closed gap between separate bodies asks for no finer grid. The grid joins the bodies, and the existing warning counts the pairs and names those with the narrowest gaps. A closed slot within one body still asks.
- **A hidden wall.** Joined bodies can hide a thin wall: a plate of 5 mm under a block would read 65 mm. So when bodies are joined and the model has a place thinner than the estimated wall, the search is made again as before. The same holds when the triangles are not consistently oriented.
- **The warning** no longer advises a voxel spacing that the cell limit refuses (#3155, the part in mrf-mesh). It says that the modulus counts both sides of the gap.
- `FillCheck` has a new field, `accepted_gap_fraction`: the part of the closed gaps that does not count against the grid. The measured share stays as it was.

120 invented castings with one or two separate bodies above or beside them (8 shapes, gaps of 0.05 to 1 mm, 3 poses), whole analysis with hot spots:

| | Before | This PR |
|---|---:|---:|
| Right wall | 88 | 118 |
| No wall, with a warning | 32 | 2 |
| Wrong wall | 0 | 0 |
| Grid at the cell limit | 49 | 4 |
| Time, sum | 3378 s | 976 s |
| Pairs joined at 0.2 / 0.5 / 1 mm, of 33 | 17 / 10 / 9 | 27 / 23 / 11 |

The modulus is the same in all of them.

**What gets worse.** Bodies are joined more often, above all at gaps of 0.5 mm. 21 of the 120 castings have fewer hot spots than before: those of the casting next to a riser that is now joined to it. Each has the warning that the bodies nearly touch.

Some castings with a gap get the warning about a thinner section that does not exist. The fault is older, but it now shows where the wall used to be missing.

**What stays.** A place thinner than the wall anywhere in the model, such as a pointed hole far from the riser, still sends the grid to the limit. A given spacing or a given wall gives the same grid and wall as before.

**Stored projects** keep their results. A new analysis of a model with such a gap can give another grid, wall and number of hot spots. The generator version is 27.

**For partner B.** The advice about the spacing no longer names one that the cell limit refuses (#3176 and #3210). The text of the app about joined bodies does not say yet that the wall can be given too thick and that the modulus counts both sides of the gap.

## How it was tested

On af3664f8, with main 31573ba4 and the branches this one builds on: 26,035 passed, none failed; ruff, mypy and lint-imports clean. TODO: repeat if main is merged again. New: `packages/mrf-mesh/tests/test_body_gap_search.py`. The 480 wall checks are the same with and without the rule, but only one of those castings has separate bodies.

## Source of formulas and constants

None from the literature. `BODY_GAP_SEARCH_CELLS` (1 million) is a software parameter: the size of the first grid of an analysis.

## Checklist

- [ ] Numeric path touched: needs the yes of partner A (may the default grid join bodies with a small gap?)
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: no.

## Written by

Claude (helper session A16, for partner A).

## Review

By an agent that did not write the change. It found a wrong wall for triangles that are not consistently oriented, two checks with different shares of closed gaps, a test that proved nothing and three inexact texts; all fixed. 655 random models with consistent triangles had no wrong wall without a warning; 340 of them were compared with the old version, and none got worse.

A second agent checked these fixes. It found one more fault: with voids that overlap, a slot in a single body was taken for a gap between bodies, and its warning was missing. Fixed in 1de8f051, with tests for this and for three mutations that no test had caught. A third round compared 83 models with an independent count of the gaps within each body: the shares were equal in all of them. It ran about 1,050 random models and found no silent gap. It named one argument that no test covered; it has a test now. 130 more random models: no share above the tolerance without a warning. Left as it is: `mrf mesh` prints the share of closed gaps without saying that the gap between the bodies is accepted; the warning below it says that the bodies are joined.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa2WEfB4jcifG4xtvLk
