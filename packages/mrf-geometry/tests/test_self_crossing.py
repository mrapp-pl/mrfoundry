"""Tests of closed shells whose surface runs through itself (issue #2519).

The overlaps are worked out by hand: arms of a bar with a square section that cross at a right
angle share a cube with the edge length of the section.
"""

import itertools
import tracemalloc
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path as FilePath
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
    self_crossing,
    t0,
)
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.geometry.self_crossing import SelfCrossing, crossed_shells, find_self_crossings
from mrfoundry.geometry.shells import find_shells, on_material_boundary
from mrfoundry.project import ProvenanceStep

BAR_M = 0.02
CUBE_M3 = BAR_M**3
VOLUME_RTOL = 0.03
"""Error of a volume found by the rays. A numerical tolerance, not a physical constant."""

Path = Sequence[tuple[float, float]]
LOOP: Path = ((0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (0.1, 0.1))


def _bar(path: Path, section_m: float = BAR_M, *, twisted: bool = False) -> SurfaceMesh:
    """A square bar along a path in the xy plane, with mitered corners, as one closed shell.

    ``twisted`` turns the last end by half a turn, so that the last arm is turned inside out
    behind the place where its sides cross.
    """
    points = np.array([(*point, 0.0) for point in path])
    steps = np.diff(points, axis=0)
    steps /= np.linalg.norm(steps, axis=1)[:, None]
    up = np.array([0.0, 0.0, 1.0])
    sides = np.cross(up, steps)
    rings = []
    for k, point in enumerate(points):
        before, after = sides[max(k - 1, 0)], sides[min(k, len(sides) - 1)]
        side = (before + after) / (1.0 + before @ after)
        if twisted and k == len(points) - 1:
            side = -side
        corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
        rings.append([point + section_m / 2 * (x * side + z * up) for x, z in corners])
    count = len(rings)
    faces = [(0, 2, 1), (0, 3, 2)]
    for k in range(4 * (count - 1)):
        near, far = k, k + 1 if k % 4 < 3 else k - 3
        faces += [(near, far, far + 4), (near, far + 4, near + 4)]
    last = 4 * (count - 1)
    faces += [(last, last + 1, last + 2), (last, last + 2, last + 3)]
    mesh = SurfaceMesh.from_arrays(np.array(rings).reshape(-1, 3), np.array(faces))
    if mesh.volume_m3 < 0.0:
        mesh = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1])
    assert mesh.is_watertight
    assert len(find_shells(mesh).shells) == 1
    return mesh


def _crossings(mesh: SurfaceMesh) -> tuple[SelfCrossing, ...]:
    return find_self_crossings(mesh, find_shells(mesh))


def _codes(mesh: SurfaceMesh) -> list[ImportWarningCode]:
    return [warning.code for warning in check_surface_mesh(mesh, source_unit="mm")]


def _joined(*meshes: SurfaceMesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(mesh.vertices_m) for mesh in meshes[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh in meshes]),
        np.concatenate([mesh.faces + n for mesh, n in zip(meshes, offsets, strict=True)]),
    )


def _moved(mesh: SurfaceMesh, rotation: NDArray[np.float64], shift_m: float) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m @ rotation.T + shift_m, mesh.faces)


CROSSED = _bar((*LOOP, (0.1, -0.08)))


def test_a_bar_that_passes_through_itself_is_reported_with_the_overlap() -> None:
    # 580 mm along the middle line, of which the crossing takes one cube twice.
    assert CROSSED.volume_m3 == pytest.approx(0.58 * BAR_M**2, rel=1e-9)
    (crossing,) = _crossings(CROSSED)
    assert crossing.shell == 0
    assert crossing.repeated_volume_m3 == pytest.approx(CUBE_M3, rel=VOLUME_RTOL)
    assert crossing.inside_out_volume_m3 == 0.0
    assert crossing.wrong_volume_m3 == crossing.repeated_volume_m3


def test_the_import_names_the_crossing_and_the_volume_is_withheld() -> None:
    (warning,) = check_surface_mesh(CROSSED, source_unit="mm")
    assert warning.code is ImportWarningCode.SELF_CROSSING
    assert warning.code in VOLUME_UNRELIABLE_CODES
    assert warning.message.startswith("the surface runs through itself; ")
    assert "(0.000232 m3) counts about 8e-06 m3 more than once;" in warning.message
    assert "into one solid in CAD" in warning.message
    # The analysis takes the metal there once.
    assert "modulus" not in warning.message
    assert "merge the bodies" not in warning.message


@pytest.mark.parametrize("twisted", [False, True], ids=["crossed", "inside_out"])
def test_a_turned_triangle_does_not_hide_the_crossing(tmp_path: FilePath, twisted: bool) -> None:
    """The reader turns the triangle back first, so the crossing can be checked."""
    clean = _bar((*LOOP, (0.1, -0.08)), twisted=twisted)
    triangles = np.array(clean.faces)
    triangles[7] = triangles[7, ::-1]
    path = tmp_path / "bar.stl"
    trimesh.Trimesh(clean.vertices_m, triangles, process=False).export(path)

    read = StlReader().read(path, "m")

    assert [warning.code for warning in read.warnings] == [
        ImportWarningCode.TRIANGLES_TURNED,
        ImportWarningCode.SELF_CROSSING,
    ]
    assert read.mesh.volume_m3 == pytest.approx(clean.volume_m3, rel=1e-6)


@pytest.mark.parametrize("end_m", [0.02, 0.01], ids=["apart", "touching"])
def test_a_bar_that_ends_before_or_on_its_first_arm_is_sound(end_m: float) -> None:
    mesh = _bar((*LOOP, (0.1, end_m)))
    assert _crossings(mesh) == ()
    assert _codes(mesh) == []


def test_the_direction_of_the_bar_does_not_matter() -> None:
    rng = np.random.default_rng(2519)
    for _ in range(5):
        rotation, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        mesh = _moved(CROSSED, rotation * np.linalg.det(rotation), 0.3)
        (crossing,) = _crossings(mesh)
        assert crossing.repeated_volume_m3 == pytest.approx(CUBE_M3, rel=VOLUME_RTOL)


def test_an_inverted_bar_has_the_same_crossing() -> None:
    mesh = SurfaceMesh.from_arrays(CROSSED.vertices_m, CROSSED.faces[:, ::-1])
    (crossing,) = _crossings(mesh)
    assert crossing.repeated_volume_m3 == pytest.approx(CUBE_M3, rel=VOLUME_RTOL)
    assert _codes(mesh) == [ImportWarningCode.INVERTED, ImportWarningCode.SELF_CROSSING]


def test_a_place_enclosed_three_times_counts_twice_too_often() -> None:
    # The last arm runs along the first from x = -0.1 to 0.05 m, and the fourth one crosses both
    # at x = 0, where the place is enclosed three times.
    path = (
        *((-0.1, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1), (0.0, -0.1)),
        *((-0.2, -0.1), (-0.2, 0.0), (0.05, 0.0)),
    )
    (crossing,) = _crossings(_bar(path))
    assert crossing.repeated_volume_m3 == pytest.approx(0.15 * BAR_M**2 + CUBE_M3, rel=VOLUME_RTOL)


def test_an_end_that_is_turned_inside_out_is_reported() -> None:
    # The sides of the last arm cross in the middle of its length: behind that it is inside out.
    mesh = _bar(((0.0, 0.0), (0.1, 0.0), (0.2, 0.0)), twisted=True)
    (crossing,) = _crossings(mesh)
    assert crossing.inside_out_volume_m3 > 0.1 * mesh.volume_m3
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert warning.code is ImportWarningCode.SELF_CROSSING
    assert "subtracts about" in warning.message
    assert "which the analysis leaves out, so the modulus is wrong there;" in warning.message
    assert "more than once" not in warning.message


def _serpentine(arms: int, end_y_m: float) -> SurfaceMesh:
    """A bar in arms of 1 m, 40 mm apart, whose last end turns back to ``end_y_m``."""
    pitch_m = 2 * BAR_M
    path: list[tuple[float, float]] = []
    for k in range(arms):
        ends = ((0.0, k * pitch_m), (1.0, k * pitch_m))
        path += ends if k % 2 == 0 else ends[::-1]
    # Around the end of the last arm and back through it.
    _, y = path.pop()
    return _bar((*path, (0.5, y), (0.5, end_y_m)))


def test_a_thick_crossing_is_reported_whatever_its_share_of_the_volume() -> None:
    # One cube of a bar 1200 times as long as thick, but the modulus is wrong around it.
    arms = 24
    top_m = (arms - 1) * 2 * BAR_M
    sound, crossed = (_serpentine(arms, top_m - gap_m) for gap_m in (0.019, 0.06))
    assert _crossings(sound) == ()
    (crossing,) = _crossings(crossed)
    assert crossing.wrong_volume_m3 < self_crossing.MIN_VOLUME_SHARE * crossed.volume_m3
    assert crossing.repeated_volume_m3 == pytest.approx(CUBE_M3, rel=0.2)


def test_a_thin_crossing_is_reported_from_its_share_of_the_volume() -> None:
    # The last arm runs along the first over 20 mm, sunk into it by 0.1 mm or 2 mm: both are
    # thinner than 0.5 % of the diagonal.
    for sunk_m, reported in ((0.0001, False), (0.002, True)):
        mesh = _bar(
            (
                (0.0, 0.0),
                (0.6, 0.0),
                (0.6, 0.1),
                (-0.1, 0.1),
                (-0.1, 0.02 - sunk_m),
                (0.02, 0.02 - sunk_m),
            )
        )
        share = BAR_M * BAR_M * sunk_m / mesh.volume_m3
        assert (share > self_crossing.MIN_VOLUME_SHARE) == reported
        assert (len(_crossings(mesh)) == 1) == reported


def test_a_self_crossing_body_that_overlaps_another_gives_both_warnings() -> None:
    block = trimesh.creation.box(bounds=[[-0.05, -0.05, -0.05], [0.03, 0.05, 0.05]])
    mesh = _joined(CROSSED, SurfaceMesh.from_arrays(block.vertices, block.faces))
    assert _codes(mesh) == [ImportWarningCode.SELF_CROSSING, ImportWarningCode.OVERLAPPING_SHELLS]
    message = check_surface_mesh(mesh, source_unit="mm")[0].message
    assert message.startswith("1 of the 2 closed shells of the surface run")


def test_the_result_does_not_depend_on_the_size_of_the_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (whole,) = _crossings(CROSSED)
    monkeypatch.setattr(self_crossing, "_BLOCK_HITS", 500)
    (blocks,) = _crossings(CROSSED)
    assert blocks.repeated_volume_m3 == pytest.approx(whole.repeated_volume_m3, rel=1e-12)


def _tube(outer_m: float, wall_m: float, sides: tuple[int, int]) -> SurfaceMesh:
    """A tube whose outer and inner walls have facets that do not match."""
    height_m = 0.2
    rings = []
    for radius, count, turn in ((outer_m, sides[0], 0.0), (outer_m - wall_m, sides[1], 0.01)):
        angle = 2 * np.pi * np.arange(count) / count + turn
        rings.append(np.stack([radius * np.cos(angle), radius * np.sin(angle)], axis=1))
    a, b = sides
    vertices = np.vstack(
        [np.column_stack([ring, np.full(len(ring), z)]) for ring in rings for z in (0.0, height_m)]
    )
    faces: list[tuple[int, ...]] = []
    for start, count, step in ((0, a, 1), (2 * a, b, -1)):
        for k in range(count):
            lower, following = (start + k, start + (k + 1) % count)[::step]
            faces += [
                (lower, following, following + count),
                (lower, following + count, lower + count),
            ]
    i = j = 0
    while i < a or j < b:
        # The end faces, zipped by the angle.
        if j == b or (i < a and (i + 1) / a <= (j + 1) / b + 0.01 / (2 * np.pi)):
            top = (a + i % a, a + (i + 1) % a, 2 * a + b + j % b)
            i += 1
        else:
            top = (2 * a + b + (j + 1) % b, 2 * a + b + j % b, a + i % a)
            j += 1
        faces.append(top)
        faces.append(tuple(v - (a if v < 2 * a else b) for v in top[::-1]))
    return SurfaceMesh.from_arrays(vertices, np.array(faces))


def test_facets_that_barely_cut_through_a_thin_wall_give_no_warning() -> None:
    # The chords of 24 sides lie up to 0.86 mm inside a circle of 100 mm.
    sound, cut = _tube(0.1, 0.003, (24, 25)), _tube(0.1, 0.0008, (24, 25))
    for mesh in (sound, cut):
        assert mesh.is_watertight
        assert _codes(mesh) == []
    # The second one does cut through itself, by less than is worth a warning.
    found = [
        self_crossing._count_along(mesh.vertices_m, mesh.faces, find_shells(mesh), 0, np.zeros(1))
        for mesh in (sound, cut)
    ]
    assert found[0].wrong[0] == 0.0
    assert 0.0 < found[1].wrong[0] < 1e-3 * cut.volume_m3


def test_a_crossing_thinner_than_the_deflection_is_not_reported() -> None:
    # Sunk into the first arm by 1 mm: a real crossing, or facets off by as much.
    mesh = _bar(((0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (-0.1, 0.1), (-0.1, 0.019), (0.15, 0.019)))
    structure = find_shells(mesh)
    assert len(find_self_crossings(mesh, structure)) == 1
    assert len(find_self_crossings(mesh, structure, deflection_m=0.0009)) == 1
    assert find_self_crossings(mesh, structure, deflection_m=0.003) == ()
    assert check_surface_mesh(mesh, source_unit="mm", deflection_m=0.003) == []


@pytest.mark.parametrize("sunk_m", [0.0001, 0.0005])
def test_a_thin_crossing_does_not_hide_a_thick_one(sunk_m: float) -> None:
    # The fifth arm grazes the first one over 0.8 m, then the tail passes right through it.
    graze = BAR_M - sunk_m
    start: Path = ((0.0, 0.0), (1.0, 0.0), (1.0, 0.1), (-0.1, 0.1), (-0.1, graze), (0.8, graze))
    mesh = _bar((*start, (0.8, 0.06), (0.9, 0.06), (0.9, -0.06)))
    deflection_m = 1e-3 * mesh.diagonal_m
    (crossing,) = find_self_crossings(mesh, find_shells(mesh), deflection_m=deflection_m)
    assert crossing.repeated_volume_m3 > (1.0 - VOLUME_RTOL) * CUBE_M3
    # The graze alone could be facets.
    alone = _bar(start)
    assert find_self_crossings(alone, find_shells(alone), deflection_m=deflection_m) == ()


def test_the_deflection_of_the_import_is_used_later() -> None:
    mesh = _bar(((0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (-0.1, 0.1), (-0.1, 0.019), (0.15, 0.019)))
    cases: list[tuple[dict[str, str | int | float | bool | None], list[ImportWarningCode]]] = [
        ({"reader_linear_deflection_m": 0.003}, []),
        ({}, [ImportWarningCode.SELF_CROSSING]),
    ]
    for parameters, codes in cases:
        step = ProvenanceStep(
            name="import", timestamp=datetime(2026, 1, 1, tzinfo=UTC), parameters=parameters
        )
        assert _codes(mesh.with_import("mm", step)) == codes


def test_many_walls_behind_each_other_stay_within_the_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A comb of 200 plates: every ray goes through many of them.
    teeth = [(0.0, -0.01), (0.3, -0.01), (0.3, 0.0)]
    for k in range(199, -1, -1):
        x = 0.0015 * k
        teeth += [(x + 0.0007, 0.0), (x + 0.0007, 0.3), (x, 0.3), (x, 0.0)]
    comb = trimesh.creation.extrude_triangulation(*_comb_section(np.array(teeth)), height=0.3)
    mesh = SurfaceMesh.from_arrays(comb.vertices, comb.faces)
    blocks: list[int] = []
    real = self_crossing._measure

    def counting(ray: NDArray[np.int64], *rest: Any) -> NDArray[np.float64]:
        blocks.append(len(ray))
        return real(ray, *rest)

    monkeypatch.setattr(self_crossing, "_measure", counting)
    monkeypatch.setattr(self_crossing, "MAX_HITS", 2**21)
    assert _crossings(mesh) == ()
    assert len(blocks) > 1
    assert max(blocks) < 1.2 * self_crossing._BLOCK_HITS
    assert 0.5 * 2**21 < sum(blocks) < 1.2 * 2**21


def _comb_section(outline: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """The corners and triangles of the section of a comb: its base, then the teeth."""
    count = len(outline)
    faces = []
    base = [2]
    for k in range(3, count, 4):
        faces += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
        base += [k, k + 3]
    faces += [(1, p, q) for p, q in itertools.pairwise(base)]
    # The last tooth ends in the corner above the first corner of the base.
    faces.append((0, 1, base[-1]))
    return outline, np.array(faces)


def test_a_void_that_runs_through_itself_is_subtracted_twice() -> None:
    block = trimesh.creation.box(bounds=[[-0.2, -0.3, -0.05], [0.4, 0.3, 0.05]])
    void = SurfaceMesh.from_arrays(CROSSED.vertices_m, CROSSED.faces[:, ::-1])
    mesh = _joined(SurfaceMesh.from_arrays(block.vertices, block.faces), void)
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert warning.code is ImportWarningCode.SELF_CROSSING
    assert "of a void more than once" in warning.message
    assert "counts about" not in warning.message


def test_an_end_of_a_void_that_is_turned_inside_out_is_added() -> None:
    block = trimesh.creation.box(bounds=[[-0.05, -0.05, -0.05], [0.35, 0.05, 0.05]])
    twisted = _bar(((0.0, 0.0), (0.1, 0.0), (0.3, 0.0)), twisted=True)
    void = SurfaceMesh.from_arrays(twisted.vertices_m, twisted.faces[:, ::-1])
    mesh = _joined(SurfaceMesh.from_arrays(block.vertices, block.faces), void)
    # By hand: 60 cm3 of the void are the right way round, the last 20 cm3 are not.
    assert mesh.volume_m3 == pytest.approx(0.004 - 6e-5 + 2e-5)
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert "adds about 2e-05 m3 where a void is turned inside out" in warning.message
    assert "leaves out" not in warning.message


@pytest.mark.parametrize("count", [2, 5])
def test_bodies_with_edges_in_common_are_not_taken_for_a_crossing(
    count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Boxes that stand on each other share the edges of the contact face.
    boxes = [
        trimesh.creation.box(bounds=[[0.0, 0.0, 0.05 * k], [0.05, 0.05, 0.05 * (k + 1)]])
        for k in range(count)
    ]
    mesh, separated = separate_touching_bodies(
        _joined(*(SurfaceMesh.from_arrays(box.vertices, box.faces) for box in boxes))
    )
    assert separated > 0
    assert _codes(mesh) == []
    # Boxes need no rays, which must not take them for a crossing either.
    monkeypatch.setattr(self_crossing, "_all_seen_from_inside", lambda *_: False)
    assert _crossings(mesh) == ()


@pytest.mark.parametrize("sections", [500, 4000])
def test_long_narrow_triangles_cost_as_much_as_their_area(sections: int) -> None:
    # Their bounding boxes hold most of the rays each. The rays tested have to stay near those
    # that hit: two per ray of the grid here, whatever the number of triangles.
    cylinder = trimesh.creation.cylinder(radius=0.05, height=0.12, sections=sections)
    mesh = SurfaceMesh.from_arrays(cylinder.vertices, cylinder.faces)
    tested = 0
    real = self_crossing._span

    def counting(
        corners: NDArray[np.float64], *rows: NDArray[np.int64]
    ) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
        nonlocal tested
        row, start, stop = rows
        first, last = real(corners, row, start, stop)
        tested += int(np.maximum(last - first + 1, 0).sum())
        return first, last

    with pytest.MonkeyPatch.context() as patch:
        # A cylinder needs no rays; here they are what is tested.
        patch.setattr(self_crossing, "_all_seen_from_inside", lambda *_: False)
        patch.setattr(self_crossing, "_span", counting)
        assert _crossings(mesh) == ()
    assert 0.5 * self_crossing.RAYS < tested < 2.1 * self_crossing.RAYS


def test_a_flat_closed_shell_has_no_crossing() -> None:
    corners = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0]])
    assert _crossings(SurfaceMesh.from_arrays(corners, np.array([[0, 1, 2], [0, 2, 1]]))) == ()


@pytest.mark.parametrize("count", [20, 300])
def test_small_bodies_do_not_take_the_rays_of_the_casting(count: int) -> None:
    sphere = trimesh.creation.icosphere(subdivisions=1, radius=0.005)
    spheres = [
        SurfaceMesh.from_arrays(sphere.vertices + np.array([0.012 * k, 1.0, 0.0]), sphere.faces)
        for k in range(count)
    ]
    thin = _bar((*LOOP, (0.1, -0.08)), BAR_M / 2)
    rng = np.random.default_rng(1)
    for _ in range(3):
        rotation, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        mesh = _moved(_joined(*spheres, thin), rotation * np.linalg.det(rotation), 0.0)
        (crossing,) = _crossings(mesh)
        assert crossing.shell == count
        assert crossing.repeated_volume_m3 == pytest.approx(CUBE_M3 / 8, rel=0.1)


def test_the_faces_inside_the_metal_are_not_on_its_boundary() -> None:
    structure = find_shells(CROSSED)
    flags = crossed_shells(CROSSED, structure)
    assert flags.tolist() == [True]
    # On a side of the last arm, inside the first one, and on the same side outside of it.
    points = np.array([[0.11, 0.0, 0.001], [0.11, -0.05, 0.001]])
    corners = CROSSED.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    side = np.flatnonzero(
        (np.abs(corners[:, :, 0] - 0.11) < 1e-9).all(axis=1)
        & (corners[:, :, 1].min(axis=1) < -0.07)
        & (normals[:, 0] > 0.0)
    )
    faces = np.full(2, side[0])
    on_boundary = on_material_boundary(CROSSED, structure, points, faces, self_crossing=flags)
    assert on_boundary.tolist() == [False, True]
    # Without the flags a single shell is not tested.
    assert on_material_boundary(CROSSED, structure, points, faces).all()


def test_a_surface_that_is_not_oriented_has_no_crossed_shells() -> None:
    faces = CROSSED.faces.copy()
    faces[0] = faces[0, ::-1]
    mesh = SurfaceMesh.from_arrays(CROSSED.vertices_m, faces)
    assert not crossed_shells(mesh, find_shells(mesh)).any()


def test_a_small_mesh_takes_little_memory() -> None:
    structure = find_shells(CROSSED)
    tracemalloc.start()
    try:
        find_self_crossings(CROSSED, structure)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2_000_000  # it was 18 MB, more than the modulus takes for a small grid


def _ball_drawn_twice_round() -> SurfaceMesh:
    """One closed shell around the same ball twice, as if it were wound up around the z axis.
    Every triangle faces outwards."""
    ball = trimesh.creation.uv_sphere(radius=0.05, count=[8, 24])
    x, y, z = np.asarray(ball.vertices).T
    angle, across = 2.0 * np.arctan2(y, x), np.hypot(x, y)
    vertices = np.column_stack([across * np.cos(angle), across * np.sin(angle), z])
    return SurfaceMesh.from_arrays(vertices, ball.faces, merge_vertices=False)


def _turned_box(center_m: tuple[float, float, float]) -> SurfaceMesh:
    box = trimesh.creation.box((0.03, 0.02, 0.01))
    box.apply_transform(trimesh.transformations.random_rotation_matrix(np.array([0.1, 0.6, 0.3])))
    return SurfaceMesh.from_arrays(box.vertices + np.array(center_m), box.faces)


def _inside_out(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1])


BOX = _turned_box((0.3, 0.1, 0.2))
CYLINDER = t0.cylinder(0.05, 0.2).mesh
NO_RAYS = {
    "box": BOX,
    "cylinder": CYLINDER,
    "inverted": _inside_out(CYLINDER),
    "two bodies": _joined(BOX, CYLINDER),
    "cavity": _joined(CYLINDER, _inside_out(_turned_box((0.0, 0.0, 0.0)))),
}


@pytest.mark.parametrize("mesh", NO_RAYS.values(), ids=NO_RAYS.keys())
def test_shells_seen_whole_from_inside_need_no_rays(
    mesh: SurfaceMesh, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(self_crossing, "_all_seen_from_inside", lambda *_: False)
        assert _crossings(mesh) == ()
    monkeypatch.setattr(self_crossing, "_count_along", None)
    assert _crossings(mesh) == ()


@pytest.mark.parametrize("beside", [None, BOX], ids=["alone", "beside a box"])
@pytest.mark.parametrize("inverted", [False, True])
def test_a_shell_twice_around_its_metal_is_found_although_it_faces_outwards(
    beside: SurfaceMesh | None, inverted: bool
) -> None:
    mesh = _ball_drawn_twice_round()
    once_m3 = 0.5 * abs(mesh.volume_m3)
    if inverted:
        mesh = _inside_out(mesh)
    (crossing,) = _crossings(mesh if beside is None else _joined(beside, mesh))
    assert crossing.shell == (0 if beside is None else 1)
    assert crossing.repeated_volume_m3 == pytest.approx(once_m3, rel=0.02)


@pytest.mark.parametrize("turns", [1.1, 1.2])
def test_an_open_sheet_that_overlaps_itself_is_no_shell_seen_whole(turns: float) -> None:
    # A wall around the z axis, open at both ends, whose radius grows with the angle. All of it
    # faces outwards and it fills the view about once, but the overlap counts twice.
    around, up = np.meshgrid(
        np.linspace(0.0, 2.0 * np.pi * turns, 60),
        np.linspace(0.02, np.pi - 0.02, 24),
        indexing="ij",
    )
    radius_m = 0.05 * (1.0 + 0.3 * around / (2.0 * np.pi))
    corners = np.stack(
        [
            radius_m * np.sin(up) * np.cos(around),
            radius_m * np.sin(up) * np.sin(around),
            0.05 * np.cos(up),
        ],
        axis=2,
    )
    low = (np.arange(59)[:, None] * 24 + np.arange(23)).reshape(-1)
    faces = np.concatenate(
        [np.stack([low, low + 1, low + 25], axis=1), np.stack([low, low + 25, low + 24], axis=1)]
    )
    mesh = SurfaceMesh.from_arrays(corners.reshape(-1, 3), faces)
    assert not mesh.is_watertight
    assert len(_crossings(mesh)) == 1
