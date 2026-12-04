"""Main window: menu, tool bar, 3D view, model and distance-field panels and status bar.

Casting models (STL, STEP) are opened through ``mrfoundry.workflow.import_casting_model``
with the reader registry of :mod:`mrfoundry.app.model_readers` (ADR 0008); the window keeps
the imported :class:`~mrfoundry.geometry.SurfaceMesh` and analyzes it.
"""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final

import pyvista as pv
from PySide6.QtCore import QEvent, QSettings, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent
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

from mrfoundry.app.field_analysis import (
    DISTANCE_MM_ARRAY,
    AnalysisStage,
    AnalysisWorker,
    FieldAnalysisResult,
    distance_slice,
    polydata_from_surface_mesh,
    surface_mesh_from_polydata,
)
from mrfoundry.app.field_panel import FieldPanel, format_mm
from mrfoundry.app.languages import (
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    LanguageSwitcher,
    save_language,
)
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION
from mrfoundry.core.units import m_to_mm
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.workflow import ImportResult, import_casting_model

APP_NAME = "mrFOUNDRY Cast Design"
"""Product name; not translated."""

STL_UNITS: tuple[str, ...] = ("mm", "cm", "m")
"""Length units offered for STL files, in the order of :meth:`MainWindow.stl_unit_names`.
STL files carry no unit, so the user states it when opening one; the first, millimeters,
is preselected."""

# Demo solid shown at startup (pure display geometry, in meters).
_DEMO_BOX_SIZE_M = (0.12, 0.08, 0.04)
_DEMO_CYLINDER_RADIUS_M = 0.02
_DEMO_CYLINDER_HEIGHT_M = 0.05
_DEMO_CYLINDER_RESOLUTION = 64
_DEMO_COLOR = "lightsteelblue"
_DEFAULT_WINDOW_SIZE_PX = (1024, 720)

# Distance-field display.
_MM_PER_M = m_to_mm(1.0)
_MODEL_OPACITY_WITH_FIELD = 0.25
_FIELD_COLORMAP: Final = "viridis"
_LEGEND_LABEL_COUNT = 5
_LEGEND_LABEL_FORMAT = "%.1f"
# Horizontal legend along the bottom of the 3D view, in fractions of the view size.
_LEGEND_POSITION = (0.25, 0.04)
_LEGEND_SIZE = (0.5, 0.07)
_PROGRESS_BAR_WIDTH_PX = 160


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
        self._reader_registry: ReaderRegistry | None = None
        self._model_actor: pv.Actor | None = None
        self._slice_actor: pv.Actor | None = None
        self._field_result: FieldAnalysisResult | None = None
        self._worker: AnalysisWorker | None = None
        self._analysis_stage: AnalysisStage | None = None

        self.model_panel = ModelPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.model_panel)
        self.model_panel.hide()
        self.field_panel = FieldPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.field_panel)
        self.field_panel.hide()
        self.field_panel.slice_changed.connect(self._on_slice_changed)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 0)  # busy indicator: the stages report no fraction
        self.progress_bar.setMaximumWidth(_PROGRESS_BAR_WIDTH_PX)
        self.progress_bar.hide()
        self.statusBar().addPermanentWidget(self.progress_bar)

        self.plotter: QtInteractor | None = None
        self.view_unavailable_label: QLabel | None = None
        if view_3d:
            self.plotter = QtInteractor(self)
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
        self.open_model_action = QAction(self)
        self.open_model_action.triggered.connect(self.open_model_dialog)
        self.file_menu.addAction(self.open_model_action)
        self.file_menu.addSeparator()
        self.quit_action = QAction(self)
        self.quit_action.triggered.connect(self.close)
        self.file_menu.addAction(self.quit_action)

        self.analysis_menu = menu_bar.addMenu("")
        self.analyze_action = QAction(self)
        self.analyze_action.triggered.connect(self.start_analysis)
        self.analysis_menu.addAction(self.analyze_action)
        self.tool_bar = QToolBar(self)
        self.tool_bar.setObjectName("mainToolBar")
        self.tool_bar.setMovable(False)
        self.tool_bar.addAction(self.analyze_action)
        self.addToolBar(self.tool_bar)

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

        self.resize(*_DEFAULT_WINDOW_SIZE_PX)
        self.retranslate_ui()

    # -- language ----------------------------------------------------------------------

    def set_language(self, language: str) -> None:
        """Switch the UI language at runtime and remember the choice."""
        self._switcher.set_language(language)
        save_language(self._settings, language)
        self.language_actions[language].setChecked(True)
        # Qt also posts a LanguageChange event; retranslate now so the switch is immediate.
        self.retranslate_ui()
        self.model_panel.retranslate_ui()
        self.field_panel.retranslate_ui()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(APP_NAME)
        self.file_menu.setTitle(self.tr("&File"))
        self.open_model_action.setText(self.tr("&Open model..."))
        self.open_model_action.setStatusTip(self.tr("Open a casting model in STL or STEP format"))
        self.quit_action.setText(self.tr("&Quit"))
        self.analysis_menu.setTitle(self.tr("A&nalysis"))
        self.analyze_action.setText(self.tr("&Analyze"))
        self.analyze_action.setStatusTip(
            self.tr("Generate a voxel grid of the casting model and compute its distance field")
        )
        self.tool_bar.setWindowTitle(self.tr("Tool bar"))
        self.language_menu.setTitle(self.tr("&Language"))
        self.help_menu.setTitle(self.tr("&Help"))
        self.about_action.setText(self.tr("&About"))
        if self.view_unavailable_label is not None:
            self.view_unavailable_label.setText(self.view_unavailable_text())
        self.statusBar().showMessage(self.status_text())
        if self._field_result is not None:
            # The legend title is drawn in the 3D scene; redraw it in the new language.
            self._show_slice()

    def status_text(self) -> str:
        """Return the status bar message for the current state."""
        if self._analysis_stage == AnalysisStage.GENERATING_GRID:
            return self.tr("Analyzing: generating the voxel grid...")
        if self._analysis_stage == AnalysisStage.COMPUTING_FIELD:
            return self.tr("Analyzing: computing the distance field...")
        if self._field_result is not None:
            generated = self._field_result.generated
            if self.plotter is None:
                return self.tr(
                    "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}. "
                    "The 3D view is not available, so no slice is shown."
                ).format(
                    spacing=format_mm(generated.grid.max_spacing_m), count=len(generated.warnings)
                )
            return self.tr(
                "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
            ).format(spacing=format_mm(generated.grid.max_spacing_m), count=len(generated.warnings))
        result = self._import_result
        if result is None:
            return self.tr("Ready. Showing a demo solid.")
        if result.warnings:
            return self.tr(
                "Casting model: {name}. Import warnings: {count}, see the Casting model panel."
            ).format(name=result.source_path.name, count=len(result.warnings))
        return self.tr("Casting model: {name}").format(name=result.source_path.name)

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
        return self.tr(
            "{app}, version {version}.\n\n"
            "Design of risers and gating systems for castings, "
            "with a source for every number."
        ).format(app=APP_NAME, version=app_version())

    def show_about(self) -> None:
        """Show the About dialog."""
        QMessageBox.about(self, self.about_title(), self.about_text())

    def open_model_dialog(self) -> None:
        """Ask for a casting model file (and the unit of an STL file), then import it."""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Open model"), "", ";;".join(self.model_file_filters())
        )
        if not path:
            return
        model = Path(path)
        try:
            reader = self.reader_registry.reader_for(model)
        except ModelImportError as error:
            self._show_import_error(model, error)
            return
        unit = None
        if not reader.declares_units:
            unit = self.ask_stl_unit(model.name)
            if unit is None:
                return
        self.load_model(model, unit)

    def model_file_filters(self) -> list[str]:
        """Return the file dialog filters: all casting models first, then each format."""
        return [
            self.tr("Casting models (*.stl *.STL *.step *.STEP *.stp *.STP)"),
            self.tr("STL files (*.stl *.STL)"),
            self.tr("STEP files (*.step *.STEP *.stp *.STP)"),
        ]

    def stl_unit_names(self) -> list[str]:
        """Return the names of the units in :data:`STL_UNITS`, in the same order."""
        return [self.tr("millimeters (mm)"), self.tr("centimeters (cm)"), self.tr("meters (m)")]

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
        """The readers of the model import (STL and STEP), built on first use."""
        if self._reader_registry is None:
            self._reader_registry = build_reader_registry()
        return self._reader_registry

    @property
    def import_result(self) -> ImportResult | None:
        """The last imported casting model, or ``None`` while the demo solid is shown."""
        return self._import_result

    @property
    def surface_mesh(self) -> SurfaceMesh | None:
        """The surface mesh that :meth:`start_analysis` analyzes."""
        return self._surface_mesh

    def load_model(self, path: Path, source_unit: str | None = None) -> bool:
        """Import the casting model at ``path`` and show it.

        The file goes through ``mrfoundry.workflow.import_casting_model``, the same import as
        the ``mrf`` CLI: STL needs ``source_unit``, STEP declares its own unit. Import
        warnings are listed in the Casting model panel and counted in the status bar.

        When the file cannot be imported, a warning dialog tells the user, the view keeps
        its current content and ``False`` is returned. Nothing is loaded while an analysis
        is running.
        """
        if self.is_analysis_running:
            return False
        try:
            result = import_casting_model(path, source_unit, registry=self.reader_registry)
        except (OSError, ModelImportError) as error:
            self._show_import_error(path, error)
            return False
        self.show_surface(result.mesh)
        self._import_result = result
        self.model_panel.set_result(result)
        self.model_panel.show()
        self.statusBar().showMessage(self.status_text())
        return True

    def _show_import_error(self, path: Path, error: Exception) -> None:
        QMessageBox.warning(
            self,
            self.tr("Cannot open model"),
            self.tr("The file {name} could not be opened as a casting model:\n{reason}").format(
                name=path.name, reason=error
            ),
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
    def is_analysis_running(self) -> bool:
        """Whether a background analysis is in progress."""
        return self._worker is not None

    @property
    def field_result(self) -> FieldAnalysisResult | None:
        """The distance field of the shown model, once computed."""
        return self._field_result

    @property
    def slice_actor(self) -> pv.Actor | None:
        """The actor of the shown distance-field slice, if any."""
        return self._slice_actor

    def start_analysis(self) -> bool:
        """Start computing the distance field of the shown model in a background thread.

        ``mrfoundry.mesh`` generates the voxel grid with automatic spacing and
        ``mrfoundry.analysis`` computes the field; :attr:`analysis_finished` is emitted
        at the end. Returns ``False`` when an analysis is already running.
        """
        if self.is_analysis_running or self._surface_mesh is None:
            return False
        worker = AnalysisWorker(self._surface_mesh)
        worker.stage_changed.connect(self._on_analysis_stage)
        worker.succeeded.connect(self._on_analysis_succeeded)
        worker.failed.connect(self._on_analysis_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._analysis_stage = AnalysisStage.GENERATING_GRID
        self.analyze_action.setEnabled(False)
        self.open_model_action.setEnabled(False)
        self.progress_bar.show()
        self.statusBar().showMessage(self.status_text())
        worker.start()
        return True

    def _on_analysis_stage(self, stage: int) -> None:
        if self._worker is None:
            return
        self._analysis_stage = AnalysisStage(stage)
        self.statusBar().showMessage(self.status_text())

    def _on_analysis_succeeded(self, result: FieldAnalysisResult) -> None:
        self._analysis_stage = None
        self._field_result = result
        self.field_panel.set_result(result)
        self.field_panel.show()
        self._show_slice()
        self.statusBar().showMessage(self.status_text())

    def _on_analysis_failed(self, reason: str) -> None:
        self._analysis_stage = None
        self.statusBar().showMessage(self.status_text())
        QMessageBox.warning(
            self,
            self.tr("Analysis failed"),
            self.tr("The distance field could not be computed:\n{reason}").format(reason=reason),
        )

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        self._analysis_stage = None
        self.analyze_action.setEnabled(True)
        self.open_model_action.setEnabled(True)
        self.progress_bar.hide()
        self.statusBar().showMessage(self.status_text())
        if worker is not None:
            worker.deleteLater()
        self.analysis_finished.emit(self._field_result is not None)

    def _on_slice_changed(self, _axis: int, _index: int) -> None:
        self._show_slice()

    def _clear_field(self) -> None:
        self._field_result = None
        self._remove_slice()
        self.field_panel.set_result(None)
        self.field_panel.hide()

    def _remove_slice(self) -> None:
        if self.plotter is None:
            return
        if self._slice_actor is not None:
            self.plotter.remove_actor(self._slice_actor, render=False)
            self._slice_actor = None
        for title in list(self.plotter.scalar_bars.keys()):
            self.plotter.remove_scalar_bar(title, render=False)

    def _show_slice(self) -> None:
        """Draw the slice chosen in the field panel, with a color legend in millimeters."""
        result = self._field_result
        if result is None or self.plotter is None:
            return
        self._remove_slice()
        image = distance_slice(result.field, self.field_panel.axis, self.field_panel.index)
        max_mm = result.field.max_m * _MM_PER_M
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
                "n_labels": _LEGEND_LABEL_COUNT,
                "fmt": _LEGEND_LABEL_FORMAT,
                "vertical": False,
                "position_x": _LEGEND_POSITION[0],
                "position_y": _LEGEND_POSITION[1],
                "width": _LEGEND_SIZE[0],
                "height": _LEGEND_SIZE[1],
            },
        )
        if self._model_actor is not None:
            self._model_actor.prop.opacity = _MODEL_OPACITY_WITH_FIELD
        self.plotter.render()

    def shown_legend_title(self) -> str | None:
        """Return the title drawn on the color legend, or ``None`` without a legend."""
        if self.plotter is None:
            return None
        bars = list(self.plotter.scalar_bars.values())
        return str(bars[0].GetTitle()) if bars else None

    def closeEvent(self, event: QCloseEvent) -> None:
        worker = self._worker
        if worker is not None:
            # The distance transform cannot be interrupted: let it finish first, and drop
            # its result, which would arrive after the 3D view is closed.
            for signal in (worker.stage_changed, worker.succeeded, worker.failed):
                signal.disconnect()
            worker.finished.disconnect()
            worker.wait()
            self._worker = None
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
