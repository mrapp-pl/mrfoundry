"""The size, surface area and volume of an imported model, for the window and for ``mrf``.

:class:`MeshNumbers` decides when the surface area and the volume are withheld, and
:func:`format_quantity` how many digits they show. The Casting model panel
(:mod:`mrfoundry.app.model_panel`, whose docstring gives the reasons) and ``mrf import`` and
``mrf info`` (:mod:`mrfoundry.app.cli`) use both, so they show the same numbers.
``mrf export-step`` (:mod:`mrfoundry.app.cli_step`) prints the volume of the exact solid with
:func:`format_quantity`. The module does not import Qt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.touching_faces import (
    TouchingFaces,
    contacts_cannot_be_checked,
    kept_touching_faces,
    warnings_settle_the_area,
)
from mrfoundry.geometry import VOLUME_UNRELIABLE_CODES, ImportWarningCode
from mrfoundry.workflow import ImportResult

__all__ = ["MeshNumbers", "format_quantity"]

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
class MeshNumbers:
    """The mesh quantities the panel and ``mrf`` show, read once per imported result.

    ``extent_m`` goes through all vertices at every read.
    ``SurfaceMesh.is_watertight``, ``area_m2`` and ``volume_m3`` cost seconds for a large
    mesh unless a job computed them on the worker thread (``precompute_properties``), and so
    does the touching-face test (:mod:`mrfoundry.app.touching_faces`).
    ``volume_m3`` is ``None`` when the panel does not show a volume (a surface that is not
    watertight, or an import warning that makes the volume unreliable), so it is not read.
    ``area_m2`` is ``None`` when separate bodies touch or overlap (docstring of
    :mod:`mrfoundry.app.model_panel`), so the mesh area would count surface inside the material,
    and when the touching-face test stopped at its work limit or could not run because the
    normals of several bodies that are not clearly apart are wrong (``touching_check_stopped`` in
    both cases), so the mesh area may count such surface.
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
    def of(cls, result: ImportResult) -> MeshNumbers:
        """Read the quantities of ``result.mesh`` once each."""
        mesh = result.mesh
        is_watertight = mesh.is_watertight
        codes = {w.code for w in result.warnings}
        overlapping = ImportWarningCode.OVERLAPPING_SHELLS in codes
        self_crossing = ImportWarningCode.SELF_CROSSING in codes
        touching = TouchingFaces.NOT_FOUND
        if is_watertight and not overlapping and not self_crossing:
            if contacts_cannot_be_checked(result):
                touching = TouchingFaces.STOPPED
            elif not warnings_settle_the_area(result):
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
