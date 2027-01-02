"""The drawn shape of a chill is the solid that mrf-cad builds. All sizes are invented."""

import math
import subprocess
import sys
from typing import Any

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.TopAbs import TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape

from mrfoundry.app.chill_geometry import ChillShape, chill_shape, length_direction
from mrfoundry.app.chill_record import BlockChill, Chill, CylinderChill
from mrfoundry.app.chill_solids import solids_of_chills
from mrfoundry.app.gating_part_geometry import PartError, PartProblem
from mrfoundry.app.gating_part_record import Vector3
from mrfoundry.cad import volume_m3

BLOCK = BlockChill(
    name="block",
    material_id="fake_iron",
    contact_m=(0.1, 0.05, 0.1),
    out=(0.0, 0.0, 1.0),
    length_m=0.06,
    width_m=0.04,
    thickness_m=0.02,
    turn_rad=0.0,
)
CYLINDER = CylinderChill(
    name="cylinder",
    material_id="fake_iron",
    contact_m=(0.1, 0.05, 0.1),
    out=(0.0, 0.0, 1.0),
    diameter_m=0.03,
    length_m=0.05,
)
_OUTS: list[Vector3] = [
    (0.0, 0.0, 1.0),
    (0.0, 0.0, -2.0),
    (1.0, 0.0, 0.0),
    (-1.0, 0.1, 0.0),
    (1.0, 1.0, 0.0),
    (0.36, 0.48, 0.8),
]


def _corners_m(solid: TopoDS_Shape) -> np.ndarray:
    found = set()
    corners = TopExp_Explorer(solid, TopAbs_VERTEX)
    while corners.More():
        point = BRep_Tool.Pnt_s(TopoDS.Vertex(corners.Current()))
        found.add((round(point.X(), 10), round(point.Y(), 10), round(point.Z(), 10)))
        corners.Next()
    return np.array(sorted(found))


def _bounds_m(solid: TopoDS_Shape) -> tuple[float, ...]:
    box = Bnd_Box()
    box.SetGap(0.0)
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    return low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z()


def _drawn_m(chill: Chill) -> np.ndarray:
    drawn: np.ndarray = np.array(chill_shape(chill).corners_m) + np.array(chill.contact_m)
    return drawn


def _volume_m3(shape: ChillShape) -> float:
    """The volume inside the faces, which is positive only if all of them face outward."""
    corners = np.array(shape.corners_m)
    return sum(
        float(np.dot(corners[face[0]], np.cross(corners[face[i]], corners[face[i + 1]]))) / 6.0
        for face in shape.faces
        for i in range(1, len(face) - 1)
    )


@pytest.mark.parametrize("out", _OUTS)
@pytest.mark.parametrize("turn_deg", [0.0, 30.0, -100.0])
def test_a_block_is_drawn_where_its_solid_is(out: Vector3, turn_deg: float) -> None:
    chill = BLOCK.model_copy(update={"out": out, "turn_rad": math.radians(turn_deg)})
    [solid] = solids_of_chills([chill]).values()
    drawn = np.array(sorted(map(tuple, np.round(_drawn_m(chill), 10).tolist())))
    assert len(drawn) == 8
    # Each corner has its like: an order by coordinates may differ in the last digit.
    for corner in _corners_m(solid):
        assert np.linalg.norm(drawn - corner, axis=1).min() < 1e-9
    assert volume_m3(solid) == pytest.approx(0.06 * 0.04 * 0.02)
    assert _volume_m3(chill_shape(chill)) == pytest.approx(0.06 * 0.04 * 0.02)


@pytest.mark.parametrize("out", _OUTS)
def test_a_cylinder_is_drawn_where_its_solid_is(out: Vector3) -> None:
    chill = CYLINDER.model_copy(update={"out": out})
    [solid] = solids_of_chills([chill]).values()
    assert volume_m3(solid) == pytest.approx(math.pi * 0.015**2 * 0.05)
    drawn = _drawn_m(chill)
    # Between its corners a side lies at most 0.02 mm inside this circle.
    assert (*drawn.min(axis=0), *drawn.max(axis=0)) == pytest.approx(_bounds_m(solid), abs=3e-5)
    exact = math.pi * 0.015**2 * 0.05
    assert 0.99 * exact < _volume_m3(chill_shape(chill)) < exact


def test_the_turn_is_counterclockwise_seen_from_outside() -> None:
    quarter = math.pi / 2.0
    assert length_direction((0.0, 0.0, 3.0), 0.0) == pytest.approx((1.0, 0.0, 0.0))
    assert length_direction((0.0, 0.0, 3.0), quarter) == pytest.approx((0.0, 1.0, 0.0))
    assert length_direction((0.0, 0.0, -1.0), quarter) == pytest.approx((0.0, -1.0, 0.0))
    # On a face across the x axis, also one with a draft, the length starts along y.
    assert length_direction((1.0, 0.0, 0.0), 0.0) == pytest.approx((0.0, 1.0, 0.0))
    inclined = length_direction((math.cos(0.35), 0.0, math.sin(0.35)), 0.0)  # 20 degrees
    assert inclined == pytest.approx((math.sin(0.35), 0.0, -math.cos(0.35)))
    drafted = length_direction((math.cos(0.05), 0.0, math.sin(0.05)), 0.0)
    assert drafted == pytest.approx((0.0, 1.0, 0.0))


@pytest.mark.parametrize(
    ("chill", "changes", "problem", "field"),
    [
        (BLOCK, {"length_m": 0.0}, PartProblem.NOT_POSITIVE, "length_m"),
        (BLOCK, {"width_m": 1e-8}, PartProblem.TOO_SMALL, "width_m"),
        (BLOCK, {"thickness_m": 1e7}, PartProblem.TOO_LARGE, "thickness_m"),
        (BLOCK, {"contact_m": (0.0, 1e7, 0.0)}, PartProblem.TOO_LARGE, "contact_m"),
        (BLOCK, {"out": (0.0, 0.0, 0.0)}, PartProblem.ZERO_DIRECTION, "out"),
        (CYLINDER, {"diameter_m": -1.0}, PartProblem.NOT_POSITIVE, "diameter_m"),
        (CYLINDER, {"length_m": 0.0}, PartProblem.NOT_POSITIVE, "length_m"),
    ],
)
def test_an_impossible_chill_is_refused(
    chill: Chill, changes: dict[str, Any], problem: PartProblem, field: str
) -> None:
    with pytest.raises(PartError) as caught:
        chill_shape(chill.model_copy(update=changes))
    assert (caught.value.problem, caught.value.fields) == (problem, (field,))


def test_two_chills_with_one_name_are_refused() -> None:
    with pytest.raises(ValueError, match="two chills have the name block"):
        solids_of_chills([BLOCK, BLOCK])


def test_the_record_and_the_shape_need_neither_qt_nor_ocp() -> None:
    code = (
        "import sys, mrfoundry.app.chill_geometry, mrfoundry.app.chill_file; "
        "print([name for name in ('OCP', 'PySide6') if name in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
    code = (
        "import sys, mrfoundry.app.chill_solids; "
        "print('PySide6' in sys.modules or 'OCP' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
