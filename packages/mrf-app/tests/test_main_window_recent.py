"""File > Open recent of the main window (:mod:`mrfoundry.app.main_window_recent`).

The behavior of the submenu is tested in ``test_recent_projects.py``; these tests check that
the ``MainWindow`` members delegate to the module.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_PROJECT = Path("part.mrcast")


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    dispose_window(qapp, created)


@pytest.mark.parametrize(
    ("method", "function", "args", "forwarded"),
    [
        ("open_recent_project", "open_recent_project", (_PROJECT,), (_PROJECT,)),
        ("clear_recent_projects", "clear_recent_projects", (), ()),
        ("_remember_project", "remember_project", (_PROJECT,), (_PROJECT,)),
        ("_update_recent_menu", "update_recent_menu", (), ()),
        ("_open_recent_entry", "open_recent_entry", (_PROJECT,), (_PROJECT, False)),
        ("_open_recent_entry", "open_recent_entry", (_PROJECT, True), (_PROJECT, True)),
    ],
)
def test_every_recent_projects_method_delegates_to_the_module(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    function: str,
    args: tuple[object, ...],
    forwarded: tuple[object, ...],
) -> None:
    from mrfoundry.app import main_window_recent

    calls: list[tuple[object, ...]] = []

    def record(*received: object) -> bool:
        calls.append(received)
        return True

    monkeypatch.setattr(main_window_recent, function, record)
    result = getattr(window, method)(*args)
    assert calls == [(window, *forwarded)]
    if method == "open_recent_project":
        assert result is True


def test_the_recent_projects_property_delegates_to_the_module(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_recent

    assert window.recent_projects == main_window_recent.recent_projects(window) == []
    calls: list[object] = []

    def record(received: object) -> list[Path]:
        calls.append(received)
        return [_PROJECT]

    monkeypatch.setattr(main_window_recent, "recent_projects", record)
    assert window.recent_projects == [_PROJECT]
    assert calls == [window]


def test_a_project_that_is_not_utf8_is_not_listed_under_another_name(
    window: "MainWindow", tmp_path: Path
) -> None:
    listed = tmp_path.resolve() / "a.mrcast"
    window._remember_project(listed)
    window._remember_project(tmp_path / "pro\udcff.mrcast")
    assert window.recent_projects == [listed]
    assert [action.text() for action in window.recent_project_actions] == ["&1 a.mrcast"]
