"""A share above its limit never reads as the limit in a fill check warning (issue #1765)."""

import math
import re

import pytest

from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh.fill_check import (
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_QUANTITY,
    VOLUME_DEVIATION_RTOL,
    FillCheck,
    SectionShare,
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
    for voxel_volume_m3 in (13.0, 7.0):  # 30 % more and less than the mesh
        check = FillCheck(voxel_volume_m3, 10.0, share, share, 0.01, share)
        assert abs(check.volume_deviation) == VOLUME_DEVIATION_RTOL
        assert check.resolved
        assert not fill_check_warnings(check)
        assert not thin_section_warnings(check)


def test_a_section_share_on_the_limit_is_within_it() -> None:
    assert SectionShare(0.01, UNRESOLVED_SURFACE_TOLERANCE, None).within_tolerance
    above = math.nextafter(UNRESOLVED_SURFACE_TOLERANCE, 1.0)
    assert not SectionShare(0.01, above, 0.009).within_tolerance


@pytest.mark.parametrize(
    "check",
    [FillCheck(2.0, 1.0, 0.0, 0.0), FillCheck(1.0, 1.0, 0.5, 0.0), FillCheck(1.0, 1.0, 0.0, 0.5)],
    ids=["volume", "surface", "gap"],
)
def test_one_measure_above_its_limit_is_enough(check: FillCheck) -> None:
    assert not check.resolved
    assert len(fill_check_warnings(check)) == 1


def _content(warning: RuleWarning) -> tuple[str, float | None, float, float, str]:
    limits = warning.valid_range
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert limits is not None
    return warning.quantity, warning.value, limits.min, limits.max, limits.unit


UNRESOLVED = FillCheck(
    voxel_volume_m3=3.0,
    mesh_volume_m3=2.0,
    unresolved_surface_fraction=0.2,
    unresolved_gap_fraction=0.25,
    thin_section_m=0.01,
    thin_section_fraction=0.125,
    thin_section_target_m=0.007,
)
"""A check that exceeds every tolerance, with a different value for every measure."""


def test_each_warning_carries_the_value_and_the_limits_of_its_own_measure() -> None:
    assert [_content(warning) for warning in fill_check_warnings(UNRESOLVED)] == [
        (VOLUME_DEVIATION_QUANTITY, 0.5, -0.3, 0.3, "1"),  # (3 - 2) / 2
        (UNRESOLVED_SURFACE_QUANTITY, 0.2, 0.0, 0.01, "1"),
        (UNRESOLVED_GAP_QUANTITY, 0.25, 0.0, 0.01, "1"),
    ]
    (warning,) = thin_section_warnings(UNRESOLVED)
    assert _content(warning) == (THIN_SECTION_QUANTITY, 0.125, 0.0, 0.01, "1")
    assert "sections thinner than 0.01 m" in warning.message


def test_the_record_of_a_check_holds_every_measure_under_its_own_name() -> None:
    assert UNRESOLVED.to_provenance() == {
        "voxel_volume_m3": 3.0,
        "mesh_volume_m3": 2.0,
        "volume_deviation": 0.5,
        "unresolved_surface_fraction": 0.2,
        "unresolved_gap_fraction": 0.25,
        "thin_section_m": 0.01,
        "thin_section_fraction": 0.125,
        "thin_section_target_m": 0.007,
        "resolved": False,
        "sections_resolved": False,
    }
    # The grid keeps every section, one of them with too few voxels.
    kept = FillCheck(1.0, 1.0, 0.0, 0.0, 0.01, 0.125).to_provenance()
    assert kept["resolved"] is True
    assert kept["sections_resolved"] is False
