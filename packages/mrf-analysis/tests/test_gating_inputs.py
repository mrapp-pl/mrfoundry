"""Tests of the gating inputs derived from the casting model (ADR 0016, section 1).

Every expected value is computed by hand on an analytic solid: an axis-aligned box and a
prism over a regular hexagon (the T0 cylinder mesh with six sections). The densities and
masses are fictitious round numbers, not material data.
"""

import math
import sys
import warnings
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from mrfoundry.analysis.gating_inputs import (
    CASTING_HEIGHT_ABOVE_GATE_QUANTITY,
    casting_heights,
    enclosed_volume_m3,
    mass_balance,
    snap_ingates,
)
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh, cube, cylinder

# A box x in [0, 0.2], y in [0, 0.1], z in [0, 0.3] m: volume 0.006 m3.
BOX_MIN = (0.0, 0.0, 0.0)
BOX_MAX = (0.2, 0.1, 0.3)
BOX_VOLUME_M3 = 0.2 * 0.1 * 0.3
DENSITY = 7000.0  # fictitious solid density, kg/m3
UP_Z = (0.0, 0.0, 1.0)

SUBNORMAL_VALUES = [5e-324, sys.float_info.min / 2.0]
"""The smallest subnormal float and one just below the smallest normal float."""

SUBNORMAL_MESSAGE = (
    "must be a normal float, not subnormal "
    r"\(below the smallest normal float, so it has lost precision\)"
)
"""The message of a subnormal input, the same as in the rules."""

OUTSIDE_NORMAL_RANGE = "is outside the normal floating-point range"
"""The start of the message of a computed value that is not a normal positive float."""


def _box() -> SurfaceMesh:
    mesh = boxes_union_mesh([(BOX_MIN, BOX_MAX)])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _on_triangle(mesh: SurfaceMesh, triangle: int, point: tuple[float, float, float]) -> bool:
    """Whether ``point`` lies on the triangle: in its plane, with barycentric weights >= 0."""
    a, b, c = mesh.triangles_m[triangle]
    p = np.array(point)
    normal = np.cross(b - a, c - a)
    if abs(float(np.dot(p - a, normal))) > 1e-12 * float(np.linalg.norm(normal)):
        return False
    area = float(np.dot(normal, normal))
    weights = [
        float(np.dot(np.cross(c - b, p - b), normal)) / area,
        float(np.dot(np.cross(a - c, p - c), normal)) / area,
        float(np.dot(np.cross(b - a, p - a), normal)) / area,
    ]
    return min(weights) >= -1e-12


# ---------------------------------------------------------------------------
# Heights along up
# ---------------------------------------------------------------------------


def test_box_heights_at_the_parting_plane() -> None:
    result = casting_heights(_box(), UP_Z, parting_plane_offset_m=0.1)

    heights = result.value
    assert result.unit == "m"
    assert not result.warnings
    assert heights.casting_height_m == pytest.approx(0.3)
    assert heights.bottom_level_m == pytest.approx(0.0)
    assert heights.top_level_m == pytest.approx(0.3)
    # P = top - L = 0.3 - 0.1.
    assert heights.casting_height_above_gate_m == pytest.approx(0.2)
    assert heights.unclamped_height_above_gate_m == pytest.approx(0.2)
    assert heights.reference_level_m == 0.1
    assert heights.reference_level_source == "parting_plane"


def test_up_pointing_down_measures_from_the_other_side() -> None:
    # Mold top at -z: the plane z = 0.1 has the offset dot(up, p) = -0.1, the top level is
    # dot(up, p) = 0 (the face z = 0), so P = 0 - (-0.1) = 0.1.
    result = casting_heights(_box(), (0.0, 0.0, -1.0), parting_plane_offset_m=-0.1)

    assert result.value.casting_height_m == pytest.approx(0.3)
    assert result.value.casting_height_above_gate_m == pytest.approx(0.1)
    assert not result.warnings


def test_heights_along_a_tilted_up_vector() -> None:
    # up = (0, 0.6, 0.8): levels 0.6 y + 0.8 z range from 0 to 0.6 * 0.1 + 0.8 * 0.3 = 0.3.
    result = casting_heights(_box(), (0.0, 0.6, 0.8), parting_plane_offset_m=0.12)

    assert result.value.bottom_level_m == pytest.approx(0.0)
    assert result.value.top_level_m == pytest.approx(0.3)
    assert result.value.casting_height_m == pytest.approx(0.3)
    assert result.value.casting_height_above_gate_m == pytest.approx(0.18)


def test_hexagonal_prism_heights_along_x() -> None:
    # Six corners at angles 0, 60, ..., 300 degrees on a circle of radius r: x spans
    # [-r, r], so C = 2 r; the parting plane x = 0 gives P = r.
    radius = 0.05
    prism = cylinder(radius, 0.2, sections=6).mesh

    result = casting_heights(prism, (1.0, 0.0, 0.0), parting_plane_offset_m=0.0)

    assert result.value.casting_height_m == pytest.approx(2.0 * radius)
    assert result.value.casting_height_above_gate_m == pytest.approx(radius)


def test_an_explicit_gate_level_overrides_the_parting_plane() -> None:
    result = casting_heights(_box(), UP_Z, parting_plane_offset_m=0.1, gate_level_m=0.25)

    assert result.value.reference_level_m == 0.25
    assert result.value.reference_level_source == "given"
    assert result.value.casting_height_above_gate_m == pytest.approx(0.05)


def test_a_gate_level_without_a_parting_plane() -> None:
    result = casting_heights(_box(), UP_Z, gate_level_m=0.0)

    assert result.value.reference_level_source == "given"
    # A gate at the bottom: P = C, the edge of the range, so no warning.
    assert result.value.casting_height_above_gate_m == pytest.approx(0.3)
    assert not result.warnings


def test_a_gate_level_at_the_top_gives_zero_without_a_warning() -> None:
    result = casting_heights(_box(), UP_Z, parting_plane_offset_m=0.3)

    assert result.value.casting_height_above_gate_m == pytest.approx(0.0)
    assert not result.warnings


@pytest.mark.parametrize(
    ("level_m", "unclamped_m", "clamped_m", "side"),
    [
        (0.5, -0.2, 0.0, "above the top"),
        (-0.1, 0.4, 0.3, "below the bottom"),
    ],
)
def test_a_gate_level_outside_the_casting_is_clamped_with_a_warning(
    level_m: float, unclamped_m: float, clamped_m: float, side: str
) -> None:
    result = casting_heights(_box(), UP_Z, parting_plane_offset_m=level_m)

    assert result.value.casting_height_above_gate_m == pytest.approx(clamped_m)
    assert result.value.unclamped_height_above_gate_m == pytest.approx(unclamped_m)
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == CASTING_HEIGHT_ABOVE_GATE_QUANTITY
    assert warning.value == pytest.approx(unclamped_m)
    assert warning.valid_range is not None
    assert warning.valid_range.min == 0.0
    assert warning.valid_range.max == pytest.approx(0.3)
    assert warning.valid_range.unit == "m"
    assert side in warning.message
    assert "clamped" in warning.message


def test_the_warning_message_shows_rounded_numbers() -> None:
    # 0.1 + 0.2 is 0.30000000000000004 in floating point, a rounding residue above the top:
    # any clamp warns (a tolerance would be an unsourced number), but the message shows the
    # numbers to six significant digits.
    level = 0.1 + 0.2
    assert level > BOX_MAX[2]

    result = casting_heights(_box(), UP_Z, gate_level_m=level)

    (warning,) = result.warnings
    assert repr(level) not in warning.message
    assert "300 mm lies above the top" in warning.message
    assert "[0, 300] mm" in warning.message


def test_the_warning_message_places_a_level_far_from_the_origin() -> None:
    # Six digits of the level would read 1234540 mm, and the casting is only 0.3 m high.
    mesh = boxes_union_mesh([((0.0, 0.0, 1234.0), (0.1, 0.2, 1234.3))])
    far = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    message = casting_heights(far, UP_Z, gate_level_m=1234.5378).warnings[0].message
    assert "the reference gate level 1234537.8 mm lies above the top" in message
    message = casting_heights(far, UP_Z, gate_level_m=-1234.5378).warnings[0].message
    assert "the reference gate level -1234537.8 mm lies below the bottom" in message


def test_the_warning_message_does_not_round_the_height_onto_the_casting_height() -> None:
    message = casting_heights(_box(), UP_Z, gate_level_m=-1e-8).warnings[0].message
    assert "above it, 300.00001 mm, is outside [0, 300] mm" in message
    assert message.endswith("clamped to 300 mm")


@pytest.mark.parametrize("level_m", [1.7e308, -1.7e308, -1e-16, -1e6])
def test_the_warning_message_of_an_extreme_level(level_m: float) -> None:
    message = casting_heights(_box(), UP_Z, gate_level_m=level_m).warnings[0].message
    assert "[0, 300] mm (the casting height)" in message


def test_the_quantity_matches_the_gating_rules() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")

    assert gating.CASTING_HEIGHT_ABOVE_GATE_QUANTITY == CASTING_HEIGHT_ABOVE_GATE_QUANTITY


@pytest.mark.parametrize(
    ("up", "match"),
    [
        ((0.0, 0.0, 0.0), "zero vector"),
        ((0.0, 0.0, 2.0), "unit vector"),
        ((1.0, 1.0, 0.0), "unit vector"),
        ((0.0, math.nan, 1.0), "not finite"),
        ((0.0, 0.0, math.inf), "not finite"),
        ((0.0, 1.0), "3 components"),
        ([[0.0, 0.0, 1.0]], "3 components"),
    ],
)
def test_an_invalid_up_vector_is_rejected(up: object, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        casting_heights(_box(), up, parting_plane_offset_m=0.1)  # type: ignore[arg-type]


def test_a_unit_vector_within_the_project_tolerance_is_accepted() -> None:
    result = casting_heights(_box(), (0.0, 0.0, 1.0 + 1e-12), parting_plane_offset_m=0.1)

    assert result.value.casting_height_m == pytest.approx(0.3)


NOT_NUMBER_COMPONENTS = "must hold int or float components"
"""The start of the message of an up vector or ingate points that are not numbers."""


@pytest.mark.parametrize(
    "up",
    [
        [False, False, True],
        np.array([False, False, True]),
        [0.0, 0.0, True],
        [0, 0, np.True_],
        [0, 0, np.array(True)],
        ["0", "0", "1"],
        np.array(["0", "0", "1"]),
        [b"0", b"0", b"1"],
        # The bytes of a buffer are ints, but they are not components.
        pytest.param(b"\x00\x00\x01", id="bytes"),
        pytest.param(bytearray(b"\x00\x00\x01"), id="bytearray"),
        pytest.param(memoryview(b"\x00\x00\x01"), id="memoryview"),
        pytest.param(memoryview(np.array([0.0, 0.0, 1.0])), id="memoryview-float64"),
        [Fraction(0), Fraction(0), Fraction(1)],
        [Decimal(0), Decimal(0), Decimal(1)],
        [None, 0.0, 1.0],
        [0j, 0j, 1 + 0j],
    ],
)
def test_an_up_vector_that_is_not_numbers_is_rejected(up: object) -> None:
    # A bool or a string is not converted to a number, as for the scalar levels.
    with pytest.raises(TypeError, match=f"up {NOT_NUMBER_COMPONENTS}"):
        casting_heights(_box(), up, parting_plane_offset_m=0.1)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "up",
    [
        [0, 0, 1],
        (np.float64(0.0), np.float64(0.0), np.float64(1.0)),
        np.array([0.0, 0.0, 1.0], dtype=np.float32),
        np.array([0, 0, 1], dtype=np.int32),
        np.array([0, 0, 1], dtype=np.uint8),
    ],
)
def test_an_up_vector_of_ints_or_floats_is_accepted(up: object) -> None:
    result = casting_heights(_box(), up, parting_plane_offset_m=0.1)  # type: ignore[arg-type]

    assert result.value.casting_height_m == pytest.approx(0.3)


def test_no_reference_level_is_an_error() -> None:
    with pytest.raises(ValueError, match="no reference gate level"):
        casting_heights(_box(), UP_Z)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("name", ["parting_plane_offset_m", "gate_level_m"])
def test_a_non_finite_level_is_rejected(name: str, bad: float) -> None:
    levels = {"parting_plane_offset_m": 0.1, name: bad}
    with pytest.raises(ValueError, match="not a finite number"):
        casting_heights(_box(), UP_Z, **levels)


@pytest.mark.parametrize("bad", [True, "0.1"])
def test_a_level_that_is_not_a_number_is_rejected(bad: object) -> None:
    with pytest.raises(TypeError, match="must be a number"):
        casting_heights(_box(), UP_Z, gate_level_m=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad", [np.float32(0.1), np.int64(0), np.bool_(True), Fraction(1, 10), Decimal("0.1")]
)
@pytest.mark.parametrize("name", ["parting_plane_offset_m", "gate_level_m"])
def test_a_level_that_is_not_an_int_or_a_float_is_rejected(name: str, bad: object) -> None:
    # The same policy as the calibration statistics. The rules' check_finite is wider: it
    # accepts any numbers.Real except a bool, so also the float32, int64 and Fraction here.
    levels = {"parting_plane_offset_m": 0.1, name: bad}
    with pytest.raises(TypeError, match=f"{name} must be a number"):
        casting_heights(_box(), UP_Z, **levels)  # type: ignore[arg-type]


def test_a_float64_level_is_accepted() -> None:
    # np.float64 is a subclass of float.
    result = casting_heights(_box(), UP_Z, gate_level_m=np.float64(0.1))

    assert result.value.casting_height_above_gate_m == pytest.approx(0.2)


def test_a_mesh_that_is_not_a_surface_mesh_is_rejected() -> None:
    with pytest.raises(TypeError, match="SurfaceMesh"):
        casting_heights(np.zeros((4, 3)), UP_Z, gate_level_m=0.0)  # type: ignore[arg-type]


def test_a_flat_mesh_has_no_height_along_up() -> None:
    flat = SurfaceMesh.from_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])

    with pytest.raises(ValueError, match="no extent"):
        casting_heights(flat, UP_Z, gate_level_m=0.0)


@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
@pytest.mark.parametrize("name", ["parting_plane_offset_m", "gate_level_m"])
def test_a_subnormal_level_is_rejected(name: str, value: float, sign: float) -> None:
    # A level may be zero or negative, but a nonzero one must be a normal float.
    levels = {"parting_plane_offset_m": 0.1, name: sign * value}
    with pytest.raises(ValueError, match=rf"{name} = .* {SUBNORMAL_MESSAGE}"):
        casting_heights(_box(), UP_Z, **levels)


def test_a_casting_height_that_is_subnormal_is_rejected() -> None:
    # One corner lies a subnormal distance above the other two: the casting has an extent
    # along up, but it is below the smallest normal float.
    thin = SurfaceMesh.from_arrays(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, sys.float_info.min / 2.0]], [[0, 1, 2]]
    )

    with pytest.raises(ValueError, match=rf"casting_height_m = .* {OUTSIDE_NORMAL_RANGE}"):
        casting_heights(thin, UP_Z, gate_level_m=0.0)


@pytest.mark.parametrize("gate_factor", [2.0, 3.0])
def test_a_height_above_the_gate_that_is_subnormal_is_rejected(gate_factor: float) -> None:
    # The top lies at 2.5 times the smallest normal float and the gate level at 2 or 3
    # times it: both are normal floats, but the top lies a subnormal distance above or
    # below the gate level. The gating rules reject a nonzero subnormal P, so this
    # function must not return one, and not a subnormal unclamped value either.
    smallest = sys.float_info.min
    mesh = SurfaceMesh.from_arrays(
        [[0.0, 0.0, -1.0], [1.0, 0.0, -1.0], [0.0, 1.0, 2.5 * smallest]], [[0, 1, 2]]
    )

    with pytest.raises(
        ValueError, match=rf"unclamped_height_above_gate_m = .* {SUBNORMAL_MESSAGE}"
    ):
        casting_heights(mesh, UP_Z, gate_level_m=gate_factor * smallest)


def test_a_gate_level_at_the_top_gives_a_zero_height_above_it() -> None:
    # Zero is a valid P: only a nonzero subnormal one is rejected.
    result = casting_heights(_box(), UP_Z, gate_level_m=BOX_MAX[2])

    assert result.value.casting_height_above_gate_m == 0.0
    assert result.value.unclamped_height_above_gate_m == 0.0
    assert result.warnings == ()


# ---------------------------------------------------------------------------
# Ingate snapping
# ---------------------------------------------------------------------------


def test_snapping_above_a_face_near_an_edge_and_near_a_vertex() -> None:
    # A cube of edge 0.1 m centered at the origin: faces at +-0.05 m.
    mesh = cube(0.1).mesh
    points = [
        (0.01, 0.02, 0.08),  # above the face z = 0.05
        (0.06, 0.0, 0.07),  # beyond the edge x = z = 0.05
        (0.07, 0.08, 0.06),  # beyond the corner (0.05, 0.05, 0.05)
        (0.0, 0.0, 0.03),  # inside, nearest to the face z = 0.05
    ]

    result = snap_ingates(mesh, points)

    assert result.unit == "m"
    assert not result.warnings
    face, edge, vertex, inside = result.value
    assert face.snapped_point_m == pytest.approx((0.01, 0.02, 0.05))
    assert face.snap_distance_m == pytest.approx(0.03)
    assert edge.snapped_point_m == pytest.approx((0.05, 0.0, 0.05))
    assert edge.snap_distance_m == pytest.approx(math.sqrt(0.01**2 + 0.02**2))
    assert vertex.snapped_point_m == pytest.approx((0.05, 0.05, 0.05))
    assert vertex.snap_distance_m == pytest.approx(math.sqrt(0.02**2 + 0.03**2 + 0.01**2))
    assert inside.snapped_point_m == pytest.approx((0.0, 0.0, 0.05))
    assert inside.snap_distance_m == pytest.approx(0.02)
    for index, (snapped, given) in enumerate(zip(result.value, points, strict=True)):
        assert snapped.index == index
        assert snapped.given_point_m == given
        assert _on_triangle(mesh, snapped.triangle_index, snapped.snapped_point_m)
    # The face point lies on a triangle of the face z = 0.05.
    assert np.allclose(mesh.triangles_m[face.triangle_index][:, 2], 0.05)


def test_a_point_on_the_surface_does_not_move() -> None:
    result = snap_ingates(_box(), [(0.1, 0.05, 0.3)])

    (snapped,) = result.value
    assert snapped.snapped_point_m == pytest.approx((0.1, 0.05, 0.3))
    assert snapped.snap_distance_m == pytest.approx(0.0, abs=1e-15)


def test_outside_points_snap_to_the_clamped_point_of_the_box() -> None:
    # For a point outside an axis-aligned box, the nearest point of its surface is the
    # point clamped to the box, an independent oracle.
    rng = np.random.default_rng(452)
    points = rng.uniform(-0.2, 0.5, size=(40, 3))
    low, high = np.array(BOX_MIN), np.array(BOX_MAX)
    outside = points[np.any((points < low) | (points > high), axis=1)]
    assert len(outside) > 20

    result = snap_ingates(_box(), outside)

    expected = np.clip(outside, low, high)
    for snapped, point, oracle in zip(result.value, outside, expected, strict=True):
        assert snapped.snapped_point_m == pytest.approx(tuple(oracle), abs=1e-12)
        assert snapped.snap_distance_m == pytest.approx(
            float(np.linalg.norm(point - oracle)), abs=1e-12
        )


def test_snapping_to_the_side_of_a_hexagonal_prism() -> None:
    # Prism over a regular hexagon of circumradius r: the side between the corners at 0 and
    # 60 degrees lies at the apothem r cos(30 deg) from the axis, along the direction at
    # 30 degrees. A point on that direction at 2 r, at mid height, snaps to the side's
    # middle at the distance 2 r - r cos(30 deg).
    radius = 0.05
    prism = cylinder(radius, 0.2, sections=6).mesh
    direction = np.array([math.cos(math.pi / 6), math.sin(math.pi / 6), 0.0])
    apothem = radius * math.cos(math.pi / 6)

    (snapped,) = snap_ingates(prism, [tuple(2.0 * radius * direction)]).value

    assert snapped.snapped_point_m == pytest.approx(tuple(apothem * direction), abs=1e-12)
    assert snapped.snap_distance_m == pytest.approx(2.0 * radius - apothem)


def _segment_closest(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Nearest point to ``p`` on the segment ``ab``."""
    t = float(np.dot(p - a, b - a)) / float(np.dot(b - a, b - a))
    return np.asarray(a + min(max(t, 0.0), 1.0) * (b - a))


def _triangle_closest(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Nearest point to ``p`` on the triangle ``abc``, by a method other than Ericson's.

    The projection of ``p`` on the plane of the triangle when it lies inside the triangle
    (all barycentric weights >= 0), otherwise the nearest of the nearest points of the
    three sides.
    """
    normal = np.cross(b - a, c - a)
    area = float(np.dot(normal, normal))
    projected = p - float(np.dot(p - a, normal)) / area * normal
    weights = (
        float(np.dot(np.cross(c - b, projected - b), normal)),
        float(np.dot(np.cross(a - c, projected - c), normal)),
        float(np.dot(np.cross(b - a, projected - a), normal)),
    )
    if min(weights) >= 0.0:
        return np.asarray(projected)
    sides = [_segment_closest(p, a, b), _segment_closest(p, b, c), _segment_closest(p, c, a)]
    return min(sides, key=lambda q: float(np.dot(q - p, q - p)))


def test_snap_distances_match_a_brute_force_oracle_on_a_hexagonal_prism() -> None:
    # Random points inside, outside and around the prism, rotated off the axes; every
    # triangle tested with the oracle above. The prism's slanted sides exercise the face,
    # edge and vertex regions of non-axis-aligned triangles.
    rng = np.random.default_rng(4520)
    prism = cylinder(0.05, 0.2, sections=6).mesh
    angle = 0.3
    rotation = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, math.cos(angle), -math.sin(angle)],
            [0.0, math.sin(angle), math.cos(angle)],
        ]
    )
    rotated = SurfaceMesh.from_arrays(prism.vertices_m @ rotation.T, prism.faces)
    points = rng.uniform(-0.15, 0.15, size=(60, 3))

    result = snap_ingates(rotated, points)

    for snapped, point in zip(result.value, points, strict=True):
        distances = [
            float(np.linalg.norm(_triangle_closest(point, *triangle) - point))
            for triangle in rotated.triangles_m
        ]
        assert snapped.snap_distance_m == pytest.approx(min(distances), abs=1e-12)
        assert snapped.snap_distance_m == pytest.approx(
            float(np.linalg.norm(np.array(snapped.snapped_point_m) - point)), abs=1e-15
        )
        assert _on_triangle(rotated, snapped.triangle_index, snapped.snapped_point_m)


def test_snapping_works_over_several_triangle_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.analysis.gating_inputs as gating_inputs

    mesh = cube(0.1).mesh
    whole = snap_ingates(mesh, [(0.07, 0.08, 0.06), (-0.06, 0.01, -0.02)]).value
    monkeypatch.setattr(gating_inputs, "_TRIANGLE_CHUNK", 5)

    chunked = snap_ingates(mesh, [(0.07, 0.08, 0.06), (-0.06, 0.01, -0.02)]).value

    assert chunked == whole


def test_no_ingates_give_an_empty_result() -> None:
    assert snap_ingates(_box(), np.empty((0, 3))).value == ()


@pytest.mark.parametrize(
    ("points", "match"),
    [
        ([0.0, 0.0, 0.0], "shape"),
        ([[0.0, 0.0]], "shape"),
        ([[0.0, 0.0, 0.0], [math.nan, 0.0, 0.0]], "ingate point 1"),
        ([[math.inf, 0.0, 0.0]], "not finite"),
    ],
)
def test_invalid_ingate_points_are_rejected(points: object, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        snap_ingates(_box(), points)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "points",
    [
        [[True, False, False]],
        np.array([[True, False, False]]),
        [[0.0, 0.0, 0.0], [0.5, 0.0, True]],
        [[0.5, 0.0, np.True_]],
        [[0, 0, np.array(True)]],
        [[10**30, 0, Fraction(1)]],
        [[10**30, 0, True]],
        [[10**30, 0, np.array(True)]],
        [["0.0", "0.0", "1.0"]],
        np.array([["0.0", "0.0", "1.0"]]),
        [[Fraction(1), Fraction(0), Fraction(0)]],
        [[None, 0.0, 0.0]],
        [[1j, 0.0, 0.0]],
        # The bytes of a buffer are ints, but they are not coordinates.
        pytest.param(bytearray(b"\x00\x00\x00"), id="bytearray"),
        pytest.param([bytearray(b"\x00\x00\x00")], id="bytearray-point"),
        pytest.param([memoryview(b"\x00\x00\x00")], id="memoryview-point"),
        pytest.param([[0.0, 0.0, 0.0], bytearray(b"\x00\x00\x00")], id="float-and-bytearray"),
        pytest.param([[10**30, 0, 0], bytearray(b"\x00\x00\x00")], id="big-int-and-bytearray"),
    ],
)
def test_ingate_points_that_are_not_numbers_are_rejected(points: object) -> None:
    with pytest.raises(TypeError, match=f"ingate points {NOT_NUMBER_COMPONENTS}"):
        snap_ingates(_box(), points)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "points",
    [
        [[0, 0, 1]],
        np.array([[0.0, 0.0, 1.0]], dtype=np.float32),
        np.array([[0, 0, 1]], dtype=np.int64),
        [(np.float64(0.0), np.float64(0.0), np.float64(1.0))],
        [[0, 0, np.array(1.0)]],
    ],
)
def test_ingate_points_of_ints_or_floats_are_accepted(points: object) -> None:
    # The point (0, 0, 1) lies 0.7 m above the corner (0, 0, 0.3) of the box.
    (snapped,) = snap_ingates(_box(), points).value  # type: ignore[arg-type]

    assert snapped.snapped_point_m == pytest.approx((0.0, 0.0, 0.3))
    assert snapped.snap_distance_m == pytest.approx(0.7)


@pytest.mark.parametrize("points", [[[10**30, 0, 0]], [[10**30, 0.0, 0.0]]])
def test_ingate_points_with_an_int_beyond_int64_are_accepted(points: object) -> None:
    # NumPy holds such an int in an object array; it is a number like any other int, as
    # for the scalar inputs. At 1e30 m every point of the box is as near as any other
    # in float arithmetic, so only the distance and a point on the mesh are checked.
    (snapped,) = snap_ingates(_box(), points).value  # type: ignore[arg-type]

    assert snapped.snap_distance_m == pytest.approx(1e30)
    assert _on_triangle(_box(), snapped.triangle_index, snapped.snapped_point_m)


def test_an_ingate_point_with_an_int_too_large_for_a_float_is_rejected() -> None:
    # The same as for the scalar inputs: the int does not convert to a finite float.
    with pytest.raises(ValueError, match="not a finite number"):
        snap_ingates(_box(), [[10**400, 0, 0]])


def test_an_up_vector_with_an_int_beyond_int64_is_checked_as_a_number() -> None:
    # Converted, not rejected as a non-number: it is then not a unit vector.
    with pytest.raises(ValueError, match="unit vector"):
        casting_heights(_box(), [0, 0, 10**30], gate_level_m=0.0)


@pytest.mark.parametrize(
    "point", [(1e200, 0.0, 0.0), (0.0, 0.0, 1e155), (0.0, -1e200, 0.0), (-1e300, 1e300, 1e300)]
)
def test_an_ingate_point_whose_squared_distance_overflows_is_rejected(
    point: tuple[float, float, float],
) -> None:
    # The squared distance to every triangle overflows to inf, so no triangle is nearer
    # than another: the point is rejected, with no NumPy overflow warning on the way.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match="too far from the surface mesh"):
            snap_ingates(_box(), [(0.1, 0.05, 0.15), point])


def test_a_far_ingate_point_whose_squared_distance_is_finite_still_snaps() -> None:
    # 1e154 m above the corner (0, 0, 0.3): the squared distance, about 1e308, is finite.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        (snapped,) = snap_ingates(_box(), [(0.0, 0.0, 1e154)]).value

    assert snapped.snapped_point_m == pytest.approx((0.0, 0.0, 0.3))
    assert snapped.snap_distance_m == pytest.approx(1e154)
    assert 0 <= snapped.triangle_index < len(_box().faces)
    assert _on_triangle(_box(), snapped.triangle_index, snapped.snapped_point_m)


# ---------------------------------------------------------------------------
# Mass balance
# ---------------------------------------------------------------------------


def test_box_mass_balance_by_hand() -> None:
    # Casting 7000 * 0.006 = 42 kg; risers 7000 * 0.001 = 7 kg and 7000 * 0.0005 = 3.5 kg;
    # gating 7.5 kg; gross 60 kg; yield 42 / 60 = 0.7.
    result = mass_balance(
        _box(),
        density_solid_kg_per_m3=DENSITY,
        riser_volumes_m3=[0.001, 0.0005],
        gating_mass_kg=7.5,
    )

    balance = result.value
    assert result.unit == "kg"
    assert not result.warnings
    assert not result.source_keys
    assert balance.density_solid_kg_per_m3 == DENSITY
    assert balance.casting_volume_m3 == pytest.approx(BOX_VOLUME_M3)
    assert balance.casting_mass_kg == pytest.approx(42.0)
    assert balance.riser_volumes_m3 == (0.001, 0.0005)
    assert balance.riser_masses_kg == pytest.approx((7.0, 3.5))
    assert balance.gating_mass_kg == 7.5
    assert balance.gross_poured_mass_kg == pytest.approx(60.0)
    assert balance.yield_fraction == pytest.approx(0.7)


def test_without_risers_and_gating_the_yield_is_one() -> None:
    balance = mass_balance(
        _box(), density_solid_kg_per_m3=DENSITY, riser_volumes_m3=(), gating_mass_kg=0.0
    ).value

    assert balance.riser_masses_kg == ()
    assert balance.gross_poured_mass_kg == pytest.approx(42.0)
    assert balance.yield_fraction == 1.0


def test_hexagonal_prism_mass_balance_by_hand() -> None:
    # Hexagon of circumradius r: area 3 sqrt(3) / 2 r^2. With r = 0.05 m and h = 0.2 m the
    # volume is 0.0025 * 0.2 * 3 sqrt(3) / 2 = 0.00075 sqrt(3) m3.
    radius, height = 0.05, 0.2
    volume = 3.0 * math.sqrt(3.0) / 2.0 * radius**2 * height
    prism = cylinder(radius, height, sections=6).mesh

    balance = mass_balance(
        prism, density_solid_kg_per_m3=DENSITY, riser_volumes_m3=[0.0002], gating_mass_kg=2.0
    ).value

    casting = DENSITY * volume
    assert balance.casting_volume_m3 == pytest.approx(volume)
    assert balance.casting_mass_kg == pytest.approx(casting)
    assert balance.riser_masses_kg == pytest.approx((1.4,))
    assert balance.gross_poured_mass_kg == pytest.approx(casting + 1.4 + 2.0)
    assert balance.yield_fraction == pytest.approx(casting / (casting + 3.4))


def test_riser_volumes_may_be_a_numpy_array() -> None:
    balance = mass_balance(
        _box(),
        density_solid_kg_per_m3=DENSITY,
        riser_volumes_m3=np.array([0.001, 0.0005]),
        gating_mass_kg=7.5,
    ).value

    assert balance.riser_volumes_m3 == (0.001, 0.0005)
    assert all(type(volume) is float for volume in balance.riser_volumes_m3)
    assert balance.riser_masses_kg == pytest.approx((7.0, 3.5))
    assert balance.yield_fraction == pytest.approx(0.7)


def test_riser_volumes_must_be_one_dimensional() -> None:
    with pytest.raises(ValueError, match="one-dimensional"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=DENSITY,
            riser_volumes_m3=np.array([[0.001, 0.0005]]),
            gating_mass_kg=0.0,
        )


@pytest.mark.parametrize("gating_mass_kg", [0.0, 1.0])
def test_a_casting_mass_that_underflows_is_rejected(gating_mass_kg: float) -> None:
    # The smallest normal density times 0.006 m3 is a subnormal mass.
    with pytest.raises(ValueError, match=rf"casting_mass_kg = .* {OUTSIDE_NORMAL_RANGE}"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=sys.float_info.min,
            riser_volumes_m3=(),
            gating_mass_kg=gating_mass_kg,
        )


def test_a_riser_mass_that_underflows_is_rejected() -> None:
    # 1e-300 kg/m3 times 1e-10 m3 is a subnormal mass of 1e-310 kg; the casting mass,
    # 6e-303 kg, is still a normal float.
    with pytest.raises(ValueError, match=rf"riser_masses_kg\[1\] = .* {OUTSIDE_NORMAL_RANGE}"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=1e-300,
            riser_volumes_m3=[1.0, 1e-10],
            gating_mass_kg=0.0,
        )


def test_a_yield_that_underflows_is_rejected() -> None:
    # A casting mass of 6e-303 kg over a gross mass of 1e308 kg underflows to zero.
    with pytest.raises(ValueError, match=rf"yield_fraction = .* {OUTSIDE_NORMAL_RANGE}"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=1e-300,
            riser_volumes_m3=(),
            gating_mass_kg=1e308,
        )


def test_the_enclosed_volume_of_a_closed_box() -> None:
    assert enclosed_volume_m3(_box()) == pytest.approx(BOX_VOLUME_M3)


def test_an_open_mesh_has_no_enclosed_volume() -> None:
    box = _box()
    open_box = SurfaceMesh.from_arrays(box.vertices_m, box.faces[1:])

    with pytest.raises(ValueError, match="not watertight"):
        enclosed_volume_m3(open_box)
    with pytest.raises(ValueError, match="does not enclose the casting volume"):
        mass_balance(
            open_box, density_solid_kg_per_m3=DENSITY, riser_volumes_m3=(), gating_mass_kg=0.0
        )


def test_an_inverted_mesh_has_no_enclosed_volume() -> None:
    box = _box()
    inverted = SurfaceMesh.from_arrays(box.vertices_m, box.faces[:, ::-1])

    with pytest.raises(ValueError, match="normals point inwards"):
        enclosed_volume_m3(inverted)


def test_a_mesh_with_inconsistent_winding_has_no_enclosed_volume() -> None:
    box = _box()
    faces = np.array(box.faces)
    faces[0] = faces[0, ::-1]
    flipped = SurfaceMesh.from_arrays(box.vertices_m, faces)

    with pytest.raises(ValueError, match="opposite orientation"):
        enclosed_volume_m3(flipped)


@pytest.mark.parametrize("density", [0.0, -7000.0, math.nan, math.inf])
def test_an_invalid_density_is_rejected(density: float) -> None:
    with pytest.raises(ValueError, match="density_solid_kg_per_m3"):
        mass_balance(
            _box(), density_solid_kg_per_m3=density, riser_volumes_m3=(), gating_mass_kg=0.0
        )


@pytest.mark.parametrize("volume", [0.0, -0.001, math.nan, math.inf])
def test_an_invalid_riser_volume_is_rejected(volume: float) -> None:
    with pytest.raises(ValueError, match=r"riser_volumes_m3\[1\]"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=DENSITY,
            riser_volumes_m3=[0.001, volume],
            gating_mass_kg=0.0,
        )


@pytest.mark.parametrize("mass", [-1.0, math.nan, math.inf])
def test_an_invalid_gating_mass_is_rejected(mass: float) -> None:
    with pytest.raises(ValueError, match="gating_mass_kg"):
        mass_balance(
            _box(), density_solid_kg_per_m3=DENSITY, riser_volumes_m3=(), gating_mass_kg=mass
        )


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
def test_a_subnormal_density_is_rejected(value: float) -> None:
    with pytest.raises(ValueError, match=rf"density_solid_kg_per_m3 = .* {SUBNORMAL_MESSAGE}"):
        mass_balance(_box(), density_solid_kg_per_m3=value, riser_volumes_m3=(), gating_mass_kg=0.0)


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
def test_a_subnormal_riser_volume_is_rejected(value: float) -> None:
    with pytest.raises(ValueError, match=rf"riser_volumes_m3\[1\] = .* {SUBNORMAL_MESSAGE}"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=DENSITY,
            riser_volumes_m3=np.array([0.001, value]),
            gating_mass_kg=0.0,
        )


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
def test_a_subnormal_gating_mass_is_rejected(value: float) -> None:
    # Zero is a valid gating mass (see the yield test above); a subnormal one is not.
    with pytest.raises(ValueError, match=rf"gating_mass_kg = .* {SUBNORMAL_MESSAGE}"):
        mass_balance(
            _box(), density_solid_kg_per_m3=DENSITY, riser_volumes_m3=(), gating_mass_kg=value
        )


@pytest.mark.parametrize(
    "volumes",
    [b"\x01", bytearray(b"\x01"), memoryview(b"\x01"), memoryview(np.array([0.001]))],
    ids=["bytes", "bytearray", "memoryview", "memoryview-float64"],
)
def test_riser_volumes_in_a_byte_buffer_are_rejected(volumes: object) -> None:
    # The items of a byte buffer are its bytes, not volumes in cubic meters.
    with pytest.raises(TypeError, match="riser_volumes_m3"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=DENSITY,
            riser_volumes_m3=volumes,  # type: ignore[arg-type]
            gating_mass_kg=0.0,
        )


def test_inputs_of_the_wrong_type_are_rejected() -> None:
    with pytest.raises(TypeError, match="riser_volumes_m3"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=DENSITY,
            riser_volumes_m3="0.001",  # type: ignore[arg-type]
            gating_mass_kg=0.0,
        )
    with pytest.raises(TypeError, match="density_solid_kg_per_m3"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3="7000",  # type: ignore[arg-type]
            riser_volumes_m3=(),
            gating_mass_kg=0.0,
        )
    with pytest.raises(TypeError, match="SurfaceMesh"):
        enclosed_volume_m3(None)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [np.float32(7000.0), np.int64(7000), Fraction(7000), Decimal(7000)])
def test_a_density_that_is_not_an_int_or_a_float_is_rejected(bad: object) -> None:
    with pytest.raises(TypeError, match="density_solid_kg_per_m3 must be a number"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=bad,  # type: ignore[arg-type]
            riser_volumes_m3=(),
            gating_mass_kg=0.0,
        )


def test_float64_and_int_inputs_of_the_mass_balance_are_accepted() -> None:
    balance = mass_balance(
        _box(),
        density_solid_kg_per_m3=np.float64(DENSITY),
        riser_volumes_m3=[np.float64(0.001), 0.0005],
        gating_mass_kg=7,
    ).value

    assert balance.gross_poured_mass_kg == pytest.approx(42.0 + 7.0 + 3.5 + 7.0)


def test_a_gross_mass_beyond_the_float_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="gross poured mass is not a finite number"):
        mass_balance(
            _box(),
            density_solid_kg_per_m3=1e308,
            riser_volumes_m3=[1.0, 1.0],
            gating_mass_kg=0.0,
        )
