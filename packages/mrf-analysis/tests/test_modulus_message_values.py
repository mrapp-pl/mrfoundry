"""A share above its limit never reads as the limit in a modulus warning (issue #965)."""

import math
import re

import numpy as np
import pytest

from mrfoundry.analysis.modulus import (
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    SurfaceAttribution,
    _region_result,
    casting_modulus,
    volume_deviation_warning,
)
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import t0
from mrfoundry.mesh import VolumeFallback, generate_voxel_grid
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_TOLERANCE
from mrfoundry.mesh.volume_attribution import count_volume


def _deviation_text(deviation: float) -> str:
    """The deviation as the message writes it, for a reference volume of 1 m3."""
    warning = volume_deviation_warning(
        1.0 + deviation, 1.0, subject="the voxel volume", consequence="the modulus is off"
    )
    assert warning is not None
    text = re.search(r"model by (\S+)% \(at most 8% allowed\)", warning.message)
    assert text is not None, warning.message
    return text[1]


def test_a_deviation_just_above_the_limit_reads_above_it() -> None:
    warning = volume_deviation_warning(
        1.0804e-4,
        1e-4,
        subject="the voxel volume of the casting",
        consequence="the modulus carries this error",
    )
    assert warning is not None
    assert "by +8.04% (at most 8% allowed)" in warning.message


@pytest.mark.parametrize(
    ("deviation", "text"),
    [(0.0804, "+8.04"), (-0.0804, "-8.04"), (0.080004, "+8.0004"), (-0.080004, "-8.0004")],
)
def test_both_signs_of_a_deviation_read_outside_the_limit(deviation: float, text: str) -> None:
    assert _deviation_text(deviation) == text


@pytest.mark.parametrize(
    ("deviation", "text"), [(0.081, "+8.1"), (0.0806, "+8.1"), (0.205, "+20.5"), (-0.5, "-50.0")]
)
def test_a_deviation_that_one_decimal_tells_from_the_limit_keeps_one(
    deviation: float, text: str
) -> None:
    assert _deviation_text(deviation) == text


def test_the_smallest_deviation_above_the_limit_reads_above_it() -> None:
    deviation = MODULUS_VOLUME_DEVIATION_RTOL
    # The first volume above the limit: 1 + deviation has fewer digits than the deviation.
    volume_m3 = 1.0 + deviation
    while volume_m3 - 1.0 <= MODULUS_VOLUME_DEVIATION_RTOL:
        volume_m3 = math.nextafter(volume_m3, math.inf)
    text = _deviation_text(volume_m3 - 1.0)
    assert float(text) > 8.0


def test_a_float32_deviation_just_above_the_limit_reads_above_it() -> None:
    # A float32 volume makes the whole deviation float32, which Decimal does not take.
    warning = volume_deviation_warning(
        np.float32(1.0804e-4),  # type: ignore[arg-type]
        1e-4,
        subject="the voxel volume",
        consequence="the modulus is off",
    )
    assert warning is not None
    text = re.search(r"model by \+(\S+)% \(at most 8% allowed\)", warning.message)
    assert text is not None, warning.message
    assert float(text[1]) == pytest.approx(8.04, abs=0.005)


def test_a_float32_reference_volume_of_a_casting_gives_a_warning() -> None:
    solid = t0.cube(0.04)
    grid = generate_voxel_grid(solid.mesh, 0.01).grid
    volume_m3 = casting_modulus(grid, solid.mesh.triangles_m).volume_m3
    result = casting_modulus(
        grid,
        solid.mesh.triangles_m,
        reference_volume_m3=np.float32(volume_m3 / 1.0804),  # type: ignore[arg-type]
    )
    (warning,) = result.warnings
    assert "model by +8.04% (at most 8% allowed)" in warning.message


def _unattributed_share_warning(share: float) -> RuleWarning:
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    count = int(grid.mask.sum())
    volumes = count_volume(grid, grid.mask, VolumeFallback.UNDETERMINED_CELLS)
    attribution = SurfaceAttribution(
        area_by_label_m2={1: 1.0 - share}, unattributed_area_m2=share, total_area_m2=1.0
    )
    (warning,) = _region_result(1, count, 0.0, attribution, volumes, None).warnings
    assert warning.quantity == MODULUS_UNATTRIBUTED_SURFACE_QUANTITY
    return warning


@pytest.mark.parametrize(("share", "text"), [(0.0104, "1.04%"), (0.0106, "1.1%"), (0.25, "25.0%")])
def test_an_unattributed_share_above_the_limit_reads_above_it(share: float, text: str) -> None:
    message = _unattributed_share_warning(share).message
    assert f"too large: {text} of the casting surface" in message
    assert "(at most 1% allowed)" in message


def test_the_smallest_share_above_the_limit_reads_above_it() -> None:
    # Its product with 100 rounds close to 1 in floats, so the text is built in decimals.
    message = _unattributed_share_warning(math.nextafter(UNRESOLVED_SURFACE_TOLERANCE, 1.0)).message
    text = re.search(r"too large: 1\.0+[1-9]\d*% of the casting surface", message)
    assert text is not None, message
