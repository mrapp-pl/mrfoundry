"""How much metal the cells at the surface hold (prototype, #3131)."""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np
import pytest

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.material_domain import (
    METAL_ADDED_QUANTITY,
    METAL_CONTENTS_UNKNOWN_QUANTITY,
    METAL_UNDECIDED_QUANTITY,
    METAL_WITHOUT_CELL_QUANTITY,
)
from mrfoundry.mesh.metal_contents import MIN_STEP_SHARE, MetalContents

VOXEL_M = 0.0025
RISER = (MaterialCategory.RISER, "alloy")


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> SurfaceMesh:
    mesh = t0.cube(1.0).mesh
    points = np.asarray(mesh.vertices_m)
    unit = (points - points.min(axis=0)) / np.ptp(points, axis=0)
    size = np.array(high) - np.array(low)
    return SurfaceMesh.from_arrays(np.array(low) + unit * size, mesh.faces)


def turned(mesh: SurfaceMesh, *degrees: float) -> SurfaceMesh:
    points = np.asarray(mesh.vertices_m)
    for axis, angle in enumerate(map(math.radians, degrees)):
        i, j = (axis + 1) % 3, (axis + 2) % 3
        turn = np.eye(3)
        turn[i, i] = turn[j, j] = math.cos(angle)
        turn[i, j], turn[j, i] = -math.sin(angle), math.sin(angle)
        points = points @ turn.T
    return SurfaceMesh.from_arrays(points, mesh.faces)


def domain(
    *bodies: DomainBody, sand_thickness_m: object = 0.01, max_cells: int = 10_000_000
) -> GeneratedMaterialDomain:
    return generate_material_domain(
        bodies,
        generate_voxel_grid(bodies[0].surface_mesh, VOXEL_M, alignment=Alignment.none()).grid,
        sand_thickness_m=sand_thickness_m,  # type: ignore[arg-type]
        sand_material="sand",
        max_cells=max_cells,
        with_metal_contents=True,
    )


def casting(mesh: SurfaceMesh, name: str = "casting") -> DomainBody:
    category = MaterialCategory.CASTING if name == "casting" else MaterialCategory.RISER
    return DomainBody(name, category, "alloy", mesh)


def metal_m3(made: GeneratedMaterialDomain) -> float:
    contents = made.metal_contents
    assert contents is not None
    grid = made.domain
    full = sum(grid.cells_of(number) for number in grid.table.metal_ids)
    return float((full + np.sum(contents.contents - 1.0)) * grid.cell_volume_m3)


def test_a_body_that_fits_the_grid_has_only_full_cells() -> None:
    made = domain(casting(box((0, 0, 0), (0.02, 0.05, 0.05))))
    assert made.metal_contents is not None
    assert len(made.metal_contents.cells) == 0
    assert METAL_WITHOUT_CELL_QUANTITY not in {warning.quantity for warning in made.warnings}


@pytest.mark.parametrize("degrees", [(0, 0, 0), (45, 0, 0), (37, 17, 53)])
def test_the_cells_hold_the_metal_of_the_body(degrees: tuple[float, float, float]) -> None:
    mesh = turned(box((0, 0, 0), (0.0185, 0.0512, 0.0437)), *degrees)
    made = domain(casting(mesh))
    contents = made.metal_contents
    assert contents is not None
    assert len(contents.cells) > 0
    assert contents.added_m3 == 0.0
    assert metal_m3(made) == pytest.approx(mesh.volume_m3, rel=1e-9)


def test_touching_bodies_count_once() -> None:
    plate = box((0, 0, 0), (0.05, 0.05, 0.0212))
    riser = box((0.01, 0.01, 0.0212), (0.0405, 0.0405, 0.05))
    made = domain(casting(plate), casting(riser, "riser"))
    assert metal_m3(made) == pytest.approx(plate.volume_m3 + riser.volume_m3, rel=1e-9)


def test_overlapping_bodies_count_once() -> None:
    plate = box((0, 0, 0), (0.05, 0.05, 0.0212))
    riser = box((0.0, 0.0, 0.011), (0.0405, 0.0405, 0.05))
    made = domain(casting(plate), casting(riser, "riser"))
    shared = 0.0405 * 0.0405 * (0.0212 - 0.011)
    expected = plate.volume_m3 + riser.volume_m3 - shared
    assert made.metal_contents is not None
    open_m3 = made.metal_contents.undecided_m3
    assert 0.0 < open_m3 < 0.03 * expected
    assert abs(metal_m3(made) - expected) <= open_m3


@pytest.mark.parametrize("overlap_m", [0.0, 0.0001, 0.0005])
def test_a_riser_drawn_a_little_into_the_casting_loses_no_metal(overlap_m: float) -> None:
    """Both faces pass through the same voxels, and the two bodies together fit the grid."""
    middle = 0.01125  # half way through a voxel
    low = box((0, 0, 0), (0.04, 0.04, middle + overlap_m / 2))
    high = box((0, 0, middle - overlap_m / 2), (0.04, 0.04, 0.06))
    made = domain(casting(low), casting(high, "riser"))
    assert metal_m3(made) == pytest.approx(0.04 * 0.04 * 0.06, rel=1e-9)
    assert made.metal_contents is not None
    if overlap_m > 0.0:
        assert 0.01 < made.metal_contents.undecided_m3 / metal_m3(made) < 0.03
    warned = METAL_UNDECIDED_QUANTITY in {warning.quantity for warning in made.warnings}
    assert warned == (overlap_m > 0.0)


def test_metal_added_to_a_thin_sheet_is_named_with_its_volume() -> None:
    sheet = box((0.0, 0.0, 0.0), (0.02, 0.02, 0.0002))
    block = box((0.0, 0.0, -0.05), (0.02, 0.02, -0.03))
    # A cell center lies in the sheet.
    points = np.asarray(sheet.vertices_m) + np.array([0.0, 0.0, 0.00115])
    made = domain(casting(block), casting(SurfaceMesh.from_arrays(points, sheet.faces), "riser"))
    assert made.metal_contents is not None
    (warning,) = [w for w in made.warnings if w.quantity == METAL_ADDED_QUANTITY]
    assert warning.value == made.metal_contents.added_m3
    true_m3 = block.volume_m3 + sheet.volume_m3
    assert metal_m3(made) - made.metal_contents.added_m3 == pytest.approx(true_m3, rel=1e-9)


def strip(sweep_deg: float) -> SurfaceMesh:
    """A strip bent to a ring, one closed shell. Its ends cross beyond 360 degrees."""
    angles = np.radians(np.linspace(0.0, sweep_deg, 80))
    around = np.column_stack([np.cos(angles), np.sin(angles)])
    rings = [np.column_stack([r * around, np.full(80, z)]) for z in (0.0, 5.3) for r in (10.6, 7.4)]
    outer, inner, outer_top, inner_top = (80 * n + np.arange(80) for n in range(4))
    faces: list[tuple[Any, ...]] = []
    for a, b in ((outer, inner), (outer_top, outer), (inner, inner_top), (inner_top, outer_top)):
        faces += [(a[i], b[i], b[i + 1]) for i in range(79)]
        faces += [(a[i], b[i + 1], a[i + 1]) for i in range(79)]
    for end, order in ((0, 1), (79, -1)):
        o, i, ot, it = (int(side[end]) for side in (outer, inner, outer_top, inner_top))
        faces += [(o, ot, it)[::order], (o, it, i)[::order]]
    return SurfaceMesh.from_arrays(VOXEL_M * np.concatenate(rings), np.array(faces))


def test_a_body_that_crosses_itself_has_no_contents() -> None:
    whole = domain(casting(strip(340.0)))
    assert strip(340.0).volume_m3 > 0.0
    assert whole.metal_contents is not None
    crossed = domain(casting(strip(380.0)))
    assert crossed.metal_contents is None
    assert METAL_CONTENTS_UNKNOWN_QUANTITY in {warning.quantity for warning in crossed.warnings}


def test_a_small_open_amount_gives_no_warning() -> None:
    """A slim riser drawn into a large plate: its foot is a small share of the metal."""
    plate = box((0, 0, 0), (0.1, 0.1, 0.02125))
    riser = box((0.04, 0.04, 0.0205), (0.055, 0.055, 0.05))
    made = domain(casting(plate), casting(riser, "riser"))
    assert made.metal_contents is not None
    assert 0.0004 * metal_m3(made) < made.metal_contents.undecided_m3 < 0.01 * metal_m3(made)
    assert METAL_UNDECIDED_QUANTITY not in {warning.quantity for warning in made.warnings}


def test_a_part_without_a_cell_far_away_stops_no_domain() -> None:
    block = box((0, 0, 0), (0.02, 0.02, 0.02))
    sheet = box((2.0, 2.0, 2.0014), (2.02, 2.02, 2.0016))
    made = domain(casting(block), casting(sheet, "riser"), max_cells=1_000_000)
    assert made.metal_contents is None
    assert METAL_CONTENTS_UNKNOWN_QUANTITY in {warning.quantity for warning in made.warnings}


@pytest.mark.parametrize(("layer", "known"), [(18, True), (19, False)])
def test_the_box_of_the_model_may_hold_the_limit_and_the_box_of_the_metal(
    layer: int, known: bool
) -> None:
    """The box of the metal and one layer has 10 x 10 x 10 cells, and the limit is 1000."""
    block = box((0, 0, 0), (0.02, 0.02, 0.02))
    # A sheet without a cell in this layer: the box of the model has 10 x 10 x (layer + 2) cells.
    sheet = box((0, 0, (layer + 0.1) * VOXEL_M), (0.02, 0.02, (layer + 0.3) * VOXEL_M))
    sand_m = ((0.0, 0.0), (0.0, 0.0), (VOXEL_M, 0.0))
    made = domain(casting(block), casting(sheet, "riser"), sand_thickness_m=sand_m, max_cells=1000)
    assert (made.metal_contents is not None) == known


def test_a_mirrored_body_has_the_mirrored_contents() -> None:
    mesh = turned(box((0, 0, 0), (0.0185, 0.0312, 0.0237)), 20, 30, 10)
    points = np.asarray(mesh.vertices_m)
    size = VOXEL_M * np.ceil(np.ptp(points, axis=0) / VOXEL_M)
    points = points - points.min(axis=0)
    # A second part spans whole voxels, so that the grid has a mirror plane.
    frame = box((-0.01, -0.01, -0.01), (0.0, 0.0, 0.0))
    ends = box(tuple(size), tuple(size + 0.01))
    mirrored = SurfaceMesh.from_arrays(
        np.column_stack([size[0] - points[:, 0], points[:, 1:]]), np.asarray(mesh.faces)[:, ::-1]
    )
    held = []
    for body in (SurfaceMesh.from_arrays(points, mesh.faces), mirrored):
        made = domain(casting(frame), casting(body, "riser"), DomainBody("r2", *RISER, ends))
        assert made.metal_contents is not None
        dense = np.ones(made.domain.shape)
        dense.flat[made.metal_contents.cells] = made.metal_contents.contents
        # The frame bodies fit the grid and hold no contents of their own away from the part.
        held.append(dense)
    assert np.sort(held[0].reshape(-1)) == pytest.approx(np.sort(held[1].reshape(-1)), abs=1e-9)


def test_metal_without_a_cell_is_named_with_its_volume() -> None:
    block = box((0, 0, 0), (0.02, 0.02, 0.02))
    # Between two planes of cell centers, and two cells away from the block.
    sheet = box((0.03, 0.0, 0.0101), (0.05, 0.02, 0.0109))
    made = domain(casting(block), casting(sheet, "riser"))
    assert made.metal_contents is not None
    (warning,) = [w for w in made.warnings if w.quantity == METAL_WITHOUT_CELL_QUANTITY]
    assert warning.value == pytest.approx(sheet.volume_m3, rel=1e-9)
    assert metal_m3(made) + made.metal_contents.without_cell_m3 == pytest.approx(
        block.volume_m3 + sheet.volume_m3, rel=1e-9
    )


def test_the_contents_are_not_known_without_an_oriented_surface() -> None:
    mesh = box((0, 0, 0), (0.0412, 0.04, 0.04))
    faces = np.array(mesh.faces)
    faces[0] = faces[0][::-1]
    made = domain(casting(SurfaceMesh.from_arrays(mesh.vertices_m, faces)))
    assert made.metal_contents is None
    assert METAL_CONTENTS_UNKNOWN_QUANTITY in {warning.quantity for warning in made.warnings}


def test_a_chill_in_the_metal_changes_nothing() -> None:
    block = casting(box((0, 0, 0), (0.0412, 0.04, 0.04)))
    chill = DomainBody(
        "chill", MaterialCategory.CHILL, "chill", box((0.03, 0.01, 0.01), (0.06, 0.03, 0.03))
    )
    alone, beside = domain(block), domain(block, chill)
    assert metal_m3(beside) == pytest.approx(metal_m3(alone), rel=1e-12)


def test_metal_beyond_the_cut_counts() -> None:
    # The model is cut at x = 0; its other end lies within the last voxel's first half.
    mesh = box((0, 0, 0), (0.0509, 0.0312, 0.0312))
    made = domain(casting(mesh), sand_thickness_m=((0.01, 0.0), (0.01, 0.01), (0.01, 0.01)))
    assert metal_m3(made) == pytest.approx(mesh.volume_m3, rel=1e-9)


@pytest.mark.parametrize("degrees", [(0, 0, 0), (37, 17, 53)])
def test_no_cell_of_a_block_needs_a_much_shorter_step(degrees: tuple[float, float, float]) -> None:
    made = domain(casting(turned(box((0, 0, 0), (0.0314, 0.0512, 0.0437)), *degrees)))
    contents = made.metal_contents
    assert contents is not None
    ids = np.asarray(made.domain.material_ids)
    metal = np.isin(ids, list(made.domain.table.metal_ids))
    held = np.ones(ids.size)
    held[contents.cells] = contents.contents
    faces = sum(np.roll(metal, by, axis) for axis, by in itertools.product(range(3), (-1, 1)))
    assert isinstance(faces, np.ndarray)
    enough = MIN_STEP_SHARE * faces / 6.0
    assert np.all((held.reshape(ids.shape) >= enough - 1e-6)[metal])


def test_the_contents_of_some_planes() -> None:
    contents = MetalContents(
        (4, 2, 3), np.array([1, 7, 13, 20], dtype=np.int64), np.array([0.5, 1.5, 0.7, 1.2])
    )
    part = contents.of_planes(1, 3)
    assert part.shape == (2, 2, 3)
    assert part.cells.tolist() == [1, 7]
    assert part.contents.tolist() == [1.5, 0.7]
    assert contents.at(np.array([0, 7, 20, 23])).tolist() == [1.0, 1.5, 1.2, 1.0]
