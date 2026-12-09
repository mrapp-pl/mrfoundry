"""Guard for ``tests/golden/``: golden files change only in their own PR (AGENTS.md rule 9).

A pull request that changes any file under ``tests/golden/`` must change nothing else.
The check gets the list of paths changed by the PR and fails when that list mixes golden
paths with any other path. A PR that changes no golden file passes, and so does a PR that
changes only golden files. A missing ``tests/golden/`` directory is not an error here.

Input: one changed path per line, on stdin or as arguments. In CI the list comes from
``git diff --name-only --no-renames BASE...HEAD`` (see ``.github/workflows/golden-guard.yml``).

Usage: git diff --name-only --no-renames BASE...HEAD | python3 tools/check_golden_pr.py
       python3 tools/check_golden_pr.py PATH [PATH ...]
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

GOLDEN_PREFIX = "tests/golden/"


def check(paths: Iterable[str]) -> list[str]:
    """Return a list of problems (empty when the PR respects the rule)."""
    cleaned = [p.strip().replace("\\", "/") for p in paths]
    cleaned = [p for p in cleaned if p]
    golden = [p for p in cleaned if p.startswith(GOLDEN_PREFIX)]
    other = [p for p in cleaned if not p.startswith(GOLDEN_PREFIX)]
    if not golden or not other:
        return []
    return [
        f"{GOLDEN_PREFIX} is changed in a PR that also changes other files. "
        "Golden files only in their own PR (AGENTS.md rule 9). Move these to a separate PR:",
        *(f"  golden: {p}" for p in golden),
        *(f"  other:  {p}" for p in other),
    ]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    paths = args if args else sys.stdin.read().splitlines()
    problems = check(paths)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
