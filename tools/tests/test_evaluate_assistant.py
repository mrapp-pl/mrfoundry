"""Tests for tools/evaluate_assistant.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, get_args

import pytest

from mrfoundry.assistant.evaluation import Scenario, load_scenarios
from mrfoundry.assistant.wording_en import ENGLISH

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
    scenarios = tool.load_scenarios(sphere)
    return {
        "scenarios": {
            name: {"fingerprint": scenarios.fingerprint(name), "runs": runs}
            for name in scenarios.scenarios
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
    assert tool.main(["--scenarios", str(sphere)]) == 0
    out = capsys.readouterr().out
    assert "Runs of each scenario: 1." in out
    assert "| **all** | 3 | 3 | 0 | 0 | - |" in out
    assert "Accepted at the first try: 100.0%." in out
    assert "| numbers | the program | 100.0% | 0 |" in out


def test_all_runs_of_a_recording_are_scored(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = [[turn("The volume is 5.0 l.")] * 2, [turn("The", end="truncated")]]
    assert replay(sphere, recorded(sphere, runs)) == 1
    out = capsys.readouterr().out
    assert "Runs of each scenario: 2." in out
    assert "| **all** | 3 | 0 | 0 | 6 | 0.0% |" in out
    assert "| arguments | the program | - | 6 |" in out
    assert "| numbers | the program | 0.0% | 3 |" in out
    assert "Rejected answers: 6." in out
    assert "- tools: no call of modulus_and_hot_spots or feeding_zones" in out
    assert "- numbers: " in out
    assert "- content: no answer: truncated" in out


def test_a_recording_that_does_not_fit_is_an_error(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = recorded(sphere, [[turn("Yes.")]])
    data["scenarios"]["sphere-surface-en"]["fingerprint"] = "0"
    assert replay(sphere, data) == 2
    assert "changed since the recording: sphere-surface-en" in capsys.readouterr().err

    request = {"request_id": "a", "name": "model_summary", "arguments": {}}
    twice = {"text": "", "tool_requests": [request, request], "end": "complete"}
    assert replay(sphere, recorded(sphere, [[twice]])) == 2
    assert "cannot be replayed" in capsys.readouterr().err


def test_a_run_that_ends_too_early_does_not_stop_the_others(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert replay(sphere, recorded(sphere, [[]])) == 1
    out = capsys.readouterr().out
    assert out.count("- content: no answer: the recording ends here, record it again") == 3


def test_what_no_person_has_judged_is_listed(
    sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    request = {"request_id": "a", "name": "model_summary", "arguments": {}}
    call = {"text": "", "tool_requests": [request], "end": "complete"}
    answer = turn("The ball is round. [[call-1:/volume_m3]], [[call-1:/surface_area_m2]].")
    data = recorded(sphere, [[call, answer]])
    assert replay(sphere, data) == 1
    out = capsys.readouterr().out
    assert "| **all** | 3 | 0 | 2 | 1 | - |" in out
    assert "- sphere-volume-en, run 1: the ball is round" in out
    assert "| text | earlier judgments | - | 3 |" in out


def test_an_answer_is_judged_only_once(sphere: Path, capsys: pytest.CaptureFixture[str]) -> None:
    request = {"request_id": "a", "name": "model_summary", "arguments": {}}
    call = {"text": "", "tool_requests": [request], "end": "complete"}
    answer = turn("The ball is round. [[call-1:/volume_m3]].")
    recording = sphere / "recording.json"
    recording.write_text(json.dumps(recorded(sphere, [[call, answer]])), encoding="utf-8")
    file = sphere.parent / "judgments.toml"
    arguments = ["--scenarios", str(sphere), "--recording", str(recording)]
    arguments += ["--judgments", str(file)]

    assert tool.main(arguments) == 1
    assert "New answers to judge" in capsys.readouterr().out
    written = file.read_text(encoding="utf-8")
    assert written.count('verdict = "open"') == 1
    assert "# To judge: the ball is round" in written

    old = written.replace("sphere-volume-en", "no-such-scenario")
    edited = "# My notes\n" + written.replace('"open"', '"right"') + "\n" + old
    file.write_text(edited, encoding="utf-8-sig")
    assert tool.main(arguments) == 1
    out = capsys.readouterr().out
    assert f"New answers to judge in {file}: 0" in out
    assert "| **all** | 3 | 1 | 0 | 2 | - |" in out
    assert "not used: 1" in out
    assert file.read_text(encoding="utf-8-sig") == edited

    file.write_text("[[judgment]]", encoding="utf-8")
    assert tool.main(arguments) == 2


@pytest.mark.parametrize("option", ["--judgments", "--page"])
def test_a_file_that_cannot_be_written_is_an_error_before_the_runs(
    option: str, sphere: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for target in (sphere / "missing" / "file", sphere):
        assert tool.main(["--scenarios", str(sphere), option, str(target)]) == 2
        shown = capsys.readouterr()
        assert "error: " in shown.err
        assert shown.out == ""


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
    assert tool.main(["--scenarios", str(sphere), "--recording", str(empty / "none.json")]) == 2
    with pytest.raises(SystemExit, match="2"):
        tool.main(["--unknown"])


def test_the_page_has_every_question_with_its_answers_and_values(
    sphere: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "page.md"
    assert tool.main(["--scenarios", str(sphere), "--page", str(target)]) == 0
    text = target.read_text(encoding="utf-8")
    scenarios = [x for file in load_scenarios(sphere).files.values() for x in file.scenario]
    for scenario in scenarios:
        assert text.count(f"### {scenario.question}\n") == 1
        assert all(value.calculation in text for value in scenario.values)
    assert "- Project: sphere, radius 40 mm; no alloy set; mold top set; analyses: " in text
    assert "no density and no gating inputs entered" in text
    assert "- Expected: 13.333 mm \u00b1 2 %, in SI units: r / 3 = 0.04 / 3" in text
    assert "Sphere r = 0.04: V = 4/3 pi r^3" in text
    assert text.count("**A**") == len(scenarios)
    assert "[[" not in text
    assert ENGLISH.note not in text


def test_the_page_names_the_inputs_of_every_project() -> None:
    files = tool.load_scenarios(tool.SCENARIOS).files
    projects = {name: tool._project(file.setup) for name, file in files.items()}
    assert "corners ((0 mm, 0 mm, 0 mm), (100 mm, 100 mm, 40 mm))" in projects["box_with_riser"]
    assert "mold top not set; no analysis" in projects["no_mold_top"]
    assert "zones selected as carrying a riser: 1;" in projects["four_cubes"]
    assert "no zone selected as carrying a riser" in projects["no_selected_risers"]
    assert "loss coefficient 0.5, loss coefficient range (0.4, 0.9)" in projects["gating"]
    assert "density 8000 kg/m\u00b3" in projects["gating"]


@pytest.mark.parametrize("option", ["--judgments", "--recording"])
def test_the_page_never_replaces_a_file(
    option: str, sphere: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "notes"
    file.write_text("# My notes\n", encoding="utf-8")
    assert tool.main(["--scenarios", str(sphere), option, str(file), "--page", str(file)]) == 2
    assert "error: " in capsys.readouterr().err
    assert file.read_text(encoding="utf-8") == "# My notes\n"


def test_the_page_knows_every_kind_of_scenario() -> None:
    assert set(tool._PAGE_ORDER) == set(get_args(Scenario.model_fields["kind"].annotation))


CLAIMS = "check for claims about freezing or trust (it can also reject an honest sentence)"
UNKNOWN = "not known whether it has a claim: rejected earlier, or too many findings"
STATEMENT = "place of a statement of the program, or text about it"
OTHER = "only other checks, such as those for numbers, comparisons and warnings"


@pytest.mark.parametrize(
    ("answer", "group"),
    [
        ("The riser freezes last.", CLAIMS),
        ("You can trust the modulus.", CLAIMS),
        ("The riser freezes last. It is 12 mm.", CLAIMS),
        ("It is twelve.", OTHER),
        ("Read this: [[program:trust]]", STATEMENT),
        (f"The riser freezes last.\n\n{ENGLISH.note}", UNKNOWN),
        ("The riser freezes last. " + "word " * 5000, UNKNOWN),
        ("The riser freezes last. " + "[[call-1:/a]] " * 300, UNKNOWN),
        (" ".join(f"{n} mm" for n in range(100, 200)) + " The riser freezes last.", UNKNOWN),
    ],
)
def test_the_first_rejection_is_counted_in_its_group(
    sphere: Path, capsys: pytest.CaptureFixture[str], answer: str, group: str
) -> None:
    # The second rejection has another reason, which must not be counted.
    second = "It is twelve." if group == CLAIMS else "The riser freezes last."
    assert replay(sphere, recorded(sphere, [[turn(answer), turn(second)]])) == 1

    out = capsys.readouterr().out
    assert "| rejected | 3 | 3 |" in out
    assert "| What rejected the first answer | Runs, 3 in all |" in out
    assert f"| {group} | 3 |" in out
    assert sum(f"| {name} |" in out for name in (CLAIMS, UNKNOWN, STATEMENT, OTHER)) == 1


def test_every_end_of_a_run_is_counted(sphere: Path, capsys: pytest.CaptureFixture[str]) -> None:
    claim = turn("The riser freezes last.")
    honest = turn("I cannot tell.")
    runs = [[claim, honest], [claim, claim], [claim], [honest]]
    runs += [[claim, turn("", "truncated")], [turn("", "truncated")]]

    assert replay(sphere, recorded(sphere, runs)) == 1

    out = capsys.readouterr().out
    assert "| answered | 6 | 3 |" in out
    assert "| rejected | 3 | 3 |" in out
    assert "| the recording ends here, record it again | 3 | 3 |" in out
    assert "| truncated | 6 | 3 |" in out
    assert "Runs, 12 in all |" in out
    assert "| freezing | 12 |" in out


def test_the_questions_about_freezing_and_trust_can_be_answered(
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tool.SCENARIOS.parent / "freezing_and_trust"

    assert tool.main(["--scenarios", str(folder)]) == 0
    assert "| **all** | 40 | 40 | 0 | 0 | - |" in capsys.readouterr().out
