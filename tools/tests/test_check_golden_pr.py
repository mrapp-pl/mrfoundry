"""Tests for ``tools/check_golden_pr.py`` (guard for ``tests/golden/``)."""

from __future__ import annotations

import importlib.util
import io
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


def test_backslash_and_whitespace_are_normalised() -> None:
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
