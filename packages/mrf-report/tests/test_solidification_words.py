"""The words of the solidification page."""

from collections.abc import Iterable, Mapping
from typing import get_args

import pytest

from mrfoundry.core.materials import PROPERTY_CATALOG, Layer
from mrfoundry.core.profile import ResolutionLayer
from mrfoundry.mesh import MaterialCategory
from mrfoundry.report.solidification_words import (
    BODY_ROLE_WORDS,
    MATERIAL_LAYER_WORDS,
    MATERIALS_FROM_WORDS,
    PROPERTY_WORDS,
    SIDE_WORDS,
    SPACING_SOURCE_WORDS,
    TEMPERATURE_ORIGIN_WORDS,
)
from mrfoundry.solid import Side
from mrfoundry.workflow.solidification import BodyRole, SpacingSource


@pytest.mark.parametrize(
    ("words", "names"),
    [
        (BODY_ROLE_WORDS, BodyRole),
        (MATERIAL_LAYER_WORDS, Layer),
        (SIDE_WORDS, Side),
        (SPACING_SOURCE_WORDS, get_args(SpacingSource.__value__)),
        (TEMPERATURE_ORIGIN_WORDS, ["caller", *ResolutionLayer]),
        (MATERIALS_FROM_WORDS, ["caller", "profile", "public"]),
    ],
)
def test_every_identifier_has_its_own_words(words: Mapping[str, str], names: Iterable[str]) -> None:
    """When this fails, a value of the type is new or renamed: give it words."""
    assert set(words) == set(names)
    assert len(set(words.values())) == len(words)
    assert not any("_" in text for text in words.values())


def test_the_sides_are_in_the_order_of_the_axes() -> None:
    """The thickness of the sand is given in this order."""
    assert list(SIDE_WORDS) == [side.value for side in Side]


def test_the_kinds_of_metal_and_the_properties_are_known() -> None:
    assert {kind.value for kind in MaterialCategory if kind.is_metal} <= set(BODY_ROLE_WORDS)
    assert set(PROPERTY_WORDS) <= set(PROPERTY_CATALOG)
