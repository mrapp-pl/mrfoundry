"""Tests of the count of new function in recent commits (docs/LIMITS.md)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_work_balance.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_work_balance", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def test_counts_kinds_per_author_and_leaves_out_bots() -> None:
    counts = tool.count_kinds(
        [
            "Ann\tfeat(mesh,app): a: b",
            "Ann\tfix!: c",
            "Ann\tMerge branch",
            "Bob\tfeat: d",
            "dependabot[bot]\tbuild: e",
            "",
        ]
    )
    assert counts == {"Ann": Counter(feat=1, fix=1, other=1), "Bob": Counter(feat=1)}


def test_the_limit_itself_is_enough() -> None:
    assert not tool.below_limit(Counter(feat=4, fix=6))
    assert tool.below_limit(Counter(feat=39, fix=61))


def test_few_commits_are_not_judged() -> None:
    assert not tool.below_limit(Counter(fix=9))
    assert tool.below_limit(Counter(fix=10))


def test_a_shallow_clone_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], check=True, cwd=tmp_path)

    git("init", "-q", "-b", "main", "full")
    for title in ("feat: a", "fix: b"):
        git(
            *("-C", "full", "-c", "user.name=Ann", "-c", "user.email=ann@example.com"),
            *("commit", "-q", "--allow-empty", "-m", title),
        )
    monkeypatch.chdir(tmp_path / "full")
    assert tool.main(["--ref", "main"]) == 0
    assert "Ann: 1 of 2 commits are feat" in capsys.readouterr().out

    git("clone", "-q", "--depth", "1", (tmp_path / "full").as_uri(), "cut")
    monkeypatch.chdir(tmp_path / "cut")
    assert tool.main(["--ref", "main"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "git fetch --unshallow" in captured.err


def _history(*commits: tuple[str, str], step_s: int = 60) -> list[object]:
    """Commits given newest first as ``(author, title)``, ``step_s`` apart."""
    return [
        tool.Commit(str(index), 10**9 - index * step_s, author, title)
        for index, (author, title) in enumerate(commits)
    ]


def _problems(history: list[object], new: set[str], *, lifted: bool = False) -> list[str]:
    return list(tool.over_limit(history, new, lambda commit: lifted))


def test_the_sixth_fix_of_a_day_is_stopped_below_the_limit() -> None:
    old = [("Ann", "fix: old")] * 9
    assert not _problems(_history(*old[:4], *old, step_s=20000), {"0"})
    assert not _problems(_history(*old[:5]), {"0"})  # too few commits for a share
    (problem,) = _problems(_history(("Ann", "fix(app): new (#7)"), *old), {"0"})
    assert problem.startswith("fix(app): new (#7): number 10 of Ann in 24 hours")
    assert "only 0 % of the commits" in problem


def test_only_the_commits_over_the_limit_are_stopped() -> None:
    day = [("Ann", f"fix: {index}") for index in range(7)]
    # Ten commits of two days ago, none of them feat, come after the seven of today.
    history = _history(*day) + [
        tool.Commit(f"old{index}", 10**9 - 2 * 86400, "Ann", "docs: old") for index in range(10)
    ]
    problems = _problems(history, {str(index) for index in range(7)})
    assert [problem.split(": number")[0] for problem in problems] == ["fix: 0", "fix: 1"]


def test_new_function_reverts_bots_and_lifted_limits_pass() -> None:
    old = [("Ann", "fix: old")] * 20
    for author, title in (
        ("Ann", "feat(app): new"),
        ("Ann", 'Revert "fix: old" (#8)'),
        ("dependabot[bot]", "build: new"),
        ("Bob", "fix: new"),
    ):
        assert not _problems(_history((author, title), *old), {"0"})
    assert not _problems(_history(("Ann", "fix: new"), *old), {"0"}, lifted=True)
    assert _problems(_history(("Ann", "docs: new"), *old), {"0"})


def test_enough_new_function_lifts_the_daily_limit() -> None:
    history = _history(*[("Ann", "fix: a")] * 12, *[("Ann", "feat: b")] * 8)
    assert not _problems(history, {"0"})


def test_without_an_answer_of_github_the_limit_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    commit = tool.Commit("0", 0, "Ann", "fix: a (#12)")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert not tool.has_lifted_label(commit)
    monkeypatch.setenv("GITHUB_REPOSITORY", "some/repository")

    def answer(code: int, text: str) -> None:
        result = subprocess.CompletedProcess([], code, stdout=text, stderr="no access")
        monkeypatch.setattr(tool.subprocess, "run", lambda *args, **kwargs: result)

    answer(1, "")
    assert not tool.has_lifted_label(commit)
    assert "No labels of #12: no access" in capsys.readouterr().err
    answer(0, '[{"name": "bug"}]')
    assert not tool.has_lifted_label(commit)
    answer(0, '[{"name": "bug"}, {"name": "limit-lifted"}]')
    assert tool.has_lifted_label(commit)


def test_the_gate_judges_only_the_commits_after_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def git(*args: str) -> str:
        identity = ("-c", "user.name=Ann", "-c", "user.email=ann@example.com")
        done = subprocess.run(
            ["git", "-c", "commit.gpgsign=false", *identity, *args],
            check=True,
            cwd=tmp_path,
            capture_output=True,
            encoding="utf-8",
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    for index in range(12):
        git("commit", "-q", "--allow-empty", "-m", f"fix: {index}")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert tool.main(["--gate", git("rev-parse", "HEAD~1"), "--ref", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert out.count("::error::") == 1
    assert "::error::fix: 11: number 12 of Ann" in out
    assert tool.main(["--gate", git("rev-parse", "HEAD"), "--ref", "HEAD"]) == 0
    with pytest.raises(subprocess.CalledProcessError):
        tool.main(["--gate", "0" * 40, "--ref", "HEAD"])
