# When does the volume of a feeding zone depend on the pose? (study, not merged)

Scratch scripts and raw tables of the study in issue #2557, for the code of `wip/bar-split` at 52347929. All castings are invented. The scripts are not in the style of the repository.

- `rule/`: definitions, rule and results (`STUDY.md`), castings with their seeds, the rule and the changed split (`split.py`). The rule failed on the held-out castings.
- `break/`: the attempt of a second agent to break the changed split, with castings of its own (`mine.py`, `mine2.py`). It succeeded.

Run with both folders on `PYTHONPATH`. Two scripts hold paths that have to be adapted.
