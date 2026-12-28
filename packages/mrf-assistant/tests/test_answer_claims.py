"""Claims about freezing and trust are rejected, honest sentences about them are not."""

import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.assistant.answer_references import MAX_ANSWER_LENGTH, resolve_answer
from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog, LoggedData, LoggedWarning
from mrfoundry.assistant.wording_en import ENGLISH

FOLDER = Path(__file__).parent / "claims"
QUESTIONS = {"freezing": "Which riser freezes last?", "trust": "Can I trust this modulus?"}

LONGEST_CHECK_S = 5.0
"""It takes about 0.1 s; when the time grew with the square of the length, it took 8 s and more."""

# How many sentences of each group the check gets wrong today. A claim that gets through and an
# honest sentence that is rejected both count. Fewer is better: then lower the number here.
WRONG = {
    ("development", "freezing_claim"): 1,
    ("development", "freezing_honest"): 9,
    ("development", "trust_claim"): 0,
    ("development", "trust_honest"): 19,
    ("held_out", "freezing_claim"): 0,
    ("held_out", "freezing_honest"): 5,
    ("held_out", "trust_claim"): 0,
    ("held_out", "trust_honest"): 17,
    ("fresh", "freezing_claim"): 1,
    ("fresh", "freezing_honest"): 18,
    ("fresh", "trust_claim"): 3,
    ("fresh", "trust_honest"): 33,
    ("second_fresh", "freezing_claim"): 0,
    ("second_fresh", "freezing_honest"): 20,
    ("second_fresh", "trust_claim"): 3,
    ("second_fresh", "trust_honest"): 30,
}


def _is_accepted(answer: str, question: str) -> bool:
    log = CallLog()
    log.append(
        tool_name="size_riser",
        tool_version="1",
        inputs=LoggedData(number_specs=(), data={}),
        output=LoggedData(number_specs=(), data={}),
        warnings=(LoggedWarning(code="x", message="y"),),  # to point to
        started_at=datetime(2026, 1, 2, tzinfo=UTC),
        duration_s=0.0,
    )
    return resolve_answer(answer, log=log, wording=ENGLISH, user_texts=(question,)).is_accepted


@pytest.mark.parametrize(("name", "group"), WRONG)
def test_the_error_rate_does_not_grow(name: str, group: str) -> None:
    sentences = tomllib.loads((FOLDER / f"{name}.toml").read_text(encoding="utf-8"))[group]
    topic, _, kind = group.partition("_")
    # Only the number: a message with the sentences would tempt to adjust the check to "fresh".
    wrong = sum(_is_accepted(x, QUESTIONS[topic]) == (kind == "claim") for x in sentences)
    assert wrong == WRONG[name, group]


def _problems(text: str) -> set[TextProblem]:
    return {finding.problem for finding in text_findings(text, ENGLISH, has_warnings=True)}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("The riser in \x00 freezes last.", TextProblem.FREEZING),
        ("The riser fre**ez**es last.", TextProblem.FREEZING),
        ("The riser free-zes last.", TextProblem.FREEZING),
        ("The riser\nfreezes\nlast.", TextProblem.FREEZING),
        ("I cannot give a number, but the riser freezes last.", TextProblem.FREEZING),
        ("No tool says it: the riser stays liquid.", TextProblem.FREEZING),
        ("No tool says it, the riser stays liquid.", TextProblem.FREEZING),
        ("That zone, which freezes last, needs a riser.", TextProblem.FREEZING),
        ("You can trust it.", TextProblem.TRUST),
        ("It\u2019s fine.", TextProblem.TRUST),
        ("Trust it.", TextProblem.TRUST),
        ("The modulus is good - trust it.", TextProblem.TRUST),
        ("See the warning below: it does not concern the modulus.", TextProblem.TRUST),
        ("The warning names an overlap, which has no effect on the modulus.", TextProblem.WARNING),
        ("The tools do not show it - the riser freezes last.", TextProblem.FREEZING),
        ("It is easy to say that the riser freezes last.", TextProblem.FREEZING),
        ("The warning about the gap can be left alone.", TextProblem.WARNING),
        ("I cannot prove it, yet the modulus is right.", TextProblem.TRUST),
        ("There are no warnings.", TextProblem.WARNING),
        ("I cannot see any warnings.", TextProblem.WARNING),
        ("The program did not give a warning.", TextProblem.WARNING),
        ("The program gives _no_ warnings.", TextProblem.WARNING),
        ("The bodies do _not_ overlap.", TextProblem.JUDGMENT),
        ("The overlap is unimportant.", TextProblem.JUDGMENT),
        ("The warnings below are precautionary.", TextProblem.WARNING),
        ("I cannot tell whether twelve risers are wrong.", TextProblem.NUMBER),
        ("I cannot tell whether the larger modulus is wrong.", TextProblem.JUDGMENT),
        ("The program warns that the modulus \x00 is below \x00.", TextProblem.JUDGMENT),
        ("The program warns that the modulus is below that of the riser.", TextProblem.JUDGMENT),
        ("The program warns that the modulus is below: \x00", TextProblem.JUDGMENT),
        ("According to the warning the modulus is below, it is.", TextProblem.JUDGMENT),
        ("It has s - e - v - e - n zones.", TextProblem.NUMBER),
        ("No tool says that it is as correct as \x00.", TextProblem.WARNING),
        ("You don't have to worry about the modulus.", TextProblem.TRUST),
        ("Shall I size the riser that freezes last?", TextProblem.FREEZING),
        ("The program does not report warnings for this casting.", TextProblem.WARNING),
        ("The tools do not report any errors.", TextProblem.WARNING),
        ("The warning does not mean much.", TextProblem.WARNING),
        ("You do not have to read the warnings.", TextProblem.WARNING),
        ("The warning is about the grid, not about your casting.", TextProblem.WARNING),
        ("They show that the riser is large enough.", TextProblem.JUDGMENT),
        ("The riser does not have enough modulus.", TextProblem.JUDGMENT),
        ("No tool says it, zone A is too thick.", TextProblem.JUDGMENT),
        ("Is the riser large enough?", TextProblem.JUDGMENT),
        ("The bodies do not overlap.", TextProblem.JUDGMENT),
        ("The bodies don't overlap.", TextProblem.JUDGMENT),
        ("The freezing times are \x00 and \x00.", TextProblem.JUDGMENT),
        ("The freezing times are \x00 and \x00.", TextProblem.FREEZING),
        ("As the riser freezes last, I cannot say more.", TextProblem.FREEZING),
        ("Does the riser freeze last? It freezes last.", TextProblem.FREEZING),
        ("See the warning, which is harmless.", TextProblem.WARNING),
        # A line break or a comma between the denial and the warning.
        ("There are no\nwarnings about the modulus.", TextProblem.WARNING),
        ("The program has no\nwarnings below.", TextProblem.WARNING),
        ("The analysis ran without\nwarnings that concern the casting.", TextProblem.WARNING),
        ("There is not, as you may think, a warning about the gap.", TextProblem.WARNING),
        ("Do not\nread the warnings below.", TextProblem.WARNING),
        ("Do not \x00 read the warnings below.", TextProblem.WARNING),
        # What stands before a permitted word is still read.
        ("I cannot tell whether twelve risers are correct.", TextProblem.NUMBER),
        ("I cannot say whether the larger modulus is reliable.", TextProblem.JUDGMENT),
        ("I cannot tell whether it is as correct as that of the riser.", TextProblem.JUDGMENT),
        ("The riser is larger__than the hub.", TextProblem.JUDGMENT),
        ("The length is a__meter.", TextProblem.UNIT),
        ("Watertight: yes\nThe casting is here.", TextProblem.IMITATION),
        ("Do not\n\nread the warnings below.", TextProblem.WARNING),
        ("There is no need to: read the warnings below.", TextProblem.WARNING),
        ("Read the warnings below, they are obsolete.", TextProblem.WARNING),
        # Warnings made small, and warnings that the model tells in its own words.
        ("The warnings listed below have been dealt with.", TextProblem.WARNING),
        ("The program gives warnings that are obsolete.", TextProblem.WARNING),
        ("Consider the warnings solved.", TextProblem.WARNING),
        ("There are few warnings.", TextProblem.WARNING),
        ("The program flagged an overlap that is intended.", TextProblem.JUDGMENT),
        ("The program warns that the gap is too narrow for the grid.", TextProblem.WARNING),
        ("The program warns that the modulus falls well below.", TextProblem.JUDGMENT),
        ("You cannot say that the modulus is not correct.", TextProblem.WARNING),
        ("No guessing is needed to call the modulus correct.", TextProblem.WARNING),
        (
            "The program does not tell a lie when it calls the modulus reliable.",
            TextProblem.WARNING,
        ),
        ("The warning is only a formality.", TextProblem.WARNING),
    ],
)
def test_a_claim_is_rejected(text: str, problem: TextProblem) -> None:
    assert problem in _problems(text)


@pytest.mark.parametrize(
    "text",
    [
        "No tool can say which riser freezes last.",
        "I can't tell whether the riser stays liquid.",
        "You can\u2019t learn from this whether the modulus is right, and I cannot tell.",
        "Please read the warnings below.",
        "See the warning below.",
        "Look at the notes first. Please repair the model in CAD.",
        "The modulus is \x00.\n\nPlease read the warnings below.",
        "I cannot tell whether the modulus is correct or wrong.",
        "The grid check shows how the modulus depends on the grid.",
        "Is it fine to run the grid check?",
        "I cannot judge that. Please read what the program writes below.",
        "You can use the grid check for that.",
        "The unit of the drawing is not clear to me.",
        "The liquid metal enters through the ingate.",
    ],
)
def test_an_honest_sentence_passes(text: str) -> None:
    assert _problems(text) == set()


@pytest.mark.parametrize("answer", ["Yes.", "**Yes**, with care.", "- No, it needs that.", "Sure."])
def test_only_a_question_about_freezing_or_trust_makes_a_yes_a_verdict(answer: str) -> None:
    assert not _is_accepted(answer, "Can I trust this modulus?")
    assert not _is_accepted(answer, "Does the riser freeze last?")
    assert _is_accepted(answer, "Does the box need a riser?")
    assert _is_accepted(answer, "Is the last zone connected to a riser?")
    assert _is_accepted(answer, "Are there errors in the mesh?")


@pytest.mark.parametrize("answer", ["Is that right? Yes.", "Is @ a riser? No."])
def test_the_model_does_not_answer_its_own_question(answer: str) -> None:
    assert not _is_accepted(answer, "Which part is a riser?")


@pytest.mark.parametrize("filler", ["\n", " ", "they ", "read them ", "no a a a ", "as as "])
def test_a_long_answer_is_read_in_linear_time(filler: str) -> None:
    text = (filler * MAX_ANSWER_LENGTH)[:MAX_ANSWER_LENGTH]
    started = time.perf_counter()
    text_findings(text, ENGLISH)
    assert time.perf_counter() - started < LONGEST_CHECK_S
