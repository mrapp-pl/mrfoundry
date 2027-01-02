"""Main window: menu, tool bar, 3D view, project, model and field panels and status bar.

The window works with ``.mrcast`` projects: File > New project from model imports a
casting model (STL, STEP) through ``mrfoundry.workflow`` and creates a project from it,
File > Open project opens one, and File > Save writes it. File > Open model shows a model
without a project; its analysis results are then not saved. File > Save as writes the
project to a new file, or creates a project from a model opened without one
(:mod:`mrfoundry.app.main_window_save_as`). Dropping a project or a casting model file on the
window opens it as these File menu actions do (:mod:`mrfoundry.app.main_window_drop`).

Casting models are read through ``mrfoundry.workflow`` with the reader registry of
:mod:`mrfoundry.app.model_readers` (ADR 0008). Analyze runs the workflow's analysis in a
child process (:mod:`mrfoundry.app.analysis_worker`): with a project open the function
behind ``mrf analyze``, which stores the entry and the results file in the project, so the
window and the command show the same numbers; without a project the same analysis without
persistence. The project panel lists the stored analyses; selecting one shows its stored
distance field without recomputing it.

Orientation > Mold top records which model axis points to the mold top (workflow step 2).
The choice is kept in the open project, marks it as modified until File > Save, and turns
the 3D view so the mold top is up, with an arrow pointing to it.

The parting plane panel places a flat parting plane perpendicular to the mold top
(workflow step 3, MVP). Like the mold top it is kept in the open project until File > Save,
and it is drawn as a semi-transparent plane in the 3D view. Choosing another mold top
removes the parting plane, because its position is measured along the mold top.

View > Standard views and View > Move the view move the camera of the 3D view, also with keys
(:mod:`mrfoundry.app.main_window_camera`).

Material > Alloy sets the alloy of the project (workflow step 4) from the alloys of the
foundry profile (:mod:`mrfoundry.app.alloy_dialog`). Like the mold top it is kept in the open
project until File > Save.

Analysis > Computation settings chooses a number of threads
(:mod:`mrfoundry.app.compute_settings_dialog`); the choice is kept in ``QSettings``. The
distance field of the analysis and of the convergence check and the solidification simulation run
on that many threads.

The menus, the tool bar and the keyboard shortcuts are built in
:mod:`mrfoundry.app.main_window_menus`.

The long operations run as background jobs (:mod:`mrfoundry.app.background_jobs`), one at a
time, so the window stays responsive; the actions that would conflict are disabled
meanwhile. Each kind of job has a ``JOB_*`` constant in the module that starts it:

- :mod:`mrfoundry.app.main_window_project`: the model import, and creating, opening and
  saving a project;
- :mod:`mrfoundry.app.main_window_save_as`: Save as;
- :mod:`mrfoundry.app.main_window_analysis`: the analysis;
- :mod:`mrfoundry.app.main_window_zones`: Find hot spots, the convergence check of the hot
  spots, and the feeding routes;
- :mod:`mrfoundry.app.main_window_gating`: the gating calculation;
- :mod:`mrfoundry.app.main_window_risers`: the list of the risers;
- :mod:`mrfoundry.app.main_window_gating_parts`: the parts of the gating system;
- :mod:`mrfoundry.app.main_window_parts_page`: the page that lists the risers and these parts;
- :mod:`mrfoundry.app.main_window_chills`: the chills;
- :mod:`mrfoundry.app.main_window_riser_proposals`: the risers that the program proposes;
- :mod:`mrfoundry.app.main_window_report`: the report export;
- :mod:`mrfoundry.app.main_window_step`: the STEP export.

What only the window holds, and the project file lacks, is in
:mod:`mrfoundry.app.main_window_unsaved`.

The solidification simulation has a window and jobs of its own
(:mod:`mrfoundry.app.main_window_solidification`); while one runs or a results file is read, this
window counts as busy.

Starting a job and handling its progress, its result and its end is in
:mod:`mrfoundry.app.main_window_jobs`.
"""

import logging
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any

import pyvista as pv
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QKeyEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QToolBar,
    QToolButton,
    QWidget,
)
from pyvistaqt import QtInteractor
from vtkmodules.vtkRenderingCore import vtkTextActor

from mrfoundry.app import (
    alloy_dialog,
    compute_settings_dialog,
    main_window_analysis,
    main_window_camera,
    main_window_chills,
    main_window_display,
    main_window_drop,
    main_window_gating,
    main_window_gating_page,
    main_window_gating_parts,
    main_window_help,
    main_window_jobs,
    main_window_menus,
    main_window_mold,
    main_window_parts_page,
    main_window_profile,
    main_window_project,
    main_window_recent,
    main_window_report,
    main_window_riser_proposals,
    main_window_risers,
    main_window_save_as,
    main_window_solidification,
    main_window_step,
    main_window_texts,
    main_window_unsaved,
    main_window_zones,
    side_panel,
)
from mrfoundry.app.alloy_choice import AlloyChoice
from mrfoundry.app.analysis_resolution import (
    AUTOMATIC,
    AnalysisResolution,
)
from mrfoundry.app.background_jobs import (
    Job,
    JobWorker,
    ProgressJob,
    StepSchema,
)
from mrfoundry.app.chill_panel import ChillPanel
from mrfoundry.app.chill_picking import ChillPicker
from mrfoundry.app.demo_model import DEMO_COLOR
from mrfoundry.app.demo_model import demo_solid as demo_solid
from mrfoundry.app.error_texts import (
    describe_error,
    describe_write_error,
    log_error,
    plain_box_text,
    show_error_dialog,
)
from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
from mrfoundry.app.feeding_zone_view import ZoneMarkerView
from mrfoundry.app.field_analysis import (
    ShownAnalysis,
    polydata_from_surface_mesh,
    surface_mesh_from_polydata,
)
from mrfoundry.app.field_panel import FieldPanel
from mrfoundry.app.file_suffix import file_stem
from mrfoundry.app.gating_input_panel import GatingInputPanel
from mrfoundry.app.gating_part_picking import GatingPartPicker
from mrfoundry.app.gating_part_record import GatingParts
from mrfoundry.app.gating_part_view import GatingPartsView
from mrfoundry.app.gating_parts_panel import GatingPartsPanel
from mrfoundry.app.gating_result_panel import GatingResultPanel
from mrfoundry.app.help_viewer import HelpViewer
from mrfoundry.app.help_viewer import user_guide_dir as user_guide_dir
from mrfoundry.app.languages import (
    LANGUAGE_NAMES,
    LanguageSwitcher,
    language_decimal_point,
    save_language,
)
from mrfoundry.app.main_window_analysis import JOB_ANALYSIS as JOB_ANALYSIS
from mrfoundry.app.main_window_gating import JOB_GATING as JOB_GATING
from mrfoundry.app.main_window_left_panels import LeftPanelHeights
from mrfoundry.app.main_window_mold import oblique_view_vector as oblique_view_vector
from mrfoundry.app.main_window_project import JOB_CREATE_PROJECT as JOB_CREATE_PROJECT
from mrfoundry.app.main_window_project import JOB_IMPORT as JOB_IMPORT
from mrfoundry.app.main_window_project import JOB_OPEN_PROJECT as JOB_OPEN_PROJECT
from mrfoundry.app.main_window_project import JOB_SAVE_PROJECT as JOB_SAVE_PROJECT
from mrfoundry.app.main_window_report import JOB_EXPORT_REPORT as JOB_EXPORT_REPORT
from mrfoundry.app.main_window_report import REPORT_HTM_SUFFIX as REPORT_HTM_SUFFIX
from mrfoundry.app.main_window_report import REPORT_PDF_SUFFIX as REPORT_PDF_SUFFIX
from mrfoundry.app.main_window_report import REPORT_SUFFIX as REPORT_SUFFIX
from mrfoundry.app.main_window_save_as import JOB_SAVE_PROJECT_AS as JOB_SAVE_PROJECT_AS
from mrfoundry.app.main_window_step import JOB_EXPORT_STEP as JOB_EXPORT_STEP
from mrfoundry.app.main_window_step import STEP_EXPORT_NAME_SUFFIX as STEP_EXPORT_NAME_SUFFIX
from mrfoundry.app.main_window_step import STEP_EXPORT_SUFFIX as STEP_EXPORT_SUFFIX
from mrfoundry.app.main_window_zones import JOB_FEEDING_ROUTES as JOB_FEEDING_ROUTES
from mrfoundry.app.main_window_zones import JOB_HOT_SPOT_CONVERGENCE as JOB_HOT_SPOT_CONVERGENCE
from mrfoundry.app.main_window_zones import JOB_HOT_SPOTS as JOB_HOT_SPOTS
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import ReaderRegistryProvider, model_format_for
from mrfoundry.app.notices import notices_file as notices_file
from mrfoundry.app.parting_plane_panel import PartingPlanePanel
from mrfoundry.app.path_checks import path_exists, path_is_dir
from mrfoundry.app.profile_setting import ProfileSettingCheck
from mrfoundry.app.project_file_name import PROJECT_SUFFIX as PROJECT_SUFFIX
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.project_panel import MOLD_TOP_LABELS, ProjectPanel
from mrfoundry.app.riser_panel import RiserPanel
from mrfoundry.app.riser_proposal_panel import RiserProposalPanel
from mrfoundry.app.shortcuts_dialog import ShortcutsDialog
from mrfoundry.app.version import app_version as app_version
from mrfoundry.app.window_geometry import restore_window_layout, save_window_layout
from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel
from mrfoundry.core.risers import RiserSpec
from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import (
    LoadedProject,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
)
from mrfoundry.workflow import ImportResult

_log = logging.getLogger(__name__)

APP_NAME = "mrFOUNDRY Cast Design"
"""Product name; not translated."""

LICENSE_NAME = "PolyForm Noncommercial License 1.0.0"
"""License of mrFOUNDRY (LICENSE, ADR 0002), shown in the About dialog; not translated."""

LICENSE_CONTACT = "kontakt@mrapp.pl"
"""Contact for a commercial license (README.md), shown in the About dialog."""

STL_UNITS: tuple[str, ...] = LENGTH_UNITS
"""Length units offered for STL files, in the order of :meth:`MainWindow.stl_unit_names`.
The same units as the command line (:data:`mrfoundry.core.units.LENGTH_UNITS`). STL files
carry no unit, so the user states it when opening one; the first, millimeters, is
preselected."""

_DEFAULT_WINDOW_SIZE_PX = (1280, 800)
_PROGRESS_BAR_WIDTH_PX = 160
_ELAPSED_TICK_MS = 1000
"""How often the elapsed time of a running job is refreshed in the status bar."""
_SECONDS_PER_MINUTE = 60
_SECONDS_PER_HOUR = 3600


def format_elapsed(elapsed_s: float) -> str:
    """Return ``elapsed_s`` as ``mm:ss``, or ``h:mm:ss`` from one hour on.

    Fractions of a second are dropped and a negative value counts as zero.
    """
    total_s = max(0, int(elapsed_s))
    hours, rest_s = divmod(total_s, _SECONDS_PER_HOUR)
    minutes, seconds = divmod(rest_s, _SECONDS_PER_MINUTE)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def bring_to_front(window: QWidget) -> None:
    """Show ``window`` un-minimized, raise it and give it the focus.

    Only the minimized bit is cleared, so a maximized window comes back maximized.
    """
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


def language_menu_text(name: str) -> str:
    """Return the Language menu text of a language ``name``, with a mnemonic on its start.

    The names stay plain in :data:`~mrfoundry.app.languages.LANGUAGE_NAMES` (the docs quote
    them), so the ``&`` is added here; a literal ``&`` in a name is escaped as ``&&``.
    """
    return "&" + name.replace("&", "&&")


class View3D(QtInteractor):
    """The 3D view: a ``QtInteractor`` that passes no keys to pyvista or VTK.

    By default pyvista binds keys in its render window (for example ``v`` for an isometric
    view, the Up and Down arrows for zoom, ``q`` to close) and the VTK interactor style
    binds more (``w`` wireframe, ``s`` surface, ``3`` stereo, ``p`` pick, ``f`` fly to,
    ``r`` reset camera, ``j``/``t`` joystick or trackball). With the view focused they
    changed the rendering silently, without a menu entry or undo (#766). Here the view
    ignores key presses and releases, so Qt hands them to the parent widgets and the app's
    own shortcuts (:mod:`mrfoundry.app.shortcuts`) are the only keys, among them the camera
    keys that act only here (:mod:`mrfoundry.app.main_window_camera`); pyvista's key table is
    emptied as well. Mouse rotate, pan and zoom are unchanged.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.iren.clear_key_event_callbacks()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Ignore the key: VTK never sees it (pyvista's and VTK's default keys are off)."""
        event.ignore()

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        """Ignore the key release, as :meth:`keyPressEvent` ignores the press."""
        event.ignore()


@contextmanager
def _reported_text_errors(widgets: list[QWidget]) -> Iterator[None]:
    """Report an error in ``retranslate_ui`` of ``widgets`` to ``sys.excepthook`` at once.

    An exception that leaves a ``changeEvent`` while Python code sends the event stays pending
    while Qt goes on to the next widget, which ends the process or loses the error.
    """

    def report_errors(set_texts: Callable[[], None]) -> None:
        try:
            set_texts()
        except Exception as error:  # any error: the other widgets still get their texts
            sys.excepthook(type(error), error, error.__traceback__)

    translated: list[Any] = [widget for widget in widgets if hasattr(widget, "retranslate_ui")]
    for widget in translated:
        # An attribute of the object, which its changeEvent finds before the method.
        widget.retranslate_ui = partial(report_errors, widget.retranslate_ui)
    try:
        yield
    finally:
        for widget in translated:
            del widget.retranslate_ui


class MainWindow(QMainWindow):
    """The application's main window.

    Every user-visible string is set in :meth:`retranslate_ui`, which runs again whenever
    the language changes.

    With ``view_3d=False`` (no usable OpenGL, see :mod:`mrfoundry.app.opengl`) the window
    shows a message in place of the 3D view, and :attr:`plotter` is ``None``.

    ``clock`` returns seconds from an arbitrary start, like :func:`time.monotonic`; the
    status bar measures the elapsed time of a running job with it.
    """

    analysis_finished = Signal(bool)
    """A distance-field analysis ended; the argument tells whether it succeeded."""
    job_finished = Signal(str, bool)
    """A background job ended: its kind (a ``JOB_*`` constant) and whether it succeeded.

    Emitted after the window has shown the result or the error and enabled its actions. A save
    that runs again after the user answered a question about it is one job here."""

    # Created by main_window_gating.add_gating_panels.
    gating_input_panel: GatingInputPanel
    gating_result_panel: GatingResultPanel
    gating_inputs_action: QAction
    calculate_gating_action: QAction
    export_gating_action: QAction
    # Created by main_window_risers.add_riser_panel.
    riser_panel: RiserPanel
    risers_action: QAction
    # Created by main_window_gating_parts.add_gating_parts_panel.
    gating_parts_panel: GatingPartsPanel
    gating_parts_action: QAction
    # Created by main_window_parts_page.add_export_action.
    export_parts_action: QAction
    _gating_parts_view: GatingPartsView | None
    _gating_part_picker: GatingPartPicker | None
    # Created by main_window_chills.add_chill_panel.
    chill_panel: ChillPanel
    chills_action: QAction
    _chill_picker: ChillPicker | None
    # Created by main_window_riser_proposals.add_riser_proposal_panel.
    riser_proposal_panel: RiserProposalPanel
    propose_risers_action: QAction
    # Created by main_window_solidification.add_actions.
    solidification_action: QAction
    solidification_list_action: QAction
    open_solidification_results_action: QAction
    compare_solidification_results_action: QAction
    # Created by main_window_menus.build_menus, in the order of the menus.
    file_menu: QMenu
    new_project_action: QAction
    open_project_action: QAction
    recent_menu: QMenu
    recent_project_actions: list[QAction]
    clear_recent_action: QAction
    save_project_action: QAction
    save_project_as_action: QAction
    export_report_action: QAction
    export_report_with_gating_action: QAction
    export_step_action: QAction
    open_model_action: QAction
    profile_menu: QMenu
    choose_profile_action: QAction
    forget_profile_action: QAction
    quit_action: QAction
    analysis_menu: QMenu
    analyze_action: QAction
    compute_settings_action: QAction
    tool_bar: QToolBar
    orientation_menu: QMenu
    _mold_top_group: QActionGroup
    mold_top_actions: dict[MoldUpAxis, QAction]
    reset_view_action: QAction
    material_menu: QMenu
    choose_alloy_action: QAction
    view_menu: QMenu
    panel_view_actions: dict[QDockWidget, QAction]
    standard_views_menu: QMenu
    move_view_menu: QMenu
    display_actions: dict[str, QAction]
    camera_actions: dict[str, QAction]
    language_menu: QMenu
    _language_group: QActionGroup
    language_actions: dict[str, QAction]
    help_menu: QMenu
    user_guide_action: QAction
    help_viewer: HelpViewer | None
    keyboard_shortcuts_action: QAction
    shortcuts_dialog: ShortcutsDialog | None
    about_action: QAction
    licenses_action: QAction
    about_qt_action: QAction

    def __init__(
        self,
        switcher: LanguageSwitcher,
        settings: QSettings,
        parent: QWidget | None = None,
        *,
        view_3d: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent)
        self._switcher = switcher
        self._settings = settings
        self._import_result: ImportResult | None = None
        self._surface_mesh: SurfaceMesh | None = None
        self._project_panels_appeared = False
        # Built by the first job that reads a model, in its thread (a STEP read loads OCP).
        self._reader_registry = ReaderRegistryProvider()
        self._model_actor: pv.Actor | None = None
        self._outline_actor: pv.Actor | None = None
        self._slice_actor: pv.Actor | None = None
        self._legend_label_actors: list[vtkTextActor] = []
        self._shown: ShownAnalysis | None = None
        self._shown_is_stored = False
        # The one background job (see _start_job): its worker and kind until the thread
        # ends; the status bar shows the job's own message until its result arrives.
        self._worker: JobWorker | None = None
        self._worker_kind: str | None = None
        self._job_status_kind: str | None = None
        self._job_stage: str | None = None
        self._job_canceling = False  # the job accepted a cancel and is about to end
        self._job_cancel_refused = False  # a cancel of the job came too late
        self._job_succeeded = False
        self._job_handler_failed = False  # the success handler reported a failure
        self._job_success_handler: Callable[[object], None] | None = None
        self._job_failure_handler: Callable[[BaseException], None] | None = None
        # A success message the status bar shows when the job has ended (Save, Export).
        self._job_done_message: str | None = None
        # A result or error handler of the job is running (it may hold a modal dialog); the
        # end of the thread is handled after it returns.
        self._in_job_handler = False
        self._finish_pending = False
        # The elapsed time of the running job: its start on ``clock``, and a timer that
        # refreshes the status bar once a second (see _on_elapsed_tick).
        self._clock = clock
        self._job_started_s: float | None = None
        self._elapsed_timer = QTimer(self)
        # Precise: a coarse timer may fire a little early and show the same second twice.
        self._elapsed_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._elapsed_timer.setInterval(_ELAPSED_TICK_MS)
        self._elapsed_timer.timeout.connect(self._on_elapsed_tick)
        self._closed = False
        self._legend_refit_pending = False
        self._analysis_failure: main_window_analysis.AnalysisFailure | None = None
        self._project_path: Path | None = None
        self._loaded_project: LoadedProject | None = None
        # The open project as the window last read it from its file or wrote it, without the
        # unsaved changes. Saving compares both with the file to see who changed a setting.
        self._saved_project: LoadedProject | None = None
        self._modified = False
        # The file may lack analyses that the window lists: the project was not read back after an
        # analysis (see main_window_analysis.on_analysis_failed), or a job found that the file
        # lacks them (see main_window_unsaved). Unlike _analysis_failure, only reading, saving or
        # replacing the project clears it.
        self._file_may_lack_analyses = False
        # A job found that the file holds another casting model, or that it cannot be read as a
        # project, so File > Save is refused (main_window_unsaved.save_is_refused).
        self._file_holds_another_model = False
        self._file_is_no_project = False
        # Called after the running save job has succeeded (see save_current_project).
        self._after_save: Callable[[], object] | None = None
        # Starts the failed job again, with the user's answer to a question its failure handler
        # asked, or the save that the user chose before a project is opened again; called when the
        # job has ended (see main_window_jobs.finish_job).
        self._retry_job: Callable[[], bool] | None = None
        self._mold_top_actor: pv.Actor | None = None
        self._parting_plane_actor: pv.Actor | None = None

        self.project_panel = ProjectPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.project_panel)
        self.project_panel.hide()
        self.project_panel.analysis_selected.connect(self.show_stored_analysis)
        self.parting_plane_panel = PartingPlanePanel(self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.parting_plane_panel)
        self.parting_plane_panel.hide()
        self.parting_plane_panel.offset_chosen.connect(self.set_parting_plane)
        self.workflow_steps_panel = WorkflowStepsPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.workflow_steps_panel)
        self.workflow_steps_panel.hide()
        self.model_panel = ModelPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.model_panel)
        self.model_panel.hide()
        self.field_panel = FieldPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.field_panel)
        self.field_panel.hide()
        self.feeding_zone_panel = FeedingZonePanel(self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.feeding_zone_panel)
        self.feeding_zone_panel.hide()
        self.feeding_zone_panel.warning_text = self.field_panel.warning_message
        self.feeding_zone_panel.zone_selected.connect(self._on_zone_selected)
        self.feeding_zone_panel.markers_visible_changed.connect(self._on_markers_visible)
        self.feeding_zone_panel.convergence_requested.connect(self.check_hot_spot_convergence)
        self.feeding_zone_panel.routes_requested.connect(self.find_feeding_routes)
        self._zone_markers: ZoneMarkerView | None = None
        self._gating = main_window_gating.GatingState()
        self._riser_view = main_window_risers.RiserView()
        main_window_risers.add_riser_panel(self)
        main_window_gating_parts.add_gating_parts_panel(self)
        main_window_chills.add_chill_panel(self)
        main_window_gating.add_gating_panels(self)
        self._riser_proposals = main_window_riser_proposals.RiserProposalState()
        main_window_riser_proposals.add_riser_proposal_panel(self)
        self.riser_panel.risers_changed.connect(self._update_step_action)
        self.gating_parts_panel.parts_changed.connect(self._update_step_action)
        self._solidification = main_window_solidification.SolidificationWindows()
        main_window_solidification.add_actions(self)
        self.find_hot_spots_action = QAction(self)
        self.field_panel.slice_changed.connect(self._on_slice_changed)
        self.field_panel.import_warning_text = self.model_panel.message_for_code
        # The panels show numbers with the decimal separator of the current UI language.
        for panel in (
            self.project_panel,
            self.model_panel,
            self.field_panel,
            self.feeding_zone_panel,
        ):
            panel.decimal_point = self.decimal_point
        self.parting_plane_panel.set_ui_language(switcher.language)

        self.progress_bar = QProgressBar(self)
        # A busy indicator, until a job reports a fraction (see _on_job_progress).
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setMaximumWidth(_PROGRESS_BAR_WIDTH_PX)
        self.progress_bar.hide()
        self.statusBar().addPermanentWidget(self.progress_bar)
        # Cancels the running job; there only while a job runs that can be canceled. Like the
        # entry in the Analysis menu, which has the same action.
        self.cancel_job_action = QAction(self)
        self.cancel_job_action.setVisible(False)
        self.cancel_job_button = QToolButton(self)
        self.cancel_job_button.setObjectName("cancelJobButton")
        self.cancel_job_button.setDefaultAction(self.cancel_job_action)
        self.cancel_job_button.hide()
        self.statusBar().addPermanentWidget(self.cancel_job_button)
        # The foundry profile in use (File > Foundry profile): a permanent label, so the
        # messages of the status bar do not hide it.
        self._profile_check: ProfileSettingCheck | None = None
        self.profile_label = QLabel(self)
        self.profile_label.setObjectName(main_window_profile.PROFILE_LABEL_OBJECT_NAME)
        # A profile name, path or error may contain "<": never read it as rich text.
        self.profile_label.setTextFormat(Qt.TextFormat.PlainText)
        self.statusBar().addPermanentWidget(self.profile_label)

        self.plotter: QtInteractor | None = None
        self._fitted_camera: main_window_camera.FittedCamera | None = None
        self.view_unavailable_label: QLabel | None = None
        if view_3d:
            self.plotter = View3D(self)
            self.plotter.installEventFilter(self)
            # pyvistaqt's own drop handler would add any dropped mesh file to the scene;
            # drops go to the window instead (see dropEvent).
            self.plotter.setAcceptDrops(False)
            self.setCentralWidget(self.plotter)
            self.plotter.renderer.add_axes()
            self._fitted_camera = main_window_camera.FittedCamera(self.plotter.renderer)
        else:
            self.view_unavailable_label = QLabel(self)
            self.view_unavailable_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.view_unavailable_label.setWordWrap(True)
            self.setCentralWidget(self.view_unavailable_label)
            # Without a 3D view there is no slice to choose: the panel shows numbers only.
            self.field_panel.set_slice_controls_visible(False)
        self.show_surface(surface_mesh_from_polydata(demo_solid()))

        main_window_menus.build_menus(self)
        self._set_shortcuts()

        self.setAcceptDrops(True)
        main_window_drop.forward_floating_dock_drops(self)
        self.resize(*_DEFAULT_WINDOW_SIZE_PX)
        restore_window_layout(settings, self)  # after the default size and all docks
        main_window_gating.place_panels_after_restore(self, settings)
        main_window_riser_proposals.place_panel_after_restore(self, settings)
        self._left_panel_heights = LeftPanelHeights(self, settings)
        self._update_recent_menu()
        self._update_actions()
        self.check_profile()
        self.retranslate_ui()

    # -- language ----------------------------------------------------------------------

    def set_language(self, language: str) -> None:
        """Switch the UI language at runtime and remember the choice."""
        # First: setting the texts of the panel puts the last confirmed height into the field.
        self.parting_plane_panel.commit_pending_input()
        try:
            self._switcher.set_language(language)
        except FileNotFoundError as error:
            # A missing compiled translation: keep the current language and its menu mark,
            # and tell the user (the windowed build has no console for the log line).
            _log.warning("cannot switch to the language %r: %s", language, error)
            self.language_actions[self._switcher.language].setChecked(True)
            QMessageBox.warning(
                self,
                self.tr("Language"),
                plain_box_text(
                    self.tr("The language {language} could not be loaded: {error}").format(
                        language=LANGUAGE_NAMES.get(language, language), error=error
                    )
                ),
            )
            return
        save_language(self._settings, language)
        self.language_actions[language].setChecked(True)
        self.parting_plane_panel.set_ui_language(language)
        self._deliver_language_change()
        # Last, because longer texts make the panels wider and the 3D view narrower.
        main_window_camera.refit_untouched_view(self)

    def _deliver_language_change(self) -> None:
        """Set the texts of the window and of everything in it now, and only once.

        Installing a translator posts a ``LanguageChange`` event to every top-level widget, or
        to its native window once it has one. A widget passes the event on to its child widgets,
        also to those that are windows of their own (a floating panel, an open dialog), so these
        would set their texts twice. The window therefore sends the event itself and withdraws
        the posted ones.
        """
        for widget in QApplication.topLevelWidgets():
            ancestor: QWidget | None = widget
            while ancestor is not None and ancestor is not self:
                ancestor = ancestor.parentWidget()
            if ancestor is None:
                continue  # not in this window: it still gets its own event
            for receiver in (widget, widget.windowHandle()):
                if receiver is not None:
                    QCoreApplication.removePostedEvents(receiver, QEvent.Type.LanguageChange.value)
        with _reported_text_errors([self, *self.findChildren(QWidget)]):
            QCoreApplication.sendEvent(self, QEvent(QEvent.Type.LanguageChange))

    def decimal_point(self) -> str:
        """Return the decimal separator of the current UI language (``","`` for Polish)."""
        return language_decimal_point(self._switcher.language)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _set_shortcuts(self) -> None:
        """Give the actions of :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS` their keys."""
        main_window_menus.set_shortcuts(self)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.window_title())
        self.file_menu.setTitle(self.tr("&File"))
        self.new_project_action.setText(self.tr("&New project from model..."))
        self.new_project_action.setStatusTip(
            self.tr("Create a project from a casting model in STL or STEP format")
        )
        self.open_project_action.setText(self.tr("Open &project..."))
        self.open_project_action.setStatusTip(self.tr("Open a project (.mrcast)"))
        self.recent_menu.setTitle(self.tr("Open &recent"))
        self.clear_recent_action.setText(self.tr("&Clear list"))
        self.clear_recent_action.setStatusTip(self.tr("Remove all projects from this list"))
        self.save_project_action.setText(self.tr("&Save"))
        self.save_project_action.setStatusTip(self.tr("Save the open project"))
        self.save_project_as_action.setText(self.tr("Save &as..."))
        self.save_project_as_action.setStatusTip(
            self.tr(
                "Save the open project to a new file, or create a project from the model "
                "opened without a project"
            )
        )
        self.export_report_action.setText(self.tr("&Export report..."))
        self.export_report_action.setStatusTip(
            self.tr("Write an HTML or PDF report of the open project as saved in its file")
        )
        self.export_report_with_gating_action.setText(
            self.tr("Export report with &gating calculation...")
        )
        self.export_step_action.setText(self.tr("Export S&TEP..."))
        self.export_step_action.setStatusTip(
            self.tr(
                "Write the solid stored in the open project, the risers of the panel Risers and "
                "the parts of the panel Gating system to a STEP file (available when there is one "
                "of them)"
            )
        )
        self.open_model_action.setText(self.tr("Open &model..."))
        self.open_model_action.setStatusTip(
            self.tr(
                "Open a casting model in STL or STEP format without a project; "
                "analysis results are not saved"
            )
        )
        self.profile_menu.setTitle(self.tr("Foundry pro&file"))
        self.choose_profile_action.setText(self.tr("&Choose directory..."))
        self.choose_profile_action.setStatusTip(
            self.tr("Choose the directory of the foundry profile to work with")
        )
        self.forget_profile_action.setText(self.tr("&Forget directory"))
        self.forget_profile_action.setStatusTip(
            self.tr("Stop using the chosen foundry profile directory")
        )
        main_window_profile.update_profile_status(self)
        self.quit_action.setText(self.tr("&Quit"))
        self.quit_action.setStatusTip(self.tr("Quit the application"))
        self.analysis_menu.setTitle(self.tr("A&nalysis"))
        self.analyze_action.setText(self.tr("&Analyze"))
        self.analyze_action.setStatusTip(
            self.tr("Generate a voxel grid of the casting model and compute its distance field")
        )
        self.find_hot_spots_action.setText(self.tr("Find &hot spots"))
        self.find_hot_spots_action.setStatusTip(
            self.tr(
                "Find the hot spots and feeding zones of the shown distance field; "
                "the result is not saved in the project"
            )
        )
        self.cancel_job_action.setText(self.tr("Cancel the &running operation"))
        self.cancel_job_action.setIconText(self.tr("Cancel"))  # the text of the button
        cancel_tip = self.tr("Stop the running operation; the results shown stay as they are")
        self.cancel_job_action.setStatusTip(cancel_tip)
        self.cancel_job_action.setToolTip(cancel_tip)
        main_window_gating.retranslate_gating_actions(self)
        main_window_risers.retranslate_riser_action(self)
        main_window_gating_parts.retranslate_gating_parts_action(self)
        main_window_parts_page.retranslate_export_action(self)
        main_window_chills.retranslate_chill_action(self)
        main_window_riser_proposals.retranslate_riser_proposals(self)
        main_window_solidification.retranslate_actions(self)
        self.compute_settings_action.setText(self.tr("&Computation settings..."))
        self.compute_settings_action.setStatusTip(
            self.tr(
                "Choose how many processor threads the distance field, the narrow gap checks and "
                "the solidification simulation use"
            )
        )
        self.tool_bar.setWindowTitle(self.tr("Tool bar"))
        if self.plotter is not None:
            self.plotter.setAccessibleName(self.tr("3D view"))
        self.progress_bar.setAccessibleName(self.tr("Job progress"))
        self._update_progress_bar_texts()  # the running job's message in the new language
        self.orientation_menu.setTitle(self.tr("&Orientation"))
        # A number mnemonic (&1 ... &6, in the order of MOLD_TOP_LABELS) picks an entry in the
        # open menu: the entries share their first letters (+X and -X) in both languages. The
        # prefix stays outside tr(), as in File > Open recent, so the translation is unchanged.
        for number, (axis, action) in enumerate(self.mold_top_actions.items(), start=1):
            label = MOLD_TOP_LABELS[axis]
            text = self.tr("Mold top: {direction}").format(direction=label)
            action.setText(f"&{number} {text}")
            action.setStatusTip(
                self.tr("The mold top is in the {direction} direction of the model").format(
                    direction=label
                )
            )
        self.reset_view_action.setText(self.tr("&Reset view"))
        self.reset_view_action.setStatusTip(self.tr("Show the whole model in the 3D view"))
        self.material_menu.setTitle(self.tr("Mat&erial"))
        self.choose_alloy_action.setText(self.tr("&Alloy..."))
        self.choose_alloy_action.setStatusTip(
            self.tr("Choose the alloy of the open project from the alloys of the foundry profile")
        )
        self.view_menu.setTitle(self.tr("&View"))
        main_window_display.retranslate_display_actions(self)
        main_window_camera.retranslate_camera_actions(self)
        for dock in self.panel_view_actions:
            side_panel.retranslate_title_bar_buttons(dock)
        self.language_menu.setTitle(self.tr("&Language"))
        for language, action in self.language_actions.items():
            # The language name stays in that language, as in the menu entry itself.
            action.setStatusTip(
                self.tr("Switch the application to {language}").format(
                    language=LANGUAGE_NAMES[language]
                )
            )
        self.help_menu.setTitle(self.tr("&Help"))
        self.user_guide_action.setText(self.tr("&User guide"))
        self.user_guide_action.setStatusTip(self.tr("Read the user guide (works offline)"))
        self.keyboard_shortcuts_action.setText(self.tr("&Keyboard shortcuts"))
        self.keyboard_shortcuts_action.setStatusTip(
            self.tr("List the keyboard shortcuts of the window")
        )
        self.about_action.setText(self.tr("&About"))
        self.about_action.setStatusTip(
            self.tr("Show the version of the application and its log file")
        )
        self.licenses_action.setText(self.tr("&Third-party licenses"))
        self.licenses_action.setStatusTip(
            self.tr("Show the licenses of the third-party software used by the application")
        )
        self.about_qt_action.setText(self.tr("About &Qt"))
        self.about_qt_action.setStatusTip(self.tr("Show the version and license of Qt"))
        # Of _update_actions() only what sets texts: the state is the same, and the parting
        # plane panel would set its texts once more.
        self._set_mold_top_tool_tips()
        self._update_gating()
        if self.view_unavailable_label is not None:
            self.view_unavailable_label.setText(self.view_unavailable_text())
        self.statusBar().showMessage(self.status_text())
        if self._shown is not None:
            # The legend title is drawn in the 3D scene; redraw it in the new language.
            self._show_slice()

    def window_title(self) -> str:
        """Return the window title: the project file name and the product name.

        The file name starts with ``*`` while the project has unsaved changes.
        """
        return main_window_texts.window_title(self)

    def stage_text(self, stage: str) -> str:
        """Return the status bar message of an analysis stage (a workflow ``STAGE_*`` key)."""
        return main_window_texts.stage_text(self, stage)

    def job_text(self, kind: str) -> str:
        """Return the status bar message while a background job of ``kind`` runs."""
        return main_window_texts.job_text(self, kind)

    def job_canceled_text(self, kind: str) -> str:
        """Return the status bar message after a background job of ``kind`` was canceled."""
        return main_window_texts.job_canceled_text(self, kind)

    def _job_message(self) -> str | None:
        """Return the message of the running job without its elapsed time, if a job runs."""
        return main_window_texts.job_message(self)

    def status_text(self) -> str:
        """Return the status bar message for the current state."""
        return main_window_texts.status_text(self)

    def _with_elapsed_time(self, message: str) -> str:
        """Return ``message`` of the running job followed by its elapsed time."""
        return main_window_texts.with_elapsed_time(self, message)

    def legend_title(self) -> str:
        """Return the title of the color legend; its unit is millimeters."""
        return main_window_texts.legend_title(self)

    def view_unavailable_text(self) -> str:
        """Return the message shown in place of the 3D view when OpenGL is not usable."""
        return main_window_texts.view_unavailable_text(self)

    # -- dialogs -----------------------------------------------------------------------

    def about_title(self) -> str:
        """Return the title of the About dialog."""
        return main_window_help.about_title(self)

    def about_text(self) -> str:
        """Return the text of the About dialog."""
        return main_window_help.about_text(self)

    def show_about(self) -> None:
        """Show the About dialog."""
        main_window_help.show_about(self)

    def show_user_guide(self) -> None:
        """Open the offline user guide at its first page, or say that it is missing."""
        main_window_help.show_user_guide(self)

    def show_keyboard_shortcuts(self) -> None:
        """Show the list of the window's keyboard shortcuts (Help > Keyboard shortcuts)."""
        main_window_help.show_keyboard_shortcuts(self)

    def show_third_party_notices(self) -> None:
        """Open the installed third-party notices file, or say that this run has none."""
        main_window_help.show_third_party_notices(self)

    def show_about_qt(self) -> None:
        """Show the standard "About Qt" dialog."""
        main_window_help.show_about_qt(self)

    def open_model_dialog(self) -> None:
        """Ask for a casting model file (and the unit of an STL file), then import it."""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Open model"), "", ";;".join(self.model_file_filters())
        )
        if not path:
            return
        model = Path(path)
        try:
            model_format = model_format_for(model)  # without building the registry
        except ModelImportError as error:
            self._show_import_error(model, error)
            return
        unit = None
        if not model_format.declares_units:
            unit = self.ask_stl_unit(model.name)
            if unit is None:
                return
        self.maybe_save_changes(partial(self.load_model, model, unit))

    def project_file_filters(self) -> list[str]:
        """Return the file dialog filters of project files."""
        return [self.tr("mrFOUNDRY projects (*.mrcast)")]

    def new_project_dialog(self) -> None:
        """Ask for a casting model (and the unit of an STL file) and the project file.

        Then import the model and create the project (:meth:`create_project`).
        """
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("New project from model"), "", ";;".join(self.model_file_filters())
        )
        if path:
            self.new_project_from_model(Path(path))

    def new_project_from_model(self, model: Path) -> bool:
        """Ask for the unit of an STL file and the project file, then create the project.

        This is File > New project from model after the casting model ``model`` was chosen
        (also by dropping it on the window). Returns whether the creation goes on: ``False``
        when the format is unknown (after a dialog), the user cancels a question, or another
        job runs.
        """
        if self.is_busy:
            return False
        try:
            model_format = model_format_for(model)  # without building the registry
        except ModelImportError as error:
            self._show_import_error(model, error)
            return False
        unit = None
        if not model_format.declares_units:
            unit = self.ask_stl_unit(model.name)
            if unit is None:
                return False
        target = self.ask_project_target(model)
        if target is None:
            return False
        # An existing file was confirmed: by the dialog for the name it returned, or by
        # ``_ask_save_path`` when the suffix ``.mrcast`` was added to that name.
        return self.maybe_save_changes(
            partial(self.create_project, model, unit, target, overwrite=True)
        )

    def ask_project_target(self, model: Path) -> Path | None:
        """Ask where to save the new project of ``model``; return the path or ``None``.

        ``.mrcast`` is added to a name without it (:meth:`project_output_path`), and the user
        is asked before an existing file is replaced. ``None`` as for :meth:`_ask_save_path`.
        """
        return self._ask_save_path(
            self.tr("Save the new project"),
            model.with_name(file_stem(model) + PROJECT_SUFFIX),
            self.project_file_filters(),
            lambda chosen, _selected_filter: self.project_output_path(chosen),
            partial(self._show_project_error, saving=True),
        )

    @staticmethod
    def project_output_path(target: Path) -> Path:
        """Return ``target`` with ``.mrcast`` added unless it already has that suffix.

        The rule is :func:`mrfoundry.app.project_file_name.project_output_path`, shared with
        ``mrf import -o``.
        """
        return project_output_path(target)

    def open_project_dialog(self) -> None:
        """Ask for a project file and open it (:meth:`open_project`)."""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Open project"), "", ";;".join(self.project_file_filters())
        )
        if path:
            self.maybe_save_changes(partial(self.open_project, Path(path)))

    @property
    def recent_projects(self) -> list[Path]:
        """The projects listed in File > Open recent, newest first."""
        return main_window_recent.recent_projects(self)

    def open_recent_project(self, path: Path) -> bool:
        """Open the recent project ``path`` as File > Open project opens a chosen file."""
        return main_window_recent.open_recent_project(self, path)

    def clear_recent_projects(self) -> None:
        """Empty the list of File > Open recent."""
        main_window_recent.clear_recent_projects(self)

    def _remember_project(self, path: Path) -> None:
        """Put ``path`` at the top of File > Open recent (it was opened or saved)."""
        main_window_recent.remember_project(self, path)

    def _update_recent_menu(self) -> None:
        """Fill File > Open recent from the stored list and enable it when it fits."""
        main_window_recent.update_recent_menu(self)

    def _open_recent_entry(self, path: Path, _checked: bool = False) -> None:
        main_window_recent.open_recent_entry(self, path, _checked)

    def model_file_filters(self) -> list[str]:
        """Return the file dialog filters: all casting models first, then each format."""
        return [
            self.tr("Casting models (*.stl *.STL *.step *.STEP *.stp *.STP)"),
            self.tr("STL files (*.stl *.STL)"),
            self.tr("STEP files (*.step *.STEP *.stp *.STP)"),
        ]

    def stl_unit_names(self) -> list[str]:
        """Return the names of the units in :data:`STL_UNITS`, in the same order."""
        labels = self.stl_unit_labels()
        return [labels[unit] for unit in STL_UNITS]

    def stl_unit_labels(self) -> dict[str, str]:
        """Return the translated label of every unit, keyed by its symbol."""
        return {
            "mm": self.tr("millimeters (mm)"),
            "cm": self.tr("centimeters (cm)"),
            "m": self.tr("meters (m)"),
            "in": self.tr("inches (in)"),
        }

    def ask_stl_unit(self, name: str) -> str | None:
        """Ask for the length unit of an STL file; return its symbol (e.g. ``"mm"``) or ``None``."""
        names = self.stl_unit_names()
        # The label belongs to the input field, so Qt reads a single "&" as a shortcut mark.
        shown_name = name.replace("&", "&&")
        choice, accepted = QInputDialog.getItem(
            self,
            self.tr("STL unit"),
            plain_box_text(
                self.tr("Length unit of the coordinates in {name}:").format(name=shown_name)
            ),
            names,
            0,
            False,
        )
        if not accepted or choice not in names:
            return None
        return STL_UNITS[names.index(choice)]

    # -- model import ------------------------------------------------------------------

    @property
    def reader_registry(self) -> ReaderRegistry:
        """The readers of the model import (STL and STEP), built on first use.

        Building it does not load OCP, but the first read of a STEP file does, which takes
        about a second, so the window itself never reads a model on the GUI thread: its jobs
        get the provider and read in their thread.
        """
        return self._reader_registry()

    @property
    def import_result(self) -> ImportResult | None:
        """The last imported casting model, or ``None`` while the demo solid is shown."""
        return self._import_result

    @property
    def surface_mesh(self) -> SurfaceMesh | None:
        """The surface mesh that :meth:`start_analysis` analyzes."""
        return self._surface_mesh

    @property
    def project_path(self) -> Path | None:
        """The ``.mrcast`` file of the open project, or ``None`` without a project."""
        return self._project_path

    @property
    def loaded_project(self) -> LoadedProject | None:
        """The open project with its unsaved changes, or ``None`` without a project."""
        return self._loaded_project

    def load_model(self, path: Path, source_unit: str | None = None) -> bool:
        """Import the casting model at ``path`` and show it without a project."""
        return main_window_project.load_model(self, path, source_unit)

    def _on_model_imported(self, result: object) -> None:
        main_window_project.on_model_imported(self, result)

    def create_project(
        self, model: Path, source_unit: str | None, project: Path, *, overwrite: bool = False
    ) -> bool:
        """Import the casting model ``model`` and create the project ``project`` from it."""
        return main_window_project.create_project(
            self, model, source_unit, project, overwrite=overwrite
        )

    def _on_project_created(self, opened: object) -> None:
        main_window_project.on_project_created(self, opened)

    def _on_create_project_failed(self, model: Path, project: Path, error: BaseException) -> None:
        main_window_project.on_create_project_failed(self, model, project, error)

    def open_project(self, path: Path) -> bool:
        """Open the project ``path``: show its casting model and list its analyses."""
        return main_window_project.open_project(self, path)

    def _on_open_project_failed(self, path: Path, error: BaseException) -> None:
        main_window_project.on_open_project_failed(self, path, error)

    def _on_open_project_read(self, ask: bool, opened: object) -> None:
        main_window_project.on_open_project_read(self, ask, opened)

    def _on_project_opened(self, opened: object) -> None:
        main_window_project.on_project_opened(self, opened)

    def save_current_project(self, then: Callable[[], object] | None = None) -> bool:
        """Write the open project to its file; call ``then`` once the save has succeeded."""
        return main_window_project.save_current_project(self, then)

    def save_as_dialog(self) -> bool:
        """Ask for a new project file and save the project or the opened model to it."""
        return main_window_save_as.save_as_dialog(self)

    def _save_as_then(self, then: Callable[[], object]) -> bool:
        """Ask for a new project file, save to it and call ``then`` once that has succeeded."""
        return main_window_save_as.save_as_dialog(self, then)

    def _save_to_go_on(self, then: Callable[[], object]) -> bool:
        """Save as the question "Unsaved changes" offers, and call ``then`` once that succeeded.

        A file that holds another casting model, or that cannot be read as a project, is not
        overwritten: then this is File > Save as.
        """
        if main_window_unsaved.save_is_refused(self):
            return self._save_as_then(then)
        return self.save_current_project(then=then)

    def save_project_as(self, target: Path) -> bool:
        """Save the open project, or the model opened without a project, to ``target``."""
        return main_window_save_as.save_project_as(self, target)

    # -- foundry profile ---------------------------------------------------------------

    def check_profile(self) -> ProfileSettingCheck | None:
        """Check the stored foundry profile directory and show the result in the status bar."""
        return main_window_profile.check_profile(self)

    def choose_profile_dialog(self) -> bool:
        """Ask for a foundry profile directory, store it and check it."""
        return main_window_profile.choose_profile_dialog(self)

    def set_profile_dir(self, directory: Path) -> ProfileSettingCheck | None:
        """Store ``directory`` as the foundry profile directory and check it."""
        return main_window_profile.set_profile_dir(self, directory)

    def forget_profile_dir(self) -> None:
        """Forget the stored foundry profile directory."""
        main_window_profile.forget_profile_dir(self)

    # -- alloy -------------------------------------------------------------------------

    def choose_alloy_dialog(self) -> bool:
        """Show the alloy dialog for the open project and set the chosen alloy."""
        return alloy_dialog.choose_alloy_dialog(self)

    def set_alloy(self, choice: AlloyChoice) -> bool:
        """Set the alloy of the open project to ``choice`` and mark the project modified."""
        return alloy_dialog.set_alloy(self, choice)

    def _on_project_saved(self, path: Path, loaded: object) -> None:
        main_window_project.on_project_saved(self, path, loaded)

    def _refresh_project(self, loaded: LoadedProject) -> None:
        """Hold ``loaded`` as the open project and list its analyses, keeping the selection."""
        main_window_project.refresh_project(self, loaded)

    @property
    def is_modified(self) -> bool:
        """Whether the open project has changes that are not saved in its file."""
        return self._modified

    @property
    def _could_lose_changes(self) -> bool:
        """Whether dropping the open project could lose something that its file does not hold.

        That is an unsaved change, or earlier analyses that the file may lack.
        """
        return self._modified or self._file_may_lack_analyses

    def maybe_save_changes(self, then: Callable[[], object]) -> bool:
        """Offer to save unsaved changes of the open project, then call ``then``.

        Earlier analyses that the file may lack count as such. Without any, nothing is asked and
        ``then`` is called at once. Otherwise the user saves, discards the changes, or cancels.
        Saving runs as a background job (:meth:`save_current_project`) and ``then`` is called only
        after it has succeeded; when it fails, the error dialog shows and nothing goes on. Discard
        calls ``then`` at once. Returns whether ``then`` was called or will be after the save:
        ``False`` when the user cancels or the save cannot start. When the file holds another
        casting model or cannot be read as a project, the save is File > Save as; cancelling its
        file dialog cancels here too.

        Unsaved gating inputs, risers, parts of the gating system and chills, which are in no
        project, are offered for saving before that. The first question is about the sheet of a
        simulation whose results file was not written, or was changed, moved or deleted since: a
        user who goes back to save it must not have saved or discarded anything yet.
        """
        if not main_window_solidification.may_drop_result(self):
            return False
        if not self.gating_input_panel.maybe_save_changes():
            return False
        if not self.riser_panel.maybe_save_changes():
            return False
        if not self.gating_parts_panel.maybe_save_changes():
            return False
        if not self.chill_panel.maybe_save_changes():
            return False
        self.parting_plane_panel.commit_pending_input()
        if not self._could_lose_changes or self._project_path is None:
            then()
            return True
        answer = self._ask_save_changes(self._project_path)
        if answer == QMessageBox.StandardButton.Save:
            then = main_window_risers.unless_inputs_changed(self, then)
            then = main_window_chills.unless_chills_changed(self, then)
            return self._save_to_go_on(main_window_gating_parts.unless_parts_changed(self, then))
        if answer == QMessageBox.StandardButton.Discard:
            then()
            return True
        return False

    def _ask_save_changes(self, path: Path) -> QMessageBox.StandardButton:
        """Ask whether to save what the file of the project ``path`` does not, or may not, hold.

        That is the unsaved changes, earlier analyses that the file may lack, or both.
        """
        if main_window_unsaved.save_is_refused(self):
            return main_window_unsaved.ask_save_as(self, path)
        if not main_window_unsaved.only_analyses_in_doubt(self):
            text = self.tr("The project {name} has unsaved changes. Save them?")
        else:
            text = self.tr(
                "The project file {name} may no longer hold all earlier analyses listed in this "
                "window. Save the project to keep them?"
            )
        text = main_window_unsaved.with_earlier_analyses_note(self, text.format(name=path.name))
        buttons = (
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        return QMessageBox.question(
            self,
            self.tr("Unsaved changes"),
            plain_box_text(text),
            buttons,
            QMessageBox.StandardButton.Save,
        )

    def _set_modified(self, modified: bool) -> None:
        self._modified = modified
        self.setWindowTitle(self.window_title())
        # Every change of the open project ends here (mold top, parting plane, alloy).
        self.workflow_steps_panel.set_project(self._loaded_project)
        self._update_gating()
        main_window_solidification.update_state(self)

    @property
    def mold_orientation(self) -> MoldOrientation | None:
        """The mold orientation of the open project's casting model, or ``None`` if not set."""
        return main_window_mold.mold_orientation(self)

    def set_mold_top(self, axis: MoldUpAxis) -> bool:
        """Set the mold top of the open project's casting model to the model axis ``axis``."""
        return main_window_mold.set_mold_top(self, axis)

    @property
    def parting_plane(self) -> PartingPlane | None:
        """The parting plane of the open project's casting model, or ``None`` if not set."""
        return main_window_mold.parting_plane(self)

    def parting_plane_range_m(self) -> tuple[float, float] | None:
        """Return the lowest and highest offset of the model along the mold top, in meters."""
        return main_window_mold.parting_plane_range_m(self)

    def set_parting_plane(self, offset_m: float | None) -> bool:
        """Place the flat parting plane at ``offset_m`` along the mold top, or remove it."""
        return main_window_mold.set_parting_plane(self, offset_m)

    def report_file_filters(self) -> list[str]:
        """Return the file dialog filters of report files."""
        return main_window_report.report_file_filters(self)

    def report_output_path(
        self, target: Path, selected_filter: str, suggested_name: str | None = None
    ) -> Path:
        """Return the path to write for ``target`` and the filter the user selected."""
        return main_window_report.report_output_path(self, target, selected_filter, suggested_name)

    def export_report_dialog(self) -> bool:
        """Ask for an HTML or PDF file and write the report of the open project to it."""
        return main_window_report.export_report_dialog(self)

    def export_report_with_gating_dialog(self) -> bool:
        """Do the same with the gating calculation that the window shows in the report."""
        return main_window_report.export_report_with_gating_dialog(self)

    def _ask_save_path(
        self,
        title: str,
        start: Path,
        filters: list[str],
        finalize: Callable[[Path, str], Path],
        show_error: Callable[[Path, OSError], None],
    ) -> Path | None:
        """Ask for a file to write and return the path that will really be written.

        This is the one save dialog of the window (new project, Save as, and the exports of the
        report, the STEP solid, the gating calculation and the parts list).
        ``finalize(chosen, selected_filter)`` turns the name the dialog returned into the
        final path, adding a suffix when the name has none. Returns ``None`` when the dialog
        is cancelled, the final path is an existing folder, or the user declines to replace
        an existing file that the added suffix led to (see
        :meth:`_confirm_added_suffix_overwrite`). Also when the system cannot tell whether
        the final path exists, for example in a folder without access: then
        ``show_error(final, error)`` tells the user that the file was not written.
        """
        target, selected_filter = QFileDialog.getSaveFileName(
            self, title, str(start), ";;".join(filters)
        )
        if not target:
            return None
        chosen = Path(target)
        final = finalize(chosen, selected_filter)
        try:
            confirmed = self._confirm_added_suffix_overwrite(chosen, final)
        except OSError as error:
            show_error(final, error)
            return None
        return final if confirmed else None

    def _confirm_added_suffix_overwrite(self, chosen: Path, final: Path) -> bool:
        """Return whether writing ``final`` may go on after the file dialog returned ``chosen``.

        The dialog confirms overwriting only the name the user typed. When a suffix was added
        afterwards (``final`` differs from ``chosen``) and that file exists, the user is asked
        here; a name that was not changed needs no second question. When ``final`` is an
        existing folder, nothing is offered for replacement: the user is told and the save
        does not start. Raises ``OSError`` when ``final`` cannot be checked.
        """
        if path_is_dir(final):
            QMessageBox.warning(
                self,
                self.tr("Folder exists"),
                plain_box_text(
                    self.tr("A folder named {name} already exists. Choose another name.").format(
                        name=final.name
                    )
                ),
            )
            return False
        if final == chosen or not path_exists(final):
            return True
        answer = QMessageBox.question(
            self,
            self.tr("Replace file"),
            plain_box_text(
                self.tr("{name} already exists. Do you want to replace it?").format(name=final.name)
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def export_report(
        self, output: Path, *, gating: main_window_gating.GatingRequest | None = None
    ) -> bool:
        """Write the report of the open project to ``output`` in a background job.

        ``gating`` is the request of the shown gating calculation, to have it in the report too.
        """
        return main_window_report.export_report(self, output, gating=gating)

    def step_file_filters(self) -> list[str]:
        """Return the file dialog filters of exported STEP files: AP214 (the default), AP242."""
        return main_window_step.step_file_filters(self)

    def step_schema_for_filter(self, selected_filter: str) -> StepSchema:
        """Return the STEP schema of the selected file dialog filter (AP214 when unknown)."""
        return main_window_step.step_schema_for_filter(self, selected_filter)

    @property
    def has_step_solid(self) -> bool:
        """Whether the open project holds a STEP solid in its ``cad/`` folder."""
        return main_window_step.has_step_solid(self)

    def export_step_dialog(self) -> bool:
        """Ask for a STEP file and write the solid of the open project or its risers, or both."""
        return main_window_step.export_step_dialog(self)

    @staticmethod
    def step_suggested_path(project: Path) -> Path:
        """Return the suggested STEP file for ``project``: ``<project>-export.step``."""
        return main_window_step.step_suggested_path(project)

    @staticmethod
    def step_output_path(target: Path) -> Path:
        """Return ``target`` with ``.step`` added unless it has one of the STEP suffixes."""
        return main_window_step.step_output_path(target)

    def export_step(
        self,
        output: Path,
        schema: StepSchema = "AP214",
        risers: Sequence[RiserSpec] = (),
        gating: GatingParts | None = None,
    ) -> bool:
        """Write the solid of the open project to the STEP file ``output`` in a background job.

        With ``risers`` they are fused with the solid, or written alone when there is none.
        The parts ``gating`` of a gating system are written as separate solids.
        """
        return main_window_step.export_step(self, output, schema, risers, gating)

    def _update_step_action(self) -> None:
        main_window_step.update_step_action(self)

    def _set_project(self, path: Path | None, loaded: LoadedProject | None) -> None:
        self._project_path = path
        self._loaded_project = loaded
        self._saved_project = loaded
        self._modified = False
        self._file_may_lack_analyses = False
        self._file_holds_another_model = False
        self._file_is_no_project = False
        # _show_import sets their heights, once the model of the project is known.
        self._project_panels_appeared = loaded is not None and self._left_panel_heights.any_hidden()
        self.project_panel.set_project(loaded.project if loaded is not None else None, path)
        main_window_analysis.update_current_analysis(self)
        self.project_panel.setVisible(loaded is not None)
        self.parting_plane_panel.forget_controls_range()
        self.parting_plane_panel.setVisible(loaded is not None)
        self.workflow_steps_panel.set_project(loaded)
        self.workflow_steps_panel.setVisible(loaded is not None)
        self.setWindowTitle(self.window_title())
        self._update_actions()

    def _show_import(self, result: ImportResult) -> None:
        if self._project_panels_appeared:
            # The note of the Parting plane panel must be about this model, not the one before.
            # All three panels must be shown: model_replaced may close the Workflow steps.
            self._project_panels_appeared = False
            self._surface_mesh = result.mesh
            self._update_parting_plane_panel()
            self._left_panel_heights.panels_shown()
        main_window_gating.model_replaced(self, result)
        main_window_risers.model_replaced(self, result)
        main_window_gating_parts.model_replaced(self, result)
        main_window_chills.model_replaced(self, result)
        self.show_surface(result.mesh)
        self._import_result = result
        main_window_analysis.update_current_analysis(self)  # compares the sizes with the model
        self.project_panel.set_import_warnings(result.warnings)
        self.model_panel.set_result(result, self._loaded_project)
        self.model_panel.show()
        self._update_actions()
        main_window_mold.show_mold_top(self, turn_view=False)
        main_window_mold.show_parting_plane(self)
        self._show_whole_scene()
        self.statusBar().showMessage(self.status_text())

    def _show_whole_scene(self) -> None:
        """Fit the isometric view of an opened model to everything drawn with it.

        Call it when the panels are shown or hidden and the mold top and the parting plane are
        drawn. Qt gives the 3D view the width a hidden panel leaves only in a later pass of the
        event loop, so the dock layout is brought up to date first: the camera is then fitted
        to the final size, and no later resize has to move it (issue #1970).
        """
        layout = self.layout()
        if layout is not None:
            layout.activate()
        main_window_camera.show_standard_view(self, main_window_camera.StandardView.ISOMETRIC)

    def _show_project_error(
        self, path: Path, error: BaseException, *, saving: bool = False
    ) -> None:
        if saving:
            title = self.tr("Cannot save project")
            text = self.tr("The project {name} could not be saved:\n{reason}")
            reason = describe_write_error(
                error,
                path,
                window_holds_analyses=main_window_unsaved.holds_earlier_analyses(self),
            )
        else:
            title = self.tr("Cannot open project")
            text = self.tr("The project {name} could not be opened:\n{reason}")
            reason = describe_error(error, opening_project=True)
        log_error(_log, f"project {path.name}", error)
        show_error_dialog(self, title, text.format(name=path.name, reason=reason), error)

    def _show_import_error(self, path: Path, error: BaseException) -> None:
        log_error(_log, f"opening model {path.name}", error)
        show_error_dialog(
            self,
            self.tr("Cannot open model"),
            self.tr("The file {name} could not be opened as a casting model:\n{reason}").format(
                name=path.name, reason=describe_error(error)
            ),
            error,
        )

    # -- 3D view -----------------------------------------------------------------------

    def show_surface(self, surface: SurfaceMesh) -> None:
        """Make ``surface`` (in meters) the analyzed model and show it in the 3D view.

        A distance field of the previous model is discarded. Without a 3D view the model
        is still kept, so it can be analyzed; only the drawing is skipped. The model is
        drawn like the one before it: as a wireframe or a surface, with or without its outline.
        The viewing direction of the model before is not kept: every model is shown in the
        isometric view, with the mold top of the open project up, or +Z without one.
        """
        display = main_window_display.model_display(self)
        self._clear_field()
        self._surface_mesh = surface
        self._model_actor = None
        self._outline_actor = None
        self._mold_top_actor = None
        self._parting_plane_actor = None
        if self.plotter is None:
            return
        self.plotter.clear_actors()
        self._model_actor = self.plotter.add_mesh(
            polydata_from_surface_mesh(surface),
            color=DEMO_COLOR,
            show_edges=False,
            smooth_shading=True,
            split_sharp_edges=True,
        )
        main_window_display.apply_model_display(self, display)
        main_window_camera.show_standard_view(self, main_window_camera.StandardView.ISOMETRIC)

    @property
    def has_shown_model(self) -> bool:
        """Whether the 3D view shows a model (there is no 3D view without OpenGL)."""
        return self.plotter is not None and self._model_actor is not None

    def reset_view(self) -> None:
        """Move the 3D view camera so that the whole model is shown, as after loading it.

        The viewing direction is kept, unlike after loading a model. Without a shown model
        nothing happens.
        """
        if self.plotter is None or self._model_actor is None:
            return
        self.plotter.renderer.reset_camera()

    # -- distance-field analysis -------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether a background job (analysis, import, open, save or export) is running.

        Also while a solidification simulation is estimated or run in its own window, and while
        a results window or the comparison reads a file.
        """
        return self._worker is not None or main_window_solidification.is_busy(self)

    @property
    def is_analysis_running(self) -> bool:
        """Whether a background analysis is in progress."""
        return self._worker is not None and self._worker_kind == JOB_ANALYSIS

    @property
    def shown_analysis(self) -> ShownAnalysis | None:
        """The analysis whose distance field is shown, or ``None``."""
        return self._shown

    @property
    def slice_actor(self) -> pv.Actor | None:
        """The actor of the shown distance-field slice, if any."""
        return self._slice_actor

    @property
    def mold_top_actor(self) -> pv.Actor | None:
        """The actor of the mold-top arrow, if one is shown."""
        return self._mold_top_actor

    @property
    def parting_plane_actor(self) -> pv.Actor | None:
        """The actor of the parting plane, if one is shown."""
        return self._parting_plane_actor

    def _ask_analysis_resolution(self) -> AnalysisResolution | None:
        """Ask for the analysis resolution; ``None`` when the user cancels."""
        return main_window_analysis.ask_analysis_resolution(self)

    def _analyze_with_chosen_resolution(self) -> None:
        main_window_analysis.analyze_with_chosen_resolution(self)

    def start_analysis(self, resolution: AnalysisResolution = AUTOMATIC) -> bool:
        """Start the distance-field analysis of the shown model in a child process.

        See :func:`mrfoundry.app.main_window_analysis.start_analysis`.
        """
        return main_window_analysis.start_analysis(self, resolution)

    def choose_compute_settings_dialog(self) -> bool:
        """Show the computation settings and store the choice for the next calculations."""
        return compute_settings_dialog.choose_compute_settings_dialog(self)

    def show_solidification_dialog(self) -> None:
        """Show the window that estimates and starts a solidification simulation."""
        main_window_solidification.show_dialog(self)

    def open_solidification_results_dialog(self) -> None:
        """Ask for the results file of a solidification simulation and play it."""
        main_window_solidification.open_results_dialog(self)

    # -- hot spots and feeding zones ---------------------------------------------------

    @property
    def zone_markers(self) -> ZoneMarkerView | None:
        """The hot spot markers in the 3D view, or ``None`` when there are none."""
        return main_window_zones.zone_markers(self)

    def _update_hot_spot_action(self) -> None:
        main_window_zones.update_hot_spot_action(self)

    def find_hot_spots(self) -> bool:
        """Find the hot spots and feeding zones of the shown analysis, in the background."""
        return main_window_zones.find_hot_spots(self)

    def check_hot_spot_convergence(self) -> bool:
        """Compare the hot spots of the zones shown with those at h/2, in the background."""
        return main_window_zones.check_hot_spot_convergence(self)

    def find_feeding_routes(self) -> bool:
        """Find the feeding routes for the riser zones selected in the panel, in the background."""
        return main_window_zones.find_feeding_routes(self)

    def _clear_feeding_zones(self) -> None:
        """Forget the zones and remove their markers (the analysis changes)."""
        main_window_zones.clear_feeding_zones(self)

    def _on_zone_selected(self, zone: int) -> None:
        main_window_zones.on_zone_selected(self, zone)

    def _on_markers_visible(self, visible: bool) -> None:
        main_window_zones.on_markers_visible(self, visible)

    # -- gating calculation ------------------------------------------------------------

    def show_gating_inputs(self) -> None:
        """Show the panel for the inputs of the gating calculation."""
        main_window_gating.open_gating_inputs(self)

    def calculate_gating(self) -> bool:
        """Calculate the gating system with the inputs of the panel, in the background."""
        return main_window_gating.calculate(self)

    def export_gating_page_dialog(self) -> bool:
        """Ask for an HTML or PDF file and write the shown gating calculation to it."""
        return main_window_gating_page.export_gating_page_dialog(self)

    def export_gating_page(self, output: Path) -> bool:
        """Write the shown gating calculation to ``output``, as HTML or PDF."""
        return main_window_gating_page.export_gating_page(self, output)

    def export_parts_page_dialog(self) -> bool:
        """Ask for an HTML or PDF file and write the risers and the gating parts to it."""
        return main_window_parts_page.export_parts_page_dialog(self)

    def export_parts_page(self, output: Path) -> bool:
        """Write the page of the risers and the gating parts to ``output`` in the background."""
        return main_window_parts_page.export_parts_page(self, output)

    def _update_gating(self) -> None:
        main_window_gating.update_gating(self)
        main_window_risers.update_risers(self)  # the panel depends on the same state
        main_window_gating_parts.update_gating_parts(self)  # and this one
        main_window_chills.update_chills(self)

    def _place_ingates(self, on: bool) -> None:
        main_window_gating.place_ingates(self, on)

    def _on_ingate_placed(self, number: int, point_m: object) -> None:
        main_window_gating.on_ingate_placed(self, number, point_m)

    def _on_gating_inputs_toggled(self, shown: bool) -> None:
        if shown:
            main_window_gating.open_gating_inputs(self)

    def _on_gating_result_toggled(self, shown: bool) -> None:
        if shown:
            main_window_gating.show_gating_result(self)

    def _stop_placing_without_panel(self) -> None:
        main_window_gating.stop_placing_without_panel(self)
        main_window_risers.stop_placing_without_panel(self)
        main_window_gating_parts.stop_placing_without_panel(self)
        main_window_chills.stop_placing_without_panel(self)

    def _on_placing_changed(self, _active: bool) -> None:
        main_window_gating.on_placing_changed(self)

    # -- background jobs ---------------------------------------------------------------

    def _start_job(
        self,
        kind: str,
        job: Job | ProgressJob,
        *,
        on_success: Callable[[object], None],
        on_failure: Callable[[BaseException], None],
        first_stage: str | None = None,
    ) -> bool:
        """Run ``job`` in the background thread; return ``False`` when a job already runs."""
        return main_window_jobs.start_job(
            self,
            kind,
            job,
            on_success=on_success,
            on_failure=on_failure,
            first_stage=first_stage,
        )

    def cancel_job(self) -> bool:
        """Cancel the running job; ``False`` when it is too late or it cannot be canceled."""
        return main_window_jobs.cancel_job(self)

    def _job_is_current(self) -> bool:
        """Whether a signal of the job worker should still be handled."""
        return main_window_jobs.job_is_current(self)

    def _on_job_stage(self, stage: str) -> None:
        main_window_jobs.on_job_stage(self, stage)

    def _on_elapsed_tick(self) -> None:
        """Show the job's message with its new elapsed time (the timer of _start_job)."""
        main_window_jobs.on_elapsed_tick(self)

    def _drop_elapsed_time(self) -> None:
        """Show the job's message without its elapsed time: the job's result has arrived."""
        main_window_jobs.drop_elapsed_time(self)

    def _on_job_progress(self, done: int, total: int) -> None:
        """Show ``done`` of ``total`` in the progress bar; ignore a report that is no fraction."""
        main_window_jobs.on_job_progress(self, done, total)

    def _update_progress_bar_texts(self) -> None:
        """Give the progress bar the running job's message as tool tip and description."""
        main_window_jobs.update_progress_bar_texts(self)

    def _show_busy_progress(self) -> None:
        """Turn the progress bar back into a busy indicator (no fraction)."""
        main_window_jobs.show_busy_progress(self)

    def _on_job_succeeded(self, result: object) -> None:
        main_window_jobs.on_job_succeeded(self, result)

    def _on_job_failed(self, error: BaseException) -> None:
        main_window_jobs.on_job_failed(self, error)

    def _on_job_canceled(self) -> None:
        main_window_jobs.on_job_canceled(self)

    def _after_job_handler(self) -> None:
        main_window_jobs.after_job_handler(self)

    def _on_worker_finished(self) -> None:
        main_window_jobs.on_worker_finished(self)

    def _finish_job(self) -> None:
        """Enable the actions again and emit :attr:`job_finished`; the job's thread ended."""
        main_window_jobs.finish_job(self)

    def _alert_if_inactive(self) -> None:
        """Flash the taskbar entry when a job ended while the window is not active."""
        main_window_jobs.alert_if_inactive(self)

    # -- analysis results --------------------------------------------------------------

    def _on_analysis_succeeded(self, result: object) -> None:
        main_window_analysis.on_analysis_succeeded(self, result)

    def show_stored_analysis(self, index: int) -> bool:
        """Show the stored analysis ``index`` of the open project, read from its results file.

        Nothing is recomputed: the numbers come from the stored entry and the field from
        ``mrfoundry.workflow.load_distance_field``. Returns ``False`` (after a dialog) when
        the entry has no readable distance field, and while a background job is running.
        """
        return main_window_analysis.show_stored_analysis(self, index)

    def _show_analysis(self, shown: ShownAnalysis, *, stored: bool) -> None:
        main_window_analysis.show_analysis(self, shown, stored=stored)

    def _fit_field_panel_height(self) -> None:
        main_window_analysis.fit_field_panel_height(self)

    def _on_analysis_failed(self, error: BaseException, *, automatic_spacing: bool) -> None:
        main_window_analysis.on_analysis_failed(self, error, automatic_spacing=automatic_spacing)

    def _update_actions(self) -> None:
        """Enable the actions that fit the state: nothing that changes it while a job runs."""
        idle = not self.is_busy
        self.analyze_action.setEnabled(idle and self._surface_mesh is not None)
        self._update_hot_spot_action()
        # A running analysis, convergence check or solidification simulation keeps the threads it
        # started with: with the entry disabled, a new choice cannot look as if it changed that job.
        self.compute_settings_action.setEnabled(idle)
        for action in (
            self.new_project_action,
            self.open_project_action,
            self.open_model_action,
            self.quit_action,
        ):
            action.setEnabled(idle)
        self.save_project_action.setEnabled(idle and self._loaded_project is not None)
        self.save_project_as_action.setEnabled(idle and main_window_save_as.can_save_as(self))
        self.export_report_action.setEnabled(idle and self._loaded_project is not None)
        self.choose_alloy_action.setEnabled(idle and self._loaded_project is not None)
        self._update_step_action()
        main_window_parts_page.update_export_action(self)
        self.recent_menu.menuAction().setEnabled(idle and bool(self.recent_project_actions))
        self.profile_menu.menuAction().setEnabled(idle)
        # Only the camera moves, so these actions stay available while a job runs.
        for action in (self.reset_view_action, *self.camera_actions.values()):
            action.setEnabled(self.has_shown_model)
        main_window_display.update_display_actions(self)
        self.project_panel.analyses_list.setEnabled(idle)
        has_model = self._has_project_model()
        orientation = self.mold_orientation
        current = orientation.axis if orientation is not None else None
        for axis, action in self.mold_top_actions.items():
            action.setEnabled(idle and has_model)
            action.setChecked(axis == current)
        self._set_mold_top_tool_tips()
        self._update_view_actions()
        self._update_parting_plane_panel()
        self._update_gating()
        main_window_solidification.update_state(self)

    def _has_project_model(self) -> bool:
        """Return whether a project with a casting model is open."""
        loaded = self._loaded_project
        return loaded is not None and loaded.project.casting_model is not None

    def _set_mold_top_tool_tips(self) -> None:
        """Set the tool tips of the mold-top actions in the current language."""
        has_model = self._has_project_model()
        for axis, action in self.mold_top_actions.items():
            # the menu text without its number mnemonic: a tool tip shows "&" as it is
            action.setToolTip(
                self.tr("Mold top: {direction}").format(direction=MOLD_TOP_LABELS[axis])
                if has_model
                else self.tr("Open a project to choose the mold top.")
            )

    def _update_parting_plane_panel(self) -> None:
        plane = self.parting_plane
        self.parting_plane_panel.set_state(
            self.parting_plane_range_m(),
            plane.offset_m if plane is not None else None,
            has_orientation=self.mold_orientation is not None,
            editable=not self.is_busy,
        )

    def _panel_has_content(self, panel: QDockWidget) -> bool:
        """Return whether ``panel`` has something to show (see :meth:`_update_view_actions`)."""
        if panel is self.model_panel:
            return self._import_result is not None
        if panel is self.field_panel:
            return self._shown is not None
        if panel in (self.feeding_zone_panel, self.riser_proposal_panel):
            return self.feeding_zone_panel.analysis is not None
        if panel in (
            self.gating_input_panel,
            self.riser_panel,
            self.gating_parts_panel,
            self.chill_panel,
        ):
            return self._import_result is not None
        if panel is self.gating_result_panel:
            return self.gating_result_panel.result is not None
        # The project, parting plane and workflow steps panels.
        return self._loaded_project is not None

    def _update_view_actions(self) -> None:
        """Enable a View menu entry only while its panel has something to show.

        The panels hide themselves while they are empty; the menu would otherwise show an
        empty panel. A shown panel can always be closed from the menu.
        """
        for panel, action in self.panel_view_actions.items():
            action.setEnabled(not panel.isHidden() or self._panel_has_content(panel))

    def _on_panel_visibility_changed(self, _visible: bool) -> None:
        self._update_view_actions()
        QTimer.singleShot(0, self, self._stop_placing_without_panel)

    def createPopupMenu(self) -> QMenu | None:
        """Return the right-click menu of the panels and the tool bar.

        It holds the same panel entries as the View menu, so they are updated first.
        """
        self._update_view_actions()
        return super().createPopupMenu()

    def _on_slice_changed(self, _axis: int, _index: int) -> None:
        main_window_analysis.on_slice_changed(self, _axis, _index)

    def _clear_field(self) -> None:
        main_window_analysis.clear_field(self)

    def _remove_slice(self) -> None:
        main_window_analysis.remove_slice(self)

    def _show_slice(self) -> None:
        """Draw the slice chosen in the field panel, with a color legend in millimeters."""
        main_window_analysis.show_slice(self)

    def _add_legend_labels(self) -> None:
        main_window_analysis.add_legend_labels(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Refit the legend labels once the 3D view has been resized."""
        main_window_analysis.schedule_legend_refit(self, watched, event)
        return super().eventFilter(watched, event)

    def _refit_legend_labels(self) -> None:
        main_window_analysis.refit_legend_labels(self)

    def shown_legend_labels(self) -> list[str]:
        """Return the tick labels drawn on the color legend (empty without a legend)."""
        return main_window_analysis.shown_legend_labels(self)

    def shown_legend_title(self) -> str | None:
        """Return the title drawn on the color legend, or ``None`` without a legend."""
        return main_window_analysis.shown_legend_title(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept a drag of one project or casting model file while no job runs."""
        main_window_drop.drag_enter(self, event)

    def dropEvent(self, event: QDropEvent) -> None:
        """Open a dropped project, or start a new project from a dropped casting model."""
        main_window_drop.drop(self, event)

    def close_refused_text(self) -> str:
        """Return the status bar message when the window cannot close while a job runs."""
        return self.tr("Please wait until the current operation has finished, then close.")

    def closeEvent(self, event: QCloseEvent) -> None:
        """Close the window, but not while any job runs (Save included).

        Closing cancels no job, also not one that can be canceled (:meth:`cancel_job`). Quit
        is disabled while one runs; closing the window otherwise (its close button) is
        refused with a message in the status bar, so the window does not freeze until the
        job ends. A running save is not waited for either: it may still fail, and the window
        must stay open then so the unsaved changes are not lost.

        Without a job, unsaved changes of the project (or earlier analyses that its file may lack)
        are offered for saving first. When the user saves, the window closes once the save has
        succeeded; when it fails, the window stays open. Unsaved gating inputs, risers, parts of
        the gating system and chills, the sheet of a solidification simulation whose results file
        was not written, or was changed, moved or deleted since, and unsaved inputs of the
        simulation are asked about last, so that closing again after the save does not ask twice.

        The windows of the solidification simulation are children of this one. Qt does not ask
        them when their parent closes, so a job of theirs is asked about here.
        """
        if self._worker is not None:
            event.ignore()
            self.statusBar().showMessage(self.close_refused_text())
            return
        refused = main_window_solidification.close_refused_text(self)
        if refused:
            event.ignore()
            self.statusBar().showMessage(refused)
            return
        self.parting_plane_panel.commit_pending_input()
        if self._could_lose_changes and self._project_path is not None:
            answer = self._ask_save_changes(self._project_path)
            if answer == QMessageBox.StandardButton.Save:
                event.ignore()
                self._save_to_go_on(self.close)
                return
            if answer != QMessageBox.StandardButton.Discard:
                event.ignore()
                return
        if not self.gating_input_panel.maybe_save_changes():
            event.ignore()
            return
        if not self.riser_panel.maybe_save_changes():
            event.ignore()
            return
        if not self.gating_parts_panel.maybe_save_changes():
            event.ignore()
            return
        if not self.chill_panel.maybe_save_changes():
            event.ignore()
            return
        if not main_window_solidification.close_input_form(self):
            event.ignore()
            return
        main_window_gating.close_gating(self)
        main_window_risers.close_risers(self)
        main_window_gating_parts.close_gating_parts(self)
        main_window_chills.close_chills(self)
        main_window_solidification.close_windows(self)
        save_window_layout(self._settings, self)
        self._closed = True
        self._job_success_handler = None
        self._job_failure_handler = None
        self._after_save = None
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
