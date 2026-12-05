"""Display helpers of the distance-field preview (no display needed)."""

import numpy as np
import pytest
import pyvista as pv

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.field_analysis import (
    DISTANCE_MM_ARRAY,
    ShownAnalysis,
    distance_slice,
    polydata_from_surface_mesh,
    slice_position_m,
    surface_mesh_from_polydata,
)
from mrfoundry.app.field_panel import format_spacing_mm, format_spacing_range_mm
from mrfoundry.mesh import VoxelGrid
from mrfoundry.workflow import analyze_casting_model

_SPACING_M = (0.002, 0.003, 0.004)


def _plate_field_grid() -> VoxelGrid:
    mask = np.zeros((6, 5, 4), dtype=bool)
    mask[1:5, 1:4, 1:3] = True
    return VoxelGrid(mask=mask, origin_m=(0.1, -0.2, 0.3), spacing_m=_SPACING_M)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_slice_is_one_voxel_layer_in_millimeters(axis: int) -> None:
    field = distance_field_m(_plate_field_grid())
    index = 2
    image = distance_slice(field, axis, index)

    expected_shape = list(field.grid.shape)
    expected_shape[axis] = 1
    assert image.n_cells == int(np.prod(expected_shape))
    values_mm = np.asarray(image.cell_data[DISTANCE_MM_ARRAY])
    layer_m = np.take(field.values_m, index, axis=axis)
    inside = np.take(field.grid.mask, index, axis=axis)
    # Cell order of VTK images: x fastest (Fortran order).
    expected_mm = np.where(inside, layer_m * 1000.0, np.nan).ravel(order="F")
    np.testing.assert_allclose(values_mm, expected_mm, equal_nan=True)
    assert np.isnan(values_mm).sum() == int((~inside).sum())

    bounds = image.bounds
    position = slice_position_m(field, axis, index)
    assert bounds[2 * axis] == pytest.approx(position)
    assert bounds[2 * axis + 1] == pytest.approx(position)
    for other in {0, 1, 2} - {axis}:
        assert bounds[2 * other] == pytest.approx(field.grid.origin_m[other])
        extent = field.grid.shape[other] * field.grid.spacing_m[other]
        assert bounds[2 * other + 1] == pytest.approx(field.grid.origin_m[other] + extent)


def test_slice_outside_the_grid_is_rejected() -> None:
    field = distance_field_m(_plate_field_grid())
    with pytest.raises(IndexError):
        distance_slice(field, 0, field.grid.shape[0])
    with pytest.raises(IndexError):
        distance_slice(field, 3, 0)


def test_displayed_solid_becomes_a_watertight_surface_mesh() -> None:
    box = pv.Box(bounds=(0.0, 0.04, 0.0, 0.03, 0.0, 0.02))
    cylinder = pv.Cylinder(center=(0.0, 0.0, 0.0), radius=0.01, height=0.02, resolution=24)
    for solid in (box, cylinder, box.cast_to_unstructured_grid()):
        surface = surface_mesh_from_polydata(solid)
        assert surface.is_watertight
        assert np.allclose(surface.bounds_m, np.reshape(solid.bounds, (3, 2)).T)


def test_surface_mesh_round_trips_through_polydata() -> None:
    box = pv.Box(bounds=(0.0, 0.04, 0.0, 0.03, 0.0, 0.02))
    surface = surface_mesh_from_polydata(box)
    shown = polydata_from_surface_mesh(surface)
    assert shown.n_cells == len(surface.faces)
    np.testing.assert_array_equal(shown.points, surface.vertices_m)
    again = surface_mesh_from_polydata(shown)
    assert again.volume_m3 == pytest.approx(surface.volume_m3)


def test_shown_analysis_takes_the_numbers_of_the_workflow_result() -> None:
    box = pv.Box(bounds=(0.0, 0.04, 0.0, 0.03, 0.0, 0.02))
    result = analyze_casting_model(surface_mesh_from_polydata(box))

    shown = ShownAnalysis.from_model_analysis(result)

    analysis = result.analysis
    assert shown.field is analysis.field
    assert shown.spacing_m == analysis.grid.spacing_m
    assert shown.shape == analysis.grid.shape
    assert shown.inside_count == analysis.grid.inside_count
    assert shown.max_distance_m == analysis.max_distance_m
    assert shown.thinnest_wall_m == analysis.thinnest_wall_m
    assert shown.thinnest_wall_source == analysis.thinnest_wall_source
    assert shown.voxels_across_thinnest_wall == analysis.voxels_across_thinnest_wall
    assert shown.warnings == result.warnings
    assert shown.elapsed_s == result.total_time_s
    assert shown.record is None
    assert shown.created_at is None


# The anisotropic spacing seen in the wave-4 QA: 6.667 x 6.667 x 6.875 mm.
_ANISOTROPIC_SPACING_M = (0.0066667, 0.0066667, 0.006875)


def test_anisotropic_spacing_is_shown_per_axis() -> None:
    assert format_spacing_mm(_ANISOTROPIC_SPACING_M) == "6.667 \u00d7 6.667 \u00d7 6.875"
    assert format_spacing_range_mm(_ANISOTROPIC_SPACING_M) == "6.667\u20136.875"


def test_isotropic_spacing_is_one_number() -> None:
    spacing_m = (0.0025, 0.0025, 0.0025)
    assert format_spacing_mm(spacing_m) == "2.5"
    assert format_spacing_range_mm(spacing_m) == "2.5"
