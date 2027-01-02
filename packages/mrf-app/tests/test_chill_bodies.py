"""The model files of the chills, without a window.

Every size is a test value that is easy to follow, not an engineering value.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app.chill_bodies import (
    ChillModelError,
    ChillModels,
    ChillRefusal,
    _reaches_box,
    build_chill_models,
    chill_file_words,
    is_chill_file_name,
)
from mrfoundry.app.chill_record import BlockChill, Chill, CylinderChill
from mrfoundry.app.chill_solids import chill_geometry
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.riser_bodies import model_file_name
from mrfoundry.cad import shape_from_step_bytes, volume_m3, write_step
from mrfoundry.project import load_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

_BLOCK_M = (0.06, 0.04, 0.04)
_ROUND_M = 0.02
"""The radius of the round casting, which lies along the y axis."""

_PLATE = BlockChill(
    name="plate",
    material_id="iron",
    contact_m=(0.03, 0.02, 0.04),
    out=(0.0, 0.0, 1.0),
    length_m=0.02,
    width_m=0.016,
    thickness_m=0.01,
    turn_rad=0.3,
)
_BAR = CylinderChill(
    name="bar",
    material_id="copper",
    contact_m=(0.0, 0.02, 0.02),
    out=(-2.0, 0.0, 0.0),
    diameter_m=0.012,
    length_m=0.015,
)


def _moved[ChillT: (BlockChill, CylinderChill)](chill: ChillT, **changes: Any) -> ChillT:
    return chill.model_copy(update=changes)


def _project(folder: Path, kind: str, *, is_round: bool = False, x_m: float = 0.06) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    model = folder / f"casting.{kind}"
    if kind == "stl":
        trimesh.creation.box(bounds=[(0, 0, 0), (1000 * x_m, 40, 40)]).export(model)
    elif is_round:
        axis = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 1.0, 0.0))
        write_step(BRepPrimAPI_MakeCylinder(axis, _ROUND_M, 0.06).Solid(), model)
    else:
        write_step(BRepPrimAPI_MakeBox(x_m, *_BLOCK_M[1:]).Solid(), model)
    unit = "mm" if kind == "stl" else None
    result = import_casting_model(model, unit, registry=build_reader_registry())
    path = folder / "casting.mrcast"
    create_project_from_import(result, path)
    return path


def _build(folder: Path, kind: str, *chills: Chill, is_round: bool = False) -> ChillModels:
    path = _project(folder, kind, is_round=is_round)
    model = folder / f"casting.{kind}"
    unit = "mm" if kind == "stl" else None
    mesh = import_casting_model(model, unit, registry=build_reader_registry()).mesh
    return build_chill_models(path, load_project(path), mesh, chills, lambda _stage: None)


def _refused(folder: Path, kind: str, *chills: Chill, is_round: bool = False) -> ChillModelError:
    with pytest.raises(ChillModelError) as caught:
        _build(folder, kind, *chills, is_round=is_round)
    return caught.value


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_a_model_reads_back_as_the_solid_of_its_chill(tmp_path: Path, kind: str) -> None:
    models = _build(tmp_path, kind, _PLATE, _BAR)
    assert models.chills == (_PLATE, _BAR)
    exact: tuple[Chill, ...] = (_PLATE, _BAR)
    for chill, content in zip(exact, models.contents, strict=True):
        read = shape_from_step_bytes(content, source=chill.name)
        exact_m3 = volume_m3(chill_geometry(chill).solid())
        assert volume_m3(read) == pytest.approx(exact_m3, rel=1e-9)


@pytest.mark.parametrize("kind", ["step", "stl"])
@pytest.mark.parametrize(
    "apart",
    [
        _moved(_PLATE, contact_m=(0.03, 0.02, 0.0401)),
        _moved(_BAR, contact_m=(-0.0001, 0.02, 0.02)),
    ],
)
def test_a_chill_with_a_gap_is_refused_with_its_name(
    tmp_path: Path, kind: str, apart: Chill
) -> None:
    good = _moved(_PLATE, name="good", contact_m=(0.03, 0.02, 0.0), out=(0.0, 0.0, -1.0))
    error = _refused(tmp_path, kind, good, apart)
    assert error.refusal is ChillRefusal.APART
    assert error.chills == (apart.name,)


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_a_chill_that_reaches_into_the_metal_is_taken(tmp_path: Path, kind: str) -> None:
    sunk = _moved(_PLATE, contact_m=(0.03, 0.02, 0.035))
    inside = _moved(_BAR, contact_m=(0.045, 0.02, 0.01), length_m=0.005)  # touches no surface
    block = _moved(_PLATE, name="block", contact_m=(0.015, 0.02, 0.01), length_m=0.01)
    assert len(_build(tmp_path, kind, sunk, inside, block).contents) == 3


def test_a_flat_chill_on_a_round_casting_is_taken(tmp_path: Path) -> None:
    """It touches along a line only, and between two edges of the triangles not even them."""
    angle = 1.234
    out = (math.cos(angle), 0.0, math.sin(angle))
    x, y, z = (_ROUND_M * out[0], 0.03, _ROUND_M * out[2])
    flat = _moved(_PLATE, out=out, contact_m=(x, y, z), turn_rad=0.0)
    assert _build(tmp_path, "step", flat, is_round=True).contents
    off = _moved(flat, contact_m=(1.01 * x, y, 1.01 * z))
    (tmp_path / "off").mkdir()
    assert _refused(tmp_path / "off", "step", off, is_round=True).refusal is ChillRefusal.APART


@pytest.mark.parametrize("sunk_m", [0.0, 1e-6, 1e-5])
def test_a_round_bar_on_a_round_casting_is_taken(tmp_path: Path, sunk_m: float) -> None:
    """A boolean operation of OCCT misses the thin part that such a pair has in common."""
    # Of this size: OCCT finds the common part of a bar of 12 mm by 15 mm.
    wide = _moved(_BAR, diameter_m=0.02, length_m=0.01)
    bars = []
    for number, angle in enumerate((0.0, 1.234, 2.5, 4.0)):
        out = (math.cos(angle), 0.0, math.sin(angle))
        at_m = _ROUND_M - sunk_m
        contact_m = (at_m * out[0], 0.03, at_m * out[2])
        bars.append(_moved(wide, name=f"bar {number}", out=out, contact_m=contact_m))
    assert len(_build(tmp_path, "step", *bars, is_round=True).contents) == len(bars)


def test_the_turn_of_a_block_counts_for_its_contact(tmp_path: Path) -> None:
    # Beside the casting: only the length of 20 mm reaches it, not the width of 4 mm.
    beside = _moved(_PLATE, contact_m=(0.065, 0.02, 0.02), width_m=0.004, turn_rad=0.0)
    assert _build(tmp_path, "stl", beside).contents
    (tmp_path / "turned").mkdir()
    turned = _moved(beside, turn_rad=math.pi / 2.0)
    assert _refused(tmp_path / "turned", "stl", turned).refusal is ChillRefusal.APART


@pytest.mark.parametrize(
    ("x_m", "overlaps"), [(0.0201, False), (0.02, False), (0.0199, True), (0.0, True)]
)
def test_only_chills_that_share_a_volume_overlap(
    tmp_path: Path, x_m: float, overlaps: bool
) -> None:
    first = _moved(_PLATE, name="first", turn_rad=0.0, contact_m=(0.02, 0.02, 0.04))
    second = _moved(first, name="second", contact_m=(0.02 + x_m, 0.02, 0.04))
    if overlaps:
        error = _refused(tmp_path, "stl", _BAR, first, second)
        assert error.refusal is ChillRefusal.OVERLAP
        assert error.chills == ("first", "second")
    else:
        assert len(_build(tmp_path, "stl", _BAR, first, second).contents) == 3


def test_a_chill_inside_another_one_overlaps_it(tmp_path: Path) -> None:
    small = _moved(_PLATE, name="small", length_m=0.01, width_m=0.01, thickness_m=0.005)
    for pair in ((small, _PLATE), (_PLATE, small)):
        folder = tmp_path / pair[0].name
        folder.mkdir()
        assert _refused(folder, "stl", *pair).refusal is ChillRefusal.OVERLAP


def test_a_chill_that_cannot_be_built_is_refused_with_its_name(tmp_path: Path) -> None:
    error = _refused(tmp_path, "stl", _BAR, _moved(_PLATE, width_m=1e-9))
    assert error.refusal is ChillRefusal.NOT_BUILT
    assert error.chills == ("plate",)
    assert "width_m" in str(error)


def test_a_project_file_with_another_casting_is_refused(tmp_path: Path) -> None:
    path = _project(tmp_path, "stl")
    held = load_project(path)
    registry = build_reader_registry()
    mesh = import_casting_model(tmp_path / "casting.stl", "mm", registry=registry).mesh
    path.unlink()
    _project(tmp_path, "stl", x_m=0.07)
    with pytest.raises(ProjectReplacedError):
        build_chill_models(path, held, mesh, [_PLATE], lambda _stage: None)


def test_a_triangle_reaches_the_box_only_where_they_share_a_point() -> None:
    half = np.array([1.0, 2.0, 3.0])

    def reaches(*corners: tuple[float, float, float]) -> bool:
        return _reaches_box(np.array([corners], float), half)

    assert reaches((-9, -9, 0), (9, -9, 0), (0, 20, 0))  # through the box, no corner in it
    assert reaches((0, 0, 0), (0.1, 0, 0), (0, 0.1, 0))  # all of it inside
    assert reaches((1, 0, 0), (5, 0, 0), (5, 1, 0))  # a corner on a face
    assert reaches((-9, 0, 0), (9, 0, 0), (9, 0, 0))  # without an area
    assert not reaches((1.01, 0, 0), (5, 0, 0), (5, 1, 0))
    # The bounding boxes meet, but the triangle passes an edge of the box.
    assert not reaches((4, 0, -9), (0, 4, -9), (4, 0, 9))
    assert reaches((2.9, 0, -9), (0, 2.9, -9), (2.9, 0, 9))


def test_a_sampled_triangle_and_the_box_check_agree() -> None:
    rng = np.random.default_rng(7)
    half = np.array([1.0, 0.6, 0.3])
    shares = rng.dirichlet((1.0, 1.0, 1.0), 4000)
    found = 0
    for corners in rng.uniform(-2.0, 2.0, (300, 3, 3)):
        is_hit = bool((np.abs(shares @ corners) <= half).all(axis=1).any())
        found += is_hit
        if is_hit:
            assert _reaches_box(corners[None], half)
        elif _reaches_box(corners[None], half):  # then the samples missed a small part
            assert (np.abs(shares @ corners) <= half + 0.15).all(axis=1).any()
    assert 50 < found < 250


def test_the_file_words_are_safe_and_differ() -> None:
    names = ["chill_1", "boss", "a/b", "a b", "A-B", "chill_boss", "ochładzalnik", "../x\0"]
    words = chill_file_words(names)
    assert words[:4] == ["chill_1", "chill_boss", "chill_a_b", "chill_a_b_2"]
    assert words[4:] == ["chill_A_B_3", "chill_boss_2", "chill_ochładzalnik", "chill____x_"]
    assert len({word.casefold() for word in words}) == len(names)
    assert all(is_chill_file_name(model_file_name("my-inputs", word)) for word in words)


def test_the_file_names_tell_the_chills_from_other_bodies() -> None:
    for file in (
        "chill_1.step",
        "in-chill.step",
        "in-plate.step",
        "in-chill_1.stl",
        "in-chill_.step",
    ):
        assert not is_chill_file_name(file)
