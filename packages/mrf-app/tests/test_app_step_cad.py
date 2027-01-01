"""The desktop app stores the solid of a STEP import in ``cad/`` and exports it (#133, #137).

File > New project from model does what ``mrf import`` does for a STEP model; File > Export
STEP does what ``mrf export-step`` does. The models are generated in ``tmp_path``.
"""

import math
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
REL_TOL = 1e-3


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    # A test that fails before saving leaves unsaved changes: closing would then open the
    # modal "Unsaved changes" question and block the run. Answer it with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        try:
            dispose_window(qapp, created)
        finally:
            created._switcher.set_language("en")


@pytest.fixture
def warnings_shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )
    # Error dialogs shown with show_error_dialog are QMessageBox instances run with exec.
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    return shown


@pytest.fixture
def details_shown(
    monkeypatch: pytest.MonkeyPatch, warnings_shown: list[tuple[str, str]]
) -> list[str]:
    """The "Show Details..." texts of the error dialogs, one per dialog run with exec.

    The dialogs still go to ``warnings_shown``. A plain ``QMessageBox.warning`` has no
    details part, so it adds nothing here.
    """
    from PySide6.QtWidgets import QMessageBox

    details: list[str] = []

    def run(box: QMessageBox) -> None:
        warnings_shown.append((box.windowTitle(), box.text()))
        details.append(box.detailedText())

    monkeypatch.setattr(QMessageBox, "exec", run)
    return details


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _step_model(tmp_path: Path) -> Path:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    return model


def _open_shell_step(tmp_path: Path) -> Path:
    """A STEP file of five faces of a box sewn into an open shell (as in test_cli_import_step)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    from mrfoundry.cad import write_step

    sewing = BRepBuilderAPI_Sewing(1.0e-6)
    faces = TopExp_Explorer(BRepPrimAPI_MakeBox(0.12, 0.08, 0.04).Shape(), TopAbs_FACE)
    faces.Next()  # leave the first face out
    while faces.More():
        sewing.Add(faces.Current())
        faces.Next()
    sewing.Perform()
    model = tmp_path / "shell.step"
    write_step(sewing.SewedShape(), model)
    return model


def _create(window: "MainWindow", model: Path, project: Path) -> None:
    assert window.create_project(model, None, project)
    _finish_job(window)
    assert window.project_path == project


def test_step_import_stores_the_solid_like_the_cli(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]]
) -> None:
    from mrfoundry.project import load_project

    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)

    assert warnings_shown == []
    assert list(load_project(project).cad_files) == ["cad/casting.step"]
    held = window.loaded_project
    assert held is not None
    assert list(held.cad_files) == ["cad/casting.step"]
    assert window.export_step_action.isEnabled()


def test_saving_after_a_change_keeps_the_solid_and_export_step(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]]
) -> None:
    from mrfoundry.project import load_project

    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)
    assert window.set_mold_top("+z")
    assert window.is_modified

    assert window.save_current_project()
    _finish_job(window)

    assert warnings_shown == []
    assert not window.is_modified
    saved = load_project(project)
    assert list(saved.cad_files) == ["cad/casting.step"]
    assert saved.project.casting_model is not None
    assert saved.project.casting_model.mold_orientation is not None
    assert window.export_step_action.isEnabled()
    held = window.loaded_project
    assert held is not None
    assert list(held.cad_files) == ["cad/casting.step"]


def test_open_shell_import_succeeds_with_a_warning_and_no_solid(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]]
) -> None:
    from mrfoundry.project import load_project

    project = tmp_path / "shell.mrcast"
    _create(window, _open_shell_step(tmp_path), project)

    assert [title for title, _text in warnings_shown] == ["Solid not stored"]
    assert "not a closed solid" in warnings_shown[0][1]
    assert "shell.mrcast" in warnings_shown[0][1]
    assert not load_project(project).cad_files
    assert not window.export_step_action.isEnabled()
    assert not window.export_step(tmp_path / "out.step")


def test_stl_import_stores_no_solid_and_does_not_warn(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]]
) -> None:
    import trimesh

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(model, file_type="stl")
    assert window.create_project(model, "mm", tmp_path / "block.mrcast")
    _finish_job(window)

    assert warnings_shown == []
    assert not window.export_step_action.isEnabled()


def test_export_step_is_disabled_without_a_project(window: "MainWindow", tmp_path: Path) -> None:
    assert not window.export_step_action.isEnabled()
    assert not window.export_step(tmp_path / "out.step")
    assert not window.export_step_dialog()


def test_export_step_writes_a_readable_step_file(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from mrfoundry.cad import make_box_with_cylinder, read_step, volume_m3

    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)
    output = tmp_path / "out.step"
    asked: list[str] = []

    def save_dialog(_parent: object, _title: str, start: str, _filters: str) -> tuple[str, str]:
        asked.append(start)
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)

    assert window.export_step_dialog()
    assert window.is_busy
    assert not window.export_step_action.isEnabled()
    _finish_job(window)

    assert asked == [str(tmp_path / "casting-export.step")]
    expected = volume_m3(make_box_with_cylinder())
    assert math.isclose(volume_m3(read_step(output)), expected, rel_tol=REL_TOL)
    assert window.statusBar().currentMessage() == "STEP file written: out.step"
    assert window.export_step_action.isEnabled()


def _file_schema(path: Path) -> str:
    text = path.read_text(encoding="ascii", errors="replace")
    start = text.find("FILE_SCHEMA")
    assert start >= 0
    return text[start : text.index(";", start)]


_AP214_MARK = "AUTOMOTIVE_DESIGN"
_AP242_MARK = "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING"


def test_export_step_dialog_filter_chooses_the_schema(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    filters = window.step_file_filters()
    assert filters[0].startswith("STEP AP214")
    assert filters[1].startswith("STEP AP242")
    offered: list[str] = []
    chosen: list[tuple[str, str]] = []

    def save_dialog(_parent: object, _title: str, _start: str, joined: str) -> tuple[str, str]:
        offered.append(joined)
        return chosen[-1]

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)

    # AP242 first, then AP214 in the same window: AP214 is also the default, so a mapping that
    # ignored the filter would fail the first export or the second one.
    for name, filter_index, expected, other in [
        ("first.step", 1, _AP242_MARK, _AP214_MARK),
        ("second.step", 0, _AP214_MARK, _AP242_MARK),
        ("third.step", 1, _AP242_MARK, _AP214_MARK),
    ]:
        chosen.append((str(tmp_path / name), filters[filter_index]))
        assert window.export_step_dialog()
        _finish_job(window)
        header = _file_schema(tmp_path / name)
        assert expected in header
        assert other not in header

    assert offered == [";;".join(filters)] * 3


def test_export_step_typed_stp_name_with_the_ap242_filter_writes_ap242(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    ap242_filter = window.step_file_filters()[1]
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "x.stp"), ap242_filter)
    )

    assert window.export_step_dialog()
    _finish_job(window)

    assert _AP242_MARK in _file_schema(tmp_path / "x.stp")
    assert not (tmp_path / "x.stp.step").exists()
    assert not (tmp_path / "x.step").exists()


def test_export_step_defaults_to_ap214(window: "MainWindow", tmp_path: Path) -> None:
    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    assert window.export_step(tmp_path / "default.step")
    _finish_job(window)
    assert "AUTOMOTIVE_DESIGN" in _file_schema(tmp_path / "default.step")


def test_export_step_adds_the_suffix_and_cancel_writes_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: ("", ""))
    assert not window.export_step_dialog()

    assert window.export_step(tmp_path / "plain")
    _finish_job(window)
    assert (tmp_path / "plain.step").is_file()
    assert not (tmp_path / "plain").exists()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("plain", "plain.step"),
        ("part.v2", "part.v2.step"),
        ("part.stp", "part.stp"),
        ("part.STEP", "part.STEP"),
        (".zip", ".zip.step"),
    ],
)
def test_step_output_path_adds_the_suffix_unless_the_name_has_one(
    given: str, expected: str
) -> None:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.main_window_step import step_output_path

    assert step_output_path(Path(given)) == Path(expected)
    assert MainWindow.step_output_path(Path(given)) == Path(expected)


@pytest.mark.parametrize("given", [".step", ".STEP", ".stp", ".Stp", "dir/.step", "dir/.stp"])
def test_step_output_path_keeps_a_name_that_is_just_a_step_suffix(given: str) -> None:
    # Path(".step").suffix is "" (a dot-file name), so the suffix check alone added it
    # again (#1124).
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.main_window_step import step_output_path

    assert step_output_path(Path(given)) == Path(given)
    assert MainWindow.step_output_path(Path(given)) == Path(given)


def test_export_step_error_shows_a_message(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]]
) -> None:
    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")

    assert window.export_step(tmp_path / "missing_dir" / "out.step")
    _finish_job(window)

    assert [title for title, _text in warnings_shown] == ["Cannot export STEP"]
    assert "out.step" in warnings_shown[0][1]
    assert window.export_step_action.isEnabled()


def test_polish_texts(window: "MainWindow") -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    window.language_actions["pl"].trigger()
    text = translator.translate("MainWindow", "Export S&TEP...")
    assert text
    assert text != "Export S&TEP..."
    assert window.export_step_action.text() == text


def test_export_step_typed_name_without_suffix_asks_before_replacing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    existing = tmp_path / "out.step"
    existing.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "out"), ""))
    asked: list[str] = []
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)

    assert not window.export_step_dialog()
    assert asked == ["out.step already exists. Do you want to replace it?"]
    assert existing.read_bytes() == b"old"
    assert not window.is_busy

    assert window.export_step_dialog()
    _finish_job(window)
    assert existing.read_bytes().startswith(b"ISO-10303-21;")


def test_export_step_suggests_a_name_that_is_not_the_source_model(
    window: "MainWindow", tmp_path: Path
) -> None:
    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)
    suggested = window.step_suggested_path(project)
    assert suggested == tmp_path / "casting-export.step"
    assert suggested != tmp_path / "casting.step"  # the model next to the project


def test_unexpected_error_while_storing_the_solid_keeps_the_project(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    warnings_shown: list[tuple[str, str]],
    details_shown: list[str],
) -> None:
    from mrfoundry.app import step_export

    def broken(_project: Path) -> None:
        raise RuntimeError("OCCT failure")

    monkeypatch.setattr(step_export, "store_casting_solid", broken)
    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)

    assert project.is_file()
    assert [title for title, _text in warnings_shown] == ["Solid not stored"]
    # The main text names only the generic reason; the cause is under "Show Details...".
    assert "OCCT failure" not in warnings_shown[0][1]
    assert details_shown == ["RuntimeError: OCCT failure"]
    assert not window.export_step_action.isEnabled()


def test_export_step_of_an_invalid_solid_shows_the_specific_text(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    warnings_shown: list[tuple[str, str]],
) -> None:
    from mrfoundry.app import step_export

    _create(window, _step_model(tmp_path), tmp_path / "casting.mrcast")
    monkeypatch.setattr(step_export, "is_valid", lambda _shape: False)

    assert window.export_step(tmp_path / "out.step")
    _finish_job(window)

    assert [title for title, _text in warnings_shown] == ["Cannot export STEP"]
    assert "The solid fails the geometry validity check." in warnings_shown[0][1]
    assert not (tmp_path / "out.step").exists()


def _open_in_new_window(qapp: "QApplication", tmp_path: Path, project: Path) -> "MainWindow":
    """Open ``project`` in a second window, as a new session of the app would."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings2.ini"), QSettings.Format.IniFormat)
    second = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    assert second.open_project(project)
    _finish_job(second)
    assert second.project_path == project
    return second


@pytest.fixture
def reopened(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    """A window that opened a project with a stored solid created by another window."""
    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)
    second = _open_in_new_window(qapp, tmp_path, project)
    yield second
    dispose_window(qapp, second)


def test_opened_project_with_a_stored_solid_exports_a_valid_step(
    reopened: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from mrfoundry.cad import is_valid, make_box_with_cylinder, read_step, volume_m3

    assert reopened.has_step_solid
    assert reopened.export_step_action.isEnabled()
    output = tmp_path / "reopened.step"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(output), ""))

    assert reopened.export_step_dialog()
    _finish_job(reopened)

    shape = read_step(output)
    assert is_valid(shape)
    assert math.isclose(volume_m3(shape), volume_m3(make_box_with_cylinder()), rel_tol=REL_TOL)
    assert reopened.statusBar().currentMessage() == "STEP file written: reopened.step"


def test_opened_project_without_a_solid_disables_export_step(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    warnings_shown: list[tuple[str, str]],
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    project = tmp_path / "shell.mrcast"
    _create(window, _open_shell_step(tmp_path), project)
    warnings_shown.clear()

    second = _open_in_new_window(qapp, tmp_path, project)
    try:
        assert not second.has_step_solid
        assert not second.export_step_action.isEnabled()
        assert not second.export_step_dialog()
        assert not second.export_step(tmp_path / "out.step")
        assert not (tmp_path / "out.step").exists()
        assert warnings_shown == []
    finally:
        dispose_window(qapp, second)


def test_opened_project_asks_before_replacing_a_step_when_the_suffix_is_added(
    reopened: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    existing = tmp_path / "again.step"
    existing.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a: (str(tmp_path / "again"), ""))
    asked: list[str] = []
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)

    assert not reopened.export_step_dialog()
    assert existing.read_bytes() == b"old"
    assert reopened.export_step_dialog()
    _finish_job(reopened)

    assert asked == ["again.step already exists. Do you want to replace it?"] * 2
    assert existing.read_bytes().startswith(b"ISO-10303-21;")


def test_opened_project_typed_step_name_is_left_to_the_file_dialog(
    reopened: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    existing = tmp_path / "typed.step"
    existing.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(existing), ""))
    asked: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)

    # The file dialog already confirmed this exact name, so the window does not ask again.
    assert reopened.export_step_dialog()
    _finish_job(reopened)

    assert asked == []
    assert existing.read_bytes().startswith(b"ISO-10303-21;")


@pytest.mark.parametrize("analyzed", [False, True])
def test_export_step_refuses_a_project_file_replaced_after_loading(
    window: "MainWindow", tmp_path: Path, warnings_shown: list[tuple[str, str]], analyzed: bool
) -> None:
    import shutil

    import trimesh

    project = tmp_path / "casting.mrcast"
    _create(window, _step_model(tmp_path), project)
    if analyzed:
        assert window.start_analysis()
        _finish_job(window)
    other_model = tmp_path / "other.stl"
    trimesh.creation.box(extents=[10.0, 20.0, 30.0]).export(other_model, file_type="stl")
    other = tmp_path / "other.mrcast"
    assert window.create_project(other_model, "mm", other)
    _finish_job(window)
    assert window.open_project(project)  # the window shows the STEP project again
    _finish_job(window)
    assert window.export_step_action.isEnabled()
    shutil.copyfile(other, project)  # another program replaces the file

    assert window.export_step(tmp_path / "out.step")
    _finish_job(window)

    assert [title for title, _text in warnings_shown] == ["Cannot export STEP"]
    text = warnings_shown[0][1]
    assert "replaced by another program" in text
    # With analyses in the window, opening the project again would drop them (issue #3063).
    assert ("first save the project under another name (File > Save as)" in text) == analyzed
    assert ("Reopen it, then export again." in text) == (not analyzed)
    assert not (tmp_path / "out.step").exists()
    assert window.export_step_action.isEnabled()
    if analyzed:  # the advice of the dialog works
        assert window.save_project_as(tmp_path / "kept.mrcast")
        _finish_job(window)
        assert window.export_step(tmp_path / "out.step")
        _finish_job(window)
        assert [title for title, _text in warnings_shown[1:]] == ["Analyses not merged"]
        assert (tmp_path / "out.step").read_bytes().startswith(b"ISO-10303-21;")
