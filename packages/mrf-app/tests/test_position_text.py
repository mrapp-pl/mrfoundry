"""The position of a voxel center as a display text (mrfoundry.app.position_text)."""

import pytest

from mrfoundry.app.position_text import format_position_mm


@pytest.mark.parametrize(
    ("position_m", "spacing_m", "text"),
    [
        (0.00145, 0.0029, "1.45"),  # near the origin: the text of format_length_mm
        (-0.0123456, 0.0005, "-12.35"),
        (-6.939e-18, 0.0005, "0"),  # a float residue stays 0
        (1.00026, 0.0005, "1000.3"),  # four significant digits would give 1000
        (1.0005, 0.001, "1000.5"),  # a half-millimeter center with a 1 mm spacing
        (1.0015, 0.003, "1002"),  # a coarse spacing keeps whole millimeters
        (12.00034, 0.0002, "12000.3"),
        (1.00026, 0.0, "1000"),  # no usable spacing: the text of format_length_mm
    ],
)
@pytest.mark.parametrize("point", [".", ","])
def test_format_position_mm(position_m: float, spacing_m: float, text: str, point: str) -> None:
    expected = text.replace(".", point)
    assert format_position_mm(position_m, spacing_m, decimal_point=point) == expected
