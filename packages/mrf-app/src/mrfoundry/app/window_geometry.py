"""The main window's size, position and dock layout, remembered between runs.

When the main window closes, its geometry (size, position, maximized state, from
``QMainWindow.saveGeometry``) and its dock layout (where each dock panel sits and whether it
floats, from ``QMainWindow.saveState``) are stored in ``QSettings``, like the recent projects
in :mod:`mrfoundry.app.recent_projects`. A new window restores them once all its docks
exist. The functions here are plain logic over a ``QSettings``; ``mrfoundry.app.main_window``
calls them.

Whether a dock panel or a tool bar is shown is not taken from the stored layout: the window
shows its panels by what is loaded (a project, a model, an analysis), and a new window starts
with none; the tool bar holds Analyze and starts shown even if it was hidden through the
context menu. A panel that was floating is therefore restored hidden and floats again where it
was when the window shows it.

A stored value that is missing, not a byte array (for example written by hand or by another
version), damaged so that PySide cannot read it (see
:func:`mrfoundry.app.recent_projects.read_setting`) or rejected by Qt leaves the window's
default size and layout, and never raises.

When the layout cannot be written to the settings file (for example a read-only configuration
folder or a full disk), a warning names the file and the keys. Saving still returns normally,
so the window closes; the layout is lost at the next start. A save written after an earlier
failure logs nothing, although the ``QSettings`` object keeps reporting that failure (see
:func:`_sync`), as for the recent projects in :mod:`mrfoundry.app.recent_projects`.
"""

import logging
from typing import Final

from PySide6.QtCore import QByteArray, QSettings
from PySide6.QtWidgets import QDockWidget, QMainWindow, QToolBar, QWidget

from mrfoundry.app.recent_projects import read_setting

WINDOW_GEOMETRY_SETTINGS_KEY: Final = "window/geometry"
"""QSettings key that stores ``QMainWindow.saveGeometry()`` of the main window."""

WINDOW_STATE_SETTINGS_KEY: Final = "window/state"
"""QSettings key that stores ``QMainWindow.saveState()`` (the dock layout) of the main window."""

WINDOW_STATE_VERSION: Final = 1
"""Version passed to ``saveState``/``restoreState``.

Raise it when the docks change so much that an older stored layout should be ignored; Qt
then rejects the stored layout and the window keeps its default one."""

_log = logging.getLogger(__name__)


def save_window_layout(settings: QSettings, window: QMainWindow) -> None:
    """Store the geometry and the dock layout of ``window`` in ``settings``.

    A failed write to the settings file logs a warning and returns normally.
    """
    values = {
        WINDOW_GEOMETRY_SETTINGS_KEY: window.saveGeometry(),
        WINDOW_STATE_SETTINGS_KEY: window.saveState(WINDOW_STATE_VERSION),
    }
    for key, value in values.items():
        settings.setValue(key, value)
    _sync(settings, values)


def _sync(settings: QSettings, values: dict[str, QByteArray]) -> None:
    """Write ``settings`` to its file; log a warning when ``values`` did not reach it.

    The same rule as ``recent_projects._sync``: the status of a ``QSettings`` object keeps its
    first error for the life of the object, so when it is not ``NoError``, fresh settings on the
    same file decide. For an INI file they try to write the changes still pending again when
    they are created, so their status tells whether this write reached the file; where nothing
    is shared (the Windows registry), reading the values back does.
    """
    settings.sync()
    if settings.status() == QSettings.Status.NoError:
        return
    check = QSettings(settings.fileName(), settings.format())
    status = check.status()
    if status == QSettings.Status.NoError and all(
        _byte_array(read_setting(check, key)) == value for key, value in values.items()
    ):
        return
    if status == QSettings.Status.NoError:
        status = settings.status()
    _log.warning(
        "the settings file %s reports %s after saving the window layout (%s); "
        "the change may be lost at the next start",
        settings.fileName(),
        status.name,
        ", ".join(values),
    )


def restore_window_layout(settings: QSettings, window: QMainWindow) -> tuple[bool, bool]:
    """Restore the geometry and the dock layout stored in ``settings`` on ``window``.

    Call it after all docks of ``window`` exist and after its default size is set, so the
    default does not replace a restored geometry. Each dock panel and tool bar keeps whether it
    is shown.

    Returns:
        Whether the geometry and whether the dock layout were restored. ``False`` means the
        value was missing, unreadable, not a byte array or rejected by Qt; that part of the
        window was left as it was.
    """
    geometry = _byte_array(read_setting(settings, WINDOW_GEOMETRY_SETTINGS_KEY))
    geometry_restored = geometry is not None and window.restoreGeometry(geometry)
    state = _byte_array(read_setting(settings, WINDOW_STATE_SETTINGS_KEY))
    state_restored = False
    if state is not None:
        bars: list[QWidget] = [*window.findChildren(QDockWidget), *window.findChildren(QToolBar)]
        hidden = {bar: bar.isHidden() for bar in bars}
        state_restored = window.restoreState(state, WINDOW_STATE_VERSION)
        for bar, was_hidden in hidden.items():
            bar.setHidden(was_hidden)
    return geometry_restored, state_restored


def _byte_array(value: object) -> QByteArray | None:
    """Return ``value`` as a non-empty ``QByteArray``, or ``None`` for any other value."""
    if isinstance(value, bytes):
        value = QByteArray(value)
    if isinstance(value, QByteArray) and not value.isEmpty():
        return value
    return None
