"""The model files of the risers of a list, without a window.

Every size is a test value that is easy to follow, not an engineering value.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import riser_bodies
from mrfoundry.app.input_file_replacement import Unreadable, present_bytes
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import ProjectReplacedError, write_report_bytes
from mrfoundry.app.riser_bodies import (
    ModelsNotWrittenError,
    RiserModelError,
    RiserModels,
    RiserRefusal,
    build_riser_models,
    is_apart,
    write_models,
)
from mrfoundry.cad import make_box_with_cylinder, volume_m3, write_step
from mrfoundry.cad.risers import geometry_from_spec
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import load_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

_BOX_M = (0.1, 0.08, 0.05)
_TOP_M = _BOX_M[2]


def _riser(
    name: str = "top",
    base_m: tuple[float, float, float] = (0.03, 0.04, _TOP_M),
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0),
    d_m: float = 0.02,
    neck: RiserNeck | None = None,
) -> RiserSpec:
    return RiserSpec(
        id=name,
        kind="blind",
        dimensions=RiserDimensions(body_d_m=d_m, body_h_m=0.03, neck=neck),
        placement=RiserPlacement(base_m=base_m, axis=axis),
        sleeve_id=None,
        sources=(),
    )


def _project(folder: Path, kind: str) -> tuple[Path, SurfaceMesh]:
    """A project with a box: from STEP, from STL, or from STEP with a second solid beside it."""
    model = folder / ("box.stl" if kind == "stl" else "box.step")
    if kind == "stl":
        trimesh.creation.box(bounds=[(0, 0, 0), [1000 * x for x in _BOX_M]]).export(model)
    elif kind == "step":
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

        write_step(BRepPrimAPI_MakeBox(*_BOX_M).Solid(), model)
    else:
        from OCP.BRep import BRep_Builder
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt
        from OCP.TopoDS import TopoDS_Compound

        both, builder = TopoDS_Compound(), BRep_Builder()
        builder.MakeCompound(both)
        builder.Add(both, BRepPrimAPI_MakeBox(*_BOX_M).Solid())
        builder.Add(both, BRepPrimAPI_MakeBox(gp_Pnt(0.3, 0, 0), 0.02, 0.02, 0.02).Solid())
        write_step(both, model)
    unit = "mm" if kind == "stl" else None
    result = import_casting_model(model, unit, registry=build_reader_registry())
    path = folder / "box.mrcast"
    create_project_from_import(result, path)
    return path, result.mesh


def _build(folder: Path, kind: str, *specs: RiserSpec) -> RiserModels:
    path, mesh = _project(folder, kind)
    return build_riser_models(path, load_project(path), mesh, specs, lambda _stage: None)


@pytest.mark.parametrize("kind", ["step", "stl", "two solids"])
def test_a_model_reads_back_as_the_solid_of_the_riser(tmp_path: Path, kind: str) -> None:
    necked = _riser("side", (0.07, 0.04, _TOP_M), neck=RiserNeck(d_m=0.01, h_m=0.005))
    models = _build(tmp_path, kind, _riser(), necked)

    assert models.surface_only is (kind != "step")
    for spec, content in zip(models.specs, models.contents, strict=True):
        file = tmp_path / f"{spec.id}.step"
        file.write_bytes(content)
        read = import_casting_model(file, "mm", registry=build_reader_registry())
        assert not read.warnings  # so the unit "mm" of the body is that of the file
        assert read.mesh.is_watertight
        exact_m3 = volume_m3(geometry_from_spec(spec).solid())
        assert read.mesh.volume_m3 == pytest.approx(exact_m3, rel=0.02)  # triangles of a cylinder
        base_m = np.array(spec.placement.base_m)
        assert read.mesh.vertices_m[:, 2].min() == pytest.approx(base_m[2], abs=1e-9)


@pytest.mark.parametrize("kind", ["step", "stl", "two solids"])
def test_a_riser_in_the_air_is_refused_with_its_name(tmp_path: Path, kind: str) -> None:
    above = _riser("above", (0.07, 0.04, _TOP_M + 0.001))
    with pytest.raises(RiserModelError) as raised:
        _build(tmp_path, kind, _riser(), above)
    assert raised.value.refusal is RiserRefusal.APART
    assert raised.value.risers == ("above",)


def test_a_contact_along_a_line_is_refused_only_for_a_solid(tmp_path: Path) -> None:
    lying = _riser("lying", (0.03, 0.04, _TOP_M + 0.01), axis=(1.0, 0.0, 0.0))
    for kind in ("step", "stl"):
        folder = tmp_path / kind
        folder.mkdir()
        if kind == "step":
            with pytest.raises(RiserModelError, match="does not touch") as raised:
                _build(folder, kind, lying)
            assert raised.value.refusal is RiserRefusal.APART
        else:
            assert _build(folder, kind, lying).surface_only  # which the window says


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_two_risers_that_overlap_are_refused_with_their_names(tmp_path: Path, kind: str) -> None:
    risers = _riser("a"), _riser("far", (0.08, 0.04, _TOP_M)), _riser("b", (0.04, 0.04, _TOP_M))
    with pytest.raises(RiserModelError) as raised:
        _build(tmp_path, kind, *risers)
    assert raised.value.refusal is RiserRefusal.OVERLAP
    assert raised.value.risers == ("a", "b")


def test_a_riser_too_small_for_a_solid_is_refused_with_its_name(tmp_path: Path) -> None:
    with pytest.raises(RiserModelError) as raised:
        _build(tmp_path, "stl", _riser(), _riser("tiny", (0.07, 0.04, _TOP_M), d_m=1e-9))
    assert raised.value.refusal is RiserRefusal.NOT_BUILT
    assert raised.value.risers == ("tiny",)


def test_a_project_file_with_another_casting_is_refused(tmp_path: Path) -> None:
    path, mesh = _project(tmp_path, "stl")
    held = load_project(path)
    other = tmp_path / "other"
    other.mkdir()
    path.write_bytes(_project(other, "step")[0].read_bytes())
    with pytest.raises(ProjectReplacedError):
        build_riser_models(path, held, mesh, (_riser(),), lambda _stage: None)


# -- a casting without a solid ---------------------------------------------------------------


def _mesh(shape: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh(np.array(shape.vertices, float), np.array(shape.faces, np.int64))


def _cylinder(
    base_m: tuple[float, float, float], axis: tuple[float, float, float], neck: bool = False
) -> bool:
    box = _mesh(trimesh.creation.box(bounds=[(0, 0, 0), _BOX_M]))
    spec = _riser("r", base_m, axis, neck=RiserNeck(d_m=0.004, h_m=0.01) if neck else None)
    return is_apart(box, geometry_from_spec(spec))


def test_what_is_certainly_apart_from_a_surface() -> None:
    up, side = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
    assert not _cylinder((0.05, 0.04, _TOP_M), up)  # stands on the box
    assert not _cylinder((0.05, 0.04, _TOP_M + 1e-9), up)  # within the tolerance
    assert _cylinder((0.05, 0.04, _TOP_M + 1e-4), up)
    assert not _cylinder((0.05, 0.04, 0.01), up)  # wholly inside the metal, by 10 mm
    assert not _cylinder((_BOX_M[0], 0.04, 0.02), side)
    assert _cylinder((_BOX_M[0] + 1e-4, 0.04, 0.02), side)
    assert _cylinder((_BOX_M[0] + 0.0101, 0.04, 0.0), up)  # beside it: the radius is 10 mm
    assert not _cylinder((_BOX_M[0] + 0.0099, 0.04, 0.0), up)  # the side cuts in


def test_the_neck_and_the_body_count_apart() -> None:
    up = (0.0, 0.0, 1.0)
    beside_m = _BOX_M[0] + 0.005  # between the radius of the neck, 2 mm, and of the body, 10 mm
    assert _cylinder((beside_m, 0.04, _TOP_M - 0.009), up, neck=True)  # the body begins above
    assert not _cylinder((beside_m, 0.04, _TOP_M - 0.011), up, neck=True)
    # Only the side of the neck cuts in: its base is beside the box, and the body begins above.
    assert not _cylinder((_BOX_M[0] + 0.001, 0.04, _TOP_M - 0.005), up, neck=True)


def test_the_surface_test_agrees_with_points_on_the_triangles() -> None:
    """Random triangles and one cylinder: sampled points that are in it are found, and no other."""
    random = np.random.default_rng(3)
    radius, low, high = 0.5, 0.0, 1.0
    shares = np.array([(i, j, 60 - i - j) for i in range(61) for j in range(61 - i)]) / 60
    found = 0
    for _ in range(1500):
        corners = random.uniform(-1.6, 2.0, (1, 3, 3))
        points = shares @ corners[0]
        outside = np.maximum(
            np.hypot(points[:, 0], points[:, 1]) - radius,
            np.maximum(low - points[:, 2], points[:, 2] - high),
        ).min()
        reaches = riser_bodies._reaches_cylinder(corners, radius, low, high)
        step = max(np.linalg.norm(corners[0][i] - corners[0][i - 1]) for i in range(3)) / 60
        if outside <= 0.0:
            assert reaches
            found += 1
        elif outside > step:  # no point of the triangle is farther from a sample than that
            assert not reaches
    assert 300 < found < 1200


def test_triangles_with_a_corner_or_an_edge_on_an_end_of_the_cylinder() -> None:
    def reaches(*corners: tuple[float, float, float]) -> bool:
        return riser_bodies._reaches_cylinder(np.array([corners], float), 1.0, 0.0, 1.0)

    assert reaches((-9, -9, 1), (9, -9, 1), (0, 9, 1))  # lies on the upper end, around the axis
    assert not reaches((-9, -9, 1.1), (9, -9, 1.1), (0, 9, 1.1))
    assert reaches((0, 0, 1), (5, 0, 3), (0, 5, 3))  # one corner
    assert reaches((-5, 0, 1), (5, 0, 1), (0, 0, 9))  # one edge
    assert not reaches((-5, 2, 1), (5, 2, 1), (0, 2, 9))
    assert reaches((-5, 0.9, -5), (5, 0.9, -5), (0, 0.9, 5))  # only the middle is in it
    assert not reaches((-5, 1.1, -5), (5, 1.1, -5), (0, 1.1, 5))


def test_a_riser_on_the_side_of_a_round_casting() -> None:
    casting = trimesh.creation.cylinder(radius=0.05, height=0.1, sections=64)
    gap_m = 0.05 * (1 - math.cos(math.pi / 64))  # between the circle and the middle of a side
    mesh = _mesh(casting)
    angle = math.pi / 64
    out = (math.cos(angle), math.sin(angle), 0.0)
    for distance_m, apart in ((0.05 - gap_m, False), (0.05, True)):
        x, y, z = (distance_m * part for part in out)
        assert is_apart(mesh, geometry_from_spec(_riser("r", (x, y, z), out))) is apart


# -- writing ---------------------------------------------------------------------------------


def test_the_files_are_written_and_one_that_has_the_content_is_left_alone(tmp_path: Path) -> None:
    new, old, same = (tmp_path / name for name in ("new", "old", "same"))
    old.write_bytes(b"before")
    same.write_bytes(b"3")
    inode = same.stat().st_ino
    files = {new: b"1", old: b"2", same: b"3"}
    assert write_models(files, {path: present_bytes(path) for path in files}) == (new, old)
    assert [path.read_bytes() for path in files] == [b"1", b"2", b"3"]
    assert same.stat().st_ino == inode


def test_a_file_that_cannot_be_written_puts_the_others_back(tmp_path: Path) -> None:
    new, old, bad = tmp_path / "new", tmp_path / "old", tmp_path / "bad"
    old.write_bytes(b"before")
    bad.mkdir()
    files = {new: b"1", old: b"2", bad: b"3"}
    with pytest.raises(ModelsNotWrittenError) as raised:
        write_models(files, {path: present_bytes(path) for path in files})
    assert raised.value.path == bad
    assert raised.value.changed == ()
    assert not new.exists()
    assert old.read_bytes() == b"before"
    assert sorted(tmp_path.iterdir()) == [bad, old]


def test_a_file_that_cannot_be_put_back_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, bad = tmp_path / "old", tmp_path / "bad"
    old.write_bytes(b"before")
    write = write_report_bytes

    def fail(path: Path, content: bytes, *, error_prefix: str) -> None:
        if path == bad or content == b"before":
            raise OSError(28, "No space left on device")
        write(path, content, error_prefix=error_prefix)

    monkeypatch.setattr(riser_bodies, "write_report_bytes", fail)
    with pytest.raises(ModelsNotWrittenError, match="No space left") as raised:
        write_models({old: b"2", bad: b"3"}, {old: b"before", bad: None})
    assert raised.value.changed == (old,)


def test_nothing_is_written_beside_a_file_that_cannot_be_read(tmp_path: Path) -> None:
    new, locked = tmp_path / "new", tmp_path / "locked"
    with pytest.raises(ModelsNotWrittenError, match="Permission denied"):
        write_models(
            {new: b"1", locked: b"2"}, {new: None, locked: Unreadable("Permission denied")}
        )
    assert not new.exists()


def test_the_box_of_the_demo_takes_a_riser(tmp_path: Path) -> None:
    """A casting that is one solid with a round part, as a STEP model of a user."""
    model = tmp_path / "demo.step"
    write_step(make_box_with_cylinder(), model)
    result = import_casting_model(model, None, registry=build_reader_registry())
    path = tmp_path / "demo.mrcast"
    create_project_from_import(result, path)
    on_the_cylinder = _riser("r", (0.05, 0.04, 0.09))
    models = build_riser_models(
        path, load_project(path), result.mesh, (on_the_cylinder,), lambda _stage: None
    )
    assert not models.surface_only
