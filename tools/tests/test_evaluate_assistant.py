"""Tests for tools/evaluate_assistant.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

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
    shutil.copytree(tool.SCENARIOS / "wording", folder / "wording")
    shutil.copy(tool.SCENARIOS / "sphere.toml", folder)
    return folder


def recorded(sphere: Path, runs: object) -> dict[str, Any]:
    """The data of a recording with the same runs for every scenario."""
    scenarios = tool.load_scenarios(sphere).scenarios
    return {
        "scenarios": {
            name: {"question": scenario.question, "runs": runs}
            for name, scenario in scenarios.items()
        }
    }


def replay(sphere: Path, data: object) -> int:
    recording = sphere / "recording.json"
    recording.write_text(json.dumps(data), encoding="utf-8")
    code: int = tool.main(["--scenarios", str(sphere), "--recording", str(recording)])
    return code


def turn(text: str, end: str = "complete") -> dict[str, Any]:
    return {"text": text, "tool_requests": [], "end": end}


def test_the_reference_answers_are_right(sphere: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert tool.main(["--scenarios", str(sphere), "--runs", "2"]) == 0
    out = capsys.readouterr().out
    assert "Runs of each scenario: 2." in out
    assert "| **all** | 2 | 100.0% | 100.0% |" in out
    assert "| numbers | 100.0% | 0 |" in out


def test_all_runs_of_a_recording_are_scored(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = [[turn("The volume is 5.0 l.")] * 2, [turn("The", end="truncated")]]
    assert replay(sphere, recorded(sphere, runs)) == 1
    out = capsys.readouterr().out
    assert "Runs of each scenario: 2." in out
    assert "| **all** | 2 | 0.0% | 0.0% |" in out
    assert "| arguments | - | 4 |" in out
    assert "| numbers | 0.0% | 2 |" in out
    assert "Rejected answers: 4." in out
    assert "- tools: no call of modulus_and_hot_spots or feeding_zones" in out
    assert "- numbers: " in out
    assert "- content: no answer: truncated" in out


def test_a_recording_that_does_not_fit_is_an_error(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = recorded(sphere, [[turn("Yes.")]])
    data["scenarios"]["sphere-surface-en"]["question"] = "What is the mass?"
    assert replay(sphere, data) == 2
    assert "changed since the recording: sphere-surface-en" in capsys.readouterr().err

    request = {"request_id": "a", "name": "model_summary", "arguments": {}}
    no_answer = {"text": "", "tool_requests": [request], "end": "complete"}
    twice = {**no_answer, "tool_requests": [request, request]}
    cases: list[object] = [[[no_answer]], [[twice]], [[]]]
    for runs in cases:
        assert replay(sphere, recorded(sphere, runs)) == 2
        assert "cannot be replayed" in capsys.readouterr().err


@pytest.mark.parametrize("data", [[1], "x", {}, {"a": [[turn("x")]]}])
def test_a_malformed_recording_is_an_error(
    data: object, sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert replay(sphere, data) == 2
    assert "error: " in capsys.readouterr().err


def test_a_wrong_command_line_is_an_error(sphere: Path, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert tool.main(["--scenarios", str(empty)]) == 2
    assert tool.main(["--scenarios", str(sphere), "--runs", "0"]) == 2
    assert tool.main(["--scenarios", str(sphere), "--recording", str(empty / "none.json")]) == 2
    with pytest.raises(SystemExit, match="2"):
        tool.main(["--runs", "2", "--recording", "x.json"])
