"""Show how much of the recent work on main is new function (docs/LIMITS.md).

Counts the Conventional Commits of each author on the first-parent history and prints the
share of ``feat``. The exit code is 1 when an author with enough commits is below the limit,
so that an agent that chooses its next task can see that it should be a step of the plan.
The exit code is 2 in a shallow clone, whose history is cut off, so that the counts would be too
low. The tool reads commit titles only: it cannot tell whether a commit marked ``feat`` deserves it.

With ``--gate BASE`` it is the hard stop of the merge queue instead: it judges the commits after
``BASE`` up to ``--ref``. While an author is below the limit, only ``MAX_OTHER_PER_DAY`` commits a
day that are no ``feat`` may land. Bots, reverts and pull requests with the label
``limit-lifted`` pass, and the exit code is 1 when any other commit is over the limit.

Usage: python3 tools/check_work_balance.py [--days 7] [--ref origin/main]
       python3 tools/check_work_balance.py --gate BASE --ref HEAD
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

MIN_FEATURE_PERCENT = 40
MIN_COMMITS = 10
"""Below this number of commits a share says too little."""
MAX_OTHER_PER_DAY = 5
"""Commits per author in 24 hours that are no ``feat``, while the share is below the limit."""
LIFTED_LABEL = "limit-lifted"

_TITLE = re.compile(r"(?P<kind>[a-z]+)(\([^)]*\))?!?:")
_PULL_REQUEST = re.compile(r"\(#(?P<number>\d+)\)$")
_DAY_S = 24 * 3600


class Commit(NamedTuple):
    """A commit on the first-parent history."""

    sha: str
    time_s: int
    author: str
    title: str


def count_kinds(lines: Iterable[str]) -> dict[str, Counter[str]]:
    """Count commit kinds per author from lines ``author<TAB>title``; bots are left out."""
    counts: dict[str, Counter[str]] = {}
    for line in lines:
        author, _, title = line.partition("\t")
        if not title or author.endswith("[bot]"):
            continue
        counts.setdefault(author, Counter())[_kind(title)] += 1
    return counts


def below_limit(kinds: Counter[str]) -> bool:
    """Whether the share of ``feat`` is below the limit, given enough commits."""
    total = kinds.total()
    return total >= MIN_COMMITS and 100 * kinds["feat"] < MIN_FEATURE_PERCENT * total


def over_limit(
    history: Sequence[Commit], new: set[str], lifted: Callable[[Commit], bool]
) -> list[str]:
    """What is wrong with the commits ``new``, one line each; empty when all may land.

    ``history`` holds the last 7 days with ``new``, newest first. Every commit of the day that is
    no ``feat`` counts, also a revert and one whose limit was lifted, but these two always pass.
    """
    problems = []
    for index, commit in enumerate(history):
        if commit.sha not in new or commit.title.lower().startswith("revert"):
            continue
        until = history[index:]
        kinds = count_kinds(f"{c.author}\t{c.title}" for c in until).get(commit.author)
        if kinds is None or _kind(commit.title) == "feat" or not below_limit(kinds):
            continue
        others = sum(
            c.author == commit.author
            and _kind(c.title) != "feat"
            and c.time_s > commit.time_s - _DAY_S
            for c in until
        )
        if others > MAX_OTHER_PER_DAY and not lifted(commit):
            share = 100 * kinds["feat"] // kinds.total()
            problems.append(
                f"{commit.title}: number {others} of {commit.author} in 24 hours that is no feat, "
                f"and only {share} % of the commits of 7 days are feat. At most "
                f"{MAX_OTHER_PER_DAY} may land a day below {MIN_FEATURE_PERCENT} %. Work on a "
                f"step of the plan, or ask a human (docs/LIMITS.md, Hard stop)."
            )
    return problems


def has_lifted_label(commit: Commit) -> bool:
    """Whether the pull request of ``commit`` has the label; false when GitHub does not say."""
    match = _PULL_REQUEST.search(commit.title)
    repository = os.environ.get("GITHUB_REPOSITORY")
    if match is None or not repository:
        return False
    answer = subprocess.run(
        ["gh", "api", f"repos/{repository}/issues/{match['number']}/labels?per_page=100"],
        check=False,
        capture_output=True,
        encoding="utf-8",
    )
    if answer.returncode != 0:
        print(f"No labels of #{match['number']}: {answer.stderr.strip()}", file=sys.stderr)
        return False
    return any(label["name"] == LIFTED_LABEL for label in json.loads(answer.stdout))


def _kind(title: str) -> str:
    match = _TITLE.match(title)
    return match["kind"] if match else "other"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, encoding="utf-8").stdout


def _gate(base: str, ref: str) -> int:
    log = _git(
        *("log", "--first-parent", "--since=7 days ago", "--format=%H%x09%ct%x09%an%x09%s"),
        *("--end-of-options", ref),
    )
    history = []
    for line in log.splitlines():
        sha, time_s, author, title = line.split("\t", 3)
        history.append(Commit(sha, int(time_s), author, title))
    # The range as two arguments, so that a wrong base is an error and not an empty list.
    new = set(_git("rev-list", "--first-parent", "--end-of-options", ref, f"^{base}").split())
    problems = over_limit(history, new, has_lifted_label)
    for problem in problems:
        print(f"::error::{problem}")
    if not problems:
        print(f"Limits on refinement: {len(new)} new commits may land.")
    return int(bool(problems))


def is_shallow() -> bool:
    """Whether the clone in the current directory lacks a part of its history."""
    answer = _git("rev-parse", "--is-shallow-repository")
    return answer.strip() == "true"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Share of new function in the recent commits.")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--ref", default="origin/main")
    parser.add_argument("--gate", metavar="BASE", help="judge the commits after BASE up to --ref")
    args = parser.parse_args(argv)
    if is_shallow():
        print(
            "This clone does not hold the whole history, so the counts would be too low. "
            "Run: git fetch --unshallow",
            file=sys.stderr,
        )
        return 2
    if args.gate is not None:
        return _gate(args.gate, args.ref)
    log = _git(
        *("log", "--first-parent", f"--since={args.days} days ago", "--format=%an%x09%s"),
        *("--end-of-options", args.ref),
    )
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
