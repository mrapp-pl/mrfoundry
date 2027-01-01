"""The size and the position at which a secondary window of the app opens.

Qt gives a window the size that it is asked for, also when the screen is smaller, and it centers
only dialogs on their parent. So a window that is not a dialog could open on another screen than
its parent, or reach below the lower edge. :func:`fit_to_screen` prevents both.
"""

from typing import Final

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QWidget

__all__ = ["fit_to_screen"]

# Room for the window frame when the size is limited to the screen: the borders left and right,
# and the title bar with the lower border. The frame's own size is not known until the window
# is shown.
_FRAME_SIZE_PX: Final = (16, 40)
# How far a window moves right and down at a time while it would hide another one.
_CASCADE_STEP_PX: Final = 32
# How much of the upper left corner of another window stays in sight. Less than a step, because
# Qt can report a place 1 px away from the one it was given when the screen is scaled.
_IN_SIGHT_PX: Final = _CASCADE_STEP_PX // 2


def fit_to_screen(window: QWidget, default_size_px: tuple[int, int]) -> None:
    """Set the default size, or less where the screen has no room, and center on the parent.

    Call it before the window is first shown. The screen is that of the parent. A window without a
    parent gets only the size.

    The other windows of the parent have the same center. The new one moves right and down until
    the upper left corner of each of them is in sight. Where the screen has no room for that, it
    is centered and can hide them.

    A window that needs more room than its screen has grows to its least size when it is shown. It
    starts at the upper left edges then, so its title bar can be reached.

    Args:
        window: The window.
        default_size_px: Width and height without the window frame.
    """
    parent = window.parentWidget()
    available = (parent or window).screen().availableGeometry()
    frame = QSize(*_FRAME_SIZE_PX)
    size = QSize(*default_size_px).boundedTo(available.size() - frame)
    window.resize(size)
    if parent is None:
        return
    outer = QRect(QPoint(0, 0), size + frame)
    outer.moveCenter(parent.window().frameGeometry().center())
    outer = _moved_inside(outer, available)
    direct = Qt.FindChildOption.FindDirectChildrenOnly
    corner = QPoint(_IN_SIGHT_PX, _IN_SIGHT_PX)
    corners = [
        other.pos() + corner
        for other in parent.findChildren(QWidget, options=direct)
        if other is not window
        and other.windowType() == Qt.WindowType.Window
        and other.isVisible()
        and not other.isMinimized()
    ]
    place = outer
    while any(place.contains(point) for point in corners):
        step = QPoint(_CASCADE_STEP_PX, _CASCADE_STEP_PX)
        further = _moved_inside(place.translated(step), available)
        if further == place:  # in the corner of the screen
            place = outer
            break
        place = further
    window.move(place.topLeft())


def _moved_inside(outer: QRect, available: QRect) -> QRect:
    """``outer`` moved into ``available``; what is too large starts at the left or upper edge."""
    moved = QRect(outer)
    moved.moveRight(min(moved.right(), available.right()))
    moved.moveBottom(min(moved.bottom(), available.bottom()))
    moved.moveLeft(max(moved.left(), available.left()))
    moved.moveTop(max(moved.top(), available.top()))
    return moved
