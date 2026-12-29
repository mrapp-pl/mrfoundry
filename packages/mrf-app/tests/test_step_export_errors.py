"""Error paths of ``step_export``: no solid to pick, an unreadable solid, a mesh-only project."""

from pathlib import Path
from typing import TYPE_CHECKING, cast

import numpy as np
import pytest
import trimesh

from mrfoundry.app import step_export
from mrfoundry.app.cli import build_registry, main
from mrfoundry.cad import StepError, make_box_with_cylinder, write_step
from mrfoundry.project import load_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


def _stl_project(tmp_path: Path) -> Path:
    model = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=[0.12, 0.08, 0.04])
    vertices = (np.asarray(block.vertices) + np.array([0.06, 0.04, 0.02])) * 1000.0
    trimesh.Trimesh(vertices, block.faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    create_project_from_import(
        import_casting_model(model, "mm", registry=build_registry()), project
    )
    return project


def test_selecting_a_solid_of_a_project_without_a_casting_model_explains_why() -> None:
    with pytest.raises(ValueError, match="the project has no casting model"):
        step_export._select_solid([], None, None)


def test_an_unreadable_stored_solid_keeps_its_error_type_and_names_the_solid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0

    def broken(_files: object, _name: str) -> object:
        raise StepError("garbled")

    monkeypatch.setattr(step_export, "read_cad_solid", broken)
    with pytest.raises(StepError, match=r"cannot read the solid 'cad/casting.step': garbled"):
        step_export.export_project_solid(project, tmp_path / "out.step")


def test_storing_the_solid_of_a_mesh_only_project_does_nothing(tmp_path: Path) -> None:
    project = _stl_project(tmp_path)
    before = project.read_bytes()

    assert step_export.store_casting_solid(project) is None
    assert project.read_bytes() == before
    assert not load_project(project).cad_files


def test_selecting_a_solid_of_a_mesh_only_project_explains_why() -> None:
    with pytest.raises(ValueError, match="only a surface mesh"):
        step_export._select_solid([], None, "block.stl")


def test_selecting_a_solid_when_the_step_solid_was_not_stored_explains_why() -> None:
    with pytest.raises(ValueError, match="was not stored"):
        step_export._select_solid([], None, "casting.step")


@pytest.mark.gui
def test_step_export_error_dialog_shows_the_technical_detail(
    qapp: "QApplication", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The STEP error window is the same window as the report error: details under Show Details."""
    from PySide6.QtWidgets import QMessageBox, QWidget

    from mrfoundry.app import main_window_step

    boxes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: boxes.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    parent = QWidget()
    setattr(parent, "_loaded_project", None)  # noqa: B010  # a window without a project
    main_window_step._show_step_export_error(
        cast("MainWindow", parent), tmp_path / "out.step", StepError("garbled")
    )

    assert len(boxes) == 1
    title, text, detail = boxes[0]
    assert title == "Cannot export STEP"
    assert "out.step" in text
    assert detail == "StepError: garbled"
    parent.deleteLater()
