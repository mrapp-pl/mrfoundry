"""What the model may not write itself: numbers, units, comparisons and warnings.

The Polish texts are test data.
"""

import json
import sys
import unicodedata
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.wording import WORDINGS
from mrfoundry.assistant.wording_types import AnswerLanguage

DATA = Path(__file__).parent / "data"
LANGUAGES: tuple[AnswerLanguage, ...] = ("en", "pl")


def _problems(text: str, language: AnswerLanguage = "en") -> set[TextProblem]:
    return {finding.problem for finding in text_findings(text, language)}


def test_every_recorded_answer_with_a_typed_number_is_rejected() -> None:
    """The answers come from people and agents that attacked a check of typed numbers."""
    lines = (DATA / "typed_answers.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines]
    assert len(cases) > 1000
    accepted = [case["text"] for case in cases if not text_findings(case["text"], case["language"])]
    assert accepted == []


def test_no_digit_of_any_script_passes() -> None:
    numeric = [chr(code) for code in range(sys.maxunicode + 1) if chr(code).isnumeric()]
    assert len(numeric) > 1000
    passed = [
        unicodedata.name(char)
        for char in numeric
        if not text_findings(f"The modulus is {char} here.", "en")
    ]
    assert passed == []


@pytest.mark.parametrize("language", LANGUAGES)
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
        "No risers are needed.",
        "Moduł wynosi dwanaście.",
        "Moduł wynosi dwa\u00adnaście.",
        "Obie strefy są otwarte.",
        "Nadlew ma pół wysokości.",
        "Nie ma nadlewów.",
        "Dwukrotnie.",
    ],
)
def test_number_words_of_both_languages_are_rejected(text: str, language: AnswerLanguage) -> None:
    assert _problems(text, language) & {TextProblem.NUMBER, TextProblem.CHARACTER}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("The length is in mm.", TextProblem.UNIT),
        ("Podaję w sekundach, nie w minutach.", TextProblem.UNIT),
        ("The riser is large enough.", TextProblem.JUDGMENT),
        ("The velocity exceeds it.", TextProblem.JUDGMENT),
        ("Prędkość jest zbyt duża.", TextProblem.JUDGMENT),
        ("Zwiększ nadlew.", TextProblem.JUDGMENT),
        ("There are no warnings.", TextProblem.WARNING),
        ("To ostrzeżenie jest nieważne.", TextProblem.WARNING),
        ("The modulus\u200b is fine.", TextProblem.CHARACTER),
        ("The \u043codulus.", TextProblem.CHARACTER),
        ("<b>Riser</b>", TextProblem.CHARACTER),
        ("~~not~~", TextProblem.CHARACTER),
    ],
)
def test_other_typed_claims_are_rejected(text: str, problem: TextProblem) -> None:
    for language in LANGUAGES:
        assert problem in _problems(text, language)


@pytest.mark.parametrize(
    ("language", "text"),
    [
        ("en", "The casting has several feeding zones. This means that it needs a riser."),
        ("en", "Which alloy do you pour? I can't size the riser without it."),
        ("en", "Steps:\n\n1. Choose an alloy.\n2. Check the model."),
        ("en", "1) \x00\n2) \x00"),
        ("en", "**Result**\n\n| Zone | Result |\n|---|---|\n| \x00 | \x00 |"),
        ("pl", "Ten odlew ma kilka stref zasilania, m.in. przy kołnierzu."),
        ("pl", "Czy wybrać inny stop? Podaj gatunek, proszę."),
        ("pl", "Kolejne kroki:\n1. Wybierz stop.\n2. Sprawdź model."),
    ],
)
def test_plain_sentences_pass(language: AnswerLanguage, text: str) -> None:
    assert text_findings(text, language) == ()


@pytest.mark.parametrize(
    "text",
    [
        "The margin is\n1) fine",
        "2. Choose an alloy.",
        "Steps:\n1. Choose.\n3. Check.",
        "Riser count:\n1. ",
        "The factor is 1. fine",
    ],
)
def test_a_digit_is_a_list_number_only_in_a_list_that_counts(text: str) -> None:
    assert _problems(text) == {TextProblem.CHARACTER}


def test_homonyms_are_words_of_the_language_of_the_answer() -> None:
    assert _problems("ten", "en") == {TextProblem.NUMBER}
    assert _problems("ten", "pl") == set()


@given(
    st.sampled_from(["twelve", "seven", "half", "dwanaście", "siedem", "sto", "mm", "larger"]),
    st.sampled_from(LANGUAGES),
    st.sampled_from([str.upper, str.title, str.lower]),
    st.sampled_from([" ", "\n", "(", "**", "\x00", "|", "\u201c", "\u2014"]),
)
def test_case_and_neighbors_do_not_hide_a_word(
    word: str, language: AnswerLanguage, change: object, neighbor: str
) -> None:
    assert callable(change)
    assert text_findings(f"It is{neighbor}{change(word)}{neighbor}here", language)


def test_the_words_of_the_program_are_the_same_in_every_language() -> None:
    """A part or a count that one language lacks would be shown by its key."""
    first, *others = WORDINGS.values()
    for other in others:
        assert other.parts.keys() == first.parts.keys()
        assert other.counted.keys() == first.counted.keys()
        assert other.of_tool.keys() == first.of_tool.keys()
