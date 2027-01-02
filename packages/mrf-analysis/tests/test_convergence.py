"""Convergence test h vs h/2 (M0 acceptance criterion) on the T0 solids.

The largest value at a voxel center never exceeds the radius of the largest sphere inside the
surface mesh and lies up to half a voxel diagonal below it, depending on where the voxel centers
fall. The radius of the analysis is searched between them and is exact on every grid, so ADR 0015
states the criterion for it (issue #1068). The volume is summed from
the part of every voxel that is metal and is exact as well.
"""

import functools
import json
import math
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis import convergence, distance_analysis
from mrfoundry.analysis.convergence import (
    VOLUME_COUNTED_QUANTITY,
    ZERO_ERROR_RTOL,
    ConvergenceQuantity,
    convergence_study,
)
from mrfoundry.analysis.inscribed_radius import (
    INSCRIBED_RADIUS_TOLERANCE_VOXELS as RADIUS_TOLERANCE_VOXELS,
)
from mrfoundry.analysis.inscribed_radius import inscribed_radius
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import Alignment, PlanePlacement, ReferencePlane
from mrfoundry.mesh.alignment import Axis
from mrfoundry.mesh.generate import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.mesh.volume_attribution import VolumeMethod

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


@pytest.mark.parametrize("spacing_m", [0.008, 0.005], ids=lambda h: f"h={h * 1e3:g}mm")
@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0].name)
def test_h_and_h_over_2_on_t0(case: tuple[t0.T0Solid, Alignment], spacing_m: float) -> None:
    solid, alignment = case
    radius_m = solid.mesh_inscribed_radius_m
    assert radius_m is not None
    study = convergence_study(
        solid.mesh,
        spacing_m,
        alignment=alignment,
        reference_max_distance_m=radius_m,
        reference_volume_m3=solid.mesh.volume_m3,
    )
    largest, volume = study.max_distance, study.volume
    assert largest.reference_kind == "given"
    assert largest.coarse_spacing_m > largest.fine_spacing_m
    fine_error = largest.fine_error
    assert fine_error is not None
    for analysis in (study.coarse, study.fine):
        h = analysis.grid.max_spacing_m
        # Searched between the voxel centers, so the placement of the grid does not matter.
        assert -RADIUS_TOLERANCE_VOXELS * h <= analysis.max_distance_m - radius_m <= 1e-12
        # The largest value at a voxel center is at most half a voxel diagonal below it.
        half_diagonal_m = 0.5 * math.hypot(*analysis.grid.spacing_m)
        below_m = radius_m - analysis.sampled_max_distance_m
        assert -analysis.field.rounding_rtol(radius_m) * radius_m <= below_m <= half_diagonal_m
    # Within the tolerance of the search on both grids, which counts as converged (issue #26).
    assert largest.coarse_error_is_zero
    assert largest.fine_error_is_zero
    assert largest.error_decreased is True
    assert largest.observed_order is None
    # The volume is that of the surface mesh on both grids, up to rounding.
    assert volume.coarse_error <= 1e-12
    assert volume.fine_error is not None
    assert volume.fine_error <= 1e-12
    assert volume.error_decreased is True
    assert study.comparison_warnings == ()
    # Counted in whole voxels it is within one voxel layer over the surface.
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
        abs(study.volume.coarse - study.volume.fine) / study.volume.fine, abs=1e-15
    )


def test_coarse_grid_warnings_and_timings_are_reported() -> None:
    # 0.02 m wall at h = 8 mm: 2.5 voxels at h (warning), 5 at h/2 (no warning).
    solid = t0.plate(WALL_M, SIZE_M, SIZE_M)
    study = convergence_study(solid.mesh, 0.008)
    assert [w.quantity for w in study.coarse.warnings] == [VOXELS_ACROSS_WALL_QUANTITY]
    assert not study.fine.warnings
    assert study.warnings == study.coarse.warnings
    for analysis in (study.coarse, study.fine):
        # The thinnest-wall estimate is part of the grid generation.
        assert set(analysis.timings_s) == {
            "grid_generation",
            "distance_field",
            "inscribed_radius",
        }
    record = study.to_provenance()
    json.dumps(record)
    assert record["coarse"]["grid"]["generation"]["requested_spacing_m"] == [0.008] * 3
    assert record["fine"]["grid"]["generation"]["requested_spacing_m"] == [0.004] * 3
    assert [q["name"] for q in record["quantities"]] == ["max_distance_m", "volume_m3"]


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
    exact = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.0, 1.0, "given", 0.01, 0.005)
    assert exact.error_decreased is True
    assert exact.observed_order is None
    worse = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.1, 1.0, "given", 0.01, 0.005)
    assert worse.error_decreased is False
    assert worse.observed_order is None
    assert math.isinf(ConvergenceQuantity("q", "m", 1.0, 0.0, 0.0, "finer", 1.0, 0.5).coarse_error)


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


def test_both_grids_are_made_with_the_given_number_of_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #3147: the grids, with their checks of narrow gaps, were made with one thread.
    threads: list[object] = []

    def recording(*args: Any, **kwargs: Any) -> GeneratedVoxelGrid:
        threads.append(kwargs.get("parallel"))
        return generate_voxel_grid(*args, **kwargs)

    monkeypatch.setattr(convergence, "generate_voxel_grid", recording)
    convergence_study(t0.cube(0.05).mesh, 0.01, parallel=3)
    assert threads == [3, 3]


def test_rejects_invalid_input() -> None:
    mesh = t0.cube(0.05).mesh
    with pytest.raises(ValueError, match="spacing_m"):
        convergence_study(mesh, 0.0)
    with pytest.raises(ValueError, match="reference_volume_m3"):
        convergence_study(mesh, 0.01, reference_volume_m3=-1.0)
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
# half a voxel from the mid-planes, so the largest value at one is half a voxel low on both grids.
EVEN_CASES: list[tuple[t0.T0Solid, float]] = [
    (t0.plate(WALL_M, SIZE_M, SIZE_M), 0.005),  # 4 -> 8 voxels across the wall
    (t0.plate(WALL_M, SIZE_M, SIZE_M), 0.0025),  # 8 -> 16
    (t0.cube(SIZE_M), 0.0125),  # 8 -> 16 voxels across the cube
    (t0.cube(SIZE_M), 0.01),  # 10 -> 20
]


@pytest.mark.parametrize("case", EVEN_CASES, ids=lambda c: f"{c[0].name}-h={c[1] * 1e3:g}mm")
def test_even_voxel_counts_do_not_make_the_radius_too_small(case: tuple[t0.T0Solid, float]) -> None:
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
        assert analysis.sampled_max_distance_m == pytest.approx(radius_m - half_voxel_m, rel=1e-6)
        assert (
            abs(analysis.max_distance_m - radius_m) <= 2.0 * RADIUS_TOLERANCE_VOXELS * half_voxel_m
        )
    largest = study.max_distance
    # An error of half a voxel would not count as zero.
    half_voxel_error = 0.5 * largest.coarse_spacing_m / radius_m
    assert ZERO_ERROR_RTOL < largest.coarse_zero_rtol < 0.01 * half_voxel_error
    assert largest.error_decreased is True


@pytest.mark.parametrize(("programs", "warned"), [(0, True), (2000, False)])
def test_a_radius_with_a_wide_bound_is_not_counted_as_exact(
    monkeypatch: pytest.MonkeyPatch, programs: int, warned: bool
) -> None:
    """The bound of a search that ended early must not hide an error, also without a warning."""
    monkeypatch.setattr(
        distance_analysis,
        "inscribed_radius",
        functools.partial(inscribed_radius, max_program_cubes=programs),
    )
    tube = trimesh.creation.annulus(r_min=0.04, r_max=0.05, height=0.04, sections=64)
    study = convergence_study(SurfaceMesh.from_arrays(tube.vertices, tube.faces), 0.004)
    for analysis, rtol in (
        (study.coarse, study.max_distance.coarse_zero_rtol),
        (study.fine, study.max_distance.fine_zero_rtol),
    ):
        assert analysis.inscribed is not None
        assert not analysis.inscribed.within_tolerance
        assert rtol <= 1e-6
    assert study.coarse.inscribed is not None
    assert bool(study.coarse.inscribed.warnings) == warned


@pytest.mark.parametrize("offset_m", [10.0, 30.0, 100.0])
def test_rounding_far_from_the_origin_is_not_a_failed_convergence(offset_m: float) -> None:
    turn, _ = np.linalg.qr(np.array([[1.0, 0.2, 0.1], [-0.3, 1.0, 0.2], [0.1, -0.2, 1.0]]))
    turn *= np.sign(np.linalg.det(turn))
    box = t0.plate(0.03, 0.05, 0.07).mesh
    far = SurfaceMesh.from_arrays(box.vertices_m @ turn.T + offset_m, box.faces)
    for spacing_m in (0.004, 0.005, 0.0067):
        study = convergence_study(far, spacing_m, reference_volume_m3=box.volume_m3)
        assert study.volume_method is VolumeMethod.CUT_CELL_FRACTIONS
        assert study.volume.error_decreased is True


@pytest.mark.parametrize("spacing_m", [0.003, 0.004, 0.005])
def test_the_estimated_volume_of_overlapping_bodies_counts_as_exact(spacing_m: float) -> None:
    first = trimesh.creation.cylinder(radius=0.02, height=0.12, sections=48)
    both = np.vstack((first.vertices, first.vertices[:, [1, 2, 0]]))
    crossed = SurfaceMesh.from_arrays(both, np.vstack((first.faces, first.faces + len(both) // 2)))
    fine = convergence_study(crossed, 0.001, search_radius=False).volume.fine
    study = convergence_study(crossed, spacing_m, reference_volume_m3=fine, search_radius=False)
    assert study.volume_method is VolumeMethod.CUT_CELL_FRACTIONS
    assert study.volume.error_decreased is True
    # The estimated error of the sample lines counts as zero, too: one body alone has none.
    alone = SurfaceMesh.from_arrays(first.vertices, first.faces)
    single = convergence_study(alone, spacing_m, search_radius=False).volume
    assert 2.0 * single.coarse_zero_rtol < study.volume.coarse_zero_rtol < 2e-3
    assert study.volume.coarse_error < study.volume.coarse_zero_rtol


def test_the_volume_is_counted_where_the_fractions_are_not_known() -> None:
    # A void that leaves its body: no volume fraction says what the part outside is.
    body = trimesh.creation.box((0.06, 0.05, 0.04))
    void = trimesh.creation.box((0.02, 0.02, 0.0333))
    void.invert()
    void.apply_translation((0.001, 0.002, 0.0147))
    leaving = SurfaceMesh.from_arrays(
        np.vstack((body.vertices, void.vertices)),
        np.vstack((body.faces, void.faces + len(body.vertices))),
    )
    study = convergence_study(leaving, 0.004)
    assert study.volume.coarse == study.coarse.grid.volume_m3
    assert study.volume.fine == study.fine.grid.volume_m3
    assert VOLUME_COUNTED_QUANTITY in [w.quantity for w in study.comparison_warnings]
    assert study.to_provenance()["warnings"]
    assert study.to_provenance()["volume_method"] == "voxel_count"
    # Not a warning for a caller that asked for the count.
    asked = convergence_study(leaving, 0.004, volume_fractions=False)
    assert VOLUME_COUNTED_QUANTITY not in [w.quantity for w in asked.warnings]
    assert asked.volume == study.volume


def test_the_volume_of_boxes_on_voxel_faces_is_exact() -> None:
    solid = t0.plate(WALL_M, SIZE_M, SIZE_M)
    study = convergence_study(solid.mesh, 0.005, reference_volume_m3=solid.volume_m3)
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
    # A real error at h, exact at h/2 within its own bound: decreased, order undefined.
    within = 1.0 + 0.5 * rtol
    gained = ConvergenceQuantity(
        "max_distance_m", "m", 1.1, within, 1.0, "given", 0.2, 0.1, rtol, rtol
    )
    assert gained.error_decreased is True
    assert gained.observed_order is None
