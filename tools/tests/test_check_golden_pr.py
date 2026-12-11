"""Tests for ``tools/check_golden_pr.py`` (guard for ``tests/golden/``)."""

from __future__ import annotations

import importlib.util
import io
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_golden_pr.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_golden_pr", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_no_changed_files_passes() -> None:
    assert tool.check([]) == []
    assert tool.check(["", "  "]) == []


def test_only_golden_files_pass() -> None:
    assert tool.check(["tests/golden/a.json"]) == []
    assert tool.check(["tests/golden/x/a.json", "tests/golden/b.json"]) == []


def test_no_golden_files_pass() -> None:
    assert tool.check(["packages/mrf-rules/src/a.py", "data/constants/x.toml"]) == []


def test_golden_mixed_with_other_file_fails() -> None:
    problems = tool.check(["tests/golden/a.json", "packages/mrf-rules/src/a.py"])
    assert problems
    assert "  golden: tests/golden/a.json" in problems
    assert "  other:  packages/mrf-rules/src/a.py" in problems


def test_prefix_must_be_the_directory() -> None:
    # tests/golden_notes/ and tests/goldenx.json are not golden files.
    assert tool.check(["tests/golden_notes/readme.txt", "tests/goldenx.json"]) == []
    assert tool.check(["tests/golden/a.json", "tests/golden_notes/readme.txt"])


def test_backslash_and_whitespace_are_normalized() -> None:
    assert tool.check(["tests\\golden\\a.json", "  tests/golden/b.json\r"]) == []
    assert tool.check(["tests\\golden\\a.json", "src/a.py\r"])


def test_main_reads_arguments() -> None:
    assert tool.main(["tests/golden/a.json"]) == 0
    assert tool.main(["tests/golden/a.json", "src/a.py"]) == 1


def test_main_reads_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("tests/golden/a.json\nsrc/a.py\n"))
    assert tool.main([]) == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("tests/golden/a.json\n"))
    assert tool.main([]) == 0


# A golden path with non-ASCII characters, as git prints it with core.quotepath=true.
QUOTED_GOLDEN = '"tests/golden/za\\305\\274\\303\\263\\305\\202\\304\\207.json"'


def test_unquote_c_path_decodes_octal_utf8() -> None:
    assert tool.unquote_c_path(QUOTED_GOLDEN) == "tests/golden/zażółć.json"


def test_unquote_c_path_decodes_single_character_escapes() -> None:
    assert (
        tool.unquote_c_path('"tests/golden/a\\tb\\"c\\\\d.json"') == 'tests/golden/a\tb"c\\d.json'
    )


def test_unquote_c_path_leaves_other_lines_alone() -> None:
    assert tool.unquote_c_path("src/a.py") == "src/a.py"
    assert tool.unquote_c_path('"') == '"'
    # A malformed escape is not unquoted.
    assert tool.unquote_c_path('"tests/golden/\\q.json"') == '"tests/golden/\\q.json"'


def test_main_unquotes_quoted_golden_path_on_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"src/a.py\n{QUOTED_GOLDEN}\n"))
    assert tool.main([]) == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{QUOTED_GOLDEN}\n"))
    assert tool.main([]) == 0


@pytest.mark.parametrize("flag", ["-z", "--null"])
def test_main_reads_nul_separated_stdin(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    golden = "tests/golden/zażółć\ttab.json"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"src/a.py\0{golden}\0"))
    assert tool.main([flag]) == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{golden}\0tests/golden/b.json\0"))
    assert tool.main([flag]) == 0


def test_workflow_lists_paths_unquoted_and_nul_separated() -> None:
    workflow = TOOL.parents[1] / ".github" / "workflows" / "golden-guard.yml"
    text = workflow.read_text(encoding="utf-8")
    assert "git -c core.quotepath=off diff -z " in text
    assert "python3 tools/check_golden_pr.py -z" in text


def test_null_flag_takes_no_paths() -> None:
    assert tool.main(["-z", "tests/golden/a.json"]) == 2
    assert tool.main(["tests/golden/a.json", "--null"]) == 2


GIT_DIFF_Z = ["git", "-c", "core.quotepath=off", "diff", "-z", "--name-only", "--no-renames"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_workflow_command_catches_non_ascii_golden_path(tmp_path: Path) -> None:
    # The exact pipeline of golden-guard.yml on a commit that adds a non-ASCII golden
    # file next to a code file.
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    (tmp_path / "tests" / "golden").mkdir(parents=True)
    (tmp_path / "tests" / "golden" / "zażółć.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add")
    diff = subprocess.run(
        [*GIT_DIFF_Z, "HEAD~1...HEAD"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    ).stdout
    result = subprocess.run(
        [sys.executable, str(TOOL), "-z"], input=diff, capture_output=True, check=False
    )
    assert result.returncode == 1
    assert "golden: tests/golden/zażółć.json" in result.stderr.decode("utf-8")
