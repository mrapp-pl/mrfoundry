"""The model panel reads the mesh watertightness, area and volume once per import.

``SurfaceMesh.is_watertight``, ``area_m2`` and ``volume_m3`` cost seconds for a large mesh.
The import jobs compute them on the worker thread and the surface keeps them, but a mesh that
was not prepared that way computes them on the first read, so the panel reads them once per
import and not on every text update. The tests count the reads; the model files are generated
in ``tmp_path`` (no CAD files are committed).
"""

from collections import Counter
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, QTranslator
from PySide6.QtWidgets import QApplication

from mrfoundry.app.languages import translation_binary
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.geometry import ImportWarningCode, SurfaceMesh
from mrfoundry.workflow import ImportResult, import_casting_model

_COUNTED = ("is_watertight", "area_m2", "volume_m3")
_BOX_MM = (100.0, 80.0, 50.0)


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Count every read of the counted ``SurfaceMesh`` properties."""
    counter: Counter[str] = Counter()
    for name in _COUNTED:
        original = getattr(SurfaceMesh, name)
        assert isinstance(original, cached_property)

        def counted(
            mesh: SurfaceMesh, _name: str = name, _get: cached_property[object] = original
        ) -> object:
            counter[_name] += 1
            return _get.__get__(mesh, SurfaceMesh)

        # A property comes before the instance's cached value, so every read is counted.
        monkeypatch.setattr(SurfaceMesh, name, property(counted))
    return counter


@pytest.fixture
def panel(qapp: QApplication) -> Iterator[ModelPanel]:
    model_panel = ModelPanel()
    yield model_panel
    model_panel.deleteLater()
    # Delete it now: a panel left alive would count its reads in the next test.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _import(path: Path, mesh: trimesh.Trimesh) -> ImportResult:
    mesh.export(path, file_type="stl")
    return import_casting_model(path, "mm", registry=build_reader_registry())


def _closed_box(tmp_path: Path) -> ImportResult:
    return _import(tmp_path / "block.stl", trimesh.creation.box(extents=_BOX_MM))


def _open_box(tmp_path: Path) -> ImportResult:
    block = trimesh.creation.box(extents=_BOX_MM)
    block.update_faces(list(range(len(block.faces) - 1)))  # drop one triangle: a hole
    return _import(tmp_path / "open.stl", block)


def _flipped_box(tmp_path: Path) -> ImportResult:
    block = trimesh.creation.box(extents=_BOX_MM)
    # Half of the area with the opposite winding: the import repairs only a clear minority.
    block.faces[:6] = block.faces[:6, ::-1]
    return _import(tmp_path / "flipped.stl", block)


def _switch_to_polish_and_back(panel: ModelPanel) -> None:
    """Switch the language as the window does: a translator plus the posted LanguageChange."""
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        QCoreApplication.processEvents()  # delivers LanguageChange to the panel
        panel.retranslate_ui()  # and once more, as after any other change of the texts
    finally:
        QCoreApplication.removeTranslator(translator)
    QCoreApplication.processEvents()
    panel.retranslate_ui()


def test_a_closed_surface_is_measured_once_across_language_switches(
    panel: ModelPanel, reads: Counter[str], tmp_path: Path
) -> None:
    result = _closed_box(tmp_path)
    reads.clear()  # the import itself checks the mesh; count only the panel

    panel.set_result(result)
    english = panel.info_text()
    _switch_to_polish_and_back(panel)
    panel.info_text()
    panel.volume_line()

    assert dict(reads) == {"is_watertight": 1, "area_m2": 1, "volume_m3": 1}
    assert "Watertight: yes" in english
    assert "Volume: 400 cm³" in english
    assert "Surface area: 340 cm²" in english
    assert panel.info_text() == english


def test_the_size_is_measured_once_across_language_switches(
    panel: ModelPanel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Issue #2691: the bounding box goes through all vertices at every read."""
    result = _closed_box(tmp_path)
    original = SurfaceMesh.bounds_m
    assert isinstance(original, property)
    read = original.fget
    assert read is not None
    measured: list[SurfaceMesh] = []

    def counted(mesh: SurfaceMesh) -> object:
        measured.append(mesh)
        return read(mesh)

    monkeypatch.setattr(SurfaceMesh, "bounds_m", property(counted))
    panel.set_result(result)
    first_reads = len(measured)
    assert first_reads > 0
    _switch_to_polish_and_back(panel)
    assert len(measured) == first_reads
    assert "Size: 100 × 80 × 50 mm" in panel.info_text()  # noqa: RUF001


def test_an_open_surface_reads_no_volume(
    panel: ModelPanel, reads: Counter[str], tmp_path: Path
) -> None:
    result = _open_box(tmp_path)
    reads.clear()

    panel.set_result(result)
    _switch_to_polish_and_back(panel)
    text = panel.info_text()

    assert dict(reads) == {"is_watertight": 1, "area_m2": 1}
    assert "Watertight: no" in text
    assert "Volume: not available (the surface is not watertight)" in text


def test_an_unreliable_volume_is_not_read(
    panel: ModelPanel, reads: Counter[str], tmp_path: Path
) -> None:
    result = _flipped_box(tmp_path)
    assert ImportWarningCode.INCONSISTENT_WINDING in [w.code for w in result.warnings]
    reads.clear()

    panel.set_result(result)
    _switch_to_polish_and_back(panel)
    text = panel.info_text()

    assert dict(reads) == {"is_watertight": 1, "area_m2": 1}
    assert "Volume: not available (see the import warnings)" in text


def test_every_set_result_measures_the_new_mesh_once(
    panel: ModelPanel, reads: Counter[str], tmp_path: Path
) -> None:
    closed = _closed_box(tmp_path)
    opened = _open_box(tmp_path)
    reads.clear()

    panel.set_result(closed)
    panel.set_result(opened)
    assert "Watertight: no" in panel.info_text()
    panel.set_result(None)
    assert panel.volume_line() == "Volume: not available (the surface is not watertight)"
    panel.retranslate_ui()

    assert dict(reads) == {"is_watertight": 2, "area_m2": 2, "volume_m3": 1}


@pytest.mark.gui
def test_the_window_language_switch_does_not_measure_the_mesh_again(
    qapp: QApplication, reads: Counter[str], tmp_path: Path
) -> None:
    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        result = _closed_box(tmp_path)
        reads.clear()
        window.model_panel.set_result(result)
        window.set_language("pl")
        QCoreApplication.processEvents()
        window.set_language("en")
        QCoreApplication.processEvents()
    finally:
        window.close()

    assert dict(reads) == {"is_watertight": 1, "area_m2": 1, "volume_m3": 1}
