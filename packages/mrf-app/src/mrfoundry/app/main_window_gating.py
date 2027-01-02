"""Gating calculation of the main window: its two panels, its job and the ingate markers.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern of
:mod:`mrfoundry.app.main_window_zones`: module-level functions that take the window as their first
argument, ``MainWindow`` imported only for type checking, and translated texts in the
``MainWindow`` context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls. There
is no formula here: every number comes from :func:`mrfoundry.workflow.calculate_gating`.

What belongs together
---------------------

A calculation takes a :class:`GatingRequest`: the shown casting mesh, the mold top of the project
and the inputs of :class:`~mrfoundry.app.gating_input_panel.GatingInputPanel`. The window keeps the
request of the result it shows. :func:`update_gating` runs whenever something may have changed, and
removes the result as soon as the request of the moment is another one. An old result therefore
never stands next to new inputs, whichever way they changed; a note says why it is gone.

Room for the 3D view
--------------------

The panels are tabs of the Casting model panel, so they only widen the right side: to the width of
the wider panel, or to that of the three tabs with their full titles, which is more in Polish
(:class:`_TabWidthKeeper`). Left to itself, Qt gives the tabs no width of their own and shortens
the titles.

The Workflow steps panel is so wide that in a window of the default size little would be left
between the two sides, so it is closed then, and the status bar says so
(:func:`show_gating_inputs`).

The keyboard focus
------------------

Qt lets a panel behind another tab keep the focus, so a key press could change an input that nobody
sees. When one of the two panels, or a panel beside them (Risers, Gating system, Chills), covers the
one with the focus, it therefore takes the focus over, on its scroll area: the arrow keys scroll the
panel there and change nothing. Tab also reaches the fields of a covered panel, which then comes to
the front (:class:`_FocusKeeper`). The scroll area also has the focus while the button that
calculates is disabled, because Qt would give it to the next input field.

The input panel stays in front of the result while the user works in it: when an input was changed
while the calculation ran, or when the user went to another field meanwhile. The next keys belong
to that field. The status bar then says that the result is there, or to calculate again.

Placing the ingates moves the focus to the 3D view. Esc gives it back to the button that started
the placing, if the 3D view still has it and the input panel can be seen. No other end of the
placing moves the focus.

The gate level
--------------

As in ``mrf gating``, an empty gate level is taken from the parting plane of the project. The input
panel says so below the field before the calculation, and the result panel says for every result
which of the two levels it used.

Both levels are heights along the mold top. When it changes, levels that are entered already have to
be edited or confirmed in the input panel before the next calculation; until then the panel gives
no inputs, and both panels and the status tip of the menu entry say why.

The ingates
-----------

The rows of the input panel are the one list of ingates. An
:class:`~mrfoundry.app.ingate_picking.IngatePicker` shows their points as markers with the same
numbers and hands back the points that the user places, moves or deletes in the 3D view. A picker
belongs to one drawn model, so a new one is made when the model is drawn anew.

The risers
----------

The button in the section "Risers" of the input panel fills in the volumes of the risers in the
panel "Risers" (:func:`fill_riser_volumes`). Nothing else does. When that list changes, the input
panel is told its volumes and says that its own are those of an earlier list
(:func:`show_listed_riser_volumes`).

The inputs belong to a casting: when the window shows another one, they are emptied. The user was
asked about unsaved inputs before (``MainWindow.maybe_save_changes``), and cannot enter new ones
until the other casting is there.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final, cast

from PySide6.QtCore import QByteArray, QCoreApplication, QObject, QSettings, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QLineEdit,
    QTabBar,
    QWidget,
)

from mrfoundry.app.chill_panel import ChillPanel
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.gating_input_panel import GatingInputPanel
from mrfoundry.app.gating_parts_panel import GatingPartsPanel
from mrfoundry.app.gating_result_panel import GatingResultPanel
from mrfoundry.app.ingate_picking import IngatePicker, Point
from mrfoundry.app.main_window_profile import refresh_profile
from mrfoundry.app.main_window_project import JOB_CREATE_PROJECT, JOB_IMPORT, JOB_OPEN_PROJECT
from mrfoundry.app.number_text import localize_number
from mrfoundry.app.recent_projects import read_setting
from mrfoundry.app.riser_panel import RiserPanel
from mrfoundry.app.riser_rows import riser_volume_m3
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY
from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, format_significant, m_to_mm
from mrfoundry.core.validity import Result
from mrfoundry.geometry import VOLUME_UNRELIABLE_CODES, SurfaceMesh
from mrfoundry.workflow import (
    GatingCalculation,
    GatingInputs,
    ImportResult,
    StageReporter,
    calculate_gating,
)

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = [
    "JOB_GATING",
    "GatingRequest",
    "GatingState",
    "add_gating_panels",
    "calculate",
    "close_gating",
    "fill_riser_volumes",
    "gating_error_text",
    "is_loading",
    "model_replaced",
    "on_ingate_placed",
    "on_placing_changed",
    "open_gating_inputs",
    "place_ingates",
    "place_panels_after_restore",
    "retranslate_gating_actions",
    "show_gating_inputs",
    "show_gating_result",
    "show_listed_riser_volumes",
    "show_tab",
    "stop_placing_without_panel",
    "update_gating",
]

_log = logging.getLogger(__name__)

JOB_GATING: Final = "gating"
"""Analysis > Calculate gating system: the gating calculation, which stores nothing."""

_LOADING_JOBS: Final = (JOB_IMPORT, JOB_CREATE_PROJECT, JOB_OPEN_PROJECT)
"""The jobs that end with another casting, which empties the input panel."""
_MIN_VIEW_WIDTH_PX: Final = 400
"""With a narrower 3D view the Workflow steps panel is closed, to have room to place ingates."""
_DISTANCE_DIGITS: Final = 4
"""Significant digits of the distance an ingate was moved, as ``mrf gating`` prints it."""


@dataclass(frozen=True)
class GatingRequest:
    """Everything one calculation depends on. Two requests with different meshes are never equal."""

    mesh: SurfaceMesh
    up: tuple[float, float, float]
    inputs: GatingInputs
    from_parting_plane: bool
    """Whether the gate level is that of the parting plane, because the field is empty."""


@dataclass
class GatingState:
    """What the window remembers about the gating calculation besides its panels."""

    shown: GatingRequest | None = None
    """The request of the result in the result panel."""
    outdated: bool = False
    """Whether a result was removed, or not shown, because something it depends on changed."""
    picker: IngatePicker | None = None
    window_ends_placing: bool = False
    """Whether the window itself is ending the placing, and not Esc in the picker."""
    focus_goes_to_button: bool = False
    """Whether the scroll area of the input panel has the focus in place of the disabled button."""
    focus_at_start: QWidget | None = None
    """What had the focus of the window when the calculation had started."""


# -- panels and actions ----------------------------------------------------------------


type _TabPanel = GatingInputPanel | GatingResultPanel | RiserPanel | GatingPartsPanel | ChillPanel


def _tab_panels(window: MainWindow) -> tuple[_TabPanel, ...]:
    """The panels that are tabs of the Casting model panel, in the order of the tabs."""
    return (
        window.gating_input_panel,
        window.gating_result_panel,
        window.riser_panel,
        window.gating_parts_panel,
        window.chill_panel,
    )


def add_gating_panels(window: MainWindow) -> None:
    """Create the two panels, hidden, as tabs of the Casting model panel.

    The panels Risers, Gating system and Chills, which are there already
    (:mod:`mrfoundry.app.main_window_risers`, :mod:`mrfoundry.app.main_window_gating_parts`,
    :mod:`mrfoundry.app.main_window_chills`), become the tabs after them.

    As tabs they take no room from the 3D view but the width of the wider panel or of the tabs.
    """
    window.gating_input_panel = GatingInputPanel(window)
    window.gating_input_panel.project_path = lambda: window._project_path
    window.gating_result_panel = GatingResultPanel(window)
    for panel in (window.gating_input_panel, window.gating_result_panel):
        panel.scroll_area.prefers_minimum_width = True
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
        panel.hide()
        panel.decimal_point = window.decimal_point
        _put_scroll_area_before_body(panel)
    for later in (window.riser_panel, window.gating_parts_panel, window.chill_panel):
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, later)
        later.hide()
    _stack_panels(window)
    _TabWidthKeeper(window)
    _FocusKeeper(window)
    window.gating_result_panel.warning_text = window.field_panel.warning_message
    window.gating_inputs_action = QAction(window)
    window.calculate_gating_action = QAction(window)
    window.export_gating_action = QAction(window)
    window.gating_input_panel.inputs_changed.connect(window._update_gating)
    window.gating_input_panel.calculation_requested.connect(window.calculate_gating)
    window.gating_input_panel.placing_requested.connect(window._place_ingates)
    window.gating_input_panel.riser_volumes_requested.connect(lambda: fill_riser_volumes(window))
    window.riser_panel.risers_changed.connect(lambda: show_listed_riser_volumes(window))
    window.gating_input_panel.toggleViewAction().triggered.connect(window._on_gating_inputs_toggled)
    window.gating_result_panel.toggleViewAction().triggered.connect(
        window._on_gating_result_toggled
    )


class _TabWidthKeeper(QObject):
    """Calls :func:`_fit_width_to_tabs` whenever the tabs may have changed.

    Create it once the window has all its panels.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        # Qt reports the panels one by one while it changes the tabs: wait for all of them.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._on_panels_changed)
        for panel in window.findChildren(QDockWidget):
            panel.visibilityChanged.connect(self._on_change)
            panel.windowTitleChanged.connect(self._on_change)

    def _on_change(self, _new: bool | str) -> None:
        self._timer.start()

    def _on_panels_changed(self) -> None:
        if not self._window._closed:
            _fit_width_to_tabs(self._window)


class _FocusKeeper(QObject):
    """Keeps the keyboard focus out of a panel of :func:`_tab_panels` behind another tab.

    A child of the window, so that Qt ends its connection to the application with the window.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._panels = _tab_panels(window)
        # Qt reports the panel that is covered before the one in front: wait for both.
        self._tab_timer = QTimer(self)
        self._tab_timer.setSingleShot(True)
        self._tab_timer.setInterval(0)
        self._tab_timer.timeout.connect(self._on_tab_changed)
        for panel in self._panels:
            panel.visibilityChanged.connect(self._on_visibility_changed)
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        app.focusChanged.connect(self._on_focus_changed)

    def _on_visibility_changed(self, _visible: bool) -> None:
        self._tab_timer.start()

    def _on_tab_changed(self) -> None:
        if self._window._closed or self._covered_panel() is None:
            return
        for panel in self._panels:
            if not panel.isFloating() and not panel.visibleRegion().isEmpty():
                _take_covered_focus(self._window, panel)
        _drop_covered_focus(self._window)

    def _on_focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        # Without a new widget the window may be about to go: it can be destroyed without closing.
        if new is None or self._window._closed:
            return
        panel = self._covered_panel()
        if panel is None:
            return
        if self._window.is_busy:  # Qt moved the focus on from a field that the job disabled
            _drop_covered_focus(self._window)
        else:
            panel.raise_()

    def _covered_panel(self) -> QDockWidget | None:
        """The panel that has the focus behind another tab."""
        focused = _covered_focus(self._window)
        if focused is None:
            return None
        return next((panel for panel in self._panels if panel.isAncestorOf(focused)), None)


def _put_scroll_area_before_body(panel: GatingInputPanel | GatingResultPanel) -> None:
    """Let Tab go from the scroll area into the panel: Qt puts it after everything in it."""
    body = panel.scroll_area.widget()
    assert body is not None
    stops: list[QWidget] = [panel.scroll_area]
    widget = body.nextInFocusChain()
    while widget is not None and body.isAncestorOf(widget):
        if widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
            stops.append(widget)
        widget = widget.nextInFocusChain()
    for before, after in itertools.pairwise(stops):
        QWidget.setTabOrder(before, after)


def _stack_panels(window: MainWindow) -> None:
    before: QDockWidget = window.model_panel
    for panel in _tab_panels(window):
        window.tabifyDockWidget(before, panel)
        before = panel


def _fit_width_to_tabs(window: MainWindow) -> None:
    """Make the gating panels at least as wide as the tabs below them with their full titles.

    That holds only while no other panel is among the tabs of the gating panels and the Casting
    model panel: more tabs could take too much of the 3D view, so Qt shortens them as usual. The
    width is a minimum of the panels and not of the tab bar, because a tab bar with a minimum
    would widen the dock area for another panel before this function runs again.
    """
    panels = (window.gating_input_panel, window.gating_result_panel)
    others = {
        panel.windowTitle()
        for panel in window.findChildren(QDockWidget)
        if panel not in (window.model_panel, *panels)
    }
    widths_px: dict[str, int] = {}
    # The tab bars of the dock areas are children of the window itself.
    for bar in window.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly):
        titles = {bar.tabText(index) for index in range(bar.count())}
        if len(titles) > 1 and titles.isdisjoint(others):
            widths_px |= dict.fromkeys(titles, bar.sizeHint().width())
    for panel in panels:
        panel.setMinimumWidth(widths_px.get(panel.windowTitle(), 0))


def place_panels_after_restore(window: MainWindow, settings: QSettings) -> None:
    """Make the panels tabs again when the restored dock layout is older than they are.

    Qt puts a panel that the stored layout does not know below the others, where it gets hardly
    any height. A layout that has the panels is the choice of the user and stays.
    """
    stored = read_setting(settings, WINDOW_STATE_SETTINGS_KEY)
    if not isinstance(stored, QByteArray):
        return
    # Qt writes the object name of every panel into the layout, in UTF-16.
    if window.gating_input_panel.objectName().encode("utf-16-be") not in stored.data():
        _stack_panels(window)
        return
    for before, panel in itertools.pairwise(_tab_panels(window)[1:]):
        if panel.objectName().encode("utf-16-be") not in stored.data():
            window.tabifyDockWidget(before, panel)


def retranslate_gating_actions(window: MainWindow) -> None:
    """Set the menu texts of the gating actions in the current language."""
    window.gating_inputs_action.setText(QCoreApplication.translate("MainWindow", "&Gating inputs"))
    window.gating_inputs_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Enter the inputs of the gating calculation; they are not saved in the project",
        )
    )
    window.calculate_gating_action.setText(
        QCoreApplication.translate("MainWindow", "Calculate gating &system")
    )
    window.export_gating_action.setText(
        QCoreApplication.translate("MainWindow", "&Export gating calculation...")
    )
    window.export_gating_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Write the shown gating calculation to an HTML or PDF file "
            "(available when the panel Gating calculation has a result)",
        )
    )


def open_gating_inputs(window: MainWindow) -> None:
    """Show the input panel for a menu entry, with the values of the foundry profile as it is now.

    The profile directory can have been changed since the last check, and the simulation reads it
    at every estimate.
    """
    refresh_profile(window)
    show_gating_inputs(window)


def show_gating_inputs(window: MainWindow) -> str:
    """Show the input panel in front of the panels it shares its place with.

    When that leaves too little of the 3D view, the Workflow steps panel is closed; the View menu
    shows it again. Return the message about that, or an empty text.
    """
    return show_tab(window, window.gating_input_panel)


def show_gating_result(window: MainWindow) -> str:
    """Show the result panel in front, with room for the 3D view; return what was closed for it."""
    return show_tab(window, window.gating_result_panel)


def show_tab(window: MainWindow, panel: _TabPanel) -> str:
    """Show ``panel`` in front, with room for the 3D view; return what was closed for it."""
    panel.show()
    panel.raise_()
    closed = _make_room_for_the_view(window)
    _take_covered_focus(window, panel)
    return closed


def _covered_focus(window: MainWindow) -> QWidget | None:
    """The widget with the focus of the window, if it is in a panel that is behind another one."""
    focused = window.focusWidget()
    if focused is None or not window.isVisible() or window.isMinimized():
        return None
    for panel in window.findChildren(QDockWidget):
        if panel.isAncestorOf(focused):
            return focused if panel.visibleRegion().isEmpty() else None
    return None


def _drop_covered_focus(window: MainWindow) -> None:
    """Take the focus from a widget that nobody sees; the next keys then go to no field."""
    covered = _covered_focus(window)
    if covered is not None:
        covered.clearFocus()


def _take_covered_focus(window: MainWindow, panel: _TabPanel) -> None:
    """Give the focus to ``panel``, just shown, if nothing has it or nobody sees what has it."""
    if _covered_focus(window) is None and window.focusWidget() is not None:
        return
    if panel.isFloating():  # a window with a focus of its own
        _drop_covered_focus(window)
    else:
        panel.scroll_area.setFocus()


def _make_room_for_the_view(window: MainWindow) -> str:
    """Close the Workflow steps panel if the 3D view is too narrow; return the message about it."""
    layout, view, steps = window.layout(), window.centralWidget(), window.workflow_steps_panel
    if layout is None or view is None or not window.isVisible():
        return ""
    _fit_width_to_tabs(window)
    layout.activate()  # the widths are those from before the show until then
    if view.width() >= _MIN_VIEW_WIDTH_PX or steps.isHidden() or steps.isFloating():
        return ""
    steps.hide()
    layout.activate()
    left = window.project_panel
    window.resizeDocks([left], [left.minimumSizeHint().width()], Qt.Orientation.Horizontal)
    message = QCoreApplication.translate(
        "MainWindow",
        "The panel Workflow steps was closed to make room for the 3D view. The View menu shows it "
        "again.",
    )
    window.statusBar().showMessage(message)
    return message


# -- state -----------------------------------------------------------------------------


def _request(window: MainWindow) -> GatingRequest | None:
    """The calculation the state of the window asks for, or ``None`` if something is missing."""
    orientation, mesh = window.mold_orientation, window._surface_mesh
    inputs = window.gating_input_panel.inputs()
    if orientation is None or mesh is None or inputs is None:
        return None
    return GatingRequest(
        mesh=mesh,
        up=orientation.up,
        inputs=inputs,
        from_parting_plane=window.gating_input_panel.takes_offered_gate_level,
    )


def is_loading(window: MainWindow) -> bool:
    """Whether a job runs that ends with another casting."""
    return window.is_busy and window._worker_kind in _LOADING_JOBS


def _missing_text(window: MainWindow, request: GatingRequest | None) -> str:
    """What the user has to do before the calculation, or an empty text."""
    if request is not None:
        return ""
    loaded = window._loaded_project
    if loaded is None or loaded.project.casting_model is None:
        return QCoreApplication.translate(
            "MainWindow",
            "To calculate, open a project or save the model as one: the calculation needs the "
            "mold top, which belongs to a project.",
        )
    if window.mold_orientation is None:
        return QCoreApplication.translate(
            "MainWindow", "To calculate, choose the mold top in the Orientation menu first."
        )
    if window.gating_input_panel.levels_need_check:
        return QCoreApplication.translate(
            "MainWindow",
            "To calculate, check the levels in the panel Gating inputs: they were entered for "
            "another mold top.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "To calculate, fill in the panel Gating inputs: what is missing or wrong is named below "
        "each field.",
    )


def update_gating(window: MainWindow) -> None:
    """Bring the panels, the actions and the markers in line with the state of the window.

    Called whenever an input, the project or its mold settings, the model or the running job may
    have changed. A result that does not belong to the state any more is removed.
    """
    if window._closed:
        return
    state, panel = window._gating, window.gating_input_panel
    plane = window.parting_plane
    panel.set_mold_top(window.mold_orientation, window.parting_plane_range_m())
    panel.set_offered_gate_level(None if plane is None else plane.offset_m)
    check, loaded = window._profile_check, window._loaded_project
    panel.set_profile(
        None if check is None else check.profile,
        None if loaded is None else loaded.project.alloy_id,
        _casting_volume_m3(window),
    )
    request = _request(window)
    if state.shown is not None and state.shown != request:
        state.shown = None
        state.outdated = True
        window.gating_result_panel.set_result(None)
    window.gating_result_panel.set_note(_note(window))

    missing = _missing_text(window, request)
    can_calculate = request is not None and not window.is_busy
    _set_calculation_state(window, can_calculate, missing)
    loading = is_loading(window)
    panel.set_editable(not loading)
    if loading and state.picker is not None:
        _stop_placing(window, state.picker)
    window.gating_inputs_action.setEnabled(window._import_result is not None)
    window.calculate_gating_action.setEnabled(can_calculate)
    window.calculate_gating_action.setStatusTip(
        missing
        or QCoreApplication.translate(
            "MainWindow",
            "Calculate the choke, the areas and the ingate velocities; the result is not saved "
            "in the project",
        )
    )
    window.export_gating_action.setEnabled(state.shown is not None and not window.is_busy)
    window.export_report_with_gating_action.setEnabled(
        state.shown is not None and not window.is_busy
    )
    tip = _report_tip(window)
    window.export_report_with_gating_action.setStatusTip(tip)
    window.export_report_with_gating_action.setToolTip(tip)
    _show_markers(window)


def _report_tip(window: MainWindow) -> str:
    """What the export of the report with the calculation does, or why it is not available."""
    if window._gating.shown is not None:
        return QCoreApplication.translate(
            "MainWindow",
            "Write an HTML or PDF report of the open project as saved in its file, with the shown "
            "gating calculation",
        )
    if window._gating.outdated:
        return _note(window)
    return QCoreApplication.translate(
        "MainWindow",
        "Not available: the panel Gating calculation has no result. Use Analysis > Calculate "
        "gating system first.",
    )


def _casting_volume_m3(window: MainWindow) -> float | None:
    """The volume of the casting, or ``None`` when the import found that it is not reliable."""
    result = window._import_result
    if result is None or not result.mesh.is_watertight:
        return None
    if any(warning.code in VOLUME_UNRELIABLE_CODES for warning in result.warnings):
        return None
    return result.mesh.volume_m3


def _set_calculation_state(window: MainWindow, enabled: bool, reason: str) -> None:
    """Enable or disable the button that calculates, without its focus going to an input field."""
    state, panel = window._gating, window.gating_input_panel
    focused = panel.window().focusWidget()
    if focused is panel.calculate_button and not enabled:
        panel.scroll_area.setFocus()
        state.focus_goes_to_button = True
    elif focused is not panel.scroll_area:
        state.focus_goes_to_button = False
    panel.set_calculation_state(enabled, reason)
    if enabled and state.focus_goes_to_button:
        panel.calculate_button.setFocus()
        state.focus_goes_to_button = False


def model_replaced(window: MainWindow, result: ImportResult) -> None:
    """Empty both panels, because the window is about to show the casting model ``result``.

    Not when it is the model shown already, which File > Save as has stored in a new project.
    """
    if result is window._import_result:
        return
    window.gating_input_panel.clear()
    window._gating.shown = None
    window._gating.outdated = False
    window.gating_result_panel.set_result(None)
    window.gating_result_panel.set_note("")
    window.gating_result_panel.hide()
    if not all(panel.isHidden() for panel in _tab_panels(window)):
        _make_room_for_the_view(window)  # a project has just brought the Workflow steps back


def close_gating(window: MainWindow) -> None:
    """Remove the markers before the 3D view closes."""
    picker, window._gating.picker = window._gating.picker, None
    if picker is not None:
        picker.remove()


# -- calculation -----------------------------------------------------------------------


def _run(request: GatingRequest, _report_stage: StageReporter) -> Result[GatingCalculation]:
    """The background job: it gets everything as arguments and does not touch the window."""
    return calculate_gating(request.mesh, request.up, request.inputs)


def calculate(window: MainWindow) -> bool:
    """Calculate the gating system in the background; nothing is stored.

    Returns whether the job started: ``False`` while another job runs, when the mold top or an
    input is missing, and while the levels wait for a check. The action and the button are disabled
    then, and a text in the input panel says what to do.
    """
    window.parting_plane_panel.commit_pending_input()
    request = _request(window)
    if window.is_busy or request is None:
        return False
    started = window._start_job(
        JOB_GATING,
        partial(_run, request),
        on_success=partial(_on_succeeded, window, request),
        on_failure=partial(_on_failed, window, request),
    )
    _drop_covered_focus(window)
    window._gating.focus_at_start = window.focusWidget()
    return started


def _on_succeeded(window: MainWindow, request: GatingRequest, result: object) -> None:
    assert isinstance(result, Result)
    state, panel = window._gating, window.gating_result_panel
    # The inputs can be edited while the job runs: a result of the old ones is not shown.
    current = request == _request(window)
    state.shown = request if current else None
    state.outdated = not current
    panel.set_result(cast("Result[GatingCalculation]", result) if current else None)
    panel.set_note(_note(window))
    if not current:
        _show_outdated(window)
        return
    closed = _show_beside_field(window) if _entered_field(window) else show_gating_result(window)
    done = QCoreApplication.translate(
        "MainWindow", "Gating system calculated. Warnings: {count}."
    ).format(count=len(result.warnings))
    window._job_done_message = f"{done} {closed}".rstrip()


def _works_in_inputs(window: MainWindow) -> bool:
    """Whether the focus of the window is in the input panel, and the panel can be seen."""
    focused = window.focusWidget()
    if focused is None or not window.gating_input_panel.isAncestorOf(focused):
        return False
    return _covered_focus(window) is None


def _entered_field(window: MainWindow) -> bool:
    """Whether the user went to a field of the visible input panel while the job ran."""
    focused = window.focusWidget()
    is_field = isinstance(focused, QLineEdit | QComboBox)
    return is_field and focused is not window._gating.focus_at_start and _works_in_inputs(window)


def _show_beside_field(window: MainWindow) -> str:
    """Show the result panel without covering the inputs; return what was closed for it."""
    window.gating_result_panel.show()  # not raised: as a tab it stays behind the inputs
    return _make_room_for_the_view(window)


def _show_outdated(window: MainWindow) -> None:
    """Say that the inputs changed while the job ran, without covering the ones being edited."""
    closed = _show_beside_field(window) if _works_in_inputs(window) else show_gating_result(window)
    window._job_done_message = f"{_note(window)} {closed}".rstrip()


def _note(window: MainWindow) -> str:
    """The lines above the result: what the user must know about where it comes from."""
    state, result = window._gating, window.gating_result_panel.result
    if state.shown is None or result is None:
        lines = []
        if state.outdated:
            removed = QCoreApplication.translate(
                "MainWindow",
                "The result was removed: an input, the model, the mold top or the parting plane "
                "has changed since.",
            )
            lines.append(removed)
        if window.gating_input_panel.levels_need_check:
            check = QCoreApplication.translate(
                "MainWindow",
                "The levels in the panel Gating inputs were entered for another mold top. Correct "
                "or confirm them there before you calculate again.",
            )
            lines.append(check)
        elif state.outdated:
            lines.append(QCoreApplication.translate("MainWindow", "Calculate again."))
        return " ".join(lines)
    if state.shown.from_parting_plane:
        level = QCoreApplication.translate(
            "MainWindow",
            "The reference gate level is the height of the parting plane of the project, because "
            "the field in the panel Gating inputs is empty.",
        )
    else:
        level = QCoreApplication.translate(
            "MainWindow", "The reference gate level is the one entered in the panel Gating inputs."
        )
    distances = [
        QCoreApplication.translate("MainWindow", "ingate {number}: {distance} mm").format(
            number=number,
            distance=_distance_text(ingate.snapped.snap_distance_m, window.decimal_point()),
        )
        for number, ingate in enumerate(result.value.ingates, start=1)
    ]
    moved = QCoreApplication.translate(
        "MainWindow",
        "Every ingate point is moved to the nearest point of the casting surface. Distances: "
        "{distances}.",
    ).format(distances="; ".join(distances))
    return f"{level}\n{moved}"


def _distance_text(distance_m: float, decimal_point: str) -> str:
    distance_mm = m_to_mm(display_zero(distance_m, LENGTH_ZERO_BELOW_M))
    return localize_number(format_significant(distance_mm, _DISTANCE_DIGITS), decimal_point)


# -- errors ----------------------------------------------------------------------------


def _on_failed(window: MainWindow, request: GatingRequest, error: BaseException) -> None:
    log_error(_log, "calculating the gating system", error)
    window._gating.outdated = request != _request(window)
    window.gating_result_panel.set_note(_note(window))
    if window._gating.outdated:  # the reason may be corrected already
        _show_outdated(window)
        return
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Gating calculation failed"),
        QCoreApplication.translate(
            "MainWindow", "The gating system could not be calculated:\n{reason}"
        ).format(reason=gating_error_text(error, window.decimal_point())),
        error,
    )
    _return_to_inputs(window)


def _return_to_inputs(window: MainWindow) -> None:
    """Show the inputs with the focus in their panel, to correct them after an error."""
    panel = window.gating_input_panel
    window._job_done_message = show_gating_inputs(window) or None
    panel.activateWindow()  # the dialog leaves the main window active, not a floating panel
    focused = panel.window().focusWidget()
    if focused is None or focused is panel.scroll_area or not panel.isAncestorOf(focused):
        panel.scroll_area.setFocus()
        window._gating.focus_goes_to_button = True  # when the job has ended


_NUMBER: Final = r"[-+0-9.e]+"


def gating_error_text(error: BaseException, decimal_point: str) -> str:
    """Return why the calculation failed, in the UI language where the reason is a known one.

    ``calculate_gating`` raises a plain ``ValueError`` with an English message for an input it
    refuses. The messages that an engineer can cause from the input panel are recognized by their
    text; the tests raise each of them with the real calculation. Any other message is shown as it
    is, never left out.
    """
    if not isinstance(error, ValueError):
        return describe_error(error)
    message = str(error)
    for pattern, text in _known_reasons():
        found = re.search(pattern, message)
        if found is not None:
            return text(found.groupdict(), decimal_point)
    return QCoreApplication.translate(
        "MainWindow", "The calculation refused an input. Its message, in English: {message}"
    ).format(message=message)


type _Text = Callable[[dict[str, str], str], str]


def _known_reasons() -> tuple[tuple[str, _Text], ...]:
    """The messages of the calculation, each as a pattern with the text shown for it."""
    return (
        (rf"^the fractions of flow_split add up to (?P<total>{_NUMBER}), not 1$", _split_text),
        (r"^the gating ratio \S+ chokes at the (?P<choke>[a-z ]+), but an? ", _choke_text),
        (r"^the gating ratio \S+ does not grow downstream", _not_growing_text),
        (r"does not reach the bottom of the casting|reaches no part", _no_metal_text),
        (r"surface mesh does not (enclose|bound)|does not bound a casting", _open_mesh_text),
        (r"^filter_count = \d+ is above (?P<limit>\d+)", _count_text),
        (r"^the number of ingates, \d+, must be from 1 to (?P<limit>\d+)", _count_text),
        (r"floating-point range|must be a normal float|float range|float type", _range_text),
    )


def _split_text(found: dict[str, str], decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "The fractions of the flow through the ingates add up to {total}, not to 1. Correct them, "
        "or empty all of them to split the flow by the areas.",
    ).format(total=localize_number(found["total"], decimal_point))


def _choke_text(found: dict[str, str], _decimal_point: str) -> str:
    elements = {
        "sprue bottom": QCoreApplication.translate("MainWindow", "the sprue bottom"),
        "runner": QCoreApplication.translate("MainWindow", "the runner"),
        "ingates": QCoreApplication.translate("MainWindow", "the ingates"),
    }
    return QCoreApplication.translate(
        "MainWindow",
        "The gating ratio does not agree with the system type: its smallest area is {element}. In "
        "a pressurized system it must be the ingates, in the other two the sprue bottom.",
    ).format(element=elements.get(found["choke"], found["choke"]))


def _not_growing_text(_found: dict[str, str], _decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "The gating ratio does not agree with the system type: in an unpressurized system the "
        "areas of the runner and of the ingates must both be larger than that of the sprue bottom.",
    )


def _no_metal_text(_found: dict[str, str], _decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "The metal level does not reach the casting, so no metal flows into it. Check the metal "
        "level, the reference gate level and the mold top.",
    )


def _open_mesh_text(_found: dict[str, str], _decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "The surface of the model does not enclose the volume of a casting. Repair the model in "
        "CAD first.",
    )


def _count_text(found: dict[str, str], _decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "There are too many ingates or filters: the calculation takes at most {limit} of each.",
    ).format(limit=found["limit"])


def _range_text(_found: dict[str, str], _decimal_point: str) -> str:
    return QCoreApplication.translate(
        "MainWindow",
        "An input is far too large or too small to calculate with. Check the numbers and their "
        "units.",
    )


# -- volumes of the risers ---------------------------------------------------------------


def _listed_riser_volumes_m3(window: MainWindow) -> tuple[float, ...]:
    return tuple(map(riser_volume_m3, window.riser_panel.riser_specs()))


def show_listed_riser_volumes(window: MainWindow) -> None:
    """Tell the input panel the volumes of the list of risers; its fields stay as they are."""
    if not window._closed:
        window.gating_input_panel.set_listed_riser_volumes(_listed_riser_volumes_m3(window))


def fill_riser_volumes(window: MainWindow) -> None:
    """Fill the riser volumes of the input panel from the list of risers.

    Nothing is filled in when the list is empty or a riser of it is not complete, which a message
    says, or when the user does not want to replace the volumes that are there.
    """
    panel, risers = window.gating_input_panel, window.riser_panel
    if not risers.is_complete:
        panel.show_no_riser_volumes(risers.status_text())  # which names the risers
        return
    volumes_m3 = _listed_riser_volumes_m3(window)
    if not volumes_m3:
        panel.show_no_riser_volumes()
        return
    if not panel.may_replace_riser_volumes(volumes_m3):
        return
    # A job may have brought another casting, with an empty list, while the question was open.
    if is_loading(window) or _listed_riser_volumes_m3(window) != volumes_m3:
        return
    panel.take_riser_volumes(volumes_m3)


# -- ingates in the 3D view ------------------------------------------------------------


def place_ingates(window: MainWindow, on: bool) -> None:
    """Start or stop placing the ingates in the 3D view."""
    picker = _current_picker(window, create=on)
    if picker is not None:
        if on:
            picker.start()
        else:
            _stop_placing(window, picker)
    _show_placing(window)


def _stop_placing(window: MainWindow, picker: IngatePicker) -> None:
    """End the placing for another reason than Esc, which moves no focus."""
    window._gating.window_ends_placing = True
    try:
        picker.stop()
    finally:
        window._gating.window_ends_placing = False


def _show_placing(window: MainWindow) -> None:
    """Show in the input panel whether ingates can be placed and are being placed."""
    picker = window._gating.picker
    window.gating_input_panel.set_placing_state(
        available=_can_place(window),
        active=picker is not None and picker.is_active,
    )


def _can_place(window: MainWindow) -> bool:
    shows_casting = window.has_shown_model and window._import_result is not None
    return shows_casting and not is_loading(window)


def _current_picker(window: MainWindow, *, create: bool) -> IngatePicker | None:
    """The picker of the model that is drawn now; with ``create``, made when there is none."""
    state = window._gating
    if state.picker is not None and state.picker.is_removed:
        state.picker = None
    if state.picker is None and create and _can_place(window):
        assert window.plotter is not None  # _can_place
        assert window._model_actor is not None
        picker = IngatePicker(window.plotter, window._model_actor)
        picker.set_points(window.gating_input_panel.ingate_points_m)
        picker.point_placed.connect(window._on_ingate_placed)
        picker.point_deleted.connect(window.gating_input_panel.remove_ingate)
        picker.active_changed.connect(window._on_placing_changed)
        state.picker = picker
    return state.picker


def on_ingate_placed(window: MainWindow, number: int, point_m: object) -> None:
    """Put a point that was placed or moved in the 3D view into the row with its number."""
    window.gating_input_panel.set_ingate_point(number, cast(Point, point_m))


def on_placing_changed(window: MainWindow) -> None:
    """Follow the pick mode, which Esc, a new model or the placing of a thermocouple can end."""
    if window._closed:
        return
    _show_placing(window)
    state = window._gating
    picker = state.picker
    if picker is None or picker.is_active or picker.is_removed or state.window_ends_placing:
        return
    _return_to_place_button(window)  # after Esc; a thermocouple takes the focus back


def _return_to_place_button(window: MainWindow) -> None:
    """Give the focus of the 3D view back to the button that started the placing.

    Not when the user has gone to another widget meanwhile, or cannot see the input panel.
    """
    panel = window.gating_input_panel
    if window.focusWidget() is not window.plotter or panel.visibleRegion().isEmpty():
        return
    # Esc also ends the placing from a floating panel, a window with a focus of its own.
    if QApplication.activeWindow() not in (None, window):
        return
    if panel.isFloating():
        panel.activateWindow()
    panel.place_button.setFocus()
    panel.scroll_area.ensureWidgetVisible(panel.place_button)


def _show_markers(window: MainWindow) -> None:
    """Show the points of the input panel as markers."""
    points = window.gating_input_panel.ingate_points_m
    picker = _current_picker(window, create=any(point is not None for point in points))
    if picker is not None:
        picker.set_points(points)
    _show_placing(window)


def stop_placing_without_panel(window: MainWindow) -> None:
    """End the placing when the input panel was closed.

    Call it after the events of the change: Qt hides a panel for a moment when it is undocked.
    """
    picker = window._gating.picker
    if picker is not None and window.gating_input_panel.isHidden():
        _stop_placing(window, picker)
