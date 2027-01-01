"""Tests for riser solids, boolean union and measurements (sprint 0, riser CAD spike)."""

import math

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt

from mrfoundry.cad import (
    area_m2,
    compound_of,
    fuse_solids,
    fuse_with_casting,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    shape_signature,
    volume_m3,
)

# Acceptance tolerance of the riser CAD spike: volume within +-0.1 %.
REL_TOL = 1e-3


def cylinder_volume_m3(d_m: float, h_m: float) -> float:
    return math.pi * d_m**2 / 4.0 * h_m


def riser_volume_m3(d_m: float, h_m: float, neck_d_m: float, neck_h_m: float) -> float:
    return cylinder_volume_m3(d_m, h_m) + cylinder_volume_m3(neck_d_m, neck_h_m)


@pytest.mark.parametrize(
    ("d_m", "h_m", "neck_d_m", "neck_h_m", "position_m", "axis"),
    [
        (0.08, 0.12, 0.05, 0.02, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
        (0.05, 0.05, 0.05, 0.01, (0.1, -0.2, 0.3), (1.0, 0.0, 0.0)),
        (0.2, 0.3, 0.12, 0.04, (1.0, 2.0, 3.0), (1.0, 1.0, 1.0)),
        (0.03, 0.06, 0.04, 0.005, (0.0, 0.0, 0.0), (0.0, -2.0, 0.0)),
        (0.06, 0.09, 0.03, 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    ],
)
def test_riser_volume_matches_analytic(
    d_m: float,
    h_m: float,
    neck_d_m: float,
    neck_h_m: float,
    position_m: tuple[float, float, float],
    axis: tuple[float, float, float],
) -> None:
    riser = make_cylindrical_riser(d_m, h_m, neck_d_m, neck_h_m, position_m, axis)

    assert is_valid(riser)
    expected = riser_volume_m3(d_m, h_m, neck_d_m, neck_h_m)
    assert volume_m3(riser) == pytest.approx(expected, rel=REL_TOL)


def test_riser_area_matches_analytic() -> None:
    d_m, h_m, neck_d_m, neck_h_m = 0.08, 0.12, 0.05, 0.02
    riser = make_cylindrical_riser(d_m, h_m, neck_d_m, neck_h_m, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))

    expected = (
        math.pi * neck_d_m**2 / 4.0  # neck base
        + math.pi * neck_d_m * neck_h_m  # neck side
        + math.pi * (d_m**2 - neck_d_m**2) / 4.0  # annulus under the body
        + math.pi * d_m * h_m  # body side
        + math.pi * d_m**2 / 4.0  # body top
    )
    assert area_m2(riser) == pytest.approx(expected, rel=REL_TOL)


def test_riser_follows_position_and_axis() -> None:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    riser = make_cylindrical_riser(0.04, 0.1, 0.02, 0.01, (1.0, 2.0, 3.0), (0.0, 0.0, -1.0))
    box = Bnd_Box()
    BRepBndLib.Add_s(riser, box, False)
    corner_min, corner_max = box.CornerMin(), box.CornerMax()
    x_min, y_min, z_min = corner_min.X(), corner_min.Y(), corner_min.Z()
    x_max, y_max, z_max = corner_max.X(), corner_max.Y(), corner_max.Z()

    # The riser hangs down from z = 3 m by neck + body height, centered on (1, 2).
    assert z_max == pytest.approx(3.0, abs=1e-6)
    assert z_min == pytest.approx(3.0 - 0.11, abs=1e-6)
    assert (x_min + x_max) / 2.0 == pytest.approx(1.0, abs=1e-6)
    assert (y_min + y_max) / 2.0 == pytest.approx(2.0, abs=1e-6)


def test_fuse_with_casting_is_valid_and_adds_volume() -> None:
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    d_m, h_m, neck_d_m, neck_h_m = 0.06, 0.09, 0.04, 0.015
    # Riser stands on the center of the casting's top face.
    riser = make_cylindrical_riser(d_m, h_m, neck_d_m, neck_h_m, (0.1, 0.075, 0.1), (0, 0, 1))

    fused = fuse_with_casting(casting, riser)

    assert is_valid(fused)
    expected = 0.2 * 0.15 * 0.1 + riser_volume_m3(d_m, h_m, neck_d_m, neck_h_m)
    assert volume_m3(fused) == pytest.approx(expected, rel=REL_TOL)


def test_fuse_with_casting_overlapping_riser() -> None:
    casting = BRepPrimAPI_MakeBox(0.2, 0.2, 0.1).Shape()
    # The neck starts 0.01 m inside the casting; that part must not be counted twice.
    riser = make_cylindrical_riser(0.08, 0.1, 0.05, 0.03, (0.1, 0.1, 0.09), (0, 0, 1))

    fused = fuse_with_casting(casting, riser)

    assert is_valid(fused)
    expected = 0.2 * 0.2 * 0.1 + riser_volume_m3(0.08, 0.1, 0.05, 0.02)
    assert volume_m3(fused) == pytest.approx(expected, rel=REL_TOL)


def test_fuse_with_detached_riser_raises() -> None:
    casting = BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape()
    riser = make_cylindrical_riser(0.05, 0.05, 0.03, 0.01, (0.05, 0.05, 0.2), (0, 0, 1))

    with pytest.raises(ValueError, match="2 solids"):
        fuse_with_casting(casting, riser)


def test_fuse_solids_merges_two_boxes_into_one_solid_without_a_seam() -> None:
    first = BRepPrimAPI_MakeBox(0.1, 0.02, 0.05).Shape()
    second = BRepPrimAPI_MakeBox(0.02, 0.1, 0.05).Shape()  # overlaps the first in a corner

    fused = fuse_solids(first, second)

    assert is_valid(fused)
    assert volume_m3(fused) == pytest.approx((0.1 + 0.1 - 0.02) * 0.02 * 0.05, rel=REL_TOL)
    # L-shaped section: perimeter 0.4 m, so no inner face is left at the seam.
    section_m2 = (0.1 + 0.1 - 0.02) * 0.02
    assert area_m2(fused) == pytest.approx(2 * section_m2 + 0.4 * 0.05, rel=REL_TOL)


def test_fuse_solids_of_detached_solids_raises() -> None:
    first = BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape()
    second = BRepPrimAPI_MakeBox(gp_Pnt(0.2, 0.0, 0.0), gp_Pnt(0.3, 0.1, 0.1)).Shape()

    with pytest.raises(ValueError, match="two boxes has 2 solids"):
        fuse_solids(first, second, "two boxes")


def test_box_with_cylinder_demo() -> None:
    solid = make_box_with_cylinder((0.1, 0.08, 0.05), 0.04, 0.04)

    assert is_valid(solid)
    expected = 0.1 * 0.08 * 0.05 + cylinder_volume_m3(0.04, 0.04)
    assert volume_m3(solid) == pytest.approx(expected, rel=REL_TOL)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"d_m": 0.0},
        {"d_m": -0.1},
        {"h_m": math.nan},
        {"neck_d_m": math.inf},
        {"neck_h_m": -0.01},
        {"axis": (0.0, 0.0, 0.0)},
        {"position_m": (0.0, math.nan, 0.0)},
    ],
)
def test_riser_rejects_bad_input(kwargs: dict[str, object]) -> None:
    arguments: dict[str, object] = {
        "d_m": 0.05,
        "h_m": 0.05,
        "neck_d_m": 0.03,
        "neck_h_m": 0.01,
        "position_m": (0.0, 0.0, 0.0),
        "axis": (0.0, 0.0, 1.0),
    }
    arguments.update(kwargs)
    with pytest.raises(ValueError, match=r"must be"):
        make_cylindrical_riser(**arguments)  # type: ignore[arg-type]


def test_compound_of_keeps_every_solid_and_the_volume_they_share() -> None:
    block = make_box_with_cylinder((0.2, 0.2, 0.2), 0.05, 0.1)
    riser = make_cylindrical_riser(0.1, 0.1, 0.1, 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    other = make_cylindrical_riser(0.1, 0.1, 0.1, 0.0, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    joined = compound_of([block, compound_of([riser, other])])
    assert is_valid(joined)
    assert shape_signature(joined).solids == 3
    total_m3 = volume_m3(block) + volume_m3(riser) + volume_m3(other)
    assert volume_m3(joined) == pytest.approx(total_m3, rel=1e-9)
