"""Side panel of the imported casting model: file, length unit, size and import warnings.

The model comes from ``mrfoundry.workflow.import_casting_model`` (ADR 0008). Lengths are
shown in millimeters; they come in meters and are converted here, for display only (rule 1).

The surface area is the area of every triangle of the mesh. Where separate bodies of the
model touch or overlap, some triangles lie against or inside another body: they are surface
of the mesh but not of the casting, and the modulus leaves them out of its cooling area
(``mrfoundry.analysis.modulus``, "Internal surface"). The panel then withholds the area with
a note, as it withholds the volume after an overlap warning, instead of showing the larger
mesh area. Overlapping bodies are known from the import warning ``OVERLAPPING_SHELLS``;
touching bodies are found by :func:`has_touching_faces`. The panel does not show the area of
the material boundary instead: a triangle that a neighboring body covers only in part would
have to be split along the contact, which the modulus does per voxel, with the voxel grid,
and the panel has no grid.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDockWidget, QVBoxLayout, QWidget

from mrfoundry.app.field_panel import format_mm
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.side_panel import (
    SelectableLabel,
    WrapAnywhereLabel,
    fit_width_to_body,
    plain_tool_tip,
    set_scrollable_body,
)
from mrfoundry.core.units import m2_to_cm2, m3_to_cm3
from mrfoundry.geometry import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
)
from mrfoundry.workflow import ImportResult

__all__ = ["ModelPanel", "format_quantity", "has_touching_faces"]

_PANEL_MIN_WIDTH_PX = 260
_DISPLAY_DIGITS = 4
# Numerical tolerances of the touching-face test (:func:`has_touching_faces`), not physical
# constants. Two triangles count as lying in one plane when their unit normals fall in one
# cell of a grid of _SAME_PLANE_NORMAL per component, and their distances from the center of
# the bounding box in one cell of a grid of _SAME_PLANE_FRACTION of the diagonal. They touch
# when their outlines overlap by more than _SAME_PLANE_FRACTION of the diagonal across every
# edge, so faces that meet only along an edge or at a corner do not count. The distance
# tolerance is the offset of the material-boundary test of ``mrfoundry.geometry.shells``;
# both lie far above the rounding of the coordinates (single precision in an STL file, about
# 1e-7 of the diagonal) and far below any wall of a casting model.
_SAME_PLANE_NORMAL = 2e-4
_SAME_PLANE_FRACTION = 1e-6
# Upper bound on the triangle pairs the touching-face test holds at once: a software limit
# on memory use.
_PAIR_CHUNK = 1_000_000
# Bits of one integer that holds a cell of the plane grid: each normal component in units
# of _SAME_PLANE_NORMAL (at most 1 / 2e-4 = 5000 from zero, fits 14 bits with its sign
# offset) and the plane offset from the bounding-box center in units of
# _SAME_PLANE_FRACTION of the diagonal (at most half a diagonal, 500000, fits 22 bits).
_NORMAL_BITS = 14
_OFFSET_BITS = 22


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


def has_touching_faces(mesh: SurfaceMesh) -> bool:
    """Whether two triangles of ``mesh`` lie in one plane, face opposite ways and overlap.

    In a consistently oriented, closed surface every normal points away from the material,
    so two such triangles have material on both sides: two bodies touch there (or a body
    touches itself, or a core rests on the floor of a void), and neither triangle is surface
    the metal cools through. The triangles of one body never do this, nor do a body and the
    surface of a void in it, nor bodies that meet only along an edge or at a corner. The
    result means nothing for a surface whose normals are not consistently outwards (import
    warnings ``INCONSISTENT_WINDING`` and ``INVERTED``).

    The triangles are grouped by their plane, the normal and the distance from the center of
    the bounding box rounded on a grid (twice, the second grid shifted by half a cell, so
    that two planes that differ by rounding noise near a cell border of one grid share a cell
    of the other; a plane near a border in one component of each grid can be missed, and the
    area is then shown as before); only triangles of one group
    that face opposite ways are compared, by their bounding boxes and then by the separating
    axis test of their outlines in the plane.
    """
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    kept = np.flatnonzero(lengths > 0.0)
    if len(kept) < 2:
        return False
    corners = corners[kept]
    unit = normals[kept] / lengths[kept, None]
    center = mesh.bounds_m.mean(axis=0)
    offset = np.einsum("ij,ij->i", unit, corners.mean(axis=1) - center)
    tolerance = _SAME_PLANE_FRACTION * mesh.diagonal_m
    count = len(corners)
    both_unit = np.concatenate([unit, -unit]) / _SAME_PLANE_NORMAL
    both_offset = np.concatenate([offset, -offset]) / tolerance
    for shift in (0.0, 0.5):
        # Each triangle once as itself and once flipped: a triangle and a flipped one in
        # the same cell lie in one plane and face opposite ways. A cell is one integer.
        normal_cells = np.floor(both_unit + shift).astype(np.int64) + (1 << (_NORMAL_BITS - 1))
        offset_cells = np.floor(both_offset + shift).astype(np.int64) + (1 << (_OFFSET_BITS - 1))
        cell = offset_cells.astype(np.uint64)
        for k in range(3):
            cell |= normal_cells[:, k].astype(np.uint64) << np.uint64(
                _OFFSET_BITS + k * _NORMAL_BITS
            )
        own, flipped = cell[:count], cell[count:]
        shared = np.intersect1d(own, flipped)
        if len(shared) == 0:
            continue
        own_order = np.argsort(own, kind="stable")
        flipped_order = np.argsort(flipped, kind="stable")
        own_start = np.searchsorted(own[own_order], shared)
        own_end = np.searchsorted(own[own_order], shared, side="right")
        flipped_start = np.searchsorted(flipped[flipped_order], shared)
        flipped_end = np.searchsorted(flipped[flipped_order], shared, side="right")
        for k in range(len(shared)):
            first = own_order[own_start[k] : own_end[k]]
            second = flipped_order[flipped_start[k] : flipped_end[k]]
            if _any_overlap(corners, unit[first[0]], first, second, tolerance):
                return True
    return False


def _any_overlap(
    corners: np.ndarray,
    normal: np.ndarray,
    first: np.ndarray,
    second: np.ndarray,
    tolerance: float,
) -> bool:
    """Whether a triangle of ``first`` and one of ``second``, all in the plane with this
    ``normal``, overlap by more than ``tolerance`` across every edge of both."""
    # Two axes in the plane.
    helper = np.eye(3)[int(np.argmin(np.abs(normal)))]
    axis_u = np.cross(normal, helper)
    axis_u /= np.linalg.norm(axis_u)
    axis_v = np.cross(normal, axis_u)
    flat = np.stack([corners @ axis_u, corners @ axis_v], axis=-1)  # (triangles, 3, 2)
    low = flat.min(axis=1)
    high = flat.max(axis=1)
    rows = max(1, _PAIR_CHUNK // len(second))
    for begin in range(0, len(first), rows):
        part = first[begin : begin + rows]
        meets = np.all(
            (low[part, None] < high[None, second] - tolerance)
            & (low[None, second] < high[part, None] - tolerance),
            axis=2,
        )
        a_index, b_index = np.nonzero(meets)
        if len(a_index) == 0:
            continue
        a = flat[part[a_index]]
        b = flat[second[b_index]]
        edges = np.concatenate([np.roll(a, -1, axis=1) - a, np.roll(b, -1, axis=1) - b], axis=1)
        axes = np.stack([-edges[..., 1], edges[..., 0]], axis=-1)
        axes /= np.maximum(np.linalg.norm(axes, axis=-1, keepdims=True), np.finfo(float).tiny)
        project_a = np.einsum("pkd,pcd->pkc", axes, a)
        project_b = np.einsum("pkd,pcd->pkc", axes, b)
        overlap = np.minimum(project_a.max(axis=2), project_b.max(axis=2)) - np.maximum(
            project_a.min(axis=2), project_b.min(axis=2)
        )
        if np.any(np.all(overlap > tolerance, axis=1)):
            return True
    return False


@dataclass(frozen=True)
class _MeshNumbers:
    """The mesh quantities the panel shows, read once per imported result.

    Each of ``SurfaceMesh.is_watertight``, ``area_m2`` and ``volume_m3`` builds a new
    trimesh; reading them on every text update (every language switch) blocked the GUI.
    ``volume_m3`` is ``None`` when the panel does not show a volume (a surface that is not
    watertight, or an import warning that makes the volume unreliable), so it is not read.
    ``area_m2`` is ``None`` when separate bodies touch or overlap (module docstring), so the
    mesh area would count surface inside the material.
    """

    is_watertight: bool
    area_m2: float | None
    volume_m3: float | None

    @classmethod
    def of(cls, result: ImportResult) -> _MeshNumbers:
        """Read the quantities of ``result.mesh`` once each."""
        mesh = result.mesh
        is_watertight = mesh.is_watertight
        volume_reliable = is_watertight and not any(
            w.code in VOLUME_UNRELIABLE_CODES for w in result.warnings
        )
        codes = {w.code for w in result.warnings}
        normals_outward = not codes & {
            ImportWarningCode.INCONSISTENT_WINDING,
            ImportWarningCode.INVERTED,
        }
        area_reliable = ImportWarningCode.OVERLAPPING_SHELLS not in codes and not (
            is_watertight and normals_outward and has_touching_faces(mesh)
        )
        return cls(
            is_watertight=is_watertight,
            area_m2=mesh.area_m2 if area_reliable else None,
            volume_m3=mesh.volume_m3 if volume_reliable else None,
        )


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

    def set_result(self, result: ImportResult | None) -> None:
        """Describe ``result`` (or nothing) and list its import warnings."""
        self._result = result
        self._numbers = None  # read again for the new result; do not keep the old mesh
        self.retranslate_ui()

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
        details = (
            "\n".join(warning.message for warning in self._result.warnings)
            if self._result is not None
            else ""
        )
        self.warnings_label.setToolTip(plain_tool_tip(details))
        fit_width_to_body(self.scroll_area)

    def info_text(self) -> str:
        """Return the file, its length unit and the model size, one item per line."""
        result = self._result
        numbers = self._mesh_numbers()
        if result is None or numbers is None:
            return self.tr("No casting model imported. Use File > Open model.")
        mesh = result.mesh
        extent_m = mesh.extent_m
        point = self.decimal_point()
        lines = [
            self.tr("File: {name}").format(name=result.source_path.name),
            self.tr("Format: {reader}").format(reader=result.reader.upper()),
            self.tr("Length unit of the file: {unit}").format(unit=result.source_unit),
            self.tr("Size: {x} × {y} × {z} mm").format(  # noqa: RUF001
                x=format_mm(float(extent_m[0]), decimal_point=point),
                y=format_mm(float(extent_m[1]), decimal_point=point),
                z=format_mm(float(extent_m[2]), decimal_point=point),
            ),
            self.tr("Triangles: {count}").format(count=len(mesh.faces)),
            self.tr("Watertight: yes") if numbers.is_watertight else self.tr("Watertight: no"),
            self.area_line(),
            self.volume_line(),
            # TODO(source): show the mass (volume x density) once the data/ package holds
            # density values for the alloys (partner A); no density source exists yet.
        ]
        return "\n".join(lines)

    def area_line(self) -> str:
        """Return the surface area in cm², or a note when the bodies of the model touch.

        The area of a model whose separate bodies touch or overlap is withheld: the mesh
        area counts the faces inside the material (module docstring).
        """
        numbers = self._mesh_numbers()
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
        the volume is withheld after an inconsistent orientation, inverted normals or
        overlapping bodies, because the signed mesh volume is then wrong. The quantities are
        read once per result (:meth:`_mesh_numbers`).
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
        if not self._result.warnings:
            return self.tr("No import warnings.")
        lines = [self.tr("Import warnings:")]
        lines += [f"• {self.warning_message(warning)}" for warning in self._result.warnings]
        return "\n".join(lines)

    def warning_message(self, warning: ImportWarning) -> str:
        """Return a translated message for an import warning."""
        return self.message_for_code(warning.code.value) or warning.message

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
                "model in CAD before the analysis."
            ),
            ImportWarningCode.INCONSISTENT_WINDING: self.tr(
                "Neighboring triangles have opposite orientation; the volume is unreliable."
            ),
            ImportWarningCode.INVERTED: self.tr(
                "The surface, or one of the separate bodies of the model, is closed but its "
                "normals point inwards, so the volume of the surface is wrong. Fix the "
                "orientation in CAD."
            ),
            ImportWarningCode.OVERLAPPING_SHELLS: self.tr(
                "Separate bodies of the model overlap; the analysis uses their union, but the "
                "volume of the surface counts the overlap more than once. Merge the bodies in "
                "CAD if they form one casting."
            ),
            ImportWarningCode.UNIT_IGNORED: self.tr(
                "The file declares its own length unit; the chosen unit was ignored."
            ),
            ImportWarningCode.UNIT_UNKNOWN: self.tr(
                "The file declares no length unit or inconsistent units; an assumption was made."
            ),
        }
        return messages.get(known)
