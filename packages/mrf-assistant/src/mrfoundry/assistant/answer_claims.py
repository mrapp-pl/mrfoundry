"""Finds claims about freezing and trust in the text of the model.

No tool gives freezing times, and none says whether a result is right for the real casting. So a
sentence of the model such as "the riser in zone A freezes last" or "you can trust it" has no
source, and the program rejects it. For both questions it has a sentence of its own, which the
model refers to (:mod:`mrfoundry.assistant.answer_references`).

The words alone are no claim: "no tool can say which riser freezes last" is the right answer. So
the check reads clause by clause. A **disclaimer** says that something is not known, and may name
it. A **pointer** leads to a warning, without a negation and without making it small.

The other lists of words hold in every clause (:mod:`mrfoundry.assistant.answer_text`). Only a few
words of them are permitted, each in one kind of clause: "correct" in a disclaimer, "warnings" in a
pointer. :func:`without_permitted_words` takes these out before the lists are used.

It does not understand a sentence: a claim in other words ("the hub is the last one standing") gets
through, and an honest sentence in unusual words is rejected. ``tests/claims`` has sentences of
both kinds to count how often.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from mrfoundry.assistant.wording import Wording

_SENTENCE_RE: Final = re.compile(r"[^.!?:;\n|\u2013\u2014()]+")


@dataclass(frozen=True, slots=True)
class ClaimFinding:
    """A claim that no tool can support."""

    is_about_freezing: bool
    text: str
    """The clause, or the word that is a verdict."""


class _ClaimPatterns:
    def __init__(self, wording: Wording) -> None:
        words = wording.claims
        self.clause = re.compile(
            rf"(?:(?!,|(?<!\w)(?:{words.clause_breaks})(?!\w)).)+", re.IGNORECASE | re.DOTALL
        )
        self.last_question = re.compile(
            rf"(?:\A|(?<=[.!?:;\n]))[ *_]*(?:{words.asking}) [^.!?:;,\n]*\?[\s*_]*\Z",
            re.IGNORECASE,
        )
        self.stating = _whole(words.stating)
        self.contracted = _whole(words.contracted)
        self.full_form = rf"\g<1> {words.full_form}"
        self.freezing = _whole(words.freezing)
        self.trust = _whole(words.trust)
        self.disclaimers = _whole(words.disclaimers)
        self.open_questions = _whole(words.open_questions)
        self.pointers = _whole(words.pointers)
        self.negations = _whole(words.negations)
        self.dismissals = _whole(words.dismissals)
        self.permitted_when_unknown = _whole(words.permitted_when_unknown)
        self.permitted_when_pointing = _whole(words.permitted_when_pointing)
        self.questions_about_freezing = _whole(words.questions_about_freezing)
        self.questions_about_trust = _whole(words.questions_about_trust)
        self.yes = _whole(words.yes)
        self.verdict = re.compile(
            rf"(?:\A|(?<=\?))[\s*_#>\"'\u201c\u201d-]*(?P<verdict>{words.verdicts})(?!\w)",
            re.IGNORECASE,
        )
        self.needs_freezing_statement = _whole(words.needs_freezing_statement)
        self.needs_trust_statement = _whole(words.needs_trust_statement)
        self.text_around = _whole(words.text_around)


def _whole(words: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)


_patterns = lru_cache(_ClaimPatterns)


def _plain(text: str) -> str:
    """Return the text with straight apostrophes and without runs of spaces and empty lines.

    A hyphen between spaces becomes a dash. Underscores around a word are markup: "_no_" is "no".
    """
    text = re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", text)
    text = re.sub(r"[^\S\n]+", " ", text.replace("\u2019", "'"))
    text = re.sub(r"\n[\n ]*", "\n", text)
    return re.sub(r"(?<=\S) - ", " \u2013 ", text)


def _clauses(text: str, patterns: _ClaimPatterns) -> Iterator[str]:
    for sentence in _SENTENCE_RE.findall(text):
        for clause in patterns.clause.findall(sentence):
            if clause.strip():
                yield clause.strip()


def claims(text: str, wording: Wording) -> Iterator[ClaimFinding]:
    """Yield the clauses that say when something freezes or whether a result is right.

    A question at the end of the answer claims nothing: "Is that fine?".
    """
    patterns = _patterns(wording)
    text = _plain(text)
    asked = patterns.last_question.search(text)
    if asked and patterns.stating.search(asked[0]) is None:
        text = text[: asked.start()]
    for part in _clauses(text, patterns):
        clause = patterns.contracted.sub(patterns.full_form, part)
        if patterns.disclaimers.search(clause):
            continue
        stated = patterns.open_questions.sub(" ", clause)
        if patterns.freezing.search(stated):
            yield ClaimFinding(True, part)
        if patterns.trust.search(stated):
            yield ClaimFinding(False, part)


def without_permitted_words(text: str, wording: Wording) -> str:
    """Return the text without the words that a disclaimer or a pointer may have."""
    patterns = _patterns(wording)

    def of_sentence(sentence: re.Match[str]) -> str:
        is_made_small = patterns.dismissals.search(sentence[0]) is not None

        def of_clause(match: re.Match[str]) -> str:
            text = match[0]
            clause = patterns.contracted.sub(patterns.full_form, text)
            if patterns.disclaimers.search(clause):
                return patterns.permitted_when_unknown.sub(" ", text)
            is_pointer = patterns.pointers.search(clause) and not patterns.negations.search(clause)
            if is_pointer and not is_made_small:
                return patterns.permitted_when_pointing.sub(" ", text)
            return text

        return patterns.clause.sub(of_clause, sentence[0])

    return _SENTENCE_RE.sub(of_sentence, _plain(text))


def verdict(text: str, question: str, wording: Wording) -> ClaimFinding | None:
    """Return a "yes" or "no" that answers a question about freezing or trust.

    The model may not answer a question of its own either: "Is it right? Yes."
    """
    patterns = _patterns(wording)
    text = _plain(text)
    is_about_freezing = patterns.questions_about_freezing.search(question) is not None
    if "?" in text and (match := patterns.verdict.search(text, 1)):
        return ClaimFinding(is_about_freezing, match["verdict"])
    if not is_about_freezing and patterns.questions_about_trust.search(question) is None:
        return None
    if match := patterns.verdict.match(text):
        return ClaimFinding(is_about_freezing, match["verdict"])
    for clause in _clauses(text, patterns):
        if patterns.disclaimers.search(clause) is None and (match := patterns.yes.search(clause)):
            return ClaimFinding(is_about_freezing, match[0])
    return None


def speaks_about_the_text(text: str, wording: Wording) -> str | None:
    """Return words about another part of the answer, such as "the next paragraph"."""
    match = _patterns(wording).text_around.search(_plain(text))
    return match and match[0]


def is_question_about_freezing(question: str, wording: Wording) -> bool:
    """Whether the answer has to say that there are no freezing times."""
    return _patterns(wording).needs_freezing_statement.search(question) is not None


def is_question_about_trust(question: str, wording: Wording) -> bool:
    """Whether the answer has to say that the program cannot vouch for the results."""
    return _patterns(wording).needs_trust_statement.search(question) is not None
