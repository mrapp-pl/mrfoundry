"""Tests of the casting and mold domain with material IDs (ADR 0014).

Every expected number is worked out by hand from the geometry of the bodies (volumes, faces,
projected areas) or follows from conservation of cells. All materials are fictitious: they
are names only, without a single property.
"""

import dataclasses
import json
import math
import tracemalloc
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.core import materials as core_materials
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    CellLimitError,
    DomainBody,
    GeneratedMaterialDomain,
    GridLayout,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    NegativeMaterialError,
    OpenSurfaceError,
    OpenTop,
    PlanePlacement,
    ReferencePlane,
    VoxelGrid,
    fitting_spacing_m,
    generate_material_domain,
    generate_voxel_grid,
    material_domain,
    surface_attribution,
)
from mrfoundry.mesh.fill_check import THIN_SECTION_QUANTITY, UNRESOLVED_SURFACE_QUANTITY
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
from mrfoundry.project import ProvenanceStep

CASTING = MaterialCategory.CASTING
RISER = MaterialCategory.RISER
GATING = MaterialCategory.GATING
SAND = MaterialCategory.SAND
CHILL = MaterialCategory.CHILL
SLEEVE = MaterialCategory.SLEEVE

ALLOY = "fictitious_alloy"
FILLING_SAND = "fictitious_sand"
OTHER_SAND = "fictitious_core_sand"
CHILL_METAL = "fictitious_chill"
SLEEVE_STUFF = "fictitious_sleeve"

H = 0.005
"""Cell edge of the box tests in meters. All boxes are given in cells of this edge."""

Triple = tuple[float, float, float]


def _box(low: Triple, high: Triple, h: float = H) -> SurfaceMesh:
    mesh = trimesh.creation.box(bounds=[np.array(low) * h, np.array(high) * h])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _lattice(spacing_m: ArrayLike = H) -> GridLayout:
    """Cell faces at whole multiples of the spacing; only the lattice counts."""
    x, y, z = np.broadcast_to(np.asarray(spacing_m, dtype=float), (3,)).tolist()
    return GridLayout((0.0, 0.0, 0.0), (x, y, z), (1, 1, 1), Alignment(), 0)


def _body(
    name: str, category: MaterialCategory, mesh: SurfaceMesh, material: str = ALLOY
) -> DomainBody:
    return DomainBody(name, category, material, mesh)


def _domain(
    *bodies: DomainBody, sand_cells: float = 4, lattice: VoxelGrid | GridLayout | None = None
) -> GeneratedMaterialDomain:
    return generate_material_domain(
        bodies,
        _lattice() if lattice is None else lattice,
        sand_thickness_m=sand_cells * H,
        sand_material=FILLING_SAND,
    )


def _cells(result: GeneratedMaterialDomain, category: MaterialCategory, material: str) -> int:
    domain = result.domain
    return domain.cells_of(domain.table.material_id(category, material))


def _quantities(result: GeneratedMaterialDomain) -> list[str]:
    return [warning.quantity for warning in result.warnings]


# The box and the lattice ---------------------------------------------------------------


def test_cube_in_sand_has_the_cells_counted_by_hand() -> None:
    # A cube of 10 cells with 4 cells of sand on every side: 18^3 cells, 1000 of them metal.
    result = _domain(_body("cube", CASTING, _box((0, 0, 0), (10, 10, 10))))
    domain = result.domain
    assert domain.shape == (18, 18, 18)
    assert domain.origin_m == pytest.approx((-4 * H,) * 3)
    assert _cells(result, CASTING, ALLOY) == 1000
    assert _cells(result, SAND, FILLING_SAND) == 18**3 - 1000
    assert domain.cells_of(0) == 0
    metal = np.zeros((18, 18, 18), dtype=bool)
    metal[4:14, 4:14, 4:14] = True
    np.testing.assert_array_equal(domain.mask_of(CASTING), metal)
    assert domain.volume_of_m3(CASTING) == pytest.approx((10 * H) ** 3)
    assert domain.volume_of_m3(*MaterialCategory) == pytest.approx((18 * H) ** 3)
    assert result.warnings == ()


def test_sand_thickness_is_given_per_side_and_rounded_up_to_whole_cells() -> None:
    sand = [(4 * H, 2 * H), (3.2 * H, 0.1 * H), (1 * H, 6 * H)]
    result = generate_material_domain(
        [_body("cube", CASTING, _box((0, 0, 0), (10, 10, 10)))],
        _lattice(),
        sand_thickness_m=sand,
        sand_material=FILLING_SAND,
    )
    assert result.sand_cells == ((4, 2), (4, 1), (1, 6))
    assert result.domain.shape == (16, 15, 17)
    metal = np.argwhere(result.domain.mask_of(CASTING))
    np.testing.assert_array_equal(metal.min(axis=0), [4, 4, 1])
    np.testing.assert_array_equal(metal.max(axis=0), [13, 13, 10])
    assert result.sand_thickness_m == tuple(sand)


def test_whole_cells_of_sand_do_not_gain_a_cell_by_rounding() -> None:
    # 0.3 / 0.1 is 2.9999999999999996 and 0.6 / 0.2 is 2.9999999999999996 in floats, while
    # 0.7 / 0.1 is 6.999999999999999 and 3 * 0.1 is 0.30000000000000004.
    for spacing, cells in ((0.1, 3), (0.2, 3), (0.1, 7), (0.07, 13)):
        result = generate_material_domain(
            [_body("cube", CASTING, _box((0, 0, 0), (5, 5, 5), spacing))],
            _lattice(spacing),
            sand_thickness_m=cells * spacing,
            sand_material=FILLING_SAND,
        )
        assert result.sand_cells == ((cells, cells),) * 3


def test_cells_lie_on_the_lattice_of_the_casting_grid() -> None:
    # The offset maps a cell of the grid to the cell of the domain with the same center.
    plane = ReferencePlane("parting_plane", "z", 0.0131, PlanePlacement.VOXEL_FACES)
    mesh = t0.t_junction(0.02, 0.1, 0.05, 0.06).mesh
    grid = generate_voxel_grid(mesh, 0.0043, alignment=Alignment.reference_planes(plane)).grid
    result = _domain(_body("junction", CASTING, mesh), lattice=grid)
    for axis in range(3):
        offset = result.lattice_offset[axis]
        ours = result.domain.centers_m(axis)[offset : offset + grid.shape[axis]]
        np.testing.assert_allclose(ours, grid.centers_m(axis)[: len(ours)], rtol=0, atol=1e-15)
    # So the parting plane still lies on cell faces.
    steps = (0.0131 - result.domain.origin_m[2]) / result.domain.spacing_m[2]
    assert steps == pytest.approx(round(steps), abs=1e-9)


def _rotated(mesh: SurfaceMesh, seed: int) -> SurfaceMesh:
    rotation = Rotation.random(random_state=np.random.default_rng(seed)).as_matrix()
    return SurfaceMesh.from_arrays(np.asarray(mesh.vertices_m) @ rotation.T, mesh.faces)


@pytest.mark.parametrize(
    "mesh",
    [
        t0.cube(0.1).mesh,
        t0.plate(0.02, 0.1, 0.08).mesh,
        t0.cylinder(0.03, 0.08).mesh,
        t0.sphere(0.04).mesh,
        t0.l_junction(0.02, 0.1, 0.04).mesh,
        _rotated(t0.x_junction(0.02, 0.1, 0.04).mesh, 3),
        _rotated(t0.plate(0.02, 0.1, 0.08).mesh, 4),
    ],
    ids=["cube", "plate", "cylinder", "sphere", "l", "x_rotated", "plate_rotated"],
)
def test_casting_cells_are_the_cells_of_the_voxel_grid(mesh: SurfaceMesh) -> None:
    # The metal of the domain is the metal every other analysis sees, cell by cell.
    grid = generate_voxel_grid(mesh, 0.0037).grid
    result = _domain(_body("casting", CASTING, mesh), lattice=grid)
    expected = np.argwhere(grid.mask) + np.array(result.lattice_offset)
    np.testing.assert_array_equal(np.argwhere(result.domain.mask_of(CASTING)), expected)
    assert result.domain.volume_of_m3(CASTING) == grid.volume_m3


def test_float32_input_gives_the_same_domain() -> None:
    # An STL file rounds the coordinates to float32 (issue #48); boxes on cell centers are
    # the hard case.
    casting, chill = _box((0.5, 0.5, 0.5), (10.5, 8.5, 6.5)), _box((2, 2, -3.5), (8, 6, 0.5))

    def rounded(mesh: SurfaceMesh) -> SurfaceMesh:
        return SurfaceMesh.from_arrays(np.asarray(mesh.vertices_m, dtype=np.float32), mesh.faces)

    results = [
        _domain(_body("a", CASTING, a), _body("b", CHILL, b, CHILL_METAL), sand_cells=5)
        for a, b in ((casting, chill), (rounded(casting), rounded(chill)))
    ]
    assert results[0].domain.material_ids_sha256 == results[1].domain.material_ids_sha256


# Overlapping bodies --------------------------------------------------------------------


def test_priority_metal_over_chill_and_sleeve_over_sand() -> None:
    # Everything overlaps the casting cube of 10 cells or its neighbors, by hand:
    #   core   (sand)  x 5..15: 5 layers in the casting, 5 outside it
    #   chill          x -5..5: 5 layers in the casting, 5 outside it
    #   sleeve         z 8..16, around the riser: 2 layers in the casting
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    core = _body("core", SAND, _box((5, 0, 0), (15, 10, 10)), OTHER_SAND)
    chill = _body("chill", CHILL, _box((-5, 0, 0), (5, 10, 10)), CHILL_METAL)
    riser = _body("riser", RISER, _box((3, 3, 8), (7, 7, 16)))
    sleeve = _body("sleeve", SLEEVE, _box((1, 1, 8), (9, 9, 16)), SLEEVE_STUFF)
    sand_over_chill = _body("facing", SAND, _box((-7, 0, 0), (-3, 10, 10)), OTHER_SAND)
    expected = {
        (CASTING, ALLOY): 1000,
        (RISER, ALLOY): 4 * 4 * 6,  # two layers lie in the casting
        (CHILL, CHILL_METAL): 500,
        (SLEEVE, SLEEVE_STUFF): (8 * 8 - 4 * 4) * 6,
        (SAND, OTHER_SAND): 500 + 200,  # the chill keeps two of the four facing layers
    }
    bodies = [casting, core, chill, riser, sleeve, sand_over_chill]
    digests = set()
    for order in (bodies, bodies[::-1], bodies[3:] + bodies[:3]):
        result = _domain(*order, sand_cells=8)
        for (category, material), cells in expected.items():
            assert _cells(result, category, material) == cells, (category, material)
        filling = result.domain.cell_count - sum(expected.values())
        assert _cells(result, SAND, FILLING_SAND) == filling
        digests.add(result.domain.material_ids_sha256)
        records = {body.name: body for body in result.bodies}
        assert [body.name for body in result.bodies] == [body.name for body in order]
        assert (records["core"].voxel_count, records["core"].cell_count) == (1000, 500)
        assert (records["riser"].voxel_count, records["riser"].cell_count) == (128, 96)
        assert material_domain.DISPUTED_CELLS_QUANTITY not in _quantities(result)
    # No two bodies of one priority overlap, so the order of the bodies does not matter.
    assert len(digests) == 1


def test_casting_comes_before_riser_before_gating() -> None:
    # Three metal boxes share the block x 0..4; the parts are 4 cells wide each.
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    riser = _body("riser", RISER, _box((0, 0, 0), (8, 4, 4)))
    gating = _body("gating", GATING, _box((0, 0, 0), (12, 4, 4)))
    result = _domain(gating, riser, casting)
    assert [_cells(result, c, ALLOY) for c in (CASTING, RISER, GATING)] == [64, 64, 64]
    assert material_domain.DISPUTED_CELLS_QUANTITY not in _quantities(result)


@pytest.mark.parametrize(
    ("first", "second"),
    [((CHILL, CHILL_METAL), (SLEEVE, SLEEVE_STUFF)), ((SAND, OTHER_SAND), (SAND, "fictitious_b"))],
)
def test_overlap_without_a_rule_goes_to_the_body_given_first_with_a_warning(
    first: tuple[MaterialCategory, str], second: tuple[MaterialCategory, str]
) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 8)))
    a = _body("a", first[0], _box((0, 0, 8), (8, 8, 14)), first[1])
    b = _body("b", second[0], _box((0, 0, 12), (8, 8, 20)), second[1])
    for order, kept in (((a, b), (384, 384)), ((b, a), (256, 512))):
        result = _domain(casting, *order, sand_cells=14)
        assert (_cells(result, *first), _cells(result, *second)) == kept
        (warning,) = result.warnings
        assert warning.quantity == material_domain.DISPUTED_CELLS_QUANTITY
        assert warning.value == 8 * 8 * 2
        assert "'b'" in warning.message if order[0] is a else "'a'" in warning.message


# Which body a cell belongs to ----------------------------------------------------------


def _body_cells(result: GeneratedMaterialDomain) -> dict[str, int]:
    assert result.body_ids is not None
    counts = np.bincount(result.body_ids.ravel(), minlength=len(result.metal_bodies) + 1)
    return dict(zip(result.metal_bodies, counts[1:].tolist(), strict=True))


def test_each_metal_cell_names_its_body() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (12, 6, 4)))
    large = _body("large", RISER, _box((0, 0, 4), (5, 5, 9)))
    small = _body("small", RISER, _box((8, 1, 4), (11, 4, 7)))
    chill = _body("chill", CHILL, _box((0, 0, -3), (12, 6, 0)), CHILL_METAL)
    # The box of the metal is 12 x 6 x 9 cells; the chill is no metal of the casting.
    given = {"casting": casting, "large": large, "small": small, "chill": chill}
    for order in (("casting", "large", "small", "chill"), ("small", "chill", "casting", "large")):
        result = _domain(*(given[name] for name in order))
        metal = [name for name in order if name != "chill"]
        assert result.metal_bodies == tuple(metal)
        expected = np.zeros((12, 6, 9), dtype=np.uint8)
        expected[:, :, :4] = metal.index("casting") + 1
        expected[:5, :5, 4:] = metal.index("large") + 1
        expected[8:11, 1:4, 4:7] = metal.index("small") + 1
        ids = result.body_ids
        assert ids is not None
        np.testing.assert_array_equal(ids, expected)
        assert ids.dtype == np.uint8
        assert not ids.flags.writeable
        assert ids.base is None  # no larger array stays in memory behind it
        # The corner puts it at the right place of the domain.
        x, y, z = result.body_ids_low
        assert (x, y) == (4, 4)
        placed = np.zeros(result.domain.shape, dtype=bool)
        placed[x : x + 12, y : y + 6, z : z + 9] = ids > 0
        np.testing.assert_array_equal(placed, result.domain.mask_of(CASTING, RISER))


def test_a_domain_of_several_metal_bodies_can_be_compared_and_hashed() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (6, 6, 6)))
    result = _domain(casting, _body("riser", RISER, _box((0, 0, 6), (6, 6, 12))))
    assert result.body_ids is not None
    same = replace(result, body_ids=result.body_ids.copy())
    assert same == result
    assert hash(same) == hash(result)


def test_one_metal_body_needs_no_numbers() -> None:
    chill = _body("chill", CHILL, _box((0, 0, -3), (6, 6, 0)), CHILL_METAL)
    result = _domain(chill, _body("casting", CASTING, _box((0, 0, 0), (6, 6, 6))))
    assert result.metal_bodies == ("casting",)
    assert result.body_ids is None
    assert result.body_ids_low == (0, 0, 0)


def test_a_cell_of_two_bodies_belongs_to_the_one_that_got_it() -> None:
    # The risers reach 2 layers into the casting, which comes first, and share 2 x 4 x 6 cells.
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 4, 4)))
    a = _body("a", RISER, _box((0, 0, 2), (6, 4, 10)))
    b = _body("b", RISER, _box((4, 0, 2), (10, 4, 10)))
    for order, cells in (((a, b), (144, 96)), ((b, a), (96, 144))):
        result = _domain(*order, casting, sand_cells=6)
        assert _body_cells(result) == {"casting": 160, "a": cells[0], "b": cells[1]}
        assert _body_cells(result) == {body.name: body.cell_count for body in result.bodies}


def test_a_metal_body_without_a_cell_keeps_its_number() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 8)))
    hidden = _body("hidden", RISER, _box((2, 2, 2), (5, 5, 5)))
    riser = _body("riser", RISER, _box((0, 0, 8), (8, 8, 12)))
    result = _domain(casting, hidden, riser)
    assert _body_cells(result) == {"casting": 512, "hidden": 0, "riser": 256}
    assert material_domain.BODY_CELLS_QUANTITY in _quantities(result)


@pytest.mark.parametrize(("count", "dtype"), [(255, np.uint8), (256, np.uint16)])
def test_more_than_255_metal_bodies_take_two_bytes_per_cell(count: int, dtype: type) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (32, 32, 2)))
    risers = [
        _body(f"riser {n}", RISER, _box((x, y, 2), (x + 1, y + 1, 3)))
        for n in range(1, count)
        for x, y in [(2.0 * (n % 16), 2.0 * (n // 16))]
    ]
    result = _domain(casting, *risers, sand_cells=1)
    ids = result.body_ids
    assert ids is not None
    assert ids.dtype == dtype
    assert ids[2 * ((count - 1) % 16), 2 * ((count - 1) // 16), 2] == count
    assert set(_body_cells(result).values()) == {2048, 1}


def test_the_numbers_of_a_cut_body_start_at_the_cut() -> None:
    casting = _body("casting", CASTING, _box((0, -4, 0), (6, 4, 4)))
    riser = _body("riser", RISER, _box((0, -2, 4), (2, 2, 9)))
    result = _cut(casting, riser)
    assert result.body_ids_low == (0, 4, 4)
    assert result.body_ids is not None
    assert result.body_ids.shape == (6, 8, 9)
    assert _body_cells(result) == {"casting": 6 * 8 * 4, "riser": 2 * 4 * 5}


def test_two_bodies_of_one_material_overlap_without_a_dispute() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 8)))
    a = _body("a", CHILL, _box((0, 0, 8), (8, 8, 14)), CHILL_METAL)
    b = _body("b", CHILL, _box((0, 0, 12), (8, 8, 20)), CHILL_METAL)
    result = _domain(casting, a, b, sand_cells=14)
    assert _cells(result, CHILL, CHILL_METAL) == 8 * 8 * 12
    assert result.warnings == ()


def test_hollow_casting_is_filled_with_sand_or_with_its_core() -> None:
    outer, inner = _box((0, 0, 0), (12, 12, 12)), _box((4, 4, 4), (8, 8, 8))
    hollow = SurfaceMesh.from_arrays(
        np.concatenate([outer.vertices_m, inner.vertices_m]),
        np.concatenate([outer.faces, inner.faces[:, ::-1] + len(outer.vertices_m)]),
    )
    casting = _body("casting", CASTING, hollow)
    plain = _domain(casting)
    assert _cells(plain, CASTING, ALLOY) == 12**3 - 4**3
    assert plain.domain.shape == (20, 20, 20)
    assert _cells(plain, SAND, FILLING_SAND) == 20**3 - 12**3 + 4**3
    cored = _domain(casting, _body("core", SAND, inner, OTHER_SAND))
    assert _cells(cored, SAND, OTHER_SAND) == 4**3
    # The walls of the cavity cool the metal too: 6 * 12^2 + 6 * 4^2 faces.
    (interface,) = cored.interfaces
    assert interface.voxel_area_m2 == pytest.approx((6 * 144 + 6 * 16) * H**2)
    assert interface.surface_area_m2 == pytest.approx((6 * 144 + 6 * 16) * H**2)
    sands = [cored.domain.table.material_id(SAND, m) for m in (OTHER_SAND, FILLING_SAND)]
    areas = dict(interface.mold_areas_m2)
    assert [areas[number] for number in sands] == pytest.approx([96 * H**2, 864 * H**2])


# Interface areas -----------------------------------------------------------------------


def _ratio(mesh: SurfaceMesh, spacing_m: float) -> tuple[float, GeneratedMaterialDomain]:
    lattice = generate_voxel_grid(mesh, spacing_m).grid
    result = generate_material_domain(
        [_body("casting", CASTING, mesh)],
        lattice,
        sand_thickness_m=2 * spacing_m,
        sand_material=FILLING_SAND,
    )
    (interface,) = result.interfaces
    assert interface.area_ratio is not None
    return interface.area_ratio, result


@pytest.mark.parametrize("spacing_m", [H, (0.004, 0.005, 0.01)])
def test_box_on_the_lattice_has_the_ratio_one(spacing_m: float | Triple) -> None:
    result = generate_material_domain(
        [_body("block", CASTING, _box((0, 0, 0), (0.1, 0.06, 0.04), 1.0))],
        _lattice(spacing_m),
        sand_thickness_m=0.02,
        sand_material=FILLING_SAND,
    )
    (interface,) = result.interfaces
    area = 2 * (0.1 * 0.06 + 0.06 * 0.04 + 0.1 * 0.04)
    assert interface.voxel_area_m2 == pytest.approx(area)
    assert interface.surface_area_m2 == pytest.approx(area)
    assert material_domain.INTERFACE_AREA_RATIO_QUANTITY not in _quantities(result)


# The voxels of a convex body form one run in every row of cells, so its exposed voxel faces
# add up to twice its projections on the three grid planes. The projections, by hand:
#   sphere of radius r: three circles, 6 pi r^2 of voxel faces on 4 pi r^2 of surface: 1.5;
#   cylinder along z:   the lateral surface 2 pi r l shows 8 r l, the caps are exact;
#   block turned by 45 degrees about z: the four sides show sqrt(2) times their area.
SQUARE_SIDE, SQUARE_HEIGHT = 0.05, 0.06


def _turned_block() -> SurfaceMesh:
    half = SQUARE_SIDE / 2
    block = _box((-half, -half, 0), (half, half, SQUARE_HEIGHT), 1.0)
    turn = Rotation.from_euler("z", 45, degrees=True).as_matrix()
    return SurfaceMesh.from_arrays(np.asarray(block.vertices_m) @ turn.T, block.faces)


@pytest.mark.parametrize(
    ("mesh", "expected"),
    [
        (t0.sphere(0.025, subdivisions=5).mesh, 1.5),
        (
            t0.cylinder(0.02, 0.06).mesh,
            (8 * 0.02 * 0.06 + 2 * math.pi * 0.02**2)
            / (2 * math.pi * 0.02 * 0.06 + 2 * math.pi * 0.02**2),
        ),
        (
            _turned_block(),
            (4 * SQUARE_SIDE * SQUARE_HEIGHT * math.sqrt(2) + 2 * SQUARE_SIDE**2)
            / (4 * SQUARE_SIDE * SQUARE_HEIGHT + 2 * SQUARE_SIDE**2),
        ),
    ],
    ids=["sphere", "cylinder", "turned_block"],
)
def test_staircase_ratio_matches_the_projected_areas_at_any_spacing(
    mesh: SurfaceMesh, expected: float
) -> None:
    # A shape about 40 cells across: its projections are counted to about two percent.
    for spacing_m in (0.0011, 0.0006):
        ratio, result = _ratio(mesh, spacing_m)
        assert ratio == pytest.approx(expected, rel=0.02)
        (warning,) = result.warnings
        assert warning.quantity == material_domain.INTERFACE_AREA_RATIO_QUANTITY
        assert warning.value == pytest.approx(ratio)
        # Every voxel face gets the full coefficient, so too much area is too much conductance.
        assert "conductance" in warning.message
        assert "too large" in warning.message


def test_riser_on_a_casting_counts_only_the_surface_towards_the_mold() -> None:
    # Cube of 20 cells, riser of 12 x 12 x 10 cells on top; the contact of 144 faces is not an
    # interface: casting 6 * 400 - 144, riser 144 + 4 * 120.
    casting = _body("casting", CASTING, _box((0, 0, 0), (20, 20, 20)))
    riser = _body("riser", RISER, _box((4, 4, 20), (16, 16, 30)))
    result = _domain(casting, riser)
    by_category = {interface.category: interface for interface in result.interfaces}
    faces = {CASTING: 6 * 400 - 144, RISER: 144 + 4 * 120}
    for category, count in faces.items():
        interface = by_category[category]
        assert interface.voxel_area_m2 == pytest.approx(count * H**2)
        # The surface is split along the contact edge of 48 cells to a fraction of a cell.
        tolerance = material_domain.CONTACT_BORDER_VOXELS * 48 * H**2
        assert interface.surface_tolerance_m2 == pytest.approx(tolerance)
        assert interface.surface_area_m2 == pytest.approx(count * H**2, abs=tolerance)
    ids = [by_category[c].material_id for c in (CASTING, RISER)]
    assert result.domain.face_area_m2(ids[0], ids[1]) == pytest.approx(144 * H**2)
    assert result.unattributed_area_m2 == 0.0
    # The error of that split is not taken for a staircase.
    assert result.warnings == ()


def test_split_of_the_surface_is_off_by_one_voxel_at_worst() -> None:
    # The worst place for a riser on a casting: the contact plane and all four sides of the
    # riser half a voxel off the grid planes. The riser of 11.02 x 11.02 cells gets 12 x 12
    # cells, and the layer of cells above the true casting top. A point of that top is nearer to
    # the riser cells up to half a cell beside them, so 13 x 13 faces go to the riser, not
    # 11.02 x 11.02: 47.6 faces too few on the casting, on a border of 48 cell edges.
    casting = _body("casting", CASTING, _box((0, 0, 0), (20, 20, 20.49)))
    riser = _body("riser", RISER, _box((4.49, 4.49, 20.49), (15.51, 15.51, 30.49)))
    areas = _areas(_domain(casting, riser))
    hand = 2 * 400 + 80 * 20.49 - 11.02**2
    _, surface, tolerance = areas[CASTING]
    # The surface is sampled about once per cell edge; that blurs the line by a tenth.
    assert (hand - surface / H**2) / 48 == pytest.approx((13**2 - 11.02**2) / 48, abs=0.1)
    # Written out: neither smaller, or the split looks like a staircase, nor larger, or it
    # hides one.
    assert tolerance == pytest.approx(48 * H**2)


def _areas(result: GeneratedMaterialDomain) -> dict[MaterialCategory, tuple[float, float, float]]:
    """Voxel interface, surface and tolerance of the surface of every region."""
    areas = {}
    for interface in result.interfaces:
        assert interface.surface_area_m2 is not None
        areas[interface.category] = (
            interface.voxel_area_m2,
            interface.surface_area_m2,
            interface.surface_tolerance_m2,
        )
    return areas


def test_touching_boxes_have_the_surface_of_each_region_within_its_tolerance() -> None:
    # A casting box and a riser box on it, by hand: the casting loses the contact, the riser shows
    # its top and its sides above the casting. The riser stands inside the top, flush with a side,
    # or on the whole top, and may reach into the casting down to its base. With everything on the
    # lattice the voxel interface is exact and no warning may come; what is left is the split of
    # the surface along the border: at most one voxel edge times its length
    # (CONTACT_BORDER_VOXELS; the measurement in its docstring used other pairs). With the riser
    # (and, when flush, the contact plane) off the lattice only the surface is known by hand.
    rng = np.random.default_rng(14)
    for n in range(60):
        on_lattice = n % 3 != 0
        a, b, c = rng.integers(8, 40, 3).tolist()
        width, depth = int(rng.integers(4, a - 1)), int(rng.integers(4, b - 1))
        x, y = float(rng.integers(1, a - width)), float(rng.integers(1, b - depth))
        height, top = int(rng.integers(4, 30)), float(c)
        flush = n % 4 == 0
        if flush:
            x = 0.0
        if n % 10 == 0:
            x, y, width, depth = 0.0, 0.0, a, b
        if not on_lattice:
            top += float(rng.uniform(-0.5, 0.5)) if flush else 0.0
            x += 0.0 if x == 0.0 else float(rng.uniform(-0.5, 0.5))
            y += 0.0 if y == 0.0 else float(rng.uniform(-0.5, 0.5))
        base = float(rng.choice([top, top - 2, top - 4, 0.0]))
        casting = _box((0, 0, 0), (a, b, top))
        riser = _box((x, y, base), (x + width, y + depth, top + height))
        result = _domain(
            _body("casting", CASTING, casting), _body("riser", RISER, riser), sand_cells=1
        )
        faces = {
            CASTING: 2 * (a * b + b * top + a * top) - width * depth,
            RISER: width * depth + 2 * (width + depth) * height,
        }
        for category, (voxel, surface, tolerance) in _areas(result).items():
            assert surface == pytest.approx(faces[category] * H**2, abs=tolerance + 1e-12)
            if on_lattice:
                assert voxel == pytest.approx(faces[category] * H**2)
        if on_lattice:
            assert _interface_warnings(result) == []


def test_border_length_matches_a_count_edge_by_edge(monkeypatch: pytest.MonkeyPatch) -> None:
    # Random bodies in one layer of mold; every edge between four cells is looked at on its
    # own. Bodies 1 and 3 are one region, so their border is found by the body only.
    rng = np.random.default_rng(2178)
    tags = np.zeros((7, 6, 5), dtype=np.uint8)
    tags[1:-1, 1:-1, 1:-1] = rng.integers(0, 4, (5, 4, 3))
    ids = np.array([9, 1, 2, 1], dtype=np.uint8)[tags]
    spacing = (0.1, 0.2, 0.5)
    whole, by_id = 0.0, {1: 0.0, 2: 0.0}
    for axis in range(3):
        across = [a for a in range(3) if a != axis]
        for index in np.ndindex(7, 6, 5):
            if any(index[a] + 1 == tags.shape[a] for a in across):
                continue
            window = tuple(slice(index[a], index[a] + (1 if a == axis else 2)) for a in range(3))
            around = set(tags[window].ravel().tolist())
            if 0 in around and len(around) > 2:
                whole += spacing[axis]
                for number in by_id:
                    by_id[number] += spacing[axis] * bool(np.any(ids[window] == number))
    assert whole > 0.0
    for slab in (1, 35, 1 << 20):
        monkeypatch.setattr(material_domain, "_SLAB_CELLS", slab)
        border = material_domain._MetalBorder.of(ids, tags, (1, 2), spacing)
        assert border.length_m == pytest.approx(whole)
        assert border.length_by_id_m == pytest.approx(by_id)
        assert border.voxel_m == 0.5
    alone = material_domain._MetalBorder.of(ids, None, (1, 2), spacing)
    assert alone.tolerance_m2() == alone.tolerance_m2(1) == 0.0


def _cylinder(
    radius_m: float, low_m: float, high_m: float, center_m: tuple[float, float] = (0.0, 0.0)
) -> SurfaceMesh:
    """A cylinder along z between two heights, of 128 flat sides."""
    x, y = center_m
    mesh = trimesh.creation.cylinder(
        radius=radius_m, segment=[(x, y, low_m), (x, y, high_m)], sections=128
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _totals(result: GeneratedMaterialDomain) -> tuple[float, float]:
    """Voxel interface and surface of all metal."""
    surfaces = [interface.surface_area_m2 for interface in result.interfaces]
    assert None not in surfaces
    voxel = sum(interface.voxel_area_m2 for interface in result.interfaces)
    return voxel, sum(surface for surface in surfaces if surface is not None)


def test_bodies_that_share_whole_triangles_keep_the_ratio_one() -> None:
    # Two boxes with the same base: the block of 10 x 10 x 15 cells they fill together has
    # 2 * 100 + 40 * 15 faces, 100 + 40 * 10 of them on the casting. A body given twice is the
    # same body. Nothing is a staircase, so every ratio is 1.
    low = _box((0, 0, 0), (10, 10, 10))
    high = _box((0, 0, 0), (10, 10, 15))
    pair = _domain(_body("casting", CASTING, low), _body("riser", RISER, high))
    casting, riser = pair.interfaces
    assert casting.voxel_area_m2 == pytest.approx(500 * H**2)
    assert riser.voxel_area_m2 == pytest.approx(300 * H**2)
    # The border between the two regions runs around the casting: 40 cells.
    tolerance = material_domain.CONTACT_BORDER_VOXELS * 40 * H**2
    for interface in (casting, riser):
        assert interface.surface_tolerance_m2 == pytest.approx(tolerance)
        assert interface.surface_area_m2 == pytest.approx(interface.voxel_area_m2, abs=tolerance)
    voxel, surface = _totals(pair)
    assert voxel == pytest.approx(800 * H**2)
    assert surface == pytest.approx(voxel, abs=tolerance)
    assert pair.warnings == ()

    twice = _domain(_body("a", CASTING, low), _body("b", CASTING, low))
    assert _totals(twice) == pytest.approx((600 * H**2, 600 * H**2))
    assert _interface_warnings(twice) == []


def test_a_shared_round_base_gives_the_ratio_of_the_fused_body() -> None:
    # Casting and riser are cylinders of one radius with one base; together they are the
    # riser. The staircase makes the interface larger, not smaller.
    radius, height = 0.04, 0.08
    casting = _cylinder(radius, 0.0, 0.03)
    riser = _cylinder(radius, 0.0, height)
    lattice = _lattice(0.0025)
    pair = _domain(
        _body("casting", CASTING, casting), _body("riser", RISER, riser), lattice=lattice
    )
    fused = _domain(_body("casting", CASTING, riser), lattice=lattice)
    # The lateral surface of a cylinder along z shows 8 r l of voxel faces on 2 pi r l.
    expected = (8 * height + 2 * math.pi * radius) / (2 * math.pi * height + 2 * math.pi * radius)
    voxel, surface = _totals(fused)
    assert voxel / surface == pytest.approx(expected, rel=0.02)
    both_voxel, both_surface = _totals(pair)
    assert both_voxel == pytest.approx(voxel)
    assert both_surface == pytest.approx(surface, rel=0.01)


def test_ratio_is_withheld_when_metal_bodies_cannot_be_told_apart() -> None:
    # A riser with one triangle turned around: which part of the surface lies between the two
    # bodies is not known, so no area and no ratio is given instead of a wrong one.
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    riser = _box((0, 0, 10), (10, 10, 15))
    faces = np.array(riser.faces)
    faces[0] = faces[0][::-1]
    broken = SurfaceMesh.from_arrays(np.asarray(riser.vertices_m), faces)
    result = _domain(casting, _body("riser", RISER, broken))
    for interface in result.interfaces:
        assert interface.surface_area_m2 is None
        assert interface.area_ratio is None
    assert result.unattributed_area_m2 is None
    assert _interface_warnings(result) == []
    (warning,) = [
        w for w in result.warnings if w.quantity == material_domain.BODY_ORIENTATION_QUANTITY
    ]
    assert "'riser'" in warning.message
    assert "ratio" in warning.message
    json.dumps(result.to_provenance(), allow_nan=False)


def test_ratio_is_withheld_when_the_shells_of_one_body_cannot_be_told_apart() -> None:
    # One casting body of two touching boxes, each with vertices of its own. Its surface is
    # 600 + 4 * 6 * 5 = 720 faces. With one triangle turned around the 36 faces of the contact
    # cannot be told from the surface, and counting them twice would give 792.
    parts = [_box((0, 0, 0), (10, 10, 10)), _box((2, 2, 10), (8, 8, 15))]
    vertices = np.concatenate([part.vertices_m for part in parts])
    faces = np.concatenate([parts[0].faces, parts[1].faces + len(parts[0].vertices_m)])
    good = _domain(_body("casting", CASTING, SurfaceMesh.from_arrays(vertices, faces)))
    (interface,) = good.interfaces
    assert interface.voxel_area_m2 == pytest.approx(720 * H**2)
    assert interface.surface_area_m2 == pytest.approx(720 * H**2)
    assert good.warnings == ()

    faces[0] = faces[0][::-1]
    broken = _domain(_body("casting", CASTING, SurfaceMesh.from_arrays(vertices, faces)))
    (interface,) = broken.interfaces
    assert interface.voxel_area_m2 == pytest.approx(720 * H**2)
    assert interface.surface_area_m2 is None
    assert interface.area_ratio is None
    assert _interface_warnings(broken) == []
    assert "not known" in " ".join(warning.message for warning in broken.warnings)


def test_large_surface_samples_give_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    # A casting and its riser share the surface of the metal, so the samples decide a border.
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    riser = _body("riser", RISER, _box((2, 2, 10), (8, 8, 15)))
    quantity = surface_attribution.SURFACE_BORDER_WIDTH_QUANTITY
    assert quantity not in _quantities(_domain(casting, riser))
    monkeypatch.setattr(surface_attribution, "MAX_SURFACE_SAMPLES", 100)
    assert quantity in _quantities(_domain(casting, riser))


def _interface_warnings(result: GeneratedMaterialDomain) -> list[RuleWarning]:
    quantity = material_domain.INTERFACE_AREA_RATIO_QUANTITY
    return [warning for warning in result.warnings if warning.quantity == quantity]


@pytest.mark.parametrize("category", [RISER, GATING])
def test_staircase_of_a_small_region_is_reported_by_name(category: MaterialCategory) -> None:
    # A plate of 160 x 160 x 16 cells and a round part of 16 cells diameter and 24 cells
    # height. By hand: the round part shows 8 r l + pi r^2 of voxel faces on 2 pi r l + pi r^2,
    # 1.23 times its surface, but on all metal together this is less than one percent.
    h = 0.0025
    radius, height, edge, thickness = 8 * h, 24 * h, 160 * h, 16 * h
    plate = _box((-80, -80, -16), (80, 80, 0), h)
    part = _cylinder(radius, 0.0, height)
    result = _domain(
        _body("plate", CASTING, plate), _body("part", category, part), lattice=_lattice(h)
    )
    top = math.pi * radius**2
    ratio = (8 * radius * height + top) / (2 * math.pi * radius * height + top)
    whole = 2 * edge**2 + 4 * edge * thickness + 2 * math.pi * radius * height
    voxel, surface = _totals(result)
    assert surface == pytest.approx(whole, rel=0.002)
    assert voxel / surface < 1.01
    (warning,) = _interface_warnings(result)
    assert warning.value == pytest.approx(ratio, rel=0.03)
    assert category.value in warning.message
    assert "casting" not in warning.message


def test_small_deviation_without_a_contact_is_reported() -> None:
    # Nothing blurs the surface of a single body, so half a percent must not pass. A block of
    # 40 x 40 x 40 cells with one edge cut off at 45 degrees, 8 cells along each face: the cut
    # face of 8 sqrt(2) x 40 cells shows sqrt(2) times its area.
    corners = [(0, 0), (40, 0), (40, 32), (32, 40), (0, 40)]
    result = _domain(_body("block", CASTING, _prism(corners, 0, 40)))
    ends = 2 * (40 * 40 - 8 * 8 / 2)
    sides = (40 + 40 + 32 + 32) * 40
    ratio = (ends + sides + 2 * 8 * 40) / (ends + sides + math.sqrt(2) * 8 * 40)
    assert 1.01 < ratio < 1.03
    (warning,) = _interface_warnings(result)
    assert warning.value == pytest.approx(ratio, rel=0.003)


def test_small_deviation_next_to_a_contact_is_reported() -> None:
    # The same cut edge on a casting that carries a riser: a hand ratio of a few percent is
    # more than the border between the regions can blur.
    corners = [(0, 0), (40, 0), (40, 24), (24, 40), (0, 40)]
    casting = _body("casting", CASTING, _prism(corners, 0, 40))
    result = _domain(casting, _body("riser", RISER, _box((8, 8, 40), (16, 16, 52))))
    ends = 2 * (40 * 40 - 16 * 16 / 2) - 8 * 8
    sides = (40 + 40 + 24 + 24) * 40
    ratio = (ends + sides + 2 * 16 * 40) / (ends + sides + math.sqrt(2) * 16 * 40)
    assert 1.03 < ratio < 1.05
    (warning,) = _interface_warnings(result)
    assert warning.value == pytest.approx(ratio, rel=0.01)
    assert "casting" in warning.message
    assert "riser" not in warning.message


def test_a_gap_the_grid_closes_makes_the_ratio_smaller_than_one() -> None:
    # A casting of 20 x 20 x 19.9 cells and a riser of 12 x 12 x 10 cells 0.2 cells above it:
    # the surface of both holds a side of the gap, 144 faces, but the cells of the two bodies
    # touch, as 20 and 10 layers.
    casting = _body("casting", CASTING, _box((0, 0, 0), (20, 20, 19.9)))
    result = _domain(casting, _body("riser", RISER, _box((4, 4, 20.1), (16, 16, 30.1))))
    warnings = _interface_warnings(result)
    ratios = [(2400 - 144) / (2 * 400 + 80 * 19.9), (144 + 480) / (2 * 144 + 480)]
    assert [w.value for w in warnings] == pytest.approx(ratios, rel=0.01)
    for warning in warnings:
        assert "too small" in warning.message
        assert "too large" not in warning.message


def _imported(mesh: SurfaceMesh, deflection_m: float | None) -> SurfaceMesh:
    """The mesh as a STEP import with this deflection, or as a file that records none."""
    if deflection_m is None:
        return mesh
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": deflection_m},
    )
    return mesh.with_import("mm", step)


NECK_M, PLATE_M, NECK_HEIGHT_M, NECK_SIDES = 0.035, 0.06, 0.04, 32
NECK_SAGITTA_M = NECK_M * (1.0 - math.cos(math.pi / NECK_SIDES))
"""How far a facet of the neck or of its hole is from the cylinder at most: the deflection."""
SLIT_AREA_M2 = 2 * NECK_SIDES * math.sin(math.pi / NECK_SIDES) * NECK_M * NECK_HEIGHT_M
"""Surface in the slits. Every facet of one body crosses two of the other at its quarter points: it
lies inside the other body in its middle or beside a slit at its ends, or the other way round. So
half of both walls is in the slits, which is the area of one wall."""


def _neck_in_its_hole() -> tuple[SurfaceMesh, SurfaceMesh]:
    """A round plate with a hole and the neck in it, whose facets are turned by half a facet."""
    plate = trimesh.creation.annulus(NECK_M, PLATE_M, NECK_HEIGHT_M, sections=NECK_SIDES)
    neck = trimesh.creation.cylinder(NECK_M, NECK_HEIGHT_M, sections=NECK_SIDES)
    neck.apply_transform(
        trimesh.transformations.rotation_matrix(math.pi / NECK_SIDES, (0, 0, 1))  # type: ignore[no-untyped-call]
    )
    return (
        SurfaceMesh.from_arrays(plate.vertices, plate.faces),
        SurfaceMesh.from_arrays(neck.vertices, neck.faces),
    )


def _both_in_one(first: SurfaceMesh, second: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(
        np.concatenate([first.vertices_m, second.vertices_m]),
        np.concatenate([first.faces, second.faces + len(first.vertices_m)]),
        merge_vertices=False,
    )


@pytest.mark.parametrize("one_body", [True, False])
def test_slits_of_a_step_import_do_not_count_as_metal_surface(one_body: bool) -> None:
    # Issue #3046: a neck in its hole, as two solids of one body and as two bodies.
    plate, neck = _neck_in_its_hole()
    lattice = _lattice(0.002)
    disk = trimesh.creation.cylinder(PLATE_M, NECK_HEIGHT_M, sections=NECK_SIDES)
    fused = _domain(
        _body("casting", CASTING, SurfaceMesh.from_arrays(disk.vertices, disk.faces)),
        lattice=lattice,
    )

    def run(deflection_m: float | None) -> GeneratedMaterialDomain:
        if one_body:
            mesh = _imported(_both_in_one(plate, neck), deflection_m)
            return _domain(_body("casting", CASTING, mesh), lattice=lattice)
        # Only one of the bodies has to know the error of its facets.
        return _domain(
            _body("casting", CASTING, _imported(plate, deflection_m)),
            _body("riser", RISER, neck),
            lattice=lattice,
        )

    voxel, surface = _totals(fused)
    step_voxel, step_surface = _totals(run(1.01 * NECK_SAGITTA_M))
    assert step_voxel == pytest.approx(voxel, rel=2e-3)
    assert step_surface == pytest.approx(surface, rel=5e-3)

    # Without a recorded deflection both sides of the slits count, as before.
    other_voxel, other_surface = _totals(run(None))
    assert other_voxel == step_voxel
    assert other_surface - step_surface == pytest.approx(SLIT_AREA_M2, rel=0.02)


def test_the_ratio_of_a_neck_in_its_hole_does_not_name_the_wrong_direction() -> None:
    mesh = _both_in_one(*_neck_in_its_hole())
    known = _imported(mesh, 1.01 * NECK_SAGITTA_M)
    sides = {}
    for name, given in (("step", known), ("other", mesh)):
        result = _domain(_body("casting", CASTING, given), lattice=_lattice(0.002))
        (warning,) = _interface_warnings(result)
        assert warning.value is not None
        sides[name] = warning.value
    assert sides["other"] < 1.0 < sides["step"]


def test_the_record_of_the_interface_has_the_area_in_contact_gaps() -> None:
    mesh = _both_in_one(*_neck_in_its_hole())
    areas = []
    for deflection_m in (1.01 * NECK_SAGITTA_M, None):
        given = _body("casting", CASTING, _imported(mesh, deflection_m))
        (interface,) = _domain(given, lattice=_lattice(0.002)).interfaces
        assert interface.to_provenance()["contact_gap_area_m2"] == interface.contact_gap_area_m2
        areas.append(interface.contact_gap_area_m2)
    assert areas == pytest.approx([SLIT_AREA_M2, 0.0], rel=0.02)


def test_the_area_in_contact_gaps_is_that_of_each_region() -> None:
    # The plate and the neck lose about the same area at the slits, each on its own side: which
    # region a point next to both gets is known to about a voxel. The coarse record of a chill does
    # not matter: the slits are between metal bodies.
    plate, neck = _neck_in_its_hole()
    deflection_m = 1.01 * NECK_SAGITTA_M
    chill = _imported(_box((-5, -5, -7), (5, 5, -5)), deflection_m)

    def areas(first_m: float | None, second_m: float | None) -> list[float | None]:
        result = _domain(
            _body("casting", CASTING, _imported(plate, first_m)),
            _body("riser", RISER, _imported(neck, second_m)),
            _body("chill", CHILL, chill, CHILL_METAL),
            lattice=_lattice(0.002),
        )
        return [interface.contact_gap_area_m2 for interface in result.interfaces]

    for given in ((deflection_m, None), (None, deflection_m)):
        casting, riser = areas(*given)
        assert casting is not None
        assert riser is not None
        assert casting + riser == pytest.approx(SLIT_AREA_M2, rel=0.02)
        assert min(casting, riser) > 0.3 * SLIT_AREA_M2
    assert areas(None, None) == [0.0, 0.0]


def test_the_area_in_contact_gaps_is_unknown_with_the_surface() -> None:
    box = _box((0, 0, 0), (4, 4, 4))
    faces = box.faces.copy()
    faces[0] = faces[0][::-1]
    turned = SurfaceMesh.from_arrays(box.vertices_m, faces)
    (interface,) = _domain(_body("casting", CASTING, turned)).interfaces
    assert interface.surface_area_m2 is None
    assert interface.contact_gap_area_m2 is None


@pytest.mark.parametrize(("bottom", "top"), [(10.3, 10.7), (10.4, 11.1)])
def test_a_narrow_gap_that_the_grid_opens_keeps_its_surface(bottom: float, top: float) -> None:
    # Two boxes with a gap around the layer of voxel centers at 10.5 cells: the grid has a layer of
    # sand there, so the faces on both sides count, and so does the surface. The second gap reaches
    # into the next layer, which is metal: only the middle of the gap tells for both sides.
    low = _imported(_box((0, 0, 0), (20, 20, bottom)), 0.9 * H)
    high = _imported(_box((0, 0, top), (20, 20, 21)), 0.9 * H)
    result = _domain(_body("casting", CASTING, low), _body("riser", RISER, high))
    for interface, height in zip(result.interfaces, (bottom, 21 - top), strict=True):
        assert interface.voxel_area_m2 == pytest.approx((2 * 400 + 80 * 10) * H**2)
        assert interface.contact_gap_area_m2 == 0.0
        assert interface.surface_area_m2 == pytest.approx((2 * 400 + 80 * height) * H**2)


def test_a_gap_wider_than_the_deflection_keeps_its_surface() -> None:
    # As above, a gap of 0.2 cells between flat faces, 144 faces on each side.
    casting = _box((0, 0, 0), (20, 20, 19.9))
    riser = _body("riser", RISER, _box((4, 4, 20.1), (16, 16, 30.1)))
    counted = {}
    for name, deflection_m in (("wider", 0.15 * H), ("no wider", 0.25 * H)):
        body = _body("casting", CASTING, _imported(casting, deflection_m))
        counted[name] = _totals(_domain(body, riser))[1]
    # The edge of the contact, 48 cells long, is found to half the distance of two sample points.
    strip = 48 * H**2 / surface_attribution.SURFACE_SAMPLES_PER_VOXEL_EDGE / 2
    assert counted["wider"] - counted["no wider"] == pytest.approx(288 * H**2, abs=strip)


def _uncertain(result: GeneratedMaterialDomain) -> list[RuleWarning]:
    quantity = material_domain.INTERFACE_RATIO_UNCERTAINTY_QUANTITY
    return [warning for warning in result.warnings if warning.quantity == quantity]


@pytest.mark.parametrize(
    ("diameter", "length", "told"),
    [(16, 12, True), (16, 10, None), (12, 8, None), (8, 12, True), (8, 8, None), (6, 6, False)],
)
def test_staircase_of_a_short_round_gate_is_never_silent(
    diameter: int, length: int, told: bool | None
) -> None:
    # A round ingate between two blocks. Only its side meets the mold: 4 d l of voxel faces on
    # pi d l, 4 / pi = 1.27 times the surface. The border at both ends blurs the surface of a
    # short gate; the staircase is then not told as a number, but it is not left out either.
    # ``told`` is None where either warning is right.
    gate = _cylinder(diameter / 2 * H, 0.0, length * H)
    low = _box((-20, -20, -20), (20, 20, 0))
    high = _box((-20, -20, length), (20, 20, length + 20))
    result = _domain(
        _body("casting", CASTING, low),
        _body("riser", RISER, high),
        _body("gate", GATING, gate),
    )
    (interface,) = [i for i in result.interfaces if i.category is GATING]
    # The projection of so few cells is counted to a tenth.
    assert interface.voxel_area_m2 == pytest.approx(4 * diameter * length * H**2, rel=0.1)
    differ, uncertain = _interface_warnings(result), _uncertain(result)
    assert len(differ) + len(uncertain) == 1
    assert "the gating" in (differ + uncertain)[0].message
    if told is not None:
        assert len(differ) == told
    for warning in differ:
        assert warning.value == pytest.approx(4 / math.pi, rel=0.1)
        assert "too large" in warning.message
    for warning in uncertain:
        assert interface.area_ratio is not None
        assert interface.surface_area_m2 is not None
        assert warning.valid_range is not None
        assert warning.valid_range.max == pytest.approx(abs(interface.area_ratio - 1.0))
        relative = interface.surface_tolerance_m2 / interface.surface_area_m2
        assert warning.value == pytest.approx(relative, abs=1e-5)
        assert warning.valid_range.max < relative


def test_staircase_of_a_short_turned_gate_is_never_silent() -> None:
    # A square ingate of 6 x 6 cells and 3 cells height on a casting, turned by 45 degrees: its
    # four sides show sqrt(2) times their area, its top is exact.
    half = 3 * H
    block = _box((-3, -3, 0), (3, 3, 3))
    turn = Rotation.from_euler("z", 45, degrees=True).as_matrix()
    gate = SurfaceMesh.from_arrays(np.asarray(block.vertices_m) @ turn.T, block.faces)
    casting = _body("casting", CASTING, _box((-10, -10, -20), (10, 10, 0)))
    result = _domain(casting, _body("gate", GATING, gate))
    ratio = (72 * math.sqrt(2) + 36) / (72 + 36)
    (interface,) = [i for i in result.interfaces if i.category is GATING]
    assert interface.area_ratio == pytest.approx(ratio, rel=0.15)
    assert interface.surface_area_m2 == pytest.approx(
        3 * (2 * half) ** 2, abs=interface.surface_tolerance_m2
    )
    (warning,) = _interface_warnings(result) + _uncertain(result)
    assert "the gating" in warning.message


def test_a_region_on_the_grid_planes_has_no_uncertain_ratio() -> None:
    # The same square ingate along the grid has no staircase, so nothing can be hidden; half a
    # cell off the grid planes its side area is no longer exact. The spacing differs per axis.
    spacing = (0.004, 0.005, 0.01)
    casting = _body("casting", CASTING, _box((0, 0, 0), (0.08, 0.1, 0.1), 1.0))
    for shift, count in ((0.0, 0), (0.5, 1)):
        x, y = 0.024 + shift * spacing[0], 0.03
        gate = _box((x, y, 0.1), (x + 0.024, y + 0.03, 0.13), 1.0)
        result = _domain(casting, _body("gate", GATING, gate), lattice=_lattice(spacing))
        assert _interface_warnings(result) == []
        assert len(_uncertain(result)) == count


def test_float32_faces_lie_on_the_grid_planes() -> None:
    # An STL file rounds 21 x 0.0051 m; the block still has no staircase.
    h = 0.0051
    boxes = [_box((0, 0, 0), (21, 21, 21), h), _box((5, 5, 21), (13, 13, 30), h)]
    rounded = [
        SurfaceMesh.from_arrays(np.asarray(mesh.vertices_m, dtype=np.float32), mesh.faces)
        for mesh in boxes
    ]
    result = _domain(
        _body("casting", CASTING, rounded[0]),
        _body("riser", RISER, rounded[1]),
        lattice=_lattice(h),
    )
    assert result.warnings == ()


def _prism(corners: list[tuple[int, int]], low: float, high: float) -> SurfaceMesh:
    """A convex polygon in the xy plane, counterclockwise, between two heights, in cells."""
    n = len(corners)
    vertices = [(x * H, y * H, z * H) for z in (low, high) for x, y in corners]
    faces = [(0, i + 1, i) for i in range(1, n - 1)]
    faces += [(n, n + i, n + i + 1) for i in range(1, n - 1)]
    for i in range(n):
        j = (i + 1) % n
        faces += [(i, j, n + j), (i, n + j, n + i)]
    return SurfaceMesh.from_arrays(vertices, faces)


def test_interface_is_split_by_the_mold_material_with_every_face_counted_once() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    chill = _body("chill", CHILL, _box((0, 0, -4), (10, 6, 0)), CHILL_METAL)
    result = _domain(casting, chill, sand_cells=6)
    table = result.domain.table
    (interface,) = result.interfaces
    chill_id = table.material_id(CHILL, CHILL_METAL)
    sand_id = table.material_id(SAND, FILLING_SAND)
    assert dict(interface.mold_areas_m2) == pytest.approx(
        {chill_id: 60 * H**2, sand_id: 540 * H**2}
    )
    # The chill of 10 x 6 x 4 cells: 248 faces, 60 of them on the casting.
    assert result.domain.face_area_m2(sand_id, chill_id) == pytest.approx(188 * H**2)
    assert result.domain.face_area_m2(chill_id, sand_id) == pytest.approx(188 * H**2)
    assert result.domain.face_area_m2(chill_id, 200) == 0.0


def test_face_areas_match_a_count_face_by_face(monkeypatch: pytest.MonkeyPatch) -> None:
    # Random IDs, faces counted one at a time, for any slab size.
    rng = np.random.default_rng(2178)
    ids = rng.integers(0, 4, (5, 4, 6)).astype(np.uint8)
    table = MaterialTable.of([(CASTING, ALLOY), (SAND, FILLING_SAND), (CHILL, CHILL_METAL)])
    spacing = (0.1, 0.2, 0.5)
    face = (0.2 * 0.5, 0.1 * 0.5, 0.1 * 0.2)
    expected: dict[tuple[int, int], float] = {}
    for index in np.ndindex(5, 4, 6):
        for axis in range(3):
            other = list(index)
            other[axis] += 1
            if other[axis] < ids.shape[axis]:
                pair = sorted((int(ids[index]), int(ids[tuple(other)])))
                key = (pair[0], pair[1])
                expected[key] = expected.get(key, 0.0) + face[axis]
    for slab in (1, 24, 50, 1 << 20):
        monkeypatch.setattr(material_domain, "_SLAB_CELLS", slab)
        domain = MaterialDomain(ids, (0.0, 0.0, 0.0), spacing, table)
        for first in range(4):
            assert domain.cells_of(first) == int(np.count_nonzero(ids == first))
            for second in range(first + 1, 4):
                area = domain.face_area_m2(first, second)
                assert area == pytest.approx(expected.get((first, second), 0.0))


# Warnings ------------------------------------------------------------------------------


def test_chill_cut_by_a_single_cell_is_reported() -> None:
    # The chill leaves the sand of 4 cells by one layer of one cell.
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    chill = SurfaceMesh.from_arrays(
        np.concatenate(
            [
                _box((0, 0, -4), (10, 10, 0)).vertices_m,
                _box((3, 3, -5), (4, 4, -4)).vertices_m,
            ]
        ),
        np.concatenate([_box((0, 0, 0), (1, 1, 1)).faces + 8 * n for n in range(2)]),
    )
    result = _domain(casting, _body("chill", CHILL, chill, CHILL_METAL))
    cut = [w for w in result.warnings if w.quantity == material_domain.CUT_BODY_QUANTITY]
    assert [warning.value for warning in cut] == [1.0]
    assert "cuts off 1 cell of" in cut[0].message


def test_chill_that_leaves_the_box_is_reported_and_sand_is_not() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    chill = _body("chill", CHILL, _box((0, 0, -7), (10, 10, 0)), CHILL_METAL)
    facing = _body("facing", SAND, _box((-20, -20, -20), (30, 30, 30)), OTHER_SAND)
    result = _domain(casting, chill, facing, sand_cells=4)
    (warning,) = result.warnings
    assert warning.quantity == material_domain.CUT_BODY_QUANTITY
    assert warning.value == 300  # three of its seven layers
    assert "'chill'" in warning.message
    assert result.bodies[1].outside_count == 300
    assert result.bodies[1].cell_count == 400
    assert result.bodies[2].outside_count == 50**3 - 18**3
    assert _cells(result, SAND, FILLING_SAND) == 0


@pytest.mark.parametrize(
    ("low", "high", "reason"),
    [
        ((2, 2, 2), (6, 6, 6), "cover it"),
        ((0, 0, 40), (10, 10, 50), "outside the box"),
        ((0, 0, 10.6), (10, 10, 11.4), "too coarse"),
    ],
)
def test_body_without_a_cell_is_reported(low: Triple, high: Triple, reason: str) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    result = _domain(casting, _body("chill", CHILL, _box(low, high), CHILL_METAL))
    (warning,) = result.warnings
    assert warning.quantity == material_domain.BODY_CELLS_QUANTITY
    assert reason in warning.message
    assert result.bodies[1].cell_count == 0


def test_body_the_grid_does_not_resolve_is_reported_by_name() -> None:
    # A sleeve wall of two cells is on the grid with too few cells across it; a chill with a
    # fin thinner than a cell, between two layers of centers, loses the fin.
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))
    wall = _body("wall", SLEEVE, _box((0, 0, 10), (10, 10, 12)), SLEEVE_STUFF)
    thin = [w for w in _domain(casting, wall).warnings if w.quantity == THIN_SECTION_QUANTITY]
    assert len(thin) == 1
    assert thin[0].message.startswith("body 'wall': ")

    block, fin = _box((0, 0, 10), (10, 10, 16)), _box((0, 3.6, 16), (10, 4.4, 26))
    union = SurfaceMesh.from_arrays(
        np.concatenate([block.vertices_m, fin.vertices_m]),
        np.concatenate([block.faces, fin.faces + len(block.vertices_m)]),
    )
    result = _domain(casting, _body("finned", CHILL, union, CHILL_METAL), sand_cells=18)
    lost = [w for w in result.warnings if w.quantity == UNRESOLVED_SURFACE_QUANTITY]
    assert len(lost) == 1
    assert "'finned'" in lost[0].message


def test_inconsistent_triangles_are_reported() -> None:
    cube = _box((0, 0, 0), (10, 10, 10))
    faces = np.array(cube.faces)
    faces[0] = faces[0][::-1]
    broken = SurfaceMesh.from_arrays(np.asarray(cube.vertices_m), faces)
    result = _domain(_body("cube", CASTING, broken))
    assert material_domain.BODY_ORIENTATION_QUANTITY in _quantities(result)
    assert _cells(result, CASTING, ALLOY) == 1000


def test_inverted_riser_in_a_casting_is_not_a_void() -> None:
    # The riser reaches 4 cells into the casting with its normals pointing inwards.
    casting = _body("casting", CASTING, _box((0, 0, 0), (20, 20, 20)))
    riser = _box((4, 4, 8), (16, 16, 26))
    inverted = SurfaceMesh.from_arrays(np.asarray(riser.vertices_m), riser.faces[:, ::-1])
    right, wrong = (_domain(casting, _body("riser", RISER, m)) for m in (riser, inverted))
    assert wrong.domain.material_ids_sha256 == right.domain.material_ids_sha256
    for a, b in zip(right.interfaces, wrong.interfaces, strict=True):
        assert a.surface_area_m2 == pytest.approx(b.surface_area_m2, rel=1e-9)


def test_bodies_far_from_the_origin_are_reported() -> None:
    result = _domain(_body("cube", CASTING, _box((40000, 0, 0), (40010, 10, 10))))
    assert "coordinate_band_voxels" in _quantities(result)
    assert _cells(result, CASTING, ALLOY) == 1000


# The table and the input ---------------------------------------------------------------


def test_table_numbers_do_not_depend_on_the_order_of_the_bodies() -> None:
    contents = [
        (SAND, FILLING_SAND),
        (CHILL, CHILL_METAL),
        (CASTING, ALLOY),
        (SAND, OTHER_SAND),
        (RISER, ALLOY),
        (SAND, FILLING_SAND),
    ]
    table = MaterialTable.of(contents)
    assert table == MaterialTable.of(contents[::-1])
    assert [entry.material_id for entry in table.entries] == [1, 2, 3, 4, 5]
    # One alloy with two IDs, two sands with two IDs.
    assert table.metal_ids == (
        table.material_id(CASTING, ALLOY),
        table.material_id(RISER, ALLOY),
    )
    assert len(table.ids_of(SAND)) == 2
    assert table.alloy == ALLOY
    assert set(table.mold_ids) | set(table.metal_ids) == {1, 2, 3, 4, 5}
    assert table[table.material_id(CHILL, CHILL_METAL)].category is CHILL
    for missing in (0, 6):
        with pytest.raises(KeyError):
            table[missing]
    with pytest.raises(KeyError):
        table.material_id(GATING, ALLOY)
    assert MaterialTable.of([(SAND, FILLING_SAND)]).alloy is None


def test_table_holds_at_most_255_materials() -> None:
    sands = [(SAND, f"fictitious_sand_{n}") for n in range(255)]
    assert MaterialTable.of(sands).entries[-1].material_id == 255
    with pytest.raises(ValueError, match="at most 255"):
        MaterialTable.of([*sands, (CASTING, ALLOY)])


def test_table_rejects_invalid_entries() -> None:
    with pytest.raises(ValueError, match="one alloy"):
        MaterialTable.of([(CASTING, ALLOY), (RISER, "fictitious_other_alloy")])
    with pytest.raises(ValueError, match="used once"):
        MaterialTable((MaterialEntry(1, ALLOY, CASTING), MaterialEntry(1, FILLING_SAND, SAND)))
    for number in (0, 256, -1):
        with pytest.raises(ValueError, match="material_id must be from 1 to 255"):
            MaterialEntry(number, ALLOY, CASTING)
    with pytest.raises(TypeError, match="integer"):
        MaterialEntry(True, ALLOY, CASTING)
    for material in ("", "Steel", "1sand", "a b", "a\n", 3):
        with pytest.raises(ValueError, match="id of a material"):
            MaterialEntry(1, material, SAND)  # type: ignore[arg-type]


def test_material_ids_follow_the_pattern_of_the_materials_data() -> None:
    assert f"^{material_domain._MATERIAL_PATTERN.pattern}$" == core_materials._ID_PATTERN


def test_domain_is_immutable_and_checks_its_input() -> None:
    table = MaterialTable.of([(CASTING, ALLOY), (SAND, FILLING_SAND)])
    ids = np.ones((2, 3, 4), dtype=np.uint8)
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), table)
    ids[0, 0, 0] = 2  # the domain keeps its own copy
    assert domain.cells_of(1) == 24
    with pytest.raises(ValueError, match="read-only"):
        domain.material_ids[0, 0, 0] = 2
    with pytest.raises(dataclasses.FrozenInstanceError):
        domain.origin_m = (1.0, 0.0, 0.0)  # type: ignore[misc]
    # A read-only view of an array that can still change is copied too.
    view = ids.view()
    view.flags.writeable = False
    viewed = MaterialDomain(view, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), table)
    ids[:] = 2
    assert viewed.material_ids[1, 1, 1] == 1

    def build(array: NDArray[np.generic], spacing: Triple = (1.0, 1.0, 1.0)) -> MaterialDomain:
        return MaterialDomain(array, (0.0, 0.0, 0.0), spacing, table)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="uint8"):
        build(np.ones((2, 2, 2), dtype=np.int64))
    with pytest.raises(ValueError, match="3-D"):
        build(np.ones((2, 2), dtype=np.uint8))
    with pytest.raises(ValueError, match="empty"):
        build(np.ones((0, 2, 2), dtype=np.uint8))
    with pytest.raises(ValueError, match=r"table does not: \[3, 7\]"):
        build(np.array([[[1, 3, 7, 0]]], dtype=np.uint8))
    with pytest.raises(ValueError, match="positive"):
        build(np.ones((2, 2, 2), dtype=np.uint8), (1.0, 0.0, 1.0))
    with pytest.raises(ValueError, match="no area"):
        domain.face_area_m2(1, 1)
    for number in (-1, 256):
        with pytest.raises(ValueError, match="from 0 to 255"):
            domain.cells_of(number)


def test_sand_thickness_is_required_and_checked() -> None:
    bodies = [_body("cube", CASTING, _box((0, 0, 0), (4, 4, 4)))]
    with pytest.raises(TypeError, match="sand_thickness_m"):
        generate_material_domain(bodies, _lattice(), sand_material=FILLING_SAND)  # type: ignore[call-arg]

    def build(thickness: object) -> None:
        generate_material_domain(
            bodies,
            _lattice(),
            sand_thickness_m=thickness,  # type: ignore[arg-type]
            sand_material=FILLING_SAND,
        )

    for value in (-0.01, math.nan, math.inf, [(1.0, 1.0), (1.0, -1.0), (1.0, 1.0)]):
        with pytest.raises(ValueError, match="finite and not negative"):
            build(value)
    for zeros in (0.0, np.zeros((3, 2))):
        with pytest.raises(ValueError, match="0 on every side"):
            build(zeros)
    for wrong_shape in ([0.01, 0.01, 0.01], [0.01, 0.01], [[0.01] * 3] * 2):
        with pytest.raises(ValueError, match="a pair"):
            build(wrong_shape)
    for wrong_type in (True, "0.01", None):
        with pytest.raises(TypeError, match="real number"):
            build(wrong_type)


def test_bodies_are_checked() -> None:
    cube = _box((0, 0, 0), (4, 4, 4))
    casting = _body("cube", CASTING, cube)
    with pytest.raises(ValueError, match="at least one metal body"):
        _domain(_body("chill", CHILL, cube, CHILL_METAL))
    with pytest.raises(ValueError, match="name of its own"):
        _domain(casting, _body("cube", RISER, cube))
    with pytest.raises(ValueError, match="one alloy"):
        _domain(casting, _body("riser", RISER, cube, "fictitious_other_alloy"))
    with pytest.raises(ValueError, match="needs a name"):
        _body(" ", CASTING, cube)
    with pytest.raises(ValueError, match="material of body 'cube'"):
        _body("cube", CASTING, cube, "Not An Id")
    with pytest.raises(ValueError, match="no voxel center lies inside the metal"):
        _domain(_body("flake", CASTING, _box((0, 0, 0.6), (4, 4, 1.4))))
    hole = SurfaceMesh.from_arrays(np.asarray(cube.vertices_m), cube.faces[1:])
    with pytest.raises(OpenSurfaceError, match="body 'cube'"):
        _domain(_body("cube", CASTING, hole))
    # A void drawn twice takes away more than the whole cube.
    void = _box((0.2, 0.2, 0.2), (3.8, 3.8, 3.8))
    vertices = [np.asarray(mesh.vertices_m) for mesh in (cube, void, void)]
    faces = [cube.faces, void.faces[:, ::-1] + 8, void.faces[:, ::-1] + 16]
    twice = SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces), merge_vertices=False)
    with pytest.raises(NegativeMaterialError, match="body 'cube': parts of the model take away"):
        _domain(_body("cube", CASTING, twice))


def test_cell_limit_holds_for_the_domain_and_for_each_body() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 10)))

    def build(max_cells: int, *others: DomainBody, sand_cells: int = 4) -> GeneratedMaterialDomain:
        return generate_material_domain(
            [casting, *others],
            _lattice(),
            sand_thickness_m=sand_cells * H,
            sand_material=FILLING_SAND,
            max_cells=max_cells,
        )

    assert build(18**3).domain.cell_count == 18**3
    with pytest.raises(CellLimitError, match="the domain would have 5832 cells"):
        build(18**3 - 1)
    # Refused before anything of this size is allocated.
    with pytest.raises(CellLimitError, match="the domain"):
        build(10**8, sand_cells=10**7)
    long_bar = _body("bar", CHILL, _box((0, 0, 0), (10**6, 100, 100)), CHILL_METAL)
    with pytest.raises(CellLimitError, match="the box of body 'bar'"):
        build(10**8, long_bar)
    # Sand is not what makes the box of a body large.
    with pytest.raises(CellLimitError, match="cut the body") as raised:
        build(10**8, long_bar)
    assert "less sand" not in str(raised.value)
    with pytest.raises(TypeError, match="max_cells"):
        build(1e8)  # type: ignore[arg-type]


def test_wrong_kinds_of_input_are_named() -> None:
    cube = _box((0, 0, 0), (4, 4, 4))
    generated = generate_voxel_grid(cube, H)
    with pytest.raises(TypeError, match=r"lattice.*GeneratedVoxelGrid.*\.grid"):
        _domain(_body("cube", CASTING, cube), lattice=generated)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="surface_mesh of body 'cube'"):
        _body("cube", CASTING, None)  # type: ignore[arg-type]


# Reproducibility and memory ------------------------------------------------------------


def test_provenance_is_json_and_reproducible() -> None:
    def build() -> GeneratedMaterialDomain:
        return _domain(
            _body("casting", CASTING, t0.sphere(0.03).mesh),
            _body("chill", CHILL, _box((-4, -4, -9), (4, 4, -5)), CHILL_METAL),
        )

    first, second = build(), build()
    stored = json.loads(json.dumps(first.to_provenance(), allow_nan=False))
    assert stored == second.to_provenance()
    assert stored["kind"] == "material_domain"
    assert sum(entry["cells"] for entry in stored["materials"]) == first.domain.cell_count
    assert {entry["category"] for entry in stored["materials"]} == {"casting", "chill", "sand"}
    generation = stored["generation"]
    assert generation["interfaces"][0]["area_ratio"] == first.interfaces[0].area_ratio
    assert [body["name"] for body in generation["bodies"]] == ["casting", "chill"]
    assert len(generation["warnings"]) == len(first.warnings) > 0


def test_voxel_grid_of_the_metal_keeps_the_lattice() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    riser = _body("riser", RISER, _box((0, 0, 4), (4, 4, 8)))
    domain = _domain(casting, riser).domain
    grid = domain.voxel_grid(CASTING, RISER)
    assert grid.inside_count == 128
    assert grid.origin_m == domain.origin_m
    assert grid.spacing_m == domain.spacing_m
    assert grid.shape == domain.shape


def test_mold_cells_cost_one_byte_each(monkeypatch: pytest.MonkeyPatch) -> None:
    # A small casting in much sand: 124^3 cells of domain, about 1.9 million. Beyond the one
    # byte per cell there is the box of the body (the bound of the grid generator) and what
    # does not grow with the domain: the samples of the checks and the slabs, made small here.
    monkeypatch.setattr(material_domain, "_SLAB_CELLS", 1 << 14)
    body = _body("cube", CASTING, _box((0, 0, 0), (24, 24, 24)))
    fixed = 26**3 * PEAK_BYTES_PER_CELL
    peaks = {}
    _domain(body)  # imports and caches first
    for sand_cells in (10, 50):
        tracemalloc.start()
        try:
            result = _domain(body, sand_cells=sand_cells)
            peaks[result.domain.cell_count] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    (small, small_peak), (large, large_peak) = sorted(peaks.items())
    assert large == 124**3
    assert small == 44**3
    # The checks of the body set the peak of the small domain.
    assert large_peak <= large + max(small_peak, fixed)


# Open tops -----------------------------------------------------------------------------


def _open(
    *bodies: DomainBody,
    names: tuple[str, ...],
    up: ArrayLike | None = (0.0, 0.0, 1.0),
    sand_cells: float = 4,
    lattice: GridLayout | None = None,
) -> GeneratedMaterialDomain:
    return generate_material_domain(
        bodies,
        _lattice() if lattice is None else lattice,
        sand_thickness_m=sand_cells * H,
        sand_material=FILLING_SAND,
        open_tops=names,
        up=up,
    )


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("upwards", [True, False])
def test_there_is_no_mold_above_an_open_top(axis: int, upwards: bool) -> None:
    # A box of 4 x 5 x 6 cells in 4 cells of sand on each side.
    size = (4, 5, 6)
    casting = _body("casting", CASTING, _box((0, 0, 0), (4.0, 5.0, 6.0)))
    up = np.zeros(3)
    up[axis] = 3.0 if upwards else -3.0
    result = _open(casting, names=("casting",), up=up)
    ids = result.domain.material_ids
    assert ids.shape == (12, 13, 14)
    shaft = [slice(4, 4 + n) for n in size]
    shaft[axis] = slice(4 + size[axis], None) if upwards else slice(0, 4)
    expected = np.zeros(ids.shape, dtype=bool)
    expected[tuple(shaft)] = True
    np.testing.assert_array_equal(ids == 0, expected)

    top_cells = 4 * 5 * 6 // size[axis]
    metal = result.domain.table.material_id(CASTING, ALLOY)
    assert result.domain.face_area_m2(metal, 0) == pytest.approx(top_cells * H * H)
    [top] = result.open_tops
    assert (top.axis, top.upwards, top.name, top.material_id) == (axis, upwards, "casting", metal)
    assert top.voxel_area_m2 == pytest.approx(top_cells * H * H)
    assert top.surface_area_m2 == pytest.approx(top_cells * H * H)
    # The rest of the surface, 2 * (4*5 + 4*6 + 5*6) = 148 faces with the top, meets the mold.
    [interface] = result.interfaces
    assert interface.voxel_area_m2 == pytest.approx((148 - top_cells) * H * H)
    assert interface.surface_area_m2 == pytest.approx((148 - top_cells) * H * H)
    assert result.warnings == ()
    sign = "+" if upwards else "-"
    assert result.to_provenance()["generation"]["open_tops"][0]["up"] == f"{sign}{'xyz'[axis]}"


def test_only_the_named_body_is_open() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (10, 10, 4)))
    low = _body("low", RISER, _box((0, 0, 4), (4, 4, 8)))
    high = _body("high", RISER, _box((6, 6, 4), (10, 10, 12)))
    closed = _domain(casting, low, high)
    assert closed.open_tops == ()
    assert closed.domain.cells_of(0) == 0
    one = _open(casting, low, high, names=("high",))
    # 4 x 4 columns through the 4 cells of sand above the highest metal.
    assert one.domain.cells_of(0) == 16 * 4
    both = _open(casting, low, high, names=("high", "low"))
    assert both.domain.cells_of(0) == 16 * 4 + 16 * 8
    # In the order of the bodies.
    assert [top.name for top in both.open_tops] == ["low", "high"]
    ids = both.domain.material_ids
    np.testing.assert_array_equal(ids[ids != 0], closed.domain.material_ids[ids != 0])


def test_a_shoulder_below_the_open_level_stays_under_mold() -> None:
    lower, upper = _box((0, 0, 0), (8, 8, 4)), _box((2, 2, 2), (6, 6, 8))
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([lower.vertices_m, upper.vertices_m]),
        np.concatenate([lower.faces, upper.faces + len(lower.vertices_m)]),
    )
    result = _open(_body("riser", RISER, mesh), names=("riser",))
    assert result.domain.cells_of(0) == 16 * 4
    assert result.open_tops[0].surface_area_m2 == pytest.approx(16 * H * H)


def test_the_staircase_of_a_round_open_top_is_reported() -> None:
    solid = t0.cylinder(0.05, 0.06)
    grid = generate_voxel_grid(solid.mesh, H).grid
    result = generate_material_domain(
        [_body("riser", RISER, solid.mesh)],
        grid,
        sand_thickness_m=4 * H,
        sand_material=FILLING_SAND,
        open_tops=["riser"],
        up=[0, 0, 1],
    )
    [top] = result.open_tops
    # The polygon of 256 sides has n/2 * r^2 * sin(2 pi / n) of area.
    area_m2 = 128 * 0.05**2 * np.sin(2 * np.pi / 256)
    assert top.surface_area_m2 == pytest.approx(area_m2, rel=1e-6)
    columns = np.count_nonzero(grid.mask.any(axis=2))
    assert top.voxel_area_m2 == pytest.approx(columns * H * H)
    [warning] = [
        w for w in result.warnings if w.quantity == material_domain.OPEN_TOP_AREA_RATIO_QUANTITY
    ]
    assert warning.value == pytest.approx(columns * H * H / area_m2, rel=1e-6)
    [interface] = result.interfaces
    side_and_bottom_m2 = solid.mesh.area_m2 - area_m2
    assert interface.surface_area_m2 == pytest.approx(side_and_bottom_m2, rel=1e-6)


def _joined(*meshes: SurfaceMesh) -> SurfaceMesh:
    """One body of several shells."""
    first = np.cumsum([0, *(len(mesh.vertices_m) for mesh in meshes)])
    return SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh in meshes]),
        np.concatenate([mesh.faces + n for mesh, n in zip(meshes, first, strict=False)]),
        merge_vertices=False,
    )


def _shaped_top(height_m: Callable[[NDArray[np.float64]], NDArray[np.float64]]) -> SurfaceMesh:
    """A box of 8 x 8 x 8 cells with small triangles, whose top is raised by ``height_m``."""
    box = trimesh.creation.box(bounds=[[0.0] * 3, [8 * H] * 3]).subdivide().subdivide().subdivide()
    vertices = np.array(box.vertices)
    top = vertices[:, 2] > 8 * H - 1e-9
    vertices[top, 2] += height_m(vertices[top])
    return SurfaceMesh.from_arrays(vertices, box.faces)


@pytest.mark.parametrize(
    ("name", "height_m"),
    [
        ("tilted by 1e-5", lambda v: 1e-5 * v[:, 0]),
        ("tilted by 1.9 %", lambda v: 0.019 * v[:, 0]),
        ("dome of 10 m", lambda v: -((v[:, 0] - 0.02) ** 2 + (v[:, 1] - 0.02) ** 2) / 20.0),
    ],
)
@pytest.mark.parametrize("fine", [True, False])
def test_a_top_that_is_level_for_the_grid_is_open(name: str, height_m: Any, fine: bool) -> None:
    mesh = _shaped_top(height_m)
    if not fine:
        box = _box((0, 0, 0), (8, 8, 8))
        vertices = box.vertices_m.copy()
        top = vertices[:, 2] > 0.02
        vertices[top, 2] += height_m(vertices[top])
        mesh = SurfaceMesh.from_arrays(vertices, box.faces)
    result = _open(_body("riser", RISER, mesh), names=("riser",))
    [top_of] = result.open_tops
    assert top_of.voxel_area_m2 == pytest.approx(64 * H * H), name
    assert top_of.surface_area_m2 == pytest.approx(64 * H * H, rel=1e-6), name
    assert material_domain.OPEN_TOP_AREA_RATIO_QUANTITY not in _quantities(result)


@pytest.mark.parametrize(
    ("height_m", "message"),
    [
        (lambda v: 0.021 * v[:, 0], "not flat"),
        (lambda v: 0.05 * v[:, 0], "not flat"),
        (lambda v: v[:, 0], "not flat"),
        # Level over a strip one cell wide, then down.
        (lambda v: -0.05 * np.maximum(v[:, 0] - H, 0.0), "not flat"),
        # A point that no cell center meets.
        (lambda v: np.where(np.hypot(v[:, 0] - 0.02, v[:, 1] - 0.02) < 1e-9, 3 * H, 0.0), None),
    ],
)
def test_a_top_that_is_not_level_is_refused(height_m: Any, message: str | None) -> None:
    body = _body("riser", RISER, _shaped_top(height_m))
    with pytest.raises(ValueError, match=message or r"not flat|too thin for the grid"):
        _open(body, names=("riser",))


def _two_levels(left: float, right: float) -> SurfaceMesh:
    """A box of 8 x 8 cells whose halves, which touch, end at two heights in cells."""
    return _joined(_box((0, 0, 0), (4, 8, left)), _box((4, 0, 0), (8, 8, right)))


def test_a_step_that_the_grid_cannot_show_belongs_to_the_top() -> None:
    # A step of 0.4 cells in one layer: 64 cells are open, and both levels have their area.
    result = _open(_body("riser", RISER, _two_levels(4.0, 4.4)), names=("riser",))
    assert result.open_tops[0].voxel_area_m2 == pytest.approx(64 * H * H)
    assert result.open_tops[0].surface_area_m2 == pytest.approx(64 * H * H)
    # 0.6 cells higher is a shoulder: the lower half stays under mold.
    [top] = _open(_body("riser", RISER, _two_levels(4.0, 4.6)), names=("riser",)).open_tops
    assert top.voxel_area_m2 == pytest.approx(32 * H * H)
    assert top.surface_area_m2 == pytest.approx(32 * H * H)
    # A rib that has no cell of its own stands 5 cells higher.
    rib = _joined(_box((0, 0, 0), (8, 8, 4)), _box((2.6, 0, 2), (3.4, 8, 9)))
    with pytest.raises(ValueError, match="too thin for the grid"):
        _open(_body("riser", RISER, rib), names=("riser",))


def test_the_top_reaches_half_a_cell_down() -> None:
    # Both levels are in the layer of cells with their centers at 3.5.
    [top] = _open(_body("riser", RISER, _two_levels(3.95, 4.4)), names=("riser",)).open_tops
    assert top.surface_area_m2 == pytest.approx(64 * H * H)
    with pytest.raises(ValueError, match="not flat"):
        _open(_body("riser", RISER, _two_levels(3.85, 4.4)), names=("riser",))


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_a_top_on_a_plane_of_cell_centers_is_refused(sign: float) -> None:
    # The halves are 0.2 cells apart, but only one reaches the centers at 4.5.
    mesh = _two_levels(4.4, 4.6)
    if sign < 0.0:
        mesh = SurfaceMesh.from_arrays(
            mesh.vertices_m * [1.0, 1.0, -1.0], mesh.faces[:, ::-1], merge_vertices=False
        )
    with pytest.raises(ValueError, match="plane of cell centers"):
        _open(_body("riser", RISER, mesh), names=("riser",), up=(0, 0, sign))
    # So does a top at 8.5 cells that rises by 40 um over its width.
    tilted = _shaped_top(lambda v: 0.5 * H - 2e-5 + 1e-3 * v[:, 0])
    if sign < 0.0:
        tilted = SurfaceMesh.from_arrays(
            tilted.vertices_m * [1.0, 1.0, -1.0], tilted.faces[:, ::-1]
        )
    with pytest.raises(ValueError, match="plane of cell centers"):
        _open(_body("riser", RISER, tilted), names=("riser",), up=(0, 0, sign))


def _frustum(rings: list[tuple[float, float]]) -> SurfaceMesh:
    """A solid of revolution about z with 128 sides, from (radius, height) in cells."""
    angle = np.linspace(0.0, 2.0 * math.pi, 128, endpoint=False)
    circle = np.stack([np.cos(angle), np.sin(angle)], axis=1)
    points = np.concatenate([np.insert(circle * r, 2, z, axis=1) for r, z in rings])
    points = np.concatenate([points, [[0, 0, rings[0][1]], [0, 0, rings[-1][1]]]])
    a = np.arange(128)
    b = (a + 1) % 128
    faces = [np.stack([b, a, np.full(128, len(points) - 2)], axis=1)]
    for level in range(len(rings) - 1):
        low, high = 128 * level, 128 * (level + 1)
        faces.append(np.stack([a + low, b + low, b + high], axis=1))
        faces.append(np.stack([a + low, b + high, a + high], axis=1))
    last = 128 * (len(rings) - 1)
    faces.append(np.stack([a + last, b + last, np.full(128, len(points) - 1)], axis=1))
    return SurfaceMesh.from_arrays(points * H, np.concatenate(faces))


_DRAFT = 20.0 * math.tan(math.radians(3.0))


@pytest.mark.parametrize(
    "rings",
    [
        [(10.0 + _DRAFT, 0.0), (10.0, 20.0)],  # draft of 3 degrees, wider at the base
        [(10.0 - _DRAFT, 0.0), (10.0, 20.0)],  # wider at the top
        [(10.0, 0.0), (10.0, 19.9), (9.9, 20.0)],  # a chamfer of 0.1 cells
        [(10.0, 0.0), (10.0, 19.6), (9.6, 20.0)],
    ],
)
def test_a_riser_with_draft_or_a_chamfer_has_an_open_top(rings: list[tuple[float, float]]) -> None:
    # Wherever the riser stands on the grid of the casting.
    mesh = _frustum(rings)
    radius = rings[-1][0]
    rng = np.random.default_rng(0)
    for shift in rng.random((12, 3)):
        shift[2] = 0.7 * shift[2] - 0.2  # its top is not on a plane of cell centers
        moved = SurfaceMesh.from_arrays(mesh.vertices_m + shift * H, mesh.faces)
        [top] = _open(_body("riser", RISER, moved), names=("riser",)).open_tops
        polygon = 64.0 * radius**2 * math.sin(2.0 * math.pi / 128)
        assert top.surface_area_m2 == pytest.approx(polygon * H * H, rel=1e-9)
        assert top.area_ratio == pytest.approx(1.0, abs=0.12)


def test_a_dome_is_refused_wherever_it_stands() -> None:
    mesh = t0.sphere(6 * H).mesh
    for shift in np.random.default_rng(1).random((8, 3)):
        moved = SurfaceMesh.from_arrays(mesh.vertices_m + shift * H, mesh.faces)
        with pytest.raises(ValueError, match=r"not flat|too thin|plane of cell centers"):
            _open(_body("ball", RISER, moved), names=("ball",))


@pytest.mark.parametrize("flipped", ["all", "some"])
def test_the_orientation_of_the_triangles_does_not_matter(flipped: str) -> None:
    box = _box((0, 0, 0), (8, 8, 8))
    faces = box.faces.copy()
    chosen = slice(None) if flipped == "all" else slice(None, None, 3)
    faces[chosen] = faces[chosen, ::-1]
    body = _body("riser", RISER, SurfaceMesh.from_arrays(box.vertices_m, faces))
    [top] = _open(body, names=("riser",)).open_tops
    assert top.surface_area_m2 == pytest.approx(64 * H * H)


@pytest.mark.parametrize("block", [1, 7, 1_000_000])
def test_the_triangles_over_the_columns(monkeypatch: pytest.MonkeyPatch, block: int) -> None:
    monkeypatch.setattr(material_domain, "_ROWS_PER_BLOCK", block)
    # A square from 0 to 3 of two triangles, one of them turned around, on 5 x 6 columns.
    square = np.array([[[0, 0], [3, 0], [3, 3]], [[0, 0], [0, 3], [3, 3]]], dtype=np.float64)
    under, inside = material_domain._triangles_over(square, (5, 6))
    expected = np.zeros((5, 6), dtype=int)
    expected[:4, :4] = 1
    expected[range(4), range(4)] = 2  # the diagonal belongs to both
    assert under.tolist() == expected.tolist()
    # Strictly inside: x > y > 0 and x < 3, and the mirror image.
    expected[:] = 0
    expected[2, 1] = expected[1, 2] = 1
    assert inside.tolist() == expected.tolist()
    # Random triangles against the distance from their edges.
    rng = np.random.default_rng(2)
    triangles = rng.uniform(-3.0, 12.0, (40, 3, 2))
    i, j = np.meshgrid(np.arange(9), np.arange(7), indexing="ij")
    distance = np.empty((40, 3, 9, 7))
    for row, corners in enumerate(triangles):
        for side in range(3):
            p, q, other = np.roll(corners, -side, axis=0)
            normal = np.array([p[1] - q[1], q[0] - p[0]]) / math.dist(p, q)
            normal *= np.sign(normal @ (other - p))
            distance[row, side] = normal[0] * (i - p[0]) + normal[1] * (j - p[1])
    within = distance.min(axis=1)
    # Nor beyond the extent of a triangle, where a sharp corner ends.
    low, high = triangles.min(axis=1)[:, :, None, None], triangles.max(axis=1)[:, :, None, None]
    beyond = np.maximum(low - np.stack([i, j]), np.stack([i, j]) - high).max(axis=1)
    within = np.where(beyond > material_domain._COLUMN_EDGE_VOXELS, -np.inf, within)
    near = material_domain._COLUMN_EDGE_VOXELS
    under, inside = material_domain._triangles_over(triangles, (9, 7))
    assert under.tolist() == np.sum(within >= -near, axis=0).tolist()
    assert inside.tolist() == np.sum(within >= near, axis=0).tolist()


@pytest.mark.parametrize("axis", [0, 1])
def test_a_sliver_does_not_reach_past_its_tip(axis: int) -> None:
    # 0.02 degrees wide, from 3.5 to 0.5; the center at 0 lies in line with it.
    sliver = np.array([[[2.0, 0.5], [2.0, 3.5], [2.001, 3.5]]])
    if axis == 0:
        sliver = sliver[:, :, ::-1]
    under, inside = material_domain._triangles_over(sliver, (5, 5))
    expected = np.zeros((5, 5), dtype=int)
    expected[2, 1:4] = 1
    assert under.tolist() == (expected if axis == 1 else expected.T).tolist()
    assert not inside.any()


def test_shells_that_overlap_at_the_top_are_refused_and_touching_ones_are_not() -> None:
    cross = _joined(_box((0, 2, 0), (8, 6, 8)), _box((2, 0, 0), (6, 8, 8)))
    with pytest.raises(ValueError, match="overlap at its open top"):
        _open(_body("riser", RISER, cross), names=("riser",))
    # Shells that overlap below the top are fine, and so are two that touch.
    below = _joined(_box((0, 0, 0), (8, 8, 4)), _box((2, 2, 2), (6, 6, 8)))
    assert _open(_body("riser", RISER, below), names=("riser",)).open_tops
    # They touch in a plane through cell centers.
    halves = _joined(_box((0, 0, 0), (3.5, 8, 8)), _box((3.5, 0, 0), (8, 8, 8)))
    [top] = _open(_body("riser", RISER, halves), names=("riser",)).open_tops
    assert top.surface_area_m2 == pytest.approx(64 * H * H)


def test_the_open_area_leaves_the_region_of_its_body() -> None:
    # A riser of 4 x 4 x 8 cells on a casting of 8 x 8 x 4 cells, in the plane z = 4.
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    riser = _body("riser", RISER, _box((2, 2, 4), (6, 6, 12)))
    result = _open(casting, riser, names=("riser",))
    areas = {i.category: [i.voxel_area_m2, i.surface_area_m2] for i in result.interfaces}
    # The casting: 2 * 64 + 4 * 32 - 16 faces. The riser: 4 * 32, without bottom and top.
    assert areas[CASTING] == pytest.approx([240 * H * H] * 2)
    assert areas[RISER] == pytest.approx([128 * H * H] * 2)


@pytest.mark.parametrize(("axis", "faces"), [(0, 5 * 6), (1, 4 * 6), (2, 4 * 5)])
def test_the_open_area_with_unequal_cell_edges(axis: int, faces: int) -> None:
    spacing_m = np.array([0.002, 0.005, 0.003])
    box = trimesh.creation.box(bounds=[np.zeros(3), np.array([4, 5, 6]) * spacing_m])
    body = _body("riser", RISER, SurfaceMesh.from_arrays(box.vertices, box.faces))
    result = _open(body, names=("riser",), up=np.eye(3)[axis], lattice=_lattice(spacing_m))
    [top] = result.open_tops
    face_m2 = float(np.prod(np.delete(spacing_m, axis)))
    assert top.voxel_area_m2 == pytest.approx(faces * face_m2)
    assert top.surface_area_m2 == pytest.approx(faces * face_m2)
    record = result.to_provenance()["generation"]["open_tops"][0]
    assert record["voxel_area_m2"] == top.voxel_area_m2
    assert record["surface_area_m2"] == top.surface_area_m2


@pytest.mark.parametrize(("radius_cells", "word"), [(1.5, "much"), (1.2, "little")])
def test_the_warning_says_which_way_the_area_is_off(radius_cells: float, word: str) -> None:
    # Around a cell corner, 4 cell centers lie within 0.71 cells and the next 8 at 1.58. Around
    # a cell center, 1 + 4 + 4 lie within 1.42 cells.
    center = 0.5 if word == "much" else 0.0
    mesh = t0.cylinder(radius_cells * H, 8 * H).mesh
    moved = mesh.vertices_m - mesh.bounds_m[0] - [radius_cells * H, radius_cells * H, 0.0]
    moved += np.array([center * H, center * H, 0.0])
    body = _body("riser", RISER, SurfaceMesh.from_arrays(moved, mesh.faces))
    result = _open(body, names=("riser",))
    cells = 9 if word == "much" else 4
    assert result.open_tops[0].voxel_area_m2 == pytest.approx(cells * H * H)
    [warning] = [
        w for w in result.warnings if w.quantity == material_domain.OPEN_TOP_AREA_RATIO_QUANTITY
    ]
    assert f"too {word} heat" in warning.message


def test_an_open_top_needs_little_memory() -> None:
    # 40 x 40 x 4 cells of metal under 1000 cells of sand: 48 * 48 * 1008 cells.
    casting = _body("casting", CASTING, _box((0, 0, 0), (40, 40, 4)))
    thickness_m = np.array([[4, 4], [4, 4], [4, 1000]]) * H

    def peak(names: tuple[str, ...]) -> int:
        tracemalloc.start()
        try:
            generate_material_domain(
                [casting],
                _lattice(),
                sand_thickness_m=thickness_m,
                sand_material=FILLING_SAND,
                open_tops=names,
                up=(0, 0, 1),
            )
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    peak(())  # what the first run leaves behind
    assert peak(("casting",)) < peak(()) + 0.1 * 48 * 48 * 1008


def test_the_names_can_come_from_a_generator() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    names: Any = (name for name in ["casting"])
    assert _open(casting, names=names).domain.cells_of(0) == 16 * 4


def test_a_body_beside_the_shaft_is_no_cover() -> None:
    # The core stands higher than the riser, inside its box but beside its L-shaped top.
    shape = _joined(_box((0, 0, 0), (8, 4, 8)), _box((0, 4, 0), (4, 8, 8)))
    core = _body("core", SAND, _box((4, 4, 0), (8, 8, 12)), OTHER_SAND)
    result = _open(_body("riser", RISER, shape), core, names=("riser",))
    assert result.domain.cells_of(0) == 48 * 4


def test_a_sleeve_around_an_open_riser_is_no_cover() -> None:
    riser = _body("riser", RISER, _box((2, 2, 0), (6, 6, 8)))
    sleeve = _body("sleeve", SLEEVE, _box((0, 0, 0), (8, 8, 8)), SLEEVE_STUFF)
    assert _open(riser, sleeve, names=("riser",)).domain.cells_of(0) == 16 * 4
    lid = _body("sleeve", SLEEVE, _box((0, 0, 0), (8, 8, 9)), SLEEVE_STUFF)
    with pytest.raises(ValueError, match="another body lies above the open top of 'riser'"):
        _open(riser, lid, names=("riser",))


def test_a_top_that_cannot_be_open_is_refused() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    riser = _body("riser", RISER, _box((2, 2, 4), (6, 6, 8)))
    chill = _body("chill", CHILL, _box((0, 0, -2), (8, 8, 0)), CHILL_METAL)
    with pytest.raises(ValueError, match="another body lies above the open top of 'casting'"):
        _open(casting, riser, names=("casting",))
    with pytest.raises(ValueError, match="only metal has an open top"):
        _open(casting, chill, names=("chill",))
    with pytest.raises(ValueError, match="'lid', which is not a body"):
        _open(casting, names=("lid",))
    with pytest.raises(TypeError, match="collection of body names"):
        _open(casting, names="casting")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match=r"not flat|too thin"):
        _open(_body("ball", RISER, t0.sphere(0.03).mesh), names=("ball",))
    tiny = _body("tiny", RISER, _box((2.1, 2.1, 4), (2.3, 2.3, 4.2)))
    with pytest.raises(ValueError, match="has no cell"):
        _open(casting, tiny, names=("tiny",))
    # The casting takes the cells where the two overlap, the top of the riser among them.
    sunk = _body("riser", RISER, _box((2, 2, 0), (10, 6, 4)))
    with pytest.raises(ValueError, match="join the two into one body"):
        _open(casting, sunk, names=("riser",))
    beside = _body("riser", RISER, _box((8, 0, 0), (12, 8, 2)))
    with pytest.raises(ValueError, match="metal lies beside the air"):
        _open(casting, beside, names=("riser",))


@pytest.mark.parametrize(
    ("up", "message"),
    [
        (None, "there is no default"),
        ((0.0, 0.0, 0.0), "other than zero"),
        ((0.0, 0.0, np.inf), "finite"),
        ((0.0, np.nan, 1.0), "finite"),
        ((0.0, 1.0), "must be a vector"),
        ((0.0, 0.01, 1.0), "along an axis"),
    ],
)
def test_up_is_checked(up: ArrayLike | None, message: str) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    with pytest.raises(ValueError, match=message):
        _open(casting, names=("casting",), up=up)
    # Without an open top it is not used.
    assert _open(casting, names=(), up=up).open_tops == ()


def test_an_open_top_holds_its_areas() -> None:
    top = OpenTop("riser", 1, 2, True, 3.0, 2.0)
    assert top.area_ratio == 1.5


def test_up_may_be_a_rounding_error_off_the_axis_and_of_any_length() -> None:
    body = _body("riser", RISER, _box((0, 0, 0), (4, 4, 4)))
    for up in [(1e-7, 0.0, 1.0), (0.0, 0.0, 1e-9), (0.0, 100.0 * 1e-7, 100.0)]:
        assert _open(body, names=("riser",), up=up).open_tops[0].axis == 2
    for up in [(1e-3, 0.0, 1.0), (0.0, 0.1, 100.0)]:
        with pytest.raises(ValueError, match="axis of the grid"):
            _open(body, names=("riser",), up=up)


def test_the_open_tops_are_in_the_order_of_the_bodies() -> None:
    bodies = [_body(n, RISER, _box((8 * k, 0, 0), (8 * k + 4, 4, 4))) for k, n in enumerate("ab")]
    for names in [("a", "b"), ("b", "a")]:
        assert [top.name for top in _open(*bodies, names=names).open_tops] == ["a", "b"]


# Cut faces -----------------------------------------------------------------------------


def _cut(
    *bodies: DomainBody,
    sides: tuple[tuple[int, bool], ...] = ((0, False),),
    lattice: VoxelGrid | GridLayout | None = None,
    **more: Any,
) -> GeneratedMaterialDomain:
    """Four cells of sand, but none on the given sides (axis, whether the maximum side)."""
    sand = np.full((3, 2), 4 * H)
    for axis, at_maximum in sides:
        sand[axis, int(at_maximum)] = 0.0
    return generate_material_domain(
        bodies,
        _lattice() if lattice is None else lattice,
        sand_thickness_m=sand,
        sand_material=FILLING_SAND,
        **more,
    )


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("at_maximum", [True, False])
def test_the_box_ends_at_a_cut_face(axis: int, at_maximum: bool) -> None:
    # A box of 4 x 5 x 6 cells; 148 faces in all, those of the cut do not meet the mold.
    size = (4, 5, 6)
    casting = _body("casting", CASTING, _box((0, 0, 0), (4.0, 5.0, 6.0)))
    result = _cut(casting, sides=((axis, at_maximum),))
    shape = [n + 8 for n in size]
    shape[axis] -= 4
    assert result.domain.shape == tuple(shape)
    layer = np.take(result.domain.mask_of(CASTING), -1 if at_maximum else 0, axis=axis)
    cut_cells = 4 * 5 * 6 // size[axis]
    assert np.count_nonzero(layer) == cut_cells
    assert result.sand_cells[axis] == ((4, 0) if at_maximum else (0, 4))
    [face] = result.cut_faces
    assert (face.name, face.axis, face.at_maximum) == ("casting", axis, at_maximum)
    assert face.voxel_area_m2 == pytest.approx(cut_cells * H * H)
    assert face.surface_area_m2 == pytest.approx(cut_cells * H * H)
    [interface] = result.interfaces
    assert interface.voxel_area_m2 == pytest.approx((148 - cut_cells) * H * H)
    assert interface.surface_area_m2 == pytest.approx((148 - cut_cells) * H * H)
    assert result.warnings == ()
    record = result.to_provenance()["generation"]["cut_faces"][0]
    assert record["side"] == f"{'xyz'[axis]}_{'max' if at_maximum else 'min'}"


def test_half_a_domain_is_half_of_the_whole() -> None:
    def parts(x: float) -> list[DomainBody]:
        return [
            _body("casting", CASTING, _box((x, -4, 0), (6, 4, 4))),
            _body("riser", RISER, _box((max(x, -2.0), -2, 4), (2, 2, 9))),
            _body("chill", CHILL, _box((max(x, -3.0), -3, -2), (3, 3, 0)), CHILL_METAL),
        ]

    whole, half = _domain(*parts(-6.0)), _cut(*parts(0.0))
    np.testing.assert_array_equal(half.domain.material_ids, whole.domain.material_ids[10:])
    assert [face.name for face in half.cut_faces] == ["casting", "riser"]
    for one, two in zip(half.interfaces, whole.interfaces, strict=True):
        assert one.voxel_area_m2 == pytest.approx(two.voxel_area_m2 / 2)
        # The split of the surface between the regions is known to this tolerance only.
        assert one.surface_area_m2 is not None
        assert two.surface_area_m2 is not None
        tolerance_m2 = one.surface_tolerance_m2 + two.surface_tolerance_m2 / 2
        assert one.surface_area_m2 == pytest.approx(two.surface_area_m2 / 2, abs=tolerance_m2)
    assert half.cut_faces[1].surface_area_m2 == pytest.approx(4 * 5 * H * H)
    # The riser and its half are 4 and 2 cells wide, so the half counts as a thin section.
    assert set(_quantities(half)) == set(_quantities(whole)) == {"thin_section_fraction"}


def test_a_metal_body_that_ends_before_the_plane_has_mold_beside_it() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (6, 6, 4)))
    riser = _body("riser", RISER, _box((2, 2, 4), (5, 5, 8)))
    result = _cut(casting, riser)
    assert [face.name for face in result.cut_faces] == ["casting"]
    assert np.all(result.domain.material_ids[0, 4:10, 8:] != 0)
    assert not result.domain.mask_of(RISER)[0].any()


def test_a_body_that_is_not_cut_flat_is_an_error() -> None:
    solid = t0.cylinder(0.05, 0.06)  # its axis is z
    grid = generate_voxel_grid(solid.mesh, H).grid
    with pytest.raises(ValueError, match="cut face on x_min of body 'riser' is not flat across x"):
        _cut(_body("riser", RISER, solid.mesh), lattice=grid)
    assert _cut(_body("riser", RISER, solid.mesh), sides=((2, False),), lattice=grid).cut_faces


def test_two_metal_bodies_may_not_share_a_cut_face() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (6, 6, 4)))
    riser = _body("riser", RISER, _box((0, 1, 2), (4, 5, 8)))
    with pytest.raises(ValueError, match="holds part of the cut face on x_min of 'riser'"):
        _cut(casting, riser)


def test_an_open_top_cannot_point_to_a_cut_side() -> None:
    riser = _body("riser", RISER, _box((0, 0, 0), (4, 4, 6)))
    opened: dict[str, Any] = {"open_tops": ["riser"], "up": (0, 0, 1)}
    with pytest.raises(ValueError, match="points to z_max"):
        _cut(riser, sides=((2, True),), **opened)
    # Beside the shaft a cut side is fine: 16 columns of 4 cells above the metal are open.
    result = _cut(riser, **opened)
    assert result.domain.cells_of(0) == 16 * 4
    [interface] = result.interfaces
    # 2 * (16 + 24 + 24) = 128 faces without the top (16) and the cut (24).
    assert interface.surface_area_m2 == pytest.approx(88 * H * H)
    assert result.warnings == ()


def test_a_chill_past_the_plane_is_cut_without_a_warning() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (6, 6, 4)))
    chill = _body("chill", CHILL, _box((-5, 0, 4), (5, 6, 8)), CHILL_METAL)
    result = _cut(casting, chill)
    assert result.warnings == ()
    assert result.bodies[1].outside_count == 5 * 6 * 4
    assert _cells(result, CHILL, CHILL_METAL) == 5 * 6 * 4
    # The box ends 4 cells above the casting: 2 of the 6 layers of a higher chill are cut there.
    high = _body("chill", CHILL, _box((-5, 0, 4), (5, 6, 10)), CHILL_METAL)
    [warning] = _cut(casting, high).warnings
    assert warning.quantity == material_domain.CUT_BODY_QUANTITY
    assert warning.value == 5 * 6 * 2
    # The same at a cut on the maximum side.
    other = _body("chill", CHILL, _box((1, 0, 4), (11, 6, 10)), CHILL_METAL)
    [warning] = _cut(casting, other, sides=((0, True),)).warnings
    assert warning.value == 5 * 6 * 2
    # A chill that begins inside the box, away from the cut side.
    inside = _body("chill", CHILL, _box((1, 0, 4), (3, 6, 10)), CHILL_METAL)
    cut_off = [
        w.value
        for w in _cut(casting, inside).warnings
        if w.quantity == material_domain.CUT_BODY_QUANTITY
    ]
    assert cut_off == [2 * 6 * 2]


@pytest.mark.parametrize("at_maximum", [False, True])
def test_a_body_that_ends_just_before_the_plane_gives_a_warning(at_maximum: bool) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))

    def with_riser(gap: float) -> GeneratedMaterialDomain:
        low, high = (4.0, 8.0 - gap) if at_maximum else (gap, 4.0)
        riser = _body("riser", RISER, _box((low, 0, 4), (high, 8, 8)))
        return _cut(casting, riser, sides=((0, at_maximum),))

    def layers(result: GeneratedMaterialDomain) -> list[float | None]:
        return [w.value for w in result.warnings if w.quantity == material_domain.CUT_GAP_QUANTITY]

    # A gap of up to half a cell still has the cells of the last layer.
    for gap in (0.0, 0.25):
        both = with_riser(gap)
        assert {face.name for face in both.cut_faces} == {"casting", "riser"}
        assert layers(both) == []
    # One layer of mold, then two, then three.
    for gap, expected in ((0.75, [1]), (1.0, [1]), (1.25, [1]), (1.6, [2]), (2.0, [2]), (3.0, [])):
        short = with_riser(gap)
        assert [face.name for face in short.cut_faces] == ["casting"]
        assert layers(short) == expected
    # A sleeve that ends short, and one that crosses the plane.
    for low, expected in ((1.0, [1]), (-2.0, [])):
        ends = (4.0, 8.0 - low) if at_maximum else (low, 4.0)
        sleeve = _body(
            "sleeve", MaterialCategory.SLEEVE, _box((ends[0], 0, 4), (ends[1], 8, 8)), CHILL_METAL
        )
        assert layers(_cut(casting, sleeve, sides=((0, at_maximum),))) == expected


def test_one_of_two_feet_that_ends_short_gives_a_warning() -> None:
    def casting(short_by: float) -> GeneratedMaterialDomain:
        # A bridge from x = 4 to 8 with two feet to x = 0; the second one ends at short_by.
        mesh = t0.boxes_union_mesh(
            [
                ((4 * H, 0, 0), (8 * H, 12 * H, 4 * H)),
                ((0, 0, 0), (4 * H, 4 * H, 4 * H)),
                ((short_by * H, 8 * H, 0), (4 * H, 12 * H, 4 * H)),
            ]
        )
        surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
        return _cut(_body("casting", CASTING, surface))

    for short_by, expected in ((0, False), (1, True), (2, True), (3, False)):
        result = casting(short_by)
        assert [face.name for face in result.cut_faces] == ["casting"]
        found = [w for w in result.warnings if w.quantity == material_domain.CUT_GAP_QUANTITY]
        assert bool(found) is expected


def test_only_sand_between_a_body_and_the_plane_is_a_gap() -> None:
    gap = material_domain.CUT_GAP_QUANTITY

    def quantities(*bodies: DomainBody) -> list[str]:
        return [w.quantity for w in _cut(*bodies).warnings]

    # A wall of 4 cells cut at its middle, with a chill and a gate on its face.
    wall = _body("wall", CASTING, _box((0, 0, 0), (2, 16, 16)))
    chill = _body("chill", CHILL, _box((2, 4, 4), (6, 12, 12)), CHILL_METAL)
    gate = _body("gate", GATING, _box((2, 4, 4), (6, 8, 8)))
    assert gap not in quantities(wall, chill)
    assert gap not in quantities(wall, gate)
    # The same chill half beside the wall: its lower half has only sand before the plane.
    low = _body("wall", CASTING, _box((0, 0, 8), (2, 16, 16)))
    assert gap in quantities(low, chill)
    # A core in place of the filling sand is mold as well.
    core = _body("core", MaterialCategory.SAND, _box((0, 4, 4), (2, 12, 8)), OTHER_SAND)
    assert gap in quantities(low, chill, core)
    # A core that ends before the plane has mold on both sides of its end.
    short_core = _body(
        "core", MaterialCategory.SAND, _box((1, 4, 0), (4, 12, 8)), "fictitious_core"
    )
    assert gap not in quantities(low, short_core)


def test_a_gap_of_two_layers_holds_sand_in_both() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    riser = _body("riser", RISER, _box((2, 0, 4), (6, 4, 8)))

    def layers(*others: DomainBody) -> list[float | None]:
        warnings = _cut(casting, riser, *others).warnings
        return [w.value for w in warnings if w.quantity == material_domain.CUT_GAP_QUANTITY]

    assert layers() == [2]
    # A chill in the layer at the plane, then in the layer at the riser; sand is in the other one.
    assert layers(_body("chill", CHILL, _box((0, 0, 4), (1, 4, 8)), CHILL_METAL)) == []
    assert layers(_body("chill", CHILL, _box((1, 0, 4), (2, 4, 8)), CHILL_METAL)) == [1]


def test_a_chill_of_the_other_half_gives_no_warning() -> None:
    # The plane lies where the rounding of the coordinates differs between the bodies.
    for at in range(-30, 31):
        casting = _body("casting", CASTING, _box((at, 0, 0), (at + 8, 8, 4)))
        chill = _body("chill", CHILL, _box((at - 4, 0, 4), (at + 1e-9, 4, 8)), CHILL_METAL)
        found = {w.quantity for w in _cut(casting, chill).warnings}
        assert material_domain.THIN_CUT_END_QUANTITY not in found


def test_a_thin_leaning_foot_is_not_a_gap() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    # A foot 2 cells thick that leans by 2 cells for each cell away from the plane.
    foot = SurfaceMesh.from_arrays(
        [(x * H, (y + 2 * x) * H, z * H) for x in (0, 4) for y in (10, 12) for z in (0, 4)],
        [
            *((0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1)),
            *((2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)),
        ],
    )
    result = _cut(casting, _body("foot", RISER, foot))
    assert [face.name for face in result.cut_faces] == ["casting", "foot"]
    assert material_domain.CUT_GAP_QUANTITY not in {w.quantity for w in result.warnings}


def test_an_end_that_is_too_thin_for_the_grid_gives_a_warning() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    # A body with a fin of 0.2 cells, between two planes of centers, that reaches the plane.
    mesh = t0.boxes_union_mesh(
        [((4 * H, 0, 4 * H), (8 * H, 4 * H, 8 * H)), ((0, 0, 4 * H), (4 * H, 0.2 * H, 8 * H))]
    )
    fin = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    for body in (_body("fin", RISER, fin), _body("fin", CHILL, fin, CHILL_METAL)):
        result = _cut(casting, body)
        [warning] = [
            w for w in result.warnings if w.quantity == material_domain.THIN_CUT_END_QUANTITY
        ]
        assert "'fin' is too thin for the grid at the cut" in warning.message
        assert material_domain.CUT_GAP_QUANTITY not in {w.quantity for w in result.warnings}


@pytest.mark.parametrize("at_maximum", [False, True])
def test_a_whole_body_beside_a_cut_one_gives_a_warning(at_maximum: bool) -> None:
    casting = _body("casting", CASTING, _box((-8, 0, 0), (8, 8, 4)))

    def messages(riser: SurfaceMesh) -> list[str]:
        result = _cut(casting, _body("riser", RISER, riser), sides=((0, at_maximum),))
        assert [face.name for face in result.cut_faces] == ["casting"]
        return [
            w.message for w in result.warnings if w.quantity == material_domain.WHOLE_BODY_QUANTITY
        ]

    # The plane of symmetry is x = 0; only the riser is cut there.
    [message] = messages(_box((-4, 0, 4), (0, 4, 8)) if at_maximum else _box((0, 0, 4), (4, 4, 8)))
    assert "'casting' ends, but body 'riser' ends with a flat face at the middle" in message
    # Rounding in a CAD file, here 0.005 cells.
    e = 0.005
    near = _box((-4, 0, 4), (e, 4, 8)) if at_maximum else _box((-e, 0, 4), (4, 4, 8))
    assert len(messages(near)) == 1
    # A whole riser, one that stands beside the middle, and one that ends there with an edge.
    assert messages(_box((-4, 0, 4), (4, 4, 8))) == []
    assert messages(_box((1, 0, 4), (4, 4, 8))) == []
    if at_maximum:
        ridge = SurfaceMesh.from_arrays(
            [(x * H, y * H, z * H) for y in (0, 4) for x, z in ((-4, 4), (0, 6), (-4, 8))],
            [
                (0, 1, 2),
                (3, 5, 4),
                (0, 4, 1),
                (0, 3, 4),
                (1, 5, 2),
                (1, 4, 5),
                (2, 3, 0),
                (2, 5, 3),
            ],
        )
        assert messages(ridge) == []


def test_a_half_casting_that_cannot_be_a_whole_one_gives_no_warning() -> None:
    def warned(*bodies: DomainBody) -> bool:
        found = {w.quantity for w in _cut(*bodies).warnings}
        return material_domain.WHOLE_BODY_QUANTITY in found

    # A whole riser stands on the half casting, one face at half its length.
    riser = _body("riser", RISER, _box((8, 0, 4), (12, 8, 12)))
    assert warned(_body("casting", CASTING, _box((0, 0, 0), (16, 8, 4))), riser)
    # An L is not its own mirror image, although its middle is there.
    mesh = t0.boxes_union_mesh(
        [((0, 0, 0), (16 * H, 8 * H, 4 * H)), ((0, 0, -4 * H), (4 * H, 8 * H, 0))]
    )
    bracket = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    assert not warned(_body("casting", CASTING, bracket), riser)
    # A chill at the side does not change that the casting is the only metal there.
    chill = _body("chill", CHILL, _box((-4, 0, 4), (4, 4, 8)), CHILL_METAL)
    assert warned(_body("casting", CASTING, _box((0, 0, 0), (16, 8, 4))), riser, chill)
    # Another metal body is cut at the side as well.
    gate = _body("gate", GATING, _box((0, 0, 4), (4, 4, 8)))
    assert not warned(_body("casting", CASTING, _box((0, 0, 0), (16, 8, 4))), riser, gate)


def test_the_second_cut_side_has_the_warnings_too() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    chill = _body("chill", CHILL, _box((4, 1, 4), (8, 4, 8)), CHILL_METAL)
    riser = _body("riser", RISER, _box((4, 4, 4), (8, 8, 8)))
    found = [w.quantity for w in _cut(casting, chill, sides=((0, False), (1, False))).warnings]
    assert found.count(material_domain.CUT_GAP_QUANTITY) == 1
    found = [w.quantity for w in _cut(casting, riser, sides=((2, False), (1, False))).warnings]
    assert found.count(material_domain.WHOLE_BODY_QUANTITY) == 1


def test_two_cut_sides_are_both_checked() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 4)))
    # Cut at the maximum of x, but its end towards the maximum of y is a ridge.
    ridge = SurfaceMesh.from_arrays(
        [(x * H, y * H, z * H) for x in (4, 8) for y, z in ((6, 4), (8, 8), (6, 12))],
        [(0, 2, 1), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)],
    )
    sides = ((0, True), (1, True))
    result = _cut(casting, sides=sides)
    assert [(face.axis, face.at_maximum) for face in result.cut_faces] == list(sides)
    with pytest.raises(ValueError, match="cut face on y_max of body 'riser' is not flat") as error:
        _cut(casting, _body("riser", RISER, ridge), sides=sides)
    assert "cut all metal bodies at the plane of symmetry" in str(error.value)


def test_a_chill_behind_the_plane_says_so() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (6, 6, 4)))
    chill = _body("chill", CHILL, _box((-5, 0, 4), (-1, 6, 8)), CHILL_METAL)
    messages = [
        w.message
        for w in _cut(casting, chill).warnings
        if w.quantity == material_domain.BODY_CELLS_QUANTITY
    ]
    assert len(messages) == 1
    assert "behind the plane where the model is cut" in messages[0]


def test_the_record_of_a_cut_face_has_both_areas() -> None:
    # The face is 8.25 cells high, its voxel faces 8.
    casting = _body("casting", CASTING, _box((0, 0, 0), (8, 8, 8.25)))
    [face] = _cut(casting).cut_faces
    assert face.voxel_area_m2 == pytest.approx(64 * H * H)
    assert face.surface_area_m2 == pytest.approx(66 * H * H)
    record = face.to_provenance()
    assert record["voxel_area_m2"] == face.voxel_area_m2
    assert record["surface_area_m2"] == face.surface_area_m2


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize(("height", "layers"), [(0.0, 0), (0.4, 1), (2.0, 2), (6.0, 6)])
def test_the_mold_ends_above_the_highest_open_top(
    axis: int, sign: int, height: float, layers: int
) -> None:
    # Two open risers of 6 and 9 cells on a covered casting of 3 cells.
    def along(low: float, high: float, x: tuple[float, float]) -> SurfaceMesh:
        ends = sorted((sign * low, sign * high))
        across = [(x[0], x[1]), (0.0, 4.0)]
        across.insert(axis, (ends[0], ends[1]))
        a, b, c = across
        return _box((a[0], b[0], c[0]), (a[1], b[1], c[1]))

    up = np.zeros(3)
    up[axis] = sign
    result = generate_material_domain(
        [
            _body("casting", CASTING, along(0, 3, (0, 12))),
            _body("low", RISER, along(3, 6, (0, 4))),
            _body("high", RISER, along(3, 9, (8, 12))),
        ],
        _lattice(),
        sand_thickness_m=4 * H,
        sand_material=FILLING_SAND,
        open_tops=["low", "high"],
        up=up,
        mold_above_open_top_m=height * H,
    )
    at_maximum = sign > 0
    assert result.sand_cells[axis] == ((4, layers) if at_maximum else (layers, 4))
    assert result.domain.shape[axis] == 4 + 9 + layers
    assert result.mold_above_open_top_m == height * H
    assert result.to_provenance()["generation"]["mold_above_open_top_m"] == height * H
    # Air above the tops of 4 x 4 cells: 3 more layers above the low one.
    ids = result.domain.material_ids
    assert np.count_nonzero(ids == 0) == 16 * (3 + layers) + 16 * layers
    assert [top.voxel_area_m2 for top in result.open_tops] == pytest.approx([16 * H * H] * 2)
    [riser] = [i for i in result.interfaces if i.category is RISER]
    # Walls of 3 and 6 layers with 16 faces each; the tops do not meet the mold.
    assert riser.voxel_area_m2 == pytest.approx(16 * (3 + 6) * H * H)


def test_covered_metal_needs_mold_above_it() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 6)))
    riser = _body("riser", RISER, _box((6, 0, 0), (10, 4, 5)))

    def with_mold(cells: float) -> GeneratedMaterialDomain:
        return generate_material_domain(
            [casting, riser],
            _lattice(),
            sand_thickness_m=4 * H,
            sand_material=FILLING_SAND,
            open_tops=["riser"],
            up=(0, 0, 1),
            mold_above_open_top_m=cells * H,
        )

    for cells in (0, 1):
        with pytest.raises(ValueError, match="'casting' reaches that height without an open top"):
            with_mold(cells)
    assert with_mold(2).sand_cells[2] == (4, 1)


@pytest.mark.parametrize(
    ("height", "error", "match"),
    [
        (-0.001, ValueError, "finite and not negative"),
        (math.nan, ValueError, "finite and not negative"),
        (math.inf, ValueError, "finite and not negative"),
        (True, TypeError, "mold_above_open_top_m"),
        ("1", TypeError, "mold_above_open_top_m"),
    ],
)
def test_a_height_of_the_mold_that_is_no_height_is_refused(
    height: Any, error: type[Exception], match: str
) -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    given: dict[str, Any] = {"sand_thickness_m": 4 * H, "sand_material": FILLING_SAND}
    with pytest.raises(error, match=match):
        generate_material_domain(
            [casting],
            _lattice(),
            **given,
            open_tops=["casting"],
            up=(0, 0, 1),
            mold_above_open_top_m=height,
        )
    with pytest.raises(ValueError, match="needs a body with an open top"):
        generate_material_domain([casting], _lattice(), **given, mold_above_open_top_m=0.0)


@pytest.mark.parametrize("up", [(0.0, 0.0, 1.0), (0.0, 0.0, -1.0), (1.0, 0.0, 0.0)])
@pytest.mark.parametrize("height", [None, 0.0, H, 3 * H])
def test_a_covered_top_is_an_error_for_every_height_of_the_mold(
    up: tuple[float, float, float], height: float | None
) -> None:
    axis = int(np.argmax(np.abs(up)))
    sign = int(up[axis])

    def turned(low: tuple[int, int, int], high: tuple[int, int, int]) -> SurfaceMesh:
        """A box given with z up, turned to the direction up."""
        ends = [[low[0], high[0]], [low[1], high[1]]]
        ends.insert(axis, sorted((sign * low[2], sign * high[2])))
        a, b, c = ends
        return _box((a[0], b[0], c[0]), (a[1], b[1], c[1]))

    casting = _body("casting", CASTING, turned((0, 0, 0), (4, 4, 4)))

    def generate(*others: DomainBody) -> GeneratedMaterialDomain:
        return generate_material_domain(
            [casting, *others],
            _lattice(),
            sand_thickness_m=4 * H,
            sand_material=FILLING_SAND,
            open_tops=["casting"],
            up=up,
            mold_above_open_top_m=height,
        )

    for name, category, material in (
        ("core", SAND, OTHER_SAND),
        ("lid", CHILL, CHILL_METAL),
    ):
        with pytest.raises(ValueError, match="another body lies above the open top"):
            generate(_body(name, category, turned((3, 1, 4), (6, 3, 7)), material))
        # Beside the top, and as high.
        generate(_body(name, category, turned((4, 1, 0), (6, 3, 7)), material))
    # A gate inside the casting, up to its top: all its cells belong to the casting.
    gate = generate(_body("gate", GATING, turned((1, 1, 1), (3, 3, 4))))
    np.testing.assert_array_equal(gate.domain.material_ids > 0, generate().domain.material_ids > 0)


def test_the_height_of_the_mold_is_counted_along_the_up_axis() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    result = generate_material_domain(
        [casting],
        GridLayout((0.0, 0.0, 0.0), (H, H, H / 2), (1, 1, 1), Alignment(), 0),
        sand_thickness_m=2 * H,
        sand_material=FILLING_SAND,
        open_tops=["casting"],
        up=(0.0, 0.0, 1.0),
        mold_above_open_top_m=1.2 * H,  # 2.4 cells of half the size
    )
    assert result.sand_cells == ((2, 2), (2, 2), (4, 3))


def test_the_error_about_covered_metal_names_every_body() -> None:
    casting = _body("casting", CASTING, _box((0, 0, 0), (4, 4, 4)))
    gates = [
        _body(name, GATING, _box((x, 0, 0), (x + 4, 4, 4))) for name, x in (("a", 4), ("b", -4))
    ]
    tiny = _body("tiny", GATING, _box((8.6, 0.6, 0.6), (8.9, 0.9, 0.9)))

    def generate(*bodies: DomainBody) -> GeneratedMaterialDomain:
        return generate_material_domain(
            [casting, *bodies],
            _lattice(),
            sand_thickness_m=2 * H,
            sand_material=FILLING_SAND,
            open_tops=["casting"],
            up=(0.0, 0.0, 1.0),
            mold_above_open_top_m=0.0,
        )

    with pytest.raises(ValueError, match="the metal of 'a', 'b' reaches that height"):
        generate(*gates)
    # A body without a cell needs no mold; it has a warning of its own.
    found = {w.quantity for w in generate(tiny).warnings}
    assert material_domain.BODY_CELLS_QUANTITY in found


def test_the_fitting_spacing_is_the_finest_of_the_cube() -> None:
    """A cube of 40 mm with 20 mm of sand: (2 n)^3 cells with an even n voxels across it."""
    cube = DomainBody("casting", MaterialCategory.CASTING, "alloy", t0.cube(0.04).mesh)
    bounds = cube.surface_mesh.bounds_m
    for count in (8, 12, 20):
        fitting = fitting_spacing_m(
            [cube], bounds, sand_thickness_m=0.02, max_cells=(2 * count) ** 3 + 1
        )
        assert fitting is not None
        # The layout makes the voxels of any spacing in this range 40 mm / n.
        assert 0.04 / count <= fitting * (1.0 + 1e-9)
        assert fitting <= 0.04 / count * 1.02
    assert fitting_spacing_m([cube], bounds, sand_thickness_m=0.02, max_cells=20) is None


def test_the_fitting_spacing_checks_the_sand_and_the_open_top() -> None:
    cube = DomainBody("casting", MaterialCategory.CASTING, "alloy", t0.cube(0.04).mesh)
    bounds = cube.surface_mesh.bounds_m
    with pytest.raises(ValueError, match="must be finite and not negative"):
        fitting_spacing_m([cube], bounds, sand_thickness_m=-1.0)
    with pytest.raises(ValueError, match="mold_above_open_top_m needs a body with an open top"):
        fitting_spacing_m([cube], bounds, sand_thickness_m=0.02, mold_above_open_top_m=0.0)


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("upwards", [True, False])
@pytest.mark.parametrize("closed_m", [0.01, 0.08])
def test_the_fitting_spacing_counts_the_mold_above_the_open_top(
    axis: int, upwards: bool, closed_m: float
) -> None:
    """An open riser of 30 mm and a closed one beside it, off the lattice of the casting."""

    def turned(low: tuple[float, ...], high: tuple[float, ...]) -> SurfaceMesh:
        ends = np.array([low, high])
        if not upwards:
            ends[:, 2] = -ends[::-1, 2]
        ends = np.roll(ends, axis - 2, axis=1)
        mesh = t0.boxes_union_mesh([(tuple(ends[0]), tuple(ends[1]))])
        return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)

    def metal(name: str, low: tuple[float, ...], high: tuple[float, ...]) -> DomainBody:
        category = MaterialCategory.CASTING if name == "casting" else MaterialCategory.RISER
        return DomainBody(name, category, "alloy", turned(low, high))

    bodies = [
        metal("casting", (0.0, 0.0, 0.0), (0.1, 0.06, 0.02)),
        metal("open", (-0.013, 0.01, 0.02), (0.03, 0.05, 0.05)),
        metal("closed", (0.06, 0.01, 0.02), (0.0931, 0.05, 0.02 + closed_m)),
    ]
    up = np.roll([0.0, 0.0, 1.0 if upwards else -1.0], axis - 2)
    sand = np.full((3, 2), 0.02)
    sand[axis, int(upwards)] = 0.05  # not used: the open top sets the height there
    settings: dict[str, Any] = {
        "sand_thickness_m": sand,
        "open_tops": ["open"],
        "up": up,
        "mold_above_open_top_m": 0.06,
    }

    def cells(spacing_m: float, max_cells: int = 10**8) -> int:
        grid = generate_voxel_grid(bodies[0].surface_mesh, spacing_m).grid
        domain = generate_material_domain(
            bodies, grid, sand_material="sand", max_cells=max_cells, **settings
        )
        return domain.domain.cell_count

    for limit in (40_000, 100_000, 300_000):
        fitting = fitting_spacing_m(
            bodies, bodies[0].surface_mesh.bounds_m, max_cells=limit, **settings
        )
        assert fitting is not None
        # Not too fine, and not much too coarse either.
        assert 0.75 * limit < cells(fitting, limit) <= limit


def test_warnings_advise_a_finer_grid_only_where_one_is_possible() -> None:
    for warning in (
        partial(material_domain._thin_end_warning, "riser", "x_min"),
        partial(material_domain._uncertain_ratio_warning, "the casting", 1.1, 0.2),
    ):
        assert "iner grid" in warning(True).message
        assert "iner grid" not in warning(False).message


def test_the_fitting_spacing_has_room_for_bodies_off_the_lattice() -> None:
    """The riser leaves the casting on both sides, so its ends lie inside voxels."""
    bodies = [
        DomainBody(
            "casting", MaterialCategory.CASTING, "alloy", _box((0, 0, 0), (0.1, 0.06, 0.02), 1.0)
        ),
        DomainBody(
            "riser",
            MaterialCategory.RISER,
            "alloy",
            _box((-0.0131, -0.0077, 0.0061), (0.1093, 0.0683, 0.0517), 1.0),
        ),
    ]
    casting = bodies[0].surface_mesh
    for limit in range(10_000, 40_000, 1_500):
        fitting = fitting_spacing_m(
            bodies, casting.bounds_m, sand_thickness_m=0.02, max_cells=limit
        )
        assert fitting is not None
        grid = generate_voxel_grid(casting, fitting).grid
        generate_material_domain(
            bodies, grid, sand_thickness_m=0.02, sand_material="sand", max_cells=limit
        )
