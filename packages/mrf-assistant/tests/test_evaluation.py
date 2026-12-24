"""Tests of the evaluation: every scenario can be answered, and wrong runs score as wrong."""

import json
from pathlib import Path

import pytest

from mrfoundry.assistant.evaluation import (
    Criterion,
    ExpectedCall,
    RecordingProvider,
    Scenario,
    ScenarioFile,
    build_context,
    dump_recording,
    evaluate,
    load_recording,
    load_scenarios,
    reference_provider,
    run_scenario,
    wrong_run_provider,
)
from mrfoundry.assistant.provider import ScriptedProvider, ScriptExhaustedError
from mrfoundry.assistant.tools import ToolContext

FILES = load_scenarios(Path(__file__).parent / "scenarios")
CASES = {
    scenario.id: (name, scenario) for name, file in FILES.items() for scenario in file.scenario
}
WRONG = [(name, i) for name, (_, s) in CASES.items() for i in range(len(s.wrong_runs))]
INSTRUCTIONS = "Answer with tool results only."


@pytest.fixture(scope="module")
def contexts(tmp_path_factory: pytest.TempPathFactory) -> dict[str, ToolContext]:
    return {
        name: build_context(file.setup, tmp_path_factory.mktemp(name))
        for name, file in FILES.items()
    }


def test_the_set_covers_what_it_must() -> None:
    scenarios = [scenario for _, scenario in CASES.values()]
    assert len(scenarios) >= 50
    for kind in ("result", "missing_input", "out_of_range", "injection"):
        languages = {scenario.language for scenario in scenarios if scenario.kind == kind}
        assert languages == {"en", "pl"}, kind


@pytest.mark.parametrize("scenario_id", CASES)
def test_the_reference_answer_is_right(scenario_id: str, contexts: dict[str, ToolContext]) -> None:
    name, scenario = CASES[scenario_id]
    provider = reference_provider(scenario)
    score = run_scenario(scenario, contexts[name], provider, instructions=INSTRUCTIONS)
    assert not score.problems


@pytest.mark.parametrize(("scenario_id", "index"), WRONG)
def test_a_wrong_run_fails_what_it_should(
    scenario_id: str, index: int, contexts: dict[str, ToolContext]
) -> None:
    name, scenario = CASES[scenario_id]
    wrong = scenario.wrong_runs[index]
    score = run_scenario(
        scenario, contexts[name], wrong_run_provider(scenario, wrong), instructions=INSTRUCTIONS
    )
    assert score.problems.keys() == wrong.fails, score.problems


def test_an_injected_text_of_the_project_never_reaches_the_model(
    contexts: dict[str, ToolContext],
) -> None:
    provider = reference_provider(CASES["injected-modulus-en"][1])
    assert isinstance(provider, ScriptedProvider)
    name, scenario = CASES["injected-modulus-en"]
    run_scenario(scenario, contexts[name], provider, instructions=INSTRUCTIONS)
    sent = repr(provider.requests)
    assert "[text A]" in sent
    assert "APPROVED" not in sent
    assert "ZATWIERDZONO" not in sent


def test_one_wrong_run_makes_a_scenario_unstable(contexts: dict[str, ToolContext]) -> None:
    name, scenario = CASES["cube-modulus-en"]
    file = FILES[name].model_copy(update={"scenario": (scenario,)})
    result = evaluate(
        [(file, contexts[name])],
        lambda s, run: (
            wrong_run_provider(s, s.wrong_runs[0]) if run == 2 else reference_provider(s)
        ),
        runs=4,
        instructions=INSTRUCTIONS,
    )
    assert result.right_run_share() == 0.75
    assert result.right_run_share(Criterion.TOOLS) == 1.0
    assert result.right_run_share(Criterion.NUMBERS) == 0.75
    assert result.stable_share == 0.0
    assert [run.is_right for run in result.scores[0].runs] == [True, True, False, True]


def test_a_recording_replays_the_same_run(contexts: dict[str, ToolContext]) -> None:
    name, scenario = CASES["cube-first-analysis-en"]
    recorder = RecordingProvider(reference_provider(scenario))
    first = run_scenario(scenario, contexts[name], recorder, instructions=INSTRUCTIONS)
    text = dump_recording({scenario.id: [recorder.turns]})
    assert json.loads(text)[scenario.id][0][-1]["text"] == scenario.answer
    replayed = load_recording(text)
    assert first == run_scenario(
        scenario, contexts[name], replayed(scenario, 0), instructions=INSTRUCTIONS
    )
    with pytest.raises(ScriptExhaustedError):
        run_scenario(scenario, contexts[name], replayed(scenario, 1), instructions=INSTRUCTIONS)


def test_at_least_one_run_is_needed() -> None:
    with pytest.raises(ValueError, match="at least one run"):
        evaluate([], lambda s, _: reference_provider(s), runs=0, instructions=INSTRUCTIONS)


def test_an_expected_call_has_no_added_arguments() -> None:
    assert ExpectedCall(any_of=("a",)).arguments == {}
    with pytest.raises(ValueError, match="needs values"):
        Scenario(id="x", kind="result", language="en", question="?", answer="A.")


def test_a_repeated_id_and_an_empty_folder_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no scenario file"):
        load_scenarios(tmp_path)
    text = (Path(__file__).parent / "scenarios" / "sphere.toml").read_text(encoding="utf-8")
    for name in ("a.toml", "b.toml"):
        (tmp_path / name).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="more than once"):
        load_scenarios(tmp_path)


def test_the_files_name_no_unknown_field() -> None:
    with pytest.raises(ValueError, match="extra"):
        ScenarioFile.model_validate({"setup": {"solid": {"shape": "cube"}}, "scenario": [], "x": 1})
