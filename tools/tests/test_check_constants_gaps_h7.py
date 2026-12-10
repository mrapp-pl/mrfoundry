"""Tests for ``tools/check_constants.py`` (H7): the thin wrapper that sets the repo root."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_constants.py"


def test_repo_root_is_the_parent_of_tools() -> None:
    namespace = runpy.run_path(str(TOOL), run_name="check_constants_h7")
    assert namespace["REPO_ROOT"] == TOOL.parents[1]
    assert (namespace["REPO_ROOT"] / "data" / "constants").is_dir()


def test_running_as_script_exits_with_the_checker_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Path] = []

    def fake_main(*, root: Path) -> int:
        calls.append(root)
        return 7

    import mrfoundry.core.constants_check as constants_check

    monkeypatch.setattr(constants_check, "main", fake_main)
    monkeypatch.setattr(sys, "argv", [str(TOOL)])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(TOOL), run_name="__main__")
    assert excinfo.value.code == 7
    assert calls == [TOOL.parents[1]]
