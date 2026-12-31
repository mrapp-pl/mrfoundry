"""The model files of the parts of a gating system, without a window.

Every size is a test value that is easy to follow, not an engineering value.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import trimesh

from mrfoundry.app.gating_bodies import (
    GatingModelError,
    GatingModels,
    GatingRefusal,
    build_gating_models,
    is_gating_file_name,
)
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingParts,
    IngatePart,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.riser_bodies import is_riser_file_name, model_file_name
from mrfoundry.cad import (
    IngateGeometry,
    RunnerGeometry,
    SprueGeometry,
    shape_from_step_bytes,
    volume_m3,
    write_step,
)
from mrfoundry.project import load_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

_BLOCK_M = (0.06, 0.04, 0.04)
_UP = (0.0, 0.0, 1.0)

_SPRUE = SpruePart(
    top_d_m=0.02, bottom_d_m=0.016, height_m=0.05, bottom_m=(0.03, -0.03, 0.008), axis=_UP
)
_RUNNER = RunnerPart(
    points_m=((0.0, -0.03, 0.0), (0.06, -0.03, 0.0)),
    up=_UP,
    width_m=0.016,
    height_m=0.012,
    draft_angle_rad=0.1,
)
_FILTER = FilterPart(
    face_width_m=0.016,
    face_height_m=0.012,
    thickness_m=0.005,
    center_m=(0.02, -0.03, 0.006),
    direction=(1.0, 0.0, 0.0),
    up=_UP,
)


def _ingate(x_m: float, *, end_y_m: float = 0.0, overlap_m: float = 0.004) -> IngatePart:
    return IngatePart(
        runner_point_m=(x_m, -0.022, 0.0),
        casting_point_m=(x_m, end_y_m, 0.0),
        runner_overlap_m=overlap_m,
        casting_overlap_m=overlap_m,
        up=_UP,
        width_m=0.012,
        height_m=0.008,
        draft_angle_rad=0.0,
    )


_PARTS = GatingParts(sprue=_SPRUE, runner=_RUNNER, ingates=(_ingate(0.012), _ingate(0.048)))


def _project(folder: Path, kind: str, size_m: tuple[float, float, float] = _BLOCK_M) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    model = folder / f"block.{kind}"
    if kind == "stl":
        trimesh.creation.box(bounds=[(0, 0, 0), [1000 * x for x in size_m]]).export(model)
    else:
        write_step(BRepPrimAPI_MakeBox(*size_m).Solid(), model)
    unit = "mm" if kind == "stl" else None
    result = import_casting_model(model, unit, registry=build_reader_registry())
    path = folder / "block.mrcast"
    create_project_from_import(result, path)
    return path


def _build(folder: Path, kind: str, parts: GatingParts) -> GatingModels:
    path = _project(folder, kind)
    return build_gating_models(path, load_project(path), parts, lambda _stage: None)


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_a_model_reads_back_as_the_solid_of_its_part(tmp_path: Path, kind: str) -> None:
    parts = _PARTS.model_copy(update={"filter": _FILTER})
    models = _build(tmp_path, kind, parts)
    exact: dict[str, SprueGeometry | RunnerGeometry | IngateGeometry] = {
        "sprue": SprueGeometry(**dict(_SPRUE)),
        "runner": RunnerGeometry(**dict(_RUNNER)),
        "ingate_1": IngateGeometry(**dict(parts.ingates[0])),
        "ingate_2": IngateGeometry(**dict(parts.ingates[1])),
    }
    assert list(models.contents) == list(exact)  # and no filter
    for name, geometry in exact.items():
        read = shape_from_step_bytes(models.contents[name], source=name)
        assert volume_m3(read) == pytest.approx(volume_m3(geometry.solid()), rel=1e-9)
    assert models.surface_only == (kind == "stl")
    assert models.unattached == models.unconnected == ()


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_a_part_without_contact_is_refused_with_its_name(tmp_path: Path, kind: str) -> None:
    high = _SPRUE.model_copy(update={"bottom_m": (0.03, -0.03, 0.02)})
    with pytest.raises(GatingModelError) as caught:
        _build(tmp_path, kind, _PARTS.model_copy(update={"sprue": high}))
    assert caught.value.refusal is GatingRefusal.APART
    assert caught.value.parts == ("sprue",)


def test_an_ingate_apart_is_refused_for_a_solid_and_named_for_triangles(tmp_path: Path) -> None:
    # Between the runner and the casting: it touches neither.
    short = _ingate(0.048, end_y_m=-0.01, overlap_m=0.001).model_copy(
        update={"runner_point_m": (0.048, -0.015, 0.0)}
    )
    parts = _PARTS.model_copy(update={"ingates": (_ingate(0.012), short)})
    (tmp_path / "solid").mkdir()
    with pytest.raises(GatingModelError) as caught:
        _build(tmp_path / "solid", "step", parts)
    assert caught.value.refusal is GatingRefusal.APART
    assert caught.value.parts == ("ingate_2",)
    # Nobody knows here whether it ends in the casting.
    assert _build(tmp_path, "stl", parts).unattached == ("ingate_2",)


def test_parts_that_do_not_reach_the_casting_are_refused_for_a_solid(tmp_path: Path) -> None:
    parts = _PARTS.model_copy(update={"ingates": (_ingate(0.012, end_y_m=-0.005),)})
    (tmp_path / "solid").mkdir()
    with pytest.raises(GatingModelError) as caught:
        _build(tmp_path / "solid", "step", parts)
    assert caught.value.refusal is GatingRefusal.CASTING_APART
    assert caught.value.parts == ("sprue", "runner", "ingate_1")
    assert _build(tmp_path, "stl", parts).surface_only


def test_one_ingate_alone_is_enough(tmp_path: Path) -> None:
    alone = GatingParts(ingates=(_ingate(0.012),))
    (tmp_path / "solid").mkdir()
    assert list(_build(tmp_path / "solid", "step", alone).contents) == ["ingate_1"]
    assert _build(tmp_path, "stl", alone).unattached == ("ingate_1",)


def test_a_runner_that_is_the_only_part_can_end_in_an_stl_casting(tmp_path: Path) -> None:
    straight = _RUNNER.model_copy(update={"points_m": ((0.03, -0.05, 0.0), (0.03, 0.004, 0.0))})
    assert _build(tmp_path, "stl", GatingParts(runner=straight)).unattached == ("runner",)


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_parts_with_a_gap_before_the_casting_are_named(tmp_path: Path, kind: str) -> None:
    apart = tuple(
        _ingate(x_m).model_copy(update={"runner_point_m": (x_m, -0.014, 0.0)})
        for x_m in (0.012, 0.048)
    )
    models = _build(tmp_path, kind, _PARTS.model_copy(update={"ingates": apart}))
    assert models.unconnected == ("sprue", "runner")


def test_a_part_that_cannot_be_built_is_refused_with_its_name(tmp_path: Path) -> None:
    flat = _ingate(0.048).model_copy(update={"height_m": 1e-9})
    with pytest.raises(GatingModelError, match="height_m") as caught:
        _build(tmp_path, "stl", _PARTS.model_copy(update={"ingates": (_ingate(0.012), flat)}))
    assert caught.value.refusal is GatingRefusal.NOT_BUILT
    assert caught.value.parts == ("ingate_2",)


def test_a_project_file_with_another_casting_is_refused(tmp_path: Path) -> None:
    path = _project(tmp_path, "stl")
    held = load_project(path)
    path.unlink()
    _project(tmp_path, "stl", (0.07, 0.04, 0.04))
    with pytest.raises(ProjectReplacedError):
        build_gating_models(path, held, _PARTS, lambda _stage: None)


def test_the_file_names_tell_the_parts_from_other_bodies() -> None:
    for name in ("sprue", "runner", "ingate_1", "ingate_12"):
        assert is_gating_file_name(model_file_name("my-inputs", name))
    for file in ("sprue.step", "in-filter.step", "in-ingate_0.step", "in-ingate_1x.step"):
        assert not is_gating_file_name(file)
    assert not is_gating_file_name("in-sprue.stl")
    assert is_riser_file_name("in-riser_1.step")
