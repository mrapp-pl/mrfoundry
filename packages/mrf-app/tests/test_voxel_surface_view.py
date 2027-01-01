"""View data of the voxel surface and of the located grid quality (no widget)."""

from __future__ import annotations

import dataclasses
import os
import sys
from collections.abc import Iterator

import numpy as np
import pytest
import pyvista as pv
from PySide6.QtCore import QCoreApplication, QTranslator

from mrfoundry.app.demo_model import DEMO_COLOR
from mrfoundry.app.field_analysis import polydata_from_surface_mesh
from mrfoundry.app.languages import ensure_translation_binary
from mrfoundry.app.voxel_surface_view import (
    GRID_QUALITY_COLORS_RGB,
    MODEL_COLOR_RGB,
    GridQualityCategory,
    grid_quality_colors,
    grid_quality_text,
    voxel_surface_view,
)
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import LocatedFillCheck, generate_voxel_grid, locate_grid_quality
from mrfoundry.mesh.boundary_surface import VoxelBoundarySurface, voxel_boundary_surface

NO_INSIDE = GridQualityCategory.NO_INSIDE_VOXEL
NO_OUTSIDE = GridQualityCategory.NO_OUTSIDE_VOXEL
THIN = GridQualityCategory.THIN_SECTION

SPACING_M = 0.01
"""Voxel spacing of the grids."""


def _mesh(boxes: list[t0.Box]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _too_coarse_everywhere() -> SurfaceMesh:
    """A fictitious casting that shows all three categories at :data:`SPACING_M`.

    Two arms 4 mm apart, joined by a 40 mm back wall: the slot lies between two layers of
    voxel centers and closes on the grid. On top a 2 mm fin, lost between two layers too,
    and a 20 mm rib, kept but with fewer than the required voxels across.
    """
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (0.2, 0.1, 0.046)),
            ((0.0, 0.0, 0.05), (0.2, 0.1, 0.09)),
            ((0.0, 0.0, 0.0), (0.04, 0.1, 0.09)),
            ((0.061, 0.0, 0.09), (0.063, 0.1, 0.17)),
            ((0.12, 0.0, 0.09), (0.14, 0.1, 0.17)),
        ]
    )


@pytest.fixture(scope="module")
def casting() -> SurfaceMesh:
    return _too_coarse_everywhere()


@pytest.fixture(scope="module")
def located(casting: SurfaceMesh) -> LocatedFillCheck:
    return locate_grid_quality(casting, generate_voxel_grid(casting, SPACING_M))


def _boundary(solid: t0.T0Solid) -> VoxelBoundarySurface:
    grid = generate_voxel_grid(solid.mesh, SPACING_M).grid
    return voxel_boundary_surface(grid.mask, grid.origin_m, grid.spacing_m)


def _has_color(colors: np.ndarray, color: tuple[int, int, int]) -> np.ndarray:
    matches: np.ndarray = (colors == np.array(color)).all(axis=1)
    return matches


# --- Voxel boundary surface -------------------------------------------------------------


@pytest.mark.parametrize(
    "solid", [t0.cube(0.1), t0.l_junction(0.04, 0.12, 0.1)], ids=["cube", "l-junction"]
)
def test_the_surface_keeps_the_faces_and_the_meters(solid: t0.T0Solid) -> None:
    boundary = _boundary(solid)
    view = voxel_surface_view(boundary)
    assert view.face_count == boundary.face_count > 0
    assert view.edges is None
    assert view.surface.n_cells == boundary.triangle_count == 2 * view.face_count
    assert np.array_equal(view.surface.regular_faces, boundary.triangles)
    assert np.array_equal(view.surface.points, boundary.vertices_m)
    assert view.surface.points.dtype == np.float64
    assert view.surface.n_open_edges == 0


def test_the_edges_are_the_voxel_edges_without_the_diagonals() -> None:
    boundary = _boundary(t0.cube(0.1))
    edges = voxel_surface_view(boundary, with_edges=True).edges
    assert edges is not None
    # A closed surface of quads in which two faces share each edge has two edges per face.
    assert edges.n_cells == edges.n_lines == 2 * boundary.face_count
    ends = np.asarray(edges.lines, dtype=np.int64).reshape(-1, 3)
    assert (ends[:, 0] == 2).all()
    steps = np.abs(edges.points[ends[:, 1]] - edges.points[ends[:, 2]])
    # Along one axis by one voxel; a diagonal would go along two.
    assert np.allclose(np.sort(steps, axis=1), [0.0, 0.0, SPACING_M])
    assert len(np.unique(np.sort(ends[:, 1:], axis=1), axis=0)) == len(ends)


def test_one_voxel_has_its_six_faces_and_twelve_edges() -> None:
    boundary = voxel_boundary_surface(np.ones((1, 1, 1), dtype=bool), 0.0, SPACING_M)
    view = voxel_surface_view(boundary, with_edges=True)
    assert view.face_count == 6
    assert view.edges is not None
    assert view.edges.n_lines == 12


@pytest.mark.parametrize(
    ("neighbor", "edge_count"),
    [((1, 1, 0), 23), ((1, 1, 1), 24)],
    ids=["along-an-edge", "at-a-corner"],
)
def test_voxels_that_only_touch_share_what_they_touch_along(
    neighbor: tuple[int, int, int], edge_count: int
) -> None:
    mask = np.zeros((2, 2, 2), dtype=bool)
    mask[0, 0, 0] = mask[neighbor] = True
    view = voxel_surface_view(voxel_boundary_surface(mask, 0.0, SPACING_M), with_edges=True)
    assert view.face_count == 12
    assert view.edges is not None
    assert view.edges.n_lines == edge_count


def test_an_empty_surface_gives_empty_meshes() -> None:
    boundary = voxel_boundary_surface(np.zeros((2, 2, 2), dtype=bool), 0.0, SPACING_M)
    view = voxel_surface_view(boundary, with_edges=True)
    assert view.face_count == 0
    assert view.surface.n_cells == 0
    assert view.edges is not None
    assert view.edges.n_cells == 0


def test_the_meshes_do_not_share_the_read_only_arrays() -> None:
    boundary = _boundary(t0.cube(0.1))
    before = boundary.vertices_m.copy()
    view = voxel_surface_view(boundary, with_edges=True)
    assert view.edges is not None
    for mesh in (view.surface, view.edges):
        np.asarray(mesh.points)[...] = 0.0
        assert not mesh.points.any()
        assert np.array_equal(boundary.vertices_m, before)


# --- Located grid quality ---------------------------------------------------------------


def test_every_category_colors_the_triangles_it_flags(
    casting: SurfaceMesh, located: LocatedFillCheck
) -> None:
    thin = located.thin_section
    assert thin is not None
    lost, gap = located.unresolved_surface, located.unresolved_gap
    colors = grid_quality_colors(casting, located)
    assert colors.shape == (len(casting.faces), 3)
    assert colors.dtype == np.uint8
    expected = {
        GRID_QUALITY_COLORS_RGB[NO_INSIDE]: lost,
        GRID_QUALITY_COLORS_RGB[NO_OUTSIDE]: gap & ~lost,
        GRID_QUALITY_COLORS_RGB[THIN]: thin & ~gap & ~lost,
        MODEL_COLOR_RGB: ~(thin | gap | lost),
    }
    for color, triangles in expected.items():
        assert triangles.any(), color
        assert np.array_equal(_has_color(colors, color), triangles), color


@pytest.mark.parametrize("category", GridQualityCategory)
def test_a_category_alone_colors_exactly_its_flags(
    casting: SurfaceMesh, located: LocatedFillCheck, category: GridQualityCategory
) -> None:
    flags = {
        NO_INSIDE: located.unresolved_surface,
        NO_OUTSIDE: located.unresolved_gap,
        THIN: located.thin_section,
    }[category]
    assert flags is not None
    colors = grid_quality_colors(casting, located, shown={category})
    assert np.array_equal(_has_color(colors, GRID_QUALITY_COLORS_RGB[category]), flags)
    assert np.array_equal(_has_color(colors, MODEL_COLOR_RGB), ~flags)


@pytest.mark.parametrize("category", GridQualityCategory)
def test_switching_a_category_off_removes_its_color_only(
    casting: SurfaceMesh, located: LocatedFillCheck, category: GridQualityCategory
) -> None:
    others = set(GridQualityCategory) - {category}
    colors = grid_quality_colors(casting, located, shown=others)
    assert not _has_color(colors, GRID_QUALITY_COLORS_RGB[category]).any()
    for other in others:
        assert _has_color(colors, GRID_QUALITY_COLORS_RGB[other]).any()


def test_with_every_category_off_the_model_is_neutral(
    casting: SurfaceMesh, located: LocatedFillCheck
) -> None:
    colors = grid_quality_colors(casting, located, shown=())
    assert _has_color(colors, MODEL_COLOR_RGB).all()


def test_a_triangle_in_several_categories_gets_the_first_one_switched_on() -> None:
    mesh = t0.cube(0.1).mesh
    ones = np.ones(len(mesh.faces), dtype=np.int64)
    located = LocatedFillCheck(
        samples=ones,
        unresolved_surface_samples=ones,
        unresolved_gap_samples=ones,
        thin_section_m=SPACING_M,
        thin_section_samples=ones,
        thin_section_hits=ones,
    )
    for shown, first in (
        ({NO_INSIDE, NO_OUTSIDE, THIN}, NO_INSIDE),
        ({NO_OUTSIDE, THIN}, NO_OUTSIDE),
        ({THIN}, THIN),
    ):
        colors = grid_quality_colors(mesh, located, shown=shown)
        assert _has_color(colors, GRID_QUALITY_COLORS_RGB[first]).all()


def test_a_measure_that_was_not_taken_leaves_the_neutral_color(
    casting: SurfaceMesh, located: LocatedFillCheck
) -> None:
    without = dataclasses.replace(
        located, thin_section_m=None, thin_section_samples=None, thin_section_hits=None
    )
    assert without.thin_section is None
    colors = grid_quality_colors(casting, without, shown={THIN})
    assert _has_color(colors, MODEL_COLOR_RGB).all()


def test_the_quality_of_another_mesh_is_refused(located: LocatedFillCheck) -> None:
    with pytest.raises(ValueError, match="not measured on this mesh"):
        grid_quality_colors(t0.cube(0.1).mesh, located)


def test_the_colors_differ_and_the_neutral_one_is_that_of_the_model() -> None:
    assert set(GRID_QUALITY_COLORS_RGB) == set(GridQualityCategory)
    colors = {*GRID_QUALITY_COLORS_RGB.values(), MODEL_COLOR_RGB}
    assert len(colors) == len(GridQualityCategory) + 1
    assert pv.Color(DEMO_COLOR).int_rgb == MODEL_COLOR_RGB


@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="Windows CI runners have no OpenGL 3.2 driver for an off-screen render",
)
def test_the_colors_are_cell_colors_of_the_drawn_model(
    casting: SurfaceMesh, located: LocatedFillCheck
) -> None:
    colors = grid_quality_colors(casting, located)
    plotter = pv.Plotter(off_screen=True, window_size=[200, 200])
    try:
        model = polydata_from_surface_mesh(casting)
        model.cell_data["colors"] = colors
        plotter.add_mesh(model, scalars="colors", rgb=True, lighting=False)
        plotter.camera_position = "xz"
        image = np.asarray(plotter.screenshot(None, return_img=True))
    finally:
        plotter.close()
    pixels = image.reshape(-1, image.shape[-1])[:, :3]
    # Seen along y: the ends of the fin and of the rib, on the neutral arms.
    for color in (GRID_QUALITY_COLORS_RGB[THIN], MODEL_COLOR_RGB):
        assert _has_color(pixels, color).any(), color


# --- Legend texts -----------------------------------------------------------------------


@pytest.fixture
def polish(qapp: QCoreApplication) -> Iterator[None]:
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary("pl")))
    assert qapp.installTranslator(translator)
    try:
        yield
    finally:
        qapp.removeTranslator(translator)


def test_the_legend_texts_are_english_by_default() -> None:
    assert [grid_quality_text(category) for category in GridQualityCategory] == [
        "Surface with no voxel inside the solid nearby",
        "Surface with no voxel outside the solid nearby",
        "Section with fewer voxels across than required",
    ]


@pytest.mark.gui
@pytest.mark.usefixtures("polish")
def test_the_polish_legend_texts_load() -> None:
    assert [grid_quality_text(category) for category in GridQualityCategory] == [
        "Powierzchnia bez woksela wewnątrz bryły w pobliżu",
        "Powierzchnia bez woksela na zewnątrz bryły w pobliżu",
        "Przekrój, w poprzek którego jest mniej wokseli niż wymagane",
    ]
