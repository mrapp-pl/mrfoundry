"""The words that the gating page and ``mrf gating`` share."""

from collections.abc import Iterable, Mapping
from typing import get_args

import pytest

from mrfoundry.core import profile
from mrfoundry.core.validity import WarningCode
from mrfoundry.report.gating_words import (
    CHOKE_ELEMENT_WORDS,
    FILTER_CRITERION_WORDS,
    HEAD_METHOD_WORDS,
    MASS_BASIS_WORDS,
    MOLD_CLASS_WORDS,
    SYSTEM_TYPE_WORDS,
    WARNING_CODE_WORDS,
)
from mrfoundry.rules.gating import FilterCriterion, GatingElement, MassBasis, MoldClass, SystemType
from mrfoundry.workflow import gating as gating_workflow


@pytest.mark.parametrize(
    ("words", "names"),
    [
        (CHOKE_ELEMENT_WORDS, GatingElement),
        (FILTER_CRITERION_WORDS, FilterCriterion),
        (HEAD_METHOD_WORDS, get_args(profile.EffectiveHeadMethod)),
        (MASS_BASIS_WORDS, MassBasis),
        (MOLD_CLASS_WORDS, MoldClass),
        (MOLD_CLASS_WORDS, get_args(profile.MoldClass)),
        (SYSTEM_TYPE_WORDS, SystemType),
        (SYSTEM_TYPE_WORDS, get_args(profile.SystemType)),
        (WARNING_CODE_WORDS, WarningCode),
    ],
)
def test_every_identifier_has_its_own_words(words: Mapping[str, str], names: Iterable[str]) -> None:
    """When this fails, a value of the type is new or renamed: give it words."""
    assert set(words) == set(names)
    assert len(set(words.values())) == len(words)
    assert not any("_" in text for text in words.values())


def test_the_warning_about_the_head_method_has_the_words_of_the_inputs() -> None:
    """``mrf-workflow`` cannot import the words of this package, so it has a copy (#2778)."""
    assert gating_workflow._HEAD_METHOD_WORDS == HEAD_METHOD_WORDS
