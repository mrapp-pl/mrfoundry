"""Main window: menu, 3D view and status bar."""

import warnings
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pyvista as pv
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent
from PySide6.QtWidgets import QFileDialog, QLabel, QMainWindow, QMessageBox, QWidget
from pyvistaqt import QtInteractor

from mrfoundry.app.languages import (
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    LanguageSwitcher,
    save_language,
)
from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION

APP_NAME = "mrFOUNDRY Cast Design"
"""Product name; not translated."""

# Demo solid shown at startup (pure display geometry, in meters).
_DEMO_BOX_SIZE_M = (0.12, 0.08, 0.04)
_DEMO_CYLINDER_RADIUS_M = 0.02
_DEMO_CYLINDER_HEIGHT_M = 0.05
_DEMO_CYLINDER_RESOLUTION = 64
_DEMO_COLOR = "lightsteelblue"
_DEFAULT_WINDOW_SIZE_PX = (1024, 720)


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


def _read_mesh(path: Path) -> pv.DataSet | None:
    """Return the mesh stored at ``path``, or ``None`` when it cannot be read or is empty."""
    try:
        with warnings.catch_warnings():
            # VTK reader failures arrive as warnings plus an empty mesh; the empty-mesh
            # check below turns them into an error the user sees.
            warnings.simplefilter("ignore")
            mesh = pv.read(path)
    except (OSError, ValueError, RuntimeError):
        return None
    if not isinstance(mesh, pv.DataSet) or mesh.n_cells == 0:
        return None
    return mesh


class MainWindow(QMainWindow):
    """The application's main window.

    Every user-visible string is set in :meth:`retranslate_ui`, which runs again whenever
    the language changes.

    With ``view_3d=False`` (no usable OpenGL, see :mod:`mrfoundry.app.opengl`) the window
    shows a message in place of the 3D view, and :attr:`plotter` is ``None``.
    """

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
        self._loaded_path: Path | None = None

        self.plotter: QtInteractor | None = None
        self.view_unavailable_label: QLabel | None = None
        if view_3d:
            self.plotter = QtInteractor(self)
            self.setCentralWidget(self.plotter)
            self.plotter.renderer.add_axes()
            self.show_mesh(demo_solid())
        else:
            self.view_unavailable_label = QLabel(self)
            self.view_unavailable_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.view_unavailable_label.setWordWrap(True)
            self.setCentralWidget(self.view_unavailable_label)

        menu_bar = self.menuBar()
        self.file_menu = menu_bar.addMenu("")
        self.open_stl_action = QAction(self)
        self.open_stl_action.triggered.connect(self.open_stl_dialog)
        self.file_menu.addAction(self.open_stl_action)
        self.file_menu.addSeparator()
        self.quit_action = QAction(self)
        self.quit_action.triggered.connect(self.close)
        self.file_menu.addAction(self.quit_action)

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

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(APP_NAME)
        self.file_menu.setTitle(self.tr("&File"))
        self.open_stl_action.setText(self.tr("&Open STL..."))
        self.open_stl_action.setStatusTip(self.tr("Open a casting model in STL format"))
        self.quit_action.setText(self.tr("&Quit"))
        self.language_menu.setTitle(self.tr("&Language"))
        self.help_menu.setTitle(self.tr("&Help"))
        self.about_action.setText(self.tr("&About"))
        if self.view_unavailable_label is not None:
            self.view_unavailable_label.setText(self.view_unavailable_text())
        self.statusBar().showMessage(self.status_text())

    def status_text(self) -> str:
        """Return the status bar message for the current state."""
        if self._loaded_path is None:
            return self.tr("Ready. Showing a demo solid.")
        return self.tr("Casting model: {name}").format(name=self._loaded_path.name)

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

    def open_stl_dialog(self) -> None:
        """Ask for an STL file and show it in the 3D view."""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Open STL"), "", self.tr("STL files (*.stl *.STL)")
        )
        if path:
            self.load_stl(Path(path))

    # -- 3D view -----------------------------------------------------------------------

    def load_stl(self, path: Path) -> bool:
        """Read the STL file at ``path`` and show it in the 3D view.

        Units are not checked yet; the mesh is shown as stored in the file. When the file
        cannot be read or holds no triangles, a warning dialog tells the user, the view
        keeps its current content and ``False`` is returned.
        """
        mesh = _read_mesh(path)
        if mesh is None:
            QMessageBox.warning(
                self,
                self.tr("Cannot open STL"),
                self.tr("The file {name} could not be read as an STL model.").format(
                    name=path.name
                ),
            )
            return False
        self.show_mesh(mesh)
        self._loaded_path = path
        self.statusBar().showMessage(self.status_text())
        return True

    def show_mesh(self, mesh: pv.DataSet) -> None:
        """Replace the content of the 3D view with ``mesh`` (nothing without a 3D view)."""
        if self.plotter is None:
            return
        self.plotter.clear_actors()
        self.plotter.add_mesh(
            mesh, color=_DEMO_COLOR, show_edges=False, smooth_shading=True, split_sharp_edges=True
        )
        self.plotter.renderer.reset_camera()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)
