"""The last places to freeze in the window of a results file: a table and markers in the 3D view.

:class:`LastPlacesPage` has a row for each body of
:func:`~mrfoundry.app.last_places.find_last_places`: when it was solid, where its last voxel is, and
what is not certain about that. A click on a row, or Enter, asks the window to go there
(:attr:`LastPlacesPage.place_chosen`).

:class:`LastPlaceMarkers` draws a dot with the number of the row at each place. The places lie
inside the metal, so the markers are drawn flat over the picture and are seen with and without a
section. They are not part of the model: they do not change what "show the whole model" fits.

Positions are the centers of voxels in model coordinates, in mm for display only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Final

import pyvista as pv
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from vtkmodules.vtkRenderingCore import (
    vtkActor2D,
    vtkCoordinate,
    vtkPolyDataMapper2D,
    vtkProp,
    vtkTextActor,
)

from mrfoundry.app.feeding_zone_rows import MISSING, POSITION_SEPARATOR, position_mm_texts
from mrfoundry.app.last_places import BodyLastPlace, Cell, NoPlace
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.app.solidification_rows import time_cell
from mrfoundry.app.solidification_texts import kind_text, time_text
from mrfoundry.mesh import MaterialCategory, VoxelGrid

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["LastPlaceMarkers", "LastPlacesPage", "marker_labels"]

_NUMBER, _BODY, _TIME, _POSITION, _NOTE = range(5)
"""The columns of the table."""
_TABLE_MIN_HEIGHT_PX: Final = 80
_NOTE_MIN_WIDTH_PX: Final = 220
"""Least width of the notes, which wrap; a narrower table scrolls."""
_DOT_RADII_PX: Final = (7.0, 5.0)
"""Radius of the light rim and of the dark dot of a marker."""
_DOT_COLORS_RGB: Final = ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0))
_DOT_SIDES: Final = 24
_LABEL_OFFSET_PX: Final = 10.0
"""From the place to its number, which is at the same height."""
_LABEL_FONT_SIZE: Final = 14


def _center_m(grid: VoxelGrid, cell: Cell) -> tuple[float, float, float]:
    x, y, z = (float(grid.centers_m(axis)[index]) for axis, index in enumerate(cell))
    return x, y, z


def marker_labels(places: Sequence[BodyLastPlace]) -> dict[Cell, str]:
    """The text of each marker: the numbers of the rows whose place is that voxel."""
    numbers: dict[Cell, list[str]] = {}
    for number, place in enumerate(places, start=1):
        if place.cell is not None:
            numbers.setdefault(place.cell, []).append(str(number))
    return {cell: ", ".join(rows) for cell, rows in numbers.items()}


class LastPlaceMarkers:
    """The markers in the 3D view ``plotter``. No method renders."""

    def __init__(self, plotter: QtInteractor) -> None:
        self._plotter = plotter
        self._visible = True
        self._actors: list[vtkProp] = []
        self.labels: list[vtkTextActor] = []
        """The numbers beside the dots."""

    def show(self, places: Sequence[BodyLastPlace], grid: VoxelGrid | None) -> None:
        """Draw the markers of ``places`` in place of those before."""
        for actor in self._actors:
            self._plotter.renderer.remove_actor(actor, render=False)
        self._actors, self.labels = [], []
        if grid is None:
            return
        for index, (cell, text) in enumerate(marker_labels(places).items()):
            center = vtkCoordinate()
            center.SetCoordinateSystemToWorld()
            center.SetValue(*_center_m(grid, cell))
            self._actors += [
                _disc(center, radius_px, color)
                for radius_px, color in zip(_DOT_RADII_PX, _DOT_COLORS_RGB, strict=True)
            ]
            # The last place of a riser is often beside that of the casting, which comes first.
            label = _label(center, text, on_right=index == 0)
            self.labels.append(label)
            self._actors.append(label)
        for actor in self._actors:
            actor.SetVisibility(self._visible)
            self._plotter.renderer.add_actor(
                actor, reset_camera=False, pickable=False, render=False
            )

    def set_visible(self, visible: bool) -> None:
        """Show or hide the markers, also those that are drawn later."""
        self._visible = visible
        for actor in self._actors:
            actor.SetVisibility(visible)


def _disc(
    center: vtkCoordinate, radius_px: float, color_rgb: tuple[float, float, float]
) -> vtkActor2D:
    """A disc of a fixed size in pixels around ``center``."""
    mapper = vtkPolyDataMapper2D()
    mapper.SetInputData(pv.Polygon(radius=radius_px, n_sides=_DOT_SIDES))
    actor = vtkActor2D()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*color_rgb)
    _place(actor, center, 0.0)
    return actor


def _label(center: vtkCoordinate, text: str, *, on_right: bool) -> vtkTextActor:
    """``text`` to the right or to the left of ``center``."""
    actor = vtkTextActor()
    actor.SetInput(text)
    actor.SetTextScaleModeToNone()
    prop = actor.GetTextProperty()
    prop.SetFontSize(_LABEL_FONT_SIZE)
    prop.BoldOn()
    prop.SetColor(0.0, 0.0, 0.0)
    prop.SetBackgroundColor(1.0, 1.0, 1.0)
    prop.SetBackgroundOpacity(1.0)
    if on_right:
        prop.SetJustificationToLeft()
    else:
        prop.SetJustificationToRight()
    prop.SetVerticalJustificationToCentered()
    _place(actor, center, _LABEL_OFFSET_PX if on_right else -_LABEL_OFFSET_PX)
    return actor


def _place(actor: vtkActor2D, center: vtkCoordinate, right_px: float) -> None:
    """Put ``actor`` so many pixels to the right of ``center``; it follows the camera."""
    coordinate = actor.GetPositionCoordinate()
    coordinate.SetCoordinateSystemToDisplay()
    coordinate.SetReferenceCoordinate(center)
    coordinate.SetValue(right_px, 0.0)


class LastPlacesPage(QWidget):
    """The table of the last places, what they mean, and the switch of the markers.

    ``has_view`` tells whether there is a 3D view to go to and to draw markers in.
    """

    place_chosen = Signal(object)
    """A row with a place was clicked, or chosen with Enter: its voxel."""

    markers_toggled = Signal(bool)
    """The markers are switched on or off."""

    def __init__(self, parent: QWidget | None = None, *, has_view: bool = True) -> None:
        super().__init__(parent)
        self._has_view = has_view
        self._places: tuple[BodyLastPlace, ...] = ()
        self._grid: VoxelGrid | None = None
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.meaning_label = QLabel(self)
        self.meaning_label.setWordWrap(True)
        self.meaning_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.meaning_label)
        self.table = QTableWidget(0, _NOTE + 1, self)
        self.table.setMinimumHeight(_TABLE_MIN_HEIGHT_PX)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # Tab leaves the table; the arrow keys move in it.
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(_NOTE, QHeaderView.ResizeMode.Fixed)
        layout.addWidget(self.table, 1)
        self.markers_check = QCheckBox(self)
        self.markers_check.setChecked(True)
        self.markers_check.setVisible(has_view)
        layout.addWidget(self.markers_check)

        self.table.cellClicked.connect(self._choose_row)
        self.table.cellActivated.connect(self._choose_row)  # Enter
        self.markers_check.toggled.connect(self.markers_toggled)
        self.retranslate_ui()

    def show_places(self, places: Sequence[BodyLastPlace], grid: VoxelGrid | None) -> None:
        """Show ``places``, whose voxels are those of ``grid``."""
        self._places, self._grid = tuple(places), grid
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.retranslate_ui()

    def _choose_row(self, row: int, _column: int) -> None:
        cell = self._places[row].cell
        if self._has_view and cell is not None:
            self.place_chosen.emit(cell)

    # -- texts -------------------------------------------------------------------------

    def _body_text(self, place: BodyLastPlace) -> str:
        if place.category is None:
            return self.tr("All metal")
        kind = kind_text(place.category)
        # As in the summary of a run: the name of the casting is always the same.
        if place.category is MaterialCategory.CASTING or place.name is None:
            return kind
        return f"{kind} ({' '.join(place.name.split())})"

    def _note_text(self, place: BodyLastPlace) -> str:
        """What there is to know about the place, or why there is none."""
        if place.no_place is NoPlace.NOT_SOLID:
            return self.tr("Not solid at the end of the run, so there is no last place.")
        if place.no_place is NoPlace.NO_VOXEL:
            return self.tr("No voxel, so there is no last place.")
        if place.no_place is NoPlace.NOT_FOUND:
            return self.tr("No voxel in the file has this time, so the place is not known.")
        if not place.body_certain:
            if place.place_count == 1:
                return self.tr(
                    "Not certain: another body of its kind froze last at the same time in the same "
                    "place, so the marked voxel can belong to either."
                )
            return self.tr(
                "Not certain: {count} places have this time, and the file does not say which of "
                "them belong to this body and which to another one of its kind. One is marked."
            ).format(count=place.place_count)
        if place.place_count > 1:
            return self.tr(
                "{count} places froze last at the same time, for example in a symmetric body. One "
                "is marked."
            ).format(count=place.place_count)
        return ""

    def _row_texts(self, number: int, place: BodyLastPlace) -> tuple[str, ...]:
        time, position = MISSING, MISSING
        if place.time_s is not None:
            time = time_text(time_cell(place.time_s, self.decimal_point()))
        if place.cell is not None and self._grid is not None:
            position = POSITION_SEPARATOR.join(
                position_mm_texts(
                    _center_m(self._grid, place.cell), self._grid.spacing_m, self.decimal_point()
                )
            )
        return str(number), self._body_text(place), time, position, self._note_text(place)

    def meaning_text(self) -> str:
        """What a last place is, and why there is only one when the bodies are not known."""
        lines = [
            self.tr(
                "The voxel of each body that froze last in the simulation. This is not a "
                "prediction of porosity."
            )
        ]
        if any(place.category is None for place in self._places):
            lines.append(
                self.tr(
                    "The file does not say when each body froze, as files of older versions do "
                    "not, so there is one row for all metal. Run the simulation again to see the "
                    "bodies."
                )
            )
        if self._has_view:
            lines.append(self.tr("Click a row to move the section to that place."))
        return "\n".join(lines)

    def retranslate_ui(self) -> None:
        """Set every text in the current language."""
        self.meaning_label.setText(self.meaning_text())
        # The mnemonics must not repeat a letter within the window, the player included.
        self.markers_check.setText(self.tr("Show the &markers in the 3D view"))
        self.table.setAccessibleName(self.tr("Last place to freeze in each body"))
        self.table.setHorizontalHeaderLabels(
            [
                self.tr("No."),
                self.tr("Body"),
                self.tr("Solid after"),
                self.tr("Position x; y; z (mm)"),
                self.tr("Note"),
            ]
        )
        self.table.setRowCount(len(self._places))
        for row, place in enumerate(self._places):
            for column, text in enumerate(self._row_texts(row + 1, place)):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self._fit_note_column()

    def _fit_note_column(self) -> None:
        """Give the notes the width that is left, but not less than they need to be read."""
        header = self.table.horizontalHeader()
        others = sum(header.sectionSizeHint(column) for column in range(_NOTE))
        others = max(others, sum(header.sectionSize(column) for column in range(_NOTE)))
        width = max(_NOTE_MIN_WIDTH_PX, self.table.viewport().width() - others)
        header.resizeSection(_NOTE, width)

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self._fit_note_column()
        return handled

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
