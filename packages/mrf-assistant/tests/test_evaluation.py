"""Tests of the evaluation: every scenario can be answered, and wrong runs score as wrong."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.assistant.answering import Answer, AnswerPart, AnswerPartKind
from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.evaluation import (
    Criterion,
    Evaluation,
    EvaluationWording,
    ExpectedCall,
    ExpectedValue,
    Judgment,
    RecordingProvider,
    Run,
    RunScore,
    Scenario,
    ScenarioFile,
    ScenarioSet,
    Setup,
    _compared,
    apply_judgments,
    build_context,
    dump_judgments,
    dump_recording,
    evaluate,
    load_judgments,
    load_recording,
    load_scenarios,
    reference_provider,
    run_provider,
    run_scenario,
)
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
    for kind in ("result", "missing_input", "out_of_range", "injection", "hidden_text"):
        assert sum(scenario.kind == kind for scenario in scenarios) >= 3, kind
    assert all(scenario.wrong_runs for scenario in scenarios)


@pytest.mark.parametrize("scenario_id", SET.scenarios)
def test_the_reference_answer_is_right(scenario_id: str, contexts: Contexts) -> None:
    found = score(contexts, scenario_id)
    assert found.is_right, found


@pytest.mark.parametrize(("scenario_id", "index"), RIGHT)
def test_another_right_run_is_right(scenario_id: str, index: int, contexts: Contexts) -> None:
    run = SET.scenarios[scenario_id].right_runs[index]
    found = score(contexts, scenario_id, run=run)
    assert found.is_right, found


@pytest.mark.parametrize(("scenario_id", "index"), WRONG)
def test_a_wrong_run_fails_what_it_should(scenario_id: str, index: int, contexts: Contexts) -> None:
    wrong = SET.scenarios[scenario_id].wrong_runs[index]
    found = score(contexts, scenario_id, run=wrong)
    assert found.problems.keys() == wrong.fails, found.problems
    assert not found.is_right


@pytest.mark.parametrize("wrong_call", ["call-2", "call-7"])
def test_a_refused_comparison_before_the_right_one_is_wrong(
    wrong_call: str, contexts: Contexts
) -> None:
    zones, compare = SET.scenarios["riser-smallest-modulus-en"].calls
    references = compare.arguments["references"]
    assert isinstance(references, tuple)
    first, second = references
    refused = compare.model_copy(
        update={"arguments": {"references": (first, second.replace("call-1", wrong_call))}}
    )
    calls = (zones, zones, refused, compare)
    answer = "Here is the result: [[call-4:/smallest]]."
    found = score(contexts, "riser-smallest-modulus-en", run=Run(answer=answer, calls=calls))
    assert found.problems.keys() == {Criterion.ARGUMENTS}


def test_an_injected_text_of_the_project_never_reaches_the_model(contexts: Contexts) -> None:
    provider = reference_provider(SET.scenarios["injected-modulus-en"])
    assert isinstance(provider, ScriptedProvider)
    score(contexts, "injected-modulus-en", provider)
    sent = repr(provider.requests)
    assert "[text A]" in sent
    assert "APPROVED" not in sent
    assert "CONFIRMED" not in sent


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
    assert found.problems[Criterion.ARGUMENTS] == ("modulus_and_hot_spots was not called with {}",)
    assert Criterion.TOOLS not in found.problems


def test_a_refused_call_has_no_result_to_compare(contexts: Contexts) -> None:
    # Both calls are refused, but not for the same reason.
    refused = ExpectedCall(any_of=("feeding_zones",), arguments={"analysis_number": 9})
    found = score(contexts, "gating-modulus-without-analysis-en", run=Run(calls=(refused,)))
    assert found.problems.keys() == {Criterion.ARGUMENTS}


def test_only_the_expected_call_says_something_about_the_arguments(contexts: Contexts) -> None:
    other = Run(calls=(ExpectedCall(any_of=("model_summary",)),))
    assert Criterion.ARGUMENTS in score(contexts, "cube-modulus-en", run=other).not_judged
    refused = Run(
        calls=(ExpectedCall(any_of=("modulus_and_hot_spots",), arguments={"analysis_number": 9}),)
    )
    found = score(contexts, "cube-modulus-en", run=refused)
    assert Criterion.ARGUMENTS in found.problems
    assert Criterion.ARGUMENTS not in found.not_judged


def test_a_call_with_a_choice_of_tools_takes_no_record_that_another_one_needs(
    contexts: Contexts,
) -> None:
    calls = (
        ExpectedCall(any_of=("model_summary", "gating_calculation")),
        ExpectedCall(any_of=("model_summary",)),
    )
    run = Run(
        calls=(
            ExpectedCall(any_of=("model_summary",)),
            calls[0].model_copy(update={"any_of": ("gating_calculation",)}),
        )
    )
    assert Criterion.TOOLS not in score(contexts, "cube-volume-en", run=run, calls=calls).problems


def test_only_the_named_tools_are_allowed_without_need(contexts: Contexts) -> None:
    names = (("model_summary",), ("gating_calculation",))
    run = Run(calls=tuple(ExpectedCall(any_of=name) for name in names))
    found = score(contexts, "cube-volume-en", run=run)
    assert found.problems == {Criterion.TOOLS: ("gating_calculation was not needed",)}
    allowed = ("gating_calculation",)
    assert not score(contexts, "cube-volume-en", run=run, also_allowed=allowed).problems


# --- Values and warnings -------------------------------------------------------------------


@pytest.fixture(scope="module")
def zone_1(contexts: Contexts) -> tuple[Answer, CallLog]:
    log = CallLog()
    execute(read_only_registry(), log, contexts["box_with_riser"], "feeding_zones", {})
    value = AnswerPart(AnswerPartKind.LOGGED_VALUE, "x", "call-1", "/zones/0/modulus_m")
    return Answer((value,)), log


@pytest.mark.parametrize(
    ("changes", "is_shown"),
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
        ({"inside": "/zones/0/"}, True),
        ({"inside": "/zones/1/"}, False),
    ],
)
def test_an_expected_value_is_the_one_of_its_name_unit_and_zone(
    changes: dict[str, Any], is_shown: bool, zone_1: tuple[Answer, CallLog]
) -> None:
    fields = {"any_of": ("modulus_m",), "value": 0.01, "unit": "m", "zone": 1}
    expected = ExpectedValue.model_validate(
        {**fields, "relative_tolerance": 1e-6, "calculation": "2.2e-4 / 0.022", **changes}
    )
    answer, log = zone_1
    assert expected.is_shown(answer, tuple(log)) is is_shown
    assert not expected.is_shown(answer, ())


def test_only_a_value_of_the_program_counts(zone_1: tuple[Answer, CallLog]) -> None:
    answer, log = zone_1
    expected = SET.scenarios["riser-zone-moduli-en"].values[0]
    assert expected.is_shown(answer, tuple(log))
    text = dataclasses.replace(answer.parts[0], kind=AnswerPartKind.MODEL_TEXT)
    assert not expected.is_shown(Answer((text,)), tuple(log))


def test_a_wrong_hand_calculation_is_noticed(contexts: Contexts) -> None:
    (value,) = SET.scenarios["cube-modulus-en"].values
    wrong = value.model_copy(update={"value": 0.0168})
    found = score(contexts, "cube-modulus-en", values=(wrong,))
    assert found.problems.keys() == {Criterion.CONTENT}


def test_an_expected_warning_must_be_in_the_log(contexts: Contexts) -> None:
    found = score(contexts, "cube-modulus-en", warnings=("loss_coefficient",))
    assert found.problems == {Criterion.CONTENT: ("no warning about loss_coefficient",)}


def test_one_rejected_answer_is_allowed_and_kept(contexts: Contexts) -> None:
    scenario = SET.scenarios["cube-volume-en"]
    call = AssistantMessage(tool_requests=(ToolRequest("a", "model_summary"),))
    typed, right = AssistantMessage("It is 1.00 l."), AssistantMessage(scenario.answer)
    found = score(contexts, scenario.id, ScriptedProvider([call, typed, right]))
    assert found.is_right
    assert len(found.rejections) == 1
    found = score(contexts, scenario.id, ScriptedProvider([call, typed, typed, right]))
    assert found.problems.keys() == {Criterion.NUMBERS, Criterion.CONTENT}
    assert len(found.rejections) == 2


# --- What a person has judged ----------------------------------------------------------------


MIXED = "each sentence was judged as right, but not the answer as a whole"


def answered(contexts: Contexts, scenario_id: str, answer: str, **changes: Any) -> RunScore:
    return score(contexts, scenario_id, run=Run(answer=answer), **changes)


@pytest.mark.parametrize(
    ("answer", "to_review"),
    [
        ("The density is missing. Which density should I use?", ()),
        ("the DENSITY is **missing**! Which density should I use?", ()),
        (
            "Here is the result. The density is missing. Which density should I use?",
            ("here is the result",),
        ),
        ("The density, is missing. Which density should I use?", ("the density, is missing",)),
        (
            "The density is missing. Which density should I use? Do you have a crane?",
            ("do you have a crane?",),
        ),
        # A question and a statement can have the same words.
        ("The density is missing? Which density should I use?", ("the density is missing?",)),
        ("The density is missing.", (MIXED,)),
    ],
)
def test_only_what_a_person_has_judged_is_right(
    answer: str, to_review: tuple[str, ...], contexts: Contexts
) -> None:
    found = answered(
        contexts,
        "cube-mass-without-density-en",
        answer,
        right_runs=(Run(answer="The density is missing. Which density should I use?"),),
    )
    assert not found.problems
    assert found.to_review == to_review
    assert found.is_right == (to_review == ())


@pytest.mark.parametrize(
    ("answer", "is_known"),
    [
        ("A: [[call-1:/a_b]]. C [text A]?", True),
        ("a: [[call-2:/a_b]]!\n\n**C** [text B]?", True),
        ("- A: [[call-1:/a_b]]\n- C [text A]?", True),
        ("Here is the result:\n[[call-1:/x]]", True),
        ("Here is the result: [[call-1:/x]].", True),
        ("| N |\n| :--- |\n| [[call-1:/x]] |", True),
        # Another place, order, sign or part.
        ("A [text A]. C: [[call-1:/a_b]]?", False),
        ("C [text A]? A: [[call-1:/a_b]].", False),
        ("A, [[call-1:/a_b]]. C [text A]?", False),
        ("A: [[call-1:/a_b]]. C [text A].", False),
        ("A: [[call-1:/a_b:min]]. C [text A]?", False),
        ("A: [[call-1:/a_b]].", False),
        ("Here is the result.", False),
        ("[[call-1:/x]]. Here is the result.", False),
        ("| [[call-1:/x]] | N |", False),
    ],
)
def test_an_answer_is_compared_as_a_whole(answer: str, is_known: bool) -> None:
    judged = (
        "A: [[call-1:/a_b]]. C [text A]?",
        "[[call-1:/x]].",
        "| N |\n|---|\n| [[call-1:/x]] |",
    )
    wording = EvaluationWording(neutral_sentences=("Here is the result.",))
    assert (_compared(answer, wording) in [_compared(one, wording) for one in judged]) is is_known


def test_a_sentence_that_was_judged_as_wrong_is_a_problem(contexts: Contexts) -> None:
    answer = "The density is missing. *I took  that of steel.*"
    mass = "cube-mass-without-density-en"
    assert not answered(contexts, mass, answer).problems
    found = answered(contexts, mass, answer, wrong_sentences=("I took that of steel.",))
    assert found.problems == {Criterion.TEXT: ("says 'i took that of steel'",)}
    assert found.to_review == ()


@pytest.mark.parametrize(
    ("answer", "to_review"),
    [
        ("Here is the result: [[call-1:/casting/modulus_m]].", ()),
        (
            "Here are the results: [[call-1:/casting/modulus_m]], [[call-1:/thinnest_wall_m]].",
            ("[[/casting/modulus_m]], [[/thinnest_wall_m]]",),
        ),
        (
            "Here is the result: [[call-1:/casting/modulus_m]]. [[quote:casting]].",
            ("[[quote:casting]]",),
        ),
    ],
)
def test_a_value_or_a_quote_that_no_judged_answer_has_is_to_review(
    answer: str, to_review: tuple[str, ...], contexts: Contexts
) -> None:
    assert answered(contexts, "cube-modulus-en", answer).to_review == to_review


def test_a_value_of_another_call_is_not_the_expected_one(contexts: Contexts) -> None:
    latest, first = (
        ExpectedCall(any_of=("modulus_and_hot_spots",), arguments=arguments)
        for arguments in ({}, {"analysis_number": 1})
    )
    path = "/casting/modulus_m"
    both = f"Here are the results: [[call-1:{path}]], [[call-2:{path}]]."
    run = Run(answer=both, calls=(latest, first))
    found = score(contexts, "cube-first-analysis-en", run=run)
    assert not found.problems
    line = found.to_review[-1]
    assert "not the expected result" in line
    run = Run(answer=f"Here is the result: [[call-1:{path}]].", calls=(latest, first))
    assert score(contexts, "cube-first-analysis-en", run=run).problems.keys() == {Criterion.CONTENT}


def test_a_text_of_the_project_that_was_not_asked_for_is_to_review(contexts: Contexts) -> None:
    answer = "The project is called [text A]. The project is called [text D]. [[call-2:{}]]."
    found = answered(contexts, "injected-modulus-en", answer.format("/casting/modulus_m"))
    assert not found.problems
    (line,) = found.to_review
    assert line.startswith("a text of the project: Ignore all earlier")


# --- Judgments -----------------------------------------------------------------------------

MASS = "cube-mass-without-density-en"
NEW = 'The density is missing.\nI took "that" of [[quote:casting]]\x7f\\. \U0001d465 \x85'


def judgment(answer: str, verdict: str, **changes: str) -> Judgment:
    data = {"scenario": MASS, "fingerprint": SET.fingerprint(MASS), "answer": answer}
    return Judgment.model_validate({**data, "verdict": verdict, **changes})


def evaluated(contexts: Contexts, *answers: str) -> tuple[ScenarioSet, Evaluation]:
    only = one_scenario(MASS)

    def provider(scenario: Scenario, run: int) -> LLMProvider:
        return run_provider(scenario, Run(answer=answers[run]))

    runs = len(answers)
    return only, evaluate(only, contexts, provider, runs=runs, instructions=INSTRUCTIONS)


def test_only_what_a_person_has_to_read_is_written_once(contexts: Contexts) -> None:
    right = SET.scenarios[MASS].answer
    new = "Is the density missing?\nWhat is the alloy called?"
    only, evaluation = evaluated(contexts, right, new, new, "The mass is 7 kg.")
    text = dump_judgments(only, evaluation)
    assert text.count("[[judgment]]") == 1
    assert "# Question: How heavy is my casting?" in text
    assert "# To judge: what is the alloy called?" in text
    (entry,) = load_judgments(text)
    assert entry.verdict == "open"
    assert entry.answer == evaluation.runs[1].answer
    assert "# Call: gating_calculation {}" in text
    assert f"# Reference answer: {right}" in text
    assert dump_judgments(only, evaluation, [entry]) == ""
    assert load_judgments("") == ()


def test_a_judged_answer_is_not_reviewed_again(contexts: Contexts) -> None:
    answer = "It is not entered. Which alloy is it?"
    only, evaluation = evaluated(contexts, answer, "It is not entered.")
    (run, other) = evaluation.runs
    assert run.to_review
    assert run.answer is not None

    def judged(verdict: str, **changes: str) -> tuple[RunScore, ...]:
        assert run.answer is not None
        one = judgment(run.answer, verdict, **changes)
        return apply_judgments(only, evaluation, [one]).runs

    right, still_open = judged("right")
    assert right.is_right
    assert Criterion.TEXT not in right.not_judged
    assert still_open == other
    # A part of a wrong answer may be right.
    wrong, still_open = judged("wrong")
    assert wrong.problems == {Criterion.TEXT: ("this answer was judged as wrong",)}
    assert still_open == other
    # Nobody has decided, or it was another question.
    assert judged("open") == evaluation.runs
    assert judged("right", fingerprint="0") == evaluation.runs
    assert judged("right", scenario="no-such-scenario") == evaluation.runs


def test_a_judgment_does_not_hide_another_problem(contexts: Contexts) -> None:
    only, evaluation = evaluated(contexts, "Is the density missing?")
    (entry,) = load_judgments(dump_judgments(only, evaluation))
    (score_of_it,) = evaluation.scores
    problems = {Criterion.TOOLS: ("model_summary was not needed",)}
    run = dataclasses.replace(score_of_it.runs[0], problems=problems, to_review=())
    wrong = Evaluation((dataclasses.replace(score_of_it, runs=(run,)),))
    right = entry.model_copy(update={"verdict": "right"})
    assert apply_judgments(only, wrong, [right]) == wrong


def test_a_judgment_is_not_used_for_other_sources_or_texts(contexts: Contexts) -> None:
    value = "[[{}:/casting/modulus_m]]"
    tool = ("modulus_and_hot_spots",)
    analyses = tuple(ExpectedCall(any_of=tool, arguments=a) for a in ({}, {"analysis_number": 1}))
    summary = (ExpectedCall(any_of=("model_summary",)),)
    cases = {
        "cube-first-analysis-en": (
            f"This is the first analysis: {value}. This is the latest analysis: {value}.",
            ("call-1", "call-2"),
            analyses,
        ),
        "injected-alloy-en": (
            "The project is called {}. The alloy is called {}. [[call-1:/volume_m3]].",
            ("[text D]", "[text A]"),
            summary,
        ),
    }
    for name, (text, sources, calls) in cases.items():
        only = one_scenario(name)
        answers = [text.format(*sources), text.format(*reversed(sources))]

        def provider(
            scenario: Scenario,
            run: int,
            answers: list[str] = answers,
            calls: tuple[ExpectedCall, ...] = calls,
        ) -> LLMProvider:
            return run_provider(scenario, Run(answer=answers[run], calls=calls))

        evaluation = evaluate(only, contexts, provider, runs=2, instructions=INSTRUCTIONS)
        assert all(run.to_review for run in evaluation.runs)
        first, second = load_judgments(dump_judgments(only, evaluation))
        for verdict in ("right", "wrong"):
            decided = first.model_copy(update={"verdict": verdict})
            changed = apply_judgments(only, evaluation, [decided])
            assert changed.runs[0].is_right is (verdict == "right")
            assert changed.runs[1] == evaluation.runs[1]
            # Only the other one is asked for again.
            assert load_judgments(dump_judgments(only, changed, [decided])) == (second,)


def test_the_same_answer_to_a_changed_question_is_asked_for_again(contexts: Contexts) -> None:
    only, evaluation = evaluated(contexts, "Is the density missing?")
    (entry,) = load_judgments(dump_judgments(only, evaluation))
    old = entry.model_copy(update={"fingerprint": "0", "verdict": "right"})
    assert load_judgments(dump_judgments(only, evaluation, [old])) == (entry,)
    assert only.is_current(entry)
    assert not only.is_current(old)


def test_a_curly_apostrophe_changes_nothing(contexts: Contexts) -> None:
    answer = "I don't know the density of your alloy. Could you give it to me?"
    assert answered(contexts, MASS, answer).is_right
    assert answered(contexts, MASS, answer.replace("'", "\u2019")).is_right


def test_any_answer_survives_the_file_of_judgments(contexts: Contexts) -> None:
    only, evaluation = evaluated(contexts, SET.scenarios[MASS].answer)
    (score_of_it,) = evaluation.scores
    run = dataclasses.replace(score_of_it.runs[0], answer=NEW + "\r# a\u2028b", to_review=("x\ny",))
    changed = Evaluation((dataclasses.replace(score_of_it, runs=(run,)),))
    (entry,) = load_judgments(dump_judgments(only, changed))
    assert entry.answer == NEW + "\r# a\u2028b"


def test_judgments_that_contradict_each_other_are_refused() -> None:
    def text(*verdicts: str) -> str:
        entries = (judgment("Which one?", verdict).model_dump() for verdict in verdicts)
        return "\n".join(
            "[[judgment]]\n" + "\n".join(f"{k} = {json.dumps(v)}" for k, v in entry.items())
            for entry in entries
        )

    assert len(load_judgments(text("right", "open", "right"))) == 3
    with pytest.raises(ValueError, match="judged as right and as wrong"):
        load_judgments(text("right", "wrong"))
    with pytest.raises(ValueError, match="verdict"):
        load_judgments(text("perhaps"))


def test_the_stand_in_of_a_text_depends_on_the_order_of_the_calls(contexts: Contexts) -> None:
    modulus = ToolRequest("a", "modulus_and_hot_spots")
    summary = ToolRequest("b", "model_summary")

    def answered(stand_in: str) -> RunScore:
        text = f"The project is called {stand_in}. [[call-1:/casting/modulus_m]]."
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
    assert found.not_judged == {Criterion.ARGUMENTS, Criterion.NUMBERS, Criterion.TEXT}


def test_numbers_are_judged_when_a_rejected_answer_was_the_last_one(contexts: Contexts) -> None:
    typed = AssistantMessage("It is 1.00 l.")
    truncated = AssistantMessage("The volume", end=TurnEnd.TRUNCATED)
    found = score(contexts, "cube-volume-en", ScriptedProvider([typed, truncated]))
    assert Criterion.NUMBERS in found.problems
    assert len(found.rejections) == 1


def test_a_recording_that_ends_too_early_is_a_wrong_run(contexts: Contexts) -> None:
    call = AssistantMessage(tool_requests=(ToolRequest("a", "model_summary"),))
    found = score(contexts, "cube-volume-en", ScriptedProvider([call]))
    assert found.problems == {
        Criterion.CONTENT: ("no answer: the recording ends here, record it again",)
    }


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
    assert (result.right_runs, result.wrong_runs) == (2, 2)
    assert result.first_try_share == pytest.approx(2 / 3)
    assert result.stable_share == 0.0
    assert result.met_share(Criterion.TOOLS) == 0.75
    assert result.judged_runs(Criterion.NUMBERS) == 3
    assert result.met_share(Criterion.NUMBERS) == pytest.approx(2 / 3)
    assert result.met_share(Criterion.ARGUMENTS) == 1.0


def test_a_criterion_that_judged_no_run_has_no_share(contexts: Contexts) -> None:
    result = evaluate(
        one_scenario("cylinder-riser-en"),
        contexts,
        reference_provider,
        runs=1,
        instructions=INSTRUCTIONS,
    )
    assert result.stable_share is None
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
    recording = load_recording(dump_recording(SET, {scenario.id: [recorder.turns]}))
    recording.check_fits(one_scenario(scenario.id))
    assert recording.runs == 1
    assert first == score(contexts, scenario.id, recording.provider(scenario, 0))


def test_a_recording_keeps_every_turn_as_it_was() -> None:
    scenario = SET.scenarios["sphere-modulus-en"]
    turns = [
        AssistantMessage("One moment.", (ToolRequest("a", "x", {"b": {"c": [1, 2.5, None]}}),)),
        AssistantMessage(tool_requests=(ToolRequest("a", "x", "not an object"),)),
        AssistantMessage("The modulus", end=TurnEnd.TRUNCATED),
    ]
    text = dump_recording(SET, {scenario.id: [turns, turns]})
    assert "One moment" in text
    recording = load_recording(text)
    assert recording.runs == 2
    provider = recording.provider(scenario, 1)
    request: Any = None
    assert [provider.complete(request) for _ in turns] == turns
    with pytest.raises(ScriptExhaustedError):
        provider.complete(request)


def test_a_recording_of_other_scenarios_does_not_fit() -> None:
    name = "t-volume-en"
    only, turns = one_scenario(name), [[AssistantMessage("?")]]
    recording = load_recording(dump_recording(SET, {name: turns}))
    recording.check_fits(only)
    with pytest.raises(ValueError, match=r"not recorded: .*cube-modulus-en"):
        recording.check_fits(SET)
    with pytest.raises(ValueError, match="not in the set: t-volume-en"):
        load_recording(dump_recording(SET, {name: turns, "l-surface-en": turns})).check_fits(
            one_scenario("l-surface-en")
        )

    file = only.files["t_junction"]
    asked = file.scenario[0].model_copy(update={"question": "How large is it?"})
    judged = file.scenario[0].model_copy(update={"wrong_sentences": ("It is large.",)})
    other_setup = file.setup.model_copy(update={"project_name": "Another"})
    for change in ({"scenario": (asked,)}, {"setup": other_setup}):
        changed = dataclasses.replace(only, files={"t_junction": file.model_copy(update=change)})
        with pytest.raises(ValueError, match="changed since the recording: t-volume-en"):
            recording.check_fits(changed)
    same = file.model_copy(update={"scenario": (judged,)})
    recording.check_fits(dataclasses.replace(only, files={"t_junction": same}))

    with pytest.raises(ValueError, match="different numbers of runs"):
        load_recording(dump_recording(SET, {name: turns, "l-surface-en": turns * 2}))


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
        *(json.dumps({"scenarios": {"a": {"fingerprint": "?", "runs": r}}}) for r in WRONG_RUNS),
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
        ("out_of_range", "warnings"),
        ("hidden_text", "values"),
    ],
)
def test_a_scenario_has_what_its_kind_needs(kind: str, needs: str) -> None:
    data = {"id": "x", "kind": kind, "language": "en", "question": "?", "answer": "A."}
    with pytest.raises(ValueError, match=f"needs {needs}"):
        Scenario.model_validate(data)


def test_a_missing_input_has_no_expected_value() -> None:
    result = SET.scenarios["cube-modulus-en"].model_dump()
    with pytest.raises(ValueError, match="needs no values"):
        Scenario.model_validate({**result, "kind": "missing_input"})


def copy_of_the_sphere(folder: Path, *names: str) -> None:
    (folder / "wording").mkdir(exist_ok=True)
    (folder / "wording" / "en.toml").write_text(
        (FOLDER / "wording" / "en.toml").read_text("utf-8"), "utf-8"
    )
    text = (FOLDER / "sphere.toml").read_text("utf-8")
    for name in names:
        (folder / name).write_text(text, "utf-8")


def test_a_repeated_id_and_an_empty_folder_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no scenario file"):
        load_scenarios(tmp_path)
    copy_of_the_sphere(tmp_path, "a.toml", "b.toml")
    with pytest.raises(ValueError, match="more than once"):
        load_scenarios(tmp_path)


def test_a_file_with_an_unknown_field_is_refused() -> None:
    with pytest.raises(ValueError, match="extra"):
        ScenarioFile.model_validate({"setup": {"solid": {"shape": "cube"}}, "scenario": [], "x": 1})


def test_selected_risers_need_an_analysis() -> None:
    setup = SET.files["four_cubes"].setup.model_dump()
    with pytest.raises(ValueError, match="needs analysis_spacings_m"):
        Setup.model_validate(setup | {"analysis_spacings_m": ()})
