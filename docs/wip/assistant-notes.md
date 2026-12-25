# Notes on open work of the assistant (work in progress, not for merging)

## 1. Claims about freezing and trust: `feat/assistant-claims`

Proposal A of #2676. Head `0e77813a` with `main` merged in. No pull request yet; its text is in
[assistant-claims-pr.md](assistant-claims-pr.md).

- Reviewed: two reviews of the check, one of them only attacked it, and one more reader for the last
  changes. Not read by anybody else: `96c692b3` (fixes from the last reader) and the merge.
- Tested: ruff, format, mypy, lint-imports and 1592 tests of `mrf-assistant` pass.
- Missing: open the pull request (label `agent-a`, "Part of #2676").
- Add no more words to the lists. A comment in #2676 proposes what replaces them.
- The sentences in `tests/claims/fresh.toml` and `second_fresh.toml` are for counting only. The check
  was not adjusted to them; keep it that way.
- [assistant-claims-attacks.txt](assistant-claims-attacks.txt) has the sentences of the attacking
  review. A few of them are honest; most should be rejected.

## 2. Freezing times as a tool: proposal B of #2676, not started

`#2659` (times of each body) is on `main`. The comparison of a riser with the casting is on
`feat/riser-margin`; check first whether it is merged.

- Read a saved run: `load_solidification_result(path).workflow_provenance["bodies"]`, rebuilt with
  `BodyTimes(**body)`. `None`, or no `workflow_provenance`, means "not known", not "no risers".
- A time of `None` means that the body was not solid at the end of the run or has no voxel
  (`volume_m3 == 0`). Say which; never show it as 0. `run.regions` has one time for all risers
  together, so it is not the time of each.
- Take order and difference from `compare_risers_with_casting` and return `RISER_COMPARISON_LIMITS`
  with it, so that the assistant subtracts nothing itself.
- Times and order, no refusal and no verdict ("feeds", "large enough"). When the solver or the grid
  check warns that the grid is too coarse, the program adds that sentence. No threshold of its own.
- Return all warnings of the loaded result, not a choice.
- `test_program_quantities.py` leaves out the solidification packages because no tool reads their
  results. That exemption has to go, and the assistant has to learn their quantities.
- `[[program:freezing]]` says that no result has freezing times, and the check rejects every claim
  about them. Both have to change when a run is there.

## 3. Grid checks added after an analysis: #2678, not started

The plan is in the issue. `#2603` and `#2666`, which it waited for, are on `main`.

## 4. Other branches without a pull request

- `feat/assistant-polish`: the Polish wording. Waits for a decision whether rule 0 may name a folder
  for it. It has to be brought up to the fields that `Wording` got since then: the texts for refused
  calls, the grid check, the mass of the casting, and the claims with the statements of the program.
- `feat/assistant-fixed-phrases`: no pull request was wanted for it.
- `feat/assistant-number-validator`, `feat/assistant-evaluation`, `feat/assistant-casting-mass`: older
  versions, replaced by what is on `main`.
