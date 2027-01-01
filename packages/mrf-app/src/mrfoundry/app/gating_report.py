"""The gating calculation of the window for the project report.

A project stores no gating calculation, so File > Export report with gating calculation gives the
one that the window shows to the report (:class:`~mrfoundry.report.ReportedGating`). ``mrf report
--gating`` calculates its own (:func:`mrfoundry.app.cli_gating.gating_for_report`).

Nothing is calculated here, and nothing uses the window: :func:`window_gating` runs in the
background job, once the job has read the project file.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from mrfoundry.project import CastingModelRef, LoadedProject, MoldOrientation
from mrfoundry.report import ReportedGating

if TYPE_CHECKING:
    from mrfoundry.app.main_window_gating import GatingRequest
    from mrfoundry.core.validity import Result
    from mrfoundry.workflow import GatingCalculation, ImportResult

__all__ = ["FROM_PANEL", "FROM_PARTING_PLANE", "GatingOutdatedError", "window_gating"]

FROM_PANEL: Final = "the panel Gating inputs"
"""Where the gate level comes from when the field in the panel has a value."""
FROM_PARTING_PLANE: Final = (
    "the parting plane of the project (the field in the panel Gating inputs is empty)"
)
"""The same when the field is empty."""


class GatingOutdatedError(ValueError):
    """The calculation is not that of the window, or of the project file, any more."""


def window_gating(
    loaded: LoadedProject,
    *,
    request: GatingRequest,
    result: Result[GatingCalculation],
    imported: ImportResult,
    saved: LoadedProject | None,
) -> ReportedGating:
    """Return the calculation ``result`` of ``request`` for the report of ``loaded``.

    ``loaded`` is the project file as read for the report, and ``saved`` as the window last read or
    wrote it. ``imported`` is the model the window shows.

    The file can have another mold top or parting plane than the calculation used. When the user has
    not saved a change, the report shows the calculation and says what the project stores.

    Raises:
        GatingOutdatedError: another program changed the mold top in the file, or the parting plane
            that the gate level was taken from. The user knows nothing of that change.
    """
    top = MoldOrientation(up=request.up)
    now = loaded.project.casting_model
    before = None if saved is None else saved.project.casting_model
    other_top = _up(now) != top.up
    # A plane is a height along the mold top, so with another mold top it is another plane.
    other_plane = request.from_parting_plane and (
        other_top or _plane_m(now) != request.inputs.gate_level_m
    )
    if (other_top and _up(now) != _up(before)) or (
        other_plane and (_up(now), _plane_m(now)) != (_up(before), _plane_m(before))
    ):
        raise GatingOutdatedError(
            "another program changed the mold top or the parting plane in the project file, so the "
            "gating calculation of the window does not belong to it any more"
        )
    source = FROM_PARTING_PLANE if request.from_parting_plane else FROM_PANEL
    if other_plane:
        stored = "no parting plane" if _plane_m(now) is None else "another parting plane"
        source = (
            "the parting plane set in the open window and not saved (the field in the panel Gating "
            f"inputs is empty); the project stores {stored}"
        )
    return ReportedGating(
        inputs=request.inputs,
        result=result,
        input_file=None,
        mold_top=top,
        gate_level_source=source,
        model_sha256=imported.sha256,
        model_length_unit=imported.source_unit,
        model_scale_to_m=imported.scale_to_m,
    )


def _up(reference: CastingModelRef | None) -> tuple[float, float, float] | None:
    if reference is None or reference.mold_orientation is None:
        return None
    return reference.mold_orientation.up


def _plane_m(reference: CastingModelRef | None) -> float | None:
    if reference is None or reference.parting_plane is None:
        return None
    return reference.parting_plane.offset_m
