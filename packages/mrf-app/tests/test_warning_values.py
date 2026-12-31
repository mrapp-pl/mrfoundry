"""The number and its unit in the panel texts of warnings that no other test compares.

``test_warning_quantities.py`` checks only that every warning has a text. Here each warning
gets a value in SI units, and the text must show it converted to the unit of the text. All
values are fictitious.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

import pytest

from mrfoundry.analysis.hot_spots import HOT_SPOT_UNDECIDED_VOLUME_QUANTITY
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY,
)
from mrfoundry.mesh.material_domain import (
    CONTACT_AREA_RATIO_QUANTITY,
    CUT_BODY_QUANTITY,
    DISPUTED_CELLS_QUANTITY,
    INTERFACE_AREA_RATIO_QUANTITY,
    INTERFACE_RATIO_UNCERTAINTY_QUANTITY,
    METAL_ADDED_QUANTITY,
    METAL_UNDECIDED_QUANTITY,
    METAL_WITHOUT_CELL_QUANTITY,
    OPEN_TOP_AREA_RATIO_QUANTITY,
)
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow.hot_spot_check import (
    MELTED_AGAIN_QUANTITY,
    NOT_SOLID_QUANTITY,
    ORDER_QUANTITY,
    UNMATCHED_HOT_SPOTS_QUANTITY,
    UNMATCHED_REGIONS_QUANTITY,
    UNTESTED_QUANTITY,
)
from mrfoundry.workflow.solidification import MOLD_HEIGHT_QUANTITY


class _Case(NamedTuple):
    quantity: str
    value: float
    amount: str
    """The number in the text, with its unit symbol if it has one."""
    phrase: str
    """The English words around ``{}``, which stands for ``amount``."""


_CASES = (
    _Case(MOLD_HEIGHT_QUANTITY, 0.0625, "62.5 mm", "sets it: {} above the highest open top."),
    _Case(ZONE_BLOCK_MODULUS_QUANTITY, 0.0235, "23.5 mm", "has a modulus of about {}. A riser"),
    _Case(HOT_SPOT_UNDECIDED_VOLUME_QUANTITY, 0.125, "12.5 %", "{} of the volume of a feeding"),
    _Case(INTERFACE_RATIO_UNCERTAINTY_QUANTITY, 0.034, "3.4 %", "is known only to {}, so the"),
    _Case(CONTACT_AREA_RATIO_QUANTITY, 1.13, "1.13", "the mold have {} times the area of"),
    _Case(METAL_WITHOUT_CELL_QUANTITY, 2.5e-6, "2.50 cm³", "there is metal: {}. A"),
    _Case(METAL_ADDED_QUANTITY, 3.5e-6, "3.50 cm³", "than in the model: {} more. A"),
    _Case(METAL_UNDECIDED_QUANTITY, 4.5e-6, "4.50 cm³", "can be wrong by up to {}. Give"),
    _Case(INTERFACE_AREA_RATIO_QUANTITY, 1.27, "1.27", "the mold have {} times the area of"),
    _Case(OPEN_TOP_AREA_RATIO_QUANTITY, 1.38, "1.38", "casting top have {} times its area"),
    _Case(CUT_BODY_QUANTITY, 41.0, "41", "a chill or a sleeve (voxels: {})."),
    _Case(DISPUTED_CELLS_QUANTITY, 53.0, "53", "which one comes first (voxels: {})."),
    _Case(UNMATCHED_HOT_SPOTS_QUANTITY, 12.0, "12", "froze last in the simulation: {}. The"),
    _Case(UNMATCHED_REGIONS_QUANTITY, 13.0, "13", "every hot spot of the geometry: {}. The"),
    _Case(ORDER_QUANTITY, 14.0, "14", "than the smaller one in the simulation: {}."),
    _Case(UNTESTED_QUANTITY, 15.0, "15", "with the simulation proves nothing: {}. The"),
    _Case(MELTED_AGAIN_QUANTITY, 16.0, "16", "that melted again as a whole: {}. They"),
    _Case(NOT_SOLID_QUANTITY, 17.0, "17", "solid when the simulation ended: {}. Where"),
)

_AMOUNT = re.compile(r"\d+(?:[.,]\d+)?(?: ?(?:%|\u2030|[mcdk\u00b5]?m(?:/s|[\u00b2\u00b3]|\b)))?")
"""A number, with the length, speed, area, volume, percent or per mille symbol after it."""

_each_case = pytest.mark.parametrize("case", _CASES, ids=lambda case: case.quantity)


def _message(case: _Case, decimal_point: str) -> str:
    """The panel text of the warning of ``case``."""
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: decimal_point
    return panel.warning_message(
        AnalysisWarning(
            code="out_of_range",
            message="ENGLISH MESSAGE OF THE ANALYSIS",
            quantity=case.quantity,
            value=case.value,
        )
    )


@contextmanager
def _polish() -> Iterator[None]:
    """Install the Polish translation of the app."""
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import ensure_translation_binary

    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        yield
    finally:
        QCoreApplication.removeTranslator(translator)


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
@_each_case
def test_the_text_shows_the_value_in_its_unit(case: _Case) -> None:
    message = _message(case, ".")

    assert case.phrase.format(case.amount) in message
    assert _AMOUNT.findall(message) == [case.amount]


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
@_each_case
def test_the_polish_text_shows_the_same_value_and_unit(case: _Case) -> None:
    amount = case.amount.replace(".", ",")

    untranslated = _message(case, ",")
    with _polish():
        message = _message(case, ",")

    assert message != untranslated
    assert _AMOUNT.findall(message) == [amount]


@pytest.mark.gui
@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("quantity", [ZONE_ABOVE_RADIUS_QUANTITY, ZONES_ABOVE_RADIUS_QUANTITY])
@pytest.mark.parametrize(
    ("value_m", "limit_m", "amounts"),
    [
        (0.01729, 0.014223, ["17.29 mm", "14.22 mm"]),
        # Both round to 14.22 mm, so the modulus gets more digits.
        (0.0142233, 0.014223, ["14.223 mm", "14.22 mm"]),
    ],
)
def test_a_modulus_above_the_radius_shows_both_lengths(
    quantity: str, value_m: float, limit_m: float, amounts: list[str]
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    warning = AnalysisWarning(
        code="out_of_range",
        message="ENGLISH MESSAGE OF THE ANALYSIS",
        quantity=quantity,
        value=value_m,
        valid_max=limit_m,
    )
    panel = FieldPanel()
    english = panel.warning_message(warning)
    assert _AMOUNT.findall(english) == amounts
    assert "need not be an error" in english
    panel.decimal_point = lambda: ","
    with _polish():
        polish = panel.warning_message(warning)
    assert _AMOUNT.findall(polish) == [amount.replace(".", ",") for amount in amounts]
    assert "Nie musi to być błąd" in polish
