# Texts for the open solidification PRs, 2026-12-30

Working notes, not for `main`. No PR is open: #2408, the longer steps, #3131 and #2528 wait for a decision of partner A.

| Order | Branch | Head | Text | Full suite |
|---|---|---|---|---|
| 1 | `feat/local-contact-area` (#2408) | 07442bd9 | `1-contact-area.md` | 26,080 passed, 0 failed |
| 2 | `feat/solver-two-step-lengths` | 3112bc81 | `2-long-mold-steps.md` | 24,956 passed on 77a9fff3, before `main` was merged |
| 3 | `feat/true-metal-in-surface-cells` (#3131) | b3cd6483, contains 1 and 2 | `3-metal-contents.md` | 26,316 passed, 0 failed |
| own | `feat/far-surface-to-nearest-region` (#2528) | 0967c14d | `far-surface.md` | 25,509 passed, 0 failed |

- 1 to 3 have `main` at d78df24a merged in. PRs are squashed, so merge `main` into the next branch after each one and run
  the suite again. Rebuild the native module first (`uv sync --all-packages --locked`): `uv run --no-sync` does not.
- `TODO` in a text marks what is still missing: numbers of the PRs and the last test run.
- #2528 comes as soon as #1070 is in the merge queue. `far_surface_version.py 21` puts its method version in, after
  `main` is merged. What its PR text still needs is in `far-surface-notes.md`.
- Solutions for the merge conflicts: branch `wip/merge-rehearsal-notes`.
