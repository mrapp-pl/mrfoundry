"""Tests of the solidification modulus M = V/A (ADR 0005), including M0 test 2.

M0 test 2 (ADR 0005): "modulus after conversion consistent with V/A for the T0 solids". The
reference is the exact V/A of the meshed solid, computed from the surface mesh itself
(enclosed volume over surface area), so the faceting of the cylinder and the sphere is not
counted as an error of the modulus. For the plate this is V/A of the actual finite slab,
not the infinite-plate value r.

The cooling area is the area of the surface mesh and the volume that of the volume fractions,
so both are exact, and so is the modulus of a whole casting. Where the volume is counted in
voxels (:class:`~mrfoundry.mesh.VolumeFallback`), its error is at most one voxel layer over the
surface (``|V_voxels - V| <= A h``, as in ``test_convergence.py``), so ``|M - V/A| <= h``. The
volume of the zones is tested in ``test_hot_spots_workflow.py`` of ``mrf-workflow``, and how the
volume is split in ``test_volume_attribution.py`` of ``mrf-mesh``.
"""

import json
import math
from dataclasses import replace

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.analysis import modulus
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import (
    CASTING_REGION,
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    MODULUS_VOLUME_QUANTITY,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
    MODULUS_VOLUME_SAMPLED_TOLERANCE,
    SHAPE_FACTORS,
    RegionModulus,
    SurfaceAttribution,
    attribute_surface,
    attribute_volume,
    casting_modulus,
    is_volume_sampled,
    reference_volume_warning,
    region_modulus,
    shape_factor_modulus_m,
    union_reference_volume_m3,
)
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    Alignment,
    PlanePlacement,
    ReferencePlane,
    VolumeFallback,
    VolumeMethod,
    VoxelGrid,
    generate_voxel_grid,
)
from mrfoundry.mesh.alignment import Axis
from mrfoundry.mesh.fill_check import VOLUME_DEVIATION_RTOL
from mrfoundry.mesh.volume_attribution import count_volume

SIZE_M = 0.1
WALL_M = 0.02

MODULUS_RTOL_T0 = 0.08
"""Largest relative deviation of the modulus from the exact V/A of the meshed T0 solid on
its default grid (automatic spacing) and on half that spacing. A numerical acceptance
criterion, not a physical constant. Measured with a volume counted in voxels (``mrf-mesh``
generator version 6): cube and plate 0.00 %, cylinder -3.85 % (h/2: +1.35 %), sphere -0.12 %
(h/2: +2.67 %), L, T and X junctions +6.29 % (h/2: -1.59 %, +2.40 %, +6.29 %). The
junction walls do not lie on voxel faces of the bounding-box grid, so each of them gains
up to one voxel layer; the tolerance leaves a margin of about a quarter above the largest value."""

COUNTED_QUANTITY = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNDETERMINED_CELLS]
"""Quantity of the warning of a volume counted for the reason that these tests give."""

AREA_RTOL = 1e-9
"""Relative tolerance of a cooling area that must equal the mesh area: floating-point
summation only. A numerical tolerance, not a physical constant."""

T0_SOLIDS = [
    t0.cube(SIZE_M),
    t0.plate(WALL_M, SIZE_M, SIZE_M),
    t0.cylinder(SIZE_M / 2, SIZE_M),
    t0.sphere(SIZE_M / 2),
    t0.l_junction(WALL_M, SIZE_M, SIZE_M),
    t0.t_junction(WALL_M, SIZE_M, SIZE_M - WALL_M, SIZE_M),
    t0.x_junction(WALL_M, SIZE_M, SIZE_M),
]


ZERO_ERROR_RTOL = 1e-9
"""A relative modulus error within float64 summation counts as zero. A numerical
tolerance, not a physical constant."""


def _counted_modulus(grid: VoxelGrid, solid: t0.T0Solid) -> RegionModulus:
    """The modulus of the whole casting with its volume counted in voxels."""
    return casting_modulus(
        grid,
        solid.mesh.triangles_m,
        reference_volume_m3=solid.mesh.volume_m3,
        volumes=count_volume(grid, grid.mask, VolumeFallback.UNDETERMINED_CELLS),
    )


def _exact_modulus_m(solid: t0.T0Solid) -> float:
    """V/A of the meshed solid, from the mesh itself."""
    return solid.mesh.volume_m3 / solid.mesh.area_m2


@pytest.mark.parametrize("refine", [1, 2], ids=["default", "half"])
@pytest.mark.parametrize("solid", T0_SOLIDS, ids=lambda s: s.name)
def test_modulus_matches_v_over_a_of_the_t0_solids(solid: t0.T0Solid, refine: int) -> None:
    mesh = solid.mesh
    generated = generate_voxel_grid(mesh)
    if refine > 1:
        generated = generate_voxel_grid(mesh, generated.grid.max_spacing_m / refine)
    grid = generated.grid

    result = casting_modulus(grid, mesh.triangles_m, reference_volume_m3=mesh.volume_m3)

    exact = _exact_modulus_m(solid)
    assert result.modulus_m is not None
    assert result.region == CASTING_REGION
    # The cooling area is the casting surface, not a count of voxel faces.
    assert result.cooling_area_m2 == pytest.approx(mesh.area_m2, rel=AREA_RTOL)
    assert result.surface_area_m2 == pytest.approx(mesh.area_m2, rel=AREA_RTOL)
    assert result.contact_area_m2 == 0.0
    assert result.unattributed_area_m2 == 0.0
    assert result.volume_method is VolumeMethod.CUT_CELL_FRACTIONS
    assert result.volume_fallback is None
    assert result.volume_m3 == pytest.approx(mesh.volume_m3, rel=ZERO_ERROR_RTOL)
    assert result.modulus_m == pytest.approx(exact, rel=ZERO_ERROR_RTOL)
    assert not result.warnings
    # Counted in voxels, the volume still meets the acceptance criterion.
    counted = _counted_modulus(grid, solid)
    assert counted.volume_m3 == grid.volume_m3
    assert counted.modulus_m is not None
    assert counted.modulus_m == pytest.approx(counted.volume_m3 / counted.cooling_area_m2)
    assert abs(counted.modulus_m - exact) <= MODULUS_RTOL_T0 * exact
    assert abs(counted.modulus_m - exact) <= grid.max_spacing_m
    assert [w.quantity for w in counted.warnings] == [COUNTED_QUANTITY]


def test_voxel_faces_would_overestimate_the_cooling_area_of_a_sphere() -> None:
    # The reason A comes from the surface mesh: the staircase of voxel faces of a sphere
    # has about 1.5 times its area, whatever the spacing.
    solid = t0.sphere(SIZE_M / 2)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 40).grid
    mask = grid.mask
    faces = sum(
        int(np.count_nonzero(np.diff(np.pad(mask, 1).astype(np.int8), axis=axis)))
        for axis in range(3)
    )
    staircase_m2 = faces * grid.spacing_m[0] ** 2
    result = casting_modulus(grid, solid.mesh.triangles_m)
    assert staircase_m2 > 1.4 * result.cooling_area_m2
    assert result.cooling_area_m2 == pytest.approx(solid.mesh.area_m2, rel=AREA_RTOL)


def _centered(**planes: float) -> Alignment:
    axes: dict[str, Axis] = {"x": "x", "y": "y", "z": "z"}
    return Alignment.with_bounding_box(
        *(
            ReferencePlane(f"symmetry_{axis}", axes[axis], value, PlanePlacement.VOXEL_CENTERS)
            for axis, value in planes.items()
        )
    )


CONVERGENCE_CASES: list[tuple[t0.T0Solid, Alignment]] = [
    (T0_SOLIDS[0], _centered(x=0.0, y=0.0, z=0.0)),
    (T0_SOLIDS[1], _centered(x=0.0, y=0.0, z=0.0)),
    (T0_SOLIDS[2], _centered(x=0.0, y=0.0, z=0.0)),
    (T0_SOLIDS[3], _centered(x=0.0, y=0.0, z=0.0)),
    (T0_SOLIDS[4], _centered(z=SIZE_M / 2)),
    (T0_SOLIDS[5], _centered(x=0.0, z=SIZE_M / 2)),
    (T0_SOLIDS[6], _centered(x=0.0, y=0.0, z=SIZE_M / 2)),
]


@pytest.mark.parametrize("spacing_m", [0.008, 0.005], ids=lambda h: f"h={h * 1e3:g}mm")
@pytest.mark.parametrize("case", CONVERGENCE_CASES, ids=lambda c: c[0].name)
def test_counted_modulus_error_decreases_from_h_to_h_over_2(
    case: tuple[t0.T0Solid, Alignment], spacing_m: float
) -> None:
    # Controlled placement as in test_convergence.py: with an uncontrolled one a wall can
    # gain a voxel layer at h/2 that it did not have at h, so a single grid's error is not
    # monotone in h (on the default grids the X junction is +6.29 % at both).
    solid, alignment = case
    exact = _exact_modulus_m(solid)
    errors = []
    for h in (spacing_m, spacing_m / 2):
        grid = generate_voxel_grid(solid.mesh, h, alignment=alignment).grid
        result = _counted_modulus(grid, solid)
        assert result.modulus_m is not None
        error = abs(result.modulus_m - exact) / exact
        assert abs(result.modulus_m - exact) <= grid.max_spacing_m
        errors.append(0.0 if error <= ZERO_ERROR_RTOL else error)
    coarse, fine = errors
    assert fine < coarse or fine == coarse == 0.0


def _split_plate(spacing_m: float) -> tuple[t0.T0Solid, VoxelGrid, NDArray[np.int64], float]:
    """A plate cut in two at x = 0: labels 1 (x < 0) and 2, and the x of the cut."""
    solid = t0.plate(WALL_M, 0.12, SIZE_M)
    grid = generate_voxel_grid(solid.mesh, spacing_m).grid
    xs = grid.centers_m(0)
    labels: NDArray[np.int64] = np.where(grid.mask, np.where(xs[:, None, None] < 0.0, 1, 2), 0)
    first = int(np.count_nonzero(xs < 0.0))
    cut_x_m = grid.origin_m[0] + first * grid.spacing_m[0]
    return solid, grid, labels, cut_x_m


def test_two_regions_of_a_plate_exclude_their_contact_section() -> None:
    # 2.5 mm voxels: the cut at x = 0 lies on voxel faces, so both halves are exact.
    solid, grid, labels, cut_x_m = _split_plate(0.0025)
    assert cut_x_m == pytest.approx(0.0, abs=1e-12)
    length, width, thickness = 0.12, SIZE_M, WALL_M
    # Each half cools through half the plate surface; the cut section is not cooling.
    half_area = (length / 2) * width * 2 + (length / 2) * thickness * 2 + width * thickness
    assert 2 * half_area == pytest.approx(solid.area_m2)
    section_m2 = width * thickness

    attribution = attribute_surface(grid, labels, solid.mesh.triangles_m)
    for region in (1, 2):
        result = region_modulus(
            grid,
            labels,
            region,
            solid.mesh.triangles_m,
            reference_volume_m3=solid.volume_m3 / 2,
            attribution=attribution,
        )
        assert result.volume_m3 == pytest.approx(solid.volume_m3 / 2)
        assert result.cooling_area_m2 == pytest.approx(half_area, rel=1e-9)
        assert result.contact_area_m2 == pytest.approx(section_m2)
        assert result.modulus_m == pytest.approx((solid.volume_m3 / 2) / half_area)
        # Cut where the plate is uniform, each half keeps the modulus of the whole plate;
        # counting the contact section as cooling surface would lower it.
        assert result.modulus_m == pytest.approx(solid.modulus_m)
        assert result.modulus_m is not None
        with_contact = result.volume_m3 / (result.cooling_area_m2 + result.contact_area_m2)
        assert with_contact < 0.95 * result.modulus_m
        assert not result.warnings
    # Same answer without the shared attribution.
    alone = region_modulus(grid, labels, 1, solid.mesh.triangles_m)
    assert alone.cooling_area_m2 == pytest.approx(half_area, rel=1e-9)


def test_two_regions_split_off_the_voxel_faces_share_the_surface() -> None:
    # 3.2 mm voxels: the cut lies inside a voxel layer, so the regions are a voxel apart
    # from the halves; the attribution follows the labels.
    solid, grid, labels, cut_x_m = _split_plate(0.0032)
    attribution = attribute_surface(grid, labels, solid.mesh.triangles_m)
    areas = attribution.area_by_label_m2
    assert attribution.unattributed_area_m2 == 0.0
    assert math.fsum(areas.values()) == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    width, thickness = SIZE_M, WALL_M
    perimeter = 2 * (width + thickness)
    first_m2 = (cut_x_m + 0.06) * perimeter + width * thickness
    # The border is attributed to within half a voxel on each side of the cut.
    assert abs(areas[1] - first_m2) <= perimeter * max(grid.spacing_m) / 2
    assert areas[1] + areas[2] == pytest.approx(solid.area_m2)


def test_a_region_without_casting_surface_has_no_modulus() -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 20).grid
    # The core (more than 4 voxels from the surface) is region 2, the shell region 1.
    core = distance_field_m(grid).values_m > 4.5 * grid.max_spacing_m
    labels = np.where(core, 2, np.where(grid.mask, 1, 0))

    inner = region_modulus(grid, labels, 2, solid.mesh.triangles_m)
    assert inner.modulus_m is None
    assert inner.cooling_area_m2 == 0.0
    assert inner.contact_area_m2 > 0.0
    assert [w.quantity for w in inner.warnings] == [MODULUS_SURFACE_QUANTITY]
    # Review #241 finding 11: the value 0 lies outside the range the warning gives.
    (warning,) = inner.warnings
    assert warning.value == 0.0
    assert warning.valid_range is not None
    assert warning.value < warning.valid_range.min

    shell = region_modulus(grid, labels, 1, solid.mesh.triangles_m)
    assert shell.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    # The contact section is the same from both sides.
    assert shell.contact_area_m2 == pytest.approx(inner.contact_area_m2)
    assert not shell.warnings


@pytest.mark.parametrize("slab_cells", [1, 37, 10**9])
@pytest.mark.parametrize("dtype", [np.int64, np.int32, np.uint8, np.uint64])
def test_region_moduli_of_one_scan_match_region_modulus(
    monkeypatch: pytest.MonkeyPatch, slab_cells: int, dtype: type[np.integer]
) -> None:
    # zone_moduli counts the voxels and the contact faces of all regions in one pass over
    # the label array, slab by slab (review finding: one pass per region before). Every
    # result must equal that of region_modulus, whatever the slabs, the label type, labels
    # that are not asked for (above and below the largest region asked for) and a region
    # with no voxel.
    monkeypatch.setattr(modulus, "_SLAB_CELLS", slab_cells)
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 8).grid
    rng = np.random.default_rng(1216)
    labels = np.where(grid.mask, rng.integers(0, 6, size=grid.shape), 0)
    labels[labels == 5] = 200  # above every region asked for
    labels = labels.astype(dtype)
    attribution = attribute_surface(grid, labels, solid.mesh.triangles_m)
    regions = (1, 2, 4, 7, 3)  # 7 has no voxel; 200 is not asked for

    results = modulus._region_moduli(grid, labels, regions, solid.mesh.triangles_m)

    expected = tuple(
        region_modulus(grid, labels, r, solid.mesh.triangles_m, attribution=attribution)
        for r in regions
    )
    assert results == expected
    assert results[3].voxel_count == 0
    assert all(r.contact_area_m2 > 0.0 for r in results if r.voxel_count)


@pytest.mark.parametrize(("dtype", "largest"), [(np.uint8, 255), (np.int8, 127)])
def test_region_moduli_of_labels_at_the_type_maximum(dtype: type[np.integer], largest: int) -> None:
    # A region at the largest value of the label type leaves no room for the extra bin of
    # the labels above it, so the labels are counted without clipping; the results must
    # still equal those of region_modulus.
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 8).grid
    rng = np.random.default_rng(1216)
    values = np.array([0, 1, 2, largest - 1, largest])
    labels = np.where(grid.mask, values[rng.integers(0, len(values), size=grid.shape)], 0)
    labels = labels.astype(dtype)
    attribution = attribute_surface(grid, labels, solid.mesh.triangles_m)
    regions = (largest, 1, largest - 1)  # 2 is not asked for

    results = modulus._region_moduli(grid, labels, regions, solid.mesh.triangles_m)

    expected = tuple(
        region_modulus(grid, labels, r, solid.mesh.triangles_m, attribution=attribution)
        for r in regions
    )
    assert results == expected
    assert all(r.voxel_count and r.contact_area_m2 > 0.0 for r in results)


def test_region_moduli_of_a_mask_and_of_no_region() -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 8).grid
    (whole,) = modulus._region_moduli(grid, grid.mask, [CASTING_REGION], solid.mesh.triangles_m)
    assert whole == region_modulus(grid, grid.mask, CASTING_REGION, solid.mesh.triangles_m)
    assert whole.contact_area_m2 == 0.0
    assert modulus._region_moduli(grid, grid.mask, [], solid.mesh.triangles_m) == ()
    for bad in (0, -1, True, 1.0):
        with pytest.raises(ValueError, match="region labels"):
            modulus._region_moduli(grid, grid.mask, [bad], solid.mesh.triangles_m)  # type: ignore[list-item]


def test_an_empty_region_warns() -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    result = region_modulus(grid, grid.mask.astype(int), 3, solid.mesh.triangles_m)
    assert result.modulus_m is None
    assert result.voxel_count == 0
    assert [w.quantity for w in result.warnings] == [MODULUS_VOLUME_QUANTITY]


def _huge_grid() -> VoxelGrid:
    """An 8 x 8 x 8 grid of 1e102 m cells, all inside the solid.

    The cell volume of 1e306 m^3 is finite, but 512 of them overflow float64.
    """
    return VoxelGrid(
        mask=np.ones((8, 8, 8), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(1e102,) * 3
    )


@pytest.mark.filterwarnings("error")
def test_a_region_volume_that_overflows_raises() -> None:
    """A region volume that overflows to inf raises, though the cell volume is finite (#1600).

    Without the check, ``volume_m3`` and the modulus ``V/A`` were inf, with no warning. The
    surface is a 1 m cube near the first voxel, so its area is finite and attributed to the
    region. The message is the one of :attr:`VoxelGrid.volume_m3` for the same voxels, for
    one region, for the whole casting and for several regions of one scan.
    """
    grid = _huge_grid()
    triangles_m = t0.cube(1.0).mesh.triangles_m
    with pytest.raises(ValueError, match="volume_m3 must be finite") as from_grid:
        _ = grid.volume_m3
    for compute in (
        lambda: region_modulus(grid, grid.mask, 1, triangles_m),
        lambda: casting_modulus(grid, triangles_m),
        lambda: modulus._region_moduli(grid, grid.mask, (1,), triangles_m),
    ):
        with pytest.raises(ValueError, match=r"^volume_m3 must be finite") as raised:
            compute()
        assert str(raised.value) == str(from_grid.value)


@pytest.mark.parametrize("spacing_m", [SIZE_M / 10, 1e100])
def test_a_region_volume_of_a_valid_grid_is_unchanged(spacing_m: float) -> None:
    """A valid grid gives the same region volume, bit for bit, as before the check."""
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    grid = VoxelGrid(mask=grid.mask, origin_m=grid.origin_m, spacing_m=(spacing_m,) * 3)
    labels = grid.mask.astype(int)
    labels[: grid.shape[0] // 2] *= 2
    for region in (1, 2):
        result = region_modulus(grid, labels, region, solid.mesh.triangles_m)
        assert result.voxel_count > 0
        assert result.volume_m3 == result.voxel_count * grid.voxel_volume_m3


def test_a_volume_beyond_the_modulus_tolerance_warns() -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    reference = solid.volume_m3 * (1.0 + 2.0 * MODULUS_VOLUME_DEVIATION_RTOL)
    result = casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=reference)
    assert result.modulus_m == pytest.approx(solid.modulus_m)
    assert [w.quantity for w in result.warnings] == [MODULUS_VOLUME_DEVIATION_QUANTITY]
    warning = result.warnings[0]
    assert warning.value == pytest.approx(result.volume_deviation)
    assert warning.valid_range is not None
    assert warning.valid_range.max == MODULUS_VOLUME_DEVIATION_RTOL
    assert "carries this error" in warning.message
    # Within the tolerance: no warning.
    within = casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=solid.volume_m3)
    assert not within.warnings


def test_the_modulus_tolerance_is_its_own_and_within_the_t0_criterion() -> None:
    # The error of a modulus counted in voxels equals the voxel volume deviation (module
    # docstring), so a grid without the warning meets the T0 acceptance criterion; the
    # fill-check tolerance is far looser and only says whether a wall is missing.
    assert MODULUS_VOLUME_DEVIATION_RTOL <= MODULUS_RTOL_T0
    assert MODULUS_VOLUME_DEVIATION_RTOL < VOLUME_DEVIATION_RTOL


EXPLICIT_SPACINGS_M = (0.02, SIZE_M / 6, 0.0125, 0.008, 0.00625, 0.005)
"""Explicit spacings of the modulus accuracy sweep, 20 mm (5 voxels across the 100 mm
solids, one across the 20 mm walls) to 5 mm; 16.67 mm is the review case (6 voxels across
the sphere). Test geometry, not a physical constant."""

IDENTITY_TOL = 1e-9
"""The modulus error and the voxel volume deviation differ only by the floating-point
summation of the cooling area (largest difference measured: 1.5e-11), as ``AREA_RTOL``. A
numerical tolerance, not a physical constant."""

MEASURED_DEVIATIONS = {
    ("sphere", SIZE_M / 6): 0.2051,
    ("cylinder", SIZE_M / 6): 0.1319,
    ("t_junction", 0.00625): 0.0851,
    ("x_junction", 0.00625): 0.2153,
}
"""Voxel volume deviations recorded in the module docstring of ``modulus.py`` (rounded to
0.01 %). Measurements, not physical constants."""

RECORDED_RTOL = 5e-4
"""Rounding of the recorded deviations (0.01 % of the value, with room). A numerical
tolerance, not a physical constant."""


@pytest.mark.parametrize("spacing_m", EXPLICIT_SPACINGS_M, ids=lambda h: f"h={h * 1e3:.4g}mm")
@pytest.mark.parametrize("solid", T0_SOLIDS, ids=lambda s: s.name)
def test_a_counted_modulus_carries_the_voxel_volume_error_and_warns_beyond_its_tolerance(
    solid: t0.T0Solid, spacing_m: float
) -> None:
    # Review on #56: at an explicit spacing a modulus counted in voxels carries the full voxel
    # volume error (the sphere at 6 voxels across: +20.5 %); beyond the modulus tolerance it
    # warns. The volume fractions have no such error at any of these spacings.
    mesh = solid.mesh
    grid = generate_voxel_grid(mesh, spacing_m).grid
    exact = casting_modulus(grid, mesh.triangles_m, reference_volume_m3=mesh.volume_m3)
    assert exact.modulus_m == pytest.approx(_exact_modulus_m(solid), rel=ZERO_ERROR_RTOL)
    assert exact.volume_deviation == pytest.approx(0.0, abs=ZERO_ERROR_RTOL)
    assert not exact.warnings
    result = _counted_modulus(grid, solid)
    assert result.modulus_m is not None
    assert result.unattributed_area_m2 == 0.0
    deviation = result.volume_deviation
    assert deviation is not None
    error = result.modulus_m / _exact_modulus_m(solid) - 1.0
    assert error == pytest.approx(deviation, abs=IDENTITY_TOL)
    quantities = [w.quantity for w in result.warnings]
    if abs(deviation) > MODULUS_VOLUME_DEVIATION_RTOL:
        assert quantities == [MODULUS_VOLUME_DEVIATION_QUANTITY, COUNTED_QUANTITY]
        assert result.warnings[0].value == pytest.approx(deviation)
    else:
        assert quantities == [COUNTED_QUANTITY]
    recorded = MEASURED_DEVIATIONS.get((solid.name, spacing_m))
    if recorded is not None:
        assert deviation == pytest.approx(recorded, rel=RECORDED_RTOL)
        assert MODULUS_VOLUME_DEVIATION_QUANTITY in quantities


def test_surface_far_from_every_region_is_unattributed_and_warns() -> None:
    # Only the half x < 0 is labeled: the surface of the other half has no labeled voxel
    # within one voxel, so it belongs to no region.
    solid, grid, labels, _ = _split_plate(0.0025)
    labels = np.where(labels == 1, 1, 0)
    result = region_modulus(grid, labels, 1, solid.mesh.triangles_m)
    assert result.unattributed_area_m2 > 0.4 * solid.area_m2
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY in {w.quantity for w in result.warnings}


def _plate_with_thin_flange(wall_m: float) -> SurfaceMesh:
    """An 80 mm block on a wide flange of thickness ``wall_m``."""
    mesh = t0.boxes_union_mesh(
        [((0.06, 0.06, 0.0), (0.14, 0.14, 0.08)), ((0.0, 0.0, 0.0), (0.2, 0.2, wall_m))]
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def test_a_wall_without_a_voxel_is_in_the_modulus_with_its_surface() -> None:
    # Issue #2528: the metal of a flange thinner than half a voxel was in V, and its surface was
    # not in A, so the modulus of the casting was more than 1.5 times too large.
    mesh = _plate_with_thin_flange(0.004)
    grid = generate_voxel_grid(mesh, 0.01).grid
    result = casting_modulus(grid, mesh, reference_volume_m3=mesh.volume_m3)
    exact = mesh.volume_m3 / mesh.area_m2
    assert result.volume_fallback is None
    assert result.modulus_m == pytest.approx(exact, rel=AREA_RTOL)
    assert result.unattributed_area_m2 == pytest.approx(0.0, abs=AREA_RTOL * mesh.area_m2)
    # The warning of the casting names no modulus for a riser: this one is an average.
    (warning,) = result.warnings
    assert warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY
    assert warning.value is None
    assert warning.message.startswith("size no riser from the modulus of the casting: ")
    # That of a zone names the modulus without the surface of the flange, before V/A.
    region = region_modulus(grid, grid.mask.astype(np.int32), 1, mesh, name="zone 1")
    assert region.modulus_m == result.modulus_m
    (warning,) = region.warnings
    far_m2 = attribute_surface(grid, grid.mask, mesh).far_area_by_label_m2[1]
    without_m = mesh.volume_m3 / (mesh.area_m2 - far_m2)
    assert without_m > 1.5 * exact
    assert warning.value == pytest.approx(without_m)
    assert warning.valid_range is not None
    assert warning.valid_range.max == region.modulus_m
    assert warning.message.startswith(
        f"size a riser for zone 1 from {format_significant(1e3 * without_m, 4)} mm or more, "
        f"not from its modulus V/A = {format_significant(1e3 * exact, 4)} mm: "
    )


def test_a_region_with_far_surface_alone_names_no_modulus_for_a_riser() -> None:
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    volumes = attribute_volume(grid, grid.mask, t0.cube(0.04).mesh)
    attribution = SurfaceAttribution(
        area_by_label_m2={},
        unattributed_area_m2=0.01,
        total_area_m2=0.01,
        far_area_by_label_m2={1: 0.01},
    )
    result = modulus._region_result(1, 64, 0.0, attribution, volumes, None)
    assert result.modulus_m == pytest.approx(0.04**3 / 0.01)
    (warning,) = result.warnings
    assert warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY
    assert warning.value is None
    assert warning.message.startswith("size no riser for region 1 from its modulus V/A = 6.4 mm")


@pytest.mark.parametrize(("far_m2", "warns"), [(0.0099, False), (0.0101, True)])
def test_a_little_far_surface_gives_no_warning(far_m2: float, warns: bool) -> None:
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    volumes = attribute_volume(grid, grid.mask, t0.cube(0.04).mesh)
    attribution = SurfaceAttribution(
        area_by_label_m2={1: 1.0 - far_m2},
        unattributed_area_m2=far_m2,
        total_area_m2=1.0,
        far_area_by_label_m2={1: far_m2},
    )
    result = modulus._region_result(1, 64, 0.0, attribution, volumes, None)
    assert result.cooling_area_m2 == pytest.approx(1.0)
    assert bool(result.warnings) is warns


def test_the_modulus_of_walls_thinner_than_a_voxel_is_that_of_the_model() -> None:
    # The T junction and the open housing with a boss of issue #2528: most of the surface is far
    # from every voxel.
    junction = t0.boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.2, 0.15, 0.02)), ((0.098, 0.0, 0.02), (0.102, 0.15, 0.1))]
    )
    housing = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.2, 0.15, 0.006)),
            ((0.0, 0.0, 0.0), (0.006, 0.15, 0.1)),
            ((0.194, 0.0, 0.0), (0.2, 0.15, 0.1)),
            ((0.0, 0.0, 0.0), (0.2, 0.006, 0.1)),
            ((0.0, 0.144, 0.0), (0.2, 0.15, 0.1)),
            ((0.075, 0.05, 0.006), (0.125, 0.1, 0.056)),
        ]
    )
    for solid, spacing_m, lost in ((junction, 0.01, 0.2), (housing, 0.015, 0.8)):
        mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
        grid = generate_voxel_grid(mesh, spacing_m).grid
        surface = attribute_surface(grid, grid.mask, mesh)
        assert surface.unattributed_area_m2 > lost * mesh.area_m2
        result = casting_modulus(grid, mesh)
        assert result.modulus_m == pytest.approx(mesh.volume_m3 / mesh.area_m2, rel=AREA_RTOL)


@pytest.mark.parametrize("shift_m", [0.02, -0.03])
def test_the_far_surface_of_a_shifted_model_stays_unattributed(shift_m: float) -> None:
    # The mesh inside the grid but not in its place: the volume is counted, and the far surface
    # must not make the modulus look right (#241, finding 7).
    mesh = _plate_with_thin_flange(0.004)
    grid = generate_voxel_grid(mesh, 0.01, padding_voxels=5).grid
    result = casting_modulus(grid, mesh.triangles_m + np.array([shift_m, 0.0, 0.0]))
    assert result.volume_fallback is VolumeFallback.OTHER_SOLID
    assert result.unattributed_area_m2 > 0.0
    quantities = {warning.quantity for warning in result.warnings}
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY in quantities
    assert MODULUS_UNRESOLVED_WALLS_QUANTITY not in quantities


def test_a_counted_volume_gives_no_interval_and_says_why() -> None:
    # V itself is not exact then, so V/(A + U) is no bound.
    mesh = _plate_with_thin_flange(0.004)
    grid = generate_voxel_grid(mesh, 0.01).grid
    for reason in VolumeFallback:
        volumes = count_volume(grid, grid.mask, reason)
        counted, surface = casting_modulus(grid, mesh, volumes=volumes).warnings
        assert counted.code is WarningCode.LOW_CONFIDENCE
        assert counted.quantity == MODULUS_VOLUME_COUNTED_QUANTITIES[reason]
        assert "counted in whole voxels" in counted.message
        assert "lies between" not in surface.message
        if reason is VolumeFallback.UNKNOWN_ORIENTATION:
            assert surface.quantity == MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY
            continue
        assert surface.quantity == MODULUS_UNATTRIBUTED_SURFACE_QUANTITY
        assert "may be too large" in surface.message
    undetermined = count_volume(grid, grid.mask, VolumeFallback.UNDETERMINED_CELLS)
    warnings = casting_modulus(grid, mesh, volumes=undetermined).warnings
    assert "join them into one in the CAD program" in warnings[0].message


def _bars_of_three_bodies() -> tuple[SurfaceMesh, float]:
    """A bar of 130 x 40 x 30 mm drawn as three bodies that overlap by 1 to 6 mm, and its volume."""
    parts = [
        t0.boxes_union_mesh([((low, 0.0, 0.0), (high, 0.04, 0.03))])
        for low, high in ((0.0, 0.06), (0.058, 0.064), (0.059, 0.13))
    ]
    first = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    vertices = np.vstack([part.vertices for part in parts])
    # Turned, so that no face lies along the grid.
    a, b = 0.5, 0.3
    about_z = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    about_x = np.array([[1, 0, 0], [0, np.cos(b), -np.sin(b)], [0, np.sin(b), np.cos(b)]])
    faces = np.vstack([part.faces + start for part, start in zip(parts, first, strict=True)])
    turned = vertices @ (about_x @ about_z).T
    return SurfaceMesh.from_arrays(turned, faces, merge_vertices=False), 0.13 * 0.04 * 0.03


def test_the_volume_of_overlapping_bodies_is_sampled_and_says_how_accurate_it_is() -> None:
    mesh, volume_m3 = _bars_of_three_bodies()
    coarse = casting_modulus(generate_voxel_grid(mesh, 0.013).grid, mesh)
    fine = casting_modulus(generate_voxel_grid(mesh, 0.002).grid, mesh)
    for result in (coarse, fine):
        assert result.volume_method is VolumeMethod.CUT_CELL_FRACTIONS
        error = abs(result.volume_m3 / volume_m3 - 1.0)
        assert error <= result.volume_uncertain_share + 1e-6
        assert result.to_provenance()["volume_uncertain_share"] == result.volume_uncertain_share
    assert fine.volume_uncertain_share < MODULUS_VOLUME_SAMPLED_TOLERANCE
    assert not is_volume_sampled(fine)
    assert coarse.volume_uncertain_share > MODULUS_VOLUME_SAMPLED_TOLERANCE
    assert is_volume_sampled(coarse)
    (warning,) = (w for w in coarse.warnings if w.quantity == MODULUS_VOLUME_SAMPLED_QUANTITY)
    assert warning.value == coarse.volume_uncertain_share
    assert "typically right within" in warning.message
    assert "join the bodies into one in the CAD program" in warning.message


def test_an_unknown_orientation_asks_for_a_repair_and_not_for_a_finer_spacing() -> None:
    # Issue #2571: the overlap of the bodies is empty at any spacing, and the modulus was called
    # too large although the missing metal makes it too small (8.0 instead of 12.4 mm at 4 mm).
    # A block with a riser that reaches its bottom, half the triangles of the block reversed.
    parts = [
        t0.boxes_union_mesh([(lower, upper)])
        for lower, upper in (
            ((0.0, 0.0, 0.0), (0.12, 0.08, 0.04)),
            ((0.03, 0.01, 0.0), (0.09, 0.07, 0.12)),
        )
    ]
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([parts[0].faces, parts[1].faces + len(parts[0].vertices)])
    clean = SurfaceMesh.from_arrays(vertices, faces)
    faces[: len(parts[0].faces) // 2] = faces[: len(parts[0].faces) // 2, ::-1]
    mesh = SurfaceMesh.from_arrays(vertices, faces)
    result = casting_modulus(generate_voxel_grid(mesh, 0.004).grid, mesh)
    assert result.volume_fallback is VolumeFallback.UNKNOWN_ORIENTATION
    quantities = [w.quantity for w in result.warnings]
    assert MODULUS_UNATTRIBUTED_SURFACE_QUANTITY not in quantities
    (warning,) = (
        w
        for w in result.warnings
        if w.quantity == MODULUS_UNATTRIBUTED_UNKNOWN_ORIENTATION_QUANTITY
    )
    assert "repair the orientation in CAD" in warning.message
    assert warning.value is not None
    assert warning.valid_range is not None
    assert warning.valid_range.max is not None
    assert warning.value > warning.valid_range.max
    assert "the modulus can be too large or too small" in warning.message
    assert "may be too large" not in warning.message
    assert "finer voxel spacing" not in warning.message
    exact = casting_modulus(generate_voxel_grid(clean, 0.004).grid, clean)
    assert exact.modulus_m is not None
    assert result.modulus_m is not None
    assert result.modulus_m < exact.modulus_m


def test_the_unattributed_surface_is_judged_for_every_region_by_itself() -> None:
    # 0.6 % of the casting surface is nothing for the large region, and 11 % for the small one.
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    volumes = attribute_volume(grid, grid.mask, t0.cube(0.04).mesh)
    attribution = SurfaceAttribution(
        area_by_label_m2={1: 0.05, 2: 0.944}, unattributed_area_m2=0.006, total_area_m2=1.0
    )
    small = modulus._region_result(1, 64, 0.0, attribution, volumes, None)
    large = modulus._region_result(
        2, 64, 0.0, attribution, replace(volumes, cells_by_label={2: 64.0}), None
    )
    (warning,) = small.warnings
    assert warning.quantity == MODULUS_UNATTRIBUTED_SURFACE_QUANTITY
    assert warning.value == pytest.approx(0.006 / 0.056)
    assert "up to 10.7% of the cooling surface of region 1" in warning.message
    assert large.warnings == ()


def test_surface_without_metal_is_no_reason_to_ask_for_a_finer_grid() -> None:
    # Without a modulus the shares are those of the casting surface: 0.06 of 1.0 m2 has no metal on
    # either side, and what is left of the 0.08 m2 is measured against the 0.94 m2 with metal.
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    volumes = attribute_volume(grid, grid.mask, t0.cube(0.04).mesh)
    attribution = SurfaceAttribution(
        area_by_label_m2={2: 0.92},
        unattributed_area_m2=0.08,
        total_area_m2=1.0,
        unattributed_without_metal_m2=0.06,
    )

    def values(attribution: SurfaceAttribution) -> dict[str | None, float | None]:
        warnings = modulus._unattributed_surface_warnings(
            "the casting", None, 0.0, attribution, volumes, True
        )
        return {warning.quantity: warning.value for warning in warnings}

    assert values(attribution) == {
        MODULUS_UNATTRIBUTED_SURFACE_QUANTITY: pytest.approx(0.02 / 0.94),
        MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY: pytest.approx(0.06),
    }
    # Each share is held against the tolerance on its own.
    small = replace(attribution, unattributed_area_m2=0.018, unattributed_without_metal_m2=0.009)
    assert values(small) == {}
    small = replace(attribution, unattributed_area_m2=0.029, unattributed_without_metal_m2=0.009)
    assert values(small) == {MODULUS_UNATTRIBUTED_SURFACE_QUANTITY: pytest.approx(0.02 / 0.991)}
    only = replace(attribution, unattributed_without_metal_m2=0.08)
    assert values(only) == {MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY: pytest.approx(0.08)}
    none = replace(attribution, unattributed_without_metal_m2=0.0)
    assert values(none) == {MODULUS_UNATTRIBUTED_SURFACE_QUANTITY: pytest.approx(0.08)}


def test_the_shares_of_a_region_are_those_of_its_own_cooling_surface() -> None:
    # 0.05 m2 are counted for the region and 0.006 m2 are missing, 0.004 m2 of them without metal:
    # 0.004 / 0.056 have no metal, and 0.002 / 0.052 can come back on a finer grid.
    grid = generate_voxel_grid(t0.cube(0.04).mesh, 0.01).grid
    volumes = attribute_volume(grid, grid.mask, t0.cube(0.04).mesh)
    attribution = SurfaceAttribution(
        area_by_label_m2={1: 0.05, 2: 0.944},
        unattributed_area_m2=0.006,
        total_area_m2=1.0,
        unattributed_without_metal_m2=0.004,
    )
    lost, bare = modulus._unattributed_surface_warnings(
        "region 1", 0.01, 0.05, attribution, volumes, True
    )
    assert lost.quantity == MODULUS_UNATTRIBUTED_SURFACE_QUANTITY
    assert lost.value == pytest.approx(0.002 / 0.052)
    assert "up to 3.8% of the cooling surface of region 1" in lost.message
    assert lost.message.endswith("; give a finer voxel spacing")
    assert bare.quantity == MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY
    assert bare.value == pytest.approx(0.004 / 0.056)
    assert "up to 7.1% of the cooling surface of region 1" in bare.message
    for warning in (lost, bare):
        assert warning.valid_range is not None
        assert (warning.valid_range.min, warning.valid_range.max) == (0.0, 0.01)
    (lost, _) = modulus._unattributed_surface_warnings(
        "region 1", 0.01, 0.05, attribution, volumes, False
    )
    assert "give a finer voxel spacing" not in lost.message
    (_, bare) = modulus._unattributed_surface_warnings(
        "the casting",
        None,
        0.0,
        replace(
            attribution,
            area_by_label_m2={1: 0.05, 2: 0.89},
            unattributed_area_m2=0.06,
            unattributed_without_metal_m2=0.03,
        ),
        volumes,
        True,
    )
    assert "3.0% of the casting surface" in bare.message


def test_the_warnings_name_the_casting_and_not_a_region() -> None:
    # Issue #2641: zone 1 of the casting has the same label as the casting.
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    wrong_m3 = 2.0 * solid.volume_m3
    whole = casting_modulus(grid, solid.mesh, reference_volume_m3=wrong_m3)
    (warning,) = whole.warnings
    assert "the voxel volume of the casting differs" in warning.message
    region = region_modulus(grid, grid.mask, 1, solid.mesh, reference_volume_m3=wrong_m3)
    assert "the voxel volume of region 1 differs" in region.warnings[0].message
    empty = replace(grid, mask=np.zeros_like(grid.mask))
    messages = [w.message for w in casting_modulus(empty, solid.mesh).warnings]
    assert "the casting has no voxel; its modulus is undefined" in messages


def test_provenance_is_json() -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    result = casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=solid.volume_m3)
    record = json.loads(json.dumps(result.to_provenance()))
    assert record["modulus_m"] == pytest.approx(SIZE_M / 6)
    assert record["volume_deviation"] == pytest.approx(0.0, abs=1e-12)
    assert record["volume_method"] == "cut_cell_fractions"
    assert record["volume_fallback"] is None
    assert record["warnings"] == []


def test_provenance_records_the_warnings() -> None:
    # Review #241 finding 9: the provenance dropped the rule-11 warnings.
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    reference = solid.volume_m3 * (1.0 + 2.0 * MODULUS_VOLUME_DEVIATION_RTOL)
    result = casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=reference)
    (warning,) = result.warnings
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    assert record["warnings"] == [
        {
            "code": warning.code.value,
            "quantity": MODULUS_VOLUME_DEVIATION_QUANTITY,
            "value": warning.value,
            "message": warning.message,
        }
    ]


MISPLACED_MESHES = {
    "millimeters": lambda triangles: triangles * 1000.0,
    "shifted_five_grid_lengths": lambda triangles: triangles + 5.0 * SIZE_M,
}
"""Surface meshes that do not match the grid of the 100 mm cube: another unit, a shift."""


@pytest.mark.parametrize("name", sorted(MISPLACED_MESHES))
def test_a_mesh_outside_the_grid_is_unattributed_and_warns(name: str) -> None:
    # Review #241 finding 7: sample points far outside the grid were clipped into the
    # border voxels, so a mesh in millimeters gave a cooling area of 60000 m2 and a mesh
    # shifted by 0.5 m the full modulus, both without a warning.
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    result = casting_modulus(grid, MISPLACED_MESHES[name](solid.mesh.triangles_m))
    assert result.modulus_m is None
    assert result.cooling_area_m2 == 0.0
    assert result.surface_area_m2 > 0.0
    assert result.unattributed_area_m2 == pytest.approx(result.surface_area_m2, rel=AREA_RTOL)
    assert {w.quantity for w in result.warnings} == {
        MODULUS_SURFACE_QUANTITY,
        MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OTHER_SOLID],
    }


@pytest.mark.parametrize("fraction", [0.5, 0.999])
def test_surface_within_one_cell_beyond_the_grid_is_attributed(fraction: float) -> None:
    # A face up to one voxel edge beyond the grid border still belongs to the border
    # voxels: the 100 mm cube shifted along x by a fraction of a voxel.
    solid = t0.cube(SIZE_M)
    h = SIZE_M / 10
    grid = generate_voxel_grid(solid.mesh, h).grid
    shifted = solid.mesh.triangles_m + np.array([fraction * h, 0.0, 0.0])
    result = casting_modulus(grid, shifted)
    assert result.unattributed_area_m2 == 0.0
    assert result.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    assert not result.warnings


@pytest.mark.parametrize("region", [1.5, 1.0, True, "1"])
def test_a_region_that_is_not_an_integer_is_rejected(region: object) -> None:
    # Review #241 finding 10: region 1.5 was accepted and reported as an empty region.
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    with pytest.raises(ValueError, match="integers"):
        region_modulus(grid, grid.mask, region, solid.mesh.triangles_m)  # type: ignore[arg-type]
    result = region_modulus(grid, grid.mask, np.int32(1), solid.mesh.triangles_m)  # type: ignore[arg-type]
    assert type(result.region) is int
    assert result.region == 1


@pytest.mark.parametrize(
    ("labels", "region", "match"),
    [
        ("wrong_shape", 1, "shape"),
        ("outside", 1, "inside the solid"),
        ("negative", 1, "negative"),
        ("float", 1, "integers"),
        ("mask", 0, "positive"),
    ],
)
def test_invalid_input_is_rejected(labels: str, region: int, match: str) -> None:
    solid = t0.cube(SIZE_M)
    grid = generate_voxel_grid(solid.mesh, SIZE_M / 10).grid
    arrays = {
        "wrong_shape": np.ones((2, 2, 2), dtype=int),
        "outside": np.ones(grid.shape, dtype=int),
        "negative": -grid.mask.astype(int),
        "float": grid.mask.astype(float),
        "mask": grid.mask,
    }
    with pytest.raises(ValueError, match=match):
        region_modulus(grid, arrays[labels], region, solid.mesh.triangles_m)
    with pytest.raises(ValueError, match="shape"):
        casting_modulus(grid, np.zeros((4, 3)))
    with pytest.raises(ValueError, match="reference volume"):
        casting_modulus(grid, solid.mesh.triangles_m, reference_volume_m3=0.0)


# -- Option 2 of ADR 0005: the shape factor, for comparison only -----------------------


def test_shape_factors_are_the_v_over_a_ratios_of_the_ideal_solids() -> None:
    radius = 0.01
    assert shape_factor_modulus_m(radius, "plate") == radius
    assert shape_factor_modulus_m(radius, "cylinder") == radius / 2
    assert shape_factor_modulus_m(radius, "sphere") == pytest.approx(radius / 3)
    assert SHAPE_FACTORS == {"plate": 1, "cylinder": 2, "sphere": 3}
    # The analytic V/A of the T0 solids approaches r / k as they approach the ideal ones:
    # a sphere exactly; a plate of thickness 2 r and side L as r / (1 + 4 r / L); a
    # cylinder of height H as (r / 2) / (1 + r / H).
    sphere = t0.sphere(radius)
    assert sphere.modulus_m == pytest.approx(shape_factor_modulus_m(radius, "sphere"))
    side = 1000 * radius
    plate = t0.plate(2 * radius, side, side)
    assert plate.modulus_m == pytest.approx(
        shape_factor_modulus_m(radius, "plate") / (1 + 4 * radius / side)
    )
    height = 1000 * radius
    cylinder = t0.cylinder(radius, height)
    assert cylinder.modulus_m == pytest.approx(
        shape_factor_modulus_m(radius, "cylinder") / (1 + radius / height)
    )


def test_shape_factor_is_only_a_comparison_for_a_finite_plate() -> None:
    # The T0 plate is finite: r / 1 overestimates its V/A, which the reported modulus
    # (option 1) matches; this is why option 2 is a comparison only.
    solid = t0.plate(WALL_M, SIZE_M, SIZE_M)
    grid = generate_voxel_grid(solid.mesh).grid
    result = casting_modulus(grid, solid.mesh.triangles_m)
    assert result.modulus_m == pytest.approx(_exact_modulus_m(solid), rel=1e-9)
    assert result.modulus_m is not None
    assert solid.inscribed_radius_m is not None
    comparison = shape_factor_modulus_m(solid.inscribed_radius_m, "plate")
    assert comparison > 1.3 * result.modulus_m


def test_shape_factor_rejects_invalid_input() -> None:
    with pytest.raises(ValueError, match="inscribed radius"):
        shape_factor_modulus_m(-1.0, "plate")
    with pytest.raises(ValueError, match="unknown shape"):
        shape_factor_modulus_m(1.0, "cube")  # type: ignore[arg-type]


def _grid_of(inside: int) -> VoxelGrid:
    mask = np.zeros((4, 4, 4), dtype=bool)
    mask.reshape(-1)[:inside] = True
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.003, 0.005, 0.007))


def test_the_reference_volume_takes_off_the_overlap_the_grid_counts() -> None:
    # 20 voxels inside, 5 of them in two bodies: stacked 25 (issue #1941).
    grid = _grid_of(20)
    cell_m3 = grid.voxel_volume_m3
    stacked_m3 = 25 * cell_m3
    exact = union_reference_volume_m3(25 * cell_m3, stacked_m3, grid)
    assert exact == pytest.approx(grid.volume_m3)
    # Bodies of 23 cells filled with 25: the 2 cells are the error of the 18 of the union.
    reference = union_reference_volume_m3(23 * cell_m3, stacked_m3, grid)
    assert grid.volume_m3 / reference - 1.0 == pytest.approx(2 / 18)


def test_the_reference_volume_without_an_overlap_is_the_enclosed_volume_itself() -> None:
    grid = _grid_of(20)
    enclosed_m3 = 1.23456789e-6
    # One rounding step off the voxel volume is no overlap.
    for stacked_m3 in (grid.volume_m3, math.nextafter(grid.volume_m3, 1.0)):
        assert union_reference_volume_m3(enclosed_m3, stacked_m3, grid) == enclosed_m3


def test_more_overlap_on_the_grid_than_body_volume_gives_no_positive_reference() -> None:
    grid = _grid_of(20)
    cell_m3 = grid.voxel_volume_m3
    volume_m3 = union_reference_volume_m3(15 * cell_m3, 40 * cell_m3, grid)
    assert volume_m3 == pytest.approx(-5 * cell_m3)
    warning = reference_volume_warning(subject="the modulus", reason="why", value_m3=volume_m3)
    assert warning.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY
    assert warning.value == volume_m3
    assert warning.valid_range is not None
    assert not warning.valid_range.contains(volume_m3)
    assert warning.message.startswith("the modulus cannot be checked: why, so the voxel volume")
