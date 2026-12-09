"""Shared teardown for the GUI test fixtures that create a ``MainWindow`` (#244).

``close()`` alone only hides the window: the Qt object, its widgets and its VTK plotter stay
alive until the process ends, so every test of a window-heavy file added to the resident set
(``test_app_projects.py`` needed about 5.3 GB). ``dispose_window`` also schedules the deletion
and delivers the deferred-delete event, which a plain ``processEvents`` does not do outside
an event loop.
"""

from __future__ import annotations

import gc
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget


def dispose_window(qapp: QApplication, window: QWidget) -> None:
    """Close ``window``, delete it, and run the pending events and the deferred delete."""
    from PySide6.QtCore import QEvent
    from shiboken6 import isValid

    if not isValid(window):
        return
    window.close()
    window.deleteLater()
    qapp.processEvents()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    gc.collect()
