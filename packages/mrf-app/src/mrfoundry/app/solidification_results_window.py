"""A window that plays the results file of ``mrf solidify``.

:class:`SolidificationResultsWindow` opens a results file, lets the user choose the temperature or
the solid fraction, and plays the metal in a 3D view with
:class:`~mrfoundry.app.time_series_view.TimeSeriesView`. A third quantity, the solidification time,
is one still picture of the whole run. It also shows the name of the file and when
it was written, which tells apart two windows of files with one name, all warnings in it, that the
simulation has not been compared with measured castings, whether an older version of the solver
calculated it, and whether the run ended before all metal was solid or the user stopped it. It
calculates nothing and changes no file.

**Tabs.** The 3D view, the plot of the thermocouples, the table of their values
(:mod:`mrfoundry.app.thermocouple_curves`) and the last places to freeze share one place, so the
window is no higher than with the view alone. The player below them belongs to all of them: the
marker of the plot and the marked row of the table follow it. A computer that cannot show the 3D
view has the others.

**Last places.** :mod:`mrfoundry.app.last_places_page` lists where each body froze last and marks
these places in the 3D view, for every quantity. A click on a row moves the section there and shows
the view.

**Measured curve.** The page of the curves asks for a measured cooling curve, which the dialog of
:mod:`mrfoundry.app.measured_curve_dialog` reads. While one is shown, a fifth tab lists both
temperatures and their difference. It belongs to the open results file: another one drops it, and
the window says so. Reading it counts as reading a file.

**Save.** :mod:`mrfoundry.app.save_view` saves the 3D view as a picture and the run as an animation.
It draws them from a copy, so this window stays as it is and can be used meanwhile.

**Solidification time.** It has nothing to play, so the controls of the player are off. Metal that
was not solid at the end of the run has no time and gets a color of its own. The marker of the plot
and of the table is at the end of the run then, and goes back with the next quantity to the frame
that was shown before.

**Units.** The series are in SI (:mod:`mrfoundry.app.solidification_series`). The window shows
degrees Celsius, percent and seconds; :class:`_DisplayedSeries` converts each frame
when the player asks for it, for display only.

**Reading.** The file is read in the thread of a :class:`~mrfoundry.app.background_jobs.JobWorker`.
A child process would have to send the arrays back, which needs memory for a second copy, and all
it could add is a cancel. While a file is read, the window refuses to close, as the main window does
during a job. An open result stays until the new one has been read, so both are in memory then.

**Size.** A file name without spaces breaks between any two characters, so it does not make the
window wider; a name that does not fit beside the button gets a row of its own. The 3D view and all
texts keep the height they need at the width the window has. In a low window the list of warnings,
which scrolls, gives way first. The window opens at its default size, or smaller on a small screen
(:func:`~mrfoundry.app.window_placement.fit_to_screen`).

**Keyboard.** The camera keys of the main window act here too
(:func:`~mrfoundry.app.main_window_camera.add_view_keys`). Tab goes down the window.

**Warnings** are shown in English, as they are in the file. Everything else is translated.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtGui import QCloseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.error_texts import describe_error, log_error
from mrfoundry.app.last_places import Cell
from mrfoundry.app.last_places_page import LastPlaceMarkers, LastPlacesPage
from mrfoundry.app.measured_curve_dialog import MeasuredCurveDialog
from mrfoundry.app.measured_curve_table import MeasuredCurveTablePage
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION
from mrfoundry.app.project_panel import DATE_TIME_FORMAT, format_analysis_time
from mrfoundry.app.save_view import ShownView, ViewSaver
from mrfoundry.app.side_panel import WrapAnywhereLabel
from mrfoundry.app.solidification_job import FileMark, file_mark
from mrfoundry.app.solidification_rows import time_cell
from mrfoundry.app.solidification_series import (
    SOLID_FRACTION,
    SOLIDIFICATION_TIME,
    TEMPERATURE,
    FieldSeries,
    SolidificationPlayback,
    load_playback,
)
from mrfoundry.app.solidification_texts import time_text
from mrfoundry.app.thermocouple_curves import ThermocoupleCurvesPage, ThermocoupleTable
from mrfoundry.app.time_series_view import StillPicture, TimeSeriesView
from mrfoundry.app.window_placement import fit_to_screen
from mrfoundry.core.units import CELSIUS_ZERO_K
from mrfoundry.mesh import VoxelGrid
from mrfoundry.solid import (
    NewerResultsVersionError,
    ResultsFileError,
    ResultsFileTooLargeError,
    UnsupportedResultsVersionError,
)
from mrfoundry.workflow import StageReporter, format_megabytes

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["SolidificationResultsWindow"]

_log = logging.getLogger(__name__)

_DEFAULT_SIZE_PX: Final = (900, 760)
_WARNINGS_HEIGHT_PX: Final = 110
"""Greatest height of the list of warnings; a longer list scrolls."""
_WARNINGS_MIN_HEIGHT_PX: Final = 40
"""Least height of the list of warnings: about two lines."""
_MIN_WIDTH_PX: Final = 440
"""Least width inside the margins. In a narrower window long names and notes take so many lines that
it would be too high for a screen of 1280 x 720."""
_VIEW_MIN_HEIGHT_PX: Final = 140
"""Least height of the 3D view."""
_WRAP_WIDTH_PX: Final = 160
"""A word of the texts with a file name breaks anywhere when it is wider than this."""
_PERCENT: Final = 100.0
_NS_PER_S: Final = 1e9

_VIEW_TAB, _CURVES_TAB, _VALUES_TAB, _PLACES_TAB = range(4)
"""The tabs, from left to right."""
_MEASURED_TAB: Final = 4
"""The last tab, which is there only with a measured curve."""

_UNITS: Final = {TEMPERATURE: "°C", SOLID_FRACTION: "%", SOLIDIFICATION_TIME: "s"}
"""The unit that each quantity is shown in."""
_NOT_SOLID_COLOR: Final = "#d62728"
"""Red, for metal without a solidification time. The color bar goes from violet over green to
yellow."""


def _shown_values(quantity: str, values: NDArray[np.float64]) -> NDArray[np.float64]:
    """``values`` of a series in the unit of :data:`_UNITS`; NaN stays NaN."""
    if quantity == TEMPERATURE:
        return values - CELSIUS_ZERO_K
    if quantity == SOLID_FRACTION:
        return values * _PERCENT
    return values


class _DisplayedSeries:
    """A series as the player shows it: a translated name, and °C or % instead of K or 1.

    ``name`` is asked again for every text, so it follows the language.
    """

    def __init__(self, series: FieldSeries, name: Callable[[str], str]) -> None:
        self._series = series
        self._name = name

    @property
    def quantity(self) -> str:
        return self._name(self._series.quantity)

    @property
    def unit(self) -> str:
        return _UNITS[self._series.quantity]

    @property
    def grid(self) -> VoxelGrid:
        return self._series.grid

    @property
    def frame_count(self) -> int:
        return self._series.frame_count

    def frame_time_s(self, index: int) -> float:
        return self._series.frame_time_s(index)

    def frame_values(self, index: int) -> NDArray[np.float64]:
        return _shown_values(self._series.quantity, self._series.frame_values(index))


@dataclass(frozen=True)
class _ReadFile:
    """What was read from a file, and when that file was written, if that is known."""

    playback: SolidificationPlayback
    written_at: datetime | None


def _written_at(mark: FileMark | None) -> datetime | None:
    if mark is None:
        return None
    try:
        return datetime.fromtimestamp(mark.modified_ns / _NS_PER_S, UTC)
    except (OverflowError, ValueError, OSError):  # a time that no calendar date has
        return None


def _read(path: Path, _report_stage: StageReporter) -> _ReadFile | ResultsFileError | ImportError:
    """The job of the worker thread.

    A :class:`ResultsFileError` and a missing h5py are returned, not raised: the window logs every
    problem itself, and ``JobWorker`` would log these two as well, the missing h5py as unexpected.
    """
    before = file_mark(path)
    try:
        playback = load_playback(path)
    except (ResultsFileError, ImportError) as error:
        return error
    # A file that was replaced meanwhile has two times, and it is not known which was read.
    return _ReadFile(playback, _written_at(before) if file_mark(path) == before else None)


class SolidificationResultsWindow(QWidget):
    """Plays one results file at a time.

    With ``view_3d=False`` (no usable OpenGL, see :mod:`mrfoundry.app.opengl`) a message takes the
    place of the 3D view, :attr:`plotter` is ``None`` and only the controls work.
    ``decimal_point`` gives the decimal separator of the UI language. A closed window is finished:
    it has freed its 3D view and its result, so open another one.

    The window must not be deleted while :attr:`is_busy`: Qt ends the process when the thread of a
    job is destroyed. It refuses to close then, but Qt does not ask it when its parent closes or
    is deleted, so whoever owns the window has to check.
    """

    reading_finished = Signal(bool)
    """A file has been read; the argument tells whether it is shown now."""
    measured_busy_changed = Signal()
    """The reading of a measured curve has started or ended."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        view_3d: bool = True,
        decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("solidificationResultsWindow")
        self._decimal_point = decimal_point
        self._path: Path | None = None
        self._written_at: datetime | None = None
        self._playback: SolidificationPlayback | None = None
        self._series_frame = 0  # shown before the still picture, and again after it
        self._worker: JobWorker | None = None
        self._reading: Path | None = None
        self._outcome: object = None
        self._problem: tuple[Path, BaseException] | None = None
        self._close_refused = False
        self._closed = False
        self._dropped_measured = ""  # the file of the curve that went with the result before
        self.measured_dialog: MeasuredCurveDialog | None = None
        self.player: TimeSeriesView | None = None
        self.plotter: QtInteractor | None = None
        self.last_place_markers: LastPlaceMarkers | None = None
        self.view_unavailable_label: QLabel | None = None

        layout = QVBoxLayout(self)
        layout.addStrut(_MIN_WIDTH_PX)
        top = QHBoxLayout()
        self.open_button = QPushButton(self)
        self.open_button.setAutoDefault(False)
        top.addWidget(self.open_button)
        self.file_label = self._file_text_label()
        # It never sets the width of the window: a name that does not fit goes below the button.
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.file_label, 1)
        # Takes the free width only while the file has a row of its own.
        top.addStretch(0)
        self._top_row = top
        self.quantity_label = QLabel(self)
        top.addWidget(self.quantity_label)
        self.quantity_combo = QComboBox(self)
        self.quantity_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.quantity_label.setBuddy(self.quantity_combo)
        top.addWidget(self.quantity_combo)
        self.saver = ViewSaver(self, self._shown_view, self._no_save_text)
        top.addWidget(self.saver.button)
        layout.addLayout(top)
        self.message_label = self._file_text_label()
        layout.addWidget(self.message_label)

        self.tabs = QTabBar(self)
        self.tabs.setExpanding(False)
        # Names that do not fit are cut. The buttons that Qt would add for them are Tab stops.
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for _tab in (_VIEW_TAB, _CURVES_TAB, _VALUES_TAB, _PLACES_TAB):
            self.tabs.addTab("")
        layout.addWidget(self.tabs)
        if view_3d:
            # Here, because main_window loads every panel of the main window.
            from mrfoundry.app.main_window import View3D
            from mrfoundry.app.main_window_camera import add_view_keys

            self.plotter = View3D(self)
            # pyvistaqt would add a dropped mesh file to the scene.
            self.plotter.setAcceptDrops(False)
            self.plotter.setMinimumHeight(_VIEW_MIN_HEIGHT_PX)
            self.plotter.renderer.add_axes()
            self.plotter.render()
            layout.addWidget(self.plotter, 1)
            self.last_place_markers = LastPlaceMarkers(self.plotter)
            add_view_keys(self, self.plotter)
        else:
            self.view_unavailable_label = self._text_label()
            self.view_unavailable_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self.view_unavailable_label, 1)

        self.curves_page = ThermocoupleCurvesPage(self)
        self.curves_page.set_decimal_point(decimal_point)
        layout.addWidget(self.curves_page, 1)
        self.values_table = ThermocoupleTable(self)
        self.values_table.decimal_point = decimal_point
        layout.addWidget(self.values_table, 1)
        self.measured_page = MeasuredCurveTablePage(self)
        self.measured_page.decimal_point = decimal_point
        layout.addWidget(self.measured_page, 1)
        self.places_page = LastPlacesPage(self, has_view=self.plotter is not None)
        self.places_page.decimal_point = decimal_point
        layout.addWidget(self.places_page, 1)
        self.no_curves_label = self._text_label()
        self.no_curves_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.no_curves_label.setMinimumHeight(_VIEW_MIN_HEIGHT_PX)
        layout.addWidget(self.no_curves_label, 1)

        self._player_place = QVBoxLayout()
        layout.addLayout(self._player_place)
        self.notes_label = self._text_label()
        layout.addWidget(self.notes_label)
        self.warnings_label = QLabel(self)
        layout.addWidget(self.warnings_label)
        self.warnings_text = QPlainTextEdit(self)
        self.warnings_text.setReadOnly(True)
        self.warnings_text.setTabChangesFocus(True)
        self.warnings_text.setMinimumHeight(_WARNINGS_MIN_HEIGHT_PX)
        self.warnings_text.setMaximumHeight(_WARNINGS_HEIGHT_PX)
        self.warnings_label.setBuddy(self.warnings_text)
        layout.addWidget(self.warnings_text)

        self.open_button.clicked.connect(self.choose_file)
        self.quantity_combo.currentIndexChanged.connect(self._on_quantity_changed)
        self.tabs.currentChanged.connect(self._show_tab)
        self.curves_page.load_requested.connect(self.choose_measured_curve)
        self.curves_page.measured_changed.connect(self._on_measured_changed)
        self.places_page.place_chosen.connect(self._go_to_place)
        self.places_page.markers_toggled.connect(self._show_markers)
        self._show_tab()
        fit_to_screen(self, _DEFAULT_SIZE_PX)
        self.retranslate_ui()

    def _text_label(self) -> QLabel:
        """A label for a text that can be long."""
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        return label

    def _file_text_label(self) -> WrapAnywhereLabel:
        """A label for a text with a file name, which is never markup and can be one long word."""
        label = WrapAnywhereLabel(self)
        label.wrap_width_px = _WRAP_WIDTH_PX
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        return label

    def _show_tab(self) -> None:
        """Show what belongs to the current tab, and hide the rest."""
        tab = self.tabs.currentIndex()
        has_curves = self._playback is not None and bool(self._playback.thermocouples)
        view = self.view_unavailable_label if self.plotter is None else self.plotter
        shown = {
            view: tab == _VIEW_TAB,
            self.curves_page: tab == _CURVES_TAB and has_curves,
            self.values_table: tab == _VALUES_TAB and has_curves,
            self.measured_page: tab == _MEASURED_TAB,
            self.places_page: tab == _PLACES_TAB,
            self.no_curves_label: tab in (_CURVES_TAB, _VALUES_TAB) and not has_curves,
        }
        # First hide, then show, so that the window never needs the height of two of them.
        for visible in (False, True):
            for widget, wanted in shown.items():
                if widget is not None and wanted == visible:
                    widget.setVisible(visible)

    # -- size --------------------------------------------------------------------------

    def _place_file_label(self) -> None:
        """Put the name of the file beside the button if it fits there on one line, else below."""
        layout, top, label = self.layout(), self._top_row, self.file_label
        assert isinstance(layout, QVBoxLayout)
        margins = layout.contentsMargins()
        others = (self.open_button, self.quantity_label, self.quantity_combo, self.saver.button)
        free_px = self.width() - margins.left() - margins.right()
        free_px -= sum(widget.sizeHint().width() + top.spacing() for widget in others)
        beside = label.fontMetrics().horizontalAdvance(label.full_text()) <= free_px
        if beside == (top.indexOf(label) >= 0):
            return
        if beside:
            layout.removeWidget(label)
            top.insertWidget(1, label, 1)
            QWidget.setTabOrder(self.open_button, label)
        else:
            top.removeWidget(label)
            layout.insertWidget(layout.indexOf(self.message_label), label)
            QWidget.setTabOrder(self.saver.button, label)

    def _keep_texts_whole(self) -> None:
        """Place the texts for the present width and let the window be no lower than they need.

        Qt takes the least height of a window from texts of one line, which cuts off wrapped ones.
        """
        layout = self.layout()
        if layout is not None:
            self._place_file_label()
            height = layout.totalMinimumHeightForWidth(self.width())
            if height != self.minimumHeight():
                self.setMinimumHeight(height)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._keep_texts_whole()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:  # a text or a part has changed
            self._keep_texts_whole()
        return handled

    # -- reading -----------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether a file is being read."""
        return self._worker is not None or self._reads_measured

    @property
    def path(self) -> Path | None:
        """The file that is shown."""
        return self._path

    def choose_file(self) -> None:
        """Ask for a results file and open it."""
        folder = "" if self._path is None else str(self._path.parent)
        name, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open results file"),
            folder,
            self.tr("Results files (*.h5);;All files (*)"),
        )
        if name:
            self.open_file(Path(name))

    def open_file(self, path: Path) -> bool:
        """Start reading ``path``; :attr:`reading_finished` tells when it is shown.

        A file that cannot be shown gives a message, and the open result stays as it is. Returns
        ``False``, and does nothing, while another file is read and once the window is closed.
        """
        if self.is_busy or self._closed:
            return False
        if self.saver.dialog is not None:
            self.saver.dialog.reject()  # its frames are those of the open result
        if self.measured_dialog is not None:
            self.measured_dialog.reject()  # its thermocouples are those of the open result
        self._dropped_measured = ""
        self._problem = None
        self._outcome = None
        self._reading = path
        worker = JobWorker(partial(_read, path))
        # Bound methods of the window: the signals come from the worker thread and are queued.
        worker.succeeded.connect(self._keep_outcome)
        worker.failed.connect(self._keep_outcome)
        worker.finished.connect(self._reading_ended)
        self._worker = worker
        self.open_button.setEnabled(False)
        self.saver.update_state()
        self._update_message()
        worker.start()
        return True

    def _keep_outcome(self, outcome: object) -> None:
        """Keep what the job returned or raised until its thread has ended."""
        self._outcome = outcome

    def _reading_ended(self) -> None:
        worker, path = self._worker, self._reading
        outcome, self._outcome = self._outcome, None
        if worker is None or path is None:
            return
        self._worker = self._reading = None
        self._close_refused = False
        worker.deleteLater()
        self.open_button.setEnabled(True)
        shown = False
        if isinstance(outcome, _ReadFile):
            try:
                self._replace_result(path, outcome)
                shown = True
            except Exception as error:  # whatever fails, the window must say so and go on
                outcome = error
        if isinstance(outcome, BaseException):
            # It also frees the traceback, which holds the arrays that were read.
            log_error(_log, f"Results file {path.name} not opened", outcome)
            self._problem = (path, outcome)
        self._update_message()
        self.saver.update_state()
        self.reading_finished.emit(shown)

    # -- the measured curve ------------------------------------------------------------

    @property
    def _reads_measured(self) -> bool:
        return self.measured_dialog is not None and self.measured_dialog.is_busy

    def choose_measured_curve(self) -> None:
        """Ask for a CSV file with a measured curve, and for how to read it."""
        if self.is_busy or self._playback is None or not self._playback.thermocouples:
            return
        folder = "" if self._path is None else str(self._path.parent)
        name, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Load measured curve"),
            folder,
            self.tr("CSV files (*.csv *.txt);;All files (*)"),
        )
        if name:
            self.open_measured_dialog(Path(name))

    def open_measured_dialog(self, path: Path) -> None:
        """Show the dialog that reads ``path``; it stays in front of this window."""
        if self.is_busy or self._playback is None:
            return
        if self.measured_dialog is not None:
            self.measured_dialog.reject()
        dialog = MeasuredCurveDialog(path, self._playback.thermocouples, self)
        dialog.busy_changed.connect(self._on_measured_busy_changed)
        dialog.finished.connect(self._on_measured_dialog_finished)
        self.measured_dialog = dialog
        dialog.open()

    def _on_measured_busy_changed(self) -> None:
        self.open_button.setEnabled(not self.is_busy)
        if not self.is_busy:
            self._close_refused = False
            self._update_message()
        self.measured_busy_changed.emit()

    def _on_measured_dialog_finished(self) -> None:
        dialog, self.measured_dialog = self.measured_dialog, None
        if dialog is None:
            return
        if dialog.measured is not None:
            self._dropped_measured = ""
            self._update_message()
            self.curves_page.set_measured(dialog.measured)
        dialog.deleteLater()

    def _on_measured_changed(self) -> None:
        """Show the values of the measured curve in a tab of their own, or take the tab away."""
        comparison = self.curves_page.comparison
        self.measured_page.set_comparison(comparison)
        has_tab = self.tabs.count() > _MEASURED_TAB
        if comparison is not None and not has_tab:
            self.tabs.addTab(self._measured_tab_name())
        elif comparison is None and has_tab:
            self.tabs.removeTab(_MEASURED_TAB)

    def _measured_tab_name(self) -> str:
        return self.tr("Measured curve")

    # -- the result --------------------------------------------------------------------

    def _replace_result(self, path: Path, read: _ReadFile) -> None:
        """Show another result; when that fails, show the one before again and raise the error."""
        before = (self._path, self._playback, self._written_at)
        quantity = self.quantity_combo.currentIndex()
        frame = self._shown_series_frame()
        section = None if self.player is None else self.player.section
        measured, offset_s = self.curves_page.measured, self.curves_page.offset_s
        tab = self.tabs.currentIndex()
        try:
            self._show(path, read.playback, read.written_at)
        except Exception:
            old_path, old_playback, old_written_at = before
            self._path, self._playback, self._written_at = None, None, None
            self.quantity_combo.clear()
            self._show_curves()
            self._show_last_places()
            self._update_result_texts()
            if old_path is not None and old_playback is not None:
                self._show(old_path, old_playback, old_written_at)
                self.quantity_combo.setCurrentIndex(quantity)
                self._series_frame = frame
                self.curves_page.set_measured(measured, offset_s)
                self.tabs.setCurrentIndex(tab)
                if self.player is not None and section is not None:
                    self.player.set_section(section)
                if self.player is not None and not self.player.is_still:
                    self.player.set_frame(frame)
            raise
        if measured is not None:
            self._dropped_measured = measured.file_name

    def _show(
        self, path: Path, playback: SolidificationPlayback, written_at: datetime | None
    ) -> None:
        """Show another result from its first frame, with the quantity chosen before."""
        chosen = self.quantity_combo.currentData()
        self._remove_player()
        self._series_frame = 0
        self._path, self._playback, self._written_at = path, playback, written_at
        quantities = [TEMPERATURE]
        if playback.solid_fraction is not None:
            quantities.append(SOLID_FRACTION)
        quantities.append(SOLIDIFICATION_TIME)
        self.quantity_combo.blockSignals(True)
        self.quantity_combo.clear()
        for quantity in quantities:
            self.quantity_combo.addItem(self.quantity_name(quantity), quantity)
        self.quantity_combo.setCurrentIndex(quantities.index(chosen) if chosen in quantities else 0)
        self.quantity_combo.blockSignals(False)
        self._show_curves()
        self._show_last_places()
        self._add_player()
        if self.plotter is not None:
            self.plotter.renderer.view_isometric()
            self.plotter.render()
        self._update_result_texts()

    def _show_curves(self) -> None:
        """Give the thermocouples of the shown result to the plot and the table."""
        curves = () if self._playback is None else self._playback.thermocouples
        self.curves_page.set_curves(curves)
        self.values_table.set_curves(curves)
        self._show_tab()

    def _show_last_places(self) -> None:
        """Give the last places to freeze of the shown result to their page and the 3D view."""
        playback = self._playback
        places = () if playback is None else playback.last_places
        grid = None if playback is None else playback.solidification_time.grid
        self.places_page.show_places(places, grid)
        if self.last_place_markers is not None and self.plotter is not None:
            self.last_place_markers.show(places, grid)
            self.plotter.render()

    def _show_markers(self, visible: bool) -> None:
        if self.last_place_markers is not None and self.plotter is not None:
            self.last_place_markers.set_visible(visible)
            self.plotter.render()

    def _go_to_place(self, cell: Cell) -> None:
        """Move the section to ``cell``, across X if there is none, and show the 3D view."""
        if self.player is None or self.plotter is None:
            return
        section = self.player.section
        axis = 0 if section.axis is None else section.axis
        self.player.set_section(replace(section, axis=axis, layer=cell[axis]))
        self.tabs.setCurrentIndex(_VIEW_TAB)
        self.plotter.setFocus()  # the table that had it is hidden now

    def _follow_player(self, _frame: int = 0) -> None:
        """Mark the time of the shown frame in the plot and in the table."""
        if self.player is not None:
            time_s = self.player.source.frame_time_s(self.player.frame_index)
            self.curves_page.set_time(time_s)
            self.values_table.set_time(time_s)

    def _shown_series_frame(self) -> int:
        """The shown frame; for the still picture the one that was shown before it."""
        if self.player is None or self.player.is_still:
            return self._series_frame
        return self.player.frame_index

    def _add_player(self) -> None:
        assert self._playback is not None
        series, still = self._playback.temperature, None
        if self.quantity_combo.currentData() == SOLIDIFICATION_TIME:
            series = self._playback.solidification_time
            still = StillPicture(
                reason=self._still_reason,
                gap_color=_NOT_SOLID_COLOR,
                gap_meaning=self._not_solid_meaning,
                gap_count=self._not_solid_count,
            )
        elif self.quantity_combo.currentData() == SOLID_FRACTION:
            assert self._playback.solid_fraction is not None  # else it is not offered
            series = self._playback.solid_fraction
        player = TimeSeriesView(
            _DisplayedSeries(series, self.quantity_name), self.plotter, self, still
        )
        player.decimal_point = self._decimal_point
        player.retranslate_ui()
        self._player_place.addWidget(player)
        # A new widget is last in the Tab order, but the player is above the warnings.
        QWidget.setTabOrder(player.gap_label, self.warnings_text)
        self.player = player
        player.frame_changed.connect(self._follow_player)
        self._follow_player()
        self.saver.update_state()

    def _shown_view(self) -> ShownView | None:
        """What the 3D view shows, to save it."""
        playback = self._playback
        if playback is None or self._path is None or self.player is None or self.plotter is None:
            return None
        grid, visible = (
            playback.solidification_time.grid,
            self.places_page.markers_check.isChecked(),
        )

        def add_markers(plotter: QtInteractor) -> None:
            markers = LastPlaceMarkers(plotter)
            markers.set_visible(visible)
            markers.show(playback.last_places, grid)

        return ShownView(
            player=self.player,
            plotter=self.plotter,
            results=self._path,
            quantity=self.quantity_combo.currentData(),
            notes=(self._not_validated_text(),),
            add_markers=add_markers,
        )

    def _remove_player(self) -> None:
        if self.player is None:
            return
        self.player.clear()
        focused = self.focusWidget()
        if focused is not None and self.player.isAncestorOf(focused):
            # Qt would move the focus on to the warnings when the player is hidden.
            self.open_button.setFocus()
        self._player_place.removeWidget(self.player)
        self.player.hide()
        self.player.deleteLater()
        self.player = None
        self.saver.update_state()

    def _on_quantity_changed(self, _index: int) -> None:
        """Show the chosen quantity; the time, speed, section, camera and playing stay.

        The still picture ends the playing. After it the frame before it is shown again.
        """
        before = self.player
        if before is None:
            return
        frame, speed, playing = (
            self._shown_series_frame(),
            before.speed_combo.currentIndex(),
            before.is_playing,
        )
        section = before.section
        self._series_frame = frame
        self._remove_player()
        self._add_player()
        assert self.player is not None
        self.player.speed_combo.setCurrentIndex(speed)
        self.player.set_section(section)  # first, because a section draws a frame faster
        if self.player.is_still:
            return
        self.player.set_frame(frame)
        if playing:
            self.player.play()

    # -- closing -----------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Stop the player and free the 3D view and the result; refuse while a file is read."""
        if self.is_busy:
            event.ignore()
            self._close_refused = True
            self._update_message()
            return
        if self.measured_dialog is not None:
            self.measured_dialog.reject()
        self._closed = True
        self.saver.close()
        self._remove_player()
        self._playback = None
        self._show_curves()
        self._show_last_places()
        if self.plotter is not None:
            self.plotter.close()
            self.plotter = self.last_place_markers = None
        super().closeEvent(event)

    # -- texts -------------------------------------------------------------------------

    def quantity_name(self, quantity: str) -> str:
        """The name of a quantity of :mod:`mrfoundry.app.solidification_series`."""
        if quantity == TEMPERATURE:
            return self.tr("Temperature")
        if quantity == SOLID_FRACTION:
            return self.tr("Solid fraction")
        return self.tr("Solidification time")

    def _still_reason(self) -> str:
        return self.tr("One picture for the whole run: there is nothing to play.")

    def _not_solid_meaning(self) -> str:
        return self.tr("Not solid at the end of the run")

    def _not_solid_count(self, count: int, total: int) -> str:
        return self.tr("Not solid at the end of the run: {count} of {total}.").format(
            count=count, total=total
        )

    def _not_validated_text(self) -> str:
        # The same words as NOT_VALIDATED of ``mrf solidify``.
        return self.tr("Simulation of the heat flow, not compared with measured castings.")

    def _no_view_text(self) -> str:
        """Why there is no 3D view; empty if there is one."""
        if self.view_unavailable_label is None:
            return ""
        return self.tr(
            "The 3D view is not available: this computer does not support OpenGL "
            "{version}. Install or update the graphics card driver."
        ).format(version=REQUIRED_OPENGL_VERSION)

    def _no_save_text(self) -> str:
        """Why the 3D view cannot be saved now; empty if it can."""
        if self._reading is not None:  # another result can take its place at any moment
            return self.tr("Reading {file}...").format(file=self._reading.name)
        return self._no_view_text()

    def message_text(self) -> str:
        """What happens to the file that was asked for last; empty once it is shown."""
        if self._reading is not None:
            if self._close_refused:
                return self.tr(
                    "{file} is still being read. Close the window when it has been read."
                ).format(file=self._reading.name)
            return self.tr("Reading {file}...").format(file=self._reading.name)
        if self._close_refused and self.measured_dialog is not None:
            return self.tr(
                "{file} is still being read. Close the window when it has been read."
            ).format(file=self.measured_dialog.file_name)
        if self._problem is not None:
            path, error = self._problem
            return self.tr("{file} was not opened. {reason}").format(
                file=path.name or str(path), reason=self._reason(error)
            )
        if self._dropped_measured:
            return self.tr(
                "The measured curve {file} is no longer shown: it belonged to the results file "
                "that was open before."
            ).format(file=self._dropped_measured)
        return ""

    def _reason(self, error: BaseException) -> str:
        """Why a file was not opened, without the English text of ``error``."""
        if isinstance(error, ImportError):
            return self.tr(
                "This installation cannot read results files, because it has no h5py component."
            )
        if isinstance(error, NewerResultsVersionError):
            return self.tr(
                "It was made by a newer version of mrFOUNDRY. Update mrFOUNDRY to open it."
            )
        if isinstance(error, UnsupportedResultsVersionError):
            return self.tr(
                "This version of mrFOUNDRY does not read its format. Run the simulation again."
            )
        if isinstance(error, ResultsFileTooLargeError):
            size, limit = (
                localize_number(text, self._decimal_point())
                for text in format_megabytes(error.size_bytes, error.limit_bytes)
            )
            return self.tr(
                "It holds {size} MB of data, more than the {limit} MB that can be read."
            ).format(size=size, limit=limit)
        if isinstance(error, ResultsFileError):
            return self.tr("It is damaged or is not a results file of a solidification run.")
        if isinstance(error, MemoryError):
            return self.tr("There is not enough memory to read it. Close other programs.")
        return describe_error(error)

    def notes_text(self) -> str:
        """What has to be known about the shown result, one note per line."""
        playback = self._playback
        if playback is None:
            return ""
        notes = [
            self._not_validated_text(),
            self.tr("The 3D view shows only the metal, without the mold."),
        ]
        if playback.older_solver:
            notes.append(
                self.tr(
                    "An older version of the solver calculated this run. Its times and "
                    "temperatures can differ from those of today. Run the simulation again."
                )
            )
        if playback.stopped:
            end = time_text(time_cell(playback.end_time_s, self._decimal_point()))
            notes.append(
                self.tr(
                    "The run was stopped early, at {time}. The result ends there, not at "
                    "the end time that was asked for."
                ).format(time=end)
            )
        elif playback.unfinished:
            end = time_text(time_cell(playback.end_time_s, self._decimal_point()))
            notes.append(
                self.tr("The run ended at {time}, before all metal was solid.").format(time=end)
            )
        if any(not curve.interpolated for curve in playback.thermocouples):
            notes.append(
                self.tr(
                    'Thermocouples marked "voxel" show the temperature of the voxel, not that '
                    "of the point."
                )
            )
        if not playback.has_workflow_record:
            notes.append(
                self.tr(
                    "The file does not say how the run was prepared, so warnings of the run can "
                    "be missing."
                )
            )
        return "\n".join(notes)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language; the player sets its own."""
        # The mnemonics must not repeat a letter within this window, the player included.
        self.open_button.setText(self.tr("&Open results file..."))
        self.quantity_label.setText(self.tr("&Quantity:"))
        for item in range(self.quantity_combo.count()):
            name = self.quantity_name(self.quantity_combo.itemData(item))
            self.quantity_combo.setItemText(item, name)
        # The name that the view of the main window has.
        view_name = QCoreApplication.translate("MainWindow", "3D view")
        for tab, text in {
            _VIEW_TAB: view_name,
            _CURVES_TAB: self.tr("Temperature curves"),
            _VALUES_TAB: self.tr("Curve values"),
            _PLACES_TAB: self.tr("Last to freeze"),
        }.items():
            self.tabs.setTabText(tab, text)
        if self.tabs.count() > _MEASURED_TAB:
            self.tabs.setTabText(_MEASURED_TAB, self._measured_tab_name())
        self.tabs.setAccessibleName(self.tr("Views of the result"))
        self.no_curves_label.setText(
            self.tr(
                "The file has no thermocouples. To record temperature curves, add "
                "[[thermocouples]] to the input file and run the simulation again."
            )
        )
        if self.plotter is not None:
            self.plotter.setAccessibleName(view_name)
        if self.view_unavailable_label is not None:
            self.view_unavailable_label.setText(self._no_view_text())
        self.saver.retranslate_ui()
        self._update_message()
        self._update_result_texts()

    def _update_message(self) -> None:
        text = self.message_text()
        self.message_label.set_full_text(text)
        self.message_label.setVisible(bool(text))

    def _file_text(self, path: Path) -> str:
        """The name of the shown file and when it was written, in local time."""
        if self._written_at is None:
            return self.tr("File: {file}").format(file=path.name)
        return self.tr("File: {file}, written {time}").format(
            file=path.name, time=format_analysis_time(self._written_at, DATE_TIME_FORMAT)
        )

    def _update_result_texts(self) -> None:
        """The texts about the shown result, or that there is none."""
        playback, path = self._playback, self._path
        self.quantity_combo.setEnabled(playback is not None)
        self.tabs.setEnabled(playback is not None)
        self.notes_label.setText(self.notes_text())
        self.notes_label.setVisible(playback is not None)
        warnings = () if playback is None else playback.warnings
        self.warnings_label.setVisible(playback is not None)
        self.warnings_text.setVisible(bool(warnings))
        # Not set again for another language: that would lose the place in a long list.
        text = "\n".join(f"• {warning}" for warning in warnings)
        if self.warnings_text.toPlainText() != text:
            self.warnings_text.setPlainText(text)
        if playback is None or path is None:
            self.setWindowTitle(self.tr("Solidification results"))
            self.file_label.set_full_text(self.tr("No results file is open."))
            return
        self.setWindowTitle(self.tr("{file} - Solidification results").format(file=path.name))
        self.file_label.set_full_text(self._file_text(path))
        if warnings:
            self.warnings_label.setText(
                self.tr("Warnings in the file, in English ({count}):").format(count=len(warnings))
            )
        else:
            self.warnings_label.setText(self.tr("The file holds no warnings."))
