"""The words that the gating page and ``mrf gating`` share."""

from collections.abc import Mapping
from enum import StrEnum

import pytest

from mrfoundry.core.validity import WarningCode
from mrfoundry.report.gating_words import (
    CHOKE_ELEMENT_WORDS,
    FILTER_CRITERION_WORDS,
    MASS_BASIS_WORDS,
    WARNING_CODE_WORDS,
)
from mrfoundry.rules.gating import FilterCriterion, GatingElement, MassBasis


@pytest.mark.parametrize(
    ("words", "names"),
    [
        (CHOKE_ELEMENT_WORDS, GatingElement),
        (FILTER_CRITERION_WORDS, FilterCriterion),
        (MASS_BASIS_WORDS, MassBasis),
        (WARNING_CODE_WORDS, WarningCode),
    ],
)
def test_every_identifier_has_its_own_words(words: Mapping[str, str], names: type[StrEnum]) -> None:
    """When this fails, a value of the enum is new or renamed: give it words."""
    assert set(words) == set(names)
    assert len(set(words.values())) == len(words)
    assert not any("_" in text for text in words.values())
