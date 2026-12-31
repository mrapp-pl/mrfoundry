"""Solids of the parts of a gating system: volumes, contacts and refusals.

All sizes are invented and chosen only to make the shapes easy to check.
"""

import itertools
import math
from collections.abc import Callable
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad import (
    FilterGeometry,
    GatingPartGeometry,
    IngateGeometry,
    RunnerGeometry,
    SprueGeometry,
    Vector3,
    fuse_solids,
    gating_contacts,
    gating_solids,
    is_closed_solid,
    is_valid,
    read_step,
    shape_signature,
    volume_m3,
    write_step,
)
from mrfoundry.cad.solids import center_and_inertia

ROUNDING_RTOL = 1e-9
STEP_RTOL = 1e-6
Z: Vector3 = (0.0, 0.0, 1.0)
DRAFT_RAD = math.radians(10.0)
BLOCK_M = (0.2, 0.15, 0.1)

SPRUE = SprueGeometry(0.04, 0.025, 0.2, (-0.08, -0.05, 0.03), Z)
RUNNER = RunnerGeometry(((-0.08, -0.07, 0.0), (-0.08, 0.14, 0.0)), Z, 0.03, 0.03, DRAFT_RAD)
INGATE = IngateGeometry(
    (-0.065, 0.03, 0.0), (0.0, 0.03, 0.0), 0.01, 0.004, Z, 0.03, 0.01, DRAFT_RAD
)
FILTER = FilterGeometry(0.05, 0.05, 0.02, (-0.08, -0.01, 0.015), (0.0, 1.0, 0.0), Z)
SYSTEM: dict[str, GatingPartGeometry] = {
    "sprue": SPRUE,
    "runner": RUNNER,
    "ingate 1": INGATE,
    "ingate 2": replace(
        INGATE, runner_point_m=(-0.065, 0.11, 0.0), casting_point_m=(0.0, 0.11, 0.0)
    ),
    "filter": FILTER,
}


def _block() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BLOCK_M).Shape()


def _box(corner: Vector3, size: Vector3) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(gp_Pnt(*corner), *size).Shape()


def _trapezoid_m2(width_m: float, height_m: float, draft_rad: float) -> float:
    return height_m * (width_m - height_m * math.tan(draft_rad))


def _length_m(points: tuple[Vector3, ...]) -> float:
    return sum(math.dist(a, b) for a, b in itertools.pairwise(points))


def _assert_one_valid_solid(solid: TopoDS_Shape) -> None:
    assert is_valid(solid)
    assert is_closed_solid(solid)
    signature = shape_signature(solid)
    assert (signature.solids, signature.shells) == (1, 1)


def _center(solid: TopoDS_Solid) -> list[float]:
    return [float(value) for value in center_and_inertia(solid)[0]]


def _rotation() -> np.ndarray:
    """A rotation that puts no axis of the model on a coordinate axis."""
    a, b = 0.7, -1.1
    about_x = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    about_y = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
    return np.asarray(about_x @ about_y)


def _turned(vector: Vector3) -> Vector3:
    x, y, z = (_rotation() @ np.array(vector)).tolist()
    return (x, y, z)


def _turned_part(part: GatingPartGeometry) -> GatingPartGeometry:
    match part:
        case SprueGeometry():
            return replace(part, bottom_m=_turned(part.bottom_m), axis=_turned(part.axis))
        case RunnerGeometry():
            points = tuple(_turned(point) for point in part.points_m)
            return replace(part, points_m=points, up=_turned(part.up))
        case IngateGeometry():
            return replace(
                part,
                runner_point_m=_turned(part.runner_point_m),
                casting_point_m=_turned(part.casting_point_m),
                up=_turned(part.up),
            )
        case FilterGeometry():
            return replace(
                part,
                center_m=_turned(part.center_m),
                direction=_turned(part.direction),
                up=_turned(part.up),
            )


# --- volumes against the closed formulas ---


def _frustum_m3(top_d_m: float, bottom_d_m: float, height_m: float) -> float:
    return math.pi * height_m / 12.0 * (top_d_m**2 + top_d_m * bottom_d_m + bottom_d_m**2)


@pytest.mark.parametrize("axis", [Z, (1.0, -2.0, 0.5), (0.0, 0.0, -3.0)])
@pytest.mark.parametrize(
    ("top_d_m", "bottom_d_m"),
    [(0.04, 0.025), (0.025, 0.04), (0.03, 0.03), (0.03, 0.03 + 1e-9), (0.03, 0.03 + 3e-7)],
)
def test_sprue_has_the_volume_of_a_frustum(
    top_d_m: float, bottom_d_m: float, axis: Vector3
) -> None:
    solid = SprueGeometry(top_d_m, bottom_d_m, 0.2, (0.1, 0.2, 0.3), axis).solid()

    _assert_one_valid_solid(solid)
    expected = _frustum_m3(top_d_m, bottom_d_m, 0.2)
    assert volume_m3(solid) == pytest.approx(expected, rel=ROUNDING_RTOL)


def test_sprue_stands_on_its_bottom_with_the_wide_end_at_the_top() -> None:
    top, bottom, height = 0.04, 0.02, 0.2
    solid = SprueGeometry(top, bottom, height, (0.1, 0.2, 0.3), (0.0, 5.0, 0.0)).solid()

    r, s = bottom / 2.0, top / 2.0
    above_m = height / 4.0 * (r * r + 2 * r * s + 3 * s * s) / (r * r + r * s + s * s)
    assert _center(solid) == pytest.approx([0.1, 0.2 + above_m, 0.3], abs=1e-9)


@pytest.mark.parametrize("draft_rad", [0.0, DRAFT_RAD])
@pytest.mark.parametrize(
    "points",
    [
        ((0.0, 0.0, 0.0), (0.3, 0.0, 0.0)),
        ((0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.3, 0.2, 0.0)),
        ((0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.4, 0.17, 0.0)),
        ((0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.1, 0.1, 0.0)),
        ((0.0, 0.0, 0.0), (0.1, 0.0, 0.0), (0.3, 0.0, 0.0)),
        ((0.0, 0.0, 0.0), (0.2, 0.0, 0.0), (0.2, 0.1, 0.0), (0.0, 0.1, 0.0), (-0.1, 0.3, 0.0)),
        ((0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.3, 0.01, 0.0), (0.6, 0.01, 0.0)),
    ],
    ids=[
        "straight",
        "90 degrees",
        "other angle",
        "sharp angle",
        "point on a piece",
        "U turn",
        "jog",
    ],
)
def test_runner_has_the_volume_of_section_times_length(
    points: tuple[Vector3, ...], draft_rad: float
) -> None:
    runner = RunnerGeometry(points, Z, 0.03, 0.02, draft_rad)

    for part in (runner, _turned_part(runner)):
        solid = part.solid()
        _assert_one_valid_solid(solid)
        expected = _trapezoid_m2(0.03, 0.02, draft_rad) * _length_m(points)
        assert volume_m3(solid) == pytest.approx(expected, rel=ROUNDING_RTOL)


def test_corner_of_the_runner_is_the_union_of_its_pieces() -> None:
    # An L of two boxes, built without the module: closed corner, no metal twice.
    runner = RunnerGeometry(((0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.3, 0.2, 0.0)), Z, 0.03, 0.02, 0.0)
    boxes = fuse_solids(
        _box((0.0, -0.015, 0.0), (0.315, 0.03, 0.02)),
        _box((0.285, -0.015, 0.0), (0.03, 0.215, 0.02)),
    )

    solid = runner.solid()

    expected = volume_m3(boxes)
    assert volume_m3(solid) == pytest.approx(expected, rel=ROUNDING_RTOL)
    assert volume_m3(fuse_solids(solid, boxes)) == pytest.approx(expected, rel=ROUNDING_RTOL)


def test_runner_rises_along_up_from_its_line_and_is_wide_at_the_base() -> None:
    runner = RunnerGeometry(((0.0, 0.0, 0.0), (0.3, 0.0, 0.0)), (0.0, 0.0, -2.0), 0.03, 0.02, 0.5)

    base, top = 0.03, 0.03 - 2 * 0.02 * math.tan(0.5)
    height_m = 0.02 / 3.0 * (base + 2 * top) / (base + top)
    assert _center(runner.solid()) == pytest.approx([0.15, 0.0, -height_m], abs=1e-9)


@pytest.mark.parametrize("draft_rad", [0.0, DRAFT_RAD])
def test_ingate_has_the_volume_of_a_prism_with_both_overlaps(draft_rad: float) -> None:
    ingate = replace(INGATE, casting_point_m=(0.0, 0.05, 0.02), draft_angle_rad=draft_rad)

    length = math.dist(ingate.runner_point_m, ingate.casting_point_m) + 0.01 + 0.004
    for part in (ingate, _turned_part(ingate)):
        solid = part.solid()
        _assert_one_valid_solid(solid)
        expected = _trapezoid_m2(0.03, 0.01, draft_rad) * length
        assert volume_m3(solid) == pytest.approx(expected, rel=ROUNDING_RTOL)


def test_each_overlap_of_the_ingate_is_at_its_own_end() -> None:
    solid = replace(INGATE, draft_angle_rad=0.0).solid()

    # From x = -0.065 - 0.01 to x = 0.004, the base at z = 0.
    assert _center(solid) == pytest.approx([(-0.075 + 0.004) / 2.0, 0.03, 0.005], abs=1e-9)


def test_filter_is_a_box_around_its_center() -> None:
    geometry = FilterGeometry(0.05, 0.03, 0.02, (0.1, 0.2, 0.3), (0.0, 4.0, 0.0), (0.0, 1.0, 1.0))

    solid = geometry.solid()

    _assert_one_valid_solid(solid)
    box = _box((0.075, 0.19, 0.285), (0.05, 0.02, 0.03))
    assert volume_m3(solid) == pytest.approx(0.05 * 0.03 * 0.02, rel=ROUNDING_RTOL)
    assert volume_m3(fuse_solids(solid, box)) == pytest.approx(volume_m3(box), rel=ROUNDING_RTOL)


def test_section_areas() -> None:
    assert SPRUE.top_area_m2() == pytest.approx(math.pi * 0.02**2)
    assert SPRUE.bottom_area_m2() == pytest.approx(math.pi * 0.0125**2)
    assert RUNNER.section_area_m2() == pytest.approx(_trapezoid_m2(0.03, 0.03, DRAFT_RAD))
    assert INGATE.section_area_m2() == pytest.approx(_trapezoid_m2(0.03, 0.01, DRAFT_RAD))
    assert FILTER.face_area_m2() == pytest.approx(0.0025)


# --- the whole system, contacts and STEP ---


@pytest.mark.parametrize("turned", [False, True], ids=["mold top Z", "tilted mold top"])
def test_system_with_block_is_one_valid_solid_that_survives_step(
    turned: bool, tmp_path: Path
) -> None:
    parts = {name: _turned_part(part) if turned else part for name, part in SYSTEM.items()}
    solids = gating_solids(parts)
    assert list(solids) == list(SYSTEM)
    # The same block, built as a "filter" so that it can be turned too.
    x, y, z = BLOCK_M
    block = FilterGeometry(y, z, x, (x / 2, y / 2, z / 2), (1.0, 0.0, 0.0), Z)
    casting = (_turned_part(block) if turned else block).solid()

    assert gating_contacts({**solids, "casting": casting}) == [
        ("sprue", "runner"),
        ("runner", "ingate 1"),
        ("runner", "ingate 2"),
        ("runner", "filter"),
        ("ingate 1", "casting"),
        ("ingate 2", "casting"),
    ]

    fused = casting
    for name in ("ingate 1", "runner", "ingate 2", "filter", "sprue"):  # each meets the last ones
        fused = fuse_solids(fused, solids[name])
    _assert_one_valid_solid(fused)
    for name, solid in {**solids, "system": fused}.items():
        path = tmp_path / f"{name}.step"
        write_step(solid, path, "AP242", verify=True)
        read = read_step(path)
        _assert_one_valid_solid(read)
        assert volume_m3(read) == pytest.approx(volume_m3(solid), rel=STEP_RTOL)


BOX = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))


@pytest.mark.parametrize(
    "other",
    [
        _box((0.1, 0.0, 0.0), (0.1, 0.1, 0.1)),
        _box((0.1, 0.04, 0.04), (0.01, 0.01, 0.01)),
        _box((0.05, 0.05, 0.05), (0.1, 0.1, 0.1)),
        _box((0.04, 0.04, 0.04), (0.01, 0.01, 0.01)),
    ],
    ids=["face", "part of a face", "volume", "inside"],
)
def test_a_face_or_a_volume_in_common_is_contact(other: TopoDS_Shape) -> None:
    assert gating_contacts({"a": BOX, "b": other}) == [("a", "b")]


@pytest.mark.parametrize(
    "other",
    [
        _box((0.1, 0.1, 0.0), (0.1, 0.1, 0.1)),
        BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(0.12, 0.05, 0.0), gp_Dir(0.0, 0.0, 1.0)), 0.02, 0.1
        ).Shape(),
        _box((0.1, 0.1, 0.1), (0.1, 0.1, 0.1)),
        _box((0.100001, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ],
    ids=["edge", "line on a face", "point", "gap of 1 um"],
)
def test_an_edge_a_point_or_a_gap_is_not_contact(other: TopoDS_Shape) -> None:
    touching = _box((-0.1, 0.0, 0.0), (0.1, 0.1, 0.1))
    with pytest.raises(ValueError, match=r"no contact with any other part .*: b$"):
        gating_contacts({"a": BOX, "b": other, "c": touching})


@pytest.mark.parametrize("bottom_z_m", [-0.05, 0.0, 0.01, 0.08])
@pytest.mark.parametrize("height_m", [0.03, 0.1, 0.2])
def test_sprue_that_touches_a_flat_side_along_a_line_is_not_contact(
    bottom_z_m: float, height_m: float
) -> None:
    # OCCT fuses many of these pairs into one invalid solid.
    touching = _box((-0.1, 0.0, 0.0), (0.1, 0.1, 0.1))
    for x in (0.01, 0.03, 0.05, 0.08):
        sprue = SprueGeometry(0.03, 0.03, height_m, (x, -0.015, bottom_z_m), Z).solid()
        with pytest.raises(ValueError, match=r"no contact with any other part .*: sprue$"):
            gating_contacts({"box": BOX, "sprue": sprue, "touching": touching})


def test_ingate_short_of_the_runner_is_refused_by_name() -> None:
    moved = replace(INGATE, runner_point_m=(-0.05, 0.03, 0.0), runner_overlap_m=0.001)
    solids = gating_solids({**SYSTEM, "ingate 1": moved})

    with pytest.raises(ValueError, match=r"no contact .*: ingate 1$"):
        gating_contacts(solids)


def test_contacts_of_no_part_and_of_a_single_part() -> None:
    assert gating_solids({}) == {}
    assert gating_contacts({}) == []
    with pytest.raises(ValueError, match=r"no contact .*: a$"):
        gating_contacts({"a": BOX})


def test_contacts_need_one_valid_solid_for_each_name() -> None:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, BOX)
    builder.Add(compound, _box((0.5, 0.0, 0.0), (0.1, 0.1, 0.1)))

    with pytest.raises(ValueError, match="b must be one valid solid"):
        gating_contacts({"a": BOX, "b": compound})
    with pytest.raises(ValueError, match="b must be one valid solid"):
        gating_contacts({"a": BOX, "b": TopoDS_Shape()})


# --- refusals ---


def _with(part: GatingPartGeometry, field: str, value: object) -> GatingPartGeometry:
    changed: dict[str, Any] = {field: value}
    result: GatingPartGeometry = replace(cast(Any, part), **changed)
    return result


LENGTHS = [
    *((SPRUE, field) for field in ("top_d_m", "bottom_d_m", "height_m")),
    *((RUNNER, field) for field in ("width_m", "height_m")),
    *(
        (INGATE, field)
        for field in ("width_m", "height_m", "runner_overlap_m", "casting_overlap_m")
    ),
    *((FILTER, field) for field in ("face_width_m", "face_height_m", "thickness_m")),
]


@pytest.mark.parametrize("value", [0.0, -0.01, math.nan, math.inf, True, 5e-8])
@pytest.mark.parametrize(
    ("part", "field"), LENGTHS, ids=[f"{type(part).__name__}.{field}" for part, field in LENGTHS]
)
def test_impossible_length_names_part_and_field(
    part: GatingPartGeometry, field: str, value: float
) -> None:
    with pytest.raises(ValueError, match=rf"^part 7: {field} "):
        gating_solids({"part 7": _with(part, field, value)})


VECTORS = [
    (SPRUE, "bottom_m"),
    (SPRUE, "axis"),
    (RUNNER, "up"),
    (INGATE, "runner_point_m"),
    (INGATE, "casting_point_m"),
    (INGATE, "up"),
    (FILTER, "center_m"),
    (FILTER, "direction"),
    (FILTER, "up"),
]


@pytest.mark.parametrize("value", [(0.0, math.nan, 1.0), (math.inf, 0.0, 1.0), (0.0, 1.0)])
@pytest.mark.parametrize(
    ("part", "field"), VECTORS, ids=[f"{type(part).__name__}.{field}" for part, field in VECTORS]
)
def test_impossible_vector_names_part_and_field(
    part: GatingPartGeometry, field: str, value: tuple[float, ...]
) -> None:
    with pytest.raises(ValueError, match=rf"^part 7: {field} must be three finite numbers"):
        gating_solids({"part 7": _with(part, field, value)})


@pytest.mark.parametrize("value", [None, "0.1", (0.1, None, 0.0)])
@pytest.mark.parametrize("part", [SPRUE, RUNNER, INGATE, FILTER])
def test_missing_field_is_named(part: GatingPartGeometry, value: object) -> None:
    for field in fields(part):
        with pytest.raises(ValueError, match=rf"^part 7: {field.name}\b"):
            gating_solids({"part 7": _with(part, field.name, value)})


@pytest.mark.parametrize(
    ("part", "field"), [(SPRUE, "axis"), (RUNNER, "up"), (INGATE, "up"), (FILTER, "direction")]
)
def test_zero_direction_is_refused(part: GatingPartGeometry, field: str) -> None:
    with pytest.raises(ValueError, match=rf"^part 7: {field} must be a non-zero vector"):
        gating_solids({"part 7": _with(part, field, (0.0, 0.0, 0.0))})


@pytest.mark.parametrize("part", [RUNNER, INGATE])
@pytest.mark.parametrize(
    ("draft_rad", "message"),
    [
        (math.radians(80.0), "closes the trapezoid"),
        (math.pi / 2.0, "must be below pi/2"),
        (3.0, "must be below pi/2"),
        (-0.1, "must be a finite non-negative number"),
        (math.nan, "must be a finite non-negative number"),
    ],
)
def test_impossible_draft_is_refused(
    part: RunnerGeometry | IngateGeometry, draft_rad: float, message: str
) -> None:
    with pytest.raises(ValueError, match=f"^part 7: draft_angle_rad.*{message}"):
        gating_solids({"part 7": replace(part, draft_angle_rad=draft_rad)})


def test_draft_that_closes_the_trapezoid_exactly_is_refused() -> None:
    with pytest.raises(ValueError, match="closes the trapezoid"):
        replace(RUNNER, draft_angle_rad=math.atan(0.5)).solid()


@pytest.mark.parametrize(
    ("points", "message"),
    [
        ((), "points_m must hold at least two points"),
        (((0, 0, 0),), "points_m must hold at least two points"),
        (((0, 0, 0), (0.1, math.nan, 0)), r"points_m\[1\] must be three finite numbers"),
        (((0, 0, 0), (0.1, 0, 0), (0.1, 0, 0)), r"points_m\[1\] and points_m\[2\] are the same"),
        (((-1e308, 0, 0), (1e308, 0, 0)), r"points_m\[0\] and points_m\[1\] are too far apart"),
        (((0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0, 0.1, 0.1)), "the line lies in no plane"),
        (((0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0.1)), "up must be perpendicular to the line"),
        (((0, 0, 0), (0.1, 0, 0.1)), "up must be perpendicular to the line"),
        (((0, 0, 0), (0.2, 0, 0), (0.1, 0, 0)), r"turns back on itself at points_m\[1\]"),
        (
            ((0, 0, 0), (0.3, 0, 0), (0.3, 0.2, 0), (0.1, 0.2, 0), (0.1, -0.2, 0)),
            r"crosses or touches itself.*points_m\[0\] meets the piece from points_m\[3\]",
        ),
        (((0, 0, 0), (0.3, 0, 0), (0.3, 0.3, 0), (0, 0, 0)), "crosses or touches itself"),
        (((0, 0, 0), (0.3, 0, 0), (0.3, 0.02, 0), (0, 0.02, 0)), "too short for its corners"),
        # The end of the line comes back beside its start, closer than the width.
        (
            ((0, 0, 0), (0.3, 0, 0), (0.3, 0.2, 0), (0.1, 0.2, 0), (0.1, 0.01, 0)),
            "two parts of the runner meet away from a corner",
        ),
    ],
)
def test_impossible_runner_line_is_refused(points: tuple[Vector3, ...], message: str) -> None:
    with pytest.raises(ValueError, match=f"^part 7: .*{message}"):
        gating_solids({"part 7": replace(RUNNER, points_m=points)})


def test_ingate_without_length_or_with_up_along_it_is_refused() -> None:
    with pytest.raises(ValueError, match="runner_point_m and casting_point_m are the same point"):
        replace(INGATE, casting_point_m=INGATE.runner_point_m).solid()
    with pytest.raises(ValueError, match="runner_point_m and casting_point_m are too far apart"):
        replace(INGATE, runner_point_m=(-1e308, 0, 0), casting_point_m=(1e308, 0, 0)).solid()
    with pytest.raises(ValueError, match="up is parallel to the ingate"):
        replace(INGATE, up=(-3.0, 0.0, 0.0)).solid()


def test_filter_with_up_along_its_direction_is_refused() -> None:
    with pytest.raises(ValueError, match="up is parallel to direction"):
        replace(FILTER, up=(0.0, 1.0, 0.0)).solid()


@pytest.mark.parametrize(
    "build",
    [
        replace(SPRUE, height_m=1e300).solid,
        replace(FILTER, thickness_m=1e100).solid,
        replace(RUNNER, width_m=2e-7, height_m=2e-7, draft_angle_rad=0.0).solid,
    ],
)
def test_size_outside_any_casting_scale_is_not_a_silent_result(
    build: Callable[[], TopoDS_Solid],
) -> None:
    with pytest.raises((ValueError, RuntimeError)):
        build()


def test_occt_failure_names_the_part() -> None:
    with pytest.raises(RuntimeError, match=r"^part 7: "):
        gating_solids({"part 7": replace(SPRUE, height_m=1e300)})
