"""Tests of the grid layout: integer cell counts, padding and alignment."""

import warnings

import numpy as np
import pytest
from numpy.typing import ArrayLike

from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    Alignment,
    PlanePlacement,
    ReferencePlane,
    generate_voxel_grid,
    layout_voxel_grid,
)
from mrfoundry.mesh.alignment import (
    ALIGN_TOL,
    GridLayout,
    coordinate_band_voxels,
    max_abs_coordinate_m,
)

BOUNDS = np.array([[-0.05, -0.0213, 0.0], [0.0731, 0.04, 0.02]])


def _voxels_from_origin(layout: GridLayout, axis: int, coordinate_m: float) -> float:
    return (coordinate_m - layout.origin_m[axis]) / layout.spacing_m[axis]


def _is_whole(value: float) -> bool:
    return abs(value - round(value)) <= ALIGN_TOL * max(1.0, abs(value))


def _covers_with_padding(layout: GridLayout, bounds: np.ndarray) -> None:
    origin = np.array(layout.origin_m)
    spacing = np.array(layout.spacing_m)
    end = origin + np.array(layout.shape) * spacing
    pad = layout.padding_voxels * spacing
    assert np.all(origin + pad <= bounds[0] + 1e-12)
    assert np.all(end - pad >= bounds[1] - 1e-12)


def test_none_alignment_starts_at_the_bounding_box() -> None:
    layout = layout_voxel_grid(BOUNDS, 0.01, Alignment.none())
    assert layout.spacing_m == (0.01, 0.01, 0.01)
    assert layout.shape == (13 + 2, 7 + 2, 2 + 2)
    np.testing.assert_allclose(np.array(layout.origin_m) + 0.01, BOUNDS[0])
    _covers_with_padding(layout, BOUNDS)


def test_bounding_box_alignment_puts_both_faces_on_voxel_faces() -> None:
    layout = layout_voxel_grid(BOUNDS, 0.01, Alignment.with_bounding_box(), padding_voxels=2)
    _covers_with_padding(layout, BOUNDS)
    for axis in range(3):
        assert layout.spacing_m[axis] <= 0.01
        low = _voxels_from_origin(layout, axis, float(BOUNDS[0, axis]))
        high = _voxels_from_origin(layout, axis, float(BOUNDS[1, axis]))
        assert _is_whole(low)
        assert _is_whole(high)
        assert round(low) == 2
        assert round(high) == layout.shape[axis] - 2


@pytest.mark.parametrize("placement", list(PlanePlacement))
@pytest.mark.parametrize("bounding_box", [False, True], ids=["planes", "planes+bbox"])
def test_reference_plane_lies_exactly_on_the_grid(
    placement: PlanePlacement, bounding_box: bool
) -> None:
    """ADR 0007: the grid can be aligned to named reference planes."""
    parting = ReferencePlane("parting_plane", "z", 0.01, placement)
    symmetry = ReferencePlane("symmetry_x", "x", 0.0, placement)
    alignment = Alignment(bounding_box=bounding_box, planes=(parting, symmetry))
    # The planes lie at 5/12 of the x extent and 1/2 of the z extent, so whole numbers of
    # cells exist that also put the bounding-box faces on voxel faces.
    bounds = np.array([[-0.05, -0.0213, 0.0], [0.07, 0.04, 0.02]])
    layout = layout_voxel_grid(bounds, 0.0037, alignment)
    _covers_with_padding(layout, bounds)
    offset = 0.5 if placement is PlanePlacement.VOXEL_CENTERS else 0.0
    for plane in (parting, symmetry):
        position = _voxels_from_origin(layout, plane.axis_index, plane.coordinate_m)
        assert _is_whole(position - offset)
    if not bounding_box:
        assert layout.spacing_m == (0.0037, 0.0037, 0.0037)


def test_reference_plane_on_voxel_faces_in_a_generated_grid() -> None:
    """The plane is a layer of voxel faces: no voxel straddles it."""
    solid = t0.plate(0.02, 0.2, 0.15)
    plane = ReferencePlane("parting_plane", "z", 0.0031)
    grid = generate_voxel_grid(solid.mesh, 0.0023, alignment=Alignment.reference_planes(plane)).grid
    position = (plane.coordinate_m - grid.origin_m[2]) / grid.spacing_m[2]
    assert _is_whole(position)
    k = round(position)
    centers = grid.centers_m(2)
    assert centers[k - 1] < plane.coordinate_m < centers[k]
    assert centers[k] - plane.coordinate_m == pytest.approx(0.5 * grid.spacing_m[2], rel=1e-9)


def test_a_placement_given_as_text_is_the_placement() -> None:
    # As read back from a provenance record. 20 mm voxels with a center at 0 have faces at
    # -10, -30 and -50 mm, and the box starts at -50 mm. With a face at 0 it would be -60 mm.
    plane = ReferencePlane("symmetry_x", "x", 0.0, "voxel_centers")  # type: ignore[arg-type]
    assert plane.placement is PlanePlacement.VOXEL_CENTERS
    layout = layout_voxel_grid(BOUNDS, 0.02, Alignment.reference_planes(plane))
    assert layout.origin_m[0] == pytest.approx(-0.05 - 0.02)


@pytest.mark.parametrize("plane_m", [-0.03, 0.0, 0.01, 0.05])
def test_a_box_that_starts_on_a_grid_face_gets_no_extra_layer(plane_m: float) -> None:
    # 10 mm voxels with faces at whole centimeters: 4 cells from 0 to 40 mm and the padding,
    # also where rounding puts the start of the box just below the face.
    alignment = Alignment.reference_planes(ReferencePlane("p", "x", plane_m))
    for noise_m in (-1e-10, 0.0, 1e-10):
        bounds = np.array([[noise_m, 0.0, 0.0], [0.04, 0.04, 0.04]])
        layout = layout_voxel_grid(bounds, 0.01, alignment)
        assert layout.shape == (6, 6, 6)
        assert layout.origin_m[0] == pytest.approx(-0.01)


def test_plane_outside_the_bounding_box_still_sets_the_phase() -> None:
    plane = ReferencePlane("datum", "y", 1.2345)
    layout = layout_voxel_grid(BOUNDS, 0.01, Alignment.reference_planes(plane))
    assert _is_whole(_voxels_from_origin(layout, 1, plane.coordinate_m))
    _covers_with_padding(layout, BOUNDS)


FLOAT32_CASES = {
    "none": Alignment.none(),
    "bbox": Alignment.with_bounding_box(),
    "planes": Alignment.reference_planes(
        ReferencePlane("parting_plane", "z", 0.01), ReferencePlane("symmetry_x", "x", 0.0)
    ),
    "planes+bbox": Alignment.with_bounding_box(
        ReferencePlane("parting_plane", "z", 0.01, PlanePlacement.VOXEL_CENTERS)
    ),
}


@pytest.mark.parametrize("alignment", FLOAT32_CASES.values(), ids=FLOAT32_CASES.keys())
def test_float32_bounds_give_the_float64_layout(alignment: Alignment) -> None:
    """Issue #48: rounding the bounding box to float32 (an STL file) adds no cell."""
    # Whole numbers of 2 mm voxels on every axis; none of these values is exact in float32.
    bounds = np.array([[-0.05, -0.03, -0.01], [0.07, 0.05, 0.03]])
    rounded = bounds.astype(np.float32).astype(np.float64)
    assert not np.array_equal(rounded, bounds)
    exact = layout_voxel_grid(bounds, 0.002, alignment)
    layout = layout_voxel_grid(rounded, 0.002, alignment)
    assert layout.shape == exact.shape
    band_m = coordinate_band_voxels(max_abs_coordinate_m(bounds), 0.002) * 0.002
    assert np.all(np.abs(np.subtract(layout.origin_m, exact.origin_m)) <= band_m)
    assert np.all(np.abs(np.subtract(layout.spacing_m, exact.spacing_m)) <= band_m)


def test_the_coordinate_band_does_not_depend_on_the_side_of_zero() -> None:
    # 32 float32 ulps (2**-23) of 0.5 m, in voxels of 1, 2 and 4 mm.
    expected = 32.0 * 2.0**-23 * 0.5 / np.array([0.001, 0.002, 0.004])
    for coordinate_m in (0.5, -0.5):
        band = coordinate_band_voxels(coordinate_m, (0.001, 0.002, 0.004))
        np.testing.assert_allclose(band, expected, rtol=1e-12)


def test_an_overshoot_beyond_the_band_still_adds_a_cell() -> None:
    bounds = np.array([[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]])
    band_m = float(coordinate_band_voxels(0.1, 0.01)[0]) * 0.01
    upper = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]])
    inside = layout_voxel_grid(bounds + 0.5 * band_m * upper, 0.01, Alignment.none())
    beyond = layout_voxel_grid(bounds + 2.0 * band_m * upper, 0.01, Alignment.none())
    assert inside.shape == (12, 12, 12)
    assert beyond.shape == (13, 13, 13)


def test_incompatible_bounding_box_and_plane_raise() -> None:
    # An extent of 1 m with the plane at an irrational fraction of it: no whole number of
    # cells puts both bounding-box faces and the plane on voxel faces.
    bounds = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]])
    plane = ReferencePlane("odd", "x", 2.0**-0.5)
    with pytest.raises(ValueError, match="cannot lie on voxel faces"):
        layout_voxel_grid(bounds, 0.1, Alignment.with_bounding_box(plane))


def test_invalid_alignment_and_layout_input() -> None:
    plane_a = ReferencePlane("a", "x", 0.0)
    with pytest.raises(ValueError, match="one reference plane per axis"):
        Alignment.reference_planes(plane_a, ReferencePlane("b", "x", 1.0))
    with pytest.raises(ValueError, match="unique"):
        Alignment.reference_planes(plane_a, ReferencePlane("a", "y", 1.0))
    with pytest.raises(ValueError, match="axis"):
        ReferencePlane("c", "w", 0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="finite"):
        ReferencePlane("c", "x", float("nan"))
    with pytest.raises(ValueError, match="name"):
        ReferencePlane("", "x", 0.0)
    for bad in (0.0, -0.01, float("nan"), (0.01, 0.0, 0.01), (0.01, 0.01, float("inf"))):
        with pytest.raises(ValueError, match="spacing"):
            layout_voxel_grid(BOUNDS, bad, Alignment.none())
    with pytest.raises(ValueError, match="padding"):
        layout_voxel_grid(BOUNDS, 0.01, Alignment.none(), padding_voxels=0)
    with pytest.raises(ValueError, match="positive extent"):
        layout_voxel_grid(BOUNDS[::-1], 0.01, Alignment.none())
    flat = BOUNDS.copy()
    flat[1, 2] = flat[0, 2]  # no extent on one axis only
    with pytest.raises(ValueError, match="positive extent"):
        layout_voxel_grid(flat, 0.01, Alignment.none())
    with pytest.raises(ValueError, match="2 x 3"):
        layout_voxel_grid(BOUNDS[0], 0.01, Alignment.none())
    for value in (float("nan"), float("inf")):
        unbounded = BOUNDS.copy()
        unbounded[1, 0] = value
        with pytest.raises(ValueError, match="finite 2 x 3"):
            layout_voxel_grid(unbounded, 0.01, Alignment.none())


def test_alignment_provenance() -> None:
    plane = ReferencePlane("parting_plane", "z", 0.01, PlanePlacement.VOXEL_CENTERS)
    assert Alignment.none().to_provenance() == {
        "kind": "none",
        "bounding_box": False,
        "planes": [],
    }
    assert Alignment.with_bounding_box(plane).to_provenance() == {
        "kind": "bounding_box+reference_planes",
        "bounding_box": True,
        "planes": [
            {
                "name": "parting_plane",
                "axis": "z",
                "coordinate_m": 0.01,
                "placement": "voxel_centers",
            }
        ],
    }


@pytest.mark.parametrize(
    ("bounds", "spacing_m", "alignment"),
    [
        # A spacing far below the box: the cell count overflows.
        (BOUNDS, 1e-310, Alignment.none()),
        (BOUNDS, 1e-310, Alignment.with_bounding_box()),
        (BOUNDS, 1e-310, Alignment.with_bounding_box(ReferencePlane("mid", "x", 0.0))),
        (BOUNDS, 1e-310, Alignment.reference_planes(ReferencePlane("mid", "x", 0.0))),
        # A plane, or a box, too far away to count in voxels of an ordinary spacing.
        (BOUNDS, 1e-3, Alignment.reference_planes(ReferencePlane("far", "x", 1e308))),
        ([[-1e308, 0.0, 0.0], [1e308, 0.1, 0.1]], 1e-3, Alignment.with_bounding_box()),
    ],
)
def test_uncountable_cells_are_a_clear_value_error(
    bounds: ArrayLike, spacing_m: float, alignment: Alignment
) -> None:
    # Issue #239 finding 6: such inputs gave "cannot convert float NaN to integer", an
    # OverflowError or a numpy overflow warning.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError, match="too many voxels"):
            layout_voxel_grid(bounds, spacing_m, alignment)
