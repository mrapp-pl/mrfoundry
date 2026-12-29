"""Lengths and volumes of messages: SI in, millimeters and cubic centimeters out."""

import pytest

from mrfoundry.core.units import cm3_text, mm_text


@pytest.mark.parametrize(
    ("length_m", "text"),
    [
        (0.0494118, "49.4118"),
        (0.004, "4"),
        (0.0, "0"),
        (-0.000292642, "-0.292642"),
        (12.0, "12000"),
    ],
)
def test_a_length_reads_in_millimeters(length_m: float, text: str) -> None:
    assert mm_text(length_m) == text


@pytest.mark.parametrize(
    ("volume_m3", "text"), [(0.000902504, "902.504"), (2e-6, "2"), (0.0025, "2500")]
)
def test_a_volume_reads_in_cubic_centimeters(volume_m3: float, text: str) -> None:
    assert cm3_text(volume_m3) == text


def test_the_digits_can_be_fewer() -> None:
    assert mm_text(0.0494118, 3) == "49.4"
    assert cm3_text(0.000902504, 3) == "903"
