"""A path the system refuses to check does not look missing and raises in no slot (issue #1923).

``Path.is_file``, ``Path.is_dir`` and ``Path.exists`` raise on Python 3.13 when the system
refuses the check, and return ``False`` from Python 3.14 on. Each test runs with the methods of
the running Python and with the behavior of Python 3.14. The refusal is a patch of
``Path.stat``, which these methods call on Python 3.13 but not on 3.14.
"""

import errno
import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_MATERIALS = Path(__file__).resolve().parents[3] / "data" / "materials"

Refuse = Callable[..., None]


@pytest.fixture(params=[False, True], ids=["running-python", "python-3.14"])
def refuse(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Refuse:
    """Return a function that refuses the status of a path from then on.

    ``refuse(path, missing_first=True)`` says once that the path does not exist before it
    refuses, as when a network share is lost in between. The errors are raised by a patch: the
    superuser and Windows do not follow chmod.
    """
    refused: dict[Path, bool] = {}
    path_stat = Path.stat

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path in refused:
            code = errno.ENOENT if refused[path] else errno.EACCES
            refused[path] = False
            raise OSError(code, os.strerror(code), str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    def mode(path: Path, follow_symlinks: bool) -> int:
        try:
            return path.stat(follow_symlinks=follow_symlinks).st_mode
        except (OSError, ValueError):
            return 0

    def exists(path: Path, *, follow_symlinks: bool = True) -> bool:
        return mode(path, follow_symlinks) != 0

    def is_file(path: Path, *, follow_symlinks: bool = True) -> bool:
        return stat.S_ISREG(mode(path, follow_symlinks))

    def is_dir(path: Path, *, follow_symlinks: bool = True) -> bool:
        return stat.S_ISDIR(mode(path, follow_symlinks))

    monkeypatch.setattr(Path, "stat", refusing_stat)
    if request.param:
        monkeypatch.setattr(Path, "exists", exists)
        monkeypatch.setattr(Path, "is_file", is_file)
        monkeypatch.setattr(Path, "is_dir", is_dir)

    def start(path: Path, *, missing_first: bool = False) -> None:
        refused[path] = missing_first

    return start


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield main_window
    dispose_window(qapp, main_window)


@pytest.fixture
def uncaught(monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    """The exceptions that left a slot: PySide6 reports them through ``sys.excepthook``."""
    errors: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: errors.append(value))
    return errors


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The title and text of every message box."""
    from PySide6.QtWidgets import QMessageBox

    boxes: list[tuple[str, str]] = []

    def static_box(_parent: object, title: str, text: str, *_args: object) -> None:
        boxes.append((title, text))

    monkeypatch.setattr(QMessageBox, "information", static_box)
    monkeypatch.setattr(QMessageBox, "warning", static_box)
    # Error dialogs are QMessageBox instances shown with exec (show_error_dialog).
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: boxes.append((box.windowTitle(), box.text()))
    )
    return boxes


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


@pytest.mark.parametrize("missing_first", [False, True])
def test_the_profile_setting_gives_the_reason_of_the_system(
    tmp_path: Path, refuse: Refuse, missing_first: bool
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.profile_setting import (
        ProfileProblem,
        check_profile_setting,
        save_profile_dir,
    )

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    directory = tmp_path / "profile"
    directory.mkdir()
    stored = save_profile_dir(settings, directory)
    assert stored is not None
    refuse(stored, missing_first=missing_first)

    check = check_profile_setting(settings, public_materials_dir=_MATERIALS)

    assert check.problem is ProfileProblem.MISSING_DIRECTORY
    assert check.directory == stored
    assert check.message == str(PermissionError(errno.EACCES, "Permission denied", str(stored)))


@pytest.mark.gui
def test_a_user_guide_that_cannot_be_checked_is_reported(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refuse: Refuse,
    uncaught: list[BaseException],
    shown: list[tuple[str, str]],
) -> None:
    from mrfoundry.app import main_window as main_window_module

    index = tmp_path / "README.md"
    index.write_text("# Guide", encoding="utf-8")
    monkeypatch.setattr(main_window_module, "user_guide_dir", lambda: tmp_path)
    refuse(index)

    window.user_guide_action.trigger()

    assert uncaught == []
    assert shown == [("User guide", f"The file could not be opened: {index}")]
    assert window.help_viewer is None


@pytest.mark.gui
def test_a_guide_page_that_cannot_be_checked_is_not_called_missing(
    tmp_path: Path, refuse: Refuse, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtCore import QUrl

    from mrfoundry.app.help_viewer import LinkKind, classify_link

    guide = tmp_path.resolve()
    page = guide / "page.md"
    page.write_text("# Page", encoding="utf-8")
    refuse(page)

    index = QUrl.fromLocalFile(str(guide / "README.md"))
    kind, _resolved = classify_link(index, QUrl("page.md"), guide)

    assert kind is LinkKind.UNREADABLE
    [message] = caplog.messages
    assert os.strerror(errno.EACCES) in message


@pytest.mark.gui
def test_license_notices_that_cannot_be_checked_are_reported(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refuse: Refuse,
    uncaught: list[BaseException],
    shown: list[tuple[str, str]],
) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    from mrfoundry.app.notices import NOTICES_FOLDER, NOTICES_NAME

    notices = tmp_path.resolve() / NOTICES_FOLDER / NOTICES_NAME
    notices.parent.mkdir()
    notices.write_text("notices", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "mrfoundry.exe"))
    opened: list[QUrl] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", fake_open)
    refuse(notices)

    window.licenses_action.trigger()

    assert uncaught == []
    assert opened == []
    assert shown == [("Third-party licenses", f"The file could not be opened: {notices}")]


@pytest.mark.gui
@pytest.mark.parametrize("kind", ["report", "STEP"])
def test_an_export_error_is_shown_when_the_project_cannot_be_checked_again(
    window: "MainWindow",
    tmp_path: Path,
    refuse: Refuse,
    uncaught: list[BaseException],
    shown: list[tuple[str, str]],
    kind: str,
) -> None:
    """The export finds no project; the check while its error is reported is refused.

    Python 3.14 already gave this message without the change: a refused check read as "no file".
    """
    from mrfoundry.app.error_texts import describe_error
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "block.step"
    write_step(make_box_with_cylinder(), model)
    project = tmp_path / "open.mrcast"
    assert window.create_project(model, None, project)
    _finish_job(window)
    assert window.project_path == project
    refuse(project, missing_first=True)

    if kind == "report":
        assert window.export_report(tmp_path / "out.html")
    else:
        assert window.export_step(tmp_path / "out.step")
    _finish_job(window)

    reason = describe_error(FileNotFoundError("project file not found"))
    assert uncaught == []
    assert shown == [
        (f"Cannot export {kind}", f"The project open.mrcast could not be opened:\n{reason}")
    ]
