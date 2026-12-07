"""Surface areas and volumes in the model panel are never shown in exponent notation."""

from __future__ import annotations

import pytest

from mrfoundry.app.model_panel import format_quantity


@pytest.mark.parametrize(
    ("value", "english"),
    [
        (0.0, "0"),
        (0.5, "0.5"),
        (12.34, "12.34"),
        (1234.56, "1235"),
        (9999.5, "10000"),
        (12345.6, "12346"),
        (1234567.0, "1234567"),
        (0.0000123456, "0.00001235"),
    ],
)
def test_format_quantity_has_no_exponent(value: float, english: str) -> None:
    polish = english.replace(".", ",")
    assert format_quantity(value) == english
    assert format_quantity(value, ",") == polish
    assert "e" not in format_quantity(value).lower()
    assert "e" not in format_quantity(value, ",").lower()
