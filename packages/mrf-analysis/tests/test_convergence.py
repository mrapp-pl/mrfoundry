"""Convergence test h vs h/2 (M0 acceptance criterion) on the T0 solids.

The sampled maximum of the exact distance field never exceeds the inscribed radius and lies at
most half a voxel diagonal below it. With the symmetry planes through the center of the inscribed
sphere on voxel centers (the controlled placement of ADR 0007) it is exact on every grid where all
three planes exist. On other placements the error depends on where the voxel centers fall, so it is
not monotone in h; ADR 0015 therefore states the criterion for the refined radius (issue #1068).
"""

import json
import math
import time
from fractions import Fraction

import numpy as np
import pytest

from mrfoundry.analysis import convergence
from mrfoundry.analysis.convergence import (
    ZERO_ERROR_RTOL,
    ConvergenceQuantity,
    convergence_study,
)
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import Alignment, PlanePlacement, ReferencePlane
from mrfoundry.mesh.alignment import Axis
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY

SIZE_M = 0.1
WALL_M = 0.02


def _centered(**planes: float) -> Alignment:
    axes: dict[str, Axis] = {"x": "x", "y": "y", "z": "z"}
    return Alignment.with_bounding_box(
        *(
            ReferencePlane(f"symmetry_{axis}", axes[axis], value, PlanePlacement.VOXEL_CENTERS)
            for axis, value in planes.items()
        )
    )


CASES: list[tuple[t0.T0Solid, Alignment]] = [
    (t0.cube(SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.cylinder(SIZE_M / 2, SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.sphere(SIZE_M / 2), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.plate(WALL_M, SIZE_M, SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.x_junction(WALL_M, SIZE_M, SIZE_M), _centered(x=0.0, y=0.0, z=SIZE_M / 2)),
    (t0.l_junction(WALL_M, SIZE_M, SIZE_M), _centered(z=SIZE_M / 2)),
    (t0.t_junction(WALL_M, SIZE_M, SIZE_M - WALL_M, SIZE_M), _centered(x=0.0, z=SIZE_M / 2)),
]
# The centers of the L and T junction's inscribed spheres lie on no symmetry plane on some axis.
FULLY_CENTERED = ("cube", "cylinder", "sphere", "plate", "x_junction")


def _mesh_inscribed_radius_m(solid: t0.T0Solid) -> float:
    """Radius of the largest sphere in the surface mesh, not in the ideal solid.

    The sphere and the cylinder are convex and centered at the origin, so it is the distance
    from the origin to the nearest facet plane. The other solids have exact meshes.
    """
    if solid.name not in ("cylinder", "sphere"):
        assert solid.inscribed_radius_m is not None
        return solid.inscribed_radius_m
    corners = solid.mesh.vertices_m[solid.mesh.faces]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    return float(np.abs(np.einsum("ij,ij->i", normals, corners[:, 0])).min())


@pytest.mark.parametrize("spacing_m", [0.008, 0.005], ids=lambda h: f"h={h * 1e3:g}mm")
@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0].name)
def test_h_and_h_over_2_on_t0(case: tuple[t0.T0Solid, Alignment], spacing_m: float) -> None:
    solid, alignment = case
    radius_m = _mesh_inscribed_radius_m(solid)
    study = convergence_study(
        solid.mesh,
        spacing_m,
        alignment=alignment,
        reference_max_distance_m=radius_m,
        reference_volume_m3=solid.volume_m3,
    )
    largest, volume = study.max_distance, study.volume
    assert largest.reference_kind == "given"
    assert largest.coarse_spacing_m > largest.fine_spacing_m
    fine_error = largest.fine_error
    assert fine_error is not None
    # One-sided on every grid: never above the radius, at most half a voxel diagonal below it.
    for analysis, zero_rtol in (
        (study.coarse, largest.coarse_zero_rtol),
        (study.fine, largest.fine_zero_rtol),
    ):
        half_diagonal_m = 0.5 * math.hypot(*analysis.grid.spacing_m)
        assert -half_diagonal_m <= analysis.max_distance_m - radius_m <= zero_rtol * radius_m
    if solid.name in FULLY_CENTERED:
        # Exact up to rounding on both grids, which counts as converged (issue #26).
        assert largest.coarse_error <= largest.coarse_zero_rtol
        assert fine_error <= largest.fine_zero_rtol
        assert largest.error_decreased is True
        assert largest.observed_order is None
    # The voxel volume: exact for boxes on voxel faces, otherwise strictly smaller.
    assert volume.error_decreased is True
    # The volume stays within one voxel layer over the surface at both spacings.
    for analysis in (study.coarse, study.fine):
        h = analysis.grid.max_spacing_m
        assert abs(analysis.grid.volume_m3 - solid.volume_m3) <= solid.area_m2 * h


def test_comparison_with_the_finer_grid() -> None:
    solid = t0.sphere(0.05)
    study = convergence_study(solid.mesh, 0.01)
    for quantity in study.quantities:
        assert quantity.reference_kind == "finer"
        assert quantity.reference == quantity.fine
        assert quantity.fine_error is None
        assert quantity.error_decreased is None
        assert quantity.observed_order is None
        assert quantity.coarse_error == pytest.approx(quantity.relative_change)
    assert study.volume.relative_change == pytest.approx(
        abs(study.coarse.grid.volume_m3 - study.fine.grid.volume_m3) / study.fine.grid.volume_m3
    )


def test_coarse_grid_warnings_and_timings_are_reported() -> None:
    # 0.02 m wall at h = 8 mm: 2.5 voxels at h (warning), 5 at h/2 (no warning).
    solid = t0.plate(WALL_M, SIZE_M, SIZE_M)
    start_s = time.perf_counter()
    study = convergence_study(solid.mesh, 0.008)
    elapsed_s = time.perf_counter() - start_s
    assert [w.quantity for w in study.coarse.warnings] == [VOXELS_ACROSS_WALL_QUANTITY]
    assert not study.fine.warnings
    assert study.warnings == study.coarse.warnings
    for analysis in (study.coarse, study.fine):
        # The thinnest-wall estimate is part of the grid generation.
        assert set(analysis.timings_s) == {"grid_generation", "distance_field"}
        assert 0.0 < analysis.timings_s["grid_generation"] <= elapsed_s
    record = study.to_provenance()
    json.dumps(record)
    assert record["coarse"]["grid"]["generation"]["requested_spacing_m"] == [0.008] * 3
    assert record["fine"]["grid"]["generation"]["requested_spacing_m"] == [0.004] * 3
    assert [q["name"] for q in record["quantities"]] == ["max_distance_m", "volume_m3"]


def test_warnings_of_both_grids_are_reported() -> None:
    # The same wall at h = 16 mm: 1.25 voxels at h and 2.5 at h/2.
    study = convergence_study(t0.plate(WALL_M, SIZE_M, SIZE_M).mesh, 0.016)
    assert study.coarse.warnings
    assert study.fine.warnings
    assert study.warnings == study.coarse.warnings + study.fine.warnings


def test_the_spacing_of_a_quantity_is_that_of_its_grid() -> None:
    # 30 mm does not divide the 100 mm of the cube, so the grid has other voxels than requested.
    study = convergence_study(t0.cube(SIZE_M).mesh, 0.03)
    for quantity in study.quantities:
        assert quantity.coarse_spacing_m == max(study.coarse.grid.spacing_m) != 0.03
        assert quantity.fine_spacing_m == max(study.fine.grid.spacing_m)


def test_each_axis_keeps_its_own_spacing() -> None:
    # A box of 40 x 60 x 80 mm on edges of 4, 5 and 8 mm: 10 x 12 x 10 voxels, then twice as many.
    box = t0.boxes_union_mesh([((0.0, 0.0, 0.0), (0.04, 0.06, 0.08))])
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces, merge_vertices=False)
    study = convergence_study(mesh, (0.004, 0.005, 0.008), reference_volume_m3=1.92e-4)
    assert study.requested_spacing_m == (0.004, 0.005, 0.008)
    assert study.coarse.grid.spacing_m == pytest.approx((0.004, 0.005, 0.008))
    assert study.fine.grid.spacing_m == pytest.approx((0.002, 0.0025, 0.004))
    assert study.coarse.grid.inside_count == 10 * 12 * 10
    assert study.fine.grid.inside_count == 20 * 24 * 20
    assert study.volume.coarse_spacing_m == pytest.approx(0.008)
    assert study.volume.fine_spacing_m == pytest.approx(0.004)
    assert study.volume.error_decreased is True


def test_each_grid_has_its_own_rounding_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    bounds = {0.008: 3e-7, 0.004: 2e-7}
    monkeypatch.setattr(
        DistanceField,
        "rounding_rtol",
        lambda field, _: bounds[round(field.grid.max_spacing_m, 6)],
    )
    largest = convergence_study(t0.cube(0.04).mesh, 0.008).max_distance
    assert (largest.coarse_zero_rtol, largest.fine_zero_rtol) == (3e-7, 2e-7)


def test_a_study_can_be_stopped_before_each_grid() -> None:
    calls: list[int] = []

    def stop_at_the_second() -> None:
        calls.append(len(calls))
        if len(calls) == 2:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        convergence_study(t0.cube(0.04).mesh, 0.01, check_cancelled=stop_at_the_second)
    assert calls == [0, 1]


def test_observed_order() -> None:
    quantity = ConvergenceQuantity(
        name="max_distance_m",
        unit="m",
        coarse=1.04,
        fine=1.01,
        reference=1.0,
        reference_kind="given",
        coarse_spacing_m=0.01,
        fine_spacing_m=0.005,
    )
    assert quantity.coarse_error == pytest.approx(0.04)
    assert quantity.fine_error == pytest.approx(0.01)
    assert quantity.observed_order == pytest.approx(2.0)
    assert quantity.error_decreased is True
    # An error that grows from 1 % to 4 % has the order -2.
    grows = ConvergenceQuantity("volume_m3", "m^3", 1.01, 1.04, 1.0, "given", 0.01, 0.005)
    assert grows.observed_order == pytest.approx(-2.0)
    exact = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.0, 1.0, "given", 0.01, 0.005)
    assert exact.error_decreased is True
    assert exact.observed_order is None
    worse = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.1, 1.0, "given", 0.01, 0.005)
    assert worse.error_decreased is False
    assert worse.observed_order is None
    assert math.isinf(ConvergenceQuantity("q", "m", 1.0, 0.0, 0.0, "finer", 1.0, 0.5).coarse_error)


@pytest.mark.parametrize("fine_spacing_m", [0.01, 0.0099, 0.02])
def test_the_order_needs_a_finer_grid(fine_spacing_m: float) -> None:
    quantity = ConvergenceQuantity(
        "volume_m3", "m^3", 1.04, 1.01, 1.0, "given", 0.01, fine_spacing_m
    )
    order = quantity.observed_order
    if fine_spacing_m < 0.01:
        # ln 4 / ln(1 / 0.99)
        assert order == pytest.approx(137.9, abs=0.1)
    else:
        assert order is None


def test_a_reference_of_zero_gives_no_order() -> None:
    zero = ConvergenceQuantity("q", "m", 0.0, 0.0, 0.0, "given", 0.01, 0.005)
    assert (zero.coarse_error, zero.fine_error, zero.relative_change) == (0.0, 0.0, 0.0)
    assert zero.error_decreased is True
    infinite = ConvergenceQuantity("q", "m", 0.2, 0.1, 0.0, "given", 0.01, 0.005)
    assert infinite.observed_order is None


@pytest.mark.parametrize("name", ["reference_max_distance_m", "reference_volume_m3"])
@pytest.mark.parametrize("flag", [True, np.True_])
def test_a_bool_reference_is_rejected(name: str, flag: object) -> None:
    # Issue #1610: True passed the check as a reference of 1.
    with pytest.raises(TypeError, match=f"{name} must be a real number"):
        convergence_study(t0.cube(0.05).mesh, 0.01, **{name: flag})  # type: ignore[arg-type]


@pytest.mark.parametrize("parallel", [2.5, True])
def test_a_thread_count_that_is_not_an_integer_is_rejected_before_any_grid(
    parallel: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #1610: the thread count was checked only after the coarse grid was generated.
    def no_grid(*args: object, **kwargs: object) -> None:
        raise AssertionError("a grid was generated")

    monkeypatch.setattr(convergence, "generate_voxel_grid", no_grid)
    with pytest.raises(TypeError, match="parallel must be an integer number of threads"):
        convergence_study(t0.cube(0.05).mesh, 0.01, parallel=parallel)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="parallel must be at least 1"):
        convergence_study(t0.cube(0.05).mesh, 0.01, parallel=0)


def test_rejects_invalid_input() -> None:
    mesh = t0.cube(0.05).mesh
    with pytest.raises(ValueError, match="spacing_m"):
        convergence_study(mesh, 0.0)
    with pytest.raises(ValueError, match="reference_volume_m3"):
        convergence_study(mesh, 0.01, reference_volume_m3=-1.0)
    with pytest.raises(ValueError, match="reference_volume_m3"):
        convergence_study(mesh, 0.01, reference_volume_m3=0.0)
    with pytest.raises(ValueError, match="reference_max_distance_m"):
        convergence_study(mesh, 0.01, reference_max_distance_m=math.nan)


# Real numbers beyond the float range (issue #1662).
HUGE_IDS = ["10**400", "-10**400", "Fraction(10**400)"]


def _no_grid(*args: object, **kwargs: object) -> None:
    raise AssertionError("a grid was generated")


@pytest.mark.parametrize(
    "spacing_m",
    [
        True,
        np.True_,
        (0.01, True, 0.01),
        (0.01, np.True_, 0.01),
        np.array([True, True, True]),
        "0.01",
        ("0.01", 0.01, 0.01),
        1j,
    ],
    ids=repr,
)
def test_a_spacing_that_is_not_a_real_number_is_rejected_before_any_grid(
    spacing_m: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #1662: True was read as a spacing of 1 m; NumPy also parsed a numeric string.
    monkeypatch.setattr(convergence, "generate_voxel_grid", _no_grid)
    with pytest.raises(TypeError, match="spacing_m must be a real number"):
        convergence_study(t0.cube(0.05).mesh, spacing_m)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "spacing_m",
    [10**400, -(10**400), Fraction(10**400), (0.01, 10**400, 0.01)],
    ids=[*HUGE_IDS, "one axis"],
)
def test_a_spacing_beyond_the_float_range_is_rejected(
    spacing_m: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #1662: an integer too large for a float raised OverflowError.
    monkeypatch.setattr(convergence, "generate_voxel_grid", _no_grid)
    with pytest.raises(ValueError, match="spacing_m must be positive and finite"):
        convergence_study(t0.cube(0.05).mesh, spacing_m)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["reference_max_distance_m", "reference_volume_m3"])
@pytest.mark.parametrize("huge", [10**400, -(10**400), Fraction(10**400)], ids=HUGE_IDS)
def test_a_reference_beyond_the_float_range_is_rejected(
    name: str, huge: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #1662: an integer too large for a float raised OverflowError.
    monkeypatch.setattr(convergence, "generate_voxel_grid", _no_grid)
    with pytest.raises(ValueError, match=f"{name} must be positive and finite"):
        convergence_study(t0.cube(0.05).mesh, 0.01, **{name: huge})  # type: ignore[arg-type]


@pytest.mark.parametrize("huge", [10**400, -(10**400), Fraction(10**400)], ids=HUGE_IDS)
def test_a_required_voxel_count_beyond_the_float_range_is_rejected(huge: object) -> None:
    # Issue #1664: the argument reaches analyze_distance_field, which raised OverflowError.
    with pytest.raises(ValueError, match="min_voxels_across_wall must be positive and finite"):
        convergence_study(t0.cube(0.05).mesh, 0.01, min_voxels_across_wall=huge)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value", [1, np.float64(0.025), np.float32(0.025), Fraction(1, 40)], ids=repr
)
def test_a_reference_of_another_real_type_is_used_and_recorded_as_its_float(
    value: float,
) -> None:
    # Issue #1662: an np.float32 or Fraction reference was stored as given, and the
    # provenance was not JSON.
    mesh = t0.cube(0.05).mesh
    study = convergence_study(mesh, 0.01, reference_max_distance_m=value, reference_volume_m3=value)
    as_float = float(value)
    expected = convergence_study(
        mesh, 0.01, reference_max_distance_m=as_float, reference_volume_m3=as_float
    )
    record = json.loads(json.dumps(study.to_provenance()))
    for quantity, recorded in zip(study.quantities, record["quantities"], strict=True):
        assert type(quantity.reference) is float
        assert recorded["reference"] == as_float
        assert recorded["reference_kind"] == "given"
    assert [q.to_provenance() for q in study.quantities] == [
        q.to_provenance() for q in expected.quantities
    ]


@pytest.mark.parametrize(
    "spacing_m",
    [np.float64(0.01), np.float32(0.01), Fraction(1, 100), (Fraction(1, 100), 0.01, 0.01)],
    ids=repr,
)
def test_a_spacing_of_another_real_type_acts_as_its_float(spacing_m: object) -> None:
    mesh = t0.cube(0.05).mesh
    study = convergence_study(mesh, spacing_m)  # type: ignore[arg-type]
    as_float = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    expected = convergence_study(mesh, tuple(float(h) for h in as_float))  # type: ignore[arg-type]
    assert study.requested_spacing_m == expected.requested_spacing_m
    assert all(type(h) is float for h in study.requested_spacing_m)
    assert [q.to_provenance() for q in study.quantities] == [
        q.to_provenance() for q in expected.quantities
    ]


# Even voxel counts across every wall: bounding-box alignment only, so the flat faces lie on
# voxel faces and the inscribed sphere center on a voxel corner. The nearest voxel centers lie
# half a voxel from the mid-planes, so the sampled maximum is half a voxel low on both grids.
EVEN_CASES: list[tuple[t0.T0Solid, float]] = [
    (t0.plate(WALL_M, SIZE_M, SIZE_M), 0.005),  # 4 -> 8 voxels across the wall
    (t0.plate(WALL_M, SIZE_M, SIZE_M), 0.0025),  # 8 -> 16
    (t0.cube(SIZE_M), 0.0125),  # 8 -> 16 voxels across the cube
    (t0.cube(SIZE_M), 0.01),  # 10 -> 20
]


@pytest.mark.parametrize("case", EVEN_CASES, ids=lambda c: f"{c[0].name}-h={c[1] * 1e3:g}mm")
def test_even_voxel_counts_converge_with_first_order(case: tuple[t0.T0Solid, float]) -> None:
    solid, spacing_m = case
    radius_m = solid.inscribed_radius_m
    assert radius_m is not None
    study = convergence_study(
        solid.mesh,
        spacing_m,
        reference_max_distance_m=radius_m,
        reference_volume_m3=solid.volume_m3,
    )
    for analysis in (study.coarse, study.fine):
        # Even counts: the faces lie on voxel faces and the grid is not shifted.
        assert all(n % 2 == 0 for n in analysis.grid.shape)
        half_voxel_m = 0.5 * analysis.grid.max_spacing_m
        assert analysis.max_distance_m == pytest.approx(radius_m - half_voxel_m, rel=1e-6)
    largest = study.max_distance
    # The bound of a zero error covers only the single-precision rounding, not half a voxel.
    assert ZERO_ERROR_RTOL < largest.coarse_zero_rtol < largest.coarse_error
    assert largest.error_decreased is True
    assert largest.observed_order == pytest.approx(1.0, abs=1e-5)
    assert study.volume.error_decreased is True
    assert study.volume.observed_order is None


def test_float32_rounding_is_not_a_failed_convergence() -> None:
    # The values of issue #26: the plate at h = 5 mm, both grids exact, both distance
    # maxima equal to the float32 value of 0.01 m.
    value = float(np.float32(0.01))
    assert value != 0.01
    noisy = ConvergenceQuantity("max_distance_m", "m", value, value, 0.01, "given", 0.005, 0.0025)
    # The float64 tolerance alone does not cover the float32 rounding.
    assert noisy.coarse_error > ZERO_ERROR_RTOL
    assert noisy.error_decreased is False
    rtol = 4 * float(np.finfo(np.float32).eps)
    exact = ConvergenceQuantity(
        "max_distance_m", "m", value, value, 0.01, "given", 0.005, 0.0025, rtol, rtol
    )
    assert exact.error_decreased is True
    assert exact.observed_order is None
    record = exact.to_provenance()
    assert record["coarse_zero_rtol"] == rtol
    assert record["fine_zero_rtol"] == rtol


def test_errors_above_the_rounding_bound_are_compared() -> None:
    rtol = 4 * float(np.finfo(np.float32).eps)
    # A real error (half a voxel at h) that does not decrease is still reported.
    worse = ConvergenceQuantity("max_distance_m", "m", 1.1, 1.2, 1.0, "given", 0.2, 0.1, rtol, rtol)
    assert worse.error_decreased is False
    # Exact at h, a real error at h/2: not converged.
    lost = ConvergenceQuantity("max_distance_m", "m", 1.0, 1.1, 1.0, "given", 0.2, 0.1, rtol, rtol)
    assert lost.error_decreased is False
    # Within the wider bound at h, but outside the bound at h/2: lost as well, although the
    # number is smaller.
    lost = ConvergenceQuantity(
        "max_distance_m", "m", 1.0 + 3e-7, 1.0 + 2e-7, 1.0, "given", 0.2, 0.1, 4e-7, 1e-7
    )
    assert lost.error_decreased is False
    # An error of exactly the bound counts as zero.
    bound = 2.0**-20
    at_bound = ConvergenceQuantity(
        "max_distance_m", "m", 1.0 + bound, 1.0 + bound, 1.0, "given", 0.2, 0.1, bound, bound
    )
    assert at_bound.coarse_error_is_zero
    assert at_bound.fine_error_is_zero is True
    # A real error at h, exact at h/2 within its own bound: decreased, order undefined.
    within = 1.0 + 0.5 * rtol
    gained = ConvergenceQuantity(
        "max_distance_m", "m", 1.1, within, 1.0, "given", 0.2, 0.1, rtol, rtol
    )
    assert gained.error_decreased is True
    assert gained.observed_order is None
