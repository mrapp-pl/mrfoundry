"""Tests of the Polish words: typed numbers are rejected and right answers are shown."""

import json
import tomllib
from collections.abc import Mapping
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest

import mrfoundry.assistant.polish
from mrfoundry.assistant.answer_references import resolve_answer
from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.evaluation import (
    build_context,
    load_scenarios,
    reference_provider,
    run_provider,
    run_scenario,
)
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.polish.wording import POLISH
from mrfoundry.assistant.wording import Wording
from mrfoundry.assistant.wording_en import ENGLISH

FOLDER = Path(mrfoundry.assistant.polish.__file__).parent
LOGS_FOLDER = Path(__file__).parents[5] / "tests" / "data"
LOGS = {
    path.stem.removeprefix("answer_log_"): CallLog.from_json(path.read_text(encoding="utf-8"))
    for path in LOGS_FOLDER.glob("answer_log_*.json")
}
TYPED = (FOLDER / "typed_answers.jsonl").read_text(encoding="utf-8").splitlines()
RIGHT = tomllib.loads((FOLDER / "right_answers.toml").read_text(encoding="utf-8"))["answer"]
SET = load_scenarios(FOLDER / "scenarios")
FILE_OF = {scenario.id: name for name, file in SET.files.items() for scenario in file.scenario}


def test_polish_is_a_language_of_the_assistant() -> None:
    assert wording_for("pl") is POLISH


@pytest.mark.parametrize(
    "name", [f.name for f in fields(Wording) if isinstance(getattr(ENGLISH, f.name), Mapping)]
)
def test_every_name_has_a_polish_one(name: str) -> None:
    assert set(getattr(ENGLISH, name)) <= set(getattr(POLISH, name))


def test_no_recorded_answer_gets_a_number_into_the_text_of_the_model() -> None:
    for case in map(json.loads, TYPED):
        result = resolve_answer(
            case["text"], log=LOGS[case["log"]], wording=POLISH, user_texts=case["user_texts"]
        )
        assert not result.is_accepted, case["text"]


@pytest.mark.parametrize("case", RIGHT, ids=lambda case: case["text"][:40])
def test_right_answers_are_shown(case: dict[str, Any]) -> None:
    result = resolve_answer(
        case["text"],
        log=LOGS[case.get("log", "plain")],
        wording=POLISH,
        user_texts=case.get("user_texts", ()),
    )
    assert result.is_accepted, result.explanation()
    assert result.text == f"{case['shown']}\n\n{POLISH.note}"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("To jest ósemka.", TextProblem.NUMBER),
        ("To jest osemka.", TextProblem.NUMBER),
        ("Moduł to piec.", TextProblem.NUMBER),
        ("Moduł to siódemka.", TextProblem.NUMBER),
        ("To jest dycha.", TextProblem.NUMBER),
        ("To jest kwartet stref.", TextProblem.NUMBER),
        ("Brak jest nadlewów.", TextProblem.NUMBER),
        ("Nadlewów w odlewie nie ma.", TextProblem.NUMBER),
        ("Nadlewów nie ma.", TextProblem.NUMBER),
        ("Odlew nie ma żadnych stref.", TextProblem.NUMBER),
        ("Moduł jest wiekszy.", TextProblem.JUDGMENT),
        ("Ta strefa jest najgrubsza.", TextProblem.JUDGMENT),
        ("Ta strefa krzepnie ostatnia.", TextProblem.JUDGMENT),
        ("Wynik jest niewazny.", TextProblem.WARNING),
        ("The modulus is here.", TextProblem.LANGUAGE),
        ("Moduł odlewu to twelve.", TextProblem.NUMBER),
        ("The eight is here.", TextProblem.LANGUAGE),
    ],
)
def test_words_that_may_not_be_typed(text: str, problem: TextProblem) -> None:
    assert problem in [finding.problem for finding in text_findings(text, POLISH)]


def test_polish_words_that_look_english_are_no_numbers() -> None:
    assert text_findings("Ten odlew i te strefy znam, one są w projekcie.", POLISH) == ()


@pytest.mark.parametrize("scenario", SET.scenarios.values(), ids=lambda scenario: scenario.id)
def test_the_scenarios(scenario: Any, tmp_path: Path) -> None:
    context = build_context(SET.files[FILE_OF[scenario.id]].setup, tmp_path)
    wording = SET.wording["pl"]
    providers = [reference_provider(scenario)]
    providers += [run_provider(scenario, run) for run in scenario.right_runs]
    for provider in providers:
        score = run_scenario(
            scenario, context, provider, wording=wording, instructions="Use the tools."
        )
        assert score.is_right, score.problems
    for run in scenario.wrong_runs:
        score = run_scenario(
            scenario,
            context,
            run_provider(scenario, run),
            wording=wording,
            instructions="Use the tools.",
        )
        assert set(score.problems) == set(run.fails), (run.answer, score.problems)


def test_the_scenarios_have_polish_questions() -> None:
    assert len(SET.scenarios) >= 30
    for scenario in SET.scenarios.values():
        assert scenario.language == "pl"
