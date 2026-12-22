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
background thread (:mod:`mrfoundry.app.analysis_worker`): with a project open the function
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

Material > Alloy sets the alloy of the project (workflow step 4) from the alloys of the
foundry profile (:mod:`mrfoundry.app.alloy_dialog`). Like the mold top it is kept in the open
project until File > Save.

The analysis, the model import, opening, creating and saving a project, and the report
export run as background jobs (:mod:`mrfoundry.app.background_jobs`), one at a time, so
the window stays responsive; the actions that would conflict are disabled meanwhile.
"""

import logging
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final

import pyvista as pv
from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDesktopServices,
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
    QWidget,
)
from pyvistaqt import QtInteractor
from vtkmodules.vtkRenderingCore import vtkTextActor

from mrfoundry.app import (
    alloy_dialog,
    background_jobs,
    main_window_analysis,
    main_window_drop,
    main_window_mold,
    main_window_profile,
    main_window_report,
    main_window_save_as,
    main_window_step,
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
    is_progress_fraction,
)
from mrfoundry.app.demo_model import DEMO_COLOR
from mrfoundry.app.demo_model import demo_solid as demo_solid
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_FEEDING_ROUTES,
    STAGE_HOT_SPOT_CONVERGENCE,
)
from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
from mrfoundry.app.feeding_zone_view import ZoneMarkerView
from mrfoundry.app.field_analysis import (
    ShownAnalysis,
    polydata_from_surface_mesh,
    surface_mesh_from_polydata,
)
from mrfoundry.app.field_panel import FieldPanel, format_spacing_mm
from mrfoundry.app.help_viewer import USER_GUIDE_INDEX_NAME, HelpViewer, user_guide_dir
from mrfoundry.app.languages import (
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    LanguageSwitcher,
    language_decimal_point,
    save_language,
)
from mrfoundry.app.logging_setup import current_log_file
from mrfoundry.app.main_window_analysis import JOB_ANALYSIS as JOB_ANALYSIS
from mrfoundry.app.main_window_mold import oblique_view_vector as oblique_view_vector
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
from mrfoundry.app.notices import notices_file
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION
from mrfoundry.app.parting_plane_panel import PartingPlanePanel
from mrfoundry.app.profile_setting import ProfileSettingCheck
from mrfoundry.app.project_file_name import PROJECT_SUFFIX as PROJECT_SUFFIX
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.project_panel import (
    DATE_TIME_FORMAT,
    MOLD_TOP_LABELS,
    ProjectPanel,
    format_analysis_time,
)
from mrfoundry.app.recent_projects import (
    add_recent_project,
    clear_recent_projects,
    load_recent_projects,
    remove_recent_project,
)
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, key_sequences
from mrfoundry.app.shortcuts_dialog import ShortcutsDialog
from mrfoundry.app.version import app_version as app_version
from mrfoundry.app.window_geometry import restore_window_layout, save_window_layout
from mrfoundry.app.workflow_steps_panel import WorkflowStepsPanel
from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import (
    LoadedProject,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
)
from mrfoundry.workflow import (
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    STAGE_HOT_SPOTS,
    STAGE_MODEL_IMPORT,
    STAGE_MODULUS,
    STAGE_RESULTS_FILE,
    STAGE_ZONE_MODULI,
    ImportResult,
)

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

"""Analysis > Analyze: the distance-field analysis."""
JOB_IMPORT: Final = "import"
"""File > Open model: import a casting model without a project."""
JOB_CREATE_PROJECT: Final = "create_project"
"""File > New project from model: import a casting model and create a project."""
JOB_OPEN_PROJECT: Final = "open_project"
"""File > Open project."""
JOB_SAVE_PROJECT: Final = "save_project"
"""File > Save."""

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
    own shortcuts (:mod:`mrfoundry.app.shortcuts`) are the only keys; pyvista's key table is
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

    Emitted after the window has shown the result or the error and enabled its actions."""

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
        # Built by the first job that reads a model, in its thread (it loads OCP).
        self._reader_registry = ReaderRegistryProvider()
        self._model_actor: pv.Actor | None = None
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
        self._analysis_failed = False
        self._project_path: Path | None = None
        self._loaded_project: LoadedProject | None = None
        self._modified = False
        # Called after the running save job has succeeded (see save_current_project).
        self._after_save: Callable[[], object] | None = None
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
        # The foundry profile in use (File > Foundry profile): a permanent label, so the
        # messages of the status bar do not hide it.
        self._profile_check: ProfileSettingCheck | None = None
        self.profile_label = QLabel(self)
        self.profile_label.setObjectName(main_window_profile.PROFILE_LABEL_OBJECT_NAME)
        # A profile name, path or error may contain "<": never read it as rich text.
        self.profile_label.setTextFormat(Qt.TextFormat.PlainText)
        self.statusBar().addPermanentWidget(self.profile_label)

        self.plotter: QtInteractor | None = None
        self.view_unavailable_label: QLabel | None = None
        if view_3d:
            self.plotter = View3D(self)
            self.plotter.installEventFilter(self)
            # pyvistaqt's own drop handler would add any dropped mesh file to the scene;
            # drops go to the window instead (see dropEvent).
            self.plotter.setAcceptDrops(False)
            self.setCentralWidget(self.plotter)
            self.plotter.renderer.add_axes()
        else:
            self.view_unavailable_label = QLabel(self)
            self.view_unavailable_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.view_unavailable_label.setWordWrap(True)
            self.setCentralWidget(self.view_unavailable_label)
            # Without a 3D view there is no slice to choose: the panel shows numbers only.
            self.field_panel.set_slice_controls_visible(False)
        self.show_surface(surface_mesh_from_polydata(demo_solid()))

        menu_bar = self.menuBar()
        self.file_menu = menu_bar.addMenu("")
        self.new_project_action = QAction(self)
        self.new_project_action.triggered.connect(self.new_project_dialog)
        self.file_menu.addAction(self.new_project_action)
        self.open_project_action = QAction(self)
        self.open_project_action.triggered.connect(self.open_project_dialog)
        self.file_menu.addAction(self.open_project_action)
        self.recent_menu = QMenu(self)
        self.file_menu.addMenu(self.recent_menu)
        self.recent_project_actions: list[QAction] = []
        self.clear_recent_action = QAction(self)
        self.clear_recent_action.triggered.connect(self.clear_recent_projects)
        self.save_project_action = QAction(self)
        self.save_project_action.triggered.connect(
            lambda _checked=False: self.save_current_project()
        )
        self.file_menu.addAction(self.save_project_action)
        self.save_project_as_action = QAction(self)
        self.save_project_as_action.triggered.connect(self.save_as_dialog)
        self.file_menu.addAction(self.save_project_as_action)
        self.export_report_action = QAction(self)
        self.export_report_action.triggered.connect(self.export_report_dialog)
        self.file_menu.addAction(self.export_report_action)
        self.export_step_action = QAction(self)
        self.export_step_action.triggered.connect(self.export_step_dialog)
        self.file_menu.addAction(self.export_step_action)
        self.file_menu.addSeparator()
        self.open_model_action = QAction(self)
        self.open_model_action.triggered.connect(self.open_model_dialog)
        self.file_menu.addAction(self.open_model_action)
        self.file_menu.addSeparator()
        # The foundry profile is a data source opened from a directory, like a project or a
        # model, and is kept for the next start like Open recent; the app has no settings menu.
        self.profile_menu = QMenu(self)
        self.choose_profile_action = QAction(self)
        self.choose_profile_action.triggered.connect(self.choose_profile_dialog)
        self.profile_menu.addAction(self.choose_profile_action)
        self.forget_profile_action = QAction(self)
        self.forget_profile_action.triggered.connect(self.forget_profile_dir)
        self.profile_menu.addAction(self.forget_profile_action)
        self.file_menu.addMenu(self.profile_menu)
        self.file_menu.addSeparator()
        self.quit_action = QAction(self)
        self.quit_action.triggered.connect(self.close)
        self.file_menu.addAction(self.quit_action)

        self.analysis_menu = menu_bar.addMenu("")
        self.analyze_action = QAction(self)
        self.analyze_action.triggered.connect(self._analyze_with_chosen_resolution)
        self.analysis_menu.addAction(self.analyze_action)
        self.find_hot_spots_action.triggered.connect(self.find_hot_spots)
        self.analysis_menu.addAction(self.find_hot_spots_action)
        self.tool_bar = QToolBar(self)
        self.tool_bar.setObjectName("mainToolBar")
        self.tool_bar.setMovable(False)
        self.tool_bar.addAction(self.analyze_action)
        self.addToolBar(self.tool_bar)

        # TODO(orientation-proposal): workflow step 2 also has the program propose 2-3
        # orientations. That analysis belongs to mrfoundry.analysis (partner A); when it
        # exists, list its proposals in this menu above the axis choices.
        self.orientation_menu = menu_bar.addMenu("")
        self.orientation_menu.setToolTipsVisible(True)
        self._mold_top_group = QActionGroup(self)
        self._mold_top_group.setExclusive(True)
        self.mold_top_actions: dict[MoldUpAxis, QAction] = {}
        for axis in MOLD_TOP_LABELS:
            action = QAction(self)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, up=axis: self.set_mold_top(up))
            self._mold_top_group.addAction(action)
            self.orientation_menu.addAction(action)
            self.mold_top_actions[axis] = action
        self.orientation_menu.addSeparator()
        self.reset_view_action = QAction(self)
        self.reset_view_action.triggered.connect(self.reset_view)
        self.orientation_menu.addAction(self.reset_view_action)

        # Workflow step 4 (alloy and mold) gets a menu of its own, right after the menu of
        # steps 2 and 3: the alloy is a property of the project, not of the profile it comes
        # from (File > Foundry profile), and the mold material of the same step belongs here
        # too once the project stores it.
        self.material_menu = menu_bar.addMenu("")
        self.choose_alloy_action = QAction(self)
        self.choose_alloy_action.triggered.connect(self.choose_alloy_dialog)
        self.material_menu.addAction(self.choose_alloy_action)

        # A panel closed with its title-bar button comes back through this menu. Each entry is
        # the panel's own toggle action: its text is the panel title and its check mark follows
        # whether the panel is shown. The panels still appear and hide by themselves as before.
        self.view_menu = menu_bar.addMenu("")
        self.panel_view_actions: dict[QDockWidget, QAction] = {}
        dock: QDockWidget
        for dock in (
            self.project_panel,
            self.parting_plane_panel,
            self.workflow_steps_panel,
            self.model_panel,
            self.field_panel,
            self.feeding_zone_panel,
        ):
            action = dock.toggleViewAction()
            self.view_menu.addAction(action)
            self.panel_view_actions[dock] = action
            # A panel is emptied just before it hides itself, by code that does not always
            # call _update_actions: its entry is updated when its visibility changes.
            dock.visibilityChanged.connect(self._on_panel_visibility_changed)
        # The camera command is also where users look for it: the same action as in the
        # Orientation menu, so it keeps one key, one enabled state and one text.
        self.view_menu.addSeparator()
        self.view_menu.addAction(self.reset_view_action)
        self.view_menu.aboutToShow.connect(self._update_view_actions)

        self.language_menu = menu_bar.addMenu("")
        self._language_group = QActionGroup(self)
        self._language_group.setExclusive(True)
        self.language_actions: dict[str, QAction] = {}
        for language in SUPPORTED_LANGUAGES:
            # &English and &Polski: their letters are unique in this menu in both languages.
            action = QAction(language_menu_text(LANGUAGE_NAMES[language]), self)
            action.setCheckable(True)
            action.setData(language)
            action.triggered.connect(lambda _checked=False, lang=language: self.set_language(lang))
            self._language_group.addAction(action)
            self.language_menu.addAction(action)
            self.language_actions[language] = action
        self.language_actions[switcher.language].setChecked(True)

        self.help_menu = menu_bar.addMenu("")
        # Never disabled by _update_actions: the guide can be read while a job runs.
        self.user_guide_action = QAction(self)
        self.user_guide_action.triggered.connect(self.show_user_guide)
        self.help_menu.addAction(self.user_guide_action)
        self.help_viewer: HelpViewer | None = None
        # Never disabled either: its key (WINDOW_SHORTCUTS) works while a job runs.
        self.keyboard_shortcuts_action = QAction(self)
        self.keyboard_shortcuts_action.triggered.connect(self.show_keyboard_shortcuts)
        self.help_menu.addAction(self.keyboard_shortcuts_action)
        self.shortcuts_dialog: ShortcutsDialog | None = None
        self.about_action = QAction(self)
        self.about_action.triggered.connect(self.show_about)
        self.help_menu.addAction(self.about_action)
        self.licenses_action = QAction(self)
        self.licenses_action.triggered.connect(self.show_third_party_notices)
        self.help_menu.addAction(self.licenses_action)
        self.about_qt_action = QAction(self)
        self.about_qt_action.triggered.connect(self.show_about_qt)
        self.help_menu.addAction(self.about_qt_action)
        self._set_shortcuts()

        self.setAcceptDrops(True)
        main_window_drop.forward_floating_dock_drops(self)
        self.resize(*_DEFAULT_WINDOW_SIZE_PX)
        restore_window_layout(settings, self)  # after the default size and all docks
        self._update_recent_menu()
        self._update_actions()
        self.check_profile()
        self.retranslate_ui()

    # -- language ----------------------------------------------------------------------

    def set_language(self, language: str) -> None:
        """Switch the UI language at runtime and remember the choice."""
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
                self.tr("The language {language} could not be loaded: {error}").format(
                    language=LANGUAGE_NAMES.get(language, language), error=error
                ),
            )
            return
        save_language(self._settings, language)
        self.language_actions[language].setChecked(True)
        # Qt also posts a LanguageChange event; retranslate now so the switch is immediate.
        self.retranslate_ui()
        self.model_panel.retranslate_ui()
        self.field_panel.retranslate_ui()
        self.feeding_zone_panel.retranslate_ui()
        self.project_panel.retranslate_ui()
        self.workflow_steps_panel.retranslate_ui()
        self.parting_plane_panel.set_ui_language(language)

    def decimal_point(self) -> str:
        """Return the decimal separator of the current UI language (``","`` for Polish)."""
        return language_decimal_point(self._switcher.language)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _set_shortcuts(self) -> None:
        """Give the actions of :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS` their keys."""
        for name, shortcut in WINDOW_SHORTCUTS.items():
            action: QAction = getattr(self, name)
            action.setShortcuts(key_sequences(shortcut))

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
        self.export_step_action.setText(self.tr("Export S&TEP..."))
        self.export_step_action.setStatusTip(
            self.tr(
                "Write the solid stored in the open project to a STEP file "
                "(available when the project holds a solid)"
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
        self.tool_bar.setWindowTitle(self.tr("Tool bar"))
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
        self._update_actions()  # the tool tips of the mold-top actions
        if self.view_unavailable_label is not None:
            self.view_unavailable_label.setText(self.view_unavailable_text())
        self.statusBar().showMessage(self.status_text())
        if self.shortcuts_dialog is not None:  # it shows the menu texts set above
            self.shortcuts_dialog.retranslate_ui()
        if self._shown is not None:
            # The legend title is drawn in the 3D scene; redraw it in the new language.
            self._show_slice()

    def window_title(self) -> str:
        """Return the window title: the project file name and the product name.

        The file name starts with ``*`` while the project has unsaved changes.
        """
        if self._project_path is None:
            return APP_NAME
        marker = "*" if self._modified else ""
        return f"{marker}{self._project_path.name} - {APP_NAME}"

    def stage_text(self, stage: str) -> str:
        """Return the status bar message of an analysis stage (a workflow ``STAGE_*`` key)."""
        texts = {
            STAGE_MODEL_IMPORT: self.tr("Analyzing: reading the casting model of the project..."),
            STAGE_GRID_GENERATION: self.tr("Analyzing: generating the voxel grid..."),
            STAGE_DISTANCE_FIELD: self.tr("Analyzing: computing the distance field..."),
            STAGE_MODULUS: self.tr("Analyzing: computing the solidification modulus..."),
            STAGE_RESULTS_FILE: self.tr("Analyzing: saving the results in the project..."),
            STAGE_HOT_SPOTS: self.tr("Finding hot spots..."),
            STAGE_ZONE_MODULI: self.tr("Computing the moduli of the feeding zones..."),
            STAGE_HOT_SPOT_CONVERGENCE: self.tr(
                "Checking convergence: finding the hot spots at h and h/2..."
            ),
            STAGE_FEEDING_ROUTES: self.tr("Finding the feeding routes..."),
        }
        return texts.get(stage, self.tr("Analyzing..."))

    def job_text(self, kind: str) -> str:
        """Return the status bar message while a background job of ``kind`` runs."""
        texts = {
            JOB_IMPORT: self.tr("Opening the casting model..."),
            JOB_CREATE_PROJECT: self.tr("Creating the project..."),
            JOB_OPEN_PROJECT: self.tr("Opening the project..."),
            JOB_SAVE_PROJECT: self.tr("Saving the project..."),
            JOB_SAVE_PROJECT_AS: self.tr("Saving the project..."),
            JOB_EXPORT_REPORT: self.tr("Exporting the report..."),
            JOB_EXPORT_STEP: self.tr("Exporting the STEP file..."),
        }
        return texts.get(kind, self.tr("Working..."))

    def _job_message(self) -> str | None:
        """Return the message of the running job without its elapsed time, if a job runs."""
        if self._job_status_kind in (
            JOB_ANALYSIS,
            JOB_HOT_SPOTS,
            JOB_HOT_SPOT_CONVERGENCE,
            JOB_FEEDING_ROUTES,
        ):
            return self.stage_text(self._job_stage or "")
        if self._job_status_kind is not None:
            return self.job_text(self._job_status_kind)
        return None

    def status_text(self) -> str:
        """Return the status bar message for the current state."""
        job_message = self._job_message()
        if job_message is not None:
            return self._with_elapsed_time(job_message)
        parts: list[str] = []
        shown = self._shown
        result = self._import_result
        if self._analysis_failed:
            parts.append(self.tr("The analysis failed."))
        if shown is not None:
            spacing = format_spacing_mm(shown.spacing_m, decimal_point=self.decimal_point())
            count = len(shown.warnings)
            created_at = shown.created_at
            if self._shown_is_stored and created_at is not None:
                parts.append(
                    self.tr(
                        "Stored analysis of {date}. Voxel spacing {spacing} mm, warnings: {count}."
                    ).format(
                        date=format_analysis_time(created_at, DATE_TIME_FORMAT),
                        spacing=spacing,
                        count=count,
                    )
                )
            else:
                parts.append(
                    self.tr(
                        "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
                    ).format(spacing=spacing, count=count)
                )
            if self.plotter is None:
                parts.append(self.tr("The 3D view is not available, so no slice is shown."))
        elif self._loaded_project is not None:
            parts.append(self.tr("Project: {name}.").format(name=self._loaded_project.project.name))
        elif result is not None:
            parts.append(self.tr("Casting model: {name}.").format(name=result.source_path.name))
        else:
            parts.append(self.tr("Ready. Showing a demo solid."))
            return " ".join(parts)
        if shown is None and result is not None and result.warnings:
            parts.append(
                self.tr("Import warnings: {count}, see the Casting model panel.").format(
                    count=len(result.warnings)
                )
            )
        if self._loaded_project is None:
            parts.append(self.tr("Without a project, analysis results are not saved."))
        return " ".join(parts)

    def _with_elapsed_time(self, message: str) -> str:
        """Return ``message`` of the running job followed by its elapsed time."""
        if self._job_started_s is None:
            return message
        elapsed = format_elapsed(self._clock() - self._job_started_s)
        return self.tr("{message} Elapsed time: {elapsed}").format(message=message, elapsed=elapsed)

    def legend_title(self) -> str:
        """Return the title of the color legend; its unit is millimeters."""
        return self.tr("Distance to the surface [mm]")

    def view_unavailable_text(self) -> str:
        """Return the message shown in place of the 3D view when OpenGL is not usable."""
        return self.tr(
            "The 3D view is not available: this computer does not support OpenGL {version}. "
            "Install or update the graphics card driver."
        ).format(version=REQUIRED_OPENGL_VERSION)

    # -- dialogs -----------------------------------------------------------------------

    def about_title(self) -> str:
        """Return the title of the About dialog."""
        return self.tr("About {app}").format(app=APP_NAME)

    def about_text(self) -> str:
        """Return the text of the About dialog."""
        text = self.tr(
            "{app}, version {version}.\n\n"
            "Design of risers and gating systems for castings, "
            "with a source for every number."
        ).format(app=APP_NAME, version=app_version())
        text += "\n\n" + self.tr(
            "Source-available under the {license}. "
            "Commercial use needs a separate license: {contact}"
        ).format(license=LICENSE_NAME, contact=LICENSE_CONTACT)
        log_file = current_log_file()
        if log_file is not None:
            text += "\n\n" + self.tr("Log file: {path}").format(path=log_file)
        else:
            # Imported here: mrfoundry.app.main imports this module.
            from mrfoundry.app.main import file_logging_off

            failure = file_logging_off()
            if failure is None:
                return text
            folder, error = failure
            text += "\n\n" + self.tr(
                "No log file is written: cannot write to {folder}: {error}"
            ).format(folder=folder, error=error)
        return text

    def show_about(self) -> None:
        """Show the About dialog."""
        QMessageBox.about(self, self.about_title(), self.about_text())

    def show_user_guide(self) -> None:
        """Open the offline user guide at its first page, or say that it is missing."""
        guide_dir = user_guide_dir()
        if self.help_viewer is None or self.help_viewer.guide_dir != guide_dir:
            if not (guide_dir / USER_GUIDE_INDEX_NAME).is_file():
                QMessageBox.warning(
                    self,
                    self.tr("User guide"),
                    self.tr("The user guide is missing: {path}").format(path=guide_dir),
                )
                return
            if self.help_viewer is not None:  # the guide moved: drop the old window
                self.help_viewer.close()
                self.help_viewer.deleteLater()
            self.help_viewer = HelpViewer(guide_dir, self)
            self.help_viewer.show_index()
        bring_to_front(self.help_viewer)

    def show_keyboard_shortcuts(self) -> None:
        """Show the list of the window's keyboard shortcuts (Help > Keyboard shortcuts)."""
        if self.shortcuts_dialog is None:
            actions = {name: getattr(self, name) for name in WINDOW_SHORTCUTS}
            self.shortcuts_dialog = ShortcutsDialog(actions, self)
        bring_to_front(self.shortcuts_dialog)

    def show_third_party_notices(self) -> None:
        """Open the installed third-party notices file, or say that this run has none."""
        path = notices_file()
        if path is None:
            QMessageBox.information(
                self,
                self.tr("Third-party licenses"),
                self.tr(
                    "The third-party license notices are installed with the {app} setup "
                    "(the licenses folder next to the program). They are not available "
                    "in this run."
                ).format(app=APP_NAME),
            )
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(
                self,
                self.tr("Third-party licenses"),
                self.tr("The file could not be opened: {path}").format(path=path),
            )

    def show_about_qt(self) -> None:
        """Show the standard "About Qt" dialog."""
        QMessageBox.aboutQt(self)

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
        is asked before an existing file is replaced.
        """
        return self._ask_save_path(
            self.tr("Save the new project"),
            model.with_suffix(PROJECT_SUFFIX),
            self.project_file_filters(),
            lambda chosen, _selected_filter: self.project_output_path(chosen),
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
        return load_recent_projects(self._settings)

    def open_recent_project(self, path: Path) -> bool:
        """Open the recent project ``path`` as File > Open project opens a chosen file.

        Unsaved changes of the open project are offered for saving first. When ``path`` no
        longer exists, a message says so and it is removed from the list instead. When the
        check itself fails (for example permission denied on a parent folder, a name that is
        too long, or a network share that cannot be reached), a message names the path and
        the reason, and the entry stays in the list: the folder may be reachable again
        later. Returns whether the opening goes on (as :meth:`maybe_save_changes`); ``False``
        also while another job runs.
        """
        if self.is_busy:
            return False
        try:
            exists = path.exists()
        except OSError as error:
            log_error(_log, f"checking recent project {path}", error)
            show_error_dialog(
                self,
                self.tr("Cannot open project"),
                self.tr(
                    "The project {name} at {path} cannot be reached:\n{reason}\nIt stays in "
                    "the list of recent projects."
                ).format(name=path.name, path=path, reason=describe_error(error)),
                error,
            )
            return False
        if not exists:
            remove_recent_project(self._settings, path)
            self._update_recent_menu()
            QMessageBox.warning(
                self,
                self.tr("Project not found"),
                self.tr(
                    "The project {name} no longer exists at {path}. It was removed from the "
                    "list of recent projects."
                ).format(name=path.name, path=path),
            )
            return False
        return self.maybe_save_changes(partial(self.open_project, path))

    def clear_recent_projects(self) -> None:
        """Empty the list of File > Open recent."""
        clear_recent_projects(self._settings)
        self._update_recent_menu()

    def _remember_project(self, path: Path) -> None:
        """Put ``path`` at the top of File > Open recent (it was opened or saved)."""
        add_recent_project(self._settings, path)
        self._update_recent_menu()

    def _update_recent_menu(self) -> None:
        """Fill File > Open recent from the stored list and enable it when it fits."""
        self.recent_menu.clear()  # the entry actions are owned by the window: delete them
        for action in self.recent_project_actions:
            action.deleteLater()
        self.recent_project_actions = []
        paths = self.recent_projects
        for number, path in enumerate(paths, start=1):
            # The number is the keyboard mnemonic; a "&" in the name is shown as it is.
            label = path.name.replace("&", "&&")
            action = QAction(f"&{number} {label}" if number < 10 else label, self)
            action.setStatusTip(str(path))
            action.setToolTip(str(path))
            action.triggered.connect(partial(self._open_recent_entry, path))
            self.recent_menu.addAction(action)
            self.recent_project_actions.append(action)
        self.recent_menu.addSeparator()
        self.recent_menu.addAction(self.clear_recent_action)
        self.recent_menu.menuAction().setEnabled(not self.is_busy and bool(paths))

    def _open_recent_entry(self, path: Path, _checked: bool = False) -> None:
        self.open_recent_project(path)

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
        choice, accepted = QInputDialog.getItem(
            self,
            self.tr("STL unit"),
            self.tr("Length unit of the coordinates in {name}:").format(name=name),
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

        Building it loads OCP, which takes about a second, so the window itself never asks
        for it on the GUI thread: its jobs get the provider and build it in their thread.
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
        """The open project as last read or saved, or ``None`` without a project."""
        return self._loaded_project

    def load_model(self, path: Path, source_unit: str | None = None) -> bool:
        """Import the casting model at ``path`` and show it without a project.

        The file goes through ``mrfoundry.workflow.import_casting_model``, the same import as
        the ``mrf`` CLI: STL needs ``source_unit``, STEP declares its own unit. Import
        warnings are listed in the Casting model panel and counted in the status bar. An
        open project is closed; analysis results of the model are not saved, as the status
        bar says.

        The import runs as a background job; the model is shown when it ends, and
        :attr:`job_finished` is emitted. When the file cannot be imported, a warning dialog
        tells the user and the view keeps its current content. Returns whether the job
        started: ``False`` while another job runs.
        """
        if self.is_busy:
            return False
        return self._start_job(
            JOB_IMPORT,
            partial(background_jobs.import_model, path, source_unit, self._reader_registry),
            on_success=self._on_model_imported,
            on_failure=partial(self._show_import_error, path),
        )

    def _on_model_imported(self, result: object) -> None:
        assert isinstance(result, ImportResult)
        self._set_project(None, None)
        self._show_import(result)

    def create_project(
        self, model: Path, source_unit: str | None, project: Path, *, overwrite: bool = False
    ) -> bool:
        """Import the casting model ``model`` and create the project ``project`` from it.

        The model is imported as by :meth:`load_model` and stored in a new ``.mrcast`` file
        by ``mrfoundry.workflow.create_project_from_import``. The suffix ``.mrcast`` is added
        when missing. An existing file is replaced only when ``overwrite`` is true, which the
        caller may set only for a path the user confirmed (the save dialog's own overwrite
        question). Adding the suffix drops that confirmation, as it was given for another
        name, so then an existing file is never replaced. The new project is then open.

        Both steps run as one background job. A warning dialog tells when the model cannot
        be imported or the project cannot be written (also when the file exists and is not
        to be replaced). Returns whether the job started: ``False`` while another job runs.
        """
        if self.is_busy:
            return False
        target = project_output_path(project)
        if target != project:
            project, overwrite = target, False
        return self._start_job(
            JOB_CREATE_PROJECT,
            partial(
                background_jobs.create_project,
                model,
                source_unit,
                project,
                self._reader_registry,
                overwrite=overwrite,
            ),
            on_success=self._on_project_created,
            on_failure=partial(self._on_create_project_failed, model, project),
        )

    def _on_project_created(self, opened: object) -> None:
        assert isinstance(opened, background_jobs.OpenedProject)
        self._on_project_opened(opened)
        not_stored = opened.solid_not_stored
        if not_stored is not None:
            # The project is usable; only STEP export is missing. Tell the user, as
            # ``mrf import`` prints a warning. The technical detail of the error goes under
            # "Show Details...", as in the other error dialogs (``error_texts``).
            show_error_dialog(
                self,
                self.tr("Solid not stored"),
                self.tr(
                    "The project {name} was created, but the solid of the STEP model could "
                    "not be stored in it, so the project cannot be exported to a STEP "
                    "file:\n{reason}"
                ).format(name=opened.path.name, reason=describe_error(not_stored.error)),
                not_stored.error,
            )

    def _on_create_project_failed(self, model: Path, project: Path, error: BaseException) -> None:
        # The last stage the job reported tells which step failed: writing the new project
        # is a save (for example the file exists and was not to be replaced).
        if self._job_stage == background_jobs.STAGE_PROJECT_FILE:
            self._show_project_error(project, error, saving=True)
        else:
            self._show_import_error(model, error)

    def open_project(self, path: Path) -> bool:
        """Open the project ``path``: show its casting model and list its analyses.

        The stored model is imported again through
        ``mrfoundry.workflow.import_casting_model_from_project``, as ``mrf info`` does, in a
        background job. A warning dialog tells when the project cannot be opened. Returns
        whether the job started: ``False`` while another job runs.
        """
        if self.is_busy:
            return False
        return self._start_job(
            JOB_OPEN_PROJECT,
            partial(background_jobs.open_project, path, self._reader_registry),
            on_success=self._on_project_opened,
            on_failure=partial(self._show_project_error, path),
        )

    def _on_project_opened(self, opened: object) -> None:
        assert isinstance(opened, background_jobs.OpenedProject)
        self._set_project(opened.path, opened.loaded)
        self._show_import(opened.result)
        self._remember_project(opened.path)

    def save_current_project(self, then: Callable[[], object] | None = None) -> bool:
        """Write the open project to its file in a background job; return whether it started.

        Analyses are stored when they finish, so the file is normally up to date already.
        Another program (for example ``mrf analyze``) may have added analyses to the file
        since the window read it, so saving reads the file again and merges with
        ``mrfoundry.workflow.merge_stored_analyses``: every analysis in the file is kept,
        and one the window holds but the file lacks is added back. When the file is gone
        (for example moved away), the state the window holds is written. The project panel
        then lists the saved analyses. A warning dialog tells when the file cannot be read,
        holds another casting model, or cannot be written. Returns ``False`` without a
        project or while another job runs.

        ``then``, if given, is called on the GUI thread once the save has succeeded and the
        job has ended (so it may start another job); not when the save fails.
        """
        self.parting_plane_panel.commit_pending_input()
        loaded, path = self._loaded_project, self._project_path
        if loaded is None or path is None or self.is_busy:
            return False
        started = self._start_job(
            JOB_SAVE_PROJECT,
            partial(background_jobs.save_project, path, loaded),
            on_success=partial(self._on_project_saved, path),
            on_failure=partial(self._show_project_error, path, saving=True),
        )
        if started:
            self._after_save = then
        return started

    def save_as_dialog(self) -> bool:
        """Ask for a new project file and save the project or the opened model to it."""
        return main_window_save_as.save_as_dialog(self)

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
        assert isinstance(loaded, LoadedProject)
        self._refresh_project(loaded)
        self._set_modified(False)
        self._remember_project(path)
        self._job_done_message = self.tr("Project saved: {file}").format(file=path.name)

    def _refresh_project(self, loaded: LoadedProject) -> None:
        """Hold ``loaded`` as the open project and list its analyses, keeping the selection."""
        self._loaded_project = loaded
        self.project_panel.set_project(loaded.project, self._project_path)
        self.workflow_steps_panel.set_project(loaded)
        record = self._shown.record if self._shown is not None else None
        analyses = loaded.project.analyses
        index = analyses.index(record) if record is not None and record in analyses else None
        self.project_panel.select(index, notify=False)

    @property
    def is_modified(self) -> bool:
        """Whether the open project has changes that are not saved in its file."""
        return self._modified

    def maybe_save_changes(self, then: Callable[[], object]) -> bool:
        """Offer to save unsaved changes of the open project, then call ``then``.

        Without unsaved changes nothing is asked and ``then`` is called at once. Otherwise
        the user saves, discards the changes, or cancels. Saving runs as a background job
        (:meth:`save_current_project`) and ``then`` is called only after it has succeeded;
        when it fails, the error dialog shows and nothing goes on. Discard calls ``then`` at
        once. Returns whether ``then`` was called or will be after the save: ``False`` when
        the user cancels or the save cannot start.
        """
        self.parting_plane_panel.commit_pending_input()
        if not self._modified or self._project_path is None:
            then()
            return True
        answer = self._ask_save_changes(self._project_path)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_current_project(then=then)
        if answer == QMessageBox.StandardButton.Discard:
            then()
            return True
        return False

    def _ask_save_changes(self, path: Path) -> QMessageBox.StandardButton:
        """Ask whether to save the unsaved changes of the project ``path``."""
        buttons = (
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        return QMessageBox.question(
            self,
            self.tr("Unsaved changes"),
            self.tr("The project {name} has unsaved changes. Save them?").format(name=path.name),
            buttons,
            QMessageBox.StandardButton.Save,
        )

    def _set_modified(self, modified: bool) -> None:
        self._modified = modified
        self.setWindowTitle(self.window_title())
        # Every change of the open project ends here (mold top, parting plane, alloy).
        self.workflow_steps_panel.set_project(self._loaded_project)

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

    def _ask_save_path(
        self,
        title: str,
        start: Path,
        filters: list[str],
        finalize: Callable[[Path, str], Path],
    ) -> Path | None:
        """Ask for a file to write and return the path that will really be written.

        This is the one save dialog of the window (new project, Save as, report and STEP
        export).
        ``finalize(chosen, selected_filter)`` turns the name the dialog returned into the
        final path, adding a suffix when the name has none. Returns ``None`` when the dialog
        is cancelled, the final path is an existing folder, or the user declines to replace
        an existing file that the added suffix led to (see
        :meth:`_confirm_added_suffix_overwrite`).
        """
        target, selected_filter = QFileDialog.getSaveFileName(
            self, title, str(start), ";;".join(filters)
        )
        if not target:
            return None
        chosen = Path(target)
        final = finalize(chosen, selected_filter)
        return final if self._confirm_added_suffix_overwrite(chosen, final) else None

    def _confirm_added_suffix_overwrite(self, chosen: Path, final: Path) -> bool:
        """Return whether writing ``final`` may go on after the file dialog returned ``chosen``.

        The dialog confirms overwriting only the name the user typed. When a suffix was added
        afterwards (``final`` differs from ``chosen``) and that file exists, the user is asked
        here; a name that was not changed needs no second question. When ``final`` is an
        existing folder, nothing is offered for replacement: the user is told and the save
        does not start.
        """
        if final.is_dir():
            QMessageBox.warning(
                self,
                self.tr("Folder exists"),
                self.tr("A folder named {name} already exists. Choose another name.").format(
                    name=final.name
                ),
            )
            return False
        if final == chosen or not final.exists():
            return True
        answer = QMessageBox.question(
            self,
            self.tr("Replace file"),
            self.tr("{name} already exists. Do you want to replace it?").format(name=final.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def export_report(self, output: Path) -> bool:
        """Write the report of the open project to ``output`` in a background job."""
        return main_window_report.export_report(self, output)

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
        """Ask for a STEP file and write the solid of the open project to it."""
        return main_window_step.export_step_dialog(self)

    @staticmethod
    def step_suggested_path(project: Path) -> Path:
        """Return the suggested STEP file for ``project``: ``<project>-export.step``."""
        return main_window_step.step_suggested_path(project)

    @staticmethod
    def step_output_path(target: Path) -> Path:
        """Return ``target`` with ``.step`` added unless it has one of the STEP suffixes."""
        return main_window_step.step_output_path(target)

    def export_step(self, output: Path, schema: StepSchema = "AP214") -> bool:
        """Write the solid of the open project to the STEP file ``output`` in a background job."""
        return main_window_step.export_step(self, output, schema)

    def _set_project(self, path: Path | None, loaded: LoadedProject | None) -> None:
        self._project_path = path
        self._loaded_project = loaded
        self._modified = False
        self.project_panel.set_project(loaded.project if loaded is not None else None, path)
        self.project_panel.setVisible(loaded is not None)
        self.parting_plane_panel.setVisible(loaded is not None)
        self.workflow_steps_panel.set_project(loaded)
        self.workflow_steps_panel.setVisible(loaded is not None)
        self.setWindowTitle(self.window_title())
        self._update_actions()

    def _show_import(self, result: ImportResult) -> None:
        self.show_surface(result.mesh)
        self._import_result = result
        self.model_panel.set_result(result)
        self.model_panel.show()
        self._update_actions()
        main_window_mold.show_mold_top(self, turn_view=True)
        main_window_mold.show_parting_plane(self)
        self.statusBar().showMessage(self.status_text())

    def _show_project_error(
        self, path: Path, error: BaseException, *, saving: bool = False
    ) -> None:
        if saving:
            title = self.tr("Cannot save project")
            text = self.tr("The project {name} could not be saved:\n{reason}")
        else:
            title = self.tr("Cannot open project")
            text = self.tr("The project {name} could not be opened:\n{reason}")
        log_error(_log, f"project {path.name}", error)
        show_error_dialog(
            self, title, text.format(name=path.name, reason=describe_error(error)), error
        )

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
        is still kept, so it can be analyzed; only the drawing is skipped.
        """
        self._clear_field()
        self._surface_mesh = surface
        self._model_actor = None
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
        self.reset_view()

    @property
    def has_shown_model(self) -> bool:
        """Whether the 3D view shows a model (there is no 3D view without OpenGL)."""
        return self.plotter is not None and self._model_actor is not None

    def reset_view(self) -> None:
        """Move the 3D view camera so that the whole model is shown, as after loading it.

        The viewing direction is kept. Without a shown model nothing happens.
        """
        if self.plotter is None or self._model_actor is None:
            return
        self.plotter.renderer.reset_camera()

    # -- distance-field analysis -------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether a background job (analysis, import, open, save or export) is running."""
        return self._worker is not None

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
        """Start the distance-field analysis of the shown model in a background thread.

        See :func:`mrfoundry.app.main_window_analysis.start_analysis`.
        """
        return main_window_analysis.start_analysis(self, resolution)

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
        """Run ``job`` in the background thread; return ``False`` when a job already runs.

        ``job`` gets everything it needs as arguments, read here on the GUI thread; it must
        not touch the window. While it runs the conflicting actions are disabled, the
        progress bar is shown and the status bar tells what is going on. ``on_success`` gets
        the job's result and ``on_failure`` the exception it raised, both on the GUI thread;
        then the actions are enabled again and :attr:`job_finished` is emitted. The progress
        bar is a busy indicator, except while a :class:`ProgressJob` reports a fraction.
        """
        if self.is_busy:
            return False
        worker = JobWorker(job)
        # Bound methods of the window: the signals come from the worker thread and must be
        # queued to the GUI thread.
        worker.stage_changed.connect(self._on_job_stage)
        worker.progress_changed.connect(self._on_job_progress)
        worker.succeeded.connect(self._on_job_succeeded)
        worker.failed.connect(self._on_job_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._worker_kind = kind
        self._job_status_kind = kind
        self._job_stage = first_stage
        self._job_succeeded = False
        self._job_handler_failed = False
        self._job_done_message = None
        self._finish_pending = False
        self._job_success_handler = on_success
        self._job_failure_handler = on_failure
        self._job_started_s = self._clock()
        self._elapsed_timer.start()
        self._update_actions()
        self._show_busy_progress()
        self._update_progress_bar_texts()
        self.progress_bar.show()
        self.statusBar().showMessage(self.status_text())
        worker.start()
        return True

    def _job_is_current(self) -> bool:
        """Whether a signal of the job worker should still be handled.

        Not after the window has closed (the 3D view is gone by then). A window never
        closes while a job runs, so this is only a guard.
        """
        return not self._closed and self._worker is not None

    def _on_job_stage(self, stage: str) -> None:
        if not self._job_is_current() or self._job_status_kind is None:
            return
        self._job_stage = stage
        # A new stage starts without a fraction until the job reports one.
        self._show_busy_progress()
        self._update_progress_bar_texts()
        self.statusBar().showMessage(self.status_text())

    def _on_elapsed_tick(self) -> None:
        """Show the job's message with its new elapsed time (the timer of _start_job)."""
        # Not once the job's result has arrived: its handler sets the status bar itself.
        if not self._job_is_current():
            return
        job_message = self._job_message()
        if job_message is None:
            return
        # Another message (a refused drop or close) stays until the job's next stage; an
        # empty bar (a status tip was cleared) shows the job's message again.
        shown = self.statusBar().currentMessage()
        if shown and not shown.startswith(job_message):
            return
        self.statusBar().showMessage(self.status_text())

    def _drop_elapsed_time(self) -> None:
        """Show the job's message without its elapsed time: the job's result has arrived.

        Its handler may keep the status bar as it is while a dialog is open; the time must
        not stay there frozen. Another message shown during the job is left alone.
        """
        job_message = self._job_message()
        if job_message is not None and self.statusBar().currentMessage().startswith(job_message):
            self.statusBar().showMessage(job_message)

    def _on_job_progress(self, done: int, total: int) -> None:
        """Show ``done`` of ``total`` in the progress bar; ignore a report that is no fraction."""
        if not self._job_is_current() or self._job_status_kind is None:
            return
        if not is_progress_fraction(done, total):
            return
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)

    def _update_progress_bar_texts(self) -> None:
        """Give the progress bar the running job's message as tool tip and description.

        The message is the one the status bar shows, without the elapsed time, so a screen
        reader can tell what runs even while the bar is a busy indicator. It is empty when no
        job runs.
        """
        job_message = self._job_message()
        text = job_message if job_message is not None else ""
        self.progress_bar.setToolTip(text)
        self.progress_bar.setAccessibleDescription(text)

    def _show_busy_progress(self) -> None:
        """Turn the progress bar back into a busy indicator (no fraction)."""
        self.progress_bar.setRange(0, 0)

    def _on_job_succeeded(self, result: object) -> None:
        if not self._job_is_current():
            return
        self._drop_elapsed_time()
        self._job_status_kind = None
        self._show_busy_progress()
        handler, self._job_success_handler = self._job_success_handler, None
        self._alert_if_inactive()
        self._in_job_handler = True
        try:
            if handler is not None:
                handler(result)
            self._job_succeeded = not self._job_handler_failed
        finally:
            self._after_job_handler()

    def _on_job_failed(self, error: BaseException) -> None:
        if not self._job_is_current():
            return
        self._drop_elapsed_time()
        self._job_status_kind = None
        self._show_busy_progress()
        handler, self._job_failure_handler = self._job_failure_handler, None
        self._alert_if_inactive()
        self._in_job_handler = True
        try:
            if handler is not None:
                handler(error)  # may show a modal dialog with its own event loop
        finally:
            self._after_job_handler()

    def _after_job_handler(self) -> None:
        # The thread may have ended while the handler ran (for example while its error
        # dialog was open): the job is finished only now, after the user saw the result.
        self._in_job_handler = False
        if self._finish_pending:
            self._finish_pending = False
            self._finish_job()

    def _on_worker_finished(self) -> None:
        if not self._job_is_current():
            return
        if self._in_job_handler:
            self._finish_pending = True
            return
        self._finish_job()

    def _finish_job(self) -> None:
        """Enable the actions again and emit :attr:`job_finished`; the job's thread ended."""
        worker, kind = self._worker, self._worker_kind
        self._worker = None
        self._worker_kind = None
        self._elapsed_timer.stop()
        self._job_started_s = None
        self._job_status_kind = None
        self._job_stage = None
        self._job_success_handler = None
        self._job_failure_handler = None
        message, self._job_done_message = self._job_done_message, None
        self._update_actions()
        self._show_busy_progress()
        self._update_progress_bar_texts()
        self.progress_bar.hide()
        self.statusBar().showMessage(message if message is not None else self.status_text())
        if worker is not None:
            worker.deleteLater()
        then, self._after_save = self._after_save, None
        if kind == JOB_ANALYSIS:
            self.analysis_finished.emit(self._job_succeeded)
        if kind is not None:
            self.job_finished.emit(kind, self._job_succeeded)
        if then is not None and kind == JOB_SAVE_PROJECT and self._job_succeeded:
            then()

    def _alert_if_inactive(self) -> None:
        """Flash the taskbar entry when a job ended while the window is not active.

        A long job (analysis, hot spots, import) may end while the user works in another
        program. The result handlers call this when the job's result or error arrives,
        before the handler runs: a failure handler shows a modal error dialog, and the
        user should be told before it, not after it was dismissed. The alert lasts until
        the user activates the window (duration 0). Nothing happens while the window is
        active.
        """
        if not self.isActiveWindow():
            QApplication.alert(self, 0)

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
        self.export_step_action.setEnabled(idle and self.has_step_solid)
        self.recent_menu.menuAction().setEnabled(idle and bool(self.recent_project_actions))
        self.profile_menu.menuAction().setEnabled(idle)
        # Only the camera moves, so the view can be reset while a job runs.
        self.reset_view_action.setEnabled(self.has_shown_model)
        self.project_panel.analyses_list.setEnabled(idle)
        has_model = self._loaded_project is not None and (
            self._loaded_project.project.casting_model is not None
        )
        orientation = self.mold_orientation
        current = orientation.axis if orientation is not None else None
        for axis, action in self.mold_top_actions.items():
            action.setEnabled(idle and has_model)
            action.setChecked(axis == current)
            # the menu text without its number mnemonic: a tool tip shows "&" as it is
            action.setToolTip(
                self.tr("Mold top: {direction}").format(direction=MOLD_TOP_LABELS[axis])
                if has_model
                else self.tr("Open a project to choose the mold top.")
            )
        self._update_view_actions()
        plane = self.parting_plane
        self.parting_plane_panel.set_state(
            self.parting_plane_range_m(),
            plane.offset_m if plane is not None else None,
            has_orientation=orientation is not None,
            editable=idle,
        )

    def _panel_has_content(self, panel: QDockWidget) -> bool:
        """Return whether ``panel`` has something to show (see :meth:`_update_view_actions`)."""
        if panel is self.model_panel:
            return self._import_result is not None
        if panel is self.field_panel:
            return self._shown is not None
        if panel is self.feeding_zone_panel:
            return self.feeding_zone_panel.analysis is not None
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

        A job cannot be interrupted. Quit is disabled while one runs; closing the window
        otherwise (its close button) is refused with a message in the status bar, so the
        window does not freeze until the job ends. A running save is not waited for
        either: it may still fail, and the window must stay open then so the unsaved
        changes are not lost.

        Without a job, unsaved changes of the project are offered for saving first. When
        the user saves, the window closes once the save has succeeded; when it fails, the
        window stays open.
        """
        if self._worker is not None:
            event.ignore()
            self.statusBar().showMessage(self.close_refused_text())
            return
        self.parting_plane_panel.commit_pending_input()
        if self._modified and self._project_path is not None:
            answer = self._ask_save_changes(self._project_path)
            if answer == QMessageBox.StandardButton.Save:
                event.ignore()
                self.save_current_project(then=self.close)
                return
            if answer != QMessageBox.StandardButton.Discard:
                event.ignore()
                return
        save_window_layout(self._settings, self)
        self._closed = True
        self._job_success_handler = None
        self._job_failure_handler = None
        self._after_save = None
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
