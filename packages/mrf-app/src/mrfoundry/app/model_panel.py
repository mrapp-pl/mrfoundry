"""Side panel of the imported casting model: file, length unit, size and import warnings.

The model comes from ``mrfoundry.workflow.import_casting_model`` (ADR 0008). Lengths are
shown in millimeters; they come in meters and are converted here, for display only (rule 1).

The surface area is the area of every triangle of the mesh. Where separate bodies of the
model touch or overlap, some triangles lie against or inside another body: they are surface
of the mesh but not of the casting, and the modulus leaves them out of its cooling area
(``mrfoundry.analysis.modulus``, "Internal surface"). The panel then withholds the area with
a note, as it withholds the volume after an overlap warning, instead of showing the larger
mesh area. Overlapping bodies are known from the import warning ``OVERLAPPING_SHELLS``;
bodies that touch on flat faces are found by
:func:`~mrfoundry.app.touching_faces.check_touching_faces` (its docstring states what it
misses). When that check stops at its work limit, the area is withheld too, with a note that
says so. One closed body that runs through itself (import warning ``SELF_CROSSING``) also has
triangles inside the metal; its area is withheld with a reason of its own. The panel does not
show the area of the material boundary instead: a triangle that a neighboring body covers only
in part would have to be split along the contact, which the modulus does per voxel, with the
voxel grid, and the panel has no grid.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDockWidget, QVBoxLayout, QWidget

from mrfoundry.app.field_panel import format_mm
from mrfoundry.app.model_unit import model_import_warnings, unit_was_assumed
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    plain_tool_tip,
    set_scrollable_body,
)
from mrfoundry.app.touching_faces import (
    TouchingFaces,
    kept_touching_faces,
    warnings_settle_the_area,
)
from mrfoundry.core.units import m2_to_cm2, m3_to_cm3
from mrfoundry.geometry import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarning,
    ImportWarningCode,
)
from mrfoundry.project import LoadedProject, Project, Provenance
from mrfoundry.workflow import ImportResult

__all__ = [
    "ModelPanel",
    "format_quantity",
]

_PANEL_MIN_WIDTH_PX = 260
_DISPLAY_DIGITS = 4


def format_quantity(value: float, decimal_point: str = C_DECIMAL_POINT) -> str:
    """Format a surface area or volume for display, never in exponent notation.

    Small values keep four significant digits (``0.5``, ``12.34``, ``1235`` for 1234.56);
    the integer part is always shown in full (12345.6 is ``12346``, 1234567 is
    ``1234567``), so an ordinary casting does not show ``1.235e+04``. Trailing zeros are
    dropped. ``decimal_point`` is the decimal separator of the UI language.
    """
    if not math.isfinite(value):
        return str(value)
    if value == 0.0:
        return "0"
    decimals = max(0, _DISPLAY_DIGITS - 1 - math.floor(math.log10(abs(value))))
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return localize_number(text, decimal_point)


@dataclass(frozen=True)
class _MeshNumbers:
    """The mesh quantities the panel shows, read once per imported result.

    ``extent_m`` goes through all vertices at every read.
    ``SurfaceMesh.is_watertight``, ``area_m2`` and ``volume_m3`` cost seconds for a large
    mesh unless a job computed them on the worker thread (``precompute_properties``), and so
    does the touching-face test (:mod:`mrfoundry.app.touching_faces`).
    ``volume_m3`` is ``None`` when the panel does not show a volume (a surface that is not
    watertight, or an import warning that makes the volume unreliable), so it is not read.
    ``area_m2`` is ``None`` when separate bodies touch or overlap (module docstring), so the
    mesh area would count surface inside the material, and when the touching-face test stopped
    at its work limit (``touching_check_stopped``), so the mesh area may count such surface.
    It is also ``None`` when the surface runs through itself. ``runs_through_itself`` is set only
    when that is the reason to give: when separate bodies overlap too, the overlap is named.
    """

    extent_m: tuple[float, float, float]
    is_watertight: bool
    area_m2: float | None
    touching_check_stopped: bool
    runs_through_itself: bool
    volume_m3: float | None

    @classmethod
    def of(cls, result: ImportResult) -> _MeshNumbers:
        """Read the quantities of ``result.mesh`` once each."""
        mesh = result.mesh
        is_watertight = mesh.is_watertight
        codes = {w.code for w in result.warnings}
        overlapping = ImportWarningCode.OVERLAPPING_SHELLS in codes
        self_crossing = ImportWarningCode.SELF_CROSSING in codes
        touching = TouchingFaces.NOT_FOUND
        if is_watertight and not warnings_settle_the_area(result):
            touching = kept_touching_faces(mesh)
        area_reliable = (
            not overlapping and not self_crossing and touching is TouchingFaces.NOT_FOUND
        )
        volume_reliable = is_watertight and codes.isdisjoint(VOLUME_UNRELIABLE_CODES)
        x_m, y_m, z_m = (float(edge_m) for edge_m in mesh.extent_m)
        return cls(
            extent_m=(x_m, y_m, z_m),
            is_watertight=is_watertight,
            area_m2=mesh.area_m2 if area_reliable else None,
            touching_check_stopped=touching is TouchingFaces.STOPPED,
            runs_through_itself=self_crossing and not overlapping,
            volume_m3=mesh.volume_m3 if volume_reliable else None,
        )


def _project_of(result: ImportResult) -> LoadedProject:
    """The project that File > Save as would make of ``result``, with its import step only.

    So a model without a project gets the same texts as the project made from it.
    """
    step = result.provenance
    project = Project(name="-", created_at=step.timestamp, modified_at=step.timestamp)
    return LoadedProject(project=project, provenance=Provenance(steps=[step]))


class ModelPanel(QDockWidget):
    """Dock widget that describes the imported casting model and lists its import warnings.

    Every user-visible string is set in :meth:`retranslate_ui`.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("modelPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._result: ImportResult | None = None
        self._unit_assumed = False
        self._warnings: list[ImportWarning] = []
        """The import warnings of the model; see :meth:`_read_unit_origin`."""
        self._numbers: tuple[ImportResult, _MeshNumbers] | None = None
        """The quantities of ``_numbers[0].mesh``; see :meth:`_mesh_numbers`."""
        self.decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT
        """Decimal separator of the UI language (set by the window); a dot by default."""

        body = QWidget(self)
        body.setMinimumWidth(_PANEL_MIN_WIDTH_PX)
        layout = QVBoxLayout(body)
        # A file name may contain "<" or "&": the label never reads it as rich text, and
        # a file name without spaces wraps at any character instead of widening the panel.
        self.info_label = WrapAnywhereLabel(body)
        margins = layout.contentsMargins()
        self.info_label.wrap_width_px = _PANEL_MIN_WIDTH_PX - margins.left() - margins.right()
        layout.addWidget(self.info_label)
        self.warnings_label = SelectableLabel(body)
        # An untranslated warning falls back to its own text, which may name the file.
        self.warnings_label.setTextFormat(Qt.TextFormat.PlainText)
        self.warnings_label.setWordWrap(True)
        layout.addWidget(self.warnings_label)
        layout.addStretch(1)
        self.scroll_area = set_scrollable_body(self, body)
        self.retranslate_ui()

    def set_result(self, result: ImportResult | None, loaded: LoadedProject | None = None) -> None:
        """Describe ``result`` (or nothing) and list its import warnings.

        ``loaded`` is the project that holds the model, if any. Its import step says whether the
        length unit was assumed; ``result`` cannot, because its own step does not record that for
        an STL file of a project, and a save can take over a newer import step.
        """
        self._result = result
        self._numbers = None  # read again for the new result; do not keep the old mesh
        self._read_unit_origin(loaded)
        self.retranslate_ui()

    def set_project(self, loaded: LoadedProject) -> None:
        """Read the origin of the unit again from ``loaded``, which holds the same model."""
        self._read_unit_origin(loaded)
        self.retranslate_ui()

    def _read_unit_origin(self, loaded: LoadedProject | None) -> None:
        """Set whether the unit was assumed, and the warnings that say so."""
        result = self._result
        if result is None:
            self._unit_assumed, self._warnings = False, []
            return
        if loaded is None:
            loaded = _project_of(result)
        self._unit_assumed = unit_was_assumed(loaded, result)
        self._warnings = model_import_warnings(loaded, result)

    def _mesh_numbers(self) -> _MeshNumbers | None:
        """Return the quantities of the current result, read once per result object."""
        result = self._result
        if result is None:
            return None
        if self._numbers is None or self._numbers[0] is not result:
            self._numbers = (result, _MeshNumbers.of(result))
        return self._numbers[1]

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Casting model"))
        self.info_label.set_full_text(self.info_text())
        self.warnings_label.setText(self.warnings_text())
        # The technical (English) details of every warning, for a support request.
        details = "\n".join(warning.message for warning in self._warnings)
        self.warnings_label.setToolTip(plain_tool_tip(details))
        fit_width_to_body(self.scroll_area)

    def info_text(self) -> str:
        """Return the file, its length unit and the model size, one item per line."""
        result = self._result
        numbers = self._mesh_numbers()
        if result is None or numbers is None:
            return self.tr("No casting model imported. Use File > Open model.")
        mesh = result.mesh
        x_m, y_m, z_m = numbers.extent_m
        point = self.decimal_point()
        lines = [
            self.tr("File: {name}").format(name=result.source_path.name),
            self.tr("Format: {reader}").format(reader=result.reader.upper()),
            self.unit_line(result),
            self.tr("Size: {x} × {y} × {z} mm").format(  # noqa: RUF001
                x=format_mm(x_m, decimal_point=point),
                y=format_mm(y_m, decimal_point=point),
                z=format_mm(z_m, decimal_point=point),
            ),
            self.tr("Triangles: {count}").format(count=len(mesh.faces)),
            self.tr("Watertight: yes") if numbers.is_watertight else self.tr("Watertight: no"),
            self.area_line(),
            self.volume_line(),
            # TODO(source): show the mass (volume x density) once the data/ package holds
            # density values for the alloys (partner A); no density source exists yet.
        ]
        return "\n".join(lines)

    def unit_line(self, result: ImportResult) -> str:
        """Return the length unit of the import.

        An assumed unit is marked with the words of the gating page and is not called the unit of
        the file, because the file gives none.
        """
        text = (
            self.tr("Length unit: {unit}, assumed")
            if self._unit_assumed
            else self.tr("Length unit of the file: {unit}")
        )
        return text.format(unit=result.source_unit)

    def area_line(self) -> str:
        """Return the surface area in cm², or a note that says why it is withheld.

        The area of a model whose separate bodies touch or overlap is withheld: the mesh
        area counts the faces inside the material (module docstring). It is withheld with its
        own note when the check for touching bodies stopped before it had an answer, and when
        the surface of one body runs through itself.
        """
        numbers = self._mesh_numbers()
        if numbers is not None and numbers.touching_check_stopped:
            return self.tr(
                "Surface area: not available (could not check whether separate bodies touch)"
            )
        if numbers is not None and numbers.runs_through_itself:
            return self.tr("Surface area: not available (the surface runs through itself)")
        if numbers is None or numbers.area_m2 is None:
            return self.tr("Surface area: not available (separate bodies touch or overlap)")
        return self.tr("Surface area: {area} cm²").format(
            area=format_quantity(m2_to_cm2(numbers.area_m2), self.decimal_point())
        )

    def volume_line(self) -> str:
        """Return the enclosed volume in cm³, or a note when the surface encloses none.

        The volume comes from the mesh; it is meaningful only for a watertight surface with
        consistently oriented, outward normals and no overlapping bodies. The import checks
        (``check_surface_mesh``) report the other cases as warnings, which are used here:
        the volume is withheld after an inconsistent orientation, inverted normals,
        overlapping bodies or a surface that runs through itself, because the signed mesh volume
        is then wrong. The quantities are read once per result (:meth:`_mesh_numbers`).
        """
        numbers = self._mesh_numbers()
        if numbers is None or not numbers.is_watertight:
            return self.tr("Volume: not available (the surface is not watertight)")
        volume_m3 = numbers.volume_m3
        if volume_m3 is None or volume_m3 <= 0.0:
            return self.tr("Volume: not available (see the import warnings)")
        return self.tr("Volume: {volume} cm³").format(
            volume=format_quantity(m3_to_cm3(volume_m3), self.decimal_point())
        )

    def warnings_text(self) -> str:
        """Return the import warnings, or a note that there are none."""
        if self._result is None:
            return ""
        if not self._warnings:
            return self.tr("No import warnings.")
        lines = [self.tr("Import warnings:")]
        lines += [f"• {self.warning_message(warning)}" for warning in self._warnings]
        return "\n".join(lines)

    def warning_message(self, warning: ImportWarning) -> str:
        """Return a translated message for an import warning."""
        message = self.message_for_code(warning.code.value) or warning.message
        if warning.code is ImportWarningCode.TRIANGLES_TURNED and self._result is not None:
            count = self._result.provenance.parameters.get("reader_triangles_turned")
            if count is not None:
                message += " " + self.tr("Triangles turned: {count}.").format(count=count)
        return message

    def message_for_code(self, code: str) -> str | None:
        """Return the translated message of an import warning code, or ``None`` if unknown.

        Also used for the import warnings stored with an analysis, which keep the code.
        """
        try:
            known = ImportWarningCode(code)
        except ValueError:
            return None
        messages = {
            ImportWarningCode.IMPLAUSIBLE_SIZE: self.tr(
                "The model size is implausible for a casting; check the length unit."
            ),
            ImportWarningCode.NOT_WATERTIGHT: self.tr(
                "The surface is not watertight, so it does not enclose a volume; repair the "
                "model in CAD before the analysis. If the model has several separate bodies, "
                "overlaps between them were not checked."
            ),
            ImportWarningCode.INCONSISTENT_WINDING: self.tr(
                "Neighboring triangles have opposite orientation; the volume is unreliable. Where "
                "bodies overlap, the voxel grid is empty; repair the orientation in CAD. If "
                "the model has several separate bodies, overlaps between them were not checked."
            ),
            ImportWarningCode.TRIANGLES_TURNED: self.tr(
                "Some triangles of the surface faced the other way than their neighbors and were "
                "turned at import. Each closed part of the surface now faces the way most of its "
                "area does in the file. If a repaired part contains, lies in or crosses another "
                "one, check that a cavity was not taken for metal, or metal for a cavity."
            ),
            ImportWarningCode.INVERTED: self.tr(
                "The surface, or one of the separate bodies of the model, is closed but its "
                "normals point inwards, so the volume of the surface is wrong. Fix the "
                "orientation in CAD."
            ),
            ImportWarningCode.OVERLAPPING_SHELLS: self.tr(
                "Separate bodies of the model overlap; the analysis uses the union of the bodies,"
                " but the volume of the surface is not that of the union. A body whose normals "
                "point inwards can count as a void and is then cut out of the metal: if a void is"
                " meant as a body, reverse its normals. If a body inside another one is meant as "
                "a void, its normals must point into the void, or it is filled with metal; do not"
                " merge it. Merge the other bodies in CAD if they form one casting."
            ),
            ImportWarningCode.SELF_CROSSING: self.tr(
                "The surface of the model runs through itself, so its volume is wrong: it counts "
                "places more than once or inside out. The analysis counts metal that is there "
                "twice only once, but the modulus is wrong where a part is turned inside out. Join "
                "the parts that run through each other into one solid in CAD, or repair the part "
                "that is turned inside out."
            ),
            ImportWarningCode.UNIT_IGNORED: self.tr(
                "The file declares its own length unit; the chosen unit was ignored."
            ),
            ImportWarningCode.UNIT_UNKNOWN: self.tr(
                "The file declares no length unit or inconsistent units; an assumption was made."
            ),
            ImportWarningCode.HIDDEN_BODIES: self.tr(
                "The file has bodies that are hidden in CAD; they were read as part of the "
                "casting. If they do not belong to it, delete them in CAD and export the model "
                "again."
            ),
            ImportWarningCode.SEVERAL_REPRESENTATIONS: self.tr(
                "The file has a part with two shape representations in the same place; both were "
                "read. If they show the same part, the model has it twice: export the part again "
                "with only one of them."
            ),
        }
        return messages.get(known)
