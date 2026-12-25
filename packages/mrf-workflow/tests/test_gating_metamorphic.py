"""The gating calculation of a casting that is scaled, turned or poured under other conditions.

No check here needs a reference value. With all lengths times s, the choke area
m / (rho * mu * tau * sqrt(2 g H)) and the velocities sqrt(2 g H) say how every result must change.
All numbers are fictitious.
"""

from dataclasses import replace
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.workflow import (
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)
from mrfoundry.workflow.gating import RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY

# Rounding only: the largest deviation measured in these tests was below 1e-14.
RTOL = 1e-12

SIZE_M = 2.0**-8
# An angle with a foot, without any symmetry. Its upright part is tapered (see casting), so that
# the level of the metal cuts oblique triangles too.
BOXES = [((0, 0, 0), (20, 8, 6)), ((0, 0, 0), (6, 8, 20)), ((0, 0, 0), (6, 14, 6))]
UP = np.array((0.0, 0.0, 1.0))
GRAVITY_M_PER_S2 = 9.8
AREAS = ("choke_area_m2", "ingate_area_m2", "filter_area_m2")
KEYS = ("Fictitious2000",)


def value(number: float) -> SourcedValue:
    return SourcedValue(number, KEYS)


def casting() -> SurfaceMesh:
    boxes: Any = [tuple(tuple(SIZE_M * v for v in corner) for corner in box) for box in BOXES]
    mesh = t0.boxes_union_mesh(boxes)
    corners = np.array(mesh.vertices)
    top = corners[:, 2] == corners[:, 2].max()
    corners[top, :2] *= 0.5
    return SurfaceMesh.from_arrays(corners, mesh.faces)


def scaled_casting(scale: float) -> SurfaceMesh:
    mesh = casting()
    return SurfaceMesh.from_arrays(mesh.vertices_m * scale, mesh.faces)


def inputs(*, scale: float = 1.0, pour_time_s: float | None = None) -> GatingInputs:
    """Inputs with every length times ``scale`` and every volume and mass times its cube.

    The pour time is the given one, or follows from the mass.
    """
    length_m = scale * SIZE_M
    return GatingInputs(
        gate_level_m=5.0 * length_m,
        metal_level_m=35.0 * length_m,
        density_liquid_kg_per_m3=value(7000.0),
        density_solid_kg_per_m3=value(7500.0),
        gating_mass_kg=0.5 * scale**3,
        loss_coefficient=LossCoefficientInput(
            value=0.5, source_keys=KEYS, effective_head_method="fill_profile"
        ),
        gravity_m_per_s2=value(GRAVITY_M_PER_S2),
        mold_class="sand",
        pour_time=(
            SqrtMassPourTime(coefficient_s_per_sqrt_kg=value(1.5), mass_basis="gross_poured")
            if pour_time_s is None
            else ManualPourTime(pour_time_s=pour_time_s)
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 3.0), system_type="unpressurized", source_keys=KEYS
        ),
        velocity_limit=VelocityLimitInput(velocity_limit_m_per_s=value(0.5), verified=True),
        ingates=[
            IngateInput((20.0 * length_m, 4.0 * length_m, 2.0 * length_m)),
            IngateInput((3.0 * length_m, 14.0 * length_m, 4.0 * length_m)),
        ],
        riser_volumes_m3=(1e-4 * scale**3,),
        filters=FilterInput(count=1, filter_to_choke_ratio=value(4.0)),
    )


def calculated(mesh: SurfaceMesh, given: GatingInputs, up: Any = UP) -> dict[str, Any]:
    result = calculate_gating(mesh, up, given)
    sizing = result.value.sizing
    assert sizing is not None
    assert sizing.velocities is not None
    assert sizing.filters is not None
    return {
        "effective_head_m": result.value.fill_head.effective_head_m,
        "literature_head_m": result.value.literature_effective_head_m,
        "peak_to_mean_flow_ratio": result.value.fill_head.peak_to_mean_flow_ratio,
        "gross_mass_kg": result.value.masses.gross_poured_mass_kg,
        "ingate_level_m": [ingate.level_above_gate_m for ingate in result.value.ingates],
        "pour_time_s": sizing.pour_time_s,
        "flow_m3_per_s": sizing.flow_m3_per_s,
        "choke_area_m2": sizing.choke_area_m2,
        "ingate_area_m2": sizing.areas.ingate_total_m2,
        "filter_area_m2": sizing.filters.required_m2,
        "velocity_m_per_s": [i.velocity_m_per_s for i in sizing.velocities.ingates],
        "warnings": sorted((w.code, w.quantity) for w in result.warnings),
    }


def assert_changed_by(got: dict[str, Any], base: dict[str, Any], **factors: float) -> None:
    """Every result is that of ``base`` times its factor, or the same where none is given."""
    assert set(factors) <= set(base)
    assert got["warnings"] == base["warnings"]
    for name in set(base) - {"warnings"}:
        expected = factors.get(name, 1.0) * np.asarray(base[name])
        np.testing.assert_allclose(got[name], expected, rtol=RTOL, err_msg=name)


def length_factors(scale: float) -> dict[str, float]:
    """What the lengths alone decide, whatever the pour time."""
    heads = ("effective_head_m", "literature_head_m", "ingate_level_m")
    return {
        **dict.fromkeys(heads, scale),
        "gross_mass_kg": scale**3,
        "velocity_m_per_s": scale**0.5,
    }


SCALES = [4.0, 0.25, 1.7, 0.03]


@pytest.mark.parametrize("scale", SCALES)
def test_a_larger_casting_poured_in_the_same_time(scale: float) -> None:
    base = calculated(casting(), inputs(pour_time_s=4.0))
    got = calculated(scaled_casting(scale), inputs(scale=scale, pour_time_s=4.0))
    areas = dict.fromkeys(AREAS, scale**2.5)
    assert_changed_by(got, base, **length_factors(scale), **areas, flow_m3_per_s=scale**3)


@pytest.mark.parametrize("scale", SCALES)
def test_a_similar_flow_keeps_the_shape_of_the_gating_system(scale: float) -> None:
    # The same Froude number: the time goes with the root of the length, so every area grows like
    # the areas of the casting.
    base = calculated(casting(), inputs(pour_time_s=4.0))
    got = calculated(scaled_casting(scale), inputs(scale=scale, pour_time_s=4.0 * scale**0.5))
    areas = dict.fromkeys(AREAS, scale**2)
    assert_changed_by(
        got,
        base,
        **length_factors(scale),
        **areas,
        pour_time_s=scale**0.5,
        flow_m3_per_s=scale**2.5,
    )


@pytest.mark.parametrize("scale", SCALES)
def test_a_larger_casting_with_the_pour_time_from_its_mass(scale: float) -> None:
    # The time goes with the root of the mass, so with scale**1.5.
    base = calculated(casting(), inputs())
    got = calculated(scaled_casting(scale), inputs(scale=scale))
    # The ingate area goes with the scale and the surface of the casting with its square, so a
    # small casting has no room for the ingates and gets one warning more.
    if base["ingate_area_m2"] > scale * casting().area_m2:
        got["warnings"].remove((WarningCode.OUT_OF_RANGE, RATIO_INGATE_AREA_ABOVE_SURFACE_QUANTITY))
    assert_changed_by(
        got,
        base,
        **length_factors(scale),
        **dict.fromkeys(AREAS, scale),
        pour_time_s=scale**1.5,
        flow_m3_per_s=scale**1.5,
    )


def test_four_times_the_gravity_halves_the_areas() -> None:
    given = inputs(pour_time_s=4.0)
    heavy = replace(given, gravity_m_per_s2=value(4.0 * GRAVITY_M_PER_S2))
    base, got = calculated(casting(), given), calculated(casting(), heavy)
    assert_changed_by(got, base, **dict.fromkeys(AREAS, 0.5), velocity_m_per_s=2.0)


def test_a_denser_metal_changes_only_the_mass() -> None:
    given = inputs(pour_time_s=4.0)
    dense = replace(
        given,
        density_liquid_kg_per_m3=value(14000.0),
        density_solid_kg_per_m3=value(15000.0),
        gating_mass_kg=1.0,
    )
    base, got = calculated(casting(), given), calculated(casting(), dense)
    assert_changed_by(got, base, gross_mass_kg=2.0)


def test_a_shift_with_the_levels_changes_nothing() -> None:
    mesh, given = casting(), inputs()
    shift_m = np.array((0.1, 0.7, -0.3))
    moved = replace(
        given,
        gate_level_m=given.gate_level_m + shift_m[2],
        metal_level_m=given.metal_level_m + shift_m[2],
        ingates=[IngateInput(tuple(np.add(i.point_m, shift_m))) for i in given.ingates],
    )
    got = calculated(SurfaceMesh.from_arrays(mesh.vertices_m + shift_m, mesh.faces), moved)
    assert_changed_by(got, calculated(mesh, given))


@pytest.mark.parametrize(
    ("axes", "signs"),
    [
        ((0, 1, 2), (-1, 1, 1)),
        ((0, 1, 2), (1, -1, 1)),
        ((0, 1, 2), (1, 1, -1)),
        ((0, 2, 1), (1, -1, 1)),
        ((2, 1, 0), (1, 1, -1)),
        ((1, 0, 2), (-1, 1, 1)),
    ],
    ids=["mirror x", "mirror y", "mirror z", "turn about x", "turn about y", "turn about z"],
)
def test_a_casting_turned_with_its_up_direction_changes_nothing(
    axes: tuple[int, int, int], signs: tuple[int, int, int]
) -> None:
    mesh, given = casting(), inputs()
    matrix = np.zeros((3, 3))
    matrix[range(3), axes] = signs
    faces = mesh.faces if np.linalg.det(matrix) > 0 else mesh.faces[:, ::-1]
    turned = SurfaceMesh.from_arrays(mesh.vertices_m @ matrix.T, faces)
    points = [IngateInput(tuple(matrix @ np.array(i.point_m))) for i in given.ingates]
    got = calculated(turned, replace(given, ingates=points), matrix @ UP)
    assert_changed_by(got, calculated(mesh, given))


def test_the_order_and_number_of_triangles_change_nothing() -> None:
    mesh, given = casting(), inputs()
    base = calculated(mesh, given)
    order = np.random.default_rng(7).permutation(len(mesh.faces))
    shuffled = np.roll(mesh.faces[order], 1, axis=1)
    assert_changed_by(calculated(SurfaceMesh.from_arrays(mesh.vertices_m, shuffled), given), base)
    vertices, faces = trimesh.remesh.subdivide(mesh.vertices_m, mesh.faces)  # type: ignore[no-untyped-call]
    assert_changed_by(calculated(SurfaceMesh.from_arrays(vertices, faces), given), base)
