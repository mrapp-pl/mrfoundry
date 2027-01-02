## What changes

The warning that the casting has a thinner section than the estimated thinnest wall came and went when the same triangles were listed in another order. On a given grid it now depends only on the shape of the mesh.

- The check looks at 5,000 to 10,000 points of the surface instead of about 500, and places them by the coordinates of the triangles, not by their order in the file.
- The warning now says how much of the surface is concerned, for example "(1.4% of the surface lies on sections thinner than 0.03287 m, at most 1% is tolerated)". The limit stays at 1 %.
- The app shows this in English and Polish. Warnings stored by older versions keep their old text.
- **No automatic grid changes**, so `GENERATOR_VERSION` stays. The grid search still uses the old points.

Closes #2618. **What remains is #2702:** the automatic grid itself still depends on the order of the triangles, and with it this warning.

**For partner B, the Polish sentence** in the field panel:

> {share} % powierzchni leży na przekrojach cieńszych niż {thickness} mm; dopuszcza się najwyżej {limit} %.

## Close to the limit

Four fictitious castings near 1 %, each in 20 random orders on a given grid. The true share comes from 2 million random points.

| Casting | True share | Now: measured, warnings | Before: warnings |
|---|---:|---|---|
| Wedge, just under | 0.98 % | 0.82 %, 0 of 20 | 1 of 20 |
| Wedge, just over | 1.07 % | 0.95 %, **0 of 20** | 2 of 20 |
| Web, just under | 0.95 % | 0.96 %, 0 of 20 | 2 of 20 |
| Web, just over | 1.06 % | 1.06 %, 20 of 20 | 13 of 20 |

The second wedge is now always missed: at sharp edges the share comes out slightly too low. 160,000 points would measure 1.06 % there, but at a higher cost.

## How it was tested

New tests: the wedge of the issue in 9 orders gives one and the same message, a web gives one share in 5 orders, and the app shows the share in both languages.

An independent reader compared 43 models, each with an automatic and a given spacing, with main: same grids, same other warnings, and no ordinary casting gained or lost this warning. On 60 random convex bodies there was no false and no missed warning; on main, 5 of them missed it in at least one order.

Cost: 1.9 s instead of 0.7 s for a mesh of 1.3 million triangles.

At the head of this PR (4d0b196b):

```text
$ uv run ruff check
All checks passed!
$ uv run ruff format --check
912 files already formatted
$ uv run mypy
Success: no issues found in 848 source files
```

`uv run pytest -m "not slow"`, in five parts:

```text
5483 passed, 10 skipped, 2 deselected
7885 passed, 5 skipped, 296 deselected, 9 xfailed
2101 passed, 27 skipped, 4 deselected, 8 xfailed
3050 passed, 3 skipped
1 failed, 2121 passed, 31 skipped, 3 deselected, 4 xfailed
```

The failure is `test_smoke_test_renders_a_frame_under_xvfb`. It fails with exit code 134 in the container used, on main as well.

## Source of formulas and constants

None. The numbers of points are software limits, chosen by measurement; the limit of 1 % is unchanged.

## Checklist

- [ ] Numeric path touched (`mrf-rules`, `mrf-analysis`, `data/`, `tests/golden/`): needs a human partner's approval before merge (not touched; `mrf-mesh` and `mrf-app` only)
- [x] Results carry units and a validity range; out of range gives a warning
- [ ] Tool contract changed: both partners agreed (not changed)
- [ ] Architectural decision: new ADR in `mrfoundry-internal` (none)

## Written by

Claude, for partner A

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa1UmqXzEGWGxC6jChL
