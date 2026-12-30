"""Tests of the voxel fill (voxel-center sampling) on generated grid layouts."""

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.mesh import (
    Alignment,
    NegativeMaterialError,
    OpenSurfaceError,
    ReferencePlane,
    generate_voxel_grid,
    layout_voxel_grid,
    voxelization,
    voxelize,
)
from mrfoundry.mesh.alignment import AXES, MAX_COORDINATE_BAND_VOXELS, GridLayout
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.mesh.voxelization import fill_material, voxelize_triangles

PLACEMENTS_PER_AXIS = 3
"""Grid offsets per axis averaged in the convergence tests (3 x 3 x 3 placements)."""

NONE = Alignment.none()


def _grid(
    mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    alignment: Alignment = NONE,
) -> VoxelGrid:
    layout = layout_voxel_grid(mesh.bounds_m, spacing_m, alignment)
    return voxelize(mesh, layout)


def _anchored(mesh: SurfaceMesh, spacing_m: float, anchor_m: np.ndarray) -> VoxelGrid:
    """Grid with voxel faces through ``anchor_m`` on every axis."""
    planes = tuple(
        ReferencePlane(f"anchor_{axis}", axis, float(anchor_m[i])) for i, axis in enumerate(AXES)
    )
    return _grid(mesh, spacing_m, Alignment.reference_planes(*planes))


def test_aligned_cube_is_voxelized_exactly() -> None:
    solid = t0.cube(0.1)
    grid = _grid(solid.mesh, 0.01)
    assert grid.shape == (12, 12, 12)  # 10 voxels plus one padding layer per side
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)
    np.testing.assert_allclose(grid.origin_m, [-0.06, -0.06, -0.06])
    np.testing.assert_allclose(grid.spacing_m, [0.01, 0.01, 0.01])
    np.testing.assert_allclose(grid.centers_m(0)[[0, -1]], [-0.055, 0.055])


def test_padding_layers_are_empty() -> None:
    mesh = t0.sphere(0.05).mesh
    layout = layout_voxel_grid(mesh.bounds_m, 0.007, NONE, padding_voxels=2)
    mask = voxelize(mesh, layout).mask
    for axis in range(3):
        assert not np.take(mask, [0, 1, -2, -1], axis=axis).any()
    assert mask.any()


def test_anisotropic_voxels() -> None:
    solid = t0.plate(0.02, 0.2, 0.1)
    grid = _grid(solid.mesh, (0.01, 0.005, 0.002))
    assert grid.shape == (22, 22, 12)
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)


def test_cube_shifted_off_the_grid_keeps_its_voxel_count() -> None:
    anchor = np.array([0.0013, -0.0021, 0.0004])
    grid = _anchored(t0.cube(0.1).mesh, 0.01, anchor)
    steps = (np.array(grid.origin_m) - anchor) / np.array(grid.spacing_m)
    np.testing.assert_allclose(steps, np.round(steps), atol=1e-9)
    # A cube of 10 voxels shifted off the grid still gets 10 voxel centers per axis.
    assert grid.volume_m3 == pytest.approx(1e-3, rel=1e-9)


def test_voxelize_rejects_open_mesh() -> None:
    box = trimesh.creation.box(extents=(1.0, 1.0, 1.0))
    open_mesh = SurfaceMesh.from_arrays(box.vertices, box.faces[:-1])
    layout = layout_voxel_grid(open_mesh.bounds_m, 0.1, NONE)
    with pytest.raises(OpenSurfaceError, match="watertight"):
        voxelize(open_mesh, layout)
    with pytest.raises(OpenSurfaceError, match="watertight"):
        generate_voxel_grid(open_mesh, 0.1)
    assert issubclass(OpenSurfaceError, ValueError)


@pytest.mark.parametrize("spacing_m", [0.0125, 0.01, None])
def test_voids_that_take_away_more_metal_than_there_is_are_named(spacing_m: float | None) -> None:
    # Two voids in a thin shell overlap by 5 mm (issue #2966). It was an error about the number of
    # cells of "stacked_volume_m3".
    boxes = [
        trimesh.creation.box(bounds=bounds)
        for bounds in (
            [[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]],
            [[0.004, 0.004, 0.004], [0.06, 0.096, 0.096]],
            [[0.055, 0.00401, 0.00401], [0.0959, 0.0959, 0.0959]],
        )
    ]
    faces = [boxes[0].faces, boxes[1].faces[:, ::-1] + 8, boxes[2].faces[:, ::-1] + 16]
    mesh = SurfaceMesh.from_arrays(np.vstack([b.vertices for b in boxes]), np.vstack(faces))

    with pytest.raises(NegativeMaterialError, match=r"voids overlap.*in CAD, join voids"):
        generate_voxel_grid(mesh, spacing_m)


@pytest.mark.parametrize("spacing_m", [0.004, 0.0125, None])
def test_a_void_drawn_twice_that_leaves_no_volume_is_named(spacing_m: float | None) -> None:
    # The counts of the voxels add up to a positive number at these spacings, but the volume of the
    # mesh is negative.
    boxes = [
        trimesh.creation.box(bounds=[[low] * 3, [0.1 - low] * 3]) for low in (0.0, 0.01, 0.0105)
    ]
    faces = [boxes[0].faces, boxes[1].faces[:, ::-1] + 8, boxes[2].faces[:, ::-1] + 16]
    mesh = SurfaceMesh.from_arrays(np.vstack([b.vertices for b in boxes]), np.vstack(faces))

    with pytest.raises(NegativeMaterialError, match="voids overlap"):
        generate_voxel_grid(mesh, spacing_m)


@pytest.mark.parametrize("spacing_m", [0.005, None])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_a_body_turned_inside_out_that_is_larger_than_the_other_is_named(
    order: tuple[int, int], spacing_m: float | None
) -> None:
    # The second box faces inwards and has half of its points in the first one, so it counts as a
    # void, which is larger than the body (issue #2964). It was an error about "-16.0 cells".
    boxes = [
        trimesh.creation.box(bounds=bounds)
        for bounds in ([[0, 20, 30], [10, 50, 50]], [[0, 30, 30], [20, 50, 50]])
    ]
    boxes[1].invert()
    parts = [boxes[i] for i in order]
    mesh = SurfaceMesh.from_arrays(
        np.vstack([part.vertices for part in parts]) * 1e-3,
        np.vstack([parts[0].faces, parts[1].faces + 8]),
        merge_vertices=False,
    )

    with pytest.raises(NegativeMaterialError, match="a body is turned inside out"):
        generate_voxel_grid(mesh, spacing_m)


# Layouts of 8 x 8 x 8 cells whose cell volume underflows to 0 (1e-120 m) or overflows to
# inf (1e120 m), with a scale for the 1 mm to 9 mm box that the fill runs on: at these
# scales the fill overflows in its edge functions when nothing stops it first.
_EXTREME_SPACINGS = [(1e-120, 1.0), (1e120, 1e230)]
_EXTREME_IDS = ["1e-120 m", "1e120 m"]


def _box_mesh(scale: float = 1.0) -> SurfaceMesh:
    """The box from 1 mm to 9 mm on every axis, its coordinates multiplied by ``scale``."""
    box = trimesh.creation.box(bounds=np.array([[0.001] * 3, [0.009] * 3]))
    return SurfaceMesh.from_arrays(np.asarray(box.vertices) * scale, np.asarray(box.faces))


def _extreme_layout(spacing_m: float, scale: float) -> GridLayout:
    """An 8 x 8 x 8 layout of the given spacing around the center of the scaled box."""
    return GridLayout((0.005 * scale,) * 3, (spacing_m,) * 3, (8, 8, 8), NONE, 1)


def _spacing_error(layout: GridLayout) -> str:
    """The message of the ValueError that the voxel grid raises for the layout."""
    with pytest.raises(ValueError, match="finite positive cell volume") as raised:
        VoxelGrid.from_layout(layout, np.zeros(layout.shape, dtype=bool))
    return str(raised.value)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("spacing_m", [s for s, _ in _EXTREME_SPACINGS], ids=_EXTREME_IDS)
def test_voxelize_checks_the_spacing_before_any_computation(
    spacing_m: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A layout whose cell volume is not normal raises before the fill (issue #1596).

    Before, ``voxelize`` found the shells and ran the fill, which printed numpy overflow
    and cast warnings for 1e-120 m, and only then raised from the voxel grid it built. The
    error is the one of :class:`VoxelGrid`, with no numpy warning, and no shell search or
    fill runs.
    """

    def not_reached(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("voxelize computed before it checked the spacing")

    mesh = _box_mesh()
    layout = _extreme_layout(spacing_m, 1.0)
    expected = _spacing_error(layout)
    with pytest.raises(ValueError, match="finite positive cell volume") as raised:
        voxelize(mesh, layout)
    assert str(raised.value) == expected
    monkeypatch.setattr(voxelization, "find_shells", not_reached)
    monkeypatch.setattr(voxelization, "fill_material", not_reached)
    monkeypatch.setattr(voxelization, "_fill", not_reached)
    with pytest.raises(ValueError, match="finite positive cell volume") as raised:
        voxelize(mesh, layout)
    assert str(raised.value) == expected


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("spacing_m", "scale"), _EXTREME_SPACINGS, ids=_EXTREME_IDS)
def test_fill_checks_the_spacing_before_any_computation(spacing_m: float, scale: float) -> None:
    """The fill of triangles raises the same error with no numpy warning (issue #1596).

    The triangles are scaled with the spacing, so that without the check the fill
    overflows in its edge functions and casts NaN to int64 for both spacings.
    """
    triangles_m = _box_mesh().triangles_m * scale
    layout = _extreme_layout(spacing_m, scale)
    expected = _spacing_error(layout)
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match="finite positive cell volume") as raised:
            fill(triangles_m, layout)
        assert str(raised.value) == expected


def _huge_box(spacing_m: float) -> tuple[np.ndarray, GridLayout]:
    """The triangles of a box over all 512 cells of an 8 x 8 x 8 layout of the spacing.

    The unit box is scaled after trimesh has built it, so that trimesh never squares the
    huge coordinates.
    """
    box = trimesh.creation.box(bounds=np.array([[0.0] * 3, [1.0] * 3]))
    triangles_m = np.asarray(box.vertices)[np.asarray(box.faces)] * (8.0 * spacing_m)
    return triangles_m, GridLayout((0.0, 0.0, 0.0), (spacing_m,) * 3, (8, 8, 8), NONE, 0)


# The material count of every face of the box: 1, the weights of a single body.
_FACE_WEIGHTS = [None, np.ones(12, dtype=np.int8)]
_FACE_WEIGHT_IDS = ["parity", "material-count"]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("face_weights", _FACE_WEIGHTS, ids=_FACE_WEIGHT_IDS)
def test_stacked_volume_that_overflows_raises(face_weights: np.ndarray | None) -> None:
    """A stacked volume that overflows to inf raises, though the cell volume is finite (#1600).

    A spacing of 1e102 m gives a finite cell volume of 1e306 m^3; the box fills all 512
    cells, and 512 of them overflow. Without the check, ``stacked_volume_m3`` was inf, a
    silent wrong result that the generation pipeline compares with the mesh volume. The
    message is the one of :attr:`VoxelGrid.volume_m3` for the same cells, with the name of
    the checked quantity. The grid alone is still filled, as before: its volume raises
    only where it is read.
    """
    triangles_m, layout = _huge_box(1e102)
    with pytest.raises(ValueError, match=r"^stacked_volume_m3 must be finite") as raised:
        fill_material(triangles_m, layout, face_weights)
    grid = voxelize_triangles(triangles_m, layout, face_weights)
    assert grid.inside_count == 512
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite") as from_grid:
        _ = grid.volume_m3
    assert str(raised.value) == "stacked_" + str(from_grid.value)


@pytest.mark.parametrize("face_weights", _FACE_WEIGHTS, ids=_FACE_WEIGHT_IDS)
@pytest.mark.parametrize("spacing_m", [0.002, 0.5, 1e100])
def test_stacked_volume_of_a_valid_layout_is_unchanged(
    spacing_m: float, face_weights: np.ndarray | None
) -> None:
    """A valid layout gives the same stacked volume, bit for bit, as before the check."""
    triangles_m, layout = _huge_box(spacing_m)
    filled = fill_material(triangles_m, layout, face_weights)
    assert filled.grid.inside_count == 512
    assert filled.stacked_volume_m3 == 512 * float(np.prod(np.asarray(layout.spacing_m)))


# Origins that are not finite on one axis: a NaN casts to int64 with a numpy warning in the
# fill, and an infinity subtracts from itself to NaN, when nothing stops them first.
_NOT_FINITE_ORIGINS = [
    (float("nan"), 0.0, 0.0),
    (0.0, float("inf"), 0.0),
    (0.0, 0.0, float("-inf")),
]
_NOT_FINITE_ORIGIN_IDS = ["nan", "+inf", "-inf"]


def _origin_layout(origin_m: tuple[float, float, float]) -> GridLayout:
    """An 8 x 8 x 8 layout of 2 mm cells with the given origin."""
    return GridLayout(origin_m, (0.002,) * 3, (8, 8, 8), NONE, 1)


def _origin_error(layout: GridLayout) -> str:
    """The message of the ValueError that the voxel grid raises for the layout's origin."""
    with pytest.raises(ValueError, match="origin_m must be finite") as raised:
        VoxelGrid.from_layout(layout, np.zeros(layout.shape, dtype=bool))
    return str(raised.value)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("origin_m", _NOT_FINITE_ORIGINS, ids=_NOT_FINITE_ORIGIN_IDS)
def test_voxelize_checks_the_origin_before_any_computation(
    origin_m: tuple[float, float, float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A layout whose origin is not finite raises before the fill (issue #1601).

    Before, ``voxelize`` found the shells and ran the fill, which printed numpy "invalid
    value" warnings, and only then raised from the voxel grid it built. The error is the
    one of :class:`VoxelGrid`, with no numpy warning, and no shell search or fill runs.
    """

    def not_reached(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("voxelize computed before it checked the origin")

    mesh = _box_mesh()
    layout = _origin_layout(origin_m)
    expected = _origin_error(layout)
    with pytest.raises(ValueError, match="origin_m must be finite") as raised:
        voxelize(mesh, layout)
    assert str(raised.value) == expected
    monkeypatch.setattr(voxelization, "find_shells", not_reached)
    monkeypatch.setattr(voxelization, "fill_material", not_reached)
    monkeypatch.setattr(voxelization, "_fill", not_reached)
    with pytest.raises(ValueError, match="origin_m must be finite") as raised:
        voxelize(mesh, layout)
    assert str(raised.value) == expected


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("origin_m", _NOT_FINITE_ORIGINS, ids=_NOT_FINITE_ORIGIN_IDS)
def test_fill_checks_the_origin_before_any_computation(
    origin_m: tuple[float, float, float],
) -> None:
    """The fill of triangles raises the same error with no numpy warning (issue #1601)."""
    triangles_m = _box_mesh().triangles_m
    layout = _origin_layout(origin_m)
    expected = _origin_error(layout)
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match="origin_m must be finite") as raised:
            fill(triangles_m, layout)
        assert str(raised.value) == expected


# Finite origins so far from the box that its voxel coordinates, (coordinate - origin) /
# spacing with 2 mm cells, overflow to infinity: on every axis, and on one axis only.
_EXTREME_ORIGINS = [
    ((1e308, 1e308, 1e308), "x"),
    ((-1.7e308, -1.7e308, -1.7e308), "x"),
    ((0.0, 1e308, 0.0), "y"),
    ((0.0, 0.0, -1.7e308), "z"),
]
_EXTREME_ORIGIN_IDS = ["1e308", "-1.7e308", "1e308 in y", "-1.7e308 in z"]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("origin_m", "axis"), _EXTREME_ORIGINS, ids=_EXTREME_ORIGIN_IDS)
def test_an_origin_whose_voxel_coordinates_overflow_raises(
    origin_m: tuple[float, float, float], axis: str
) -> None:
    """A finite origin whose voxel coordinates overflow raises (issue #1605).

    Before, the fill divided by the spacing with numpy "overflow" and "invalid value"
    warnings and returned a grid built from non-finite voxel coordinates, without an
    error. Now all three entry points raise a ValueError that names the first axis on
    which the voxel coordinates are not finite, with no numpy warning.
    """
    mesh = _box_mesh()
    layout = _origin_layout(origin_m)
    match = f"voxel coordinates of the triangle vertices on the {axis} axis are not finite"
    with pytest.raises(ValueError, match=match):
        voxelize(mesh, layout)
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match=match):
            fill(mesh.triangles_m, layout)


@pytest.mark.filterwarnings("error")
def test_a_far_origin_with_finite_voxel_coordinates_still_fills() -> None:
    """The check of issue #1605 is no distance threshold: finite voxel coordinates fill.

    With 1e100 m cells, the box lies about 1.7e208 voxels from an origin at -1.7e308 m: a
    finite voxel coordinate. The layout does not reach the box, so the grid is empty, as
    it was before the check, with no numpy warning.
    """
    mesh = _box_mesh()
    layout = GridLayout((-1.7e308,) * 3, (1e100,) * 3, (8, 8, 8), NONE, 1)
    fill = fill_material(mesh.triangles_m, layout)
    assert fill.grid.inside_count == 0
    assert fill.stacked_volume_m3 == 0.0
    assert voxelize(mesh, layout).inside_count == 0
    assert voxelize_triangles(mesh.triangles_m, layout).inside_count == 0


# One horizontal triangle at z = 5 mm over all 16 columns of a 4 x 4 x 4 layout of 2 mm
# cells (column centers at 1, 3, 5 and 7 mm, all with x + y below 20 mm).
_FLAT_TRIANGLE_M = np.array([[[0.0, 0.0, 0.005], [0.02, 0.0, 0.005], [0.0, 0.02, 0.005]]])


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("origin_z_m", "expected"), [(-1e17, 0), (1e17, 64)])
def test_a_far_origin_in_z_bins_the_crossing_at_the_right_end(
    origin_z_m: float, expected: int
) -> None:
    """A crossing far outside the grid in z goes to the end of its column (issue #1605).

    With the origin 1e17 m below the triangle, the voxel coordinates are finite (about
    5e19 voxels), but the crossing height in voxels exceeded the int64 range in the cast
    before the clip: numpy warned and the crossing went to the bottom of every column,
    so all 64 voxels were inside instead of none. With the origin 1e17 m above it, the
    triangle lies below the grid and every voxel is inside.
    """
    layout = GridLayout((0.0, 0.0, origin_z_m), (0.002,) * 3, (4, 4, 4), NONE, 1)
    assert voxelize_triangles(_FLAT_TRIANGLE_M, layout).inside_count == expected
    assert fill_material(_FLAT_TRIANGLE_M, layout).grid.inside_count == expected


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("origin_z_m", [-1e17, 1e17, -1e300, 1e305, -1e305])
def test_a_far_origin_in_z_leaves_the_box_outside_without_warnings(origin_z_m: float) -> None:
    """The box far from the grid in z gives an empty grid with no numpy warning (#1605).

    Before, the crossing heights overflowed in the multiply (1e305 m) or in the cast to
    int64 (from about 1e17 m with 2 mm cells), with numpy warnings; the closed box still
    came out empty only because its crossings cancel in pairs.
    """
    mesh = _box_mesh()
    layout = _origin_layout((0.0, 0.0, origin_z_m))
    assert voxelize(mesh, layout).inside_count == 0
    assert voxelize_triangles(mesh.triangles_m, layout).inside_count == 0
    fill = fill_material(mesh.triangles_m, layout)
    assert fill.grid.inside_count == 0
    assert fill.stacked_volume_m3 == 0.0


def _steep_triangle(height_m: float) -> np.ndarray:
    """A triangle over the 4 x 4 columns of 2 mm cells, its corners at -h, +h and 0 in z."""
    return np.array(
        [[[0.0, 0.0, -height_m], [0.02, 0.0, height_m], [0.0, 0.02, 0.0]]],
        dtype=np.float64,
    )


@pytest.mark.filterwarnings("error")
def test_a_steep_triangle_whose_crossing_products_overflow_fills_as_a_lower_one() -> None:
    """A crossing height whose weighted sum overflows is still binned correctly (#1605).

    With corners at -1e304 m and +1e304 m (finite voxel coordinates of 5e306 voxels), the
    weighted corner heights overflow to -inf and +inf and their sum is NaN, with numpy
    warnings. The crossing plane has the same sign over every column as the one of the
    same triangle with corners at -1e290 m and +1e290 m, which does not overflow, so both
    give the same grid: the columns where the plane lies below the grid are inside.
    """
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (4, 4, 4), NONE, 1)
    steep = voxelize_triangles(_steep_triangle(1e304), layout)
    lower = voxelize_triangles(_steep_triangle(1e290), layout)
    # The plane lies below the grid where 2x + y < 20 mm: every column but (7 mm, 7 mm).
    assert lower.inside_count == 60
    assert np.array_equal(steep.mask, lower.mask)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf], ids=["nan", "inf", "-inf"])
def test_triangles_that_are_not_finite_raise(value: float) -> None:
    """A vertex coordinate that is not finite raises a ValueError naming the triangles."""
    triangles = _FLAT_TRIANGLE_M.copy()
    triangles[0, 1, 0] = value
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (4, 4, 4), NONE, 1)
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match="triangles_m must be finite"):
            fill(triangles, layout)


_SMALL_LAYOUT = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (4, 4, 4), NONE, 1)
"""A 4 x 4 x 4 layout of 2 mm cells at the origin."""

_NO_WEIGHTS = None
_UNIT_WEIGHTS = np.ones(1, dtype=np.int8)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    "triangles_m",
    [np.empty((0, 3, 3), dtype=np.float64), np.empty(0, dtype=np.float64)],
    ids=["(0, 3, 3)", "(0,)"],
)
@pytest.mark.parametrize(
    "face_weights", [_NO_WEIGHTS, np.empty(0, dtype=np.int8)], ids=["parity", "weights"]
)
def test_an_empty_triangle_array_raises(
    triangles_m: np.ndarray, face_weights: np.ndarray | None
) -> None:
    """No triangles raise a ValueError that says so (issue #1656).

    Before, the coordinate band reduced the empty array to its largest absolute coordinate
    and numpy raised "zero-size array to reduction operation maximum which has no
    identity". A surface mesh always has a triangle, so no caller relies on an empty grid.
    """
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match=r"^triangles_m must hold at least one triangle$"):
            fill(triangles_m, _SMALL_LAYOUT, face_weights)


def _wide_triangle(half_width_m: float, base_factor: float = -1.0) -> np.ndarray:
    """A clockwise triangle in the plane z = 0 with its base at ``base_factor`` half widths.

    The base runs along y = ``base_factor * half_width_m`` from x = -h to x = +h, and the
    apex lies two half widths above it at x = 0. With the default -1 the triangle covers
    every column of :data:`_SMALL_LAYOUT`; with +1 it lies beside the layout in y.
    """
    h, base_m = half_width_m, base_factor * half_width_m
    return np.array([[[-h, base_m, 0.0], [0.0, base_m + 2 * h, 0.0], [h, base_m, 0.0]]])


# Triangles whose edge functions overflow float64 with 2 mm cells. The wide ones have
# corners at +-1e300 m (5e302 voxels): already their doubled area overflows, whether they
# cover the layout or lie beside it. The thin one runs from the layout to 2e303 m
# (1e306 voxels) along the diagonal and is 20 mm (10 voxels) wide at the layout: its
# doubled area, 2e307, is finite, but the edge functions over the columns it covers
# multiply two differences of 1e306 voxels each. The long one shows that the product of
# the extents counts, not each extent alone: it is 2e300 voxels long in x but only 1e9
# voxels (2000 km) in y, and its doubled area, 2e309, overflows.
_OVERFLOWING_TRIANGLES_M = {
    "wide, over the grid": _wide_triangle(1e300),
    "wide, beside the grid": _wide_triangle(1e300, 1.0),
    "long, over the grid": np.array([[[-2e297, -1e6, 0.0], [0.0, 1e6, 0.0], [2e297, -1e6, 0.0]]]),
    "thin, over the grid": np.array(
        [[[0.0, 0.0, 0.005], [2e303, 2e303, 0.005], [-0.02, 0.02, 0.005]]]
    ),
}


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    "triangles_m", _OVERFLOWING_TRIANGLES_M.values(), ids=_OVERFLOWING_TRIANGLES_M.keys()
)
@pytest.mark.parametrize("face_weights", [_NO_WEIGHTS, _UNIT_WEIGHTS], ids=["parity", "weights"])
def test_a_triangle_whose_edge_functions_overflow_raises(
    triangles_m: np.ndarray, face_weights: np.ndarray | None
) -> None:
    """A triangle too wide for float64 edge functions raises a ValueError (issue #1656).

    The voxel coordinates of these triangles are finite, but the edge functions of the
    crossing test, differences of products of two voxel coordinate differences, overflow.
    Before, the fill printed numpy overflow and invalid-value warnings and returned a grid
    built from infinities and NaNs, without an error (the thin triangle left its columns
    empty instead of filling them above its plane).
    """
    for fill in (voxelize_triangles, fill_material):
        with pytest.raises(ValueError, match=r"edge functions of a triangle .* are not finite"):
            fill(triangles_m, _SMALL_LAYOUT, face_weights)


@pytest.mark.filterwarnings("error")
def test_a_wide_triangle_whose_edge_functions_stay_finite_still_fills() -> None:
    """The check of issue #1656 is no size limit: finite edge functions fill as before.

    With corners at +-1e150 m and 2 mm cells the edge functions stay near 1e306,
    and the triangle fills the grid as the one with corners at +-1 m does: one crossing
    below every voxel center, so all 64 voxels are inside.
    """
    reference = voxelize_triangles(_wide_triangle(1.0), _SMALL_LAYOUT)
    assert reference.inside_count == 64
    assert np.array_equal(
        voxelize_triangles(_wide_triangle(1e150), _SMALL_LAYOUT).mask, reference.mask
    )
    filled = fill_material(_wide_triangle(1e150), _SMALL_LAYOUT, _UNIT_WEIGHTS)
    assert np.array_equal(filled.grid.mask, reference.mask)
    assert filled.stacked_volume_m3 == pytest.approx(64 * 0.002**3, rel=1e-12)


# The inside count and mask hash of the 8 mm box per spacing, as voxelize gave them before
# the early spacing check of issue #1596, so that a change shared by all three
# entry points still shows.
_VALID_FILLS_BEFORE = [
    (0.002, 64, "5e3a20cfd5f563b721a0cec3c5f6424d772a666723f12d930fae659b1f29c172"),
    (
        (0.001, 0.0015, 0.002),
        160,
        "f4f35702f6118fbe2cc4e2004301bdf31146e19b2eb689c17b57043a89c11547",
    ),
    (0.5, 0, "76c475bf28eea2864d4112b2b87481e1e16478fb148f7dfefd18f899add4731b"),
]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("spacing_m", "inside_count", "mask_sha256"), _VALID_FILLS_BEFORE)
def test_a_valid_spacing_fills_as_before(
    spacing_m: float | tuple[float, float, float], inside_count: int, mask_sha256: str
) -> None:
    """The early spacing check leaves a valid layout's grid unchanged, bit for bit (#1596).

    So does the early origin check (#1601). The mask and its inside count are the ones
    pinned from before the checks, the grid keeps the layout's spacing and origin exactly,
    the stacked volume is the float product of the spacing times the cell count, and all
    three entry points give the same mask.
    """
    mesh = _box_mesh()
    layout = layout_voxel_grid(mesh.bounds_m, spacing_m, NONE)
    grid = voxelize(mesh, layout)
    assert grid.inside_count == inside_count
    assert grid.mask_sha256 == mask_sha256
    fill = fill_material(mesh.triangles_m, layout)
    assert grid.spacing_m == layout.spacing_m
    assert grid.origin_m == layout.origin_m
    assert fill.grid.mask_sha256 == grid.mask_sha256
    assert voxelize_triangles(mesh.triangles_m, layout).mask_sha256 == grid.mask_sha256
    cell_volume_m3 = float(np.prod(np.asarray(layout.spacing_m, dtype=np.float64)))
    assert fill.stacked_volume_m3 == grid.inside_count * cell_volume_m3


# Rounding-noise perturbation of a face, in meters (issue #24): far below anything a voxel
# grid resolves, so it must not change the mask.
FACE_NOISE_M = 1e-13
MM = 1e-3


def _stepped_block(step_top_shift_m: float = 0.0) -> SurfaceMesh:
    """Integer-mm part of issue #24: block, step to z = 61 mm, pad to z = 70 mm.

    With 2 mm voxels and the default (bounding-box) alignment the voxel centers lie on odd
    millimeters, so the top face of the step (z = 61 mm) lies on a voxel-center plane.
    """
    boxes_mm = np.array(
        [
            ((0, 0, 0), (100, 80, 50)),
            ((20, 20, 50), (80, 60, 61)),
            ((40, 30, 61), (60, 50, 70)),
        ],
        dtype=np.float64,
    )
    boxes_m: list[t0.Box] = [
        ((lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])) for lo, hi in (boxes_mm * MM).tolist()
    ]
    mesh = t0.boxes_union_mesh(boxes_m)
    vertices = mesh.vertices.copy()
    vertices[np.isclose(vertices[:, 2], 61 * MM), 2] += step_top_shift_m
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def test_face_on_a_voxel_center_plane_gives_a_whole_layer() -> None:
    grid = generate_voxel_grid(_stepped_block(), 2 * MM).grid
    z = grid.centers_m(2)
    (layer,) = np.flatnonzero(np.isclose(z, 61 * MM, rtol=0.0, atol=1e-9))
    x, y = grid.centers_m(0), grid.centers_m(1)
    over_step = ((x > 20 * MM) & (x < 80 * MM))[:, None] & ((y > 20 * MM) & (y < 60 * MM))
    over_pad = ((x > 40 * MM) & (x < 60 * MM))[:, None] & ((y > 30 * MM) & (y < 50 * MM))
    cells = grid.mask[:, :, layer]
    # Half-open rule: a center on the top face of the step is outside, a center on the
    # bottom face of the pad (the same plane, inside the pad) is inside.
    assert over_step.sum() == 600
    assert not cells[over_step & ~over_pad].any()
    assert cells[over_pad].all()
    # Centers at z = 1..49 mm (block), 51..59 mm (step) and 61..69 mm (pad), 2 mm apart:
    # 25 x 50 x 40 + 5 x 30 x 20 + 5 x 10 x 10.
    assert int(grid.mask.sum()) == 50_000 + 3_000 + 500


def test_rounding_noise_on_a_face_does_not_change_the_mask() -> None:
    grids = [
        generate_voxel_grid(_stepped_block(shift), 2 * MM).grid
        for shift in (0.0, FACE_NOISE_M, -FACE_NOISE_M)
    ]
    assert len({int(g.mask.sum()) for g in grids}) == 1
    assert len({g.mask_sha256 for g in grids}) == 1


def test_box_with_faces_on_voxel_center_planes_keeps_its_voxel_count() -> None:
    # Voxel faces at 0.005 m + k * 0.01 m put every cube face on a voxel-center plane.
    grid = _anchored(t0.cube(0.1).mesh, 0.01, np.full(3, 0.005))
    for axis in range(3):
        centers = grid.centers_m(axis)
        lower = int(np.flatnonzero(np.isclose(centers, -0.05, rtol=0.0, atol=1e-9))[0])
        upper = int(np.flatnonzero(np.isclose(centers, 0.05, rtol=0.0, atol=1e-9))[0])
        # The same half-open rule on every axis: the lower face is in, the upper one out.
        assert np.take(grid.mask, lower, axis=axis).sum() == 100
        assert not np.take(grid.mask, upper, axis=axis).any()
    assert int(grid.mask.sum()) == 1000


# Shifts of the step face of issue #48, in meters: up to 1e-7 m (5e-5 voxel at 2 mm), the
# scale of float32 rounding and of export noise of a 0.1 m model, so the mask must not change.
SUB_BAND_SHIFTS_M = [1e-10, -1e-10, 1e-9, -1e-9, 1e-8, -1e-8, 1e-7, -1e-7]


def _as_float32(mesh: SurfaceMesh) -> SurfaceMesh:
    """The mesh with its vertex coordinates rounded to float32, as an STL file stores them."""
    vertices = mesh.vertices_m.astype(np.float32).astype(np.float64)
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _via_stl_file(mesh: SurfaceMesh, directory: Path, unit: str) -> SurfaceMesh:
    """Write the mesh to a binary STL file in ``unit`` and read it back in meters."""
    scale = {"m": 1.0, "mm": 1e3}[unit]
    path = directory / f"model_{unit}.stl"
    trimesh.Trimesh(mesh.vertices_m * scale, mesh.faces, process=False).export(path)
    return StlReader().read(path, unit).mesh


@pytest.mark.parametrize("shift_m", SUB_BAND_SHIFTS_M)
def test_sub_band_shift_of_a_face_on_a_center_plane_keeps_the_mask(shift_m: float) -> None:
    """Issue #48: moving the z = 61 mm face by 1e-10 to 1e-7 m flipped its layer."""
    reference = generate_voxel_grid(_stepped_block(), 2 * MM).grid
    shifted = generate_voxel_grid(_stepped_block(shift_m), 2 * MM).grid
    assert int(shifted.mask.sum()) == 53_500
    assert shifted.mask_sha256 == reference.mask_sha256


@pytest.mark.parametrize("shift_m", [0.0, *SUB_BAND_SHIFTS_M])
def test_float32_vertices_give_the_float64_mask(shift_m: float) -> None:
    """Issue #48: float32-rounded vertices gave 56 690 inside voxels instead of 53 500."""
    mesh = _stepped_block(shift_m)
    exact = generate_voxel_grid(mesh, 2 * MM).grid
    rounded = generate_voxel_grid(_as_float32(mesh), 2 * MM).grid
    assert rounded.shape == exact.shape
    assert int(rounded.mask.sum()) == 53_500
    assert rounded.mask_sha256 == exact.mask_sha256


@pytest.mark.parametrize("unit", ["m", "mm"])
def test_stl_file_gives_the_float64_mask(unit: str, tmp_path: Path) -> None:
    mesh = _stepped_block()
    exact = generate_voxel_grid(mesh, 2 * MM).grid
    read_back = generate_voxel_grid(_via_stl_file(mesh, tmp_path, unit), 2 * MM).grid
    assert read_back.mask_sha256 == exact.mask_sha256


def test_a_face_moved_by_more_than_the_band_still_moves_the_layer() -> None:
    # 1e-3 voxel is far above the coordinate band (about 2e-4 voxel here): real geometry.
    above = generate_voxel_grid(_stepped_block(2e-6), 2 * MM).grid
    below = generate_voxel_grid(_stepped_block(-2e-6), 2 * MM).grid
    assert int(above.mask.sum()) == 53_500 + 500
    assert int(below.mask.sum()) == 53_500


T0_REPRODUCIBILITY_CASES = [
    t0.cube(0.1),
    t0.plate(0.02, 0.2, 0.15),
    t0.cylinder(0.05, 0.2),
    t0.sphere(0.05),
    t0.l_junction(0.02, 0.1, 0.08),
    t0.t_junction(0.02, 0.12, 0.08, 0.1),
    t0.x_junction(0.02, 0.12, 0.1),
]


@pytest.mark.parametrize("voxel_m", [0.005, 0.02 / 4.3, 0.002])
@pytest.mark.parametrize(
    "solid", T0_REPRODUCIBILITY_CASES, ids=[s.name for s in T0_REPRODUCIBILITY_CASES]
)
def test_t0_solids_give_the_same_mask_from_float32_vertices(
    solid: t0.T0Solid, voxel_m: float, tmp_path: Path
) -> None:
    exact = generate_voxel_grid(solid.mesh, voxel_m).grid
    rounded = generate_voxel_grid(_as_float32(solid.mesh), voxel_m).grid
    read_back = generate_voxel_grid(_via_stl_file(solid.mesh, tmp_path, "m"), voxel_m).grid
    assert rounded.mask_sha256 == exact.mask_sha256
    assert read_back.mask_sha256 == exact.mask_sha256


def test_float32_box_with_faces_on_center_planes_keeps_the_half_open_rule() -> None:
    """The same rule on x, y and z: float32 rounding moves none of the six faces across."""
    anchor = np.full(3, 0.005)
    exact = _anchored(t0.cube(0.1).mesh, 0.01, anchor)
    rounded = _anchored(_as_float32(t0.cube(0.1).mesh), 0.01, anchor)
    assert int(rounded.mask.sum()) == 1000
    assert rounded.mask_sha256 == exact.mask_sha256


def test_far_from_the_origin_the_coordinate_band_is_warned_about() -> None:
    near = generate_voxel_grid(t0.cube(0.02).mesh, 2 * MM)
    assert not [w for w in near.warnings if w.quantity == "coordinate_band_voxels"]
    far_mesh = t0.cube(0.02).mesh
    offset_m = np.array([10.0, 0.0, 0.0])
    far_mesh = SurfaceMesh.from_arrays(far_mesh.vertices_m + offset_m, far_mesh.faces)
    far = generate_voxel_grid(far_mesh, 2 * MM)
    (warning,) = [w for w in far.warnings if w.quantity == "coordinate_band_voxels"]
    assert warning.value is not None
    assert warning.valid_range is not None
    assert warning.valid_range.max == MAX_COORDINATE_BAND_VOXELS
    assert warning.value > MAX_COORDINATE_BAND_VOXELS
    # The capped band still leaves the fill accurate: 10 voxels per axis.
    assert int(far.grid.mask.sum()) == 1000


def _rms_volume_error(solid: t0.T0Solid, voxel_m: float) -> float:
    """RMS relative volume error over a regular lattice of grid offsets within one voxel."""
    offsets = (np.arange(PLACEMENTS_PER_AXIS) + 0.5) / PLACEMENTS_PER_AXIS * voxel_m
    anchors = np.stack(np.meshgrid(offsets, offsets, offsets), axis=-1).reshape(-1, 3)
    errors = [
        (_anchored(solid.mesh, voxel_m, anchor).volume_m3 - solid.volume_m3) / solid.volume_m3
        for anchor in anchors
    ]
    return float(np.sqrt(np.mean(np.square(errors))))


CONVERGENCE_CASES = [
    (t0.cube(0.1), 0.1 / 7.3),
    (t0.plate(0.02, 0.2, 0.15), 0.02 / 4.3),
    (t0.cylinder(0.05, 0.2), 0.1 / 9.3),
    (t0.sphere(0.05, subdivisions=5), 0.1 / 9.3),
    (t0.l_junction(0.02, 0.1, 0.08), 0.02 / 4.3),
    (t0.t_junction(0.02, 0.12, 0.08, 0.1), 0.02 / 4.3),
    (t0.x_junction(0.02, 0.12, 0.1), 0.02 / 4.3),
]


@pytest.mark.parametrize(
    ("solid", "voxel_m"), CONVERGENCE_CASES, ids=[c[0].name for c in CONVERGENCE_CASES]
)
def test_volume_error_decreases_when_halving_the_voxel(solid: t0.T0Solid, voxel_m: float) -> None:
    """Voxel volume converges to the analytic volume (h vs h/2).

    A single grid placement can be lucky or unlucky, so the error is the RMS over
    evenly spread placements of the grid relative to the solid.
    """
    coarse = _rms_volume_error(solid, voxel_m)
    fine = _rms_volume_error(solid, voxel_m / 2)
    assert fine < coarse


@pytest.mark.slow
@pytest.mark.parametrize(
    ("solid", "voxel_m"),
    [c for c in CONVERGENCE_CASES if c[0].name != "sphere"],
    ids=[c[0].name for c in CONVERGENCE_CASES if c[0].name != "sphere"],
)
def test_volume_error_keeps_decreasing_at_h_over_4(solid: t0.T0Solid, voxel_m: float) -> None:
    errors = [_rms_volume_error(solid, voxel_m / f) for f in (1, 2, 4)]
    assert errors[2] < errors[1] < errors[0]
