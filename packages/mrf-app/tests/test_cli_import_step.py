"""Tests of the solid that ``mrf import`` stores in ``cad/`` for a STEP model.

Projects are built in ``tmp_path`` from a generated STEP or STL model; no CAD files are
committed.
"""

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import step_export
from mrfoundry.app.cli import main
from mrfoundry.cad import StepError, make_box_with_cylinder, read_step, volume_m3, write_step
from mrfoundry.project import load_project

REL_TOL = 1e-3
SOLID = make_box_with_cylinder()


def _step_model(tmp_path: Path) -> Path:
    model = tmp_path / "casting.step"
    write_step(SOLID, model)
    return model


def test_step_import_stores_the_solid_and_export_step_round_trips(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0
    assert "solid: cad/casting.step" in capsys.readouterr().out

    loaded = load_project(project)
    assert list(loaded.cad_files) == ["cad/casting.step"]
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.path in loaded.files  # the input/ model is kept
    assert [step.name for step in loaded.provenance.steps] == ["import"]

    output = tmp_path / "out.step"
    assert main(["export-step", str(project), str(output)]) == 0
    assert "validity check: passed" in capsys.readouterr().out
    assert math.isclose(volume_m3(read_step(output)), volume_m3(SOLID), rel_tol=REL_TOL)


def test_stl_import_stores_no_solid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    model = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=[0.12, 0.08, 0.04])
    vertices = (np.asarray(block.vertices) + np.array([0.06, 0.04, 0.02])) * 1000.0
    trimesh.Trimesh(vertices, block.faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"

    assert main(["import", str(model), "--unit", "mm", "-o", str(project)]) == 0

    assert "solid:" not in capsys.readouterr().out
    assert not load_project(project).cad_files
    assert main(["export-step", str(project), str(tmp_path / "out.step")]) == 1
    assert "no STEP solid" in capsys.readouterr().err


def test_force_import_replaces_the_project_and_its_solid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _step_model(tmp_path)
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    assert main(["import", str(model), "-o", str(project)]) == 1  # refused, no --force
    assert "already exists" in capsys.readouterr().err
    assert list(load_project(project).cad_files) == ["cad/casting.step"]

    assert main(["import", str(model), "-o", str(project), "--force"]) == 0

    assert "solid: cad/casting.step" in capsys.readouterr().out
    assert list(load_project(project).cad_files) == ["cad/casting.step"]


def test_step_import_survives_a_solid_that_cannot_be_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(loaded: object) -> object:
        raise StepError("boom")

    monkeypatch.setattr(step_export, "casting_model_to_cad", fail)
    project = tmp_path / "casting.mrcast"

    assert main(["import", str(_step_model(tmp_path)), "-o", str(project)]) == 0

    captured = capsys.readouterr()
    assert "warning: the project was created, but its solid could not be stored" in captured.err
    assert "boom" in captured.err
    assert "solid:" not in captured.out
    assert not load_project(project).cad_files
