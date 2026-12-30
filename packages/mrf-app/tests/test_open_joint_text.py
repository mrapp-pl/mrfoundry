"""The model panel says where the faces of a STEP solid do not meet (issue #2525).

``mrfoundry.cad.step_open_joints`` finds the place; the panel reads it from the import step.
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QCoreApplication, QTranslator
from PySide6.QtWidgets import QApplication, QWidget

from mrfoundry.app.languages import translation_binary
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.cad.step_open_joints import OpenJoint
from mrfoundry.workflow import ImportResult, import_casting_model

JOINT = OpenJoint(gap_m=0.010, point_m=(0.0750, -1e-19, 0.0505))


@pytest.fixture
def panel(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    dispose_window(qapp, panel)


def _open_box(folder: Path) -> ImportResult:
    box = trimesh.creation.box((100.0, 60.0, 40.0))
    path = folder / "open.stl"
    trimesh.Trimesh(box.vertices, box.faces[1:], process=False).export(path)
    return import_casting_model(path, "mm", registry=build_reader_registry())


def _with_joint(result: ImportResult) -> ImportResult:
    """``result`` with the parameters that the import of a STEP file with a gap records."""
    found = {f"reader_{name}": value for name, value in JOINT.parameters().items()}
    parameters = {**result.provenance.parameters, **found}
    return replace(
        result, provenance=result.provenance.model_copy(update={"parameters": parameters})
    )


def test_the_panel_gives_the_gap_and_its_place(panel: ModelPanel, tmp_path: Path) -> None:
    panel.set_result(_with_joint(_open_box(tmp_path)))
    text = panel.warnings_text()
    assert "The surface is not watertight" in text
    assert text.endswith(
        "Faces of the model do not meet near the point x = 75 mm, y = 0 mm, z = 50.5 mm: the gap "
        "between them is 10 mm wide there. Rebuild this joint in CAD."
    )


def test_the_text_is_polish_in_the_polish_window(panel: ModelPanel, tmp_path: Path) -> None:
    panel.decimal_point = lambda: ","
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        panel.set_result(_with_joint(_open_box(tmp_path)))
        text = panel.warnings_text()
    finally:
        QCoreApplication.removeTranslator(translator)
    assert "w pobliżu punktu x = 75 mm, y = 0 mm, z = 50,5 mm" in text
    assert "szczelina między nimi ma tam szerokość 10 mm" in text


def test_an_open_surface_without_a_known_gap_keeps_its_text(
    panel: ModelPanel, tmp_path: Path
) -> None:
    panel.set_result(_open_box(tmp_path))
    text = panel.warnings_text()
    assert "The surface is not watertight" in text
    assert "do not meet" not in text
