"""Dropping a file on the main window opens a project or starts a new one (BN14c).

The drag and drop events are synthesized (``QDragEnterEvent`` and ``QDropEvent`` with
``QMimeData`` URLs) and sent to the window's handlers, or, for the floating dock panels, to
the native window so that Qt routes them. The STL models are generated in
``tmp_path``; no CAD files are committed. The file dialogs and questions are monkeypatched.
"""

import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QMimeData, Qt
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication, QDockWidget, QWidget

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.main_window_drop import DroppedFile

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
_TITLE_SUFFIX = " - mrFOUNDRY Cast Design"


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en")
        # As in test_app_projects.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    # A test may leave unsaved changes: answer the "Unsaved changes" question with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    return path


def _stl_project(window: "MainWindow", tmp_path: Path) -> Path:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    assert window.project_path == project
    return project


def _mime(*urls: str | Path) -> "QMimeData":
    """Mime data with the URLs of a drag: a ``Path`` is a local file, a ``str`` any URL."""
    from PySide6.QtCore import QMimeData, QUrl

    data = QMimeData()
    data.setUrls(
        [QUrl.fromLocalFile(str(url)) if isinstance(url, Path) else QUrl(url) for url in urls]
    )
    return data


def _drag_enter(
    window: "MainWindow", data: "QMimeData", actions: "Qt.DropAction | None" = None
) -> "QDragEnterEvent":
    """Send a drag-enter event to the window; return it (accepted or not)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent

    event = QDragEnterEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction if actions is None else actions,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    # Accepted beforehand, so a handler that leaves it as it is does not pass as a refusal.
    event.accept()
    window.dragEnterEvent(event)
    return event


def _drop(
    window: "MainWindow", data: "QMimeData", actions: "Qt.DropAction | None" = None
) -> "QDropEvent":
    """Send a drop event to the window and process the events it posts; return it."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    event = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction if actions is None else actions,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    event.accept()
    window.dropEvent(event)
    QApplication.processEvents()  # the accepted drop is handled after the event
    return event


def _no_dialogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail on any question or file dialog; record the message boxes instead of showing them."""
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

    shown: list[str] = []

    def unexpected(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("no dialog expected")

    for owner, name in (
        (QFileDialog, "getOpenFileName"),
        (QFileDialog, "getSaveFileName"),
        (QInputDialog, "getItem"),
        (QMessageBox, "question"),
        (QMessageBox, "warning"),
        (QMessageBox, "information"),
    ):
        monkeypatch.setattr(owner, name, unexpected)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))
    return shown


def test_the_window_takes_drops_and_the_3d_view_does_not(window: "MainWindow") -> None:
    assert window.acceptDrops()
    # pyvistaqt's own handler would add a dropped mesh file to the scene.
    if window.plotter is not None:
        assert not window.plotter.acceptDrops()


def test_a_project_drag_is_accepted_and_the_drop_opens_it(
    make_window: Callable[[], "MainWindow"], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _stl_project(make_window(), tmp_path)
    window = make_window()
    assert window.project_path is None
    shown = _no_dialogs(monkeypatch)

    assert _drag_enter(window, _mime(project)).isAccepted()
    assert _drop(window, _mime(project)).isAccepted()
    _finish_job(window)

    assert window.project_path == project
    assert window.windowTitle() == "block.mrcast" + _TITLE_SUFFIX
    assert window.recent_projects == [project.resolve()]
    assert shown == []


def test_a_project_drop_asks_about_unsaved_changes_first(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    first = _stl_project(window, tmp_path)
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    second = _stl_project(window, other_dir)
    assert window.open_project(first)
    _finish_job(window)
    window.mold_top_actions["+y"].trigger()  # an unsaved change
    asked: list[str] = []

    def cancel(_parent: object, title: str, *_args: object) -> QMessageBox.StandardButton:
        asked.append(title)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)

    _drop(window, _mime(second))

    # Cancel keeps the open project and its change, as File > Open project does.
    assert asked == ["Unsaved changes"]
    assert not window.is_busy
    assert window.project_path == first
    assert window.is_modified


def test_an_stl_drop_starts_the_new_project_flow(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    model = _stl_file(tmp_path / "part.STL")
    target = tmp_path / "part-project.mrcast"
    asked: list[str] = []

    def answer_unit(
        _parent: object, title: str, label: str, items: list[str], *_args: object
    ) -> tuple[str, bool]:
        asked.append(f"{title}: {label}")
        return items[0], True

    def answer_save(_parent: object, title: str, start: str, _filters: str) -> tuple[str, str]:
        asked.append(f"{title}: {Path(start).name}")
        return str(target), ""

    monkeypatch.setattr(QInputDialog, "getItem", answer_unit)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer_save)

    assert _drag_enter(window, _mime(model)).isAccepted()
    assert _drop(window, _mime(model)).isAccepted()
    _finish_job(window)

    # The questions of File > New project from model, then the new project is open.
    assert asked == [
        "STL unit: Length unit of the coordinates in part.STL:",
        "Save the new project: part.mrcast",
    ]
    assert window.project_path == target
    assert target.is_file()
    assert window.recent_projects == [target.resolve()]


def test_cancelling_the_unit_question_of_a_dropped_stl_changes_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QInputDialog

    model = _stl_file(tmp_path / "part.stl")
    asked: list[str] = []

    def cancel(_parent: object, title: str, *_args: object) -> tuple[str, bool]:
        asked.append(title)
        return "", False

    monkeypatch.setattr(QInputDialog, "getItem", cancel)

    _drop(window, _mime(model))

    assert asked == ["STL unit"]
    assert not window.is_busy
    assert window.project_path is None
    assert window.import_result is None
    assert not (tmp_path / "part.mrcast").exists()


_ROOT = Path(Path.cwd().anchor)


@pytest.mark.parametrize(
    ("make_urls", "message"),
    [
        pytest.param(
            lambda tmp: (_stl_file(tmp / "a.stl"), _stl_file(tmp / "b.stl")),
            "Drop one file at a time.",
            id="two-files",
        ),
        pytest.param(lambda tmp: (tmp,), "{name} is not a file.", id="folder"),
        pytest.param(
            lambda tmp: (tmp / "missing.stl",), "missing.stl is not a file.", id="missing-file"
        ),
        pytest.param(
            # Too long for one path component: Path.is_file raises OSError (ENAMETOOLONG).
            lambda tmp: (tmp / f"{'x' * 300}.stl",),
            f"{'x' * 300}.stl is not a file.",
            id="name-too-long",
        ),
        pytest.param(
            # The root of the test machine ("/" or a drive such as "C:\\") has no name.
            lambda tmp: (_ROOT,),
            f"{_ROOT} is not a file.",
            id="root",
        ),
        pytest.param(
            lambda tmp: ("https://example.com/part.stl",),
            "Only files on this computer can be opened.",
            id="web-url",
        ),
        pytest.param(
            lambda tmp: (_text_file(tmp / "notes.txt"),),
            "notes.txt is neither a project (.mrcast) nor a casting model in STL or STEP format.",
            id="unknown-suffix",
        ),
        pytest.param(lambda tmp: (), "Only files can be dropped here.", id="no-url"),
    ],
)
def test_a_refused_drag_shows_no_drop_cursor_and_its_drop_changes_nothing(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_urls: Callable[[Path], tuple[str | Path, ...]],
    message: str,
) -> None:
    shown = _no_dialogs(monkeypatch)
    urls = make_urls(tmp_path)

    assert not _drag_enter(window, _mime(*urls)).isAccepted()
    assert not _drop(window, _mime(*urls)).isAccepted()

    assert not window.is_busy
    assert window.project_path is None
    assert window.import_result is None
    assert window.statusBar().currentMessage() == message.format(name=tmp_path.name)
    assert shown == []


def _text_file(path: Path) -> Path:
    path.write_text("not a model", encoding="utf-8")
    return path


_BUSY_TEXT = "Please wait until the current operation has finished, then drop the file."


@contextmanager
def _running_job(window: "MainWindow") -> Iterator[None]:
    """Run a background job that lasts until the ``with`` block ends."""
    release = threading.Event()

    def job(_report: object) -> None:
        assert release.wait(_WAIT_TIMEOUT_S)

    assert window._start_job(
        "test_job", job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        yield
    finally:
        release.set()
        _finish_job(window)


def test_a_drop_while_a_job_runs_is_refused(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _stl_project(window, tmp_path)
    model = _stl_file(tmp_path / "other.stl")
    shown = _no_dialogs(monkeypatch)

    with _running_job(window):
        assert not _drag_enter(window, _mime(project)).isAccepted()
        assert not _drag_enter(window, _mime(model)).isAccepted()
        assert not _drop(window, _mime(model)).isAccepted()
        assert window.statusBar().currentMessage() == _BUSY_TEXT

    assert window.project_path == project
    assert not (tmp_path / "other.mrcast").exists()
    assert shown == []


def test_a_drop_is_ignored_when_a_job_starts_before_it_is_handled(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.main_window_drop import DropKind, DroppedFile, open_dropped_file

    model = _stl_file(tmp_path / "part.stl")
    shown = _no_dialogs(monkeypatch)

    with _running_job(window):
        assert not open_dropped_file(window, DroppedFile(model, DropKind.MODEL))
        assert window.statusBar().currentMessage() == _BUSY_TEXT

    assert window.project_path is None
    assert shown == []


def test_drop_suffixes_come_from_the_project_suffix_and_the_reader_registry(
    tmp_path: Path,
) -> None:
    from mrfoundry.app.main_window_drop import DropKind, DroppedFile, Refusal, dropped_file

    files = {
        name: _text_file(tmp_path / name)
        for name in ("a.MRCAST", "b.stl", "c.STEP", "d.stp", "e.obj")
    }

    assert dropped_file(_mime(files["a.MRCAST"])) == DroppedFile(
        files["a.MRCAST"], DropKind.PROJECT
    )
    for name in ("b.stl", "c.STEP", "d.stp"):
        assert dropped_file(_mime(files[name])) == DroppedFile(files[name], DropKind.MODEL)
    assert dropped_file(_mime(files["e.obj"])) is Refusal.UNKNOWN_SUFFIX


@pytest.mark.parametrize("name", [".mrcast", ".MRCAST"])
def test_a_file_named_just_the_project_suffix_is_a_project_for_a_drop(
    tmp_path: Path, name: str
) -> None:
    from mrfoundry.app.main_window_drop import DropKind, DroppedFile, dropped_file

    # Such a name is kept as it is by project_output_path (New project, Save as,
    # mrf import -o), although Path(name).suffix is empty for a dot-file name.
    (tmp_path / "folder").mkdir()
    project = _text_file(tmp_path / "folder" / name)

    assert dropped_file(_mime(project)) == DroppedFile(project, DropKind.PROJECT)


@pytest.mark.parametrize("name", [".mrcast", ".MRCAST", "folder/.mrcast", "a/b/.MRCAST"])
def test_a_file_named_just_the_project_suffix_is_a_project_on_the_command_line(
    name: str,
) -> None:
    from mrfoundry.app.main import split_file_argument
    from mrfoundry.app.main_window_drop import DropKind, DroppedFile

    found, rest = split_file_argument(["-platform", "offscreen", name])

    assert found == DroppedFile(Path(name), DropKind.PROJECT)
    assert rest == ["-platform", "offscreen"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Part.MRCAST", True),
        (".mrcast", True),
        ("x/.MRCAST", True),
        ("project.zip", False),
        ("a.mrcast.zip", False),
        (".mrcast.zip", False),
        ("mrcast", False),
        ("", False),
        (".", False),
        ("/", False),
        ("..", False),
    ],
)
def test_is_project_path_follows_project_output_path(name: str, expected: bool) -> None:
    from mrfoundry.app.main_window_drop import is_project_path

    assert is_project_path(Path(name)) is expected


def test_names_without_a_file_name_are_left_on_the_command_line() -> None:
    from mrfoundry.app.main import split_file_argument

    args = ["", ".", "/", "-platform", "offscreen"]

    assert split_file_argument(args) == (None, args)


def test_the_polish_refusal_texts_are_translated(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication

    _no_dialogs(monkeypatch)
    window.set_language("pl")
    QApplication.processEvents()  # the LanguageChange event Qt posts resets the status bar

    _drop(window, _mime(_stl_file(tmp_path / "a.stl"), _stl_file(tmp_path / "b.stl")))
    assert window.statusBar().currentMessage() == "Upuść jeden plik naraz."
    _drop(window, _mime(_text_file(tmp_path / "notes.txt")))
    assert window.statusBar().currentMessage() == (
        "notes.txt nie jest ani projektem (.mrcast), ani modelem odlewu w formacie STL lub STEP."
    )


def test_a_drop_is_taken_as_a_copy_and_a_move_only_drag_is_refused(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import Qt

    # The window only reads the file: a proposed move must not make the source drop it.
    project = _stl_project(window, tmp_path)
    shown = _no_dialogs(monkeypatch)
    both = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
    data = _mime(project)
    data_drop = _mime(project)

    enter = _drag_enter(window, data, both)
    assert enter.isAccepted()
    assert enter.dropAction() == Qt.DropAction.CopyAction
    assert not _drag_enter(window, _mime(project), Qt.DropAction.MoveAction).isAccepted()
    assert not _drop(window, _mime(project), Qt.DropAction.MoveAction).isAccepted()
    assert not window.is_busy

    dropped = _drop(window, data_drop, both)
    assert dropped.isAccepted()
    assert dropped.dropAction() == Qt.DropAction.CopyAction
    _finish_job(window)
    assert window.project_path == project
    assert shown == []


# A floating dock panel is its own top-level window, and Qt routes a drag only within the
# top-level window under the cursor (#474). These tests send the events to the native window
# (``windowHandle()``), so Qt routes them as it does a real drag. They need shown windows: Qt
# routes drags only to visible widgets, and the Windows CI runners cannot show the window.
_needs_shown_window = pytest.mark.skipif(
    sys.platform == "win32", reason="the Windows CI runners cannot show the VTK window"
)


def _floating_panel(window: "MainWindow") -> "QDockWidget":
    """Show the parting plane panel and float it as its own window."""
    from PySide6.QtWidgets import QApplication

    panel = window.parting_plane_panel
    panel.show()
    panel.setFloating(True)
    QApplication.processEvents()
    assert panel.isFloating()
    assert panel.isWindow()
    assert panel.acceptDrops()  # floating, the panel takes drops and hands them to the window
    return panel


def _send_routed(
    widget: "QWidget", event_type: "type[QDragEnterEvent] | type[QDropEvent]", data: "QMimeData"
) -> bool:
    """Send a drag event over the center of ``widget`` to its native window; Qt routes it.

    Returns whether the event was accepted. The events it posts are processed.
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QApplication

    top = widget.window()
    handle = top.windowHandle()
    assert handle is not None
    event = event_type(
        QPointF(widget.mapTo(top, widget.rect().center())),
        Qt.DropAction.CopyAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(handle, event)
    QApplication.processEvents()  # the accepted drop is handled after the event
    return event.isAccepted()


def _routed_drag_and_drop(widget: "QWidget", data: "QMimeData") -> tuple[bool, bool]:
    """Drag ``data`` over the center of ``widget`` and drop it there, routed by Qt.

    Returns whether the drag-enter and the drop were accepted.
    """
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    return _send_routed(widget, QDragEnterEvent, data), _send_routed(widget, QDropEvent, data)


def _record_opened(monkeypatch: pytest.MonkeyPatch) -> list["DroppedFile"]:
    """Record the files the window would open after a drop, instead of opening them."""
    from mrfoundry.app import main_window_drop

    opened: list[DroppedFile] = []

    def record(_window: "MainWindow", dropped: "DroppedFile") -> bool:
        opened.append(dropped)
        return True

    monkeypatch.setattr(main_window_drop, "open_dropped_file", record)
    return opened


@_needs_shown_window
def test_an_stl_dropped_on_a_floating_panel_starts_the_new_project_flow(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    model = _stl_file(tmp_path / "part.stl")
    target = tmp_path / "part-project.mrcast"
    asked: list[str] = []

    def answer_unit(
        _parent: object, title: str, _label: str, items: list[str], *_args: object
    ) -> tuple[str, bool]:
        asked.append(title)
        return items[0], True

    def answer_save(_parent: object, title: str, *_args: object) -> tuple[str, str]:
        asked.append(title)
        return str(target), ""

    monkeypatch.setattr(QInputDialog, "getItem", answer_unit)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer_save)
    panel = _floating_panel(window)

    assert _routed_drag_and_drop(panel, _mime(model)) == (True, True)
    _finish_job(window)

    assert asked == ["STL unit", "Save the new project"]
    assert window.project_path == target
    assert target.is_file()


@_needs_shown_window
def test_a_refused_drag_on_a_floating_panel_stays_refused(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = _no_dialogs(monkeypatch)
    opened = _record_opened(monkeypatch)
    urls = (_stl_file(tmp_path / "a.stl"), _stl_file(tmp_path / "b.stl"))
    panel = _floating_panel(window)

    assert _routed_drag_and_drop(panel, _mime(*urls)) == (False, False)

    assert opened == []
    assert window.project_path is None
    assert shown == []


@_needs_shown_window
def test_a_drop_on_a_floating_panel_while_a_job_runs_is_refused(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    model = _stl_file(tmp_path / "part.stl")
    shown = _no_dialogs(monkeypatch)
    opened = _record_opened(monkeypatch)
    panel = _floating_panel(window)

    with _running_job(window):
        assert not _send_routed(panel, QDragEnterEvent, _mime(model))
    # The drag entered before the job started; the drop arrives while the job runs.
    assert _send_routed(panel, QDragEnterEvent, _mime(model))
    with _running_job(window):
        assert not _send_routed(panel, QDropEvent, _mime(model))
        assert window.statusBar().currentMessage() == _BUSY_TEXT

    assert opened == []
    assert window.project_path is None
    assert shown == []


@_needs_shown_window
def test_a_redocked_panel_still_passes_drops_to_the_window(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window_drop import DropKind, DroppedFile

    model = _stl_file(tmp_path / "part.stl")
    _no_dialogs(monkeypatch)
    opened = _record_opened(monkeypatch)
    panel = _floating_panel(window)
    panel.setFloating(False)
    QApplication.processEvents()
    assert not panel.isWindow()
    assert not panel.acceptDrops()  # docked, the drag goes on to the window

    assert _routed_drag_and_drop(panel, _mime(model)) == (True, True)

    assert opened == [DroppedFile(model, DropKind.MODEL)]
