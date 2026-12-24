"""Words the number check knows, joined from the English and the Polish list.

The words themselves are in :mod:`mrfoundry.assistant.lexicon_en` and
:mod:`mrfoundry.assistant.lexicon_pl`. An answer can mix the languages, so most of the words
are looked up in both lists; only number words depend on the language of the answer.
"""

import re
from typing import Final

from mrfoundry.assistant import lexicon_en, lexicon_pl
from mrfoundry.assistant.lexicon_types import (
    Lexicon,
    ObjectWord,
    QuantityWord,
    UnitPhrase,
)

__all__ = [
    "LEXICONS",
    "OBJECT_WORDS",
    "QUANTITY_WORDS",
    "UNIT_WORDS",
    "Lexicon",
    "ObjectWord",
    "QuantityWord",
    "UnitPhrase",
    "any_of",
]

LEXICONS: Final = {"en": lexicon_en.LEXICON, "pl": lexicon_pl.LEXICON}

UNIT_WORDS: Final[tuple[UnitPhrase, ...]] = tuple(
    phrase for lexicon in LEXICONS.values() for phrase in lexicon.units
)
QUANTITY_WORDS: Final[tuple[QuantityWord, ...]] = tuple(
    word for lexicon in LEXICONS.values() for word in lexicon.quantities
)
OBJECT_WORDS: Final[tuple[ObjectWord, ...]] = tuple(
    word for lexicon in LEXICONS.values() for word in lexicon.objects
)


def any_of(*fields: str) -> re.Pattern[str]:
    """Return a pattern for the words of ``fields`` of both languages, as whole words."""
    sources = "|".join(getattr(lex, field) for field in fields for lex in LEXICONS.values())
    return re.compile(rf"(?<!\w)(?:{sources})(?!\w)", re.IGNORECASE)
