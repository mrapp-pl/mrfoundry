"""Separate bodies that nearly touch (issues #2190 and #2681). Fictitious solids only."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import t0
from mrfoundry.geometry.separate_bodies import gap_between_m, separate_bodies
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh import near_bodies as near_bodies_module
from mrfoundry.mesh.fill_check import FINER_NOT_POSSIBLE, UNRESOLVED_GAP_QUANTITY
from mrfoundry.mesh.generate import GeneratedVoxelGrid
from mrfoundry.mesh.near_bodies import (
    MAX_LISTED_PAIRS,
    NEAR_BODIES_QUANTITY,
    ListedPair,
    NearBodies,
    NearBodiesText,
    near_bodies,
    near_bodies_warning,
    nearest_bodies,
    only_diagonal_too_long,
    read_near_bodies_message,
)
from mrfoundry.mesh.surface_distance import nearest_triangle
from mrfoundry.native import TriangleBvh
from mrfoundry.project import ProvenanceStep

H = 0.01


def _mesh(*solids: trimesh.Trimesh, rotation: Rotation | None = None) -> SurfaceMesh:
    both = trimesh.util.concatenate(list(solids))
    assert isinstance(both, trimesh.Trimesh)
    vertices = np.asarray(both.vertices)
    if rotation is not None:
        vertices = rotation.apply(vertices)
    return SurfaceMesh.from_arrays(vertices, both.faces, merge_vertices=False)


def _box(low: ArrayLike, high: ArrayLike) -> trimesh.Trimesh:
    solid = trimesh.creation.box(bounds=np.array([low, high], dtype=np.float64))
    assert isinstance(solid, trimesh.Trimesh)
    return solid


def _gap_m(mesh: SurfaceMesh, first_count: int) -> float:
    """The gap between the first ``first_count`` triangles and the others, without a grid."""
    first, second = np.arange(first_count), np.arange(first_count, len(mesh.faces))
    trees = [TriangleBvh(mesh.vertices_m, mesh.faces[rows]) for rows in (first, second)]
    everywhere = np.full(3, -np.inf), np.full(3, np.inf)
    return near_bodies_module._gap_m(mesh, first, second, trees[0], trees[1], everywhere, 1)


def _near(
    mesh: SurfaceMesh, generated: GeneratedVoxelGrid, *, parallel: int = 1
) -> tuple[NearBodies, ...]:
    return near_bodies(mesh, generated.grid, separate_bodies(mesh), parallel=parallel)


def _joined(
    mesh: SurfaceMesh, generated: GeneratedVoxelGrid, *, parallel: int = 1
) -> tuple[NearBodies, ...]:
    """The near pairs that the grid joins."""
    return tuple(pair for pair in _near(mesh, generated, parallel=parallel) if pair.joined)


def _warnings(generated: GeneratedVoxelGrid) -> list[str]:
    return [w.message for w in generated.warnings if w.quantity == NEAR_BODIES_QUANTITY]


def test_two_blocks_with_a_gap_between_voxel_centers_are_joined() -> None:
    # Voxels of 10 mm from x = 0: centers at 35 mm (first block) and 45 mm (second). The gap from
    # 40 to 44 mm holds no center. 4 x 4 voxel faces lie between the blocks, all at x = 40 mm.
    mesh = _mesh(_box((0, 0, 0), (0.04, 0.04, 0.04)), _box((0.044, 0, 0), (0.1, 0.04, 0.04)))
    generated = generate_voxel_grid(mesh, H)
    [pair] = _joined(mesh, generated)
    assert (pair.bodies, pair.voxel_faces) == ((0, 1), 16)
    assert pair.gap_m == pytest.approx(0.004, rel=1e-12)
    # The middle of the 16 faces lies at (20, 20) mm between four of them, 5 mm to each side.
    x, y, z = pair.place_m
    assert x == pytest.approx(0.04)
    assert {round(y, 9), round(z, 9)} <= {0.015, 0.025}
    [warning] = [w for w in generated.warnings if w.quantity == NEAR_BODIES_QUANTITY]
    assert warning.value == 1.0
    assert "1 pair (1 joined by the grid, 0 kept apart): 4 mm apart at (40, " in warning.message
    assert "(now up to 10 mm)" in warning.message


def test_a_gap_that_holds_a_voxel_center_keeps_the_bodies_apart() -> None:
    # The gap from 40 to 52 mm holds the centers at 45 mm.
    mesh = _mesh(_box((0, 0, 0), (0.04, 0.04, 0.04)), _box((0.052, 0, 0), (0.1, 0.04, 0.04)))
    generated = generate_voxel_grid(mesh, H)
    [pair] = _near(mesh, generated)
    assert (pair.bodies, pair.voxel_faces, pair.joined) == ((0, 1), 0, False)
    assert pair.gap_m == pytest.approx(0.012, rel=1e-12)
    # The narrowest part is the layer of voxels in the gap; its middle lies between four centers.
    x, y, z = pair.place_m
    assert x == pytest.approx(0.045)
    assert {round(y, 9), round(z, 9)} <= {0.015, 0.025}
    [message] = _warnings(generated)
    assert "1 pair (0 joined by the grid, 1 kept apart): 12 mm apart at (45, " in message
    # The voxel diagonal of 17.32 mm is wider than the gap.
    assert "do not feed each other" in message
    assert "(17.32 mm)" in message
    assert "count as one casting" not in message


@pytest.mark.parametrize(("gap_m", "near"), [(0.0197, True), (0.0201, False)])
def test_bodies_nearly_touch_below_two_voxel_edges(gap_m: float, near: bool) -> None:
    # Voxels of 10 mm: the limit is 20 mm, and 1 % below it is left to the accuracy of the gap.
    mesh = _mesh(_box((0, 0, 0), (0.04, 0.04, 0.04)), _box((0.04 + gap_m, 0, 0), (0.1, 0.04, 0.04)))
    generated = generate_voxel_grid(mesh, H)
    assert len(_near(mesh, generated)) == near
    messages = _warnings(generated)
    assert len(messages) == near
    assert all("too large" not in message for message in messages)  # wider than the diagonal


def test_the_limit_is_wider_than_the_diagonal_of_any_voxel() -> None:
    assert np.sqrt(3.0) < near_bodies_module.NEAR_GAP_VOXELS


def test_one_pair_can_be_joined_and_another_kept_apart() -> None:
    # A plate and two risers with gaps of 2 mm. Voxels of 4 mm from z = 0: centers at 58 and 62 mm
    # pass by the gap from 60 to 62 mm, the one at 26 mm lies in the gap from 25 to 27 mm.
    mesh = _mesh(
        t0.boxes_union_mesh(
            [((0.0, 0.0, 0.0), (0.1, 0.1, 0.06)), ((0.1, 0.0, 0.0), (0.24, 0.1, 0.025))]
        ),
        _box((0.02, 0.02, 0.062), (0.08, 0.08, 0.152)),
        _box((0.16, 0.02, 0.027), (0.2, 0.08, 0.1)),
    )
    generated = generate_voxel_grid(mesh, 0.004)
    first, second = _near(mesh, generated)
    assert (first.bodies, first.joined) == ((0, 1), True)
    assert (second.bodies, second.joined) == ((0, 2), False)
    assert [first.gap_m, second.gap_m] == pytest.approx([0.002, 0.002], rel=1e-9)
    assert first.place_m[2] == pytest.approx(0.06)
    x, y, z = second.place_m
    assert abs(x - 0.18) <= 0.0021
    assert abs(y - 0.05) <= 0.0021
    assert z == pytest.approx(0.026)
    [message] = _warnings(generated)
    assert "2 pairs (1 joined by the grid, 1 kept apart)" in message
    assert message.count("2 mm apart at") == 2


def _slotted_block(x_m: float) -> trimesh.Trimesh:
    """A block of 60 mm with a slot of 1 mm, 40 mm deep, open at the top."""
    return t0.boxes_union_mesh(
        [
            ((x_m, 0.0, 0.0), (x_m + 0.06, 0.06, 0.02)),
            ((x_m, 0.0, 0.02), (x_m + 0.0315, 0.06, 0.06)),
            ((x_m + 0.0325, 0.0, 0.02), (x_m + 0.06, 0.06, 0.06)),
        ]
    )


@pytest.mark.parametrize(
    ("solids", "closed", "near"),
    [
        # A slot in one body keeps the warning of the fill check, alone or next to a gap.
        ((_slotted_block(0.0),), 1, 0),
        ((_slotted_block(0.0), _box((0.061, 0, 0), (0.1, 0.06, 0.06))), 1, 1),
        # The gap between two bodies has only its own.
        ((_box((0, 0, 0), (0.06, 0.06, 0.06)), _box((0.061, 0, 0), (0.1, 0.06, 0.06))), 0, 1),
    ],
)
def test_a_closed_gap_has_one_warning(
    solids: tuple[trimesh.Trimesh, ...], closed: int, near: int
) -> None:
    generated = generate_voxel_grid(_mesh(*solids), 0.004)
    quantities = [w.quantity for w in generated.warnings]
    assert generated.fill_check is not None
    assert not generated.fill_check.gaps_resolved  # the measure itself is unchanged
    assert quantities.count(UNRESOLVED_GAP_QUANTITY) == closed
    assert quantities.count(NEAR_BODIES_QUANTITY) == near


def test_the_share_of_a_closed_slot_leaves_out_the_gap_between_bodies() -> None:
    # The two walls and the bottom of the slot have 2 * 40 * 60 + 1 * 60 = 4860 mm2. The surface of
    # the block has 6 * 60**2 + 2 * 40 * 60 - 2 * 1 * 40 = 26320 mm2, that of the other body
    # 2 * 60**2 + 4 * 39 * 60 = 16560 mm2. The gap between the two would add 2 * 60**2 mm2.
    mesh = _mesh(_slotted_block(0.0), _box((0.061, 0, 0), (0.1, 0.06, 0.06)))
    generated = generate_voxel_grid(mesh, 0.004)
    [warning] = [w for w in generated.warnings if w.quantity == UNRESOLVED_GAP_QUANTITY]
    assert generated.fill_check is not None
    assert warning.value is not None
    assert warning.value == pytest.approx(4860 / 42880, abs=0.03)
    assert generated.fill_check.unresolved_gap_fraction > 1.5 * warning.value


def test_the_message_says_what_follows_from_each_state() -> None:
    def message(*faces: int) -> str:
        pairs = tuple(NearBodies((0, i + 1), n, (0, 0, 0), 0.03) for i, n in enumerate(faces))
        warning = near_bodies_warning(pairs, (H, H, H))
        assert warning is not None
        return warning.message

    joined, apart = "joined by the grid count as one casting", "do not feed each other"
    assert (joined in message(4), apart in message(4)) == (True, False)
    assert (joined in message(0), apart in message(0)) == (False, True)
    assert (joined in message(4, 0), apart in message(4, 0)) == (True, True)
    assert "too large" not in message(4)
    # A finer grid changes nothing for bodies that this grid already keeps apart.
    assert "if the gaps are meant" in message(4)
    assert "if the gaps are meant" not in message(0)
    assert "close the gap and merge them in CAD" in message(0)


def test_the_message_of_earlier_versions_is_still_read() -> None:
    old = (
        "the voxel grid joins separate bodies of the casting model (9 pairs): 0.5 mm apart, joined "
        "at (-12.5, 0, 40.125) mm; 2 mm apart, joined at (1, 2, 3) mm; and 7 more; the analyses "
        "take such bodies for one casting, so a neck or a feeding route between them can run "
        "through the mold; voxel edges smaller than the gap keep two bodies apart (now up to 4 mm)"
        "; bodies that form one casting should be merged in CAD"
    )
    assert read_near_bodies_message(old) == NearBodiesText(
        joined=9,
        kept_apart=0,
        listed=(
            ListedPair("0.5", ("-12.5", "0", "40.125"), joined=True),
            ListedPair("2", ("1", "2", "3"), joined=True),
        ),
        diagonal_mm=None,
    )


def test_a_gap_measured_just_above_the_diagonal_still_says_that_distances_can_be_too_large() -> (
    None
):
    # The gap can be measured 1 % too wide, and the field then takes the true one for closed.
    diagonal = 0.01 * 3**0.5
    for factor, said in ((1.009, True), (1.011, False)):
        pair = NearBodies((0, 1), 0, (0, 0, 0), factor * diagonal)
        warning = near_bodies_warning((pair,), (H, H, H))
        assert warning is not None
        assert ("too large" in warning.message) is said


def test_only_edges_that_come_close_are_found() -> None:
    # Two blocks of 40 x 40 and 38 x 38 mm that point at each other with an edge along z: their
    # corners (40, 40) and (42, 42) mm lie 2.83 mm apart, and no faces enclose the gap.
    solids = (_box((0, 0, 0), (0.04, 0.04, 0.04)), _box((0.042, 0.042, 0), (0.08, 0.08, 0.04)))
    square = _mesh(*solids)
    assert _joined(square, generate_voxel_grid(square, H)) == ()
    # Turned by 45 degrees the edges lie at x = 56.57 and 59.40 mm, both at y = 0. Seven voxels
    # of 8.08 mm across the first block put a row of centers on y = 0, and the centers at 52.5 and
    # 60.6 mm lie in the two blocks. The blocks are 5 voxels high.
    turned = _mesh(*solids, rotation=Rotation.from_euler("z", -45, degrees=True))
    generated = generate_voxel_grid(turned, 0.0081)
    [pair] = _joined(turned, generated)
    assert pair.voxel_faces == 5
    assert pair.gap_m == pytest.approx(0.002 * np.sqrt(2.0), rel=1e-9)
    assert pair.place_m[1] == pytest.approx(0.0, abs=1e-12)
    assert len(_warnings(generated)) == 1


def test_bodies_that_touch_overlap_or_hold_a_cavity_are_one_casting() -> None:
    block = _box((0, 0, 0), (0.04, 0.04, 0.04))
    cavity = _box((0.01, 0.01, 0.01), (0.03, 0.03, 0.03))
    cavity.invert()
    for other in (
        _box((0.04, 0, 0), (0.08, 0.04, 0.04)),
        _box((0.03, 0.01, 0.01), (0.08, 0.03, 0.03)),
        _box((0.04, 0.04, 0.04), (0.08, 0.08, 0.08)),
        cavity,
    ):
        mesh = _mesh(block, other)
        assert _warnings(generate_voxel_grid(mesh, H)) == []


def test_a_body_in_a_cavity_can_be_joined_to_the_body_around_it() -> None:
    cavity = _box((0.02, 0.02, 0.02), (0.08, 0.08, 0.08))
    cavity.invert()
    core = _box((0.024, 0.04, 0.04), (0.06, 0.06, 0.06))
    mesh = _mesh(_box((0, 0, 0), (0.1, 0.1, 0.1)), cavity, core)
    # The gap from 20 to 24 mm holds no center, those on the other sides hold two or more.
    [pair] = _joined(mesh, generate_voxel_grid(mesh, H))
    assert pair.voxel_faces == 4
    assert pair.gap_m == pytest.approx(0.004, rel=1e-9)
    assert pair.place_m[0] == pytest.approx(0.02)


def test_a_third_body_next_to_both_does_not_change_the_pair() -> None:
    # A, C and B in a row with gaps of 4 and 2 mm: C (one voxel thick, center at 45 mm) lies
    # between A and B (first center at 55 mm), which are 14 mm apart: the pairs are A-C and C-B.
    mesh = _mesh(
        _box((0, 0, 0), (0.04, 0.04, 0.04)),
        _box((0.054, 0, 0), (0.1, 0.04, 0.04)),
        _box((0.044, 0, 0), (0.052, 0.04, 0.04)),
    )
    pairs = _joined(mesh, generate_voxel_grid(mesh, H))
    # The grid makes one piece of all three, so A and B are not kept apart either.
    assert [pair.bodies for pair in pairs] == [(0, 1), (0, 2), (1, 2)]
    assert [pair.gap_m for pair in pairs] == pytest.approx([0.014, 0.004, 0.002], rel=1e-9)
    assert [pair.voxel_faces > 0 for pair in pairs] == [False, True, True]
    assert [pair.joined_through_others for pair in pairs] == [True, False, False]
    warning = near_bodies_warning(pairs, (H, H, H))
    assert warning is not None
    assert "3 pairs (3 joined by the grid, 0 kept apart)" in warning.message
    assert warning.message.count("mm, joined by the grid through another body;") == 1
    assert "voxel edges smaller than the narrowest one keep the bodies apart" in warning.message
    read = read_near_bodies_message(warning.message)
    assert read is not None
    assert [pair.gap_mm for pair in read.listed] == ["2", "4", "14"]
    assert [pair.joined for pair in read.listed] == [True, True, True]
    assert [pair.through_another for pair in read.listed] == [False, False, True]


def test_two_bodies_on_two_pieces_of_a_broken_body_are_kept_apart() -> None:
    # Two blocks 14 mm apart, both joined to a body below them. Its two halves are
    # held together by a bridge 1 mm thick at the height 1 to 2 mm, where no voxel center lies.
    below = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.04, 0.04, 0.008)),
            ((0.04, 0.0, 0.001), (0.054, 0.04, 0.002)),
            ((0.054, 0.0, 0.0), (0.1, 0.04, 0.008)),
        ]
    )
    above = [
        _box((0, 0, 0.012), (0.04, 0.04, 0.05)),
        _box((0.054, 0, 0.012), (0.1, 0.04, 0.05)),
    ]
    mesh = _mesh(below, *above)
    generated = generate_voxel_grid(mesh, H)
    pairs = _near(mesh, generated)
    assert ndimage.label(generated.grid.mask)[1] == 2
    assert [pair.bodies for pair in pairs] == [(0, 1), (0, 2), (1, 2)]
    assert [pair.joined for pair in pairs] == [True, True, False]


def test_the_warning_lists_eight_pairs_and_counts_the_rest() -> None:
    # Eleven plates of 16 mm with gaps of 4 mm: ten pairs, no center in a gap (centers at 15 and
    # 25 mm around the gap from 16 to 20 mm).
    plates = [_box((0.02 * i, 0, 0), (0.02 * i + 0.016, 0.04, 0.04)) for i in range(11)]
    generated = generate_voxel_grid(_mesh(*plates), H)
    [message] = _warnings(generated)
    assert "10 pairs (10 joined by the grid, 0 kept apart)" in message
    assert message.count("mm apart at") == MAX_LISTED_PAIRS
    assert "and 2 more" in message


def test_the_gap_between_two_crossing_edges_is_measured() -> None:
    # Two long blocks on their edges, one along x below, one along y above: the edges cross 1.5 mm
    # apart, and every corner is far away.
    about_x = Rotation.from_euler("x", 45, degrees=True)
    about_y = Rotation.from_euler("y", 45, degrees=True)
    half_diagonal_m = 0.01 * np.sqrt(2.0)
    lower = trimesh.creation.box((0.1, 0.02, 0.02))
    lower.vertices = about_x.apply(lower.vertices)
    upper = trimesh.creation.box((0.02, 0.1, 0.02))
    upper.vertices = about_y.apply(upper.vertices)
    upper.apply_translation((0.0, 0.0, 2.0 * half_diagonal_m + 0.0015))
    mesh = _mesh(lower, upper)
    assert _gap_m(mesh, 12) == pytest.approx(0.0015, rel=1e-9)


def test_finely_divided_round_caps_are_not_measured_pair_by_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two cylinders of radius 100 mm end 4 mm apart. Each cap is a fan of 1000 thin triangles with
    # edges of 25 gaps; measuring them against each other took seconds.
    def not_needed(*_: object) -> float:
        raise AssertionError

    monkeypatch.setattr(near_bodies_module, "gap_between_m", not_needed)
    lower = trimesh.creation.cylinder(0.1, 0.02, sections=1000)
    upper = lower.copy()
    upper.apply_translation((0.001, 0.002, 0.024))  # no corner is right above another
    gap_m = _gap_m(_mesh(lower, upper), len(lower.faces))
    assert 0.004 * (1.0 - 1e-9) <= gap_m <= 0.004 / 0.99


def test_the_edges_of_fine_flat_faces_are_not_cut_into_many_pieces() -> None:
    # Two flat faces of 80 x 80 squares of 2 mm, 0.1 mm apart. Halving their 19,360 edges, 20 gaps
    # long, until they are settled took gigabytes on larger faces; measuring them does not.
    across = np.arange(81) * 0.002
    x, y = np.meshgrid(across, across, indexing="ij")
    lower_m = np.stack([x, y, np.zeros_like(x)], axis=-1).reshape(-1, 3)
    corner = (np.arange(80)[:, None] * 81 + np.arange(80)).ravel()
    faces = np.concatenate(
        [
            np.stack([corner, corner + 81, corner + 82], axis=1),
            np.stack([corner, corner + 82, corner + 1], axis=1),
        ]
    )
    upper_m = lower_m + np.array([0.0007, 0.0005, 0.0001])
    asked: list[int] = []

    class Counted:
        def __init__(self, points_m: NDArray[np.float64]) -> None:
            self._tree = TriangleBvh(points_m, faces)

        def nearest(self, points_m: NDArray[np.float64], *, threads: int) -> object:
            asked.append(len(points_m))
            return self._tree.nearest(points_m, threads=threads)

    mesh = SimpleNamespace(
        vertices_m=np.concatenate([lower_m, upper_m]),
        faces=np.concatenate([faces, faces + len(lower_m)]),
        triangles_m=np.concatenate([lower_m[faces], upper_m[faces]]),
    )
    first, second = np.split(np.arange(2 * len(faces)), 2)
    everywhere = (np.full(3, -np.inf), np.full(3, np.inf))
    gap_m = near_bodies_module._gap_m(
        cast(Any, mesh),
        first,
        second,
        cast(Any, Counted(lower_m)),
        cast(Any, Counted(upper_m)),
        everywhere,
        1,
    )
    assert gap_m == pytest.approx(0.0001, rel=0.01)
    assert sum(asked) < 100_000  # the corners, and few pieces of edges


@pytest.mark.parametrize("shape", ["caps", "blocks"])
def test_the_further_halvings_keep_the_bound_of_the_gap(
    monkeypatch: pytest.MonkeyPatch, shape: str
) -> None:
    # The same faces on both sides of the limit: no edge may be halved further, or all may.
    if shape == "caps":
        lower, true_gap_m = trimesh.creation.cylinder(0.1, 0.02, sections=600), 0.004
    else:  # edges of 6.25 mm and more, 12 gaps
        lower, true_gap_m = trimesh.creation.box((0.1, 0.1, 0.02)), 0.0005
        for _ in range(4):
            lower = lower.subdivide()
    upper = lower.copy()
    upper.apply_translation((0.001, 0.002, 0.02 + true_gap_m))
    mesh = _mesh(lower, upper)
    measured: list[int] = []

    def counted(first_m: Any, second_m: Any, limit_m: float) -> float:
        measured.append(limit)
        return gap_between_m(first_m, second_m, limit_m)

    monkeypatch.setattr(near_bodies_module, "gap_between_m", counted)
    for limit in (0, 10**9):
        monkeypatch.setattr(near_bodies_module, "_FAN_EDGES", limit)
        gap_m = _gap_m(mesh, len(lower.faces))
        assert true_gap_m * (1.0 - 1e-9) <= gap_m <= true_gap_m / 0.99
    assert measured == [0]  # two ways: one measures edges, the other settles them all


def test_a_contact_wider_than_the_first_blocks_is_counted_whole() -> None:
    # Two plates of 660 x 330 mm, 0.5 mm apart: 330 x 165 voxel faces over 11 x 6 first blocks.
    mesh = _mesh(_box((0, 0, 0), (0.66, 0.33, 0.01)), _box((0, 0, 0.0105), (0.66, 0.33, 0.02)))
    generated = generate_voxel_grid(mesh, 0.002, thinnest_wall_m=0.008)
    [pair] = _joined(mesh, generated)
    assert pair.voxel_faces == 330 * 165


@pytest.mark.parametrize("offset_mm", [(61.4, 63.1, 67.2), (0.7, 8.4, 0.7), (125.1, 128.2, 122.2)])
def test_a_face_on_a_voxel_center_plane_of_an_stl_is_not_missed(
    offset_mm: tuple[float, float, float],
) -> None:
    # Cubes of 40 and 31 mm, 1 mm apart, with the coordinates of an STL file (float32, in mm).
    both = trimesh.util.concatenate([_box((0, 0, 0), (40, 40, 40)), _box((41, 0, 0), (72, 31, 31))])
    assert isinstance(both, trimesh.Trimesh)
    vertices = (np.asarray(both.vertices) + offset_mm).astype(np.float32).astype(np.float64) * 1e-3
    mesh = SurfaceMesh.from_arrays(vertices, both.faces, merge_vertices=False)
    [message] = _warnings(generate_voxel_grid(mesh, 0.002))
    assert "1 pair (1 joined by the grid" in message


@pytest.mark.parametrize(
    ("gaps_mm", "spacing_mm", "joined", "expected"),
    [
        ((6.0,), (4.0, 3.75, 3.75), False, True),
        ((6.0,), (3.4, 3.3, 3.3), False, False),  # the diagonal is below the gap
        # A diagonal of 5.957 mm: below the gap as measured, which can be 1 % too wide.
        ((6.0,), (3.44, 3.44, 3.4394), False, True),
        ((9.0, 6.0), (4.0, 4.0, 4.0), False, True),
        ((6.0, 3.5), (4.0, 4.0, 4.0), False, False),  # the edges are not below the narrower gap
        ((6.0,), (6.5, 2.0, 2.0), False, False),  # one long edge is enough
        ((6.0,), (4.0, 4.0, 4.0), True, False),
    ],
)
def test_the_advice_is_about_the_diagonal_only_when_the_edges_are_short_enough(
    gaps_mm: tuple[float, ...],
    spacing_mm: tuple[float, float, float],
    joined: bool,
    expected: bool,
) -> None:
    pairs = tuple(
        NearBodies((0, i + 1), 0, (0.0, 0.0, 0.0), 1e-3 * gap_mm, joined_through_others=joined)
        for i, gap_mm in enumerate(gaps_mm)
    )
    x, y, z = (1e-3 * edge_mm for edge_mm in spacing_mm)
    assert only_diagonal_too_long(pairs, (x, y, z)) is expected
    assert not only_diagonal_too_long((), (x, y, z))
    warning = near_bodies_warning(pairs, (x, y, z))
    assert warning is not None
    assert ("a voxel spacing of at most 3.41 mm makes the voxel diagonal" in warning.message) is (
        expected
    )


def test_a_grid_set_by_the_cell_limit_gets_no_advice_about_the_diagonal() -> None:
    pair = NearBodies((0, 1), 0, (0.0, 0.0, 0.0), 0.006)
    warning = near_bodies_warning((pair,), (0.004, 0.004, 0.004), finer_possible=False)
    assert warning is not None
    assert FINER_NOT_POSSIBLE in warning.message
    assert "a voxel spacing of at most" not in warning.message
    assert "if the gaps are meant" not in warning.message


@pytest.mark.parametrize("gap_mm", [0.000123, 0.0999, 0.176, 0.2, 1.0, 1.76, 6.0, 17.6, 999.0])
def test_the_spacing_advised_for_the_diagonal_is_followed_by_no_further_advice(
    gap_mm: float,
) -> None:
    """Also when the gap was written up by half a digit and is 1 % too wide."""
    pair = NearBodies((0, 1), 0, (0.0, 0.0, 0.0), 1e-3 * gap_mm)
    edge_m = 0.8e-3 * gap_mm
    warning = near_bodies_warning((pair,), (edge_m,) * 3)
    assert warning is not None
    found = re.search(r"a voxel spacing of at most ([0-9.]+) mm makes", warning.message)
    assert found is not None
    advised_mm = float(found[1])
    assert 0.97 * gap_mm < math.sqrt(3.0) * advised_mm <= 0.985 * gap_mm * (1.0 + 1e-12)
    followed = near_bodies_warning((pair,), (1e-3 * advised_mm,) * 3)
    assert followed is not None
    assert "distances" not in followed.message
    assert "if the gaps are meant" not in followed.message


def test_the_listed_pairs_can_be_read_from_the_message() -> None:
    pairs = (
        NearBodies((0, 1), 3, (-0.0125, 1.0, -1e-19), 0.000199998),
        NearBodies((0, 2), 0, (12.3456789, 0.0, 0.0000004), 1.23456789e-8),
        NearBodies((0, 3), 0, (0.0, 0.0, 0.0), 0.00198685),
    )
    warning = near_bodies_warning(pairs, (0.001, 0.002, 0.002))
    assert warning is not None
    assert "(now up to 2 mm)" in warning.message
    # The narrowest gap first, each with three digits. The diagonal of 1 x 2 x 2 mm is 3 mm.
    assert read_near_bodies_message(warning.message) == NearBodiesText(
        joined=1,
        kept_apart=2,
        listed=(
            ListedPair("0.0000123", ("12345.679", "0", "0"), joined=False),
            ListedPair("0.2", ("-12.5", "1000", "0"), joined=True),
            ListedPair("1.99", ("0", "0", "0"), joined=False),
        ),
        diagonal_mm="3",
    )
    assert near_bodies_warning((), (0.001, 0.001, 0.001)) is None


@pytest.mark.parametrize("voxel_faces", [0, 5])
def test_a_gap_that_counts_as_contact_says_what_that_means(voxel_faces: int) -> None:
    """Of two pairs only the narrower one, 0.2 mm, is within the 0.26 mm of the facets."""
    pairs = tuple(
        NearBodies((0, body), voxel_faces, (0.0, 0.0, 0.0), gap_m)
        for body, gap_m in ((1, 5e-4), (2, 2e-4))
    )
    warning = near_bodies_warning(pairs, (H, H, H), contact_gap_m=2.6e-4)
    assert warning is not None
    assert (
        "; where a gap is at most 0.26 mm wide, the error of the facets of this model, the modulus "
        "takes it for contact: its surface does not count as cooling surface, but no metal flows "
        "across it; "
    ) in warning.message
    read = read_near_bodies_message(warning.message)
    assert read is not None
    assert read.contact_mm == "0.26"
    # The given gap can be 1 % wider than the true one.
    true_gap = near_bodies_warning(pairs, (H, H, H), contact_gap_m=1.985e-4)
    assert true_gap is not None
    assert "takes it for contact" in true_gap.message
    for width_m in (0.0, 1.9e-4):  # an STL file, and facets finer than both gaps
        plain = near_bodies_warning(pairs, (H, H, H), contact_gap_m=width_m)
        assert plain is not None
        assert "contact" not in plain.message
        read = read_near_bodies_message(plain.message)
        assert read is not None
        assert read.contact_mm is None


def test_the_grid_gives_the_recorded_error_of_the_facets_to_the_warning() -> None:
    """Two cubes of 20 mm, 0.2 mm apart, read from a STEP file with facets that are 0.26 mm off."""
    low, high = (trimesh.creation.box((0.02,) * 3) for _ in range(2))
    high.apply_translation((0.0, 0.0, 0.0202))
    mesh = _mesh(low, high)
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": 2.6e-4},
    )
    for model, noted in ((mesh, False), (mesh.with_import("mm", step), True)):
        (warning,) = (
            warning
            for warning in generate_voxel_grid(model, spacing_m=0.001).warnings
            if warning.quantity == NEAR_BODIES_QUANTITY
        )
        assert ("where a gap is at most 0.26 mm wide" in warning.message) is noted
    assert read_near_bodies_message("another message") is None


def test_a_gap_just_below_a_voxel_edge_is_not_missed() -> None:
    # A voxel is sampled next to its center, 1.24 bands higher in z (32 float32 ulps of the largest
    # coordinate, 1 m: 3.8 um). The faces lie at 1.2 and 0.5 of that shift above two neighboring
    # center planes: both sampled points are solid, and the lower center lies outside its body.
    spacing_m = 0.002
    shift_m = (np.sqrt(5.0) - 1.0) * 32 * 2.0**-23
    top_m, bottom_m = 0.501 + 1.2 * shift_m, 0.503 + 0.5 * shift_m
    mesh = _mesh(_box((0, 0, 0), (0.02, 0.02, top_m)), _box((0, 0, bottom_m), (0.02, 0.02, 1.0)))
    generated = generate_voxel_grid(mesh, spacing_m, thinnest_wall_m=0.01)
    [pair] = _joined(mesh, generated)
    assert pair.voxel_faces == 100
    assert pair.gap_m == pytest.approx(0.002 - 0.7 * shift_m, rel=1e-9)


def test_a_body_of_one_voxel_layer_next_to_a_center_plane_keeps_its_voxels() -> None:
    # The block ends on the center plane z = 9 mm, the layer starts 1.5 um above it: the centers of
    # the layer lie on the block, the sampled points in the layer. The third body makes the box
    # 20 mm high, so that the centers lie at 1, 3, ... 19 mm.
    mesh = _mesh(
        _box((0, 0, 0), (0.5, 0.02, 0.009)),
        _box((0, 0, 0.0090015), (0.5, 0.02, 0.0105)),
        _box((0, 0.03, 0), (0.5, 0.05, 0.02)),
    )
    generated = generate_voxel_grid(mesh, 0.002, thinnest_wall_m=0.01)
    [pair] = _joined(mesh, generated)
    assert (pair.bodies, pair.voxel_faces) == ((0, 1), 2500)
    assert pair.gap_m == pytest.approx(1.5e-6, rel=1e-6)


@pytest.mark.parametrize("subdivisions", [1, 2, 3])
def test_the_gap_is_never_too_small_and_at_most_one_percent_too_large(subdivisions: int) -> None:
    # Two spheres, turned at random; the true gap comes from every pair of triangles.
    rng = np.random.default_rng(subdivisions)
    for gap_m in (0.0005, 0.003, 0.009):
        balls = []
        for radius_m, x_m in ((0.02, 0.0), (0.03, 0.05 + gap_m)):
            ball = trimesh.creation.icosphere(subdivisions=subdivisions, radius=radius_m)
            ball.apply_transform(trimesh.transformations.random_rotation_matrix(rng.random(3)))
            balls.append(ball.apply_translation((x_m, 0.0, 0.0)))
        mesh = _mesh(*balls)
        half = len(mesh.faces) // 2
        exact_m = gap_between_m(mesh.triangles_m[:half], mesh.triangles_m[half:], 0.02)
        assert exact_m * (1 - 1e-12) <= _gap_m(mesh, half) <= exact_m / 0.99


def _slow(mesh: SurfaceMesh, generated: GeneratedVoxelGrid) -> dict[tuple[int, int], int]:
    """Voxel faces between bodies, from the body of every voxel of the solid."""
    grid = generated.grid
    index = np.argwhere(grid.mask)
    centers = np.asarray(grid.origin_m) + (index + 0.5) * np.asarray(grid.spacing_m)
    body: NDArray[np.int64] = np.full(grid.shape, -1, dtype=np.int64)
    body[grid.mask] = separate_bodies(mesh)[nearest_triangle(mesh, centers)]
    faces: dict[tuple[int, int], int] = {}
    for axis in range(3):
        n = grid.shape[axis]
        a, b = body.take(range(n - 1), axis), body.take(range(1, n), axis)
        joined = (a != b) & (a >= 0) & (b >= 0)
        for u, v in zip(a[joined], b[joined], strict=True):
            pair = (int(min(u, v)), int(max(u, v)))
            faces[pair] = faces.get(pair, 0) + 1
    return faces


def test_the_search_finds_what_a_look_at_every_voxel_finds() -> None:
    rng = np.random.default_rng(2190)
    joined = 0
    spacings = [(0.002, 0.002, 0.002)] * 12 + [(0.002, 0.003, 0.0025)] * 6
    for spacing in spacings:
        gap_m = rng.uniform(0.1, 1.2) * 0.002
        shift = rng.uniform(-0.03, 0.03)
        solids = [
            _box((0, 0, 0), (0.03, 0.03, 0.03)),
            _box((0.03 + gap_m, shift, shift), (0.05, shift + 0.03, shift + 0.03)),
            trimesh.creation.icosphere(subdivisions=2, radius=0.01).apply_translation(
                (0.015, 0.015, 0.04 + gap_m)
            ),
        ]
        mesh = _mesh(*solids, rotation=Rotation.random(random_state=rng))
        generated = generate_voxel_grid(mesh, spacing)
        pairs = _joined(mesh, generated)
        assert {pair.bodies: pair.voxel_faces for pair in pairs} == _slow(mesh, generated)
        assert _joined(mesh, generated, parallel=3) == pairs
        joined += len(pairs)
        # A grid with voxel edges below the gap joins nothing.
        if pairs:
            finer = 0.99 * min(pair.gap_m for pair in pairs)
            if finer > 0.0008:
                assert _joined(mesh, generate_voxel_grid(mesh, finer)) == ()
    assert joined > 10


def test_the_nearest_bodies_are_those_of_all_pairs() -> None:
    """Twelve turned boxes, up to half a meter apart, against the measurement of every pair."""
    rng = np.random.default_rng(2681)
    solids = []
    for cell in rng.permutation(27)[:12]:
        solid = _box((-0.02, -0.03, -0.04), (0.02, 0.03, 0.04))
        turned = Rotation.random(random_state=rng).apply(solid.vertices)
        solid.vertices = turned + 0.2 * np.array(np.unravel_index(cell, (3, 3, 3)))
        solids.append(solid)
    mesh = _mesh(*solids)
    label = separate_bodies(mesh)
    assert label.max() == 11
    grid = generate_voxel_grid(mesh, H).grid
    wanted = [({0, 1, 2}, set(range(3, 12))), ({11}, {4, 5}), ({7}, {3})]
    corners_m = mesh.triangles_m
    found = nearest_bodies(mesh, grid, label, wanted)
    for (first, second), pair in zip(wanted, found, strict=True):
        gaps_m = {
            (min(a, b), max(a, b)): gap_between_m(corners_m[label == a], corners_m[label == b], 1.0)
            for a in first
            for b in second
        }
        least_m = min(gaps_m.values())
        assert least_m * (1.0 - 1e-9) <= pair.gap_m <= 1.01 * least_m
        assert gaps_m[pair.bodies] <= 1.01 * least_m
        assert not pair.joined
        # The place lies in the middle of the gap, up to half a voxel diagonal.
        for body in pair.bodies:
            tree = TriangleBvh(mesh.vertices_m, mesh.faces[label == body])
            away_m = float(tree.nearest(np.array([pair.place_m]))[0][0])
            assert away_m <= 0.5 * pair.gap_m + 0.51 * H * 3**0.5
    assert nearest_bodies(mesh, grid, label, []) == ()


def test_the_place_lies_in_the_middle_of_a_gap_that_stays_open() -> None:
    """Two blocks in random places. When the grid keeps them apart, the place lies in the mold, and
    as far from each of them as the middle of the gap, up to half a voxel diagonal."""
    rng = np.random.default_rng(2681)
    apart = 0
    for _ in range(40):
        gap_m = rng.uniform(0.2, 1.6) * H
        low = rng.uniform(-0.2, 0.2, 3)
        high = low + rng.uniform(0.02, 0.05, 3)
        size = rng.uniform(0.02, 0.05, 3)
        axis = int(rng.integers(3))
        start = low + rng.uniform(-0.01, 0.01, 3)
        start[axis] = high[axis] + gap_m
        blocks_m = np.array([(low, high), (start, start + size)])
        mesh = _mesh(*(_box(*block) for block in blocks_m))
        grid = generate_voxel_grid(mesh, H).grid
        label = separate_bodies(mesh)
        (pair,) = near_bodies(mesh, grid, label)
        if pair.joined:
            continue
        apart += 1
        (same,) = nearest_bodies(mesh, grid, label, [({0}, {1})])
        for found in (pair, same):
            assert found.gap_m == pytest.approx(gap_m, rel=0.01)
            place_m = np.array(found.place_m)
            outside_m = np.maximum(blocks_m[:, 0] - place_m, place_m - blocks_m[:, 1])
            away_m = np.linalg.norm(np.maximum(outside_m, 0.0), axis=1)
            assert np.all(away_m > 0.0)
            assert np.all(away_m <= 0.505 * gap_m + 0.501 * H * 3**0.5)
    assert apart > 20


@pytest.mark.parametrize("seed", range(12))
def test_the_nearest_of_several_blocks_is_found_in_any_direction(seed: int) -> None:
    """Six blocks around one, each at a distance of its own along one direction of an axis."""
    rng = np.random.default_rng(seed)
    middle = rng.uniform(-0.2, 0.2, 3)
    half = rng.uniform(0.01, 0.02, 3)
    gaps_m = rng.permutation(np.linspace(0.01, 0.035, 6))
    solids = [_box(middle - half, middle + half)]
    for k, gap_m in enumerate(gaps_m):
        axis, side = k // 2, 1 - 2 * (k % 2)
        center = middle.copy()
        center[axis] += side * (half[axis] + gap_m + 0.005)
        solids.append(_box(center - 0.005, center + 0.005))
    mesh = _mesh(*solids)
    grid = generate_voxel_grid(mesh, H).grid
    (found,) = nearest_bodies(mesh, grid, separate_bodies(mesh), [({0}, set(range(1, 7)))])
    assert found.bodies == (0, int(np.argmin(gaps_m)) + 1)
    assert found.gap_m == pytest.approx(gaps_m.min(), rel=0.01)


def test_the_gap_beside_a_cylinder_is_measured_anywhere_in_space() -> None:
    """A block and a cylinder of long triangles, in random places. The gap is that of all pairs of
    triangles, so no triangle that matters is left out, and the pair is found up to the limit. (Just
    below it, a gap measured up to 1 % too large can lie above it.)"""
    rng = np.random.default_rng(12)
    near = 0
    for _ in range(40):
        low = rng.uniform(0.0, 0.1, 3)
        size = rng.uniform(0.02, 0.05, 3)
        radius_m, height_m = rng.uniform(0.01, 0.02), rng.uniform(0.03, 0.06)
        cylinder = trimesh.creation.cylinder(radius_m, height_m, sections=17)
        axis, side = int(rng.integers(3)), int(rng.choice([-1, 1]))
        center = low + rng.uniform(0.2, 0.8, 3) * size
        reach_m = 0.5 * height_m if axis == 2 else radius_m
        face_m = low[axis] + size[axis] if side > 0 else low[axis]
        center[axis] = face_m + side * (reach_m + rng.uniform(0.02, 2.5) * H)
        mesh = _mesh(_box(low, low + size), cylinder.apply_translation(center))
        label = separate_bodies(mesh)
        exact_m = gap_between_m(mesh.triangles_m[label == 0], mesh.triangles_m[label == 1], 1.0)
        grid = generate_voxel_grid(mesh, H).grid
        limit_m = 2.0 * grid.max_spacing_m
        found = near_bodies(mesh, grid, label)
        if exact_m < 0.99 * limit_m:
            near += 1
            assert len(found) == 1
            assert exact_m * (1.0 - 1e-9) <= found[0].gap_m <= 1.01 * exact_m
        elif exact_m > limit_m:
            assert found == ()
    assert 20 < near < 40
