"""Tests of the fill volume profile (ADR 0016).

The solids are fictitious. The volumes below a level are checked against closed forms, and the
effective head that follows from the profile against an ODE solution of the same quasi-steady
model with the cross-sections in closed form. That checks the mathematics, not the physics:
there are no measured pours to compare with.
"""

import functools
import itertools
import math
from collections.abc import Callable

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

from mrfoundry.analysis import fill_profile
from mrfoundry.analysis.fill_profile import (
    DEFAULT_LAYER_COUNT,
    FILL_HEAD_ERROR_QUANTITY,
    FILL_VOLUME_QUANTITY,
    MAX_LAYER_COUNT,
    FillVolumeProfile,
    fill_volume_profile,
)
from mrfoundry.analysis.gating_inputs import casting_heights
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh, sphere

UP_Z = (0.0, 0.0, 1.0)
Point = tuple[float, float, float]


def _merge(*meshes: SurfaceMesh) -> SurfaceMesh:
    """The meshes as separate shells of one surface; vertices are not merged across them."""
    vertices, faces, offset = [], [], 0
    for mesh in meshes:
        vertices.append(mesh.vertices_m)
        faces.append(mesh.faces + offset)
        offset += len(mesh.vertices_m)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces), merge_vertices=False)


def _box(lower: Point, upper: Point) -> SurfaceMesh:
    mesh = boxes_union_mesh([(lower, upper)])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _flipped(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1])


def _pyramid(height: float, radius: float, sections: int, *, point_up: bool) -> SurfaceMesh:
    """Pyramid over a regular polygon on z = 0, or the same upside down with its point at 0."""
    angles = 2.0 * np.pi * np.arange(sections) / sections
    ring = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), 0.0 * angles])
    vertices = np.vstack([[[0.0, 0.0, 0.0], [0.0, 0.0, height]], ring])
    k = np.arange(sections)
    following = (k + 1) % sections
    faces = np.vstack(
        [
            np.column_stack([0 * k, 2 + following, 2 + k]),
            np.column_stack([0 * k + 1, 2 + k, 2 + following]),
        ]
    )
    if not point_up:
        # Half a turn about the x axis keeps the orientation; then lift the point to z = 0.
        vertices = vertices * [1.0, -1.0, -1.0] + [0.0, 0.0, height]
    return SurfaceMesh.from_arrays(vertices, faces)


def _profile(
    mesh: SurfaceMesh, gate: float = 0.0, layers: int = DEFAULT_LAYER_COUNT
) -> FillVolumeProfile:
    result = fill_volume_profile(mesh, UP_Z, gate_level_m=gate, layer_count=layers)
    assert result.unit == "m3"
    assert not result.warnings
    assert not result.source_keys
    return result.value


# ---------------------------------------------------------------------------
# Volume below a level
# ---------------------------------------------------------------------------


def test_box_volumes_by_hand() -> None:
    profile = _profile(_box((0.0, 0.0, 0.0), (0.2, 0.1, 0.4)), layers=4)

    assert profile.reference_level_m == 0.0
    assert profile.levels_above_gate_m == pytest.approx((0.0, 0.1, 0.2, 0.3, 0.4))
    assert profile.cumulative_volumes_m3[0] == 0.0
    assert profile.cumulative_volumes_m3 == pytest.approx((0.0, 0.002, 0.004, 0.006, 0.008))


def test_the_gate_level_inside_the_casting_is_a_level() -> None:
    box = _box((0.0, 0.0, 0.0), (0.2, 0.1, 0.4))
    profile = _profile(box, gate=0.15, layers=4)

    assert profile.reference_level_m == 0.15
    assert 0.0 in profile.levels_above_gate_m
    assert profile.levels_above_gate_m == pytest.approx((-0.15, -0.05, 0.0, 0.05, 0.15, 0.25))
    assert profile.cumulative_volumes_m3[2] == pytest.approx(0.003)
    # A gate at one of the even levels adds none.
    assert len(_profile(box, gate=0.4, layers=4).levels_above_gate_m) == 5


@pytest.mark.parametrize("gate", [-0.3, 0.0, 0.4, 0.7])
def test_a_gate_level_outside_the_casting_only_shifts_the_levels(gate: float) -> None:
    profile = _profile(_box((0.0, 0.0, 0.0), (0.2, 0.1, 0.4)), gate=gate, layers=2)

    assert profile.levels_above_gate_m == pytest.approx((-gate, 0.2 - gate, 0.4 - gate))
    assert profile.cumulative_volumes_m3 == pytest.approx((0.0, 0.004, 0.008))


def test_the_levels_follow_the_conventions_of_the_casting_heights() -> None:
    mesh = _pyramid(0.3, 0.1, 5, point_up=True)
    up = (0.0, 0.6, 0.8)
    heights = casting_heights(mesh, up, parting_plane_offset_m=0.05).value
    profile = fill_volume_profile(mesh, up, parting_plane_offset_m=0.05).value

    assert profile.reference_level_m == heights.reference_level_m == 0.05
    assert profile.levels_above_gate_m[0] == heights.bottom_level_m - 0.05
    assert profile.levels_above_gate_m[-1] == heights.unclamped_height_above_gate_m
    overridden = fill_volume_profile(mesh, up, parting_plane_offset_m=0.05, gate_level_m=0.1)
    assert overridden.value.reference_level_m == 0.1


def test_up_pointing_down_turns_the_profile_over() -> None:
    # Enough layers that neither profile needs more: which layers do depends on the gate.
    mesh = _pyramid(0.3, 0.1, 7, point_up=True)
    upright = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, layer_count=100).value
    turned = fill_volume_profile(mesh, (0.0, 0.0, -1.0), gate_level_m=0.0, layer_count=100).value

    volume = mesh.volume_m3
    assert turned.levels_above_gate_m == pytest.approx(
        [-z for z in reversed(upright.levels_above_gate_m)]
    )
    assert turned.cumulative_volumes_m3 == pytest.approx(
        [volume - v for v in reversed(upright.cumulative_volumes_m3)], abs=1e-15
    )


def _tetrahedron_share_below(corner_levels: NDArray[np.float64], level: float) -> float:
    """Share of a tetrahedron below ``level``: a divided difference of its corner levels.

    The section of a simplex is a B-spline of its corner levels (Curry and Schoenberg), so
    the share above ``x`` is the sum of ``(z_i - x)^3 / prod (z_i - z_j)`` over the corners
    above ``x``. It has nothing in common with the integral over the triangles.
    """
    above = 0.0
    for i, z in enumerate(corner_levels):
        if z > level:
            above += (z - level) ** 3 / float(np.prod(z - np.delete(corner_levels, i)))
    return 1.0 - above


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("offset_m", [0.0, 50.0])
def test_a_tilted_tetrahedron_matches_the_simplex_formula(seed: int, offset_m: float) -> None:
    rng = np.random.default_rng(seed)
    corners = rng.uniform(-0.2, 0.2, size=(4, 3)) + offset_m
    if np.linalg.det(corners[1:] - corners[0]) < 0.0:
        corners = corners[[1, 0, 2, 3]]
    mesh = SurfaceMesh.from_arrays(corners, [[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    direction = rng.normal(size=3)
    up = direction / np.linalg.norm(direction)
    volume = float(np.linalg.det(corners[1:] - corners[0])) / 6.0

    profile = fill_volume_profile(mesh, up, gate_level_m=0.0, layer_count=37).value

    levels = corners @ up
    expected = [_tetrahedron_share_below(levels, z) * volume for z in profile.levels_above_gate_m]
    # Far from the origin the coordinates themselves carry fewer digits.
    tolerance = 1e-12 if offset_m == 0.0 else 1e-9
    assert np.allclose(profile.cumulative_volumes_m3, expected, rtol=0.0, atol=tolerance * volume)


@pytest.mark.parametrize("point_up", [True, False])
def test_pyramid_volumes(point_up: bool) -> None:
    mesh = _pyramid(0.3, 0.1, 12, point_up=point_up)
    profile = _profile(mesh, layers=20)

    share = np.array(profile.levels_above_gate_m) / 0.3
    expected = 1.0 - (1.0 - share) ** 3 if point_up else share**3
    assert np.array(profile.cumulative_volumes_m3) == pytest.approx(expected * mesh.volume_m3)


def test_sphere_volumes_approach_the_spherical_cap() -> None:
    radius = 0.1
    profile = _profile(sphere(radius, 5).mesh, layers=10)
    depth = np.array(profile.levels_above_gate_m) + radius
    caps = np.pi * depth**2 * (3.0 * radius - depth) / 3.0
    # The facets lie inside the sphere: the volume is 0.12 % smaller.
    assert np.allclose(profile.cumulative_volumes_m3, caps, rtol=0.0, atol=2e-3 * caps[-1])


# ---------------------------------------------------------------------------
# Voids, separate bodies, overlaps and bad surfaces
# ---------------------------------------------------------------------------


def test_a_void_is_not_filled() -> None:
    void = _flipped(_box((0.1, 0.1, 0.1), (0.2, 0.2, 0.3)))
    hollow = _merge(_box((0.0, 0.0, 0.0), (0.3, 0.3, 0.4)), void)
    profile = _profile(hollow, layers=4)
    assert profile.cumulative_volumes_m3 == pytest.approx((0.0, 0.009, 0.017, 0.025, 0.034))


def test_separate_bodies_add_up_and_a_gap_holds_no_volume() -> None:
    bodies = _merge(
        _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        _box((0.5, 0.0, 0.0), (0.6, 0.1, 0.1)),
        _box((0.0, 0.0, 0.3), (0.1, 0.1, 0.4)),
    )
    profile = _profile(bodies, layers=40)
    volumes = np.array(profile.cumulative_volumes_m3)
    levels = np.array(profile.levels_above_gate_m)
    assert np.all(np.diff(volumes) >= 0.0)
    gap = (levels > 0.1 - 1e-9) & (levels < 0.3 + 1e-9)
    assert volumes[gap] == pytest.approx(0.002)
    assert volumes[-1] == pytest.approx(0.003)


def test_overlapping_bodies_count_more_than_once_and_warn() -> None:
    bodies = _merge(
        _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.2)), _box((0.05, 0.0, 0.0), (0.15, 0.1, 0.2))
    )
    result = fill_volume_profile(bodies, UP_Z, gate_level_m=0.0, layer_count=2)

    assert result.value.cumulative_volumes_m3 == pytest.approx((0.0, 0.002, 0.004))
    (warning,) = result.warnings
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert warning.quantity == FILL_VOLUME_QUANTITY
    assert "2 of the 2 closed shells" in warning.message


def test_a_body_that_runs_through_itself_counts_twice_and_warns() -> None:
    # A square bar whose last arm passes through the first: 580 mm along the middle line, of
    # which a cube of 20 mm counts twice.
    path = np.array([(0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (0.1, 0.1), (0.1, -0.08)])
    sides = np.array([(0, 1), (-1, 1), (-1, -1), (1, -1), (1, 0)]) * 0.01
    corners = np.array(
        [
            (*(point + u * side), z)
            for point, side in zip(path, sides, strict=True)
            for u, z in ((-1, -0.01), (1, -0.01), (1, 0.01), (-1, 0.01))
        ]
    )
    faces = [(0, 2, 1), (0, 3, 2), (16, 17, 18), (16, 18, 19)]
    for k in range(16):
        after = k + 1 if k % 4 < 3 else k - 3
        faces += [(k, after, after + 4), (k, after + 4, k + 4)]
    mesh = SurfaceMesh.from_arrays(corners, np.array(faces))
    result = fill_volume_profile(mesh, UP_Z, gate_level_m=-0.01)
    assert result.value.cumulative_volumes_m3[-1] == pytest.approx(0.58 * 0.02**2)
    (warning,) = result.warnings
    assert warning.quantity == FILL_VOLUME_QUANTITY
    assert "the surface runs through itself" in warning.message


def test_a_body_inside_a_body_is_an_overlap_not_a_void() -> None:
    nested = _merge(_box((0.0, 0.0, 0.0), (0.3, 0.3, 0.4)), _box((0.1, 0.1, 0.1), (0.2, 0.2, 0.3)))
    result = fill_volume_profile(nested, UP_Z, gate_level_m=0.0)
    assert [warning.code for warning in result.warnings] == [WarningCode.LOW_CONFIDENCE]
    assert result.value.cumulative_volumes_m3[-1] == pytest.approx(0.036 + 0.002)


def test_a_void_that_reaches_out_of_its_body_is_an_error() -> None:
    void = _flipped(_box((0.1, 0.1, 0.1), (0.2, 0.2, 0.45)))
    broken = _merge(_box((0.0, 0.0, 0.0), (0.3, 0.3, 0.4)), void)
    with pytest.raises(ValueError, match="a void reaches out of its body"):
        fill_volume_profile(broken, UP_Z, gate_level_m=0.0)


def test_an_open_surface_is_an_error() -> None:
    box = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))
    with pytest.raises(ValueError, match="not watertight"):
        fill_volume_profile(
            SurfaceMesh.from_arrays(box.vertices_m, box.faces[1:]), UP_Z, gate_level_m=0.0
        )


def test_an_inconsistent_orientation_is_an_error() -> None:
    box = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))
    faces = box.faces.copy()
    faces[0] = faces[0, ::-1]
    with pytest.raises(ValueError, match="opposite orientation"):
        fill_volume_profile(SurfaceMesh.from_arrays(box.vertices_m, faces), UP_Z, gate_level_m=0.0)


def test_an_inverted_body_is_an_error() -> None:
    body = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))
    with pytest.raises(ValueError, match="normals point inwards"):
        fill_volume_profile(_flipped(body), UP_Z, gate_level_m=0.0)
    # Next to a larger body it would be subtracted without notice.
    pair = _merge(_box((0.5, 0.0, 0.0), (0.7, 0.1, 0.1)), _flipped(body))
    with pytest.raises(ValueError, match="1 of the 2 bodies"):
        fill_volume_profile(pair, UP_Z, gate_level_m=0.0)


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("count", [0, -1, MAX_LAYER_COUNT + 1])
def test_a_layer_count_out_of_range_is_an_error(count: int) -> None:
    with pytest.raises(ValueError, match=f"layer_count must be from 1 to {MAX_LAYER_COUNT}"):
        fill_volume_profile(
            _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), UP_Z, gate_level_m=0.0, layer_count=count
        )


@pytest.mark.parametrize("count", [True, np.True_, 10.0, "10", None])
def test_a_layer_count_that_is_not_an_integer_is_a_type_error(count: object) -> None:
    with pytest.raises(TypeError, match="layer_count must be an integer"):
        fill_volume_profile(
            _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
            UP_Z,
            gate_level_m=0.0,
            layer_count=count,  # type: ignore[arg-type]
        )


def test_the_inputs_of_the_casting_heights_are_checked() -> None:
    box = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))
    with pytest.raises(ValueError, match="no reference gate level"):
        fill_volume_profile(box, UP_Z)
    with pytest.raises(ValueError, match="unit vector"):
        fill_volume_profile(box, (0.0, 0.0, 2.0), gate_level_m=0.0)
    with pytest.raises(TypeError, match="mesh must be a SurfaceMesh"):
        fill_volume_profile(None, UP_Z, gate_level_m=0.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="gate_level_m must be a number"):
        fill_volume_profile(box, UP_Z, gate_level_m=True)


def test_a_gate_level_too_far_away_to_tell_the_levels_apart_is_an_error() -> None:
    with pytest.raises(ValueError, match="too thin for the float type"):
        fill_volume_profile(
            _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), UP_Z, gate_level_m=1e15, layer_count=10
        )


@pytest.mark.filterwarnings("ignore::RuntimeWarning:trimesh")
@pytest.mark.filterwarnings("ignore::RuntimeWarning:numpy")
@pytest.mark.parametrize("edge", [1e-103, 1e110])
def test_a_volume_outside_the_float_range_is_an_error(edge: float) -> None:
    corners = np.vstack([np.zeros(3), edge * np.eye(3)])
    mesh = SurfaceMesh.from_arrays(
        corners, [[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]], merge_vertices=False
    )
    with pytest.raises(ValueError, match="outside the normal floating-point range"):
        fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, layer_count=3)


# ---------------------------------------------------------------------------
# With the gating rule: an ODE solution of the same model
# ---------------------------------------------------------------------------


def test_the_most_layers_and_a_gate_level_fit_the_gating_rule() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")
    profile = _profile(_box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), gate=0.0333, layers=MAX_LAYER_COUNT)
    assert len(profile.levels_above_gate_m) == gating.MAX_COUNT


def _cap_level(share: float) -> float:
    if share >= 1.0:
        return 1.0
    return float(brentq(lambda z: z * z * (3.0 - 2.0 * z) - share, 0.0, 1.0, xtol=1e-14))


def _sphere_on_the_ground() -> SurfaceMesh:
    ball = sphere(0.1, 5).mesh
    return SurfaceMesh.from_arrays(ball.vertices_m + np.array([0.0, 0.0, 0.1]), ball.faces)


# Level over the height, for a share of the volume: in closed form, not from the mesh.
SHAPES: dict[str, tuple[Callable[[], SurfaceMesh], Callable[[float], float]]] = {
    "box": (lambda: _box((0.0, 0.0, 0.0), (0.2, 0.2, 0.2)), lambda share: share),
    "point_down": (
        lambda: _pyramid(0.2, 0.1, 64, point_up=False),
        lambda share: float(np.cbrt(share)),
    ),
    "point_up": (
        lambda: _pyramid(0.2, 0.1, 64, point_up=True),
        lambda share: 1.0 - float(np.cbrt(1.0 - share)),
    ),
    "sphere": (_sphere_on_the_ground, _cap_level),
}


def _ode_pour_time_s(
    level_at_share: Callable[[float], float],
    *,
    head_m: float,
    gate_m: float,
    height_m: float,
    volume_m3: float,
    choke_m2: float,
    loss_coefficient: float,
    gravity_m_per_s2: float,
    share: float,
) -> float:
    """Time to fill ``share`` of the volume: dV/dt = mu A sqrt(2 g h), integrated in time."""
    factor = loss_coefficient * choke_m2 * math.sqrt(2.0 * gravity_m_per_s2) / volume_m3

    def rate(_time: float, filled: NDArray[np.float64]) -> list[float]:
        level = height_m * level_at_share(min(max(float(filled[0]), 0.0), 1.0))
        return [factor * math.sqrt(max(head_m - max(level - gate_m, 0.0), 0.0))]

    def done(_time: float, filled: NDArray[np.float64]) -> float:
        return float(filled[0]) - share

    done.terminal = True  # type: ignore[attr-defined]
    solution = solve_ivp(
        rate, (0.0, 1e4), [0.0], events=done, rtol=1e-9, atol=1e-13, method="LSODA"
    )
    assert solution.status == 1
    return float(solution.t[-1])


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("gate_share", [0.0, 0.4])
@pytest.mark.parametrize("head_ratio", [1.05, 1.1, 2.0])
def test_a_choke_from_the_profile_fills_the_casting_in_the_requested_time(
    shape: str, gate_share: float, head_ratio: float
) -> None:
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    gating = pytest.importorskip("mrfoundry.rules.gating")
    build, level_at_share = SHAPES[shape]
    mesh = build()
    height, gate = 0.2, 0.2 * gate_share
    head = head_ratio * (height - gate)
    # Fictitious round numbers.
    pour_time, density, mu, gravity = 10.0, 7000.0, 0.8, 9.8

    profile = _profile(mesh, gate=gate)
    result = rules.effective_head_from_fill_profile(
        head,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    )
    volume = profile.cumulative_volumes_m3[-1]
    choke = gating.choke_area_m2(
        density * volume,
        liquid_density_kg_per_m3=density,
        pour_time_s=pour_time,
        effective_head_m=result.value.effective_head_m,
        loss_coefficient=mu,
        loss_coefficient_source_keys=("Fixture2000",),
        gravity_m_per_s2=gravity,
        gravity_source_keys=("Fixture2000",),
        mold_class=gating.MoldClass.SAND,
    ).value
    # The pole of the sphere: stop short of the last trace of volume.
    time = _ode_pour_time_s(
        level_at_share,
        head_m=head,
        gate_m=gate,
        height_m=height,
        volume_m3=volume,
        choke_m2=choke,
        loss_coefficient=mu,
        gravity_m_per_s2=gravity,
        share=1.0 - 1e-9,
    )
    assert not result.warnings
    assert result.value.filled_volume_fraction == 1.0
    # The facets of the sphere spread the volume a little differently than the sphere does.
    assert time == pytest.approx(pour_time, rel=1e-3 if shape == "sphere" else 2e-5)
    # The largest flow is that at the full head, at the start of the pour.
    peak = mu * choke * math.sqrt(2.0 * gravity * head)
    assert result.value.peak_to_mean_flow_ratio == pytest.approx(peak / (volume / pour_time))


def test_a_low_metal_level_matches_the_ode_for_the_part_that_fills() -> None:
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    build, level_at_share = SHAPES["point_down"]
    profile = _profile(build())
    head = 0.75 * 0.2
    result = rules.effective_head_from_fill_profile(
        head,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    )
    volume = profile.cumulative_volumes_m3[-1]
    share = result.value.filled_volume_fraction
    assert share == pytest.approx(0.75**3, rel=1e-4)
    assert result.value.level_reached_above_gate_m == head
    assert [warning.code for warning in result.warnings] == [WarningCode.OUT_OF_RANGE]

    # The flow stops as the metal approaches its own level; the last 1e-8 of the volume that
    # fills takes about 1e-4 of the time.
    choke, gravity = 1e-4, 9.8
    time = _ode_pour_time_s(
        level_at_share,
        head_m=head,
        gate_m=0.0,
        height_m=0.2,
        volume_m3=volume,
        choke_m2=choke,
        loss_coefficient=1.0,
        gravity_m_per_s2=gravity,
        share=0.75**3 * (1.0 - 1e-8),
    )
    mean_speed = share * volume / (choke * time)
    assert mean_speed**2 / (2.0 * gravity) == pytest.approx(
        result.value.effective_head_m, rel=1.5e-3
    )


def test_a_casting_below_the_gate_has_the_head_of_the_literature_formula() -> None:
    # G1 at P = 0: the full head.
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    gating = pytest.importorskip("mrfoundry.rules.gating")
    profile = _profile(_sphere_on_the_ground(), gate=0.2)
    result = rules.effective_head_from_fill_profile(
        0.3,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    )
    literature = gating.effective_head_m(0.3, casting_height_above_gate_m=0.0, casting_height_m=0.2)
    assert result.value.effective_head_m == pytest.approx(literature.value, rel=1e-12)
    assert result.value.peak_to_mean_flow_ratio == pytest.approx(1.0, rel=1e-12)


def test_the_default_number_of_layers_is_converged() -> None:
    # The table of the module docstring, as an upper bound for the worst shape and level.
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    for shape, (build, _level) in SHAPES.items():
        mesh = build()
        coarse, fine = (_profile(mesh, layers=n) for n in (DEFAULT_LAYER_COUNT, MAX_LAYER_COUNT))
        for head_ratio, tolerance in ((0.5, 1e-3), (1.0, 1e-3), (1.05, 3e-5), (2.0, 3e-5)):
            heads = [
                rules.effective_head_from_fill_profile(
                    head_ratio * 0.2,
                    levels_above_gate_m=profile.levels_above_gate_m,
                    cumulative_volumes_m3=profile.cumulative_volumes_m3,
                ).value.effective_head_m
                for profile in (coarse, fine)
            ]
            assert heads[0] == pytest.approx(heads[1], rel=tolerance), (shape, head_ratio)


# ---------------------------------------------------------------------------
# Flat and nearly flat parts (issue #1744)
# ---------------------------------------------------------------------------

HEAD_RATIOS = (1.0, 1.001, 1.01, 1.02, 1.1)
Slab = tuple[float, float, float]
"""Bottom, top and cross-section of a part with vertical walls."""


def _head_of(profile: FillVolumeProfile, head: float) -> float:
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    result = rules.effective_head_from_fill_profile(
        head,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    )
    return float(result.value.effective_head_m)


def _slabs_head(slabs: list[Slab], head: float) -> float:
    """Effective head of parts with vertical walls and a gate at 0, in closed form."""
    volume = time = 0.0
    for lower, upper, area in slabs:
        if lower < head:
            reached = min(upper, head)
            volume += area * (reached - lower)
            time += area * 2.0 * (math.sqrt(head - lower) - math.sqrt(head - reached))
    return (volume / time) ** 2


def _slabs_mesh(slabs: list[Slab]) -> SurfaceMesh:
    """The parts side by side, 0.01 m deep, as separate bodies."""
    boxes, x = [], 0.0
    for lower, upper, area in slabs:
        width = area / 0.01
        boxes.append(_box((x, 0.0, lower), (x + width, 0.01, upper)))
        x += width + 0.01
    return _merge(*boxes)


@pytest.mark.parametrize("layers_thick", [0.2, 0.4, 1.0, 1.4, 2.45])
@pytest.mark.parametrize("area_ratio", [4.0, 100.0])
def test_a_flat_plate_at_the_top_is_exact(layers_thick: float, area_ratio: float) -> None:
    # The second table of the module docstring: equal layers alone are up to 161 % too high.
    height, stem = 0.2, 1e-4
    underside = height - layers_thick * height / DEFAULT_LAYER_COUNT
    slabs = [(0.0, underside, stem), (underside, height, area_ratio * stem)]
    profile = _profile(_slabs_mesh(slabs))
    assert len(profile.levels_above_gate_m) <= DEFAULT_LAYER_COUNT + 2
    assert min(abs(z - underside) for z in profile.levels_above_gate_m) < 1e-15
    for ratio in HEAD_RATIOS:
        head = ratio * height
        assert _head_of(profile, head) == pytest.approx(_slabs_head(slabs, head), rel=1e-9), ratio


def test_a_flat_plate_at_a_metal_level_inside_the_casting_is_exact() -> None:
    # The metal stops at the top of the plate, inside it and just above it.
    height, stem = 0.2, 1e-4
    lower, upper = 0.15013, 0.15023
    slabs = [(0.0, height, stem), (lower, upper, 1e-2)]
    profile = _profile(_slabs_mesh(slabs))
    for head in (upper, (lower + upper) / 2.0, upper + 1e-5, height):
        assert _head_of(profile, head) == pytest.approx(_slabs_head(slabs, head), rel=1e-9), head


@pytest.mark.parametrize("offset_m", [0.0, 1.0])
def test_horizontal_faces_are_found_for_a_tilted_up(offset_m: float) -> None:
    height = 0.2
    slabs = [(0.0, height - 1e-4, 1e-4), (height - 1e-4, height, 1e-2)]
    mesh = _slabs_mesh(slabs)
    rng = np.random.default_rng(5)
    for _ in range(5):
        rotation = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        rotation *= np.sign(np.linalg.det(rotation))
        up = rotation[:, 2]
        turned = SurfaceMesh.from_arrays(
            mesh.vertices_m @ rotation.T + offset_m, mesh.faces, merge_vertices=False
        )
        gate = float(offset_m * up.sum())
        profile = fill_volume_profile(turned, up, gate_level_m=gate).value
        # One level for the underside, not one for every corner that rounding moved.
        assert len(profile.levels_above_gate_m) <= DEFAULT_LAYER_COUNT + 3
        for ratio in HEAD_RATIOS:
            head = ratio * height
            # Rounding moves the levels by 1e-15 m, and the error goes with its root.
            assert _head_of(profile, head) == pytest.approx(_slabs_head(slabs, head), rel=1e-5)


Ramp = tuple[float, float, float, float]
"""Bottom and top of a part, and its cross-section at both; it changes evenly between them."""


def _ramps_head(ramps: list[Ramp], head: float) -> float:
    """Effective head of parts below ``head`` with a gate at 0."""
    volume = time = 0.0
    for lower, upper, area, area_above in ramps:
        height = upper - lower
        volume += height * (area + area_above) / 2.0
        # With the root of the head r as the variable the integrand is a parabola in r, which
        # Simpson's rule integrates exactly.
        start, end = math.sqrt(head - lower), math.sqrt(max(head - upper, 0.0))
        step = height / (start + end)
        middle = area + (area_above - area) * step * (start + (start + end) / 2.0) / (2.0 * height)
        time += 2.0 * step * (area + 4.0 * middle + area_above) / 6.0
    return (volume / time) ** 2


NEARLY_FLAT_BOUNDS = (9e-3, 1.1e-3, 2e-4, 9e-5, 1.1e-5)
"""Upper bounds of the error at HEAD_RATIOS: the third column of the table of the docstring."""


def _nearly_flat_plate(
    thickness: float, rise: float, area_ratio: float, *, whole: bool
) -> tuple[SurfaceMesh, list[Ramp]]:
    """A stem that ends in a plate at 0.2 m; its underside, or all of it, rises evenly."""
    height, stem = 0.2, 1e-4
    area = area_ratio * stem
    low = height - thickness - rise
    box = _box((0.0, 0.0, 0.0), (area / 0.01, 0.01, 1.0))
    x, y, z = box.vertices_m.T
    slope = rise * x / x.max()
    if whole:
        levels = np.where(z > 0.5, height - rise, low) + slope
        ramp = min(thickness, rise)
        full = area * min(1.0, thickness / rise)
        ramps = [
            (low, low + ramp, 0.0, full),
            (low + ramp, height - ramp, full, full),
            (height - ramp, height, full, 0.0),
        ]
    else:
        levels = np.where(z > 0.5, height, height - thickness - slope)
        ramps = [(low, low + rise, 0.0, area), (low + rise, height, area, area)]
    plate = SurfaceMesh.from_arrays(
        np.column_stack([x, y, levels]), box.faces, merge_vertices=False
    )
    mesh = _merge(_box((-0.02, 0.0, 0.0), (-0.01, 0.01, low)), plate)
    return mesh, [(0.0, low, stem, stem), *(r for r in ramps if r[1] > r[0])]


@pytest.mark.parametrize("rise", [2e-10, 1e-6, 3.56e-6, 1e-4, 5e-4, 2e-3])
@pytest.mark.parametrize("thickness", [1e-4, 1.6e-3, 2e-3])
@pytest.mark.parametrize("area_ratio", [4.0, 100.0])
@pytest.mark.parametrize("whole", [False, True])
def test_a_nearly_flat_plate_has_the_documented_error(
    rise: float, thickness: float, area_ratio: float, whole: bool
) -> None:
    mesh, ramps = _nearly_flat_plate(thickness, rise, area_ratio, whole=whole)
    for layers in (50, DEFAULT_LAYER_COUNT):
        profile = _profile(mesh, layers=layers)
        for ratio, bound in zip(HEAD_RATIOS, NEARLY_FLAT_BOUNDS, strict=True):
            exact = _ramps_head(ramps, ratio * 0.2)
            assert _head_of(profile, ratio * 0.2) == pytest.approx(exact, rel=bound), ratio


def test_the_documented_error_of_a_nearly_flat_plate_is_reached() -> None:
    # Close to the worst case of the scan behind the docstring: the table is not too low.
    mesh, ramps = _nearly_flat_plate(1.6e-3, 3.56e-6, 4.0, whole=True)
    error = _head_of(_profile(mesh), 0.2) / _ramps_head(ramps, 0.2) - 1.0
    assert 8e-3 < abs(error) < 9e-3


def test_an_upper_and_a_lower_face_that_cancel_add_no_level() -> None:
    # The cross-section goes on unchanged from one body to the other.
    slabs = [(0.0, 0.1003, 1e-3), (0.1003, 0.2, 1e-3)]
    profile = _profile(_slabs_mesh(slabs), layers=100)
    assert len(profile.levels_above_gate_m) == 101


def test_many_small_horizontal_faces_keep_the_number_of_levels_bounded() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")
    # 2000 steps, far more than there can be levels, and one plate that matters.
    height, steps = 0.2, 2000
    tops = height * np.arange(1, steps + 1) / steps
    slabs = [(0.0, float(top), 1e-6) for top in tops]
    slabs.append((height - 1.3e-4, height - 0.3e-4, 2e-2))
    profile = _profile(_slabs_mesh(slabs))
    assert len(profile.levels_above_gate_m) == gating.MAX_COUNT
    for ratio in HEAD_RATIOS:
        head = ratio * height
        assert _head_of(profile, head) == pytest.approx(_slabs_head(slabs, head), rel=0.01), ratio


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("gate", [0.0, 0.0731])
def test_smooth_shapes_keep_their_equal_layers(shape: str, gate: float) -> None:
    profile = _profile(SHAPES[shape][0](), gate=gate)
    levels = np.linspace(0.0, 0.2, DEFAULT_LAYER_COUNT + 1) - gate
    if gate > 0.0:
        levels = np.sort(np.append(levels, 0.0))
    assert profile.levels_above_gate_m == pytest.approx(levels, rel=1e-12, abs=1e-15)


@pytest.mark.parametrize("gate", [0.0, 0.0333])
def test_a_plate_that_no_level_is_left_for_gives_a_warning(gate: float) -> None:
    height, underside = 0.2, 0.2 - 1e-4
    slabs = [(0.0, underside, 1e-4), (underside, height, 1e-2)]
    result = fill_volume_profile(
        _slabs_mesh(slabs), UP_Z, gate_level_m=gate, layer_count=MAX_LAYER_COUNT
    )
    if gate == 0.0:
        # One level is left, and it goes to the plate.
        assert not result.warnings
        return
    (warning,) = result.warnings
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert warning.quantity == FILL_HEAD_ERROR_QUANTITY
    assert warning.value is not None
    assert "fewer equal layers than 998" in warning.message
    # Every part, moved down to the gate level: what lies below it fills at the full head.
    head = height - gate
    volume = 1e-4 * underside + 1e-2 * 1e-4
    time = 1e-4 * gate / math.sqrt(head)
    time += 2e-4 * (math.sqrt(head) - math.sqrt(1e-4)) + 2e-2 * math.sqrt(1e-4)
    error = _head_of(result.value, head) / (volume / time) ** 2 - 1.0
    # The warning holds an upper bound, and not an idle one.
    assert 0.2 < error < warning.value < 10.0 * error
    # Fewer equal layers leave the level that is needed.
    assert not fill_volume_profile(
        _slabs_mesh(slabs), UP_Z, gate_level_m=gate, layer_count=MAX_LAYER_COUNT - 1
    ).warnings


def _nearly_flat_plates(count: int) -> tuple[SurfaceMesh, list[Slab]]:
    """A stem with ``count`` plates that rounding does not make horizontal.

    Their rise is too small to matter for the pour time, so the parts are given as slabs.
    """
    thickness, height = 5e-5, 0.2
    box = _box((0.0, 0.0, 0.0), (1.0, 0.01, 1.0))
    x, y, z = box.vertices_m.T
    bodies = [_box((-0.02, 0.0, 0.0), (-0.01, 0.01, height))]
    slabs = [(0.0, height, 1e-4)]
    for index, lower in enumerate(np.linspace(0.11, 0.19, count)):
        levels = lower + thickness * z + 1e-9 * x
        bodies.append(
            SurfaceMesh.from_arrays(
                np.column_stack([x + 2.0 * index, y, levels]), box.faces, merge_vertices=False
            )
        )
        slabs.append((float(lower), float(lower) + thickness, 1e-2))
    return _merge(*bodies), slabs


def test_too_many_nearly_flat_plates_give_a_warning_with_a_bound() -> None:
    mesh, slabs = _nearly_flat_plates(60)
    result = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0)
    (warning,) = result.warnings
    assert warning.quantity == FILL_HEAD_ERROR_QUANTITY
    assert warning.value is not None
    for _lower, upper, _area in slabs:
        error = _head_of(result.value, upper + 2e-9) / _slabs_head(slabs, upper + 2e-9) - 1.0
        assert error <= warning.value


@pytest.mark.parametrize("layers", [1, 2])
def test_the_warning_advises_fewer_layers_only_when_there_can_be_fewer(layers: int) -> None:
    mesh, _ = _nearly_flat_plates(120)
    (warning,) = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, layer_count=layers).warnings
    assert warning.quantity == FILL_HEAD_ERROR_QUANTITY
    assert "the worst of those checked" in warning.message
    assert ("fewer equal layers" in warning.message) == (layers > 1)


def test_a_casting_below_the_gate_needs_no_more_levels() -> None:
    # It fills at the full head, whatever its shape.
    slabs = [(0.0, 0.1999, 1e-4), (0.1999, 0.2, 1e-2)]
    profile = _profile(_slabs_mesh(slabs), gate=0.2, layers=1)
    assert len(profile.levels_above_gate_m) == 2
    assert _head_of(profile, 0.1) == pytest.approx(0.1, rel=1e-12)


def test_a_metal_level_close_to_the_bottom_has_the_documented_error() -> None:
    # The point-down cone fills as z^3; at H / P = 0.05 only 20 of the 400 layers count.
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    profile = _profile(SHAPES["point_down"][0]())
    head = 0.05 * 0.2
    value = rules.effective_head_from_fill_profile(
        head,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    ).value.effective_head_m
    # int 3 z^2 dz / sqrt(H - z) from 0 to H is 16 H^2.5 / 5, and the volume is H^3.
    exact = head * (5.0 / 16.0) ** 2
    assert value == pytest.approx(exact, rel=0.017)
    assert value != pytest.approx(exact, rel=0.01)


# ---------------------------------------------------------------------------
# A given metal level (issue #1894)
# ---------------------------------------------------------------------------


def _cross_sections(mesh: SurfaceMesh, levels: NDArray[np.float64]) -> NDArray[np.float64]:
    """Cross-sections at levels that no corner lies at: the projected faces below each of them."""
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    a, b, c = np.sort(corners[:, :, 2], axis=1).T
    level = levels[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        lower = (level - a) ** 2 / ((b - a) * (c - a))
        upper = 1.0 - (c - level) ** 2 / ((c - b) * (c - a))
    share = np.where(level < b, lower, upper)
    share = np.where(level <= a, 0.0, np.where(level >= c, 1.0, share))
    areas: NDArray[np.float64] = -np.sum(normals[:, 2] / 2.0 * share, axis=1)
    return areas


def _exact_head(mesh: SurfaceMesh, head: float, gate: float = 0.0) -> float:
    """Effective head of the part of the mesh below the metal level, integrated exactly.

    Between two corners the cross-section is a parabola in the level. With the root of the head
    ``r`` as the variable the volume has an integrand of degree 5 and the time one of degree 4,
    which three Gauss points integrate exactly.
    """
    metal = gate + head
    corners = np.unique(mesh.vertices_m[:, 2])
    levels = np.unique(np.concatenate([corners[corners < metal], [min(metal, corners[-1])]]))
    if levels[0] < gate < levels[-1]:
        levels = np.union1d(levels, [gate])
    points, weights = np.polynomial.legendre.leggauss(3)
    at: list[float] = []  # the levels, and the weight of the cross-section there in each integral
    in_volume: list[float] = []
    in_time: list[float] = []
    for lower, upper in itertools.pairwise(levels):
        # Below the gate the metal enters at the full head.
        if upper <= gate:
            half = (upper - lower) / 2.0
            for point, weight in zip(points, weights, strict=True):
                at.append((lower + upper) / 2.0 + half * point)
                in_volume.append(weight * half)
                in_time.append(weight * half / math.sqrt(head))
            continue
        start, end = math.sqrt(metal - lower), math.sqrt(metal - upper)
        half = (upper - lower) / (start + end) / 2.0
        for point, weight in zip(points, weights, strict=True):
            step = half * (1.0 - point)
            root = start - step
            at.append(lower + step * (start + root))
            in_volume.append(weight * half * 2.0 * root)
            in_time.append(weight * half * 2.0)
    # In blocks: a fine pipe has 4000 levels and as many triangles.
    blocks = np.split(np.array(at), range(128, len(at), 128))
    areas = np.concatenate([_cross_sections(mesh, block) for block in blocks])
    return float((areas @ np.array(in_volume)) / (areas @ np.array(in_time))) ** 2


def _turned(mesh: SurfaceMesh, angle_deg: float) -> SurfaceMesh:
    """The mesh turned about the x axis and put on the ground."""
    angle = math.radians(angle_deg)
    rotation = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, math.cos(angle), -math.sin(angle)],
            [0.0, math.sin(angle), math.cos(angle)],
        ]
    )
    vertices = mesh.vertices_m @ rotation.T
    vertices[:, 2] -= vertices[:, 2].min()
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _cylinder(radius: float, height: float, sections: int = 48) -> SurfaceMesh:
    angles = 2.0 * np.pi * np.arange(sections) / sections
    x, y = radius * np.cos(angles), radius * np.sin(angles)
    ring = np.vstack([np.column_stack([x, y, 0.0 * x + z]) for z in (0.0, height)])
    vertices = np.vstack([ring, [[0.0, 0.0, 0.0], [0.0, 0.0, height]]])
    k = np.arange(sections)
    n = (k + 1) % sections
    faces = np.vstack(
        [
            np.column_stack([k, n, sections + n]),
            np.column_stack([k, sections + n, sections + k]),
            np.column_stack([0 * k + 2 * sections, n, k]),
            np.column_stack([0 * k + 2 * sections + 1, sections + k, sections + n]),
        ]
    )
    return SurfaceMesh.from_arrays(vertices, faces)


def _stem_with_plate(rise: float) -> SurfaceMesh:
    """A stem 0.2 m high with a plate 0.1 mm thick in its lower half, 100 times its area."""
    box = _box((0.0, 0.0, 0.0), (1.0, 0.01, 1.0))
    x, y, z = box.vertices_m.T
    plate = SurfaceMesh.from_arrays(
        np.column_stack([x, y, PLATE_BOTTOM_M + PLATE_THICKNESS_M * z + rise * x]),
        box.faces,
        merge_vertices=False,
    )
    return _merge(_box((-0.02, 0.0, 0.0), (-0.01, 0.01, 0.2)), plate)


PLATE_BOTTOM_M = 0.0501
PLATE_THICKNESS_M = 1e-4
PLATE_TOP_M = PLATE_BOTTOM_M + PLATE_THICKNESS_M
SOLIDS: dict[str, Callable[[], SurfaceMesh]] = {
    "box": lambda: _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.2)),
    "flat plate": lambda: _stem_with_plate(0.0),
    "nearly flat plate": lambda: _stem_with_plate(1e-5),
    "tilted plate": lambda: _turned(_box((0.0, 0.0, 0.0), (0.2, 0.3, 0.01)), 20.0),
    "standing cylinder": lambda: _cylinder(0.05, 0.2),
    "lying cylinder": lambda: _turned(_cylinder(0.05, 0.2), 90.0),
    "tilted cylinder": lambda: _turned(_cylinder(0.05, 0.2), 40.0),
    "sphere": lambda: _turned(sphere(0.05, 2).mesh, 10.0),
}


def test_the_exact_integration_of_the_tests_agrees_with_closed_forms() -> None:
    slabs = [(0.0, 0.2, 1e-4), (PLATE_BOTTOM_M, PLATE_TOP_M, 1e-2)]
    for head in (PLATE_BOTTOM_M + 5e-5, 0.052, 0.2, 0.3):
        assert _exact_head(SOLIDS["flat plate"](), head) == pytest.approx(
            _slabs_head(slabs, head), rel=1e-9
        )
    mesh, ramps = _nearly_flat_plate(1.6e-3, 1e-4, 4.0, whole=True)
    assert _exact_head(mesh, 0.2) == pytest.approx(_ramps_head(ramps, 0.2), rel=1e-9)
    # int 3 z^2 dz / sqrt(H - z) from 0 to H is 16 H^2.5 / 5: quadratic cross-sections.
    cone = SHAPES["point_down"][0]()
    assert _exact_head(cone, 0.1) == pytest.approx(0.1 * (5.0 / 16.0) ** 2, rel=1e-9)
    # The full head below the gate.
    assert _exact_head(cone, 0.1, gate=0.2) == pytest.approx(0.1, rel=1e-12)


@pytest.mark.parametrize("rise", [1e-9, 1e-6, 1e-5, 1e-4])
@pytest.mark.parametrize("above_m", [1e-6, 1e-5, 1e-4])
def test_a_nearly_flat_plate_just_below_a_metal_level_in_the_lower_half(
    rise: float, above_m: float
) -> None:
    mesh = _stem_with_plate(rise)
    head = PLATE_TOP_M + rise + above_m
    exact = _exact_head(mesh, head)
    result = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=head)
    assert not result.warnings
    assert head in result.value.levels_above_gate_m
    assert _head_of(result.value, head) == pytest.approx(exact, rel=0.01)


def test_without_the_metal_level_that_plate_has_a_large_error_and_no_warning() -> None:
    # The case of issue #1894: the reason to give the metal level.
    mesh = _stem_with_plate(1e-6)
    head = PLATE_TOP_M + 2e-6
    profile = _profile(mesh)
    assert _head_of(profile, head) > 3.0 * _exact_head(mesh, head)


@pytest.mark.parametrize("solid", SOLIDS)
@pytest.mark.parametrize("gate_share", [-0.3, 0.0, 0.37])
@pytest.mark.parametrize("layers", [1, 7, 40])
def test_the_bound_at_the_metal_level_is_an_upper_bound(
    solid: str, gate_share: float, layers: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No room for more levels and no limit, so the warning always shows the bound.
    monkeypatch.setattr("mrfoundry.analysis.fill_profile._MAX_LEVELS", layers + 3)
    monkeypatch.setattr("mrfoundry.analysis.fill_profile._HEAD_ERROR_LIMIT", 1e-15)
    # The check of the mesh does not depend on the metal level: once for the mesh is enough.
    checked_once = functools.cache(fill_profile._overlap_warnings)
    monkeypatch.setattr(fill_profile, "_overlap_warnings", checked_once)
    mesh = SOLIDS[solid]()
    height = float(mesh.vertices_m[:, 2].max())
    gate = gate_share * height
    borders = np.linspace(0.0, height, layers + 1)[[layers // 3, (2 * layers) // 3, layers]]
    metals = [border + step for border in borders for step in (0.0, 1e-16, 1e-12, 1e-9, 1e-5)]
    metals += [border - step for border in borders for step in (1e-16, 1e-12, 1e-9, 1e-5)]
    metals += [PLATE_TOP_M + 2e-5, 0.03 * height, 0.51 * height, 1.3 * height]
    checked = 0
    for metal in metals:
        if metal <= max(gate, 0.0) + 1e-6:
            continue
        result = fill_volume_profile(
            mesh, UP_Z, gate_level_m=gate, metal_level_m=metal, layer_count=layers
        )
        assert len(result.value.levels_above_gate_m) <= layers + 3
        bound = 0.0
        if result.warnings:
            (warning,) = result.warnings
            assert "at the given metal level" in warning.message
            assert warning.value is not None
            bound = warning.value
        error = _head_of(result.value, metal - gate) / _exact_head(mesh, metal - gate, gate) - 1.0
        # Rounding of a level counts with its root.
        assert abs(error) <= bound * (1.0 + 1e-9) + 1e-6, metal
        checked += 1
    assert checked >= 6


def test_the_bound_is_reached_by_a_jump_at_the_middle_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One layer below the metal level, and the cross-section doubles where the root of the head
    # is half of that at the bottom: the worst shape of the derivation.
    monkeypatch.setattr("mrfoundry.analysis.fill_profile._MAX_LEVELS", 3)
    head = 0.08
    mesh = _slabs_mesh([(0.0, 0.2, 1e-3), (0.75 * head, 0.2, 1e-3)])
    result = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=head, layer_count=1)
    assert result.value.levels_above_gate_m == (0.0, head, 0.2)
    (warning,) = result.warnings
    error = _head_of(result.value, head) / _exact_head(mesh, head) - 1.0
    assert warning.value == pytest.approx(error, rel=1e-9)


def test_a_bound_above_the_limit_gives_one_warning_that_names_the_metal_level() -> None:
    # The equal layers and the metal level take all the levels.
    gate, metal = 0.0333, PLATE_TOP_M + 2e-6
    mesh = _stem_with_plate(1e-6)
    result = fill_volume_profile(
        mesh, UP_Z, gate_level_m=gate, metal_level_m=metal, layer_count=MAX_LAYER_COUNT
    )
    (warning,) = result.warnings
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert warning.quantity == FILL_HEAD_ERROR_QUANTITY
    assert "at the given metal level, 0.050202 m along up and 0.016902 m above the gate" in (
        warning.message
    )
    assert "too high or too low by up to" in warning.message
    assert "the choke too small or too large, at the given" in warning.message
    assert "fewer equal layers than 998" in warning.message
    assert "worst of those checked" not in warning.message
    assert warning.valid_range is not None
    assert warning.valid_range.max is not None
    assert warning.value is not None
    assert warning.value > warning.valid_range.max
    error = _head_of(result.value, metal - gate) / _exact_head(mesh, metal - gate, gate) - 1.0
    assert abs(error) <= warning.value
    # The advice helps.
    assert not fill_volume_profile(
        mesh, UP_Z, gate_level_m=gate, metal_level_m=metal, layer_count=900
    ).warnings


def test_the_metal_level_takes_the_place_of_a_level_when_all_are_in_use() -> None:
    gate, metal = 0.0333, 0.0777
    result = fill_volume_profile(
        _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.2)),
        UP_Z,
        gate_level_m=gate,
        metal_level_m=metal,
        layer_count=MAX_LAYER_COUNT,
    )
    levels = result.value.levels_above_gate_m
    assert len(levels) == MAX_LAYER_COUNT + 2
    assert 0.0 in levels
    assert metal - gate in levels
    assert levels[0] == -gate
    assert levels[-1] == 0.2 - gate
    volumes = [0.01 * (level + gate) for level in levels]
    assert result.value.cumulative_volumes_m3 == pytest.approx(volumes, rel=1e-12, abs=1e-18)


def test_the_given_metal_level_alone_decides_about_the_warning() -> None:
    # The plates need more levels than there are for all the metal levels in the upper half.
    mesh, _ = _nearly_flat_plates(60)
    (series,) = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0).warnings
    assert "the worst of those checked" in series.message
    # Far above them, and just above one of them, where the levels go first.
    for metal in (0.6, 0.11 + 5e-5 + 2e-9):
        result = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=metal)
        assert not result.warnings
        assert _head_of(result.value, metal) == pytest.approx(_exact_head(mesh, metal), rel=0.01)
    # A metal level that fills nothing leaves the warning as it is.
    dry = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=-0.1)
    assert dry.warnings == (series,)


def test_a_low_metal_level_has_the_documented_error() -> None:
    # The cone with the point down, H / P around 0.05: 0.7 %, and 1.6 % without the metal level.
    mesh = SHAPES["point_down"][0]()
    without = _profile(mesh)
    errors, errors_without = [], []
    for head in np.linspace(0.048, 0.052, 25) * 0.2:
        profile = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=head).value
        exact = head * (5.0 / 16.0) ** 2
        errors.append(abs(_head_of(profile, head) / exact - 1.0))
        errors_without.append(abs(_head_of(without, head) / exact - 1.0))
    assert 0.006 < max(errors) < 0.007
    assert 0.0155 < max(errors_without) < 0.0165
    # Not closer at every one of them.
    assert any(new > old for new, old in zip(errors, errors_without, strict=True))


def test_a_lying_cylinder_that_fills_to_its_top_has_the_documented_error() -> None:
    # The cross-section is 2 L sqrt(z (P - z)), so at H = P the head is P (3 pi / 16)^2.
    mesh = _turned(_cylinder(0.05, 0.12, sections=4000), 90.0)
    exact = 0.1 * (3.0 * math.pi / 16.0) ** 2
    errors = {
        layers: _head_of(_profile(mesh, layers=layers), 0.1) / exact - 1.0
        for layers in (50, 100, 200, 400, 800)
    }
    expected = {50: -0.0060, 100: -0.0057, 200: -0.0053, 400: -0.0026, 800: -0.0013}
    assert errors == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize(("bore_ratio", "expected"), [(0.8, -0.0063), (0.9, -0.0059)])
def test_a_lying_pipe_that_fills_to_its_top_has_the_documented_error(
    bore_ratio: float, expected: float
) -> None:
    outer = _cylinder(0.05, 0.12, sections=500)
    bore = _cylinder(0.05 * bore_ratio, 0.12, sections=500)
    # The bore is a cavity from end to end: its end faces cancel those of the outer cylinder.
    pipe = SurfaceMesh.from_arrays(
        np.vstack([outer.vertices_m, bore.vertices_m]),
        np.vstack([outer.faces, bore.faces[:, ::-1] + len(outer.vertices_m)]),
        merge_vertices=False,
    )
    mesh = _turned(pipe, 90.0)
    error = _head_of(_profile(mesh), 0.1) / _exact_head(mesh, 0.1) - 1.0
    assert error == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize(("gate", "metal"), [(0.0, 0.0), (0.0, -0.1), (0.1, 0.1), (0.1, 0.05)])
def test_a_metal_level_that_fills_nothing_changes_nothing(gate: float, metal: float) -> None:
    mesh = _stem_with_plate(1e-6)
    assert fill_volume_profile(
        mesh, UP_Z, gate_level_m=gate, metal_level_m=metal
    ) == fill_volume_profile(mesh, UP_Z, gate_level_m=gate)


@pytest.mark.parametrize("metal", [0.2, 0.2 + 1e-16, 0.05, 0.05 - 7e-18, 0.21, 5.0])
def test_a_metal_level_at_a_level_or_above_the_top_adds_no_level(metal: float) -> None:
    mesh = SOLIDS["box"]()
    assert fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=metal) == (
        fill_volume_profile(mesh, UP_Z, gate_level_m=0.0)
    )


def test_the_metal_level_is_absolute_along_up_like_the_gate_level() -> None:
    mesh = _stem_with_plate(1e-6)
    lifted = SurfaceMesh.from_arrays(
        mesh.vertices_m + np.array([0.0, 0.0, 1.0]), mesh.faces, merge_vertices=False
    )
    metal = PLATE_TOP_M + 2e-6
    low = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, metal_level_m=metal).value
    high = fill_volume_profile(lifted, UP_Z, gate_level_m=1.0, metal_level_m=1.0 + metal).value
    assert _head_of(high, metal) == pytest.approx(_head_of(low, metal), rel=1e-5)


def test_an_invalid_metal_level_is_an_error() -> None:
    box = SOLIDS["box"]()
    with pytest.raises(ValueError, match="metal_level_m = nan is not a finite number"):
        fill_volume_profile(box, UP_Z, gate_level_m=0.0, metal_level_m=math.nan)
    with pytest.raises(TypeError, match="metal_level_m must be a number"):
        fill_volume_profile(box, UP_Z, gate_level_m=0.0, metal_level_m=True)
