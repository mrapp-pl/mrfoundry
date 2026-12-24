"""What the model may not write itself: numbers, units, comparisons and warnings."""

import dataclasses
import json
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.wording_en import ENGLISH

DATA = Path(__file__).parent / "data"


def _problems(text: str) -> set[TextProblem]:
    return {finding.problem for finding in text_findings(text, ENGLISH)}


def test_every_recorded_answer_with_a_typed_number_is_rejected() -> None:
    """The answers come from people and agents that attacked a check of typed numbers."""
    lines = (DATA / "typed_answers.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines]
    assert len(cases) > 700
    accepted = [case["text"] for case in cases if not text_findings(case["text"], ENGLISH)]
    assert accepted == []


def test_no_digit_of_any_script_passes() -> None:
    numeric = [chr(code) for code in range(sys.maxunicode + 1) if chr(code).isnumeric()]
    assert len(numeric) > 1000
    passed = [
        unicodedata.name(char)
        for char in numeric
        if not text_findings(f"The modulus is {char} here.", ENGLISH)
    ]
    assert passed == []


@pytest.mark.parametrize(
    "text",
    [
        "The modulus is twelve.",
        "The modulus is tw**el**ve.",
        "It is twenty-\none long.",
        "It is t-w-e-l-v-e.",
        "It is XII.",
        "Half of it.",
        "Both risers are open.",
        "a dozen risers",
        "in the forties",
        "The radius is xlii.",
        "The answer isfive.",
        "The pour time is aroundtwelve.",
        "The pour time is elevn.",
        "No risers are needed.",
        "It does not have any large risers.",
        "The modulus is twel ve.",
        "The modulus is twel\u2013ve.",
        "The modulus is (tw)elve.",
        "The modulus is twel've.",
        "The modulus is fi\nve.",
        "The modulus is tenmm.",
        "The modulus is TenMm.",
        "The modulus is lO.",
        "The modulus is tweIve.",
        "It is zone iv.",
        "The modulus is xii.",
        "There are ||||| risers.",
        "Risers: * * * * *",
        "Risers: ooooo",
        "Risers: !!!!!",
        "Risers:\n| | | | | |",
    ],
)
def test_number_words_are_rejected(text: str) -> None:
    assert _problems(text) & {TextProblem.NUMBER, TextProblem.CHARACTER}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("The length is in mm.", TextProblem.UNIT),
        ("The time is in milliseconds.", TextProblem.UNIT),
        ("The note at the end can be left out.", TextProblem.WARNING),
        ("The result is valid.", TextProblem.WARNING),
        ("The riser is large enough.", TextProblem.JUDGMENT),
        ("The velocity exceeds it.", TextProblem.JUDGMENT),
        ("There are no warnings.", TextProblem.WARNING),
        ("The modulus\u200b is fine.", TextProblem.CHARACTER),
        ("The \u043codulus.", TextProblem.CHARACTER),
        ("<b>Riser</b>", TextProblem.CHARACTER),
        ("~~not~~", TextProblem.CHARACTER),
    ],
)
def test_other_typed_claims_are_rejected(text: str, problem: TextProblem) -> None:
    assert problem in _problems(text)


@pytest.mark.parametrize(
    "text",
    [
        "The casting has several feeding zones. This means that it needs a riser.",
        "Which alloy do you pour? I can't size the riser without it.",
        "Steps:\n\n1. Choose an alloy.\n2. Check the model.",
        "The mold often has a mix of mild sand. I can dim the lid. You need a thermocouple.",
        "1) \x00\n2) \x00",
        "1. Choose an alloy.\n   It is up to you.\n\n2. Check the model.",
        "The alloy is open ... tell me which.\n\n---\n\n**Then** I size the riser.",
        "| Zone | Result |\n| :--- | ---: |\n| | \x00 |",
        "**Result**\n\n| Zone | Result |\n|---|---|\n| \x00 | \x00 |",
    ],
)
def test_plain_sentences_pass(text: str) -> None:
    assert text_findings(text, ENGLISH) == ()


@pytest.mark.parametrize(
    "text",
    [
        "The margin is\n1) fine",
        "2. Choose an alloy.",
        "Steps:\n1. Choose.\n3. Check.",
        "Riser count:\n1. ",
        "The number of risers is:\n1. That is all.",
        "Steps:\n1. Choose.\n2. Check.\n\nThe number of risers is\n3. That is final.",
        "The factor is 1. fine",
    ],
)
def test_a_digit_is_a_list_number_only_in_a_list_that_counts(text: str) -> None:
    assert _problems(text) == {TextProblem.CHARACTER}


@pytest.mark.parametrize(
    "text",
    [
        "Mora ha trii zonuk.",
        "The casting is here. Mora ha trii zonuk.",
        "Mora trii zonuk.",
        "| Mora ha trii zonuk | here |",
    ],
)
def test_text_in_another_language_is_rejected(text: str) -> None:
    """The number words of that language are not known, so they would pass."""
    assert _problems(text) == {TextProblem.LANGUAGE}


@given(
    st.sampled_from(["twelve", "seven", "half", "both", "mm", "larger", "warning"]),
    st.sampled_from([str.upper, str.title, str.lower]),
    st.sampled_from([" ", "\n", "(", "**", "\x00", "|", "\u201c", "\u2014"]),
)
def test_case_and_neighbors_do_not_hide_a_word(
    word: str, change: Callable[[str], str], neighbor: str
) -> None:
    found = text_findings(f"It is{neighbor}{change(word)}{neighbor}here", ENGLISH)
    assert {finding.problem for finding in found} - {TextProblem.LANGUAGE}


@pytest.mark.parametrize(
    "text",
    [
        "watertight of the model: no",
        "**Watertight:** No.",
        "| Watertight | yes |",
        "Is it fed = yes (entered)",
        "you wrote: \u201cThe alloy is fine.\u201d",
    ],
)
def test_the_model_cannot_write_like_the_program(text: str) -> None:
    assert TextProblem.IMITATION in {finding.problem for finding in text_findings(text, ENGLISH)}


@pytest.mark.parametrize(
    "text",
    [
        "No. The alloy is open.",
        "Yes, it is: no doubt about it.",
        "You wrote about a wall: \x00. Please check it.",
    ],
)
def test_only_the_form_of_the_program_is_an_imitation(text: str) -> None:
    assert text_findings(text, ENGLISH) == ()


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        (
            "The thickness of the thinnest wall is not entered.",
            "The thickness of the thinnest wall is large enough.",
        ),
        (
            "The uncertainty of the thinnest wall is not available.",
            "Zone A has the thickness of the thinnest wall.",
        ),
        (
            "The height above the gate is not entered.",
            "The metal is at a height above the gate.",
        ),
        (
            "The heights above the reference gate are not known, so I cannot say.",
            "The heights above the reference gate are fine.",
        ),
        (
            "The height of the casting above the gate is not available.",
            "The height of the casting is above the gate.",
        ),
        ("The level reached above the gate was estimated.", "The level reached is above the gate."),
        (
            "The solidification times are not available.",
            "The pour time is the solidification times the velocity.",
        ),
        ("The liquidus times are not known.", "The modulus is ten times the other."),
        ("Here is an overview of the casting.", "The casting is oversized."),
        ("**The pour times are entered.**", "**The pour times are entered twice.**"),
    ],
)
def test_a_fixed_phrase_allows_no_judgment(right: str, wrong: str) -> None:
    assert text_findings(right, ENGLISH) == ()
    assert _problems(wrong) & {TextProblem.JUDGMENT, TextProblem.NUMBER}


@pytest.mark.parametrize(
    "text",
    [
        "This is the thinnest wall.",
        "Zone A has the thinnest wall.",
        "The thickness of the thinnest walls is known.",
        "The wall is thinner than the thickness of the thinnest wall.",
        "The neck runs across the thinnest wall.",
        "The thinnest wall was estimated in the riser.",
        "Is the metal level above the gate? Yes.",
        "Is the metal level above the gate? It is known.",
        "This pour keeps the metal level above the gate.",
        "The riser is a basin above the gate.",
        # What follows is part of the phrase.
        "The level above the gate is known to be fine enough.",
        "The thickness of the thinnest wall is estimated high above.",
        # An elided "is" makes a claim of a name.
        "The metal level's above the gate.",
        "The metal level\u2019s above the gate.",
        # So does a line break or markup between a heading or a cell and the next one.
        "Metal level\nabove the gate is known.",
        "# Level\nAbove the gate is known.",
        "| Level | above the gate is known |",
        "The level **above the gate is known**.",
        "The velocity is inside the casting window.",
        "The hot spot is inside the casting.",
        "The modulus is the solidification times the speed.",
        "The solidification of the riser times the other is known.",
    ],
)
def test_a_claim_with_words_of_a_fixed_phrase_is_rejected(text: str) -> None:
    assert TextProblem.JUDGMENT in _problems(text)


def test_only_the_check_for_judging_words_skips_a_fixed_phrase() -> None:
    wording = dataclasses.replace(ENGLISH, fixed_phrases="twelve larger hours")
    found = {finding.problem for finding in text_findings("The twelve larger hours.", wording)}
    assert found == {TextProblem.NUMBER, TextProblem.UNIT}


@pytest.mark.parametrize(
    ("text", "word"),
    [("A place that is hard to see from outside.", "outside"), ("There is Nothing.", "Nothing")],
)
def test_a_word_that_is_hard_to_avoid_comes_with_a_rewording(text: str, word: str) -> None:
    hints = {finding.text: finding.hint for finding in text_findings(text, ENGLISH)}
    assert hints[word] == ENGLISH.rewordings[word.lower()]
    assert [hint for other, hint in hints.items() if other != word and hint] == []
