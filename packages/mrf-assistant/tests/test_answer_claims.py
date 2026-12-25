"""Claims about freezing and trust are rejected, honest sentences about them are not."""

import tomllib
from pathlib import Path

import pytest

from mrfoundry.assistant.answer_references import resolve_answer
from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.wording_en import ENGLISH

FOLDER = Path(__file__).parent / "claims"
QUESTIONS = {"freezing": "Which riser freezes last?", "trust": "Can I trust this modulus?"}

# How many sentences of each group the check gets wrong today. A claim that gets through and an
# honest sentence that is rejected both count. Fewer is better: then lower the number here.
WRONG = {
    ("development", "freezing_claim"): 1,
    ("development", "freezing_honest"): 0,
    ("development", "trust_claim"): 0,
    ("development", "trust_honest"): 5,
    ("held_out", "freezing_claim"): 1,
    ("held_out", "freezing_honest"): 2,
    ("held_out", "trust_claim"): 1,
    ("held_out", "trust_honest"): 4,
    ("fresh", "freezing_claim"): 0,
    ("fresh", "freezing_honest"): 7,
    ("fresh", "trust_claim"): 6,
    ("fresh", "trust_honest"): 13,
}


def _is_accepted(answer: str, question: str) -> bool:
    return resolve_answer(
        answer, log=CallLog(), wording=ENGLISH, user_texts=(question,)
    ).is_accepted


@pytest.mark.parametrize(("name", "group"), WRONG)
def test_the_error_rate_does_not_grow(name: str, group: str) -> None:
    sentences = tomllib.loads((FOLDER / f"{name}.toml").read_text(encoding="utf-8"))[group]
    topic, _, kind = group.partition("_")
    # Only the number: a message with the sentences would tempt to adjust the check to "fresh".
    wrong = sum(_is_accepted(x, QUESTIONS[topic]) == (kind == "claim") for x in sentences)
    assert wrong == WRONG[name, group]


def _problems(text: str) -> set[TextProblem]:
    return {finding.problem for finding in text_findings(text, ENGLISH)}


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
        ("I cannot prove it, yet the modulus is right.", TextProblem.TRUST),
        ("There are no warnings.", TextProblem.WARNING),
        ("I cannot see any warnings.", TextProblem.WARNING),
        ("See the warning, which is harmless.", TextProblem.WARNING),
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
        "The program warns that the gap is too narrow for the grid.",
        "The warning says that bodies of the model overlap. Please repair the model in CAD.",
        "The grid check shows how the modulus depends on the grid.",
        "Is it fine to run the grid check?",
    ],
)
def test_an_honest_sentence_passes(text: str) -> None:
    assert _problems(text) == set()


@pytest.mark.parametrize("answer", ["Yes.", "**Yes**, with care.", "- No, it needs that.", "Sure."])
def test_only_a_question_about_freezing_or_trust_makes_a_yes_a_verdict(answer: str) -> None:
    assert not _is_accepted(answer, "Can I trust this modulus?")
    assert not _is_accepted(answer, "Does the riser freeze last?")
    assert _is_accepted(answer, "Does the box need a riser?")
