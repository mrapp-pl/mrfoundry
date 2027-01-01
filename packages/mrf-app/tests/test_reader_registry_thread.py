"""The window reads models in its background jobs, never on the GUI thread.

The first read of a STEP file loads OCP (about a second), and every read takes time, so a read
on the GUI thread would freeze the window. The jobs also build the reader registry, which
does not load OCP. The file dialogs ask ``mrfoundry.app.model_readers.model_format_for``,
which must agree with the registry.
The model files are generated in ``tmp_path``; no CAD files are committed.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)


# -- the format lookup of the file dialogs ---------------------------------------------


@pytest.mark.parametrize("name", ["part.stl", "PART.STL", "a.step", "b.STEP", "c.stp", "d.StP"])
def test_model_format_matches_the_reader_of_the_registry(name: str) -> None:
    from mrfoundry.app.model_readers import build_reader_registry, model_format_for

    reader = build_reader_registry().reader_for(name)
    model_format = model_format_for(name)
    assert model_format.name == reader.name
    assert model_format.suffixes == reader.suffixes
    assert model_format.declares_units == reader.declares_units


@pytest.mark.parametrize("name", ["model.xyz", "model", "model.IGS", "model.stl.bak"])
def test_unsupported_file_gets_the_error_of_the_registry(name: str) -> None:
    from mrfoundry.app.model_readers import build_reader_registry, model_format_for
    from mrfoundry.geometry.model_readers import UnsupportedFormatError

    with pytest.raises(UnsupportedFormatError) as expected:
        build_reader_registry().reader_for(name)
    with pytest.raises(UnsupportedFormatError) as found:
        model_format_for(name)
    # The message lists every supported suffix, so the two know the same formats.
    assert str(found.value) == str(expected.value)


def test_model_format_cannot_read() -> None:
    from mrfoundry.app.model_readers import model_format_for

    with pytest.raises(NotImplementedError):
        model_format_for("part.stl").read(Path("part.stl"), "mm")


def test_provider_builds_the_registry_once() -> None:
    from mrfoundry.app.model_readers import ReaderRegistryProvider

    provider = ReaderRegistryProvider()
    assert not provider.is_built
    first = provider()
    assert provider.is_built
    assert provider() is first
    assert {".stl", ".step", ".stp"} <= first.suffixes


# -- the window ------------------------------------------------------------------------


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Record, for each registry build, whether it ran on the main (GUI) thread."""
    from mrfoundry.app import model_readers

    original = model_readers.build_reader_registry
    on_main_thread: list[bool] = []

    def recording() -> object:
        on_main_thread.append(threading.current_thread() is threading.main_thread())
        return original()

    monkeypatch.setattr(model_readers, "build_reader_registry", recording)
    # Also where a module may have imported it by name (main_window did before the fix).
    from mrfoundry.app import main_window

    monkeypatch.setattr(main_window, "build_reader_registry", recording, raising=False)
    return on_main_thread


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Record, for each model read, the reader and whether it ran on the main (GUI) thread.

    The readers of the registry are patched, not the registry of the window, so a read through
    another registry is recorded too. A direct read with ``mrfoundry.cad.StepReader`` is not:
    import-linter keeps ``mrfoundry.cad`` out of the window's modules.
    """
    from mrfoundry.app.model_readers import _LazyStepReader
    from mrfoundry.geometry.model_readers import StlReader

    on_main_thread: list[tuple[str, bool]] = []

    def record(reader_class: "type[StlReader] | type[_LazyStepReader]") -> None:
        original: Callable[..., object] = reader_class.read

        def recording(reader: object, path: Path, source_unit: str | None) -> object:
            is_main = threading.current_thread() is threading.main_thread()
            on_main_thread.append((reader_class.name, is_main))
            return original(reader, path, source_unit)

        monkeypatch.setattr(reader_class, "read", recording)

    record(StlReader)
    # Its read also imports mrfoundry.cad, which loads OCP the first time.
    record(_LazyStepReader)
    return on_main_thread


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    yield main_window
    try:
        dispose_window(qapp, main_window)
    finally:
        main_window._switcher.set_language("en")


def _wait_for_the_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _model_file(folder: Path, suffix: str) -> Path:
    path = folder / f"part{suffix}"
    if suffix == ".stl":
        import trimesh

        trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    else:
        from mrfoundry.cad import make_box_with_cylinder, write_step

        write_step(make_box_with_cylinder(), path)
    return path


def _patch_dialogs(
    monkeypatch: pytest.MonkeyPatch, model: Path, project: Path, unit_asked: list[str]
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    def get_item(_parent: object, title: str, *_args: object) -> tuple[str, bool]:
        unit_asked.append(title)
        return "millimeters (mm)", True

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(model), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(project), ""))
    monkeypatch.setattr(QInputDialog, "getItem", get_item)


@pytest.mark.gui
@pytest.mark.parametrize("suffix", [".stl", ".step"])
@pytest.mark.parametrize("dialog", ["open_model_dialog", "new_project_dialog"])
def test_model_dialogs_read_the_model_in_the_background(
    window: "MainWindow",
    builds: list[bool],
    reads: list[tuple[str, bool]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    dialog: str,
    suffix: str,
) -> None:
    model = _model_file(tmp_path, suffix)
    unit_asked: list[str] = []
    _patch_dialogs(monkeypatch, model, tmp_path / "part.mrcast", unit_asked)

    getattr(window, dialog)()
    # Only the job, started by the dialog, builds the registry and reads the model.
    assert window.is_busy
    _wait_for_the_job(window)

    assert window.import_result is not None
    assert unit_asked == (["STL unit"] if suffix == ".stl" else [])
    assert (window.project_path is not None) == (dialog == "new_project_dialog")
    assert builds == [False]
    assert reads == [(suffix.removeprefix("."), False)]


@pytest.mark.gui
@pytest.mark.parametrize("dialog", ["open_model_dialog", "new_project_dialog"])
def test_unsupported_file_is_refused_without_building_the_registry(
    window: "MainWindow",
    builds: list[bool],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    dialog: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.geometry.model_readers import UnsupportedFormatError

    model = tmp_path / "part.igs"
    model.write_text("IGES\n", encoding="ascii")
    _patch_dialogs(monkeypatch, model, tmp_path / "part.mrcast", [])
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: warnings.append((box.windowTitle(), box.text()))
    )

    getattr(window, dialog)()

    assert not window.is_busy
    with pytest.raises(UnsupportedFormatError):
        build_reader_registry().reader_for(model)
    assert warnings == [
        (
            "Cannot open model",
            "The file part.igs could not be opened as a casting model:\n"
            "This file format is not supported.",
        )
    ]
    assert builds == [True]  # only the build of this test, above


@pytest.mark.gui
@pytest.mark.parametrize("suffix", [".stl", ".step"])
def test_opening_a_project_reads_the_model_in_the_background(
    window: "MainWindow",
    builds: list[bool],
    reads: list[tuple[str, bool]],
    tmp_path: Path,
    suffix: str,
) -> None:
    from mrfoundry.app.model_readers import ReaderRegistryProvider

    project = tmp_path / "part.mrcast"
    assert window.create_project(_model_file(tmp_path, suffix), "mm", project)
    _wait_for_the_job(window)
    assert window.project_path == project
    # As in a window that has not read a model yet.
    window._reader_registry = ReaderRegistryProvider()
    builds.clear()
    reads.clear()

    assert window.open_project(project)
    _wait_for_the_job(window)

    assert window.project_path == project
    assert builds == [False]
    assert reads == [(suffix.removeprefix("."), False)]


@pytest.mark.gui
@pytest.mark.parametrize("suffix", [".stl", ".step"])
def test_the_analysis_of_a_project_reads_the_model_in_its_own_process(
    window: "MainWindow",
    builds: list[bool],
    reads: list[tuple[str, bool]],
    tmp_path: Path,
    suffix: str,
) -> None:
    project = tmp_path / "part.mrcast"
    assert window.create_project(_model_file(tmp_path, suffix), "mm", project)
    _wait_for_the_job(window)
    builds.clear()
    reads.clear()

    assert window.start_analysis()
    _wait_for_the_job(window)

    assert window.shown_analysis is not None
    assert builds == []
    assert reads == []
