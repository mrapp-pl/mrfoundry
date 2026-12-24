"""The words of every language an answer can have."""

from collections.abc import Mapping
from typing import Final

from mrfoundry.assistant.wording_en import ENGLISH
from mrfoundry.assistant.wording_pl import POLISH
from mrfoundry.assistant.wording_types import AnswerLanguage, Wording

WORDINGS: Final[Mapping[AnswerLanguage, Wording]] = {"en": ENGLISH, "pl": POLISH}
