"""The model panel does not show the mesh area when separate bodies touch or overlap.

The faces where two bodies touch, or the faces of a body inside another, are surface of
the mesh but not of the casting (the modulus leaves them out of its cooling area), so the
panel withholds the area with a note instead of showing the larger mesh area. The model
files are generated in ``tmp_path`` (no CAD files are committed).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from mrfoundry.app import model_panel as model_panel_module
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.workflow import ImportResult, import_casting_model

_BOX_MM = (10.0, 20.0, 30.0)
_WITHHELD = "Surface area: not available (separate bodies touch or overlap)"


@pytest.fixture
def panel(qapp: QApplication) -> Iterator[ModelPanel]:
    model_panel = ModelPanel()
    yield model_panel
    model_panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _import(path: Path, mesh: trimesh.Trimesh) -> ImportResult:
    mesh.export(path, file_type="stl")
    return import_casting_model(path, "mm", registry=build_reader_registry())


def _two_boxes(tmp_path: Path, shift_mm: float) -> ImportResult:
    """Two 10 x 20 x 30 mm boxes, the second shifted along x by ``shift_mm``."""
    second = trimesh.creation.box(extents=_BOX_MM)
    second.apply_translation((shift_mm, 0.0, 0.0))
    both = trimesh.util.concatenate([trimesh.creation.box(extents=_BOX_MM), second])
    assert isinstance(both, trimesh.Trimesh)
    return _import(tmp_path / f"boxes_{shift_mm:g}.stl", both)


@pytest.mark.parametrize("shift_mm", [10.0, 5.0], ids=["touching", "overlapping"])
def test_touching_or_overlapping_bodies_withhold_the_area(
    panel: ModelPanel, tmp_path: Path, shift_mm: float
) -> None:
    result = _two_boxes(tmp_path, shift_mm)
    # The mesh area counts the faces inside the material: 4400 mm2 for both models.
    assert result.mesh.area_m2 == pytest.approx(4400e-6)
    panel.set_result(result)
    text = panel.info_text()
    assert _WITHHELD in text
    assert "44 cm²" not in text


def test_separate_bodies_apart_keep_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    result = _two_boxes(tmp_path, 15.0)  # a 5 mm gap between the boxes
    panel.set_result(result)
    assert "Surface area: 44 cm²" in panel.info_text()


def test_a_single_body_keeps_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    result = _import(tmp_path / "box.stl", trimesh.creation.box(extents=_BOX_MM))
    panel.set_result(result)
    assert "Surface area: 22 cm²" in panel.info_text()


def test_a_body_with_a_void_keeps_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    void = trimesh.creation.box(extents=(4.0, 8.0, 12.0))
    void.invert()  # the surface of a void faces into it, away from the material
    body = trimesh.util.concatenate([trimesh.creation.box(extents=_BOX_MM), void])
    assert isinstance(body, trimesh.Trimesh)
    result = _import(tmp_path / "hollow.stl", body)
    assert not result.warnings
    panel.set_result(result)
    # 2200 mm2 outside plus 2 * (4 * 8 + 4 * 12 + 8 * 12) = 352 mm2 of the void.
    assert "Surface area: 25.52 cm²" in panel.info_text()


def test_the_polish_note_is_translated(panel: ModelPanel, tmp_path: Path) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    panel.set_result(_two_boxes(tmp_path, 10.0))
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        QCoreApplication.processEvents()
        assert (
            "Pole powierzchni: niedostępne (oddzielne bryły stykają się lub nachodzą na siebie)"
            in panel.info_label.full_text()
        )
    finally:
        QCoreApplication.removeTranslator(translator)
        QCoreApplication.processEvents()


@pytest.mark.parametrize(
    ("shift_mm", "internal"),
    [(10.0, True), (5.0, True), (15.0, False)],
    ids=["touching", "overlapping", "apart"],
)
def test_has_internal_surface(tmp_path: Path, shift_mm: float, internal: bool) -> None:
    mesh = _two_boxes(tmp_path, shift_mm).mesh
    assert model_panel_module.has_internal_surface(mesh) is internal
