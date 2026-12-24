"""The languages in which the assistant can answer."""

from collections.abc import Mapping
from typing import Final

from mrfoundry.assistant.polish.wording import POLISH
from mrfoundry.assistant.wording import Wording
from mrfoundry.assistant.wording_en import ENGLISH

WORDINGS: Final[Mapping[str, Wording]] = {"en": ENGLISH, "pl": POLISH}
"""By language code (ISO 639-1)."""


class UnsupportedLanguageError(ValueError):
    """There is no wording for a language, so an answer in it cannot be checked."""


def wording_for(language: str) -> Wording:
    """Return the wording of a language.

    Raises:
        UnsupportedLanguageError: if there is none. The words of another language would let a
            number word pass, so there is no fallback.
    """
    try:
        return WORDINGS[language]
    except KeyError:
        known = ", ".join(sorted(WORDINGS))
        message = f"no answers in the language {language!r}, only in: {known}"
        raise UnsupportedLanguageError(message) from None
