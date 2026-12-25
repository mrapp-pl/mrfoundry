"""Tests of the distance field, including M0 test 1 from ADR 0005 as restated by ADR 0015.

A generated grid gives the exact distance to its surface mesh (issue #1067). Its maximum is at
most the radius of the largest inscribed sphere, and at most half a voxel diagonal below it on
any grid placement. Where the center of that sphere lies on a voxel center on the curved axes and
flat faces lie on voxel faces (alignment, ADR 0007), the maximum is within half a voxel of the
radius. ``test_distance_oracle.py`` checks every voxel against a brute-force oracle.

A bare voxel grid gives the distance to the nearest outside voxel center. Its maximum can be up
to a voxel off, also above the radius, and more at the reentrant corners of the L, T and X
junctions (issue #22). The tests of that field characterize it.
"""

import dataclasses
import math

import edt
import numpy as np
import pytest

from mrfoundry.analysis.edt_field import (
    EDT_MAX_SQUARED_EXTENT_M2,
    EDT_MIN_SQUARED_SPACING_M2,
    EDT_ROUNDING_EPS_OFFSET,
    EDT_ROUNDING_EPS_PER_VOXEL,
    SURFACE_ROUNDING_EPS64,
    DistanceField,
    DistanceReference,
    distance_field_m,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    PlanePlacement,
    ReferencePlane,
    VoxelGrid,
    generate_voxel_grid,
    resolution,
)
from mrfoundry.mesh.alignment import AXES, Axis

# The distances are stored in single precision: allow this relative rounding error of the
# distances on top of the geometric tolerances.
FLOAT32_RTOL = 1e-6

FLAT = Alignment.with_bounding_box()


def _through_centers(*axes: Axis) -> Alignment:
    planes = tuple(
        ReferencePlane(f"symmetry_{axis}", axis, 0.0, PlanePlacement.VOXEL_CENTERS) for axis in axes
    )
    return Alignment.with_bounding_box(*planes)


def _field(
    mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    alignment: Alignment = FLAT,
) -> DistanceField:
    """The exact field of a generated grid."""
    return distance_field_m(generate_voxel_grid(mesh, spacing_m, alignment=alignment))


def _bare_field(
    mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    alignment: Alignment = FLAT,
) -> DistanceField:
    """The field of the same grid without its surface mesh."""
    return distance_field_m(generate_voxel_grid(mesh, spacing_m, alignment=alignment).grid)


def _radius(solid: t0.T0Solid) -> float:
    assert solid.inscribed_radius_m is not None
    return solid.inscribed_radius_m


def _grid(mask: np.ndarray, spacing_m: tuple[float, float, float]) -> VoxelGrid:
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)


def test_distances_along_one_axis() -> None:
    # Very long voxels along y and z make x the only short direction to the outside.
    mask = np.zeros((7, 3, 3), dtype=bool)
    mask[1:6, :, :] = True
    field = distance_field_m(_grid(mask, (0.002, 1.0, 1.0)))
    np.testing.assert_allclose(
        field.values_m[:, 1, 1], [0.0, 0.002, 0.004, 0.006, 0.004, 0.002, 0.0]
    )
    assert field.values_m.dtype == np.float64
    assert field.max_m == pytest.approx(0.006)
    assert field.grid.shape == (7, 3, 3)


def test_grid_border_counts_as_outside() -> None:
    field = distance_field_m(_grid(np.ones((3, 1, 1), dtype=bool), (0.5, 10.0, 10.0)))
    np.testing.assert_allclose(field.values_m[:, 0, 0], [0.5, 1.0, 0.5])


def test_anisotropic_spacing() -> None:
    mask = np.zeros((5, 5, 1), dtype=bool)
    mask[1:4, 1:4, :] = True
    field = distance_field_m(_grid(mask, (1.0, 3.0, 100.0)))
    # The center voxel is 2 voxels from the outside along x and y: 2 m along x, 6 m along y.
    assert field.values_m[2, 2, 0] == pytest.approx(2.0)
    assert field.values_m[0, 0, 0] == 0.0


def test_field_is_read_only_and_keeps_its_grid() -> None:
    grid = generate_voxel_grid(t0.cube(0.1).mesh, 0.01).grid
    field = distance_field_m(grid)
    assert field.grid is grid
    with pytest.raises(ValueError, match="read-only"):
        field.values_m[0, 0, 0] = 1.0


@pytest.mark.parametrize("parallel", [2.5, 2.0, np.float64(2.0), True, np.True_, "2"])
def test_a_thread_count_that_is_not_an_integer_is_rejected(parallel: object) -> None:
    # Issue #1610: parallel=2.5 was accepted.
    grid = _grid(np.ones((2, 2, 2), dtype=bool), (1.0, 1.0, 1.0))
    with pytest.raises(TypeError, match="parallel must be an integer number of threads"):
        distance_field_m(grid, parallel=parallel)  # type: ignore[arg-type]


@pytest.mark.parametrize("parallel", [np.int64(2), np.int32(1), np.uint8(3)])
def test_a_numpy_integer_thread_count_is_accepted(parallel: np.integer) -> None:
    grid = _grid(np.ones((3, 3, 3), dtype=bool), (1.0, 1.0, 1.0))
    expected = distance_field_m(grid).values_m
    np.testing.assert_array_equal(distance_field_m(grid, parallel=parallel).values_m, expected)  # type: ignore[arg-type]


def test_invalid_input_raises() -> None:
    with pytest.raises(TypeError, match="VoxelGrid"):
        distance_field_m(np.ones((2, 2, 2), dtype=bool))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="parallel"):
        distance_field_m(_grid(np.ones((2, 2, 2), dtype=bool), (1.0, 1.0, 1.0)), parallel=0)
    grid = _grid(np.ones((2, 2, 2), dtype=bool), (1.0, 1.0, 1.0))
    with pytest.raises(ValueError, match="shape"):
        DistanceField(grid=grid, values_m=np.zeros((2, 2, 1)))
    with pytest.raises(ValueError, match="computed_dtype"):
        DistanceField(grid=grid, values_m=np.zeros((2, 2, 2)), computed_dtype=np.dtype(np.int32))


def test_field_records_the_precision_it_was_computed_in() -> None:
    grid = _grid(np.ones((4, 1, 1), dtype=bool), (0.01, 1.0, 2.0))
    field = distance_field_m(grid)
    # The edt package computes in float32; the values are float64.
    assert field.computed_dtype == np.dtype(np.float32)
    assert field.values_m.dtype == np.float64
    eps32 = float(np.finfo(np.float32).eps)
    # The bound grows with the distance counted in the smallest voxel edge (0.01 m).
    assert field.rounding_rtol(0.0) == pytest.approx(EDT_ROUNDING_EPS_OFFSET * eps32)
    assert field.rounding_rtol(0.04) == pytest.approx(
        (EDT_ROUNDING_EPS_OFFSET + 4 * EDT_ROUNDING_EPS_PER_VOXEL) * eps32
    )
    # A field built directly from float64 values defaults to float64.
    direct = DistanceField(grid=grid, values_m=np.zeros(grid.shape))
    assert direct.computed_dtype == np.dtype(np.float64)
    assert direct.rounding_rtol(0.0) == pytest.approx(
        EDT_ROUNDING_EPS_OFFSET * float(np.finfo(np.float64).eps)
    )
    assert (
        DistanceField(grid, np.zeros(grid.shape), np.dtype(np.float32)).computed_dtype == np.float32
    )


def _block(spacing_m: float) -> VoxelGrid:
    """A full 5 x 5 x 5 block of cubic voxels; the exact center distance is 3 voxels."""
    return _grid(np.ones((5, 5, 5), dtype=bool), (spacing_m,) * 3)


def _section(spacing_m: tuple[float, float, float]) -> VoxelGrid:
    """A 3 x 3 section in a 5 x 5 x 1 grid; the center is 2 voxels of x or y from outside."""
    mask = np.zeros((5, 5, 1), dtype=bool)
    mask[1:4, 1:4, :] = True
    return _grid(mask, spacing_m)


@pytest.mark.parametrize(
    ("grid", "limit"),
    [
        # 0.0 everywhere on main: a thinnest wall and a hot spot radius of 0 (#1608).
        pytest.param(_block(1e-23), "smallest squared spacing", id="1e-23"),
        # 2.97 voxels instead of 3, with no warning.
        pytest.param(_block(1e-22), "smallest squared spacing", id="1e-22"),
        # A relative error of 2.7e-6, above the rounding bound of 2.1e-7.
        pytest.param(_block(1e-20), "smallest squared spacing", id="1e-20"),
        # inf everywhere on main: analyze_distance_field crashed in the ridge search.
        pytest.param(_block(1e19), "squared grid extent", id="1e19"),
        # The center was 0.003 m instead of 0.002 m, silently.
        pytest.param(_section((1e-3, 1e-3, 1e40)), "squared grid extent", id="1e-3,1e-3,1e40"),
    ],
)
def test_spacing_outside_the_float32_range_raises(grid: VoxelGrid, limit: str) -> None:
    """Squared distances that leave the normal float32 range raise before edt runs (#1608)."""
    with pytest.raises(ValueError, match=limit):
        distance_field_m(grid)


@pytest.mark.filterwarnings("error")
def test_spacing_whose_squares_leave_the_float64_range_raises_without_numpy_warnings() -> None:
    # Valid grids with normal cell volumes, whose squared spacings underflow or overflow
    # float64: (1e-200 m)^2 underflows to 0 and (1e200 m)^2 overflows to inf.
    with pytest.raises(ValueError, match="smallest squared spacing"):
        distance_field_m(_section((1e-200, 1e-100, 1e300)))
    with pytest.raises(ValueError, match="squared grid extent"):
        distance_field_m(_section((1e-18, 1e-18, 1e200)))


def test_limits_come_from_the_float32_type() -> None:
    finfo = np.finfo(np.float32)
    assert float(finfo.tiny) == EDT_MIN_SQUARED_SPACING_M2
    assert float(finfo.max) == EDT_MAX_SQUARED_EXTENT_M2


def test_limits_are_those_of_the_thinnest_wall_estimate() -> None:
    # One copy of the float32 range in mrfoundry.mesh serves both distance fields (#1643).
    assert EDT_MIN_SQUARED_SPACING_M2 is resolution.EDT_MIN_SQUARED_SPACING_M2
    assert EDT_MAX_SQUARED_EXTENT_M2 is resolution.EDT_MAX_SQUARED_EXTENT_M2


def _just_inside_the_smallest_spacing() -> float:
    spacing_m = math.sqrt(EDT_MIN_SQUARED_SPACING_M2)
    while spacing_m**2 < EDT_MIN_SQUARED_SPACING_M2:
        spacing_m = math.nextafter(spacing_m, math.inf)
    return spacing_m


def _just_inside_the_largest_spacing() -> float:
    # The block extends 5 voxels along each of the 3 axes.
    spacing_m = math.sqrt(EDT_MAX_SQUARED_EXTENT_M2 / 75.0)
    while sum((5 * spacing_m) ** 2 for _ in range(3)) > EDT_MAX_SQUARED_EXTENT_M2:
        spacing_m = math.nextafter(spacing_m, 0.0)
    return spacing_m


@pytest.mark.parametrize(
    "spacing_m",
    [
        pytest.param(_just_inside_the_smallest_spacing(), id="smallest"),
        pytest.param(_just_inside_the_largest_spacing(), id="largest"),
    ],
)
def test_spacing_at_the_float32_limits_is_within_the_rounding_bound(spacing_m: float) -> None:
    field = distance_field_m(_block(spacing_m))
    exact = 3.0 * spacing_m
    relative = abs(field.values_m[2, 2, 2] - exact) / exact
    assert relative <= field.rounding_rtol(exact)


def test_anisotropic_spacing_within_the_float32_range_is_computed() -> None:
    # 1e19 m along z is within the range for this section: (1 * 1e19 m)^2 = 1e38 m^2.
    field = distance_field_m(_section((1e-3, 1e-3, 1e19)))
    assert field.values_m[2, 2, 0] == pytest.approx(0.002, rel=field.rounding_rtol(0.002))


@pytest.mark.parametrize(
    "grid",
    [
        pytest.param(_block(1e-3), id="block"),
        pytest.param(_section((1e-3, 2e-3, 5e-3)), id="anisotropic"),
        pytest.param(_block(_just_inside_the_smallest_spacing()), id="smallest"),
    ],
)
def test_field_equals_the_field_of_edt(grid: VoxelGrid) -> None:
    # The range check does not change the edt call, so the field is bit-identical to it. The
    # thinnest-wall estimate in mrfoundry.mesh is pinned to the same call by its own tests.
    expected = edt.edt(
        np.array(grid.mask, order="C", copy=True),
        anisotropy=grid.spacing_m,
        black_border=True,
        parallel=1,
    )
    np.testing.assert_array_equal(
        distance_field_m(grid).values_m, np.asarray(expected, dtype=np.float64)
    )


@pytest.mark.parametrize("voxels", [4, 16, 64, 256, 1024, 4096])
@pytest.mark.parametrize("spacing_m", [3.7e-4, 0.001, 0.005, 0.0125, 1.0 / 3.0])
def test_rounding_bound_covers_the_float32_error(voxels: int, spacing_m: float) -> None:
    # A line of voxels: the exact distance of voxel k is min(k + 1, n - k) voxels. The
    # float32 error of the edt package grows with the distance (about 0.1 eps per voxel).
    grid = _grid(np.ones((voxels, 1, 1), dtype=bool), (spacing_m, 1e9, 1e9))
    field = distance_field_m(grid)
    k = np.arange(voxels, dtype=np.float64)
    exact = np.minimum(k + 1, voxels - k) * spacing_m
    relative = np.abs(field.values_m[:, 0, 0] - exact) / exact
    bound = np.array([field.rounding_rtol(d) for d in exact])
    assert np.all(relative <= bound)


# (solid, alignment, voxels across the inscribed diameter) at several resolutions.
ALIGNED_CASES = [
    (solid, alignment, n)
    for solid, alignment, counts in (
        (t0.cube(0.1), FLAT, (8, 9, 16, 25)),
        (t0.plate(0.02, 0.2, 0.15), FLAT, (6, 9, 12, 17)),
        (t0.cylinder(0.05, 0.2), _through_centers("x", "y"), (9, 15, 21, 31)),
        (t0.sphere(0.05, subdivisions=5), _through_centers("x", "y", "z"), (9, 15, 21, 31)),
    )
    for n in counts
]


@pytest.mark.parametrize(
    ("solid", "alignment", "voxels_across"),
    ALIGNED_CASES,
    ids=[f"{s.name}-{n}" for s, _, n in ALIGNED_CASES],
)
def test_m0_edt_max_equals_inscribed_radius_within_half_voxel(
    solid: t0.T0Solid, alignment: Alignment, voxels_across: int
) -> None:
    radius = _radius(solid)
    field = _field(solid.mesh, 2.0 * radius / voxels_across, alignment)
    voxel_m = field.grid.max_spacing_m
    assert abs(field.max_m - radius) <= 0.5 * voxel_m + FLOAT32_RTOL * radius


@pytest.mark.slow
@pytest.mark.parametrize("voxels_across", [61, 101])
@pytest.mark.parametrize(
    ("solid", "alignment"),
    [
        (t0.cube(0.1), FLAT),
        (t0.plate(0.02, 0.2, 0.15), FLAT),
        (t0.cylinder(0.05, 0.2), _through_centers("x", "y")),
        (t0.sphere(0.05, 6), _through_centers("x", "y", "z")),
    ],
    ids=["cube", "plate", "cylinder", "sphere"],
)
def test_m0_edt_max_at_fine_resolution(
    solid: t0.T0Solid, alignment: Alignment, voxels_across: int
) -> None:
    radius = _radius(solid)
    field = _field(solid.mesh, 2.0 * radius / voxels_across, alignment)
    voxel_m = field.grid.max_spacing_m
    assert abs(field.max_m - radius) <= 0.5 * voxel_m + FLOAT32_RTOL * radius


@pytest.mark.parametrize(
    ("solid", "voxels_across", "expected_error_voxels"),
    [
        # Plate: 8.6 voxels across the thickness, the far face 0.1 voxel above a
        # voxel-center plane. Nine layers of centers are inside, so the maximum is 5 voxels
        # against a radius of 4.3 voxels.
        (t0.plate(0.02, 0.2, 0.15), 8.6, 0.70),
        # Sphere: an even count puts the center on a voxel corner, sqrt(3)/2 voxel away
        # from the nearest voxel center.
        (t0.sphere(0.05, subdivisions=5), 12, -0.80),
    ],
    ids=["plate", "sphere"],
)
def test_unaligned_grid_can_exceed_half_a_voxel(
    solid: t0.T0Solid, voxels_across: float, expected_error_voxels: float
) -> None:
    """Why alignment matters for a bare grid: the same solids on a plain bounding-box grid.

    With ``Alignment.none()`` the grid starts at the bounding box and keeps the requested
    spacing, so the far face and the sphere center are not where M0 test 1 needs them.
    The error then exceeds +-1/2 voxel (but stays within the 1-voxel bound below). The
    aligned grid at the same requested spacing is within +-1/2 voxel.
    """
    radius = _radius(solid)
    spacing_m = 2.0 * radius / voxels_across
    unaligned = _bare_field(solid.mesh, spacing_m, Alignment.none())
    error = (unaligned.max_m - radius) / unaligned.grid.max_spacing_m
    assert abs(error) > 0.5
    assert error == pytest.approx(expected_error_voxels, abs=0.01)

    alignment = FLAT if solid.name == "plate" else _through_centers("x", "y", "z")
    aligned = _bare_field(solid.mesh, spacing_m, alignment)
    aligned_error = (aligned.max_m - radius) / aligned.grid.max_spacing_m
    assert abs(aligned_error) <= 0.5 + FLOAT32_RTOL * radius / aligned.grid.max_spacing_m


def test_unaligned_plate_with_far_face_on_a_center_plane_is_deterministic() -> None:
    """Plate 8.5 voxels thick on a bounding-box grid: the far face on a voxel-center plane.

    The voxel fill counts a center on an upper face as outside (issue #24), so the layer on
    the far face is empty as a whole: 8 layers inside, maximum 4 voxels against a radius
    of 4.25 voxels.
    """
    solid = t0.plate(0.02, 0.2, 0.15)
    radius = _radius(solid)
    field = _bare_field(solid.mesh, 2.0 * radius / 8.5, Alignment.none())
    assert np.count_nonzero(field.grid.mask.any(axis=(0, 1))) == 8
    error = (field.max_m - radius) / field.grid.max_spacing_m
    assert error == pytest.approx(-0.25, abs=0.01)


def _placement_errors(
    solid: t0.T0Solid, placements: int, seed: int, *, bare: bool = False
) -> np.ndarray:
    """Errors of the maximum in voxels for random grid placements (planes at random offsets)."""
    compute = _bare_field if bare else _field
    rng = np.random.default_rng(seed)
    radius = _radius(solid)
    errors = []
    for _ in range(placements):
        voxel_m = 2.0 * radius / rng.uniform(6.0, 30.0)
        anchor = rng.uniform(0.0, voxel_m, 3)
        planes = tuple(
            ReferencePlane(f"anchor_{axis}", axis, float(anchor[i])) for i, axis in enumerate(AXES)
        )
        field = compute(solid.mesh, voxel_m, Alignment.reference_planes(*planes))
        error = field.max_m - radius
        # Remove the single-precision rounding allowance, then express in voxels.
        error -= math.copysign(min(abs(error), FLOAT32_RTOL * radius), error)
        errors.append(error / voxel_m)
    return np.array(errors)


ARBITRARY_PLACEMENT_SOLIDS = [
    t0.cube(0.1),
    t0.plate(0.02, 0.2, 0.15),
    t0.cylinder(0.05, 0.2),
    t0.sphere(0.05, subdivisions=5),
]


def _check_arbitrary_placements(solid: t0.T0Solid, placements: int, seed: int) -> None:
    # The exact distance never exceeds the inscribed radius; that of a bare grid can.
    for bare, highest in ((False, 0.0), (True, 1.0)):
        errors = _placement_errors(solid, placements, seed, bare=bare)
        assert errors.min() >= -math.sqrt(3.0) / 2.0
        assert errors.max() <= highest


@pytest.mark.parametrize("solid", ARBITRARY_PLACEMENT_SOLIDS, ids=lambda s: s.name)
def test_max_for_arbitrary_grid_placement(solid: t0.T0Solid) -> None:
    _check_arbitrary_placements(solid, placements=8, seed=11)


@pytest.mark.slow
@pytest.mark.parametrize("solid", ARBITRARY_PLACEMENT_SOLIDS, ids=lambda s: s.name)
def test_max_for_many_grid_placements(solid: t0.T0Solid) -> None:
    _check_arbitrary_placements(solid, placements=60, seed=12)


SCALED_SOLIDS = [
    t0.cube(0.1),
    t0.plate(0.02, 0.2, 0.15),
    t0.cylinder(0.05, 0.2),
    t0.sphere(0.05),
    t0.l_junction(0.02, 0.1, 0.08),
    t0.t_junction(0.02, 0.12, 0.08, 0.1),
    t0.x_junction(0.02, 0.12, 0.1),
]


@pytest.mark.parametrize("scale", [0.25, 2.0, 3.7])
@pytest.mark.parametrize("solid", SCALED_SOLIDS, ids=lambda s: s.name)
def test_scaling_the_solid_scales_the_edt_max(solid: t0.T0Solid, scale: float) -> None:
    """Scaling the solid and the voxel by k scales the distance field maximum by k."""
    voxel_m = 0.1 * min(solid.mesh.extent_m)
    scaled = SurfaceMesh.from_arrays(
        solid.mesh.vertices_m * scale, solid.mesh.faces, merge_vertices=False
    )
    base = _field(solid.mesh, voxel_m).max_m
    assert _field(scaled, scale * voxel_m).max_m == pytest.approx(scale * base, rel=1e-6)


@pytest.mark.parametrize(
    ("solid", "voxel_z_m"),
    [
        pytest.param(t0.l_junction(0.02, 0.04, 0.06), 0.005, id="l_junction-short_legs"),
        pytest.param(t0.t_junction(0.02, 0.05, 0.03, 0.06), 0.005, id="t_junction-short_legs"),
        pytest.param(t0.x_junction(0.02, 0.05, 0.06), 0.005, id="x_junction-short_legs"),
        pytest.param(t0.l_junction(0.02, 0.1, 0.2), 0.02, id="l_junction", marks=pytest.mark.slow),
        pytest.param(
            t0.t_junction(0.02, 0.12, 0.08, 0.2), 0.02, id="t_junction", marks=pytest.mark.slow
        ),
        pytest.param(t0.x_junction(0.02, 0.12, 0.2), 0.02, id="x_junction", marks=pytest.mark.slow),
    ],
)
def test_junction_inscribed_radius_matches_a_fine_distance_field(
    solid: t0.T0Solid, voxel_z_m: float
) -> None:
    """Check the closed-form junction radii against a fine, anisotropic voxel grid.

    The section is resolved finely in x and y; the deep extrusion (z) can stay coarse.

    The radius does not depend on the length of the legs as long as the inscribed circle fits
    between their ends (the ``t0`` solids give no closed form otherwise). The fast check uses
    short legs with the same wall, x/y voxel and tolerance as the slow cases (issue #1431).
    Its 5 mm z voxel is the largest one that keeps the 20 mm wall from counting as a thin
    section in the fill check of the grid (``mrfoundry.mesh.fill_check``): exactly the required
    ``MIN_VOXELS_ACROSS_WALL`` = 4 voxels across it. On a thin section that check takes most
    of the time.
    """
    radius = _radius(solid)
    voxel_xy_m = 0.02 / 100
    field = _field(solid.mesh, (voxel_xy_m, voxel_xy_m, voxel_z_m), Alignment.none())
    assert abs(field.max_m - radius) <= voxel_xy_m


# L, T and X junctions (issue #22). On a bare grid the nearest outside voxel center of a point
# near a reentrant corner lies beyond the corner, up to sqrt(2)/2 voxel farther than the corner
# itself, so the maximum overshoots. The exact distance does not.
JUNCTION_WALL_M = 0.02
JUNCTION_DEPTH_M = 0.06
JUNCTION_VOXELS_ACROSS_WALL = tuple(range(4, 17))
JUNCTION_CASES = [
    (t0.l_junction(JUNCTION_WALL_M, 0.1, JUNCTION_DEPTH_M), FLAT, "bounding_box"),
    (t0.t_junction(JUNCTION_WALL_M, 0.12, 0.08, JUNCTION_DEPTH_M), FLAT, "bounding_box"),
    (
        t0.t_junction(JUNCTION_WALL_M, 0.12, 0.08, JUNCTION_DEPTH_M),
        _through_centers("x"),
        "symmetry_planes",
    ),
    (t0.x_junction(JUNCTION_WALL_M, 0.12, JUNCTION_DEPTH_M), FLAT, "bounding_box"),
    (
        t0.x_junction(JUNCTION_WALL_M, 0.12, JUNCTION_DEPTH_M),
        _through_centers("x", "y"),
        "symmetry_planes",
    ),
]


def _junction_error_voxels(solid: t0.T0Solid, field: DistanceField) -> tuple[float, float]:
    """(maximum - inscribed radius) in voxels, and the single-precision allowance in voxels."""
    radius = _radius(solid)
    voxel_m = field.grid.max_spacing_m
    return (field.max_m - radius) / voxel_m, FLOAT32_RTOL * radius / voxel_m


@pytest.mark.parametrize(
    ("solid", "alignment"),
    [(solid, alignment) for solid, alignment, _ in JUNCTION_CASES],
    ids=[f"{solid.name}-{name}" for solid, _, name in JUNCTION_CASES],
)
def test_max_on_junctions_is_within_half_a_voxel_diagonal_below_the_radius(
    solid: t0.T0Solid, alignment: Alignment
) -> None:
    """M0 test 1 as restated by ADR 0015, at 4 to 16 voxels across the wall (issue #22)."""
    outside = {}
    for n in JUNCTION_VOXELS_ACROSS_WALL:
        field = _field(solid.mesh, JUNCTION_WALL_M / n, alignment)
        error, allowance = _junction_error_voxels(solid, field)
        half_diagonal = 0.5 * math.hypot(*field.grid.spacing_m) / field.grid.max_spacing_m
        if not -half_diagonal - allowance <= error <= allowance:
            outside[n] = round(error, 3)
    assert not outside


@pytest.mark.parametrize("voxels_across", [5, 6, 7, 8])
def test_x_junction_overshoot_is_half_a_voxel_diagonal(voxels_across: int) -> None:
    """The cause of issue #22 on a bare grid, on the X junction with bounding-box alignment.

    With an odd number of voxels across the wall the nearest outside voxel center lies
    diagonally beyond the reentrant corner, so the maximum is r + h / sqrt(2); with an even
    number it is r.
    """
    solid = t0.x_junction(JUNCTION_WALL_M, 0.12, JUNCTION_DEPTH_M)
    expected = 1.0 / math.sqrt(2.0) if voxels_across % 2 else 0.0
    field = _bare_field(solid.mesh, JUNCTION_WALL_M / voxels_across)
    error, allowance = _junction_error_voxels(solid, field)
    assert error == pytest.approx(expected, abs=allowance)


# ---------------------------------------------------------------------------
# The two fields: what they are measured to, and their rounding
# ---------------------------------------------------------------------------


def test_a_generated_grid_gives_the_distance_to_its_surface() -> None:
    # A cube of 0.1 m with 10 voxels: the centers next to the middle are 0.045 m deep, and
    # 0.05 m from the nearest outside voxel center.
    generated = generate_voxel_grid(t0.cube(0.1).mesh, 0.01)
    field = distance_field_m(generated)
    assert field.grid is generated.grid
    assert field.reference is DistanceReference.SURFACE
    assert field.computed_dtype == np.dtype(np.float32)
    assert field.values_m.dtype == np.float64
    assert not field.values_m.flags.writeable
    np.testing.assert_array_equal(field.values_m, field.values_m.astype(np.float32))
    assert field.max_m == pytest.approx(0.045, rel=FLOAT32_RTOL)
    np.testing.assert_array_equal(field.values_m > 0.0, generated.grid.mask)
    assert field.triangle is not None
    np.testing.assert_array_equal(field.triangle >= 0, generated.grid.mask)

    bare = distance_field_m(generated.grid)
    assert bare.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    assert bare.triangle is None
    assert bare.max_m == pytest.approx(0.05, rel=FLOAT32_RTOL)
    # A generated grid without its surface mesh is a bare grid.
    without = distance_field_m(dataclasses.replace(generated, surface_mesh=None))
    assert without.reference is DistanceReference.OUTSIDE_VOXEL_CENTER
    np.testing.assert_array_equal(without.values_m, bare.values_m)


def test_the_thread_count_does_not_change_the_exact_field() -> None:
    generated = generate_voxel_grid(t0.sphere(0.05, subdivisions=3).mesh, 0.004)
    one = distance_field_m(generated)
    four = distance_field_m(generated, parallel=4)
    np.testing.assert_array_equal(one.values_m, four.values_m)
    np.testing.assert_array_equal(one.triangle, four.triangle)
    with pytest.raises(TypeError, match="parallel must be an integer"):
        distance_field_m(generated, parallel=2.5)  # type: ignore[arg-type]


def test_the_triangles_must_match_the_grid() -> None:
    grid = _grid(np.ones((2, 2, 2), dtype=bool), (1.0, 1.0, 1.0))
    with pytest.raises(ValueError, match="triangle shape"):
        DistanceField(
            grid=grid, values_m=np.zeros((2, 2, 2)), triangle=np.zeros((2, 2, 1), np.int32)
        )
    with pytest.raises(ValueError, match="not a valid DistanceReference"):
        DistanceField(grid=grid, values_m=np.zeros((2, 2, 2)), reference="x")  # type: ignore[arg-type]


def test_rounding_bound_of_the_exact_field() -> None:
    """Half a unit in the last place of float32, plus the float64 noise of the coordinates."""
    field = _field(t0.cube(0.1).mesh, 0.01)
    half_ulp = 0.5 * float(np.finfo(np.float32).eps)
    grid = field.grid
    low = np.array(grid.origin_m)
    high = low + np.array(grid.shape) * np.array(grid.spacing_m)
    largest = float(np.maximum(np.abs(low), np.abs(high)).max())
    noise_m = SURFACE_ROUNDING_EPS64 * float(np.finfo(np.float64).eps) * largest
    assert field.rounding_rtol(0.05) == pytest.approx(half_ulp + noise_m / 0.05)
    assert field.rounding_rtol(0.05) < 1.01 * half_ulp
    assert field.rounding_rtol(0.0) == half_ulp


@pytest.mark.parametrize(
    ("origin_m", "largest_m"), [((-3.0, 0.0, 0.0), 3.0), ((2.0, 0.0, 0.0), 3.0)]
)
def test_the_noise_of_the_exact_field_grows_with_the_largest_coordinate(
    origin_m: tuple[float, float, float], largest_m: float
) -> None:
    """A box of 1 m x 1 m x 0.375 m, whose largest coordinate is that of its lower corner or that
    of its upper one. At a distance of 1e-12 m the noise is most of the bound."""
    grid = VoxelGrid(
        mask=np.ones((4, 2, 3), dtype=bool), origin_m=origin_m, spacing_m=(0.25, 0.5, 0.125)
    )
    field = DistanceField(
        grid=grid,
        values_m=np.full(grid.shape, 1e-12),
        computed_dtype=np.dtype(np.float32),
        reference=DistanceReference.SURFACE,
    )
    # The epsilons of float32 and float64 are 2**-23 and 2**-52.
    noise_m = SURFACE_ROUNDING_EPS64 * 2.0**-52 * largest_m
    assert field.rounding_rtol(1e-12) == pytest.approx(2.0**-24 + noise_m / 1e-12, rel=1e-9)


@pytest.mark.parametrize("shift_m", [0.0, 1.0, 1e3, 1e6, 1e8])
def test_rounding_bound_covers_the_error_of_the_exact_field(shift_m: float) -> None:
    """A box far from the origin, where the float64 noise of the coordinates decides.

    The box and the grid are given by integers over a power of two, so the exact distances of
    the closed form carry no rounding error at any of the shifts.
    """
    step = 2.0**-6
    lo, hi = np.full(3, shift_m), shift_m + step * np.array([9.0, 14.0, 21.0])
    box = t0.boxes_union_mesh([((0.0, 0.0, 0.0), (9.0 * step, 14.0 * step, 21.0 * step))])
    mesh = SurfaceMesh.from_arrays(
        np.asarray(box.vertices) + shift_m, box.faces, merge_vertices=False
    )
    np.testing.assert_array_equal(mesh.bounds_m, [lo, hi])
    field = _field(mesh, step)
    index = np.argwhere(field.grid.mask)
    centers = np.column_stack([field.grid.centers_m(a)[index[:, a]] for a in range(3)])
    exact = np.minimum(centers - lo, hi - centers).min(axis=1)
    values = field.values_m[tuple(index.T)]
    bound = np.array([field.rounding_rtol(d) for d in exact]) * exact
    assert np.all(np.abs(values - exact) <= bound)
