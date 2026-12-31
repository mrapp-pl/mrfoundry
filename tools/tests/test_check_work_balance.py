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
