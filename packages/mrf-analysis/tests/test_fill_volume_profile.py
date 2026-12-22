"""Tests of the fill volume profile (ADR 0016).

The solids are fictitious. The volumes below a level are checked against closed forms, and the
effective head that follows from the profile against an ODE solution of the same quasi-steady
model with the cross-sections in closed form. That checks the mathematics, not the physics:
there are no measured pours to compare with.
"""

import math
from collections.abc import Callable

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

from mrfoundry.analysis.fill_profile import (
    DEFAULT_LAYER_COUNT,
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
    mesh = _pyramid(0.3, 0.1, 7, point_up=True)
    upright = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0, layer_count=10).value
    turned = fill_volume_profile(mesh, (0.0, 0.0, -1.0), gate_level_m=0.0, layer_count=10).value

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


@pytest.mark.parametrize(
    ("layers_thick", "bounds"),
    [
        # Upper bounds of the relative error at H / P = 1, 1.001, 1.01, 1.02 and 1.1.
        (0.4, (1.0, 0.23, 0.024, 0.011, 0.0014)),
        (1.4, (0.027, 0.028, 0.0095, 0.0055, 0.001)),
        (2.45, (0.0095, 0.0105, 0.0055, 0.0035, 0.0007)),
    ],
)
def test_a_thin_plate_at_the_top_has_the_documented_error(
    layers_thick: float, bounds: tuple[float, ...]
) -> None:
    # The second table of the module docstring: a stem with a plate of 100 times its area.
    rules = pytest.importorskip("mrfoundry.rules.fill_profile")
    height, stem, plate = 0.2, 1e-4, 1e-2
    thickness = layers_thick * height / DEFAULT_LAYER_COUNT
    underside = height - thickness
    mesh = boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.01, 0.01, height)), ((0.0, 0.0, underside), (0.1, 0.1, height))]
    )
    profile = _profile(SurfaceMesh.from_arrays(mesh.vertices, mesh.faces))
    for head_ratio, bound in zip((1.0, 1.001, 1.01, 1.02, 1.1), bounds, strict=True):
        head = head_ratio * height
        # The cross-section is constant in each of two layers: exact in closed form.
        slow = plate * 2.0 * (math.sqrt(head - underside) - math.sqrt(max(head - height, 0.0)))
        time = stem * 2.0 * (math.sqrt(head) - math.sqrt(head - underside)) + slow
        exact = ((stem * underside + plate * thickness) / time) ** 2
        value = rules.effective_head_from_fill_profile(
            head,
            levels_above_gate_m=profile.levels_above_gate_m,
            cumulative_volumes_m3=profile.cumulative_volumes_m3,
        ).value.effective_head_m
        assert value == pytest.approx(exact, rel=bound), head_ratio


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
