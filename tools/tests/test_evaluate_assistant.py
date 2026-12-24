"""Tests for tools/evaluate_assistant.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).parents[1] / "evaluate_assistant.py"


def load_tool() -> ModuleType:
    """Load the script as a module; tools/ is no package."""
    spec = importlib.util.spec_from_file_location("evaluate_assistant", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = load_tool()


@pytest.fixture
def sphere(tmp_path: Path) -> Path:
    """A folder with one scenario file."""
    folder = tmp_path / "scenarios"
    folder.mkdir()
    shutil.copy(tool.SCENARIOS / "sphere.toml", folder)
    return folder


def test_the_reference_answers_are_right(sphere: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert tool.main(["--scenarios", str(sphere), "--runs", "2"]) == 0
    assert "| **all** | 4 | 100.0% | 100.0% |" in capsys.readouterr().out


def test_a_wrong_run_of_a_recording_is_shown(
    sphere: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = tool.load_scenarios(sphere)
    ids = [scenario.id for scenario in files["sphere"].scenario]
    turn = {"text": "The volume is 5.0 l.", "tool_requests": [], "end": "complete"}
    recording = tmp_path / "recording.json"
    recording.write_text(json.dumps({name: [[turn]] for name in ids}), encoding="utf-8")
    command = ["--scenarios", str(sphere), "--recording", str(recording), "--runs"]
    assert tool.main([*command, "1"]) == 1
    out = capsys.readouterr().out
    assert "| **all** | 4 | 0.0% | 0.0% |" in out
    assert "- tools: no call of modulus_and_hot_spots or feeding_zones" in out
    assert "- numbers: " in out

    assert tool.main([*command, "2"]) == 2
    assert "incomplete" in capsys.readouterr().err


def test_an_empty_folder_and_no_runs_are_errors(sphere: Path, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert tool.main(["--scenarios", str(empty)]) == 2
    assert tool.main(["--scenarios", str(sphere), "--runs", "0"]) == 2
