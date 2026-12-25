"""The automatic spacing does not look for gaps that no grid opens (issue #2673)."""

import itertools

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid
from mrfoundry.mesh import generate as generate_module
from mrfoundry.mesh.alignment import layout_voxel_grid
from mrfoundry.mesh.fill_check import (
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    _Boundary,
    _gaps_narrower_than,
    _neighborhood_flags,
    _opens_gaps,
    _Samples,
)
from mrfoundry.mesh.generate import DEFAULT_ALIGNMENT, _FillSource

MAX_CELLS = 1_000_000
FINEST_M = 1e-3
"""About the finest voxel edge of ``MAX_CELLS`` cells for the models below (100 mm)."""
OBLIQUE_DEG = (17.0, 31.0, 43.0)


def _box(
    low_mm: tuple[float, float, float], high_mm: tuple[float, float, float]
) -> trimesh.Trimesh:
    box: trimesh.Trimesh = trimesh.creation.box(bounds=1e-3 * np.array([low_mm, high_mm]))
    return box


def _mesh(
    *parts: trimesh.Trimesh, rotation_deg: tuple[float, float, float] | None = None, turned: int = 0
) -> SurfaceMesh:
    """The bodies in one mesh, the first ``turned`` triangles reversed."""
    vertices = np.vstack([part.vertices for part in parts])
    offsets = itertools.accumulate((len(part.vertices) for part in parts[:-1]), initial=0)
    faces = np.vstack([part.faces + offset for part, offset in zip(parts, offsets, strict=True)])
    faces[:turned] = faces[:turned, ::-1]
    if rotation_deg is not None:
        rotation = Rotation.from_euler("xyz", rotation_deg, degrees=True).as_matrix()
        vertices = vertices @ rotation.T
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def _neck(turn_deg: float) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """A ring 50 mm high and the 40 mm cylinder that fills it, 24 facets each. Turned against
    each other, the facets leave slits up to 0.17 mm deep."""
    ring = trimesh.creation.annulus(r_min=0.02, r_max=0.05, height=0.05, sections=24)
    cylinder = trimesh.creation.cylinder(radius=0.02, height=0.1, sections=24)
    turn = np.eye(4)
    turn[:3, :3] = Rotation.from_euler("z", turn_deg, degrees=True).as_matrix()
    cylinder.apply_transform(turn)
    cylinder.apply_translation([0.0, 0.0, 0.025])
    return ring, cylinder


def _slot(width_mm: float) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    return (
        _box((0.0, 0.0, 0.0), (100.0, 60.0, 40.0)),
        _box((0.0, 0.0, 40.0 + width_mm), (100.0, 60.0, 80.0 + width_mm)),
    )


def _wedge(width_mm: float) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """Two blocks with a gap that opens from 1 um to ``width_mm`` along 100 mm."""
    lower, upper = _slot(1e-3)
    vertices = np.array(upper.vertices)
    bottom = vertices[:, 2] < 0.05
    vertices[bottom, 2] += 1e-3 * width_mm * vertices[bottom, 0] / 0.1
    upper.vertices = vertices
    return lower, upper


def _u_shape(slot_mm: float) -> trimesh.Trimesh:
    """One body with a slot 40 mm deep."""
    left, right = 50.0 - slot_mm / 2.0, 50.0 + slot_mm / 2.0
    outline = 1e-3 * np.array(
        [(0, 0), (100, 0), (100, 60), (right, 60), (right, 20), (left, 20), (left, 60), (0, 60)]
    )
    n = len(outline)
    low = np.c_[outline, np.zeros(n)]
    cap = np.array([(0, 1, 5), (1, 4, 5), (1, 2, 4), (2, 3, 4), (0, 5, 7), (5, 6, 7)])
    sides = [
        triangle
        for i, j in itertools.pairwise([*range(n), 0])
        for triangle in ((i, j, j + n), (i, j + n, i + n))
    ]
    return trimesh.Trimesh(
        np.vstack([low, low + np.array([0.0, 0.0, 0.05])]),
        np.vstack([cap[:, ::-1], cap + n, sides]),
        process=False,
    )


def _searching_for_every_gap(
    mesh: SurfaceMesh, monkeypatch: pytest.MonkeyPatch
) -> GeneratedVoxelGrid:
    """The grid of a search that every closed gap refines, as before issue #2673."""
    with monkeypatch.context() as patch:
        patch.setattr(
            _FillSource,
            "finer_grid_opens_gaps",
            lambda _, grid, fill, *rest: not fill.gaps_resolved,
        )
        return generate_voxel_grid(mesh, max_cells=MAX_CELLS)


@pytest.mark.parametrize("rotation_deg", [None, OBLIQUE_DEG])
@pytest.mark.parametrize("turned", [0, 9])
def test_slits_between_facets_do_not_refine_the_grid(
    rotation_deg: tuple[float, float, float] | None, turned: int
) -> None:
    generated = generate_voxel_grid(
        _mesh(*_neck(7.0), rotation_deg=rotation_deg, turned=turned), max_cells=MAX_CELLS
    )
    quantities = {w.quantity for w in generated.warnings}
    assert UNRESOLVED_GAP_QUANTITY in quantities
    assert generated.thinnest_wall_m is None
    if turned and rotation_deg:
        return  # without thin sections the estimate has to settle, and the slits disturb it
    assert generated.grid.mask.size < 100_000
    assert "spacing_m" not in quantities


def test_the_passes_are_the_first_ones_of_a_search_for_the_gap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mesh = _mesh(*_neck(7.0))
    generated = generate_voxel_grid(mesh, max_cells=MAX_CELLS)
    before = _searching_for_every_gap(mesh, monkeypatch)
    spacings = [p.spacing_m for p in generated.estimate_passes]
    assert spacings == [p.spacing_m for p in before.estimate_passes][: len(spacings)]
    assert len(spacings) < len(before.estimate_passes)
    # The search for the slits did not find them either.
    assert before.fill_check is not None
    assert not before.fill_check.gaps_resolved


def test_the_warning_does_not_blame_the_estimate_and_the_state_is_not_settled() -> None:
    generated = generate_voxel_grid(_mesh(*_neck(7.0)), max_cells=MAX_CELLS)
    assert [w.quantity for w in generated.warnings] == [UNRESOLVED_GAP_QUANTITY]
    assert "opens only gaps wide enough for a voxel" in generated.warnings[0].message
    assert generated.estimate_stable is False


@pytest.mark.parametrize("rotation_deg", [None, OBLIQUE_DEG])
@pytest.mark.parametrize(
    "parts",
    [
        *(_slot(k) for k in (0.3, 0.9, 0.99, 1.01, 1.5, 3.0)),
        *(_wedge(k) for k in (0.8, 1.5, 5.0, 20.0)),
        *((_u_shape(k),) for k in (0.5, 0.9, 2.0)),
        (*_slot(0.3), _box((0.0, 0.0, 83.0), (100.0, 60.0, 120.0))),
        (*_slot(0.3), _box((30.0, 29.0, 75.0), (70.0, 31.0, 120.0))),
    ],
)
def test_no_gap_or_wall_is_lost_that_a_search_for_every_gap_finds(
    parts: tuple[trimesh.Trimesh, ...],
    rotation_deg: tuple[float, float, float] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mesh = _mesh(*parts, rotation_deg=rotation_deg)
    before, now = (
        _searching_for_every_gap(mesh, monkeypatch),
        generate_voxel_grid(mesh, max_cells=MAX_CELLS),
    )
    assert before.fill_check is not None
    assert now.fill_check is not None
    assert now.fill_check.surface_resolved or not before.fill_check.surface_resolved
    if before.fill_check.gaps_resolved:
        assert now.grid.spacing_m == before.grid.spacing_m
        np.testing.assert_array_equal(now.grid.mask, before.grid.mask)
        assert now.thinnest_wall_m == before.thinnest_wall_m
    else:
        assert UNRESOLVED_GAP_QUANTITY in {w.quantity for w in now.warnings}


def test_a_wide_gap_beside_slits_is_still_searched_for() -> None:
    # Voxels of 6.25 mm close the slot of 2 mm and resolve the rest. The slits stay closed on
    # any grid.
    blocks = (_box((-50, 51, -25), (50, 80, 25)), _box((-50, 82, -25), (50, 111, 25)))
    generated = generate_voxel_grid(_mesh(*_neck(7.0), *blocks), max_cells=MAX_CELLS)
    grid = generated.grid
    assert UNRESOLVED_GAP_QUANTITY in {w.quantity for w in generated.warnings}
    column = [int((0.0 - grid.origin_m[a]) / grid.spacing_m[a]) for a in (0, 2)]
    layers = grid.mask[column[0], :, column[1]]
    centers_m = grid.origin_m[1] + (np.arange(grid.shape[1]) + 0.5) * grid.spacing_m[1]
    in_slot = (centers_m > 0.080) & (centers_m < 0.082)
    assert in_slot.any()
    assert not layers[in_slot].any()
    assert grid.mask.size < 200_000


def test_a_lost_wall_beside_slits_is_still_searched_for() -> None:
    fin = _box((40.0, -1.5, 20.0), (90.0, 1.5, 75.0))
    generated = generate_voxel_grid(_mesh(*_neck(7.0), fin), max_cells=MAX_CELLS)
    assert generated.fill_check is not None
    assert generated.fill_check.surface_resolved
    with_slits_only = generate_voxel_grid(_mesh(*_neck(7.0)), max_cells=MAX_CELLS)
    assert generated.grid.max_spacing_m < 3e-3 < with_slits_only.grid.max_spacing_m


@pytest.mark.parametrize("turned", [0, 6])
@pytest.mark.parametrize("rotation_deg", [None, OBLIQUE_DEG])
def test_the_width_of_a_gap_is_measured_on_the_triangles(
    rotation_deg: tuple[float, float, float] | None, turned: int
) -> None:
    source = _FillSource.of(_mesh(*_wedge(2.0), rotation_deg=rotation_deg, turned=turned))
    flat = _mesh(*_wedge(2.0))
    # Points on the top of the lower block, where the gap opens in proportion to x.
    face = int(np.flatnonzero(np.all(np.abs(flat.triangles_m[:12, :, 2] - 0.04) < 1e-9, axis=1))[0])
    weights = np.random.default_rng(2673).dirichlet((1.0, 1.0, 1.0), 200)
    x_m, y_m = (weights @ flat.triangles_m[face])[:, :2].T
    points = weights @ source.triangles_m[face]
    narrow = _gaps_narrower_than(
        source.triangles_m, points, np.full(200, face), source.sides, FINEST_M
    )
    # Next to the rim of the gap a side face can be nearer; the gap then counts as wide.
    away = np.minimum(x_m, np.minimum(y_m, 0.06 - y_m)) > FINEST_M / 2.0
    away &= np.abs(x_m - 0.05) > 1e-3  # where the ball sees the slope
    assert not (narrow & (x_m > 0.051)).any()
    assert 20 < narrow.sum() < 180
    np.testing.assert_array_equal(narrow[away], x_m[away] < 0.05)


@pytest.mark.parametrize("turned", [0, 9])
@pytest.mark.parametrize("spacing_m", [6.25e-3, 3.3e-3, 1.7e-3])
def test_a_grid_that_is_not_filled_is_judged_as_the_filled_one(
    spacing_m: float, turned: int
) -> None:
    mesh = _mesh(*_neck(7.0), rotation_deg=OBLIQUE_DEG, turned=turned)
    source = _FillSource.of(mesh)
    corners = source.triangles_m.reshape(-1, 3)
    layout = layout_voxel_grid(
        [corners.min(axis=0), corners.max(axis=0)], spacing_m, DEFAULT_ALIGNMENT
    )
    samples = _Samples.of(source.triangles_m, layout.spacing_m)
    boundary = _Boundary(samples.points, samples.index, source.on_boundary)
    flags = _neighborhood_flags(source.fill(layout).grid, samples.points, boundary)
    asked = np.flatnonzero(boundary.of(np.arange(len(samples.points))))
    closed = int(np.count_nonzero(flags.without_outside))
    assert closed > UNRESOLVED_SURFACE_TOLERANCE * len(samples.points)
    for allowed in (closed - 1, closed):
        assert _opens_gaps(
            source.triangles_m, samples.points[asked], source.sides, layout, allowed
        ) is (allowed == closed)


def test_models_without_a_closed_gap_are_not_measured(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> bool:
        raise AssertionError("the gaps are open")

    monkeypatch.setattr(generate_module, "finer_grid_opens_gaps", fail)
    generated = generate_voxel_grid(_mesh(*_neck(0.0)), max_cells=MAX_CELLS)
    assert generated.warnings == ()
