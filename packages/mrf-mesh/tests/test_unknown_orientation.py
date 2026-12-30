"""The fill check of a surface whose triangles are not consistently oriented (issue #2520)."""

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.triangle_orientation import orient_triangles
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    SURFACE_ORIENTATION_QUANTITY,
    THIN_SECTION_QUANTITY,
    THIN_SECTIONS_NOT_CHECKED,
    THIN_SECTIONS_WITHOUT_VOIDS,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.generate import locate_grid_quality
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY, read_near_bodies_message
from mrfoundry.mesh.resolution import HIDDEN_SECTION_QUANTITY
from mrfoundry.mesh.voxel_grid import GENERATOR_VERSION

type _Box = tuple[tuple[float, float, float], tuple[float, float, float]]


def _overlapping_blocks(turned: int) -> SurfaceMesh:
    """A block of 120 x 80 x 40 mm with a riser to its bottom, ``turned`` triangles reversed."""
    return _boxes(
        [((0.0, 0.0, 0.0), (0.12, 0.08, 0.04)), ((0.03, 0.01, 0.0), (0.09, 0.07, 0.12))], turned
    )


def _boxes(bounds: list[_Box], turned: int) -> SurfaceMesh:
    """Boxes given by their corners, the first ``turned`` triangles reversed."""
    parts = [trimesh.creation.box(bounds=corners) for corners in bounds]
    vertices = np.vstack([part.vertices for part in parts])
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    faces = np.vstack([part.faces + offset for part, offset in zip(parts, offsets, strict=True)])
    faces[:turned] = faces[:turned, ::-1]
    return SurfaceMesh.from_arrays(vertices, faces)


def _joined_gaps_mm(warnings: tuple[RuleWarning, ...]) -> list[str]:
    """The gaps between separate bodies that the grid joins, as the warning gives them."""
    (warning,) = (w for w in warnings if w.quantity == NEAR_BODIES_QUANTITY)
    text = read_near_bodies_message(warning.message)
    assert text is not None
    assert text.joined == len(text.listed)
    return [pair.gap_mm for pair in text.listed]


def test_a_repaired_body_that_touches_does_not_leave_an_overlap_empty() -> None:
    """Two blocks that overlap, and a riser on the first one with some triangles turned.

    Up to grid version 23 the riser was taken for an overlapping body because of the rounding of an
    STL file, was not repaired, and the overlap of the two blocks stayed empty (issue #2681).
    """
    riser = trimesh.creation.cylinder(radius=0.02, height=0.06, sections=32)
    riser.apply_translation((0.05, 0.04, 0.07))
    blocks = [
        trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.12, 0.08, 0.04)]),
        trimesh.creation.box(bounds=[(0.1, 0.02, 0.01), (0.18, 0.06, 0.03)]),
    ]
    parts = [*blocks, riser]
    points_m = np.vstack([part.vertices for part in parts])
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    sound_faces = np.vstack([p.faces + offset for p, offset in zip(parts, offsets, strict=True)])
    faces = sound_faces.copy()
    faces[-len(riser.faces) + 1 :: 4] = faces[-len(riser.faces) + 1 :: 4, ::-1]
    for rotation in Rotation.random(5, random_state=np.random.default_rng(31)):
        points_mm = (rotation.apply(points_m) * 1000.0).astype(np.float32)
        vertices = points_mm.astype(np.float64) / 1000.0
        sound = SurfaceMesh.from_arrays(vertices, sound_faces, merge_vertices=False)
        turned = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
        repaired = orient_triangles(turned).mesh
        grid = generate_voxel_grid(repaired, 4e-3).grid
        assert np.array_equal(grid.mask, generate_voxel_grid(sound, 4e-3).grid.mask)
    assert int(GENERATOR_VERSION) >= 24


def test_the_volume_of_an_unknown_orientation_is_no_reference() -> None:
    generated = generate_voxel_grid(_overlapping_blocks(6), 2e-3)
    fill = generated.fill_check
    assert fill is not None
    assert fill.mesh_volume_m3 is None
    assert fill.volume_deviation is None
    record = fill.to_provenance()
    assert record["mesh_volume_m3"] is None
    assert record["volume_deviation"] is None
    assert VOLUME_DEVIATION_QUANTITY not in [w.quantity for w in generated.warnings]
    (warning,) = (w for w in generated.warnings if w.quantity == SURFACE_ORIENTATION_QUANTITY)
    assert "the voxel volume was not checked against the model" in warning.message
    assert "where bodies overlap, the voxel grid is empty" in warning.message


def test_the_empty_overlap_is_named_and_no_finer_spacing_is_asked_for() -> None:
    warnings = generate_voxel_grid(_overlapping_blocks(6), 2e-3).warnings
    (warning,) = (w for w in warnings if w.quantity == UNRESOLVED_SURFACE_QUANTITY)
    assert "a finer voxel spacing does not fill an overlap" in warning.message
    assert "repair the orientation of the triangles in CAD" in warning.message
    assert FINER_INPUT_ADVICE not in warning.message


def test_a_known_orientation_keeps_its_reference() -> None:
    fill = generate_voxel_grid(_overlapping_blocks(0), 2e-3).fill_check
    assert fill is not None
    assert fill.volume_deviation is not None
    assert abs(fill.volume_deviation) < 1e-9


def test_a_closed_surface_without_a_volume_is_still_refused() -> None:
    # Each of four triangles in space twice, once per side: closed and consistently oriented.
    corners = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0], [0.0, 0.0, 0.1]])
    vertices = np.vstack([corners[[0, 1, 2]], corners[[0, 1, 3]]])
    faces = np.array([[0, 1, 2], [0, 2, 1], [3, 4, 5], [3, 5, 4]])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    assert mesh.is_watertight
    with pytest.raises(ValueError, match="the mesh volume must be positive"):
        generate_voxel_grid(mesh, 5e-3)


def test_an_open_surface_is_still_refused() -> None:
    mesh = _overlapping_blocks(6)
    opened = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:-1], merge_vertices=False)
    with pytest.raises(ValueError, match="needs a watertight surface mesh"):
        generate_voxel_grid(opened, 5e-3)


@pytest.mark.parametrize("turned", [5, 24, 30])
def test_the_automatic_spacing_does_not_depend_on_the_orientation_of_one_body(turned: int) -> None:
    # The signed volume was the reference: 5 turned triangles refined the grid to the cell
    # limit, and 24 or 30 stopped it.
    block = trimesh.creation.box(extents=(0.1, 0.06, 0.03)).subdivide()
    clean = generate_voxel_grid(SurfaceMesh.from_arrays(block.vertices, block.faces))
    faces = np.array(block.faces)
    rows = np.random.default_rng(2521).choice(len(faces), turned, replace=False)
    faces[rows] = faces[rows][:, ::-1]
    found = generate_voxel_grid(SurfaceMesh.from_arrays(block.vertices, faces))
    assert found.grid.spacing_m == clean.grid.spacing_m
    assert found.thinnest_wall_m == clean.thinnest_wall_m
    np.testing.assert_array_equal(found.grid.mask, clean.grid.mask)


def test_an_empty_overlap_does_not_refine_the_automatic_spacing() -> None:
    # The search for the missing overlap ended at the limit of 100 million cells (issue #2571).
    generated = generate_voxel_grid(_overlapping_blocks(6), max_cells=2_000_000)
    assert generated.grid.mask.size < 500_000
    fill = generated.fill_check
    assert fill is not None
    assert fill.unresolved_surface_fraction > UNRESOLVED_SURFACE_TOLERANCE
    # The parity rule leaves 10 mm walls beside the empty overlap, and they get their voxels.
    assert generated.grid.max_spacing_m <= 0.01 / generated.min_voxels_across_wall
    # They are no wall of the model, so none is reported.
    assert generated.thinnest_wall_m is None
    assert {w.quantity for w in generated.warnings} == {
        SURFACE_ORIENTATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
    }


def test_a_contact_of_bodies_is_no_gap() -> None:
    # The contact face has metal on both sides, so no gap closed there.
    contact: list[_Box] = _SAME_GRID["contact_and_gap"][:2]
    clean = generate_voxel_grid(_boxes(contact, 0))
    found = generate_voxel_grid(_boxes(contact, 6), max_cells=2_000_000)
    assert found.fill_check is not None
    assert found.fill_check.gaps_resolved
    assert found.grid.spacing_m == clean.grid.spacing_m
    np.testing.assert_array_equal(found.grid.mask, clean.grid.mask)
    assert found.thinnest_wall_m == clean.thinnest_wall_m
    assert {w.quantity for w in found.warnings} == {SURFACE_ORIENTATION_QUANTITY}


def test_a_face_inside_the_metal_is_no_gap_when_the_orientation_is_known() -> None:
    # The parity changes across the riser faces inside the block; the metal does not.
    generated = generate_voxel_grid(_overlapping_blocks(0), max_cells=1_000_000)
    assert generated.fill_check is not None
    assert generated.fill_check.unresolved_gap_fraction == 0.0
    assert generated.warnings == ()


def test_an_oblique_overlap_does_not_refine_the_automatic_spacing() -> None:
    # Rotated and stored as float32, as in an STL file, the common faces lie on each other
    # only up to rounding.
    mesh = _overlapping_blocks(6)
    rotation = Rotation.from_euler("xyz", [17.0, 31.0, 43.0], degrees=True).as_matrix()
    vertices = (mesh.vertices_m @ rotation.T).astype(np.float32).astype(np.float64)
    oblique = SurfaceMesh.from_arrays(vertices, mesh.faces)
    generated = generate_voxel_grid(oblique, max_cells=4_000_000)
    assert not any(w.quantity == "spacing_m" for w in generated.warnings)
    assert generated.fill_check is not None
    assert not generated.fill_check.surface_resolved


def test_faces_that_nearly_touch_are_still_searched_for() -> None:
    # 10 um apart: a gap, for all the program can tell.
    apart: list[_Box] = [((0.0, 0.0, 0.0), (0.05,) * 3), ((0.05001, 0.0, 0.0), (0.1, 0.05, 0.05))]
    clean = generate_voxel_grid(_boxes(apart, 0), max_cells=200_000)
    found = generate_voxel_grid(_boxes(apart, 6), max_cells=200_000)
    assert found.grid.spacing_m == clean.grid.spacing_m
    assert "spacing_m" in {w.quantity for w in found.warnings}
    assert _joined_gaps_mm(found.warnings) == ["0.01"]


_BLOCK: _Box = ((0.0, 0.0, 0.0), (0.2, 0.2, 0.2))
_TIE: list[_Box] = [((0.0, 0.0, 0.0), (0.12, 0.08, 0.04)), ((0.03, 0.01, 0.0), (0.09, 0.07, 0.12))]
_SAME_GRID: dict[str, list[_Box]] = {
    # The first voxels of 25 mm lose the 5 mm fin that stands on the block.
    "fin": [_BLOCK, ((0.05, 0.0975, 0.2), (0.15, 0.1025, 0.3))],
    "fin_reaching_into_the_block": [_BLOCK, ((0.05, 0.0975, 0.1), (0.15, 0.1025, 0.3))],
    "gap": [((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.051, 0.0, 0.0), (0.1, 0.05, 0.05))],
    "contact_and_gap": [
        ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),
        ((0.05, 0.01, 0.01), (0.1, 0.03, 0.03)),
        ((0.0, 0.051, 0.0), (0.05, 0.1, 0.05)),
    ],
}


@pytest.mark.parametrize("name", sorted(_SAME_GRID))
def test_a_lost_wall_or_gap_is_searched_for_as_on_the_repaired_model(name: str) -> None:
    clean = generate_voxel_grid(_boxes(_SAME_GRID[name], 0), max_cells=1_000_000)
    found = generate_voxel_grid(_boxes(_SAME_GRID[name], 6), max_cells=1_000_000)
    assert found.grid.spacing_m == clean.grid.spacing_m
    assert found.grid.shape == clean.grid.shape
    assert found.fill_check is not None
    assert found.fill_check.surface_resolved


def test_a_thin_wall_beside_an_empty_overlap_still_gets_its_voxels() -> None:
    fin: _Box = ((0.1, 0.0385, 0.03), (0.18, 0.0415, 0.1))
    with_fin = generate_voxel_grid(_boxes([*_TIE, fin], 6), max_cells=1_000_000)
    without = generate_voxel_grid(_boxes(_TIE, 6), max_cells=1_000_000)
    # The 3 mm fin asks for finer voxels than the 10 mm walls that the overlap leaves.
    assert with_fin.grid.max_spacing_m < without.grid.max_spacing_m
    layer = with_fin.grid.mask[
        int((0.17 - with_fin.grid.origin_m[0]) / with_fin.grid.spacing_m[0]),
        :,
        int((0.09 - with_fin.grid.origin_m[2]) / with_fin.grid.spacing_m[2]),
    ]
    assert layer.any()


def test_the_share_of_lost_surface_rises_before_a_pass_brings_the_wall_back() -> None:
    # So a pass that does not lower the share is no reason to stop.
    found = generate_voxel_grid(_boxes(_SAME_GRID["fin"], 6), max_cells=1_000_000)
    shares = [p.fill_check.unresolved_surface_fraction for p in found.estimate_passes]
    assert shares[0] < shares[1] < shares[2]
    assert shares[3] == 0.0


def test_a_closed_gap_is_reported_whatever_the_orientation() -> None:
    base: _Box = ((-0.01, -0.01, -0.05), (0.11, 0.06, 0.0))
    for turned in (0, 6):
        warnings = generate_voxel_grid(_boxes(_SAME_GRID["gap"], turned), 6.25e-3).warnings
        assert _joined_gaps_mm(warnings) == ["1"]
        # On a common base the two blocks are one body, and the gap is a slot in it.
        slot = _boxes([*_SAME_GRID["gap"], base], turned)
        warnings = generate_voxel_grid(slot, 6.25e-3).warnings
        assert NEAR_BODIES_QUANTITY not in {w.quantity for w in warnings}
        (warning,) = (w for w in warnings if w.quantity == UNRESOLVED_GAP_QUANTITY)
        assert "give a finer voxel spacing" in warning.message


def _oblique(mesh: SurfaceMesh) -> SurfaceMesh:
    rotation = Rotation.from_euler("xyz", [17.0, 31.0, 43.0], degrees=True).as_matrix()
    return SurfaceMesh.from_arrays(mesh.vertices_m @ rotation.T, mesh.faces)


# Two touching 50 mm blocks with a 3 mm fin.
_FIN_ON_BLOCKS: list[_Box] = [
    ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),
    ((0.05, 0.005, 0.005), (0.1, 0.055, 0.055)),
    ((0.005, 0.0235, 0.05), (0.045, 0.0265, 0.06)),
]


def test_a_thin_fin_is_found_without_a_known_orientation() -> None:
    """Up to grid version 27 the grid settled at 7.7 mm without the fin (issue #2660)."""
    found = generate_voxel_grid(_oblique(_boxes(_FIN_ON_BLOCKS, 6)))
    clean = generate_voxel_grid(_oblique(_boxes(_FIN_ON_BLOCKS, 0)))
    assert clean.thinnest_wall_m is not None
    assert found.thinnest_wall_m == pytest.approx(clean.thinnest_wall_m, rel=0.1)
    assert found.grid.max_spacing_m == pytest.approx(clean.grid.max_spacing_m, rel=0.1)
    assert found.fill_check is not None
    assert found.fill_check.thin_section_without_voids
    assert found.fill_check.to_provenance()["thin_section_without_voids"] is True
    assert clean.fill_check is not None
    assert not clean.fill_check.thin_section_without_voids
    assert int(GENERATOR_VERSION) >= 28


def test_the_warning_says_which_thin_sections_were_not_checked() -> None:
    rotated = _oblique(_boxes(_FIN_ON_BLOCKS, 6))
    (warning,) = generate_voxel_grid(rotated).warnings
    assert warning.quantity == SURFACE_ORIENTATION_QUANTITY
    assert THIN_SECTIONS_WITHOUT_VOIDS in warning.message
    assert (
        "between an outer surface and a void, between two voids or inside a void was not"
        in warning.message
    )
    assert "can be missing from the grid" in warning.message
    assert "an estimated thinnest wall can be too large" in warning.message
    # A given thinnest wall leaves the check out on any model.
    given = generate_voxel_grid(rotated, thinnest_wall_m=0.02)
    (warning,) = (w for w in given.warnings if w.quantity == SURFACE_ORIENTATION_QUANTITY)
    assert "thin" not in warning.message


def test_without_known_shells_the_warning_says_that_nothing_was_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mrfoundry.mesh.generate.outward_signs", lambda _mesh: None)
    generated = generate_voxel_grid(_oblique(_boxes(_FIN_ON_BLOCKS, 6)))
    assert generated.fill_check is not None
    assert generated.fill_check.thin_section_skipped
    (warning,) = generated.warnings
    assert THIN_SECTIONS_NOT_CHECKED in warning.message
    assert THIN_SECTIONS_WITHOUT_VOIDS not in warning.message


_PLATE: _Box = ((0.0, 0.0, 0.0), (0.12, 0.08, 0.03))


@pytest.mark.parametrize(
    "bounds",
    [
        # The grid keeps 1 mm of the plate beside the empty overlap; no body is that thin.
        [_PLATE, ((0.001, 0.02, 0.02), (0.05, 0.06, 0.11))],
        # The overlap is empty and 0.5 mm thick.
        [_PLATE, ((0.02, 0.02, 0.0295), (0.07, 0.06, 0.11))],
        # A flat void: thin, but not metal.
        [((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.03, 0.03, 0.049), (0.07, 0.07, 0.051))],
        # The overlap of all three is filled and 3 mm thick; each body is at least 18 mm thick.
        [
            ((0.0, 0.0, 0.0), (0.08, 0.06, 0.03)),
            ((0.02, 0.01, 0.02), (0.05, 0.04, 0.07)),
            ((0.03, 0.02, 0.027), (0.09, 0.05, 0.045)),
        ],
    ],
    ids=["riser_near_an_edge", "shallow_overlap", "flat_void", "three_overlapping_bodies"],
)
def test_no_thin_section_is_invented(bounds: list[_Box]) -> None:
    generated = generate_voxel_grid(_oblique(_boxes(bounds, 6)), 2.5e-3)
    fill = generated.fill_check
    assert fill is not None
    assert fill.thin_section_without_voids
    assert fill.thin_section_fraction is not None
    assert fill.thin_section_fraction < 0.002


def test_a_wall_of_two_touching_bodies_counts_as_one() -> None:
    # Two plates of 6 mm on each other, 12 mm together: four voxels at 2.8 mm, not at 3.2 mm.
    plates: list[_Box] = [
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.006)),
        ((0.002, 0.002, 0.006), (0.098, 0.098, 0.012)),
    ]
    for spacing_m, share in ((2.8e-3, 0.08), (3.2e-3, 0.46)):
        for turned in (0, 6):
            fill = generate_voxel_grid(
                _boxes(plates, turned), spacing_m, min_voxels_across_wall=4
            ).fill_check
            assert fill is not None
            assert fill.thin_section_without_voids == (turned > 0)
            assert fill.thin_section_fraction == pytest.approx(share, abs=0.01)


def test_a_section_without_a_ridge_is_named() -> None:
    # A 12 mm web 6 mm tall between two flanges of 30 mm: the estimate does not see it.
    beam: list[_Box] = [
        ((0.0, 0.0, 0.0), (0.12, 0.1, 0.03)),
        ((0.054, 0.0, 0.03), (0.066, 0.1, 0.036)),
        ((0.0, 0.0, 0.036), (0.12, 0.1, 0.066)),
    ]
    for spacing_m, quantities in (
        (3e-3, {HIDDEN_SECTION_QUANTITY}),
        (4e-3, {HIDDEN_SECTION_QUANTITY, THIN_SECTION_QUANTITY}),
    ):
        clean, found = (
            generate_voxel_grid(_oblique(_boxes(beam, turned)), spacing_m) for turned in (0, 6)
        )
        assert {w.quantity for w in clean.warnings} == quantities
        assert {w.quantity for w in found.warnings} == quantities | {SURFACE_ORIENTATION_QUANTITY}
        assert clean.fill_check is not None
        assert found.fill_check is not None
        assert found.fill_check.thin_section_fraction == clean.fill_check.thin_section_fraction


def test_a_sheet_without_volume_does_not_stop_the_check() -> None:
    mesh = _oblique(_boxes(_FIN_ON_BLOCKS, 6))
    sheet = np.array([[0.2, 0.0, 0.0], [0.21, 0.0, 0.0], [0.2, 0.01, 0.0]])
    with_sheet = SurfaceMesh.from_arrays(
        np.vstack([mesh.vertices_m, sheet]),
        np.vstack([mesh.faces, np.array([[0, 1, 2], [0, 2, 1]]) + len(mesh.vertices_m)]),
    )
    fill = generate_voxel_grid(with_sheet, 2.5e-3).fill_check
    assert fill is not None
    assert fill.thin_section_without_voids
    assert fill.thin_section_fraction == pytest.approx(0.0256, abs=0.002)


def test_the_check_does_not_depend_on_the_list_of_triangles() -> None:
    mesh = _oblique(_boxes(_FIN_ON_BLOCKS, 0))
    results = []
    for seed in range(3):
        rng = np.random.default_rng(seed)
        faces = np.array([np.roll(f, rng.integers(3)) for f in mesh.faces])
        rows = rng.choice(len(faces), 9, replace=False)
        faces[rows] = faces[rows][:, ::-1]
        listed = SurfaceMesh.from_arrays(mesh.vertices_m, faces[rng.permutation(len(faces))])
        generated = generate_voxel_grid(listed)
        assert generated.fill_check is not None
        assert generated.fill_check.thin_section_without_voids
        results.append((generated.grid.shape, generated.thinnest_wall_m))
    assert results[1:] == results[:-1]


def test_the_located_check_has_the_same_thin_sections() -> None:
    mesh = _oblique(_boxes(_FIN_ON_BLOCKS, 6))
    generated = generate_voxel_grid(mesh, 2.5e-3)
    assert generated.fill_check is not None
    located = locate_grid_quality(mesh, generated)
    assert located.thin_section_samples is not None
    assert located.thin_section_hits is not None
    share = located.thin_section_hits.sum() / located.thin_section_samples.sum()
    assert share == pytest.approx(generated.fill_check.thin_section_fraction)
    # Only the fin, the last 12 triangles, is thin.
    assert located.thin_section_hits[:24].sum() == 0
    assert located.thin_section_hits[24:].sum() > 0


def test_the_generator_version_tells_these_grids_from_older_ones() -> None:
    # Version 16 took the signed volume as the reference, and version 17 refined the grid to
    # look for the empty overlap, so the automatic spacing differs from both.
    assert int(GENERATOR_VERSION) >= 18
