"""No warning advises a finer voxel spacing when the cell limit set the grid (issue #2681)."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable

import numpy as np
import pytest

from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid, layout_voxel_grid
from mrfoundry.mesh.alignment import Alignment, ReferencePlane
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    FINER_NOT_POSSIBLE,
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
    fill_check_warnings,
    thin_section_warnings,
)
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY, DEFAULT_ALIGNMENT, WALL_ESTIMATE_QUANTITY
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY, PLACE_RESOLVED
from mrfoundry.mesh.near_bodies import (
    GAP_DIAGONAL_NOT_POSSIBLE,
    GAP_SPACING_NOT_POSSIBLE,
    NEAR_BODIES_QUANTITY,
    gap_spacing_exceeds_limit,
    read_near_bodies_message,
)
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    HIDDEN_SECTION_QUANTITY,
    SECTION_RESOLVED,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
    hidden_section_warnings,
    wall_resolution_check,
)

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

BLOCK: Box = ((0.0, 0.0, 0.0), (0.06, 0.04, 0.03))


def _mesh(*bodies: tuple[Box, ...]) -> SurfaceMesh:
    parts = [t0.boxes_union_mesh(boxes) for boxes in bodies]
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts)])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([np.asarray(p.faces) + o for p, o in zip(parts, offsets[:-1], strict=True)]),
        merge_vertices=False,
    )


# A block with a riser 0.2 mm above it, one with a slot of 0.2 mm and one with a fin of 0.2 mm.
GAP = _mesh((BLOCK,), (((0.0, 0.0, 0.0302), (0.03, 0.04, 0.06)),))
SLOT = _mesh(
    (
        ((0.0, 0.0, 0.0), (0.06, 0.04, 0.031)),
        ((0.0, 0.0, 0.031), (0.01, 0.04, 0.0312)),
        ((0.0, 0.0, 0.0312), (0.06, 0.04, 0.06)),
    )
)
FIN = _mesh((BLOCK, ((0.06, 0.0, 0.01), (0.1, 0.04, 0.0102))))
PLATE = _mesh((((0.0, 0.0, 0.0), (0.2, 0.2, 0.002)),))
MAX_CELLS = 30_000


def _advises_finer(warnings: Iterable[RuleWarning]) -> set[str]:
    return {
        warning.quantity
        for warning in warnings
        if "finer voxel spacing" in warning.message.replace(FINER_NOT_POSSIBLE, "")
        or "voxel edges smaller than" in warning.message
        or "a voxel spacing of at most" in warning.message
        or "a denser grid" in warning.message
        or EXPLICIT_INPUT_ADVICE in warning.message
    }


@pytest.mark.parametrize(
    ("mesh", "wall_m", "quantity"),
    [
        (GAP, None, NEAR_BODIES_QUANTITY),
        (GAP, 0.004, NEAR_BODIES_QUANTITY),
        (SLOT, 0.004, UNRESOLVED_GAP_QUANTITY),
        (FIN, None, UNRESOLVED_SURFACE_QUANTITY),
        (FIN, 0.004, UNRESOLVED_SURFACE_QUANTITY),
        (PLATE, 0.005, VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY),
    ],
)
def test_a_grid_at_the_cell_limit_gives_no_advice_to_refine_it(
    mesh: SurfaceMesh, wall_m: float | None, quantity: str
) -> None:
    limited = generate_voxel_grid(mesh, thinnest_wall_m=wall_m, max_cells=MAX_CELLS)
    messages = {w.quantity: w.message for w in limited.warnings}
    assert "a finer one is not possible for this model" in messages[CELL_LIMIT_QUANTITY]
    assert FINER_NOT_POSSIBLE in messages[quantity]
    assert _advises_finer(limited.warnings) == set()
    assert limited.denser_spacing_m is None
    # The same grid, given by hand and far from the limit: there a finer one is possible.
    given = generate_voxel_grid(mesh, spacing_m=limited.grid.spacing_m, thinnest_wall_m=wall_m)
    assert given.grid.shape == limited.grid.shape
    assert quantity in _advises_finer(given.warnings)
    assert all(FINER_NOT_POSSIBLE not in w.message for w in given.warnings)


def test_the_pairs_of_near_bodies_are_still_read_from_the_message() -> None:
    limited = generate_voxel_grid(GAP, max_cells=MAX_CELLS)
    (message,) = [w.message for w in limited.warnings if w.quantity == NEAR_BODIES_QUANTITY]
    read = read_near_bodies_message(message)
    assert read is not None
    assert len(read.listed) == 1
    assert read.diagonal_mm is not None


@pytest.mark.parametrize("wall_m", [None, 0.02])
def test_no_spacing_below_a_gap_is_advised_that_the_limit_refuses(wall_m: float | None) -> None:
    """The gap of 0.2 mm needs 14 million cells: the limit decides, not the grid of the analysis."""

    def message(max_cells: int) -> str:
        made = generate_voxel_grid(
            GAP, spacing_m=0.004, thinnest_wall_m=wall_m, max_cells=max_cells
        )
        return next(w.message for w in made.warnings if w.quantity == NEAR_BODIES_QUANTITY)

    narrow, wide = message(10_000_000), message(20_000_000)
    assert GAP_SPACING_NOT_POSSIBLE in narrow
    assert FINER_NOT_POSSIBLE not in narrow
    assert "voxel edges smaller than" not in narrow
    assert GAP_SPACING_NOT_POSSIBLE not in wide
    assert "voxel edges smaller than the narrowest one keep the bodies apart" in wide
    # Everything else is the same, and the pairs are still read.
    assert narrow.split("; if the gaps")[0] == wide.split("; if the gaps")[0]
    assert read_near_bodies_message(narrow) == read_near_bodies_message(wide)
    # The generator refuses or takes the spacing as the text says.
    with pytest.raises(CellLimitError):
        generate_voxel_grid(GAP, spacing_m=0.985 * 2e-4, max_cells=10_000_000)
    assert generate_voxel_grid(GAP, spacing_m=0.985 * 2e-4, max_cells=20_000_000).grid.mask.any()


def _with_risers(*gaps_m: float) -> SurfaceMesh:
    risers = (
        (((0.03 * i, 0.0, 0.03 + gap_m), (0.03 * i + 0.02, 0.04, 0.06)),)
        for i, gap_m in enumerate(gaps_m)
    )
    return _mesh((BLOCK,), *risers)


@pytest.mark.parametrize(
    ("gaps_m", "counted_m", "alignment", "padding_voxels"),
    [
        ((2e-4,), 2e-4, DEFAULT_ALIGNMENT, 1),
        ((2e-4,), 2e-4, DEFAULT_ALIGNMENT, 4),
        ((2e-4,), 2e-4, Alignment.with_bounding_box(ReferencePlane("p", "z", 0.01)), 1),
        ((4e-4, 2e-4), 2e-4, DEFAULT_ALIGNMENT, 1),
        # The message gives this gap as 0.2 mm, and the app counts from the message.
        ((2.004e-4,), 2e-4, DEFAULT_ALIGNMENT, 1),
    ],
)
def test_the_cells_are_those_of_the_grid_asked_for(
    gaps_m: tuple[float, ...], counted_m: float, alignment: Alignment, padding_voxels: int
) -> None:
    """The narrowest gap as the message gives it, with the alignment and the margin of the grid."""
    mesh = _with_risers(*gaps_m)
    spacing_m = 0.985 * counted_m
    cells = layout_voxel_grid(
        mesh.bounds_m, spacing_m, alignment, padding_voxels=padding_voxels
    ).cell_count

    def advised(max_cells: int) -> bool:
        warnings = generate_voxel_grid(
            mesh, 0.004, alignment=alignment, padding_voxels=padding_voxels, max_cells=max_cells
        ).warnings
        (text,) = (w.message for w in warnings if w.quantity == NEAR_BODIES_QUANTITY)
        assert (GAP_SPACING_NOT_POSSIBLE in text) != ("voxel edges smaller than" in text)
        return "voxel edges smaller than" in text

    assert advised(cells)
    assert not advised(cells - 1)


KEEPS_APART = "voxel edges smaller than the narrowest one keep the bodies apart"
SHORT_DIAGONAL = (
    "a voxel spacing of at most 3.41 mm makes the voxel diagonal smaller than the narrowest one, "
    "which removes this error of the distances"
)


def _near_message(mesh: SurfaceMesh, spacing_m: float, max_cells: int = MAX_CELLS) -> str | None:
    warnings = generate_voxel_grid(mesh, spacing_m, max_cells=max_cells).warnings
    return next((w.message for w in warnings if w.quantity == NEAR_BODIES_QUANTITY), None)


def test_a_grid_with_edges_below_the_gap_is_advised_a_shorter_diagonal() -> None:
    """Two boxes 6 mm apart (issue #3253). On 4 mm voxels they are apart, but not the distances
    right: following the advice removes the part about the distances."""
    mesh = _mesh(
        (((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),), (((0.036, 0.0, 0.0), (0.076, 0.03, 0.03)),)
    )
    text = _near_message(mesh, 0.004)
    assert text is not None
    assert "(0 joined by the grid, 1 kept apart)" in text
    assert SHORT_DIAGONAL in text
    assert KEEPS_APART not in text
    read = read_near_bodies_message(text)
    assert read is not None
    assert (read.diagonal_mm, len(read.listed)) == ("6.643", 1)
    finer = _near_message(mesh, 0.00341)
    assert finer is not None
    assert "distances" not in finer
    assert "if the gaps are meant" not in finer
    # Edges longer than the gap, though the bodies happen to be apart: the advice as before.
    coarse = _near_message(mesh, 0.0065)
    assert coarse is not None
    assert KEEPS_APART in coarse
    assert "removes this error" not in coarse


def test_no_shorter_diagonal_is_advised_that_the_limit_refuses() -> None:
    """The limit is asked about the spacing that is advised, not about one just below the gap."""
    mesh = _mesh(
        (((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),), (((0.036, 0.0, 0.0), (0.076, 0.03, 0.03)),)
    )
    cells = layout_voxel_grid(
        mesh.bounds_m, 0.00341, DEFAULT_ALIGNMENT, padding_voxels=1
    ).cell_count
    allowed, refused = (_near_message(mesh, 0.004, limit) for limit in (cells, cells - 1))
    assert allowed is not None
    assert refused is not None
    assert SHORT_DIAGONAL in allowed
    assert GAP_DIAGONAL_NOT_POSSIBLE in refused
    assert SHORT_DIAGONAL not in refused
    assert GAP_SPACING_NOT_POSSIBLE not in refused
    assert read_near_bodies_message(allowed) == read_near_bodies_message(refused)


def test_a_reference_plane_that_does_not_fit_is_no_cell_limit() -> None:
    """The plane fits no spacing just below the gap, but the grid of the analysis is finer."""
    alignment = Alignment.with_bounding_box(ReferencePlane("p", "x", 0.007))
    mesh = _with_risers(0.00228)
    with pytest.raises(ValueError, match="reference plane"):
        layout_voxel_grid(mesh.bounds_m, 0.985 * 0.00228, alignment)
    warnings = generate_voxel_grid(mesh, 0.0019, alignment=alignment).warnings
    (text,) = (w.message for w in warnings if w.quantity == NEAR_BODIES_QUANTITY)
    assert GAP_SPACING_NOT_POSSIBLE not in text
    assert gap_spacing_exceeds_limit("2.28", mesh.bounds_m, alignment, max_cells=5_000)
    assert gap_spacing_exceeds_limit("0", mesh.bounds_m, alignment, max_cells=MAX_CELLS)


def test_the_other_warnings_of_the_fill_check_say_that_the_limit_allows_no_finer_grid() -> None:
    fill = generate_voxel_grid(FIN, spacing_m=0.002).fill_check
    assert fill is not None
    unresolved = dataclasses.replace(fill, voxel_volume_m3=0.5 * fill.voxel_volume_m3)
    thin = dataclasses.replace(fill, thin_section_fraction=0.5, thin_section_m=0.008)
    for check, quantity in (
        (unresolved, VOLUME_DEVIATION_QUANTITY),
        (thin, THIN_SECTION_QUANTITY),
    ):
        for possible in (True, False):
            warnings = fill_check_warnings(check, finer_possible=possible)
            warnings += thin_section_warnings(check, finer_possible=possible)
            (message,) = [w.message for w in warnings if w.quantity == quantity]
            assert (FINER_INPUT_ADVICE in message) == possible
            assert (FINER_NOT_POSSIBLE in message) == (not possible)


def test_a_thin_plate_at_the_cell_limit_is_asked_only_for_its_wall() -> None:
    limited = generate_voxel_grid(PLATE, max_cells=MAX_CELLS)
    messages = {w.quantity: w.message for w in limited.warnings}
    assert "a finer one is not possible for this model" in messages[CELL_LIMIT_QUANTITY]
    advised = {q for q, message in messages.items() if message.endswith(EXPLICIT_WALL_ADVICE)}
    assert advised == {WALL_ESTIMATE_QUANTITY, VOXELS_ACROSS_WALL_QUANTITY}
    assert _advises_finer(limited.warnings) == set()


@pytest.mark.parametrize("possible", [True, False])
def test_the_warnings_about_the_estimate_name_the_spacing_only_when_it_can_be_finer(
    possible: bool,
) -> None:
    estimate = WallEstimate(
        max_distance_m=0.02,
        spacing_m=0.0025,  # 3.2 voxels across the hidden section
        thickness_m=0.04,
        hidden_max_distance_m=0.004,
        hidden_thickness_m=0.008,
    )
    (hidden,) = hidden_section_warnings(estimate, finer_possible=possible)
    (coarse,) = wall_resolution_check(0.002, 0.001, "estimated", finer_possible=possible).warnings
    assert (hidden.quantity, coarse.quantity) == (
        HIDDEN_SECTION_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
    )
    for warning in (hidden, coarse):
        assert (EXPLICIT_INPUT_ADVICE in warning.message) == possible
        assert (EXPLICIT_WALL_ADVICE in warning.message) == (not possible)


# Low bosses on a block and a short web between two flanges. A boss counts as the wall where the
# grid shows its ridge well enough, so the first two are no taller than half their width.
LOW_BOSS = _mesh(
    (((0.0, 0.0, 0.0), (0.1, 0.08, 0.05)), ((0.03, 0.02, 0.05), (0.06, 0.05, 0.062))),
)
# Taller than half its width and lower than its width: narrow only near its foot.
SQUAT_BOSS = _mesh(
    (((0.0, 0.0, 0.0), (0.1, 0.08, 0.05)), ((0.03, 0.02, 0.05), (0.06, 0.05, 0.068))),
)
_BLUNT_BOSS = _mesh(
    (((0.0, 0.0, 0.0), (0.1, 0.08, 0.05)), ((0.03, 0.02, 0.05), (0.07, 0.06, 0.07))),
)
TAPERED_BOSS = SurfaceMesh.from_arrays(
    np.where(
        _BLUNT_BOSS.vertices_m[:, 2:] > 0.069,
        (0.05, 0.04, 0.0) + _BLUNT_BOSS.vertices_m * (0.6, 0.6, 1.0) - (0.03, 0.024, 0.0),
        _BLUNT_BOSS.vertices_m,
    ),
    _BLUNT_BOSS.faces,
)
SHORT_WEB = _mesh(
    (
        ((0.0, 0.0, 0.0), (0.08, 0.08, 0.03)),
        ((0.03, 0.0, 0.03), (0.05, 0.08, 0.036)),
        ((0.0, 0.0, 0.036), (0.08, 0.08, 0.066)),
    )
)


@pytest.mark.parametrize(
    ("mesh", "max_cells", "quantity"),
    [
        (TAPERED_BOSS, 5_000, HIDDEN_SECTION_QUANTITY),
        (LOW_BOSS, 5_000, HIDDEN_SECTION_QUANTITY),
        (SQUAT_BOSS, 5_000, NARROW_PLACE_QUANTITY),
        (SHORT_WEB, 10_000, NARROW_PLACE_QUANTITY),
    ],
)
def test_a_section_that_is_not_counted_at_the_cell_limit_does_not_ask_for_a_finer_grid(
    mesh: SurfaceMesh, max_cells: int, quantity: str
) -> None:
    limited = generate_voxel_grid(mesh, max_cells=max_cells)
    messages = {w.quantity: w.message for w in limited.warnings}
    assert set(messages) == {CELL_LIMIT_QUANTITY, quantity}
    advice = {
        # At least 5 voxels across them, so the warnings ask for nothing (issue #3044).
        HIDDEN_SECTION_QUANTITY: SECTION_RESOLVED,
        NARROW_PLACE_QUANTITY: PLACE_RESOLVED,
    }
    assert messages[quantity].endswith(advice[quantity])
    assert _advises_finer(limited.warnings) == set()
