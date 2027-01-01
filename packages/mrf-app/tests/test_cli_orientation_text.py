"""``mrf info`` text of the mold top and the parting plane: millimeters, no exponent, no -0."""

from __future__ import annotations

import pytest

from mrfoundry.app.cli_project_edit import _mold_top_text, _parting_plane_text
from mrfoundry.project import MoldOrientation, PartingPlane


@pytest.mark.parametrize(
    ("offset_m", "text"),
    [
        (0.0125, "12.5 mm"),
        (5e-5, "0.05 mm"),
        (-5e-5, "-0.05 mm"),
        (1e-19, "0 mm"),
        (-2.78e-18, "0 mm"),
        (-0.0, "0 mm"),
        (0.0, "0 mm"),
    ],
)
def test_parting_plane_offset_is_in_millimeters_without_exponent(
    offset_m: float, text: str
) -> None:
    assert _parting_plane_text(PartingPlane(offset_m=offset_m)) == (
        f"{text} along the mold top (flat)"
    )


def test_parting_plane_not_set() -> None:
    assert _parting_plane_text(None) == "not set"


def test_near_axis_mold_top_components_are_shown_as_zero() -> None:
    orientation = MoldOrientation(up=(6.123233995736766e-17, -0.0, 1.0))

    assert _mold_top_text(orientation) == "(0, 0, 1)"


def test_a_real_small_component_is_kept() -> None:
    orientation = MoldOrientation(up=(1e-6, 0.0, 1.0))

    assert _mold_top_text(orientation) == "(0.000001, 0, 1)"
