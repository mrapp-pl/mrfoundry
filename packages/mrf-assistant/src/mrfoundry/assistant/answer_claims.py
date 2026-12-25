"""Finds claims about freezing and trust in the text of the model.

No tool gives freezing times, and none says whether a result is right for the real casting. So a
sentence of the model such as "the riser in zone A freezes last" or "you can trust it" has no
source, and the program rejects it. For both questions it has a sentence of its own, which the
model refers to (:mod:`mrfoundry.assistant.answer_references`).

The words alone are no claim: "no tool can say which riser freezes last" is the right answer. So
the check reads clause by clause. A clause that says that something is not known may use the
words, and so may one that points to a warning without taking it back. It does not understand a
sentence: a claim in other words ("the hub is the last one standing") gets through, and an honest
sentence in unusual words is rejected. ``tests/claims`` has sentences of both kinds to count how
often.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from mrfoundry.assistant.wording import Wording


@dataclass(frozen=True, slots=True)
class Clause:
    """A part of a sentence and what it is."""

    text: str
    is_honest: bool
    """Whether it may have words on warnings: it says that something is not known, or it points
    to a warning."""
    freezing: str | None
    """The words of a claim about freezing."""
    trust: str | None
    """The words of a claim that a result is right, wrong or good to use."""


class _ClaimPatterns:
    def __init__(self, wording: Wording) -> None:
        words = wording.claims
        self.breaks = re.compile(
            rf"[.!?:;\n|\u2013\u2014]+|,? *(?<!\w)(?:{words.clause_breaks})(?!\w)|"
            rf", *(?=(?:{words.new_subjects})(?!\w))",
            re.IGNORECASE,
        )
        self.contracted = _whole(words.contracted)
        self.full_form = rf"\g<1> {words.full_form}"
        self.asked = re.compile(
            rf"(?:(?<=[.!?:;\n])|\A)\s*(?:{words.asking}) [^.!?:;\n]*\?", re.IGNORECASE
        )
        self.freezing = _whole(words.freezing)
        self.trust = _whole(words.trust)
        self.disclaimers = _whole(words.disclaimers)
        self.open_questions = _whole(words.open_questions)
        self.pointers = _whole(words.pointers)
        self.denials = _whole(words.denials)
        self.dismissals = _whole(words.dismissals)
        self.questions = _whole(words.questions)
        self.verdict = re.compile(
            rf"[\s*_#>\"'-]*(?P<verdict>{words.verdicts})(?!\w)", re.IGNORECASE
        )


def _whole(words: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)


_patterns = lru_cache(_ClaimPatterns)


def clauses(text: str, wording: Wording) -> Iterator[Clause]:
    """Yield the clauses of a text and the questions that it asks."""
    patterns = _patterns(wording)
    for match in patterns.asked.finditer(text):
        is_plain = not (patterns.denials.search(match[0]) or patterns.dismissals.search(match[0]))
        yield Clause(match[0].strip(), is_honest=is_plain, freezing=None, trust=None)
    for part in patterns.breaks.split(patterns.asked.sub("\n", text)):
        clause = part.strip()
        if not clause:
            continue
        plain = patterns.contracted.sub(patterns.full_form, clause.replace("\u2019", "'"))
        says_unknown = patterns.disclaimers.search(plain) is not None
        points = (
            patterns.pointers.search(plain) is not None
            and patterns.dismissals.search(plain) is None
        )
        stated = patterns.open_questions.sub(" ", plain)
        freezing = None if says_unknown else patterns.freezing.search(stated)
        trust = None if says_unknown else patterns.trust.search(stated)
        yield Clause(
            clause,
            is_honest=(says_unknown or points) and patterns.denials.search(plain) is None,
            freezing=freezing and freezing[0],
            trust=trust and trust[0],
        )


def verdict(text: str, question: str, wording: Wording) -> str | None:
    """Return the "yes" or "no" that starts an answer to a question about freezing or trust."""
    patterns = _patterns(wording)
    if patterns.questions.search(question) is None:
        return None
    match = patterns.verdict.match(text)
    return match and match["verdict"]
