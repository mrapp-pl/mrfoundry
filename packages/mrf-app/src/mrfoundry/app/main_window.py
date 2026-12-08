"""Main window: menu, tool bar, 3D view, project, model and field panels and status bar.

The window works with ``.mrcast`` projects: File > New project from model imports a
casting model (STL, STEP) through ``mrfoundry.workflow`` and creates a project from it,
File > Open project opens one, and File > Save writes it. File > Open model shows a model
without a project; its analysis results are then not saved.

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

The analysis, the model import, opening, creating and saving a project, and the report
export run as background jobs (:mod:`mrfoundry.app.background_jobs`), one at a time, so
the window stays responsive; the actions that would conflict are disabled meanwhile.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import Final
from zipfile import BadZipFile

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QToolBar,
    QWidget,
)
from pyvistaqt import QtInteractor
from vtkmodules.vtkRenderingCore import vtkTextActor

from mrfoundry.analysis.feeding import FeedingAnalysis
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence
from mrfoundry.app import background_jobs
from mrfoundry.app.analysis_resolution import (
    AUTOMATIC,
    AnalysisResolution,
    AnalysisResolutionDialog,
    last_resolution,
)
from mrfoundry.app.analysis_worker import (
    ProjectAnalysis,
    analyze_model,
    analyze_project,
)
from mrfoundry.app.background_jobs import Job, JobWorker, StepSchema
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_FEEDING_ROUTES,
    STAGE_HOT_SPOT_CONVERGENCE,
    run_feeding_routes,
    run_hot_spot_convergence,
)
from mrfoundry.app.feeding_zone_job import analyze_shown_feeding_zones
from mrfoundry.app.feeding_zone_panel import (
    NO_ZONE,
    FeedingZonePanel,
    convergence_voxel_estimate,
)
from mrfoundry.app.feeding_zone_view import ZoneMarkerView
from mrfoundry.app.field_analysis import (
    DISTANCE_MM_ARRAY,
    ShownAnalysis,
    distance_slice,
    polydata_from_surface_mesh,
    surface_mesh_from_polydata,
)
from mrfoundry.app.field_panel import FieldPanel, format_spacing_mm
from mrfoundry.app.hot_spot_cost import hot_spot_step_cost
from mrfoundry.app.hot_spot_markers import hot_spot_markers
from mrfoundry.app.languages import (
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    LanguageSwitcher,
    language_decimal_point,
    save_language,
)
from mrfoundry.app.legend_labels import (
    LEGEND_LABEL_COUNT,
    LEGEND_LABEL_COUNTS,
    LEGEND_LABEL_FORMAT,
    LEGEND_POSITION,
    LEGEND_SIZE,
    legend_tick_actors_fitted,
)
from mrfoundry.app.logging_setup import current_log_file
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import STEP_SUFFIXES, ReaderRegistryProvider, model_format_for
from mrfoundry.app.notices import notices_file
from mrfoundry.app.number_text import localize_number
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION
from mrfoundry.app.parting_plane_panel import PartingPlanePanel
from mrfoundry.app.project_panel import DATE_TIME_FORMAT, MOLD_TOP_LABELS, ProjectPanel
from mrfoundry.app.report_export import report_format, write_report_bytes
from mrfoundry.core.units import LENGTH_UNITS, m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import (
    CastingModelRef,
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
    AnalysisTooLargeToStoreError,
    CastingModelAnalysis,
    FeedingZoneAnalysis,
    ImportResult,
    format_megabytes,
    load_distance_field,
)

_log = logging.getLogger(__name__)

APP_NAME = "mrFOUNDRY Cast Design"
"""Product name; not translated."""

STL_UNITS: tuple[str, ...] = LENGTH_UNITS
"""Length units offered for STL files, in the order of :meth:`MainWindow.stl_unit_names`.
The same units as the command line (:data:`mrfoundry.core.units.LENGTH_UNITS`). STL files
carry no unit, so the user states it when opening one; the first, millimeters, is
preselected."""

PROJECT_SUFFIX: Final = ".mrcast"
"""File name suffix of a project."""
REPORT_SUFFIX: Final = ".html"
"""File name suffix of an HTML report."""
REPORT_HTM_SUFFIX: Final = ".htm"
"""The other file name suffix of an HTML report."""
REPORT_PDF_SUFFIX: Final = ".pdf"
"""File name suffix of a PDF report."""
STEP_EXPORT_SUFFIX: Final = ".step"
"""File name suffix added to an exported STEP file that has none of the STEP suffixes."""
STEP_EXPORT_NAME_SUFFIX: Final = "-export"
"""Added to the project name in the suggested STEP file name, so that the suggestion is not
the source CAD model, which often sits next to the project under the same stem."""

# Kinds of background jobs (see MainWindow.job_finished).
JOB_ANALYSIS: Final = "analysis"
"""Analysis > Analyze: the distance-field analysis."""
JOB_HOT_SPOTS: Final = "hot_spots"
"""Analysis > Find hot spots: hot spots and feeding zones of the shown analysis."""
JOB_HOT_SPOT_CONVERGENCE: Final = "hot_spot_convergence"
"""Feeding zones panel > Check convergence (h/2): the hot spots at h and h/2 compared."""
JOB_FEEDING_ROUTES: Final = "feeding_routes"
"""Feeding zones panel > Feeding routes: routes for the selected riser zones."""
JOB_IMPORT: Final = "import"
"""File > Open model: import a casting model without a project."""
JOB_CREATE_PROJECT: Final = "create_project"
"""File > New project from model: import a casting model and create a project."""
JOB_OPEN_PROJECT: Final = "open_project"
"""File > Open project."""
JOB_SAVE_PROJECT: Final = "save_project"
"""File > Save."""
JOB_EXPORT_REPORT: Final = "export_report"
"""File > Export report."""
JOB_EXPORT_STEP: Final = "export_step"
"""File > Export STEP."""

# Demo solid shown at startup (pure display geometry, in meters).
_DEMO_BOX_SIZE_M = (0.12, 0.08, 0.04)
_DEMO_CYLINDER_RADIUS_M = 0.02
_DEMO_CYLINDER_HEIGHT_M = 0.05
_DEMO_CYLINDER_RESOLUTION = 64
_DEMO_COLOR = "lightsteelblue"
_DEFAULT_WINDOW_SIZE_PX = (1280, 800)

# Distance-field display.
_MM_PER_M = m_to_mm(1.0)
_MODEL_OPACITY_WITH_FIELD = 0.25

_FIELD_COLORMAP: Final = "viridis"
_PROGRESS_BAR_WIDTH_PX = 160

# Mold-top arrow (pure display geometry): it starts on the bounding box of the model.
_MOLD_TOP_ARROW_COLOR = "orangered"
_MOLD_TOP_ARROW_LENGTH_PER_DIAGONAL = 0.3

# Parting plane (pure display geometry): a square centered over the model.
_PARTING_PLANE_COLOR = "royalblue"
_PARTING_PLANE_OPACITY = 0.35
_PARTING_PLANE_SIZE_PER_DIAGONAL = 1.2


def oblique_view_vector(up: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a camera direction (from the focal point) for an oblique view with ``up`` up.

    The direction is the isometric one, ``(1, 1, 1)``, of a right-handed frame whose third
    axis is ``up`` and whose first axis is the model axis least aligned with ``up``. For
    ``up = +z`` it is the usual isometric view.
    """
    first = np.zeros(3)
    first[int(np.argmin(np.abs(up)))] = 1.0
    first -= float(first @ up) * up
    first /= np.linalg.norm(first)
    view: NDArray[np.float64] = first + np.cross(up, first) + up
    return view


def app_version() -> str:
    """Return the installed version of the ``mrf-app`` distribution."""
    try:
        return version("mrf-app")
    except PackageNotFoundError:
        return "0.0.0"


def demo_solid() -> pv.PolyData:
    """Return a demo solid: a box with a cylinder standing on its top face."""
    box_x_m, box_y_m, box_z_m = _DEMO_BOX_SIZE_M
    box = pv.Box(bounds=(-box_x_m / 2, box_x_m / 2, -box_y_m / 2, box_y_m / 2, 0.0, box_z_m))
    cylinder = pv.Cylinder(
        center=(0.0, 0.0, box_z_m + _DEMO_CYLINDER_HEIGHT_M / 2),
        direction=(0.0, 0.0, 1.0),
        radius=_DEMO_CYLINDER_RADIUS_M,
        height=_DEMO_CYLINDER_HEIGHT_M,
        resolution=_DEMO_CYLINDER_RESOLUTION,
    )
    merged: pv.PolyData = box.triangulate().merge(cylinder.triangulate())
    return merged


class MainWindow(QMainWindow):
    """The application's main window.

    Every user-visible string is set in :meth:`retranslate_ui`, which runs again whenever
    the language changes.

    With ``view_3d=False`` (no usable OpenGL, see :mod:`mrfoundry.app.opengl`) the window
    shows a message in place of the 3D view, and :attr:`plotter` is ``None``.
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
        self.progress_bar.setRange(0, 0)  # busy indicator: the stages report no fraction
        self.progress_bar.setMaximumWidth(_PROGRESS_BAR_WIDTH_PX)
        self.progress_bar.hide()
        self.statusBar().addPermanentWidget(self.progress_bar)

        self.plotter: QtInteractor | None = None
        self.view_unavailable_label: QLabel | None = None
        if view_3d:
            self.plotter = QtInteractor(self)
            self.plotter.installEventFilter(self)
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
        self.new_project_action.setShortcut(QKeySequence.StandardKey.New)
        self.new_project_action.triggered.connect(self.new_project_dialog)
        self.file_menu.addAction(self.new_project_action)
        self.open_project_action = QAction(self)
        self.open_project_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_project_action.triggered.connect(self.open_project_dialog)
        self.file_menu.addAction(self.open_project_action)
        self.save_project_action = QAction(self)
        self.save_project_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_project_action.triggered.connect(
            lambda _checked=False: self.save_current_project()
        )
        self.file_menu.addAction(self.save_project_action)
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

        self.language_menu = menu_bar.addMenu("")
        self._language_group = QActionGroup(self)
        self._language_group.setExclusive(True)
        self.language_actions: dict[str, QAction] = {}
        for language in SUPPORTED_LANGUAGES:
            action = QAction(LANGUAGE_NAMES[language], self)
            action.setCheckable(True)
            action.setData(language)
            action.triggered.connect(lambda _checked=False, lang=language: self.set_language(lang))
            self._language_group.addAction(action)
            self.language_menu.addAction(action)
            self.language_actions[language] = action
        self.language_actions[switcher.language].setChecked(True)

        self.help_menu = menu_bar.addMenu("")
        self.about_action = QAction(self)
        self.about_action.triggered.connect(self.show_about)
        self.help_menu.addAction(self.about_action)
        self.licenses_action = QAction(self)
        self.licenses_action.triggered.connect(self.show_third_party_notices)
        self.help_menu.addAction(self.licenses_action)
        self.about_qt_action = QAction(self)
        self.about_qt_action.triggered.connect(self.show_about_qt)
        self.help_menu.addAction(self.about_qt_action)

        self.resize(*_DEFAULT_WINDOW_SIZE_PX)
        self._update_actions()
        self.retranslate_ui()

    # -- language ----------------------------------------------------------------------

    def set_language(self, language: str) -> None:
        """Switch the UI language at runtime and remember the choice."""
        try:
            self._switcher.set_language(language)
        except FileNotFoundError as error:
            # A missing compiled translation: keep the current language and its menu mark.
            _log.warning("cannot switch to the language %r: %s", language, error)
            self.language_actions[self._switcher.language].setChecked(True)
            return
        save_language(self._settings, language)
        self.language_actions[language].setChecked(True)
        # Qt also posts a LanguageChange event; retranslate now so the switch is immediate.
        self.retranslate_ui()
        self.model_panel.retranslate_ui()
        self.field_panel.retranslate_ui()
        self.feeding_zone_panel.retranslate_ui()
        self.project_panel.retranslate_ui()
        self.parting_plane_panel.set_ui_language(language)

    def decimal_point(self) -> str:
        """Return the decimal separator of the current UI language (``","`` for Polish)."""
        return language_decimal_point(self._switcher.language)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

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
        self.save_project_action.setText(self.tr("&Save"))
        self.save_project_action.setStatusTip(self.tr("Save the open project"))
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
        self.quit_action.setText(self.tr("&Quit"))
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
        self.orientation_menu.setTitle(self.tr("&Orientation"))
        for axis, action in self.mold_top_actions.items():
            label = MOLD_TOP_LABELS[axis]
            action.setText(self.tr("Mold top: {direction}").format(direction=label))
            action.setStatusTip(
                self.tr("The mold top is in the {direction} direction of the model").format(
                    direction=label
                )
            )
        self.language_menu.setTitle(self.tr("&Language"))
        self.help_menu.setTitle(self.tr("&Help"))
        self.about_action.setText(self.tr("&About"))
        self.licenses_action.setText(self.tr("&Third-party licenses"))
        self.about_qt_action.setText(self.tr("About &Qt"))
        self._update_actions()  # the tool tips of the mold-top actions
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
            JOB_EXPORT_REPORT: self.tr("Exporting the report..."),
            JOB_EXPORT_STEP: self.tr("Exporting the STEP file..."),
        }
        return texts.get(kind, self.tr("Working..."))

    def status_text(self) -> str:
        """Return the status bar message for the current state."""
        if self._job_status_kind in (
            JOB_ANALYSIS,
            JOB_HOT_SPOTS,
            JOB_HOT_SPOT_CONVERGENCE,
            JOB_FEEDING_ROUTES,
        ):
            return self.stage_text(self._job_stage or "")
        if self._job_status_kind is not None:
            return self.job_text(self._job_status_kind)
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
                        date=created_at.astimezone().strftime(DATE_TIME_FORMAT),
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
        log_file = current_log_file()
        if log_file is not None:
            text += "\n\n" + self.tr("Log file: {path}").format(path=log_file)
        return text

    def show_about(self) -> None:
        """Show the About dialog."""
        QMessageBox.about(self, self.about_title(), self.about_text())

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
        target = self.ask_project_target(model)
        if target is None:
            return
        # An existing file was confirmed: by the dialog for the name it returned, or by
        # ``_ask_save_path`` when the suffix ``.mrcast`` was added to that name.
        self.maybe_save_changes(partial(self.create_project, model, unit, target, overwrite=True))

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
        """Return ``target`` with ``.mrcast`` added unless it already has that suffix."""
        if target.suffix.lower() == PROJECT_SUFFIX:
            return target
        return target.with_name(target.name + PROJECT_SUFFIX)

    def open_project_dialog(self) -> None:
        """Ask for a project file and open it (:meth:`open_project`)."""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Open project"), "", ";;".join(self.project_file_filters())
        )
        if path:
            self.maybe_save_changes(partial(self.open_project, Path(path)))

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
        if project.suffix.lower() != PROJECT_SUFFIX:
            project = project.with_name(project.name + PROJECT_SUFFIX)
            overwrite = False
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
            # ``mrf import`` prints a warning.
            QMessageBox.warning(
                self,
                self.tr("Solid not stored"),
                self.tr(
                    "The project {name} was created, but the solid of the STEP model could "
                    "not be stored in it, so the project cannot be exported to a STEP "
                    "file:\n{reason}"
                ).format(name=opened.path.name, reason=describe_error(not_stored.error)),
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

    def _on_project_saved(self, path: Path, loaded: object) -> None:
        assert isinstance(loaded, LoadedProject)
        self._refresh_project(loaded)
        self._set_modified(False)
        self._job_done_message = self.tr("Project saved: {file}").format(file=path.name)

    def _refresh_project(self, loaded: LoadedProject) -> None:
        """Hold ``loaded`` as the open project and list its analyses, keeping the selection."""
        self._loaded_project = loaded
        self.project_panel.set_project(loaded.project, self._project_path)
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

    # -- mold orientation --------------------------------------------------------------

    @property
    def mold_orientation(self) -> MoldOrientation | None:
        """The mold orientation of the open project's casting model, or ``None`` if not set."""
        loaded = self._loaded_project
        if loaded is None or loaded.project.casting_model is None:
            return None
        return loaded.project.casting_model.mold_orientation

    def set_mold_top(self, axis: MoldUpAxis) -> bool:
        """Set the mold top of the open project's casting model to the model axis ``axis``.

        The change is kept in the open project and marks it as modified until it is saved.
        The 3D view turns so that the mold top is up and shows an arrow pointing to it.
        Another mold top removes the parting plane, whose offset is measured along it.
        Returns ``False`` without a project or casting model and while a background job runs
        (a running save would otherwise mark the change as saved).
        """
        loaded = self._loaded_project
        if loaded is None or loaded.project.casting_model is None or self.is_busy:
            return False
        reference = loaded.project.casting_model
        orientation = MoldOrientation.from_axis(axis)
        if reference.mold_orientation != orientation:
            had_plane = reference.parting_plane is not None
            self._store_casting_model(mold_orientation=orientation, parting_plane=None)
            if had_plane:
                self.statusBar().showMessage(
                    self.tr("The parting plane was removed: place it again for the new mold top.")
                )
        self._update_actions()
        self._show_mold_top(turn_view=True)
        self._show_parting_plane()
        return True

    def _store_casting_model(self, **update: object) -> None:
        """Change fields of the open project's casting model and mark the project modified.

        The new casting model is validated, so its fields stay consistent (a parting plane
        needs a mold orientation).
        """
        loaded = self._loaded_project
        if loaded is None or loaded.project.casting_model is None:
            msg = "the open project has no casting model to change"
            raise RuntimeError(msg)
        reference = CastingModelRef.model_validate(
            {**loaded.project.casting_model.model_dump(), **update}
        )
        project = loaded.project.model_copy(
            update={"casting_model": reference, "modified_at": datetime.now(UTC)}
        )
        self._loaded_project = replace(loaded, project=project)
        selected = self.project_panel.selected_index
        self.project_panel.set_project(project, self._project_path)
        self.project_panel.select(selected, notify=False)
        self._set_modified(True)

    # -- parting plane -----------------------------------------------------------------

    @property
    def parting_plane(self) -> PartingPlane | None:
        """The parting plane of the open project's casting model, or ``None`` if not set."""
        loaded = self._loaded_project
        if loaded is None or loaded.project.casting_model is None:
            return None
        return loaded.project.casting_model.parting_plane

    def parting_plane_range_m(self) -> tuple[float, float] | None:
        """Return the lowest and highest offset of the model along the mold top, in meters.

        These are the offsets of the parting planes that touch the shown model from below
        and from above. ``None`` without a mold top or a shown model.
        """
        orientation, surface = self.mold_orientation, self._surface_mesh
        if orientation is None or surface is None:
            return None
        heights = surface.vertices_m @ np.asarray(orientation.up, dtype=np.float64)
        return float(heights.min()), float(heights.max())

    def set_parting_plane(self, offset_m: float | None) -> bool:
        """Place the flat parting plane at ``offset_m`` along the mold top, or remove it.

        The change is kept in the open project and marks it as modified until it is saved;
        the plane is drawn semi-transparent in the 3D view. Returns ``False`` without a
        project, casting model or mold top and while a background job runs.
        """
        # TODO(undercut-check, A): workflow step 3 has the program check the chosen parting
        # plane for undercuts. That geometry analysis belongs to partner A; run it here.
        loaded = self._loaded_project
        if loaded is None or self.mold_orientation is None or self.is_busy:
            return False
        plane = PartingPlane(offset_m=offset_m) if offset_m is not None else None
        if self.parting_plane != plane:
            self._store_casting_model(parting_plane=plane)
        self._update_actions()
        self._show_parting_plane()
        return True

    def _show_parting_plane(self) -> None:
        """Draw the parting plane as a semi-transparent square over the model."""
        if self.plotter is None:
            return
        if self._parting_plane_actor is not None:
            self.plotter.remove_actor(self._parting_plane_actor, render=False)
            self._parting_plane_actor = None
        orientation, plane, surface = self.mold_orientation, self.parting_plane, self._surface_mesh
        if orientation is not None and plane is not None and surface is not None:
            up = np.asarray(orientation.up, dtype=np.float64)
            center = surface.bounds_m.mean(axis=0)
            center += (plane.offset_m - float(center @ up)) * up  # onto the plane
            size_m = _PARTING_PLANE_SIZE_PER_DIAGONAL * surface.diagonal_m
            square = pv.Plane(center=center, direction=up, i_size=size_m, j_size=size_m)
            self._parting_plane_actor = self.plotter.add_mesh(
                square,
                color=_PARTING_PLANE_COLOR,
                opacity=_PARTING_PLANE_OPACITY,
                render=False,
                reset_camera=False,
            )
        self.plotter.render()

    def _show_mold_top(self, *, turn_view: bool) -> None:
        """Draw the mold-top arrow above the model; with ``turn_view``, turn the camera."""
        if self.plotter is None:
            return
        if self._mold_top_actor is not None:
            self.plotter.remove_actor(self._mold_top_actor, render=False)
            self._mold_top_actor = None
        orientation, surface = self.mold_orientation, self._surface_mesh
        if orientation is None or surface is None:
            return
        up = np.asarray(orientation.up, dtype=np.float64)
        center = surface.bounds_m.mean(axis=0)
        # Distance from the center to the face of the bounding box that the arrow leaves.
        half_height_m = 0.5 * float(np.abs(up) @ surface.extent_m)
        arrow = pv.Arrow(
            start=center + half_height_m * up,
            direction=up,
            scale=_MOLD_TOP_ARROW_LENGTH_PER_DIAGONAL * surface.diagonal_m,
        )
        self._mold_top_actor = self.plotter.add_mesh(
            arrow, color=_MOLD_TOP_ARROW_COLOR, render=False, reset_camera=False
        )
        if turn_view:
            self.plotter.renderer.view_vector(oblique_view_vector(up), viewup=up, render=False)
        self.plotter.render()

    def report_file_filters(self) -> list[str]:
        """Return the file dialog filters of report files."""
        return [self.tr("HTML reports (*.html)"), self.tr("PDF files (*.pdf)")]

    def report_output_path(
        self, target: Path, selected_filter: str, suggested_name: str | None = None
    ) -> Path:
        """Return the path to write for ``target`` and the filter the user selected.

        The format follows the suffix of the name (``report_format``), except that the
        selected filter decides in two cases: a name without a report suffix (none, or
        another one such as ``raport.v2``) gets the suffix of the filter appended, and the
        suggested name (``suggested_name``, which carries the HTML suffix) left unchanged
        while the PDF filter is selected gets ``.pdf`` in place of ``.html``. A suffix the
        user typed is kept: typing ``a.pdf`` under the HTML filter writes a PDF.
        """
        pdf = selected_filter == self.report_file_filters()[1]
        wanted = REPORT_PDF_SUFFIX if pdf else REPORT_SUFFIX
        suffix = target.suffix.lower()
        if suffix in (REPORT_SUFFIX, REPORT_HTM_SUFFIX, REPORT_PDF_SUFFIX):
            if pdf and suffix == REPORT_SUFFIX and target.name == suggested_name:
                return target.with_suffix(wanted)
            return target
        return target.with_name(target.name + wanted)

    def export_report_dialog(self) -> bool:
        """Ask for an HTML or PDF file and write the report of the open project to it.

        The report is rendered from the project file as saved (analyses are stored when they
        finish, so the file matches the window). Edits that are not saved yet (mold top,
        parting plane) would be missing from it, so with unsaved changes the user is asked
        first: save and export, export the saved version, or cancel (see
        :meth:`_ask_export_with_unsaved_changes`). Saving runs as a background job and the
        export starts once it has succeeded (``then`` of :meth:`save_current_project`);
        when the save fails, its error dialog shows and nothing is exported. The file is
        asked for after that question, so a cancelled file dialog saves nothing. The format
        follows the suffix of the chosen name, or the selected filter when the name has
        none. Returns whether the export job (or the save before it) started.
        """
        path = self._project_path
        if path is None or self._loaded_project is None or self.is_busy:
            return False
        save_first = False
        if self._modified:
            answer = self._ask_export_with_unsaved_changes(path)
            if answer is None:
                return False
            save_first = answer
        suggested = path.with_suffix(REPORT_SUFFIX)
        output = self._ask_save_path(
            self.tr("Export report"),
            suggested,
            self.report_file_filters(),
            lambda chosen, selected_filter: self.report_output_path(
                chosen, selected_filter, suggested.name
            ),
        )
        if output is None:
            return False
        if save_first:
            return self.save_current_project(then=partial(self.export_report, output))
        return self.export_report(output)

    def _ask_export_with_unsaved_changes(self, path: Path) -> bool | None:
        """Ask what to do with the unsaved changes of ``path`` before a report export.

        Returns ``True`` to save and export, ``False`` to export the saved version, ``None``
        to cancel.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("Unsaved changes"))
        box.setText(
            self.tr(
                "The project {name} has unsaved changes that the report would not show. "
                "Save them before exporting?"
            ).format(name=path.name)
        )
        save_button = box.addButton(self.tr("Save and export"), QMessageBox.ButtonRole.AcceptRole)
        saved_button = box.addButton(
            self.tr("Export saved version"), QMessageBox.ButtonRole.ActionRole
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setEscapeButton(cancel_button)
        box.setDefaultButton(save_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_button:
            return True
        if clicked is saved_button:
            return False
        return None

    def _ask_save_path(
        self,
        title: str,
        start: Path,
        filters: list[str],
        finalize: Callable[[Path, str], Path],
    ) -> Path | None:
        """Ask for a file to write and return the path that will really be written.

        This is the one save dialog of the window (new project, report and STEP export).
        ``finalize(chosen, selected_filter)`` turns the name the dialog returned into the
        final path, adding a suffix when the name has none. Returns ``None`` when the dialog
        is cancelled or the user declines to replace an existing file that the added suffix
        led to (see :meth:`_confirm_added_suffix_overwrite`).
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
        here; a name that was not changed needs no second question.
        """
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
        """Write the report of the open project to ``output`` in a background job.

        The format follows the suffix of ``output`` (``.pdf`` is PDF, anything else HTML).
        The file dialog has already confirmed overwriting an existing file. Errors are shown
        in a message box. Returns whether the job started: ``False`` without a project or
        while another job runs.
        """
        path = self._project_path
        held = self._loaded_project
        if path is None or held is None or self.is_busy:
            return False
        if report_format(output) == "pdf":
            return self._start_job(
                JOB_EXPORT_REPORT,
                partial(background_jobs.render_report_pdf_source, path, held, output),
                on_success=self._write_report_pdf,
                on_failure=partial(self._show_export_error, output),
            )
        return self._start_job(
            JOB_EXPORT_REPORT,
            partial(background_jobs.export_report, path, held, output),
            on_success=self._on_report_written,
            on_failure=partial(self._show_export_error, output),
        )

    def _write_report_pdf(self, result: object) -> None:
        """Convert the report HTML from the background job to a PDF, on the GUI thread.

        The job (a QThread) only reads the project and renders the HTML, which needs no Qt.
        The PDF itself is written here, not in the thread: the Qt documentation states that
        all functions of QTextDocument and QPainter are reentrant
        (https://doc.qt.io/qt-6/qtextdocument.html, https://doc.qt.io/qt-6/qpainter.html),
        but the pages of QPdfWriter and QPagedPaintDevice
        (https://doc.qt.io/qt-6/qpdfwriter.html) say nothing about threads, and the font
        database behind the text layout belongs to the GUI application. Without a documented
        guarantee the PDF is made on the GUI thread (a short, bounded step after the slow
        project read).
        """
        assert isinstance(result, tuple)
        output, html = result
        assert isinstance(output, Path)
        assert isinstance(html, str)
        try:
            from mrfoundry.app.report_pdf import html_to_pdf_bytes

            write_report_bytes(output, html_to_pdf_bytes(html))
        except Exception as error:
            # The thread's part succeeded, the job as a whole did not: job_finished says so.
            self._job_handler_failed = True
            self._show_export_error(output, error)
            return
        self._on_report_written(output)

    def step_file_filters(self) -> list[str]:
        """Return the file dialog filters of exported STEP files: AP214 (the default), AP242."""
        return [
            self.tr("STEP AP214 (*.step *.STEP *.stp *.STP)"),
            self.tr("STEP AP242 (*.step *.STEP *.stp *.STP)"),
        ]

    def step_schema_for_filter(self, selected_filter: str) -> StepSchema:
        """Return the STEP schema of the selected file dialog filter (AP214 when unknown)."""
        return "AP242" if selected_filter == self.step_file_filters()[1] else "AP214"

    @property
    def has_step_solid(self) -> bool:
        """Whether the open project holds a STEP solid in its ``cad/`` folder."""
        loaded = self._loaded_project
        return loaded is not None and any(
            PurePosixPath(name).suffix.lower() in STEP_SUFFIXES for name in loaded.cad_files
        )

    def export_step_dialog(self) -> bool:
        """Ask for a STEP file and write the solid of the open project to it.

        Returns whether the export job started: ``False`` without a solid, when the dialog
        is cancelled or while another job runs.
        """
        path = self._project_path
        if path is None or not self.has_step_solid or self.is_busy:
            return False
        schemas: list[StepSchema] = []

        def finalize(chosen: Path, selected_filter: str) -> Path:
            schemas.append(self.step_schema_for_filter(selected_filter))
            return self.step_output_path(chosen)

        output = self._ask_save_path(
            self.tr("Export STEP"),
            self.step_suggested_path(path),
            self.step_file_filters(),
            finalize,
        )
        return output is not None and self.export_step(output, schemas[-1])

    @staticmethod
    def step_suggested_path(project: Path) -> Path:
        """Return the suggested STEP file for ``project``: ``<project>-export.step``."""
        return project.with_name(project.stem + STEP_EXPORT_NAME_SUFFIX + STEP_EXPORT_SUFFIX)

    @staticmethod
    def step_output_path(target: Path) -> Path:
        """Return ``target`` with ``.step`` added unless it has one of the STEP suffixes."""
        if target.suffix.lower() in STEP_SUFFIXES:
            return target
        return target.with_name(target.name + STEP_EXPORT_SUFFIX)

    def export_step(self, output: Path, schema: StepSchema = "AP214") -> bool:
        """Write the solid of the open project to the STEP file ``output`` in a background job.

        This is ``mrf export-step`` with ``schema`` (``"AP214"`` or ``"AP242"``): the solid is
        read from the project file as saved, checked and written. The suffix ``.step`` is
        added when ``output`` has none of the STEP suffixes. The file dialog has already
        confirmed overwriting an existing file. Errors are shown in a message box; so is a
        project file replaced by another program after it was loaded (nothing is written).
        Returns whether the job started: ``False`` without a solid or while another job runs.
        """
        path = self._project_path
        held = self._loaded_project
        if path is None or held is None or not self.has_step_solid or self.is_busy:
            return False
        output = self.step_output_path(output)
        return self._start_job(
            JOB_EXPORT_STEP,
            partial(background_jobs.export_step, path, held, output, schema),
            on_success=self._on_step_written,
            on_failure=partial(self._show_step_export_error, output),
        )

    def _on_step_written(self, output: object) -> None:
        assert isinstance(output, Path)
        self._job_done_message = self.tr("STEP file written: {file}").format(file=output.name)

    def _show_step_export_error(self, output: Path, error: BaseException) -> None:
        log_error(_log, f"STEP file {output.name}", error)
        QMessageBox.warning(
            self,
            self.tr("Cannot export STEP"),
            self.tr("The STEP file {name} could not be written:\n{reason}").format(
                name=output.name, reason=describe_error(error)
            ),
        )

    def _on_report_written(self, output: object) -> None:
        assert isinstance(output, Path)
        self._job_done_message = self.tr("Report written: {file}").format(file=output.name)

    def _show_export_error(self, output: Path, error: BaseException) -> None:
        log_error(_log, f"report {output.name}", error)
        show_error_dialog(
            self,
            self.tr("Cannot export report"),
            self.tr("The report {name} could not be written:\n{reason}").format(
                name=output.name, reason=describe_error(error)
            ),
            error,
        )

    def _set_project(self, path: Path | None, loaded: LoadedProject | None) -> None:
        self._project_path = path
        self._loaded_project = loaded
        self._modified = False
        self.project_panel.set_project(loaded.project if loaded is not None else None, path)
        self.project_panel.setVisible(loaded is not None)
        self.parting_plane_panel.setVisible(loaded is not None)
        self.setWindowTitle(self.window_title())
        self._update_actions()

    def _show_import(self, result: ImportResult) -> None:
        self.show_surface(result.mesh)
        self._import_result = result
        self.model_panel.set_result(result)
        self.model_panel.show()
        self._update_actions()
        self._show_mold_top(turn_view=True)
        self._show_parting_plane()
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
            color=_DEMO_COLOR,
            show_edges=False,
            smooth_shading=True,
            split_sharp_edges=True,
        )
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
        loaded = self._loaded_project
        initial = AUTOMATIC if loaded is None else last_resolution(loaded.provenance)
        dialog = AnalysisResolutionDialog(self, initial, self.decimal_point())
        if dialog.exec() != AnalysisResolutionDialog.DialogCode.Accepted:
            return None
        return dialog.resolution

    def _analyze_with_chosen_resolution(self) -> None:
        resolution = self._ask_analysis_resolution()
        if resolution is not None:
            self.start_analysis(resolution)

    def start_analysis(self, resolution: AnalysisResolution = AUTOMATIC) -> bool:
        """Start the distance-field analysis of the shown model in a background thread.

        ``resolution`` is the technologist's choice (the Analyze action asks for it): the
        default is automatic spacing; a given thinnest wall or an explicit spacing is passed
        to the same workflow call as ``mrf analyze --thinnest-wall-mm`` / ``--spacing-mm``.

        With a project open, ``mrfoundry.workflow.run_distance_analysis`` (as ``mrf
        analyze``) analyzes the project's casting model and stores the entry and the
        distance field in the project. Without a project,
        ``mrfoundry.workflow.analyze_casting_model`` analyzes the shown surface mesh and
        nothing is stored. :attr:`analysis_finished` is
        emitted at the end. Returns ``False`` when a background job is already running.

        The project analysis reads and writes the project file, so unsaved changes of the
        project are saved first (:meth:`save_current_project`), and the analysis starts when
        the save has succeeded; when it fails, no analysis starts.
        """
        self.parting_plane_panel.commit_pending_input()
        if self.is_busy or self._surface_mesh is None:
            return False
        if self._modified:
            return self.save_current_project(then=partial(self.start_analysis, resolution))
        job: Job
        if self._project_path is not None:
            job = partial(analyze_project, self._project_path, self._reader_registry, resolution)
            first_stage = STAGE_MODEL_IMPORT
        else:
            job = partial(analyze_model, self._surface_mesh, resolution)
            first_stage = STAGE_GRID_GENERATION
        self._analysis_failed = False
        return self._start_job(
            JOB_ANALYSIS,
            job,
            on_success=self._on_analysis_succeeded,
            on_failure=partial(
                self._on_analysis_failed, automatic_spacing=resolution.spacing_mm is None
            ),
            first_stage=first_stage,
        )

    # -- hot spots and feeding zones ---------------------------------------------------

    @property
    def zone_markers(self) -> ZoneMarkerView | None:
        """The hot spot markers in the 3D view, or ``None`` when there are none."""
        return self._zone_markers

    def _update_hot_spot_action(self) -> None:
        shown = self._shown is not None and self._surface_mesh is not None
        self.find_hot_spots_action.setEnabled(shown and not self.is_busy)
        self.feeding_zone_panel.set_busy(self.is_busy)

    def find_hot_spots(self) -> bool:
        """Find the hot spots and feeding zones of the shown analysis, in the background.

        Asks first when the indicative cost of the step is large
        (:func:`~mrfoundry.app.hot_spot_cost.hot_spot_step_cost`). Nothing is stored.
        Returns ``False`` when there is nothing to do, a job runs or the user declines.
        """
        shown, mesh = self._shown, self._surface_mesh
        if self.is_busy or shown is None or mesh is None:
            return False
        cost = hot_spot_step_cost(shown.inside_count)
        if cost.warn:
            panel = self.feeding_zone_panel
            answer = QMessageBox.question(
                self,
                panel.cost_warning_title(),
                panel.cost_warning_text(cost),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        return self._start_job(
            JOB_HOT_SPOTS,
            partial(analyze_shown_feeding_zones, shown, mesh, None),
            on_success=partial(self._on_hot_spots_succeeded, shown),
            on_failure=self._on_hot_spots_failed,
            first_stage=STAGE_HOT_SPOTS,
        )

    def _on_hot_spots_succeeded(self, shown: ShownAnalysis, result: object) -> None:
        if shown is not self._shown or not isinstance(result, FeedingZoneAnalysis):
            return
        self.feeding_zone_panel.set_analysis(result)
        self.feeding_zone_panel.show()
        if self._zone_markers is not None:
            self._zone_markers.clear()
            self._zone_markers = None
        if self.plotter is not None:
            self._zone_markers = ZoneMarkerView(self.plotter)
            self._zone_markers.show(
                hot_spot_markers(result), visible=self.feeding_zone_panel.markers_visible
            )

    def _on_hot_spots_failed(self, error: BaseException) -> None:
        log_error(_log, "finding hot spots", error)
        show_error_dialog(
            self,
            self.tr("Hot spots failed"),
            self.tr("The hot spots could not be found:\n{reason}").format(
                reason=describe_error(error)
            ),
            error,
        )

    def check_hot_spot_convergence(self) -> bool:
        """Compare the hot spots of the zones shown with those at h/2, in the background.

        Asks first when the indicative cost of finding the hot spots at h/2 is large; the
        voxel count at h/2 is estimated from the count at h
        (:func:`~mrfoundry.app.feeding_zone_panel.convergence_voxel_estimate`). Nothing is
        stored. Returns ``False`` when there are no zones, a job runs or the user declines.
        """
        shown, mesh = self._shown, self._surface_mesh
        analysis = self.feeding_zone_panel.analysis
        if self.is_busy or shown is None or mesh is None or analysis is None:
            return False
        panel = self.feeding_zone_panel
        coarse_voxels = shown.inside_count
        cost = hot_spot_step_cost(convergence_voxel_estimate(coarse_voxels))
        if cost.warn:
            answer = QMessageBox.question(
                self,
                panel.convergence_cost_title(),
                panel.convergence_cost_text(cost, coarse_voxels),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        return self._start_job(
            JOB_HOT_SPOT_CONVERGENCE,
            partial(run_hot_spot_convergence, shown, mesh, analysis.requested_min_prominence_m),
            on_success=partial(self._on_convergence_succeeded, shown, analysis),
            on_failure=self._on_convergence_failed,
            first_stage=STAGE_HOT_SPOT_CONVERGENCE,
        )

    def _extras_are_current(self, shown: ShownAnalysis, analysis: FeedingZoneAnalysis) -> bool:
        """Whether a result computed for ``shown`` and ``analysis`` still fits the panel."""
        return shown is self._shown and analysis is self.feeding_zone_panel.analysis

    def _on_convergence_succeeded(
        self, shown: ShownAnalysis, analysis: FeedingZoneAnalysis, result: object
    ) -> None:
        if not self._extras_are_current(shown, analysis):
            return
        if isinstance(result, HotSpotConvergence):
            self.feeding_zone_panel.set_convergence(result)

    def _on_convergence_failed(self, error: BaseException) -> None:
        log_error(_log, "checking the convergence of the hot spots", error)
        show_error_dialog(
            self,
            self.tr("Convergence check failed"),
            self.tr("The convergence of the hot spots could not be checked:\n{reason}").format(
                reason=describe_error(error)
            ),
            error,
        )

    def find_feeding_routes(self) -> bool:
        """Find the feeding routes for the riser zones selected in the panel, in the background.

        There is no default riser zone. Nothing is stored. Returns ``False`` when no zone is
        selected or a job runs.
        """
        shown = self._shown
        analysis = self.feeding_zone_panel.analysis
        risers = self.feeding_zone_panel.selected_zones
        if self.is_busy or shown is None or analysis is None or not risers:
            return False
        return self._start_job(
            JOB_FEEDING_ROUTES,
            partial(run_feeding_routes, analysis.hot_spots, risers),
            on_success=partial(self._on_routes_succeeded, shown, analysis),
            on_failure=self._on_routes_failed,
            first_stage=STAGE_FEEDING_ROUTES,
        )

    def _on_routes_succeeded(
        self, shown: ShownAnalysis, analysis: FeedingZoneAnalysis, result: object
    ) -> None:
        if not self._extras_are_current(shown, analysis):
            return
        if isinstance(result, FeedingAnalysis):
            self.feeding_zone_panel.set_routes(result)

    def _on_routes_failed(self, error: BaseException) -> None:
        log_error(_log, "finding the feeding routes", error)
        show_error_dialog(
            self,
            self.tr("Feeding routes failed"),
            self.tr("The feeding routes could not be found:\n{reason}").format(
                reason=describe_error(error)
            ),
            error,
        )

    def _clear_feeding_zones(self) -> None:
        """Forget the zones and remove their markers (the analysis changes)."""
        if self._zone_markers is not None:
            self._zone_markers.clear()
            self._zone_markers = None
        self.feeding_zone_panel.set_analysis(None)
        self.feeding_zone_panel.hide()

    def _on_zone_selected(self, zone: int) -> None:
        if self._zone_markers is not None:
            self._zone_markers.highlight(zone if zone != NO_ZONE else None)

    def _on_markers_visible(self, visible: bool) -> None:
        if self._zone_markers is not None:
            self._zone_markers.set_visible(visible)

    # -- background jobs ---------------------------------------------------------------

    def _start_job(
        self,
        kind: str,
        job: Job,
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
        then the actions are enabled again and :attr:`job_finished` is emitted.
        """
        if self.is_busy:
            return False
        worker = JobWorker(job)
        # Bound methods of the window: the signals come from the worker thread and must be
        # queued to the GUI thread.
        worker.stage_changed.connect(self._on_job_stage)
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
        self._update_actions()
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
        self.statusBar().showMessage(self.status_text())

    def _on_job_succeeded(self, result: object) -> None:
        if not self._job_is_current():
            return
        self._job_status_kind = None
        handler, self._job_success_handler = self._job_success_handler, None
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
        self._job_status_kind = None
        handler, self._job_failure_handler = self._job_failure_handler, None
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
        self._job_status_kind = None
        self._job_stage = None
        self._job_success_handler = None
        self._job_failure_handler = None
        message, self._job_done_message = self._job_done_message, None
        self._update_actions()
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

    # -- analysis results --------------------------------------------------------------

    def _on_analysis_succeeded(self, result: object) -> None:
        if isinstance(result, ProjectAnalysis):
            shown = ShownAnalysis.from_record(result.run.record, result.run.analysis.field)
            self._show_analysis(shown, stored=False)
            self._refresh_project(result.loaded)
        elif isinstance(result, CastingModelAnalysis):
            self._show_analysis(ShownAnalysis.from_model_analysis(result), stored=False)

    def show_stored_analysis(self, index: int) -> bool:
        """Show the stored analysis ``index`` of the open project, read from its results file.

        Nothing is recomputed: the numbers come from the stored entry and the field from
        ``mrfoundry.workflow.load_distance_field``. Returns ``False`` (after a dialog) when
        the entry has no readable distance field, and while a background job is running.
        """
        loaded = self._loaded_project
        if loaded is None or self.is_busy:
            return False
        if not 0 <= index < len(loaded.project.analyses):
            return False
        record = loaded.project.analyses[index]
        if record.results_file is None:
            QMessageBox.information(
                self,
                self.tr("No distance field"),
                self.tr("This analysis was stored without its distance field."),
            )
            return False
        try:
            field = load_distance_field(loaded, record)
        except (OSError, ValueError, KeyError, EOFError, BadZipFile) as error:
            log_error(_log, "reading the stored distance field", error)
            show_error_dialog(
                self,
                self.tr("Cannot show analysis"),
                self.tr("The stored distance field could not be read:\n{reason}").format(
                    reason=describe_error(error)
                ),
                error,
            )
            return False
        self._show_analysis(ShownAnalysis.from_record(record, field), stored=True)
        self.project_panel.select(index, notify=False)
        return True

    def _show_analysis(self, shown: ShownAnalysis, *, stored: bool) -> None:
        self._analysis_failed = False
        self._clear_feeding_zones()
        self._shown = shown
        self._shown_is_stored = stored
        newly_shown = self.field_panel.isHidden()
        self.field_panel.set_result(shown)
        self.field_panel.show()
        if newly_shown:
            self._fit_field_panel_height()
        self._show_slice()
        self._update_hot_spot_action()
        self.statusBar().showMessage(self.status_text())

    def _fit_field_panel_height(self) -> None:
        """Give the field panel the height of its wrapped lines; the model panel gives way.

        Both panels are resized together: the dock layout keeps their sum and splits it as
        asked (a scroll bar still reaches what does not fit in a low window).
        """
        field_height = self.field_panel.sizeHint().height()
        if self.model_panel.isHidden() or self.dockWidgetArea(
            self.model_panel
        ) != self.dockWidgetArea(self.field_panel):
            self.resizeDocks([self.field_panel], [field_height], Qt.Orientation.Vertical)
            return
        total = self.model_panel.height() + self.field_panel.height()
        self.resizeDocks(
            [self.model_panel, self.field_panel],
            [max(total - field_height, 0), field_height],
            Qt.Orientation.Vertical,
        )

    def _on_analysis_failed(self, error: BaseException, *, automatic_spacing: bool) -> None:
        log_error(_log, "analysis", error)
        self._analysis_failed = True
        self.statusBar().showMessage(self.status_text())
        if isinstance(error, AnalysisTooLargeToStoreError):
            size_text, limit_text = (
                localize_number(text, self.decimal_point())
                for text in format_megabytes(error.size_bytes, error.limit_bytes)
            )
            QMessageBox.warning(
                self,
                self.tr("Analysis could not be stored"),
                self.tr(
                    "The analysis finished, but its result is too large to store in the "
                    "project file: the project would hold {size} MB, over the limit of "
                    "{limit} MB. The project file is unchanged and the result is lost.\n"
                    "Run the analysis again with a coarser analysis resolution (a larger "
                    "voxel spacing)."
                ).format(size=size_text, limit=limit_text),
            )
            return
        show_error_dialog(
            self,
            self.tr("Analysis failed"),
            self.tr("The distance field could not be computed:\n{reason}").format(
                reason=describe_error(error, automatic_spacing=automatic_spacing)
            ),
            error,
        )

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
        self.export_report_action.setEnabled(idle and self._loaded_project is not None)
        self.export_step_action.setEnabled(idle and self.has_step_solid)
        self.project_panel.analyses_list.setEnabled(idle)
        has_model = self._loaded_project is not None and (
            self._loaded_project.project.casting_model is not None
        )
        orientation = self.mold_orientation
        current = orientation.axis if orientation is not None else None
        for axis, action in self.mold_top_actions.items():
            action.setEnabled(idle and has_model)
            action.setChecked(axis == current)
            action.setToolTip(
                action.text() if has_model else self.tr("Open a project to choose the mold top.")
            )
        plane = self.parting_plane
        self.parting_plane_panel.set_state(
            self.parting_plane_range_m(),
            plane.offset_m if plane is not None else None,
            has_orientation=orientation is not None,
            editable=idle,
        )

    def _on_slice_changed(self, _axis: int, _index: int) -> None:
        self._show_slice()

    def _clear_field(self) -> None:
        self._analysis_failed = False
        self._clear_feeding_zones()
        self._shown = None
        self._shown_is_stored = False
        self.project_panel.select(None, notify=False)
        self._remove_slice()
        self.field_panel.set_result(None)
        self.field_panel.hide()
        self._update_hot_spot_action()

    def _remove_slice(self) -> None:
        if self.plotter is None:
            return
        if self._slice_actor is not None:
            self.plotter.remove_actor(self._slice_actor, render=False)
            self._slice_actor = None
        for label in self._legend_label_actors:
            self.plotter.renderer.remove_actor(label, render=False)
        self._legend_label_actors = []
        for title in list(self.plotter.scalar_bars.keys()):
            self.plotter.remove_scalar_bar(title, render=False)

    def _show_slice(self) -> None:
        """Draw the slice chosen in the field panel, with a color legend in millimeters."""
        result = self._shown
        if result is None or self.plotter is None:
            return
        self._remove_slice()
        image = distance_slice(result.field, self.field_panel.axis, self.field_panel.index)
        max_mm = result.max_distance_m * _MM_PER_M
        self._slice_actor = self.plotter.add_mesh(
            image,
            scalars=DISTANCE_MM_ARRAY,
            cmap=_FIELD_COLORMAP,
            clim=(0.0, max_mm) if max_mm > 0.0 else None,
            nan_opacity=0.0,
            lighting=False,
            render=False,
            reset_camera=False,
            scalar_bar_args={
                "title": self.legend_title(),
                "n_labels": LEGEND_LABEL_COUNT,
                "fmt": LEGEND_LABEL_FORMAT,
                "vertical": False,
                "position_x": LEGEND_POSITION[0],
                "position_y": LEGEND_POSITION[1],
                "width": LEGEND_SIZE[0],
                "height": LEGEND_SIZE[1],
            },
        )
        self._add_legend_labels()
        if self._model_actor is not None:
            self._model_actor.prop.opacity = _MODEL_OPACITY_WITH_FIELD
        self.plotter.render()

    def _add_legend_labels(self) -> None:
        """Label the legend's ticks with the decimal separator of the UI language.

        VTK would print them with a dot (its label format is printf-style), so its own
        tick labels are replaced by text actors with the same values and rounding.
        """
        if self.plotter is None:
            return
        for label in self._legend_label_actors:
            self.plotter.renderer.remove_actor(label, render=False)
        self._legend_label_actors = []
        # The label sizes are measured in the render window, which only learns the size
        # of the widget at its first render or resize: give it the current one. A view
        # that is not shown has no size yet; it gets all labels and is refitted when it
        # is shown (a resize event).
        counts: tuple[int, ...] = (LEGEND_LABEL_COUNT,)
        render_window = self.plotter.render_window
        if render_window is not None and self.plotter.isVisible() and not self._closed:
            counts = LEGEND_LABEL_COUNTS
            ratio = self.plotter.devicePixelRatioF()
            size = (round(self.plotter.width() * ratio), round(self.plotter.height() * ratio))
            if tuple(render_window.GetSize()) != size:
                render_window.SetSize(*size)
        for bar in self.plotter.scalar_bars.values():
            low, high = bar.GetLookupTable().GetRange()
            # In a narrow view fewer ticks are labeled, so the labels never touch.
            labels = legend_tick_actors_fitted(
                bar,
                low,
                high,
                LEGEND_LABEL_FORMAT,
                self.decimal_point(),
                LEGEND_POSITION,
                LEGEND_SIZE,
                self.plotter.renderer,
                counts,
            )
            for label in labels:
                self.plotter.renderer.add_actor(
                    label, reset_camera=False, pickable=False, render=False
                )
                self._legend_label_actors.append(label)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Refit the legend labels once the 3D view has been resized."""
        if (
            watched is self.plotter
            and event.type() == QEvent.Type.Resize
            and self._legend_label_actors
            and not self._legend_refit_pending
        ):
            self._legend_refit_pending = True
            # After the view has handled the resize itself, so the render window has its
            # new size; several resize events in a row cost one refit.
            QTimer.singleShot(0, self._refit_legend_labels)
        return super().eventFilter(watched, event)

    def _refit_legend_labels(self) -> None:
        self._legend_refit_pending = False
        if self._closed or self.plotter is None or not self._legend_label_actors:
            return
        self._add_legend_labels()
        self.plotter.render()

    def shown_legend_labels(self) -> list[str]:
        """Return the tick labels drawn on the color legend (empty without a legend)."""
        return [str(label.GetInput()) for label in self._legend_label_actors]

    def shown_legend_title(self) -> str | None:
        """Return the title drawn on the color legend, or ``None`` without a legend."""
        if self.plotter is None:
            return None
        bars = list(self.plotter.scalar_bars.values())
        return str(bars[0].GetTitle()) if bars else None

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
        self._closed = True
        self._job_success_handler = None
        self._job_failure_handler = None
        self._after_save = None
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
