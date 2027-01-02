"""Solids of chills: volumes, places and refusals. All sizes are invented."""

import math
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    BlockChillGeometry,
    ChillGeometry,
    CylinderChillGeometry,
    Vector3,
    chill_solids,
    is_closed_solid,
    is_valid,
    volume_m3,
)
from mrfoundry.cad.solids import center_and_inertia

_RTOL = 1e-9
_ROUNDING_M = 1e-12
_Z: Vector3 = (0.0, 0.0, 1.0)
BLOCK = BlockChillGeometry(0.06, 0.04, 0.02, (0.1, 0.05, 0.1), _Z, (1.0, 0.0, 0.0))
CYLINDER = CylinderChillGeometry(0.03, 0.05, (0.1, 0.05, 0.1), _Z)


def _bounds_m(solid: TopoDS_Shape) -> tuple[float, ...]:
    box = Bnd_Box()
    box.SetGap(0.0)
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    return low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z()


@pytest.mark.parametrize(
    ("chill", "volume", "bounds"),
    [
        (BLOCK, 0.06 * 0.04 * 0.02, (0.07, 0.03, 0.1, 0.13, 0.07, 0.12)),
        (
            replace(BLOCK, along=(0.0, 2.0, 5.0)),
            0.06 * 0.04 * 0.02,
            (0.08, 0.02, 0.1, 0.12, 0.08, 0.12),
        ),
        (CYLINDER, math.pi * 0.015**2 * 0.05, (0.085, 0.035, 0.1, 0.115, 0.065, 0.15)),
        (
            replace(CYLINDER, out=(-7.0, 0.0, 0.0)),
            math.pi * 0.015**2 * 0.05,
            (0.05, 0.035, 0.085, 0.1, 0.065, 0.115),
        ),
    ],
)
def test_a_chill_stands_on_its_contact_face(
    chill: ChillGeometry, volume: float, bounds: tuple[float, ...]
) -> None:
    solid = chill.solid()
    assert is_valid(solid)
    assert is_closed_solid(solid)
    assert volume_m3(solid) == pytest.approx(volume, rel=_RTOL)
    # The bounding box has OCCT's tolerance around it.
    assert _bounds_m(solid) == pytest.approx(bounds, abs=2e-7)


@pytest.mark.parametrize(("chill", "height_m"), [(BLOCK, 0.02), (CYLINDER, 0.05)])
def test_the_center_lies_half_the_height_out_of_the_metal(
    chill: ChillGeometry, height_m: float
) -> None:
    out = np.array((1.0, 2.0, 2.0)) / 3.0
    solid = replace(chill, out=(2.0, 4.0, 4.0)).solid()
    center_m, _inertia = center_and_inertia(solid)
    expected = np.array(chill.contact_m) + height_m / 2.0 * out
    assert np.array(center_m) == pytest.approx(expected, abs=_ROUNDING_M)


@pytest.mark.parametrize(
    ("chill", "changes", "field"),
    [
        (BLOCK, {"length_m": 0.0}, "length_m"),
        (BLOCK, {"width_m": -0.01}, "width_m"),
        (BLOCK, {"thickness_m": None}, "thickness_m"),
        (BLOCK, {"thickness_m": 1e-8}, "thickness_m"),
        (BLOCK, {"contact_m": (0.0, math.nan, 0.0)}, "contact_m"),
        (BLOCK, {"out": (0.0, 0.0, 0.0)}, "out"),
        (BLOCK, {"along": (0.0, 0.0, -3.0)}, "along"),
        (CYLINDER, {"diameter_m": math.inf}, "diameter_m"),
        (CYLINDER, {"length_m": 0.0}, "length_m"),
        (CYLINDER, {"out": (0.0, 0.0, 0.0)}, "out"),
    ],
)
def test_an_impossible_chill_is_named(
    chill: ChillGeometry, changes: dict[str, Any], field: str
) -> None:
    with pytest.raises(ValueError, match=f"^under the boss: .*{field}"):
        chill_solids({"good": BLOCK, "under the boss": replace(chill, **changes)})


def test_the_solids_keep_their_names_and_order() -> None:
    assert list(chill_solids({"b": CYLINDER, "a": BLOCK})) == ["b", "a"]
