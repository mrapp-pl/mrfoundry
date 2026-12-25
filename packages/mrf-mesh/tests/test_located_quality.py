"""The fill check and the resolution check located on the surface triangles (issue #1147).

The Mesh step (ADR 0021, draft) colors the places where the grid is too coarse: surface with
no inside voxel nearby (a thin wall lost), surface with no outside voxel nearby (a gap
closed) and surface on sections with fewer voxels across than required. These are the
surface, gap and thin-section measures of :mod:`mrfoundry.mesh.fill_check`, attributed to the
triangle each surface sample lies on. The solids are fictitious, built from boxes.
"""

import dataclasses
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.geometry.shells import ShellStructure, find_shells
from mrfoundry.mesh import (
    MIN_VOXELS_ACROSS_WALL,
    GeneratedVoxelGrid,
    LocatedFillCheck,
    generate_voxel_grid,
    locate_grid_quality,
)
from mrfoundry.mesh.fill_check import check_fill, locate_fill_check

BLOCK_M = 0.2
"""Edge of the block that carries the fin."""
FIN_X_M = 0.1071
"""Position of the fin on the block (off the voxel planes)."""
FIN_M = 0.005
"""Thickness of the fin."""
FIN_HEIGHT_M = 0.15
"""Height of the fin above the block."""

ARM_M = 0.03
"""Thickness of each arm of the C section and of each flange of the web solid."""
SIZE_M = 0.08
"""Length and width of the arms and flanges."""
BACK_WALL_M = 0.02
"""Thickness of the back wall of the C section."""
SLOT_M = 0.004
"""Width of the slot between the arms of the C section."""

WEB_M = 0.008
"""Thickness of the web between the flanges."""
WEB_HEIGHT_M = 0.012
"""Height of the web between the flanges."""

# Distance within which a triangle centroid counts as lying on a plane of the solid: far
# below any dimension of the solids, far above rounding.
_ON_PLANE_M = 1e-9


def _mesh(boxes: list[t0.Box]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _block_with_fin() -> SurfaceMesh:
    """A 200 mm cube with a 5 mm thick, 150 mm tall fin on top."""
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (BLOCK_M, BLOCK_M, BLOCK_M)),
            ((FIN_X_M, 0.0, BLOCK_M), (FIN_X_M + FIN_M, BLOCK_M, BLOCK_M + FIN_HEIGHT_M)),
        ]
    )


def _c_section() -> SurfaceMesh:
    """Two 80 x 80 x 30 mm arms joined by a 20 mm back wall, 4 mm apart in z."""
    top = ARM_M + SLOT_M
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (SIZE_M, SIZE_M, ARM_M)),
            ((0.0, 0.0, top), (SIZE_M, SIZE_M, top + ARM_M)),
            ((0.0, 0.0, 0.0), (BACK_WALL_M, SIZE_M, top + ARM_M)),
        ]
    )


def _web() -> SurfaceMesh:
    """Two 80 x 80 x 30 mm flanges joined by an 8 mm web, 12 mm tall."""
    x0 = (SIZE_M - WEB_M) / 2.0
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (SIZE_M, SIZE_M, ARM_M)),
            ((x0, 0.0, ARM_M), (x0 + WEB_M, SIZE_M, ARM_M + WEB_HEIGHT_M)),
            ((0.0, 0.0, ARM_M + WEB_HEIGHT_M), (SIZE_M, SIZE_M, 2.0 * ARM_M + WEB_HEIGHT_M)),
        ]
    )


def _overlapping_bodies() -> SurfaceMesh:
    """Two separate 100 mm box bodies overlapping by 50 mm, in one mesh."""
    parts = [
        t0.boxes_union_mesh([box])
        for box in [((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.05, 0.0, 0.0), (0.15, 0.1, 0.1))]
    ]
    return SurfaceMesh.from_arrays(
        np.vstack([p.vertices for p in parts]),
        np.vstack([parts[0].faces, parts[1].faces + len(parts[0].vertices)]),
        merge_vertices=False,
    )


def _subdivided(mesh: SurfaceMesh, times: int) -> SurfaceMesh:
    """The same solid with every triangle split into four at its edge midpoints, ``times``
    times over (a finely tessellated model with the same shape)."""
    triangles = mesh.triangles_m
    for _ in range(times):
        a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
        ab, bc, ca = (a + b) / 2.0, (b + c) / 2.0, (c + a) / 2.0
        triangles = np.concatenate(
            [
                np.stack([a, ab, ca], axis=1),
                np.stack([ab, b, bc], axis=1),
                np.stack([ca, bc, c], axis=1),
                np.stack([ab, bc, ca], axis=1),
            ]
        )
    faces = np.arange(3 * len(triangles)).reshape(-1, 3)
    return SurfaceMesh.from_arrays(triangles.reshape(-1, 3), faces)


def _centroids(mesh: SurfaceMesh) -> np.ndarray:
    centroids: np.ndarray = mesh.triangles_m.mean(axis=1)
    return centroids


def test_one_sample_is_enough_for_a_flag() -> None:
    counts = np.array([0, 1, 2])
    located = LocatedFillCheck(counts, counts, counts, 0.01, counts, counts)
    for flags in (
        located.sampled,
        located.unresolved_surface,
        located.unresolved_gap,
        located.thin_section_sampled,
        located.thin_section,
    ):
        assert flags is not None
        assert flags.tolist() == [False, True, True]


def _assert_agrees(located: LocatedFillCheck, generated: GeneratedVoxelGrid) -> None:
    """The located measures sum to the shares of the fill check of the generator."""
    fill = generated.fill_check
    assert fill is not None
    assert located.unresolved_surface_fraction == fill.unresolved_surface_fraction
    assert located.unresolved_gap_fraction == fill.unresolved_gap_fraction
    assert located.thin_section_m == fill.thin_section_m
    assert located.thin_section_fraction == fill.thin_section_fraction
    # Every flagged triangle carries the samples that flag it.
    assert np.all(located.unresolved_surface_samples <= located.samples)
    assert np.all(located.unresolved_gap_samples <= located.samples)
    assert np.array_equal(located.unresolved_surface, located.unresolved_surface_samples > 0)
    assert np.array_equal(located.unresolved_gap, located.unresolved_gap_samples > 0)
    # A flag is only ever set where the measure has a sample.
    assert np.array_equal(located.sampled, located.samples > 0)
    assert not (located.unresolved_surface & ~located.sampled).any()
    assert not (located.unresolved_gap & ~located.sampled).any()
    if located.thin_section_samples is not None:
        assert located.thin_section_hits is not None
        assert located.thin_section is not None
        assert located.thin_section_sampled is not None
        assert np.all(located.thin_section_hits <= located.thin_section_samples)
        assert np.array_equal(located.thin_section, located.thin_section_hits > 0)
        assert np.array_equal(located.thin_section_sampled, located.thin_section_samples > 0)
        assert not (located.thin_section & ~located.thin_section_sampled).any()
    else:
        assert located.thin_section_sampled is None


CASES = [
    pytest.param(_block_with_fin, 0.025, id="lost-fin"),
    pytest.param(_c_section, 0.008, id="closed-slot"),
    pytest.param(_web, 0.004, id="thin-web"),
    pytest.param(lambda: _mesh([((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))]), 0.01, id="cube"),
    pytest.param(_overlapping_bodies, 0.005, id="overlapping-bodies"),
]


@pytest.mark.parametrize(("solid", "spacing_m"), CASES)
def test_the_located_measures_sum_to_the_fill_check(
    solid: Callable[[], SurfaceMesh], spacing_m: float
) -> None:
    mesh = solid()
    generated = generate_voxel_grid(mesh, spacing_m)
    located = locate_grid_quality(mesh, generated)
    n = len(mesh.faces)
    for flags in (located.unresolved_surface, located.unresolved_gap, located.thin_section):
        assert flags is not None
        assert flags.shape == (n,)
        assert flags.dtype == np.bool_
    _assert_agrees(located, generated)


def test_the_located_measures_sum_to_the_fill_check_of_the_automatic_grid() -> None:
    mesh = _web()
    generated = generate_voxel_grid(mesh)
    assert generated.spacing_mode == "auto"
    _assert_agrees(locate_grid_quality(mesh, generated), generated)


def test_a_lost_fin_is_flagged_on_the_fin_only() -> None:
    mesh = _block_with_fin()
    generated = generate_voxel_grid(mesh, 0.025)
    fill = generated.fill_check
    assert fill is not None
    assert not fill.surface_resolved
    located = locate_grid_quality(mesh, generated)
    on_fin = _centroids(mesh)[:, 2] > BLOCK_M + _ON_PLANE_M
    assert located.unresolved_surface.any()
    assert not (located.unresolved_surface & ~on_fin).any()
    assert not located.unresolved_gap.any()


def test_a_closed_slot_is_flagged_on_the_slot_faces_only() -> None:
    mesh = _c_section()
    generated = generate_voxel_grid(mesh, 0.008)
    fill = generated.fill_check
    assert fill is not None
    assert not fill.gaps_resolved
    located = locate_grid_quality(mesh, generated)
    z = _centroids(mesh)[:, 2]
    in_slot = (z > ARM_M - _ON_PLANE_M) & (z < ARM_M + SLOT_M + _ON_PLANE_M)
    assert located.unresolved_gap.any()
    assert not (located.unresolved_gap & ~in_slot).any()
    assert not located.unresolved_surface.any()


def test_a_thin_web_is_flagged_on_the_web_only() -> None:
    mesh = _web()
    generated = generate_voxel_grid(mesh, 0.004)
    fill = generated.fill_check
    assert fill is not None
    assert fill.resolved
    assert not fill.sections_resolved
    located = locate_grid_quality(mesh, generated)
    assert located.thin_section_m == pytest.approx(MIN_VOXELS_ACROSS_WALL * 0.004)
    assert located.thin_section is not None
    z = _centroids(mesh)[:, 2]
    on_web = (z > ARM_M + _ON_PLANE_M) & (z < ARM_M + WEB_HEIGHT_M - _ON_PLANE_M)
    assert located.thin_section.any()
    assert not (located.thin_section & ~on_web).any()
    assert not located.unresolved_surface.any()
    assert not located.unresolved_gap.any()


def test_a_resolved_solid_is_flagged_nowhere() -> None:
    mesh = _mesh([((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))])
    generated = generate_voxel_grid(mesh, 0.01)
    assert not generated.warnings
    located = locate_grid_quality(mesh, generated)
    assert located.thin_section is not None
    assert not located.unresolved_surface.any()
    assert not located.unresolved_gap.any()
    assert not located.thin_section.any()
    assert located.samples.sum() > 0


def test_a_given_thickness_locates_no_thin_sections() -> None:
    # As in the fill check, a given wall is the thinnest relevant one.
    mesh = _web()
    generated = generate_voxel_grid(mesh, thinnest_wall_m=0.03)
    located = locate_grid_quality(mesh, generated)
    assert located.thin_section_m is None
    assert located.thin_section is None
    assert located.thin_section_samples is None
    assert located.thin_section_hits is None
    assert located.thin_section_fraction is None
    _assert_agrees(located, generated)


def test_locate_fill_check_agrees_with_check_fill() -> None:
    mesh = _web()
    generated = generate_voxel_grid(mesh, 0.004)
    triangles = mesh.triangles_m
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    inward = -normals / np.linalg.norm(normals, axis=1)[:, None]
    threshold = MIN_VOXELS_ACROSS_WALL * generated.grid.max_spacing_m
    check = check_fill(
        generated.grid,
        triangles,
        mesh.volume_m3,
        inward_normals=inward,
        thin_section_m=threshold,
    )
    located = locate_fill_check(
        generated.grid, triangles, inward_normals=inward, thin_section_m=threshold
    )
    assert located.unresolved_surface_fraction == check.unresolved_surface_fraction
    assert located.unresolved_gap_fraction == check.unresolved_gap_fraction
    assert located.thin_section_fraction == check.thin_section_fraction
    # Without the material side the thin-section measure is not taken.
    unaware = locate_fill_check(generated.grid, triangles, thin_section_m=threshold)
    assert unaware.thin_section is None
    assert unaware.thin_section_m is None


@pytest.mark.parametrize("thin_section_m", [0.0, -1.0, float("nan"), float("inf")])
def test_locate_fill_check_rejects_a_bad_threshold(thin_section_m: float) -> None:
    mesh = _web()
    grid = generate_voxel_grid(mesh, 0.004).grid
    with pytest.raises(ValueError, match="thin_section_m"):
        locate_fill_check(grid, mesh.triangles_m, thin_section_m=thin_section_m)


def test_a_finely_tessellated_model_leaves_triangles_without_a_sample() -> None:
    # The measures sample the surface at the density of the fill check, which follows the
    # area and the voxel face, not the triangle count. On a finely tessellated model many
    # triangles carry no sample: their flags are False for want of evidence, which only
    # `sampled` (and `thin_section_sampled`) tell apart from a checked, resolved place.
    coarse = _block_with_fin()
    mesh = _subdivided(coarse, 4)
    assert len(mesh.faces) == 256 * len(coarse.faces)
    generated = generate_voxel_grid(mesh, 0.025)
    located = locate_grid_quality(mesh, generated)
    _assert_agrees(located, generated)
    on_fin = _centroids(mesh)[:, 2] > BLOCK_M + _ON_PLANE_M
    assert located.unresolved_surface.any()
    assert not (located.unresolved_surface & ~on_fin).any()
    # Some fin triangles have no sample, so no flag, although the fin is lost.
    assert (on_fin & ~located.sampled).any()
    assert located.thin_section_sampled is not None
    assert (~located.thin_section_sampled).sum() > (~located.sampled).sum()
    # The coarse model gets a sample on every triangle.
    coarse_located = locate_grid_quality(coarse, generate_voxel_grid(coarse, 0.025))
    assert coarse_located.sampled.all()


def test_the_located_check_compares_by_identity() -> None:
    # NumPy fields: an element-wise == would raise on the truth value of an array.
    mesh = _mesh([((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))])
    generated = generate_voxel_grid(mesh, 0.01)
    located = locate_grid_quality(mesh, generated)
    assert located == located
    assert located != locate_grid_quality(mesh, generated)


def test_a_mesh_outside_the_grid_is_rejected() -> None:
    # The grid of another mesh: the located counts would mean nothing.
    mesh = _mesh([((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))])
    generated = generate_voxel_grid(mesh, 0.01)
    moved = _mesh([((0.05, 0.0, 0.0), (0.15, 0.1, 0.1))])
    with pytest.raises(ValueError, match="grid"):
        locate_grid_quality(moved, generated)


@pytest.mark.parametrize(
    ("spacing_m", "thinnest_wall_m"),
    [
        pytest.param(0.004, None, id="estimated"),
        pytest.param(None, 0.03, id="given"),
    ],
)
def test_a_grid_without_a_fill_check_takes_the_threshold_of_the_generator(
    spacing_m: float | None, thinnest_wall_m: float | None
) -> None:
    # A GeneratedVoxelGrid built by hand (fill_check defaults to None): the thin-section
    # threshold is the one the generator gives its fill check, from the same fields.
    mesh = _web()
    generated = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=thinnest_wall_m)
    fill = generated.fill_check
    assert fill is not None
    without = dataclasses.replace(generated, fill_check=None)
    located = locate_grid_quality(mesh, without)
    assert located.thin_section_m == fill.thin_section_m
    if spacing_m is not None:
        assert located.thin_section_m == pytest.approx(MIN_VOXELS_ACROSS_WALL * spacing_m)
    else:
        assert located.thin_section_m is None
    _assert_agrees(located, generated)


def _assert_same_located(located: LocatedFillCheck, expected: LocatedFillCheck) -> None:
    """Every field of ``located`` equals (array-equal) that of ``expected``."""
    for field in dataclasses.fields(LocatedFillCheck):
        value, reference = getattr(located, field.name), getattr(expected, field.name)
        if reference is None or isinstance(reference, float):
            assert value == reference, field.name
        else:
            assert value is not None, field.name
            assert value.dtype == reference.dtype, field.name
            assert np.array_equal(value, reference), field.name


LOCATED_CASES = [
    *CASES,
    pytest.param(_web, None, id="automatic-grid"),
    pytest.param(lambda: _subdivided(_block_with_fin(), 4), 0.025, id="finely-tessellated"),
]


@pytest.mark.parametrize(("solid", "spacing_m"), LOCATED_CASES)
def test_the_generator_locates_the_fill_check_as_locate_grid_quality_does(
    solid: Callable[[], SurfaceMesh], spacing_m: float | None
) -> None:
    # Issue #1433: the located check from the fill source the generator already built.
    mesh = solid()
    generated = generate_voxel_grid(mesh, spacing_m, locate_quality=True)
    assert generated.located_fill_check is not None
    _assert_same_located(generated.located_fill_check, locate_grid_quality(mesh, generated))
    _assert_agrees(generated.located_fill_check, generated)


def test_the_generator_locates_no_thin_sections_for_a_given_thickness() -> None:
    mesh = _web()
    generated = generate_voxel_grid(mesh, thinnest_wall_m=0.03, locate_quality=True)
    located = generated.located_fill_check
    assert located is not None
    assert located.thin_section_m is None
    _assert_same_located(located, locate_grid_quality(mesh, generated))


@pytest.mark.parametrize(("solid", "spacing_m"), LOCATED_CASES)
def test_locating_leaves_the_generated_grid_unchanged(
    solid: Callable[[], SurfaceMesh], spacing_m: float | None
) -> None:
    mesh = solid()
    default = generate_voxel_grid(mesh, spacing_m)
    located = generate_voxel_grid(mesh, spacing_m, locate_quality=True)
    assert default.located_fill_check is None
    assert located.to_provenance() == default.to_provenance()
    assert np.array_equal(located.grid.mask, default.grid.mask)
    assert located.warnings == default.warnings
    assert dataclasses.replace(located, located_fill_check=None) == default


def test_the_generator_searches_the_shells_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # locate_grid_quality builds the fill source again, shell search included; the
    # generator locates the check on the fill source it already built.
    calls: list[SurfaceMesh] = []

    def counting(mesh: SurfaceMesh) -> ShellStructure:
        calls.append(mesh)
        return find_shells(mesh)

    monkeypatch.setattr("mrfoundry.mesh.generate.find_shells", counting)
    mesh = _overlapping_bodies()
    generated = generate_voxel_grid(mesh, 0.005, locate_quality=True)
    assert generated.located_fill_check is not None
    assert len(calls) == 1
    locate_grid_quality(mesh, generated)
    assert len(calls) == 2


def test_the_located_check_takes_no_part_in_equality_hash_or_repr() -> None:
    # The located check is not part of the provenance: two results of the same call
    # compare, hash and print as the grid alone does.
    mesh = _web()
    default = generate_voxel_grid(mesh, 0.01)
    first = generate_voxel_grid(mesh, 0.01, locate_quality=True)
    second = generate_voxel_grid(mesh, 0.01, locate_quality=True)
    assert first == second == default
    assert hash(first) == hash(second) == hash(default)
    assert repr(first) == repr(default)


def _binary_stl(triangles: np.ndarray) -> bytes:
    """A binary STL of the given triangles, written by hand so a record may be all zero."""
    records = np.zeros(
        len(triangles),
        dtype=np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attr", "<u2")]),
    )
    records["corners"] = triangles
    return bytes(80) + len(triangles).to_bytes(4, "little") + records.tobytes()


def test_a_cube_read_with_a_zero_stl_record_fits_in_its_grid(tmp_path: Path) -> None:
    # Issue #1607: the corner of the dropped all-zero record stayed in the mesh, so the
    # bounds reached the origin and the mesh did not fit in the grid generated from it.
    cube_mm = trimesh.creation.box(bounds=[[495.0] * 3, [505.0] * 3])
    path = tmp_path / "cube_with_zero_record.stl"
    path.write_bytes(_binary_stl(np.concatenate([cube_mm.triangles, np.zeros((1, 3, 3))])))
    mesh = StlReader().read(path, "mm").mesh

    located = locate_grid_quality(mesh, generate_voxel_grid(mesh, spacing_m=0.001))

    assert len(located.samples) == len(mesh.faces)
    assert int(located.unresolved_surface_samples.sum()) == 0
