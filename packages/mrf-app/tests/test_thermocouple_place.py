"""How deep the metal is below a place on the casting (no Qt needed)."""

import math

import numpy as np
import pytest

from mrfoundry.app.thermocouple_place import surface_place
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

_BLOCK: Box = ((0.0, 0.0, 0.0), (0.1, 0.08, 0.06))
_UP = (0.0, 0.0, 1.0)
_FAR_M = np.array((1000.0, -2000.0, 500.0))


def _bodies(*boxes: Box) -> SurfaceMesh:
    """One closed surface for each box, also where they overlap or touch."""
    vertices, faces, count = [], [], 0
    for box in boxes:
        mesh = t0.boxes_union_mesh((box,))
        vertices.append(np.asarray(mesh.vertices))
        faces.append(np.asarray(mesh.faces) + count)
        count += len(mesh.vertices)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces), merge_vertices=False)


@pytest.mark.parametrize("offset_m", [np.zeros(3), _FAR_M], ids=["origin", "far"])
@pytest.mark.parametrize(
    ("place", "outward", "thickness_m"),
    [
        ((0.04, 0.03, 0.06), (0.0, 0.0, 2.0), 0.06),
        ((0.1, 0.05, 0.02), (1.0, 0.0, 0.0), 0.1),
        ((0.03, 0.0, 0.01), (0.0, -1.0, 0.0), 0.08),
        ((0.05, 0.04, 0.06), _UP, 0.06),  # on the diagonals that split the two faces
    ],
)
def test_the_metal_below_a_place_of_a_block_is_as_thick_as_the_block(
    offset_m: np.ndarray,
    place: tuple[float, float, float],
    outward: tuple[float, float, float],
    thickness_m: float,
) -> None:
    block = _bodies(_BLOCK)
    mesh = SurfaceMesh.from_arrays(block.vertices_m + offset_m, block.faces)
    x_m, y_m, z_m = (float(value) for value in np.array(place) + offset_m)

    found = surface_place(mesh, (x_m, y_m, z_m), outward)

    assert found.thickness_m == pytest.approx(thickness_m, abs=1e-9)
    length = math.hypot(*outward)
    assert found.inward == pytest.approx(tuple(-part / length for part in outward))
    below_m = np.array(found.point_below_m(0.01)) - np.array((x_m, y_m, z_m))
    np.testing.assert_allclose(below_m, np.array(found.inward) * 0.01, atol=1e-12)
    assert found.point_below_m(0.0) == (x_m, y_m, z_m)


def test_a_depth_holds_until_the_metal_ends() -> None:
    found = surface_place(_bodies(_BLOCK), (0.04, 0.03, 0.06), _UP)

    assert found.holds(0.0)
    assert found.holds(0.0599)
    assert not found.holds(0.06)  # on the other side, where rounding would decide
    assert not found.holds(0.07)


@pytest.mark.parametrize(
    ("below", "thickness_m"),
    [
        pytest.param(((0.0, 0.0, -0.02), (0.1, 0.08, 0.0)), 0.08, id="touching"),
        pytest.param(((0.0, 0.0, -0.02), (0.1, 0.08, 0.03)), 0.08, id="overlapping"),
        pytest.param(((0.02, 0.02, 0.01), (0.07, 0.07, 0.03)), 0.06, id="inside the other"),
        pytest.param(((0.0, 0.0, -0.05), (0.1, 0.08, -0.03)), 0.06, id="behind a gap"),
        pytest.param(((0.04, 0.03, -0.02), (0.1, 0.08, 0.0)), 0.08, id="at its corner"),
    ],
)
def test_the_metal_goes_on_through_another_body_but_not_through_a_gap(
    below: Box, thickness_m: float
) -> None:
    place = (0.0400001, 0.0300001, 0.06) if below[0][:2] == (0.04, 0.03) else (0.04, 0.03, 0.06)
    found = surface_place(_bodies(_BLOCK, below), place, _UP)
    assert found.thickness_m == pytest.approx(thickness_m, abs=1e-9)


def test_a_line_through_a_shared_corner_counts_every_surface_once() -> None:
    # A pyramid with its tip straight below the place: four triangles share the tip.
    corners = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.5, 0.5, -1.0)]
    faces = [(0, 1, 2), (0, 2, 3), (1, 0, 4), (2, 1, 4), (3, 2, 4), (0, 3, 4)]
    pyramid = SurfaceMesh.from_arrays(np.array(corners), np.array(faces))
    assert pyramid.volume_m3 == pytest.approx(1.0 / 3.0)  # it is closed and faces outward

    # The place is also on the edge that the two triangles of the base share.
    found = surface_place(pyramid, (0.5, 0.5, 0.0), _UP)

    assert found.thickness_m == pytest.approx(1.0)


def test_a_place_seen_from_inside_the_casting_has_its_metal_on_the_side_of_the_camera() -> None:
    found = surface_place(_bodies(_BLOCK), (0.04, 0.03, 0.0), _UP)
    assert found.inward == pytest.approx(_UP)
    assert found.thickness_m == pytest.approx(0.06)


def test_without_metal_no_depth_holds_but_the_surface_itself() -> None:
    sheet = SurfaceMesh.from_arrays(
        np.array([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]), np.array([(0, 1, 2)])
    )
    found = surface_place(sheet, (0.2, 0.2, 0.0), _UP)
    assert found.thickness_m == 0.0
    assert found.holds(0.0)
    assert not found.holds(1e-6)


def test_a_tilted_place_measures_across_the_wall() -> None:
    angle = math.radians(30.0)
    turn = np.array(
        (
            (math.cos(angle), 0.0, math.sin(angle)),
            (0.0, 1.0, 0.0),
            (-math.sin(angle), 0.0, math.cos(angle)),
        )
    )
    block = _bodies(_BLOCK)
    mesh = SurfaceMesh.from_arrays(block.vertices_m @ turn.T, block.faces)
    x_m, y_m, z_m = (float(value) for value in turn @ np.array((0.04, 0.03, 0.06)))
    x, y, z = (float(value) for value in turn @ np.array(_UP))

    found = surface_place(mesh, (x_m, y_m, z_m), (x, y, z))

    assert found.thickness_m == pytest.approx(0.06, abs=1e-9)
    assert found.tolerance_m == contact_tolerance_m(mesh.vertices_m)


def _with_inverted(box: Box) -> SurfaceMesh:
    both = _bodies(_BLOCK, box)
    first = len(both.faces) - len(t0.boxes_union_mesh((box,)).faces)
    faces = np.array(both.faces)
    faces[first:] = faces[first:, ::-1]
    return SurfaceMesh.from_arrays(both.vertices_m, faces, merge_vertices=False)


@pytest.mark.parametrize(
    ("box", "thickness_m"),
    [
        pytest.param(((0.0, 0.0, -0.05), (0.1, 0.08, 0.01)), 0.11, id="an inverted body"),
        pytest.param(((0.01, 0.01, 0.01), (0.09, 0.07, 0.04)), 0.02, id="a void"),
    ],
)
def test_the_metal_is_where_the_analysis_has_it(box: Box, thickness_m: float) -> None:
    found = surface_place(_with_inverted(box), (0.04, 0.03, 0.06), _UP)
    assert found.thickness_m == pytest.approx(thickness_m, abs=1e-9)


@pytest.mark.parametrize(("gap", "thickness_m"), [(0.5, 0.08), (2.0, 0.06)])
def test_only_a_gap_below_the_contact_tolerance_is_closed(gap: float, thickness_m: float) -> None:
    tolerance_m = contact_tolerance_m(_bodies(_BLOCK, ((0, 0, -0.02), (0.1, 0.08, 0))).vertices_m)
    top_m = -gap * tolerance_m
    mesh = _bodies(_BLOCK, ((0.0, 0.0, -0.02), (0.1, 0.08, top_m)))
    found = surface_place(mesh, (0.04, 0.03, 0.06), _UP)
    assert found.thickness_m == pytest.approx(thickness_m, abs=1e-9)


def test_a_place_that_rounding_put_off_the_surface_is_still_on_it() -> None:
    mesh = _bodies(_BLOCK)
    off_m = 0.5 * contact_tolerance_m(mesh.vertices_m)
    found = surface_place(mesh, (0.04, 0.03, 0.06 + off_m), _UP)
    assert found.inward == pytest.approx((0.0, 0.0, -1.0))
    assert found.thickness_m == pytest.approx(0.06 + off_m, abs=1e-9)
    assert not found.holds(0.06)
