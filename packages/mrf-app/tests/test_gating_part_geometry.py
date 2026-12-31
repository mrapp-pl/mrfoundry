"""The drawn shapes of the gating parts against the solids of mrf-cad.

Every size is a test value that is easy to follow, not an engineering value.
"""

import itertools
import math
from typing import Any

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.Precision import Precision

from mrfoundry.app import gating_part_geometry as geometry
from mrfoundry.app.gating_part_geometry import PartError, PartProblem, PartShape, part_shape
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.cad.gating_parts import (
    FilterGeometry,
    GatingPartGeometry,
    IngateGeometry,
    RunnerGeometry,
    SprueGeometry,
)
from mrfoundry.cad.solids import volume_m3

_SOLIDS: dict[PartKind, type[GatingPartGeometry]] = {
    PartKind.SPRUE: SprueGeometry,
    PartKind.RUNNER: RunnerGeometry,
    PartKind.INGATE: IngateGeometry,
    PartKind.FILTER: FilterGeometry,
}
_UP = (0.0, 0.0, 1.0)
_SPRUE = SpruePart(
    top_d_m=0.04, bottom_d_m=0.03, height_m=0.2, bottom_m=(0.1, -0.05, 0.02), axis=(0, 0, 2)
)
_RUNNER = RunnerPart(
    points_m=((0.0, 0.0, 0.0), (0.1, 0.0, 0.0), (0.15, 0.08, 0.0), (0.3, 0.08, 0.0)),
    up=_UP,
    width_m=0.03,
    height_m=0.02,
    draft_angle_rad=math.radians(10),
)
_INGATE = IngatePart(
    runner_point_m=(0.05, 0.015, 0.0),
    casting_point_m=(0.07, 0.06, 0.01),
    runner_overlap_m=0.004,
    casting_overlap_m=0.002,
    up=_UP,
    width_m=0.03,
    height_m=0.008,
    draft_angle_rad=math.radians(5),
)
_FILTER = FilterPart(
    face_width_m=0.05,
    face_height_m=0.04,
    thickness_m=0.02,
    center_m=(0.05, 0.0, 0.01),
    direction=(1.0, 0.2, 0.0),
    up=(0.1, 0.0, 1.0),
)


def _solid(part: GatingPart) -> Any:
    return _SOLIDS[part.kind](**dict(part))


def _bounds_of_solid(part: GatingPart) -> np.ndarray:
    box = Bnd_Box()
    box.SetGap(0.0)
    BRepBndLib.AddOptimal_s(_solid(part).solid(), box, False, False)
    corners = (box.CornerMin(), box.CornerMax())
    return np.array([[corner.X(), corner.Y(), corner.Z()] for corner in corners])


def _bounds(shape: PartShape) -> np.ndarray:
    return np.array([shape.points_m.min(axis=0), shape.points_m.max(axis=0)])


def _volume_m3(shape: PartShape) -> float:
    """The volume inside the faces, positive only when every face looks outward."""
    total = 0.0
    for face in shape.faces:
        corners = shape.points_m[list(face)]
        for second, third in itertools.pairwise(corners):
            total += float(corners[0] @ np.cross(second, third)) / 6.0
    return total


@pytest.mark.parametrize(
    "part",
    [
        _SPRUE,
        _SPRUE.model_copy(update={"axis": (1.0, 0.5, 2.0)}),
        _SPRUE.model_copy(update={"axis": (0.0, -1.0, 0.0), "bottom_d_m": 0.04}),
        _RUNNER,
        _RUNNER.model_copy(update={"up": (0.0, 0.0, -3.0), "draft_angle_rad": 0.0}),
        _INGATE,
        _INGATE.model_copy(update={"up": (0.3, 0.1, 1.0)}),
        _FILTER,
    ],
)
def test_a_shape_has_the_bounds_and_the_volume_of_the_solid(part: GatingPart) -> None:
    shape = part_shape(part)
    # The flat sides of a sprue stay inside the circle by up to this share of the radius.
    inside = 1.0 - math.cos(math.pi / geometry.SPRUE_SIDES)
    is_round = part.kind is PartKind.SPRUE
    np.testing.assert_allclose(
        _bounds(shape),
        _bounds_of_solid(part),
        rtol=0.0,
        atol=0.02 * inside if is_round else 1e-9,
    )
    volume = volume_m3(_solid(part).solid())
    assert _volume_m3(shape) == pytest.approx(volume, rel=1e-3 if is_round else 1e-9)


def test_every_face_is_flat_and_convex() -> None:
    for part in (_SPRUE, _RUNNER, _INGATE, _FILTER):
        shape = part_shape(part)
        for face in shape.faces:
            corners = shape.points_m[list(face)]
            steps = np.roll(corners, -1, axis=0) - corners
            turns = np.cross(steps, np.roll(steps, -1, axis=0))
            normal = turns.sum(axis=0) / np.linalg.norm(turns.sum(axis=0))
            assert np.all(turns @ normal > 0.0)
            assert np.abs((corners - corners[0]) @ normal).max() < 1e-12


def test_the_areas_are_those_of_the_parts() -> None:
    sizes = (0.03, 0.02, math.radians(10))
    assert geometry.section_area_m2(*sizes) == _solid(_RUNNER).section_area_m2()
    assert geometry.section_area_m2(0.03, 0.008, math.radians(5)) == (
        _solid(_INGATE).section_area_m2()
    )
    assert geometry.circle_area_m2(0.03) == _solid(_SPRUE).bottom_area_m2()


def _line(*points: tuple[float, float]) -> dict[str, Any]:
    return {"points_m": tuple((x, y, 0.0) for x, y in points)}


_P = PartProblem
_IMPOSSIBLE: list[tuple[GatingPart, dict[str, Any], PartProblem | None, tuple[str, ...], Any]] = [
    (_SPRUE, {"top_d_m": 0.0}, _P.NOT_POSITIVE, ("top_d_m",), ()),
    (_SPRUE, {"bottom_d_m": -0.01}, _P.NOT_POSITIVE, ("bottom_d_m",), ()),
    (_SPRUE, {"height_m": 1e-7}, _P.TOO_SMALL, ("height_m",), ()),
    (_SPRUE, {"axis": (0.0, 0.0, 0.0)}, _P.ZERO_DIRECTION, ("axis",), ()),
    (_RUNNER, {"draft_angle_rad": -0.1}, _P.BAD_ANGLE, ("draft_angle_rad",), ()),
    (_RUNNER, {"draft_angle_rad": math.pi / 2}, _P.BAD_ANGLE, ("draft_angle_rad",), ()),
    (_RUNNER, {"draft_angle_rad": 1.2}, _P.CLOSED_SECTION, ("draft_angle_rad",), ()),
    (_RUNNER, _line((0, 0)), _P.TOO_FEW_POINTS, ("points_m",), ()),
    (_RUNNER, _line((0, 0), (0.1, 0), (0.1, 0)), _P.SAME_POINTS, ("points_m",), (1, 2)),
    (_RUNNER, {"up": (0.0, 1.0, 1.0)}, _P.UP_NOT_PERPENDICULAR, ("up",), ()),
    (
        _RUNNER,
        {"points_m": ((0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0.2, 0.1, 0.1))},
        _P.NO_PLANE,
        ("points_m",),
        (),
    ),
    (_RUNNER, _line((0, 0), (0.2, 0), (0.1, 0)), _P.TURNS_BACK, ("points_m",), (1,)),
    (
        _RUNNER,
        _line((0, 0), (0.3, 0), (0.3, 0.2), (0.1, 0.2), (0.1, -0.2)),
        _P.LINE_MEETS_ITSELF,
        ("points_m",),
        (0, 3),
    ),
    (
        _RUNNER,
        _line((0, 0), (0.1, 0), (0.1, 0.01), (0.2, 0.01)) | {"width_m": 0.05},
        None,
        (),
        (),
    ),
    (
        _RUNNER,
        _line((0, 0), (0.1, 0), (0.1, 0.02), (0, 0.02)),
        _P.PIECE_TOO_SHORT,
        ("points_m",),
        (1, 2),
    ),
    (
        _RUNNER,
        _line((0, 0), (0.2, 0), (0.2, 0.1), (0.05, 0.1), (0.05, 0.01)),
        _P.SIDES_MEET,
        ("width_m",),
        (),
    ),
    (_INGATE, {"runner_overlap_m": 0.0}, _P.NOT_POSITIVE, ("runner_overlap_m",), ()),
    (
        _INGATE,
        {"casting_point_m": _INGATE.runner_point_m},
        _P.SAME_ENDS,
        ("runner_point_m", "casting_point_m"),
        (),
    ),
    (_INGATE, {"up": (0.02, 0.045, 0.01)}, _P.UP_ALONG_INGATE, ("up",), ()),
    (_FILTER, {"up": (-2.0, -0.4, 0.0)}, _P.UP_ALONG_FILTER, ("up",), ()),
    (_FILTER, {"direction": (0.0, 0.0, 0.0)}, _P.ZERO_DIRECTION, ("direction",), ()),
]


@pytest.mark.parametrize(("part", "change", "problem", "fields", "points"), _IMPOSSIBLE)
def test_what_mrf_cad_refuses_is_refused_with_its_field(
    part: GatingPart,
    change: dict[str, Any],
    problem: PartProblem | None,
    fields: tuple[str, ...],
    points: tuple[int, ...],
) -> None:
    changed = part.model_copy(update=change)
    if problem is None:  # nearly impossible, and still a part for both
        np.testing.assert_allclose(
            _bounds(part_shape(changed)), _bounds_of_solid(changed), atol=1e-9, rtol=0.0
        )
        return
    with pytest.raises(PartError) as refused:
        part_shape(changed)
    assert (refused.value.problem, refused.value.fields, refused.value.points) == (
        problem,
        fields,
        points,
    )
    with pytest.raises(ValueError, match=r".") as of_cad:
        _solid(changed).solid()
    assert any(field in str(of_cad.value) for field in (*fields, "points_m"))


def test_random_runners_are_accepted_and_refused_as_by_mrf_cad() -> None:
    random = np.random.default_rng(3387)
    accepted = 0
    for _ in range(150):
        points = tuple((float(x), float(y), 0.0) for x, y in random.uniform(0, 0.2, (4, 2)))
        part = _RUNNER.model_copy(update={"points_m": points, "width_m": 0.02})
        try:
            solid = _solid(part).solid()
        except ValueError:
            with pytest.raises(PartError):
                part_shape(part)
            continue
        accepted += 1
        assert _volume_m3(part_shape(part)) == pytest.approx(volume_m3(solid), rel=1e-9)
    assert 20 < accepted < 130


def test_a_typing_error_far_from_every_size_is_named() -> None:
    for change, field in (
        ({"height_m": 1e200}, "height_m"),
        ({"bottom_m": (0, 1e9, 0)}, "bottom_m"),
    ):
        with pytest.raises(PartError) as refused:
            part_shape(_SPRUE.model_copy(update=change))
        assert refused.value.problem is PartProblem.TOO_LARGE
        assert refused.value.fields == (field,)


def test_the_tolerances_are_those_of_occt() -> None:
    assert Precision.Confusion_s() == geometry.SAME_POINT_M
    assert Precision.Angular_s() == geometry._PARALLEL_RAD


# -- placing with the mouse --------------------------------------------------------------


def test_a_line_of_sight_meets_the_plane_at_its_level() -> None:
    up = (0.36, 0.48, 0.8)
    eye, seen = np.array((0.4, 0.5, 0.9)), np.array((0.1, 0.2, 0.3))
    level_m = geometry.level_along_m((0.1, 0.2, 0.3), (3.6, 4.8, 8.0))
    assert level_m == pytest.approx(0.036 + 0.096 + 0.24)
    way = 3.0 * (seen - eye)
    found = geometry.seen_in_plane_m(tuple(eye), tuple(way), up, level_m)
    assert found == pytest.approx(tuple(seen), abs=1e-12)
    assert geometry.seen_in_plane_m(tuple(eye), tuple(-way), up, level_m) is None, "behind the eye"


@pytest.mark.parametrize(("angle_deg", "is_seen"), [(4.9, False), (5.1, True), (-5.1, True)])
def test_a_plane_seen_from_the_side_has_no_place(angle_deg: float, is_seen: bool) -> None:
    slope = math.tan(math.radians(angle_deg))
    level_m = math.copysign(0.1, angle_deg)
    found = geometry.seen_in_plane_m((0.0, 0.0, 0.0), (1.0, 0.0, slope), _UP, level_m)
    assert (found is not None) == is_seen


def test_the_middle_of_the_runner_is_on_the_nearest_piece() -> None:
    # Beside the last piece, on the top face; then beyond the start of the line.
    assert geometry.middle_of_runner_m(_RUNNER, (0.25, 0.09, 0.02)) == pytest.approx(
        (0.25, 0.08, 0.01)
    )
    assert geometry.middle_of_runner_m(_RUNNER, (-0.01, 0.004, 0.0)) == pytest.approx(
        (0.0, 0.0, 0.01)
    )
