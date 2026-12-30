"""A share above its limit never reads as the limit in a fill check warning (issue #1765)."""

import math
import re

import pytest

from mrfoundry.mesh.fill_check import (
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_RTOL,
    FillCheck,
    fill_check_warnings,
    thin_section_warnings,
)


def _deviation_text(deviation: float) -> str:
    (warning,) = fill_check_warnings(FillCheck(1.0 + deviation, 1.0, 0.0))
    text = re.search(r"surface mesh by (\S+)% \(at most 30% allowed\)", warning.message)
    assert text is not None, warning.message
    return text[1]


def _share_texts(share: float) -> list[str]:
    """The share as each of the three surface warnings writes it."""
    check = FillCheck(1.0, 1.0, share, share, 0.01, share)
    messages = [
        warning.message for warning in (*fill_check_warnings(check), *thin_section_warnings(check))
    ]
    texts = [
        re.search(r"(\S+)% of (?:its|the) surface .*\(at most 1% allowed\)", message)
        for message in messages
    ]
    return [text[1] for text in texts if text is not None]


@pytest.mark.parametrize(
    ("deviation", "text"),
    [(0.3004, "+30.04"), (-0.3004, "-30.04"), (0.3006, "+30.1"), (0.5, "+50.0"), (-0.9, "-90.0")],
)
def test_a_volume_deviation_above_the_limit_reads_above_it(deviation: float, text: str) -> None:
    assert _deviation_text(deviation) == text


def test_the_smallest_volume_deviation_above_the_limit_reads_above_it() -> None:
    volume_m3 = 1.0 + VOLUME_DEVIATION_RTOL
    while volume_m3 - 1.0 <= VOLUME_DEVIATION_RTOL:
        volume_m3 = math.nextafter(volume_m3, math.inf)
    assert float(_deviation_text(volume_m3 - 1.0)) > 30.0


@pytest.mark.parametrize(
    ("share", "text"), [(0.0104, "1.04"), (0.010004, "1.0004"), (0.0106, "1.1"), (0.25, "25.0")]
)
def test_a_surface_share_above_the_limit_reads_above_it(share: float, text: str) -> None:
    assert _share_texts(share) == [text] * 3


def test_the_smallest_surface_share_above_the_limit_reads_above_it() -> None:
    texts = _share_texts(math.nextafter(UNRESOLVED_SURFACE_TOLERANCE, 1.0))
    assert len(texts) == 3
    for text in texts:
        assert re.fullmatch(r"1\.0+[1-9]\d*", text), text


def test_values_on_the_limit_give_no_warning() -> None:
    share = UNRESOLVED_SURFACE_TOLERANCE
    check = FillCheck(1.0, 1.0, share, share, 0.01, share)
    assert not fill_check_warnings(check)
    assert not thin_section_warnings(check)
