"""Automatic spacing with reference planes, wide padding and tight cell limits.

Issues #2246, #2248 and #2249.
"""

import itertools
import math

import numpy as np
import pytest

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import (
    Alignment,
    CellLimitError,
    GeneratedVoxelGrid,
    PlanePlacement,
    ReferencePlane,
    generate_voxel_grid,
)
from mrfoundry.mesh import alignment as alignment_module
from mrfoundry.mesh.alignment import AXES, _aligned_spacing, layout_voxel_grid
from mrfoundry.mesh.generate import MIN_REFINEMENT_RATIO, WALL_ESTIMATE_QUANTITY, _fit_cell_limit

_CORNERS = np.array(
    [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]],
    dtype=np.float64,
)
_FACES = np.array(
    [
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
        [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7],
    ]
)  # fmt: skip
CUBE_M = 0.1
WALL_M = 0.012


def _box(*size_m: float) -> SurfaceMesh:
    return SurfaceMesh(_CORNERS * np.array(size_m), _FACES)


def _hollow_cube() -> SurfaceMesh:
    """A 100 mm cube with a closed void inside a 12 mm wall."""
    inner = WALL_M + _CORNERS * (CUBE_M - 2.0 * WALL_M)
    return SurfaceMesh(
        np.vstack([_CORNERS * CUBE_M, inner]), np.vstack([_FACES, _FACES[:, ::-1] + 8])
    )


def _plane_x(coordinate_m: float) -> Alignment:
    return Alignment.with_bounding_box(ReferencePlane("p", "x", coordinate_m))


def _assert_plane_on_a_face(generated: GeneratedVoxelGrid, coordinate_m: float) -> None:
    faces = (coordinate_m - generated.grid.origin_m[0]) / generated.grid.spacing_m[0]
    assert faces == pytest.approx(round(faces), abs=1e-6)


# --- #2246: the padding makes up most of the cells ------------------------------------------


@pytest.mark.parametrize(("padding", "max_cells"), [(20, 72_000), (100, 8_200_000)])
def test_wide_padding_gets_the_coarser_grid_that_fits(padding: int, max_cells: int) -> None:
    generated = generate_voxel_grid(
        _box(1.0, 0.1, 0.1), padding_voxels=padding, max_cells=max_cells
    )
    assert math.prod(generated.grid.shape) <= max_cells
    # One more cell along x would exceed the limit: the grid is not coarser than needed.
    nx, ny, nz = generated.grid.shape
    assert (nx + 1) * ny * nz > max_cells
    assert any(w.quantity == "spacing_m" for w in generated.warnings)


def test_every_limit_that_one_cell_per_axis_meets_gives_a_grid() -> None:
    rng = np.random.default_rng(2246)
    for _ in range(300):
        extents = rng.uniform(0.01, 1.0, 3)
        padding = int(rng.integers(1, 60))
        smallest = (1 + 2 * padding) ** 3
        max_cells = int(smallest * rng.uniform(1.0, 1.1))
        bounds = np.array([np.zeros(3), extents])
        target = float(extents.min()) / 8.0
        layout, used = _fit_cell_limit(
            bounds, target, Alignment(bounding_box=True), padding, max_cells
        )
        assert layout.cell_count <= max_cells
        assert used >= target


def test_a_limit_below_the_coarsest_grid_is_a_cell_limit_error() -> None:
    # A plane inside the model needs two cells along x, so (2 + 2 * 1) * 3 * 3 = 36 in all.
    mesh = _box(CUBE_M, CUBE_M, CUBE_M)
    alignment = Alignment.reference_planes(ReferencePlane("p", "x", 0.05))
    with pytest.raises(CellLimitError, match="no grid of at most max_cells=30 cells was found"):
        generate_voxel_grid(mesh, alignment=alignment, max_cells=30)


# --- #2248: a plane that halves the voxels on its axis --------------------------------------


@pytest.mark.parametrize("part", [13, 14, 15, 16])
def test_a_plane_does_not_send_the_spacing_to_the_cell_limit(part: int) -> None:
    max_cells = 5_000_000
    plain = generate_voxel_grid(_hollow_cube(), max_cells=max_cells)
    generated = generate_voxel_grid(
        _hollow_cube(), alignment=_plane_x(CUBE_M / part), max_cells=max_cells
    )
    assert generated.estimate_stable
    assert not generated.warnings
    assert generated.thinnest_wall_m == pytest.approx(WALL_M, abs=generated.grid.max_spacing_m)
    _assert_plane_on_a_face(generated, CUBE_M / part)
    # The plane may halve the voxels on its axis, not refine the grid as a whole.
    assert math.prod(generated.grid.shape) < 2 * math.prod(plain.grid.shape)


# --- #2249: a plane that the first spacings cannot take -------------------------------------


@pytest.mark.parametrize(
    ("mesh", "coordinate_m", "wall_m"),
    [(_hollow_cube(), 0.005, WALL_M), (_box(CUBE_M, CUBE_M, CUBE_M), 0.00625, CUBE_M)],
    ids=["hollow", "solid"],
)
def test_a_plane_that_a_finer_grid_can_take_is_not_refused(
    mesh: SurfaceMesh, coordinate_m: float, wall_m: float
) -> None:
    generated = generate_voxel_grid(mesh, alignment=_plane_x(coordinate_m))
    assert generated.estimate_stable
    assert not generated.warnings
    assert generated.thinnest_wall_m == pytest.approx(wall_m, abs=generated.grid.max_spacing_m)
    _assert_plane_on_a_face(generated, coordinate_m)


def test_a_given_wall_too_coarse_for_the_plane_gets_a_finer_grid() -> None:
    generated = generate_voxel_grid(
        _box(CUBE_M, CUBE_M, CUBE_M), alignment=_plane_x(0.005), thinnest_wall_m=0.05
    )
    assert generated.grid.max_spacing_m <= 0.05 / 4.0
    assert not generated.warnings
    _assert_plane_on_a_face(generated, 0.005)


def test_the_plane_never_lets_a_grid_confirm_itself() -> None:
    """The second pass of the solid cube is coarser, but the plane allows no coarser grid."""
    generated = generate_voxel_grid(_box(CUBE_M, CUBE_M, CUBE_M), alignment=_plane_x(CUBE_M / 16.0))
    first, second = generated.estimate_passes[:2]
    assert first.shape != second.shape
    assert second.spacing_m <= first.spacing_m / MIN_REFINEMENT_RATIO * (1.0 + 1e-9)


def test_a_plane_that_no_grid_within_the_limit_can_take_is_an_error() -> None:
    # 1009 is prime, so x = 100 mm / 1009 needs 1009 cells along x.
    with pytest.raises(
        CellLimitError, match="no grid of at most max_cells=1000000 cells was found"
    ):
        generate_voxel_grid(
            _box(CUBE_M, CUBE_M, CUBE_M), alignment=_plane_x(CUBE_M / 1009), max_cells=1_000_000
        )


@pytest.mark.parametrize("placement", list(PlanePlacement))
def test_aligned_spacing_takes_the_fewest_cells_along_the_axis_of_the_plane(
    placement: PlanePlacement,
) -> None:
    bounds = np.array([[0.0, 0.0, 0.0], [0.1, 0.07, 0.05]])
    # A plane at 1 / part of the box passes through voxel centers only for an even part.
    step = 2 if placement is PlanePlacement.VOXEL_CENTERS else 1
    for part in range(2, 60, step):
        plane = ReferencePlane("p", "x", 0.1 / part, placement)
        alignment = Alignment.with_bounding_box(plane)
        aligned = _aligned_spacing(bounds, 0.02, alignment, 10**9)
        assert aligned is not None
        layout_voxel_grid(bounds, aligned, alignment)  # takes the plane
        # Every whole cell count along x with a coarser spacing fails.
        for cells in range(5, round(0.1 / aligned)):
            with pytest.raises(ValueError, match="cannot lie on voxel"):
                layout_voxel_grid(bounds, 0.1 / cells, alignment)


@pytest.mark.parametrize("block", [alignment_module._COUNT_BLOCK, 3])
def test_aligned_spacing_takes_the_first_cell_count_that_the_layout_takes(
    block: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Planes at a fraction of the box, rounded to a micrometer: some miss the grid of the
    # coarsest spacing and meet it within the coordinate band of a finer one.
    monkeypatch.setattr(alignment_module, "_COUNT_BLOCK", block)
    rng = np.random.default_rng(5)
    bounds = np.array([[0.0, 0.0, 0.0], [0.1, 0.07, 0.05]])

    def takes(cells: int, alignment: Alignment) -> bool:
        try:
            layout_voxel_grid(bounds, 0.1 / cells, alignment)
        except ValueError:
            return False
        return True

    for case in range(60):
        parts = int(rng.integers(12, 60))
        coordinate_m = round(0.1 * int(rng.integers(1, parts)) / parts, 6)
        plane = ReferencePlane("p", "x", coordinate_m, list(PlanePlacement)[case % 2])
        alignment = Alignment.with_bounding_box(plane)
        cells = next((n for n in range(5, 200) if takes(n, alignment)), None)
        if cells is None:
            continue
        expected_m = 0.02 if cells == 5 else 0.1 / cells
        assert _aligned_spacing(bounds, 0.02, alignment, 10**9) == pytest.approx(expected_m)


def test_aligned_spacing_keeps_a_spacing_that_already_works() -> None:
    bounds = np.array([[0.0, 0.0, 0.0], [0.1, 0.07, 0.05]])
    for alignment in (
        Alignment.none(),
        Alignment(bounding_box=True),
        Alignment.reference_planes(ReferencePlane("p", "x", 0.0123)),
        _plane_x(0.05),
    ):
        assert _aligned_spacing(bounds, 0.0137, alignment, 10**9) == 0.0137


# --- several planes, and a limit that no finer grid meets -----------------------------------

_CENTERS = PlanePlacement.VOXEL_CENTERS
_CUBE = _box(CUBE_M, CUBE_M, CUBE_M)


@pytest.mark.parametrize("order", [1, -1])
def test_several_planes_are_taken_in_any_order(order: int) -> None:
    planes = (ReferencePlane("a", "x", 0.0025, _CENTERS), ReferencePlane("b", "y", 0.001, _CENTERS))
    generated = generate_voxel_grid(_CUBE, alignment=Alignment.with_bounding_box(*planes[::order]))
    assert generated.estimate_stable
    for axis, plane in enumerate(planes):
        voxels = (plane.coordinate_m - generated.grid.origin_m[axis]) / generated.grid.spacing_m[
            axis
        ]
        assert voxels % 1.0 == pytest.approx(0.5, abs=1e-6)


def test_the_layout_takes_every_aligned_spacing() -> None:
    rng = np.random.default_rng(2249)
    for _ in range(200):
        extents = rng.uniform(0.02, 0.3, 3)
        planes = tuple(
            ReferencePlane(
                AXES[axis],
                AXES[axis],
                float(extent * rng.integers(1, 12) / (2 * rng.integers(6, 15))),
                list(PlanePlacement)[int(rng.integers(2))],
            )
            for axis, extent in enumerate(extents[:2])
        )
        alignment = Alignment.with_bounding_box(*planes)
        bounds = np.array([np.zeros(3), extents])
        requested = float(rng.uniform(0.005, 0.05))
        aligned = _aligned_spacing(bounds, requested, alignment, 10**8)
        if aligned is not None:
            assert aligned <= requested
            layout_voxel_grid(bounds, aligned, alignment)


def test_a_plane_at_the_edge_of_the_band_is_judged_as_by_the_layout() -> None:
    # The plane misses a voxel face by the whole band of 0.01 voxels, so the last bit of the
    # division decides, and it has to decide alike in the search and in the layout.
    bounds = np.array(
        [
            [10.147978547360538, -2.0556577327378003, 11.371339869242952],
            [10.229109025259731, -1.8963932774125858, 11.399096318888464],
        ]
    )
    alignment = Alignment.with_bounding_box(ReferencePlane("p", "x", 10.203958577110981))
    aligned = _aligned_spacing(bounds, 0.003706582549758266, alignment, 10**6)
    assert aligned is not None
    assert layout_voxel_grid(bounds, aligned, alignment).shape == (73, 71, 14)


@pytest.mark.parametrize(
    ("mesh", "wall_m", "max_cells"),
    [(_hollow_cube(), None, 20_000), (_CUBE, 0.4 / 22.0, 25_000)],
    ids=["estimated", "given"],
)
def test_a_coarser_grid_is_taken_when_no_finer_one_fits(
    mesh: SurfaceMesh, wall_m: float | None, max_cells: int
) -> None:
    # Only 20, 60, 100, ... cells along x put this plane on voxel centers.
    alignment = Alignment.with_bounding_box(ReferencePlane("p", "x", 0.0025, _CENTERS))
    generated = generate_voxel_grid(
        mesh, alignment=alignment, thinnest_wall_m=wall_m, max_cells=max_cells
    )
    assert generated.grid.shape[0] == 22
    assert math.prod(generated.grid.shape) <= max_cells
    assert any(w.quantity == "spacing_m" for w in generated.warnings)


@pytest.mark.parametrize("part", [9, 10, 11])
def test_planes_on_every_axis_never_repeat_the_grid(part: int) -> None:
    planes = [ReferencePlane(axis, axis, CUBE_M / part) for axis in AXES]
    generated = generate_voxel_grid(_CUBE, alignment=Alignment.with_bounding_box(*planes))
    shapes = [record.shape for record in generated.estimate_passes]
    assert all(a != b for a, b in itertools.pairwise(shapes))
    assert generated.estimate_stable
    assert generated.thinnest_wall_m == pytest.approx(CUBE_M, abs=generated.grid.max_spacing_m)


@pytest.mark.parametrize(("part", "max_cells"), [(9, 3_000), (10, 10_000), (11, 10_000)])
def test_a_grid_repeated_by_the_cell_limit_does_not_settle(part: int, max_cells: int) -> None:
    planes = [ReferencePlane(axis, axis, CUBE_M / part) for axis in AXES]
    generated = generate_voxel_grid(
        _CUBE, alignment=Alignment.with_bounding_box(*planes), max_cells=max_cells
    )
    first, second = generated.estimate_passes
    assert first.shape == second.shape
    assert second.change_voxels is None
    assert not generated.estimate_stable
    assert {w.quantity for w in generated.warnings} >= {"spacing_m", WALL_ESTIMATE_QUANTITY}


def test_a_spacing_far_below_the_limit_is_coarsened_to_a_grid_that_fits() -> None:
    alignment = Alignment.with_bounding_box(ReferencePlane("p", "z", 0.001))
    generated = generate_voxel_grid(
        _box(0.2, 0.1, 0.004), alignment=alignment, thinnest_wall_m=0.001, max_cells=20_000
    )
    assert generated.grid.shape == (80, 41, 6)
    assert [w.quantity for w in generated.warnings][:1] == ["spacing_m"]


@pytest.mark.parametrize("wall_m", [1e-300, 1e-9])
def test_a_plane_that_never_fits_ends_with_an_error_that_names_it(wall_m: float) -> None:
    # The minimum face of the box always lies on a voxel face, never on a voxel center.
    alignment = Alignment.with_bounding_box(ReferencePlane("p", "x", 0.0, _CENTERS))
    with pytest.raises(CellLimitError, match=r"reference plane 'p' at x = 0.0 m; drop a"):
        generate_voxel_grid(_CUBE, alignment=alignment, thinnest_wall_m=wall_m, max_cells=50_000)


@pytest.mark.parametrize("part", [6, 7, 12, 13])
def test_a_plane_rounded_to_a_micrometer_gets_the_grid_of_the_exact_one(part: int) -> None:
    # The rounding is within the coordinate band only for a spacing finer than the coarsest
    # one that reaches this number of cells.
    alignment = _plane_x(round(CUBE_M / part, 6))
    explicit = generate_voxel_grid(_CUBE, CUBE_M / part, alignment=alignment)
    generated = generate_voxel_grid(_CUBE, alignment=alignment)
    assert explicit.grid.shape == (part + 2,) * 3
    assert generated.grid.shape[0] - 2 in (part, 2 * part)
    assert generated.warnings == ()
    assert generated.estimate_stable
