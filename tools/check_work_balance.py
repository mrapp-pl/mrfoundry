"""Show how much of the recent work on main is new function (docs/LIMITS.md).

Counts the Conventional Commits of each author on the first-parent history and prints the
share of ``feat``. The exit code is 1 when an author with enough commits is below the limit,
so that an agent that chooses its next task can see that it should be a step of the plan.
The exit code is 2 in a shallow clone, whose history is cut off, so that the counts would be too
low. The tool reads commit titles only: it cannot tell whether a commit marked ``feat`` deserves it.

Usage: python3 tools/check_work_balance.py [--days 7] [--ref origin/main]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable

MIN_FEATURE_PERCENT = 40
MIN_COMMITS = 10
"""Below this number of commits a share says too little."""

_TITLE = re.compile(r"(?P<kind>[a-z]+)(\([^)]*\))?!?:")


def count_kinds(lines: Iterable[str]) -> dict[str, Counter[str]]:
    """Count commit kinds per author from lines ``author<TAB>title``; bots are left out."""
    counts: dict[str, Counter[str]] = {}
    for line in lines:
        author, _, title = line.partition("\t")
        if not title or author.endswith("[bot]"):
            continue
        match = _TITLE.match(title)
        kind = match["kind"] if match else "other"
        counts.setdefault(author, Counter())[kind] += 1
    return counts


def below_limit(kinds: Counter[str]) -> bool:
    """Whether the share of ``feat`` is below the limit, given enough commits."""
    total = kinds.total()
    return total >= MIN_COMMITS and 100 * kinds["feat"] < MIN_FEATURE_PERCENT * total


def is_shallow() -> bool:
    """Whether the clone in the current directory lacks a part of its history."""
    answer = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout
    return answer.strip() == "true"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Share of new function in the recent commits.")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--ref", default="origin/main")
    args = parser.parse_args(argv)
    if is_shallow():
        print(
            "This clone does not hold the whole history, so the counts would be too low. "
            "Run: git fetch --unshallow",
            file=sys.stderr,
        )
        return 2
    log = subprocess.run(
        [
            "git",
            "log",
            "--first-parent",
            f"--since={args.days} days ago",
            "--format=%an%x09%s",
            "--end-of-options",
            args.ref,
        ],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout
    failed = False
    for author, kinds in sorted(count_kinds(log.splitlines()).items()):
        total = kinds.total()
        low = below_limit(kinds)
        failed = failed or low
        verdict = f"below {MIN_FEATURE_PERCENT} %: next task is a step of the plan" if low else "ok"
        print(f"{author}: {kinds['feat']} of {total} commits are feat ({verdict})")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
