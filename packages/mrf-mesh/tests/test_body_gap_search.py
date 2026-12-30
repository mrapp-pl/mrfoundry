"""A closed gap between separate bodies does not take the grid to the cell limit (issue #3156).
Fictitious solids only."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate as generate_module
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import FINER_NOT_POSSIBLE, UNRESOLVED_GAP_QUANTITY
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY, GeneratedVoxelGrid
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY
from mrfoundry.mesh.near_bodies import (
    GAP_SPACING_NOT_POSSIBLE,
    NEAR_BODIES_QUANTITY,
    NearBodies,
    near_bodies_warning,
    read_near_bodies_message,
)

Corner = tuple[float, float, float]

SEARCH_CELLS = 20_000
"""In place of the limit of the module, so that the tests are quick."""
MAX_CELLS = 400_000


@pytest.fixture(autouse=True)
def _small_grids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(generate_module, "BODY_GAP_SEARCH_CELLS", SEARCH_CELLS)


def _boxes(*boxes_mm: tuple[Corner, Corner]) -> SurfaceMesh:
    both = trimesh.util.concatenate([trimesh.creation.box(bounds=box) for box in boxes_mm])
    assert isinstance(both, trimesh.Trimesh)
    return SurfaceMesh.from_arrays(np.asarray(both.vertices) * 1e-3, both.faces)


def _with_riser(gap_mm: float) -> SurfaceMesh:
    """A plate 30 mm thick with a riser above it. Its volume is that of many voxels."""
    return _boxes(((0, 0, 0), (120, 80, 30)), ((30, 20, 30 + gap_mm), (80, 60, 90 + gap_mm)))


def _messages(generated: GeneratedVoxelGrid) -> dict[str, str]:
    return {warning.quantity: warning.message for warning in generated.warnings}


def test_a_riser_with_a_small_gap_ends_below_the_cell_limit() -> None:
    generated = generate_voxel_grid(_with_riser(0.05), max_cells=MAX_CELLS)
    messages = _messages(generated)
    assert SEARCH_CELLS <= generated.grid.cell_count < 0.5 * MAX_CELLS
    assert CELL_LIMIT_QUANTITY not in messages
    assert UNRESOLVED_GAP_QUANTITY not in messages
    assert generated.thinnest_wall_m == pytest.approx(0.030, abs=2 * generated.grid.max_spacing_m)
    read = read_near_bodies_message(messages[NEAR_BODIES_QUANTITY])
    assert read is not None
    assert read.joined + read.kept_apart == 1
    assert float(read.listed[0].gap_mm) == pytest.approx(0.05, rel=0.02)


def test_below_the_limit_of_the_search_a_gap_still_asks_for_a_finer_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(generate_module, "BODY_GAP_SEARCH_CELLS", MAX_CELLS + 1)
    generated = generate_voxel_grid(_with_riser(0.05), max_cells=MAX_CELLS)
    assert CELL_LIMIT_QUANTITY in _messages(generated)


def test_a_slot_within_one_body_still_asks_for_a_finer_grid() -> None:
    """The slot is the one of the test above: only the web at one side makes one body of the two."""
    slot = SurfaceMesh.from_arrays(
        *_union(
            ((0, 0, 0), (60, 40, 31)), ((0, 0, 31), (10, 40, 31.05)), ((0, 0, 31.05), (60, 40, 60))
        )
    )
    assert CELL_LIMIT_QUANTITY in _messages(generate_voxel_grid(slot, max_cells=MAX_CELLS))


def test_a_slot_still_asks_for_a_finer_grid_next_to_a_second_body() -> None:
    """Both gaps are closed: that of the riser is accepted, that of the slot is not."""
    points, faces = _union(
        ((0, 0, 0), (60, 40, 31)), ((0, 0, 31), (10, 40, 31.05)), ((0, 0, 31.05), (60, 40, 60))
    )
    riser = _boxes(((10, 5, 60.05), (50, 35, 100)))
    both = SurfaceMesh.from_arrays(
        np.concatenate([points, riser.vertices_m]),
        np.concatenate([faces, np.asarray(riser.faces) + len(points)]),
    )
    messages = _messages(generate_voxel_grid(both, max_cells=MAX_CELLS))
    assert CELL_LIMIT_QUANTITY in messages
    assert UNRESOLVED_GAP_QUANTITY in messages


def test_triangles_without_a_known_material_side_are_searched_to_the_end() -> None:
    """No search on the mesh can find the hidden plate there, so the gap is not accepted."""
    hidden = _boxes(((0, 0, 0), (60, 60, 8)), ((0, 0, 8.2), (60, 60, 38.2)))
    faces = np.array(hidden.faces)
    faces[13] = faces[13][::-1]
    generated = generate_voxel_grid(
        SurfaceMesh.from_arrays(hidden.vertices_m, faces), max_cells=MAX_CELLS
    )
    assert CELL_LIMIT_QUANTITY in _messages(generated)
    assert generated.thinnest_wall_m is None or generated.thinnest_wall_m < 0.010


def test_the_located_check_has_the_same_share_of_closed_gaps() -> None:
    generated = generate_voxel_grid(_with_riser(0.05), max_cells=MAX_CELLS, locate_quality=True)
    fill, located = generated.fill_check, generated.located_fill_check
    assert fill is not None
    assert located is not None
    assert fill.unresolved_gap_fraction > 0.01
    assert located.unresolved_gap_fraction == fill.unresolved_gap_fraction
    assert fill.accepted_gap_fraction == fill.unresolved_gap_fraction
    assert fill.resolved


def _union(*boxes_mm: tuple[Corner, Corner]) -> tuple[np.ndarray, np.ndarray]:
    from mrfoundry.geometry import t0

    mesh = t0.boxes_union_mesh(
        tuple(
            (tuple(x * 1e-3 for x in low), tuple(x * 1e-3 for x in high))  # type: ignore[misc]
            for low, high in boxes_mm
        )
    )
    return np.asarray(mesh.vertices), np.asarray(mesh.faces)


def test_bodies_whose_joint_hides_a_thin_wall_are_searched_to_the_end() -> None:
    """A plate of 5 mm under a block of the same outline: joined, there is no wall of 5 mm."""
    hidden = _boxes(((0, 0, 0), (60, 60, 5)), ((0, 0, 5.05), (60, 60, 35.05)))
    generated = generate_voxel_grid(hidden, max_cells=MAX_CELLS)
    messages = _messages(generated)
    assert CELL_LIMIT_QUANTITY in messages
    # What the search could not find is told, or there is no wall at all: never a silent 35 mm.
    wall_m = generated.thinnest_wall_m
    assert wall_m is None or wall_m < 0.007 or NARROW_PLACE_QUANTITY in messages


def test_a_given_spacing_gives_the_same_as_before() -> None:
    """The bodies of a given grid can hide a wall too, so none is determined there."""
    mesh = _with_riser(0.05)
    grid = generate_voxel_grid(mesh, max_cells=MAX_CELLS).grid
    given = generate_voxel_grid(mesh, spacing_m=4e-3)
    assert grid.cell_count > SEARCH_CELLS
    assert given.thinnest_wall_m is None


def test_no_spacing_is_advised_that_the_cell_limit_refuses() -> None:
    small = _messages(generate_voxel_grid(_with_riser(0.05), spacing_m=4e-3, max_cells=MAX_CELLS))
    message = small[NEAR_BODIES_QUANTITY]
    assert GAP_SPACING_NOT_POSSIBLE in message
    assert "voxel edges smaller than" not in message
    assert FINER_NOT_POSSIBLE not in message
    # A gap of 2 mm needs a grid that the limit allows, and that grid is not refused.
    wide = _with_riser(2.0)
    message = _messages(generate_voxel_grid(wide, spacing_m=4e-3))[NEAR_BODIES_QUANTITY]
    assert "voxel edges smaller than the narrowest one" in message
    fine = generate_voxel_grid(wide, spacing_m=0.985 * 2e-3)
    read = read_near_bodies_message(_messages(fine)[NEAR_BODIES_QUANTITY])
    assert read is not None
    assert read.joined == 0


def test_the_pairs_are_read_from_the_message_without_a_possible_spacing() -> None:
    pair = NearBodies((0, 1), 3, (0.0, 0.0, 0.03), 2e-4)
    warning = near_bodies_warning((pair,), (1e-3, 1e-3, 1e-3), gap_spacing_possible=False)
    assert warning is not None
    read = read_near_bodies_message(warning.message)
    assert read is not None
    assert (read.joined, read.kept_apart, read.listed[0].gap_mm) == (1, 0, "0.2")


def test_the_wall_stays_when_only_the_finer_grid_closes_the_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The settled grid keeps this riser apart, and the finer one, of fewer cells than the search
    looks at, joins it by chance."""
    monkeypatch.setattr(generate_module, "BODY_GAP_SEARCH_CELLS", 1_000_000)
    beside = _boxes(((0, 0, 0), (160, 80, 40)), ((160.05, 20, 0), (210.05, 60, 70)))
    turned = Rotation.from_euler("xyz", [17, 31, 43], degrees=True).apply(beside.vertices_m)
    generated = generate_voxel_grid(
        SurfaceMesh.from_arrays(turned, beside.faces), refine_to_cells=1_000_000
    )
    assert generated.grid.cell_count < 1_000_000
    read = read_near_bodies_message(_messages(generated)[NEAR_BODIES_QUANTITY])
    assert read is not None
    assert read.joined == 1
    assert generated.thinnest_wall_m == pytest.approx(0.040, abs=0.016)
