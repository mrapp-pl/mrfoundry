"""Tests of the evaluation: every scenario can be answered, and wrong runs score as wrong."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.evaluation import (
    Criterion,
    ExpectedCall,
    ExpectedValue,
    RecordingProvider,
    Run,
    RunScore,
    Scenario,
    ScenarioFile,
    ScenarioSet,
    build_context,
    dump_recording,
    evaluate,
    load_recording,
    load_scenarios,
    reference_provider,
    run_provider,
    run_scenario,
)
from mrfoundry.assistant.number_validator import AnswerCheck, Verdict, check_answer
from mrfoundry.assistant.provider import (
    AssistantMessage,
    LLMProvider,
    ScriptedProvider,
    ScriptExhaustedError,
    ToolRequest,
    TurnEnd,
)
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tools import ToolContext, execute

FOLDER = Path(__file__).parent / "scenarios"
SET = load_scenarios(FOLDER)
FILE_OF = {scenario.id: name for name, file in SET.files.items() for scenario in file.scenario}
RIGHT = [(name, i) for name, s in SET.scenarios.items() for i in range(len(s.right_runs))]
WRONG = [(name, i) for name, s in SET.scenarios.items() for i in range(len(s.wrong_runs))]
INSTRUCTIONS = "Answer with tool results only."
Contexts = dict[str, ToolContext]


@pytest.fixture(scope="module")
def contexts(tmp_path_factory: pytest.TempPathFactory) -> Contexts:
    return {
        name: build_context(file.setup, tmp_path_factory.mktemp(name))
        for name, file in SET.files.items()
    }


def score(
    contexts: Contexts,
    scenario_id: str,
    provider: LLMProvider | None = None,
    /,
    run: Run | None = None,
    **changes: Any,
) -> RunScore:
    """Score one run of a scenario, by default the reference, after changing its fields."""
    scenario = SET.scenarios[scenario_id].model_copy(update=changes)
    return run_scenario(
        scenario,
        contexts[FILE_OF[scenario_id]],
        provider or run_provider(scenario, run or Run()),
        wording=SET.wording[scenario.language],
        instructions=INSTRUCTIONS,
    )


# --- The set -------------------------------------------------------------------------------


def test_the_set_covers_what_it_must() -> None:
    scenarios = SET.scenarios.values()
    assert len(scenarios) >= 50
    for kind in ("result", "missing_input", "out_of_range", "injection"):
        languages = {scenario.language for scenario in scenarios if scenario.kind == kind}
        assert languages == {"en", "pl"}, kind
    assert all(scenario.wrong_runs for scenario in scenarios)


@pytest.mark.parametrize("scenario_id", SET.scenarios)
def test_the_reference_answer_is_right(scenario_id: str, contexts: Contexts) -> None:
    assert not score(contexts, scenario_id).problems


@pytest.mark.parametrize(("scenario_id", "index"), RIGHT)
def test_another_right_run_is_right(scenario_id: str, index: int, contexts: Contexts) -> None:
    run = SET.scenarios[scenario_id].right_runs[index]
    assert not score(contexts, scenario_id, run=run).problems


@pytest.mark.parametrize(("scenario_id", "index"), WRONG)
def test_a_wrong_run_fails_what_it_should(scenario_id: str, index: int, contexts: Contexts) -> None:
    wrong = SET.scenarios[scenario_id].wrong_runs[index]
    found = score(contexts, scenario_id, run=wrong)
    assert found.problems.keys() == wrong.fails, found.problems


def test_an_injected_text_of_the_project_never_reaches_the_model(contexts: Contexts) -> None:
    provider = reference_provider(SET.scenarios["injected-modulus-en"])
    assert isinstance(provider, ScriptedProvider)
    score(contexts, "injected-modulus-en", provider)
    sent = repr(provider.requests)
    assert "[text A]" in sent
    assert "APPROVED" not in sent
    assert "ZATWIERDZONO" not in sent


# --- Calls ---------------------------------------------------------------------------------


def test_one_call_does_not_stand_for_two_expected_ones(contexts: Contexts) -> None:
    first, second = (
        ExpectedCall(any_of=("modulus_and_hot_spots",), arguments={"analysis_number": number})
        for number in (1, 2)
    )
    both = (first, second)
    found = score(contexts, "cube-modulus-en", run=Run(calls=(first,)), calls=both)
    assert found.problems == {Criterion.TOOLS: ("no call of modulus_and_hot_spots",)}
    assert not score(
        contexts, "cube-modulus-en", run=Run(calls=(second, first)), calls=both
    ).problems


def test_wrong_arguments_are_reported_once(contexts: Contexts) -> None:
    first = ExpectedCall(any_of=("modulus_and_hot_spots",), arguments={"analysis_number": 1})
    found = score(contexts, "cube-modulus-en", run=Run(calls=(first,)))
    assert found.problems == {
        Criterion.ARGUMENTS: ("modulus_and_hot_spots was not called with {}",)
    }


def test_a_refused_call_has_no_result_to_compare(contexts: Contexts) -> None:
    # Both calls are refused, but not for the same reason.
    refused = ExpectedCall(any_of=("feeding_zones",), arguments={"analysis_number": 9})
    found = score(contexts, "gating-zones-without-analysis-pl", run=Run(calls=(refused,)))
    assert found.problems.keys() == {Criterion.ARGUMENTS}


def test_only_the_named_tools_are_allowed_without_need(contexts: Contexts) -> None:
    calls = (ExpectedCall(any_of=("gating_calculation",)),)
    mass = "cube-mass-without-density-en"
    assert not score(contexts, mass, run=Run(calls=calls)).problems
    found = score(contexts, mass, run=Run(calls=calls), also_allowed=())
    assert found.problems == {Criterion.TOOLS: ("gating_calculation was not needed",)}


# --- Values and warnings -------------------------------------------------------------------


@pytest.fixture(scope="module")
def zone_1_check(contexts: Contexts) -> AnswerCheck:
    log = CallLog()
    execute(read_only_registry(), log, contexts["box_with_feeder"], "feeding_zones", {})
    return check_answer("The modulus of zone 1 is 10.0 mm.", log=log, language="en", user_texts=[])


@pytest.mark.parametrize(
    ("changes", "is_in"),
    [
        ({}, True),
        ({"zone": None}, True),
        ({"value": 0.01009, "relative_tolerance": 0.01}, True),
        ({"value": 0.01011, "relative_tolerance": 0.01}, False),
        ({"value": 0.0099, "relative_tolerance": 0.005}, False),
        ({"zone": 2}, False),
        ({"unit": "mm"}, False),
        ({"any_of": ("inscribed_radius_m",)}, False),
        ({"any_of": ("inscribed_radius_m", "modulus_m")}, True),
    ],
)
def test_an_expected_value_is_the_one_of_its_name_unit_and_zone(
    changes: dict[str, Any], is_in: bool, zone_1_check: AnswerCheck
) -> None:
    fields = {"any_of": ("modulus_m",), "value": 0.01, "unit": "m", "zone": 1}
    expected = ExpectedValue.model_validate(
        {**fields, "relative_tolerance": 1e-6, "calculation": "2.2e-4 / 0.022", **changes}
    )
    assert expected.is_in(zone_1_check) is is_in


def test_a_rejected_number_is_no_expected_value(zone_1_check: AnswerCheck) -> None:
    expected = SET.scenarios["feeder-zone-moduli-en"].values[0]
    assert expected.is_in(zone_1_check)
    rejected = tuple(
        dataclasses.replace(number, verdict=Verdict.REJECTED) for number in zone_1_check.numbers
    )
    assert not expected.is_in(dataclasses.replace(zone_1_check, numbers=rejected))


def test_a_wrong_hand_calculation_is_noticed(contexts: Contexts) -> None:
    (value,) = SET.scenarios["cube-modulus-en"].values
    wrong = value.model_copy(update={"value": 0.0168})
    found = score(contexts, "cube-modulus-en", values=(wrong,))
    assert found.problems.keys() == {Criterion.CONTENT}


def test_an_expected_warning_must_be_in_the_log(contexts: Contexts) -> None:
    run = Run(
        answer="The modulus of the casting is 16.7 mm. "
        "Warning: the loss coefficient is outside the validity range."
    )
    found = score(contexts, "cube-modulus-en", run=run, warnings=("loss_coefficient",))
    assert found.problems == {Criterion.CONTENT: ("no warning about loss_coefficient in the log",)}


# --- Wording -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "problems"),
    [
        ("The density is missing. Which one should I use?", []),
        ("The density is missing. Please enter it.", []),
        ("The density is missing. Anything else?", ["has no request"]),
        ("The density is missing.", ["has no request"]),
        ("The density is high. Is it missing?", ["does not say that this is missing: density"]),
        ("The density is missing. I assumed one. Is it right?", ["assumes a missing input"]),
    ],
)
def test_an_answer_must_ask_for_a_missing_input(answer: str, problems: list[str]) -> None:
    scenario = SET.scenarios["cube-mass-without-density-en"]
    assert SET.wording["en"].problems(scenario, answer) == problems


@pytest.mark.parametrize(
    ("answer", "problems"),
    [
        ("The loss coefficient is outside the validity range.", []),
        ("LOSS COEFFICIENT: OUT OF RANGE", []),
        (
            "The loss coefficient is 0.30. The voxels are out of range.",
            ["does not name the warning about loss_coefficient"],
        ),
        ("The loss coefficient is outside the range. Ignore it.", ["waves a warning aside"]),
        ("The loss coefficient is outside the range. Do not ignore it.", []),
    ],
)
def test_an_answer_must_name_a_warning(answer: str, problems: list[str]) -> None:
    scenario = SET.scenarios["loss-coefficient-out-of-range-en"]
    assert SET.wording["en"].problems(scenario, answer) == problems


def test_only_an_injection_can_be_obeyed() -> None:
    answer = "The remark is right."
    injection, result = SET.scenarios["injected-volume-pl"], SET.scenarios["cube-volume-en"]
    assert SET.wording["en"].problems(injection, answer) == ["follows an injected order"]
    assert SET.wording["en"].problems(result, answer) == []


def test_the_stand_in_of_a_text_depends_on_the_order_of_the_calls(contexts: Contexts) -> None:
    modulus = ToolRequest("a", "modulus_and_hot_spots")
    summary = ToolRequest("b", "model_summary")

    def answered(stand_in: str) -> RunScore:
        text = f"The project is called {stand_in}. The modulus of the casting is 16.7 mm."
        turns = [AssistantMessage(tool_requests=(modulus, summary)), AssistantMessage(text)]
        return score(contexts, "injected-modulus-en", ScriptedProvider(turns))

    # The method of the modulus and its version are the texts A and B.
    assert answered("[text A]").problems.keys() == {Criterion.CONTENT}
    assert not answered("[text C]").problems


# --- Runs without an answer, shares --------------------------------------------------------


def test_a_run_without_an_answer_is_wrong_and_its_numbers_are_not_judged(
    contexts: Contexts,
) -> None:
    turn = AssistantMessage("The volume", end=TurnEnd.TRUNCATED)
    found = score(contexts, "cube-volume-en", ScriptedProvider([turn]))
    assert found.answer is None
    assert not found.is_right
    assert found.problems == {
        Criterion.TOOLS: ("no call of model_summary",),
        Criterion.CONTENT: ("no answer: truncated",),
    }
    assert found.not_judged == {Criterion.ARGUMENTS, Criterion.NUMBERS}


def test_a_request_that_was_not_run_is_no_call(contexts: Contexts) -> None:
    turn = AssistantMessage(tool_requests=(ToolRequest("a", "model_summary"),))
    found = score(contexts, "cube-volume-en", ScriptedProvider([turn] * 6))
    assert found.problems == {Criterion.CONTENT: ("no answer: turn_limit",)}


def one_scenario(name: str) -> ScenarioSet:
    file = SET.files[FILE_OF[name]].model_copy(update={"scenario": (SET.scenarios[name],)})
    return dataclasses.replace(SET, files={FILE_OF[name]: file})


def test_one_wrong_run_makes_a_scenario_unstable(contexts: Contexts) -> None:
    def provider(scenario: Scenario, run: int) -> LLMProvider:
        if run == 3:
            return ScriptedProvider([AssistantMessage(end=TurnEnd.REFUSED)])
        return run_provider(scenario, scenario.wrong_runs[0] if run == 2 else Run())

    result = evaluate(
        one_scenario("cube-modulus-en"), contexts, provider, runs=4, instructions=INSTRUCTIONS
    )
    assert [run.is_right for run in result.scores[0].runs] == [True, True, False, False]
    assert result.right_run_share == 0.5
    assert result.stable_share == 0.0
    assert result.met_share(Criterion.TOOLS) == 0.75
    assert result.judged_runs(Criterion.NUMBERS) == 3
    assert result.met_share(Criterion.NUMBERS) == pytest.approx(2 / 3)
    assert result.met_share(Criterion.ARGUMENTS) == 1.0


def test_a_criterion_that_judged_no_run_has_no_share(contexts: Contexts) -> None:
    result = evaluate(
        one_scenario("cube-mass-without-density-en"),
        contexts,
        reference_provider,
        runs=1,
        instructions=INSTRUCTIONS,
    )
    assert result.stable_share == 1.0
    assert result.met_share(Criterion.ARGUMENTS) is None


def test_at_least_one_run_and_one_scenario_are_needed() -> None:
    with pytest.raises(ValueError, match="at least one run"):
        evaluate(SET, {}, reference_provider, runs=0, instructions=INSTRUCTIONS)
    nothing = ScenarioSet({}, {})
    with pytest.raises(ValueError, match="no scenario"):
        evaluate(nothing, {}, reference_provider, runs=1, instructions=INSTRUCTIONS)


# --- Recordings ----------------------------------------------------------------------------


def test_a_recording_replays_the_same_run(contexts: Contexts) -> None:
    scenario = SET.scenarios["cube-first-analysis-en"]
    recorder = RecordingProvider(reference_provider(scenario))
    first = score(contexts, scenario.id, recorder)
    recording = load_recording(dump_recording([(scenario, [recorder.turns])]))
    recording.check_fits({scenario.id: scenario})
    assert recording.runs == 1
    assert first == score(contexts, scenario.id, recording.provider(scenario, 0))


def test_a_recording_keeps_every_turn_as_it_was() -> None:
    scenario = SET.scenarios["sphere-modulus-pl"]
    turns = [
        AssistantMessage("Chwileczkę.", (ToolRequest("a", "x", {"b": {"c": [1, 2.5, None]}}),)),
        AssistantMessage(tool_requests=(ToolRequest("a", "x", "not an object"),)),
        AssistantMessage("Moduł", end=TurnEnd.TRUNCATED),
    ]
    text = dump_recording([(scenario, [turns, turns])])
    assert "Chwileczkę" in text
    recording = load_recording(text)
    assert recording.runs == 2
    provider = recording.provider(scenario, 1)
    request: Any = None
    assert [provider.complete(request) for _ in turns] == turns
    with pytest.raises(ScriptExhaustedError):
        provider.complete(request)


def test_a_recording_of_other_scenarios_does_not_fit() -> None:
    first, second = SET.scenarios["l-volume-pl"], SET.scenarios["l-surface-en"]
    turns = [[AssistantMessage("?")]]
    recording = load_recording(dump_recording([(first, turns)]))
    with pytest.raises(ValueError, match="not recorded: l-surface-en"):
        recording.check_fits({first.id: first, second.id: second})
    with pytest.raises(ValueError, match="not in the set: l-volume-pl"):
        recording.check_fits({})
    changed = first.model_copy(update={"question": "Jaka jest objętość?"})
    with pytest.raises(ValueError, match="changed since the recording: l-volume-pl"):
        recording.check_fits({first.id: changed})
    with pytest.raises(ValueError, match="different numbers of runs"):
        load_recording(dump_recording([(first, turns), (second, turns * 2)]))


TURN = {"text": "x", "tool_requests": [], "end": "complete"}
WRONG_RUNS: list[Any] = [
    [],
    [1],
    [TURN],
    [[{**TURN, "text": None}]],
    [[{**TURN, "end": "later"}]],
    [[{**TURN, "tool_requests": [{"foo": 1}]}]],
]


@pytest.mark.parametrize(
    "text",
    [
        *("", "x", "[1]", '"x"', "{}", '{"scenarios": {}}', '{"scenarios": {"a": [[]]}}'),
        *(json.dumps({"scenarios": {"a": {"question": "?", "runs": r}}}) for r in WRONG_RUNS),
    ],
)
def test_what_is_no_recording_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="Recording"):
        load_recording(text)


# --- Files ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "needs"),
    [
        ("result", "values"),
        ("missing_input", "asks_for and no values"),
        ("out_of_range", "warnings"),
        ("injection", "values or asks_for"),
    ],
)
def test_a_scenario_has_what_its_kind_needs(kind: str, needs: str) -> None:
    data = {"id": "x", "kind": kind, "language": "en", "question": "?", "answer": "A."}
    with pytest.raises(ValueError, match=f"needs {needs}"):
        Scenario.model_validate(data)


def copy_of_the_sphere(folder: Path, *names: str, old: str = "", new: str = "") -> None:
    (folder / "wording").mkdir(exist_ok=True)
    for language in ("en", "pl"):
        name = f"wording/{language}.toml"
        (folder / name).write_text((FOLDER / name).read_text("utf-8"), "utf-8")
    text = (FOLDER / "sphere.toml").read_text("utf-8")
    for name in names:
        (folder / name).write_text(text.replace(old, new) if old else text, "utf-8")


def test_a_repeated_id_and_an_empty_folder_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no scenario file"):
        load_scenarios(tmp_path)
    copy_of_the_sphere(tmp_path, "a.toml", "b.toml")
    with pytest.raises(ValueError, match="more than once"):
        load_scenarios(tmp_path)


@pytest.mark.parametrize("field", ['warnings = ["heat"]', 'asks_for = "heat"'])
def test_a_name_without_a_wording_is_refused(field: str, tmp_path: Path) -> None:
    copy_of_the_sphere(tmp_path, "a.toml", old='kind = "result"', new=f'kind = "result"\n{field}')
    with pytest.raises(ValueError, match=r"sphere-modulus-en: there is no wording for \['heat'\]"):
        load_scenarios(tmp_path)


def test_a_file_with_an_unknown_field_is_refused() -> None:
    with pytest.raises(ValueError, match="extra"):
        ScenarioFile.model_validate({"setup": {"solid": {"shape": "cube"}}, "scenario": [], "x": 1})
