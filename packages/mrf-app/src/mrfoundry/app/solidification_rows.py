"""Rows of a solidification run as display texts (ADR 0014).

:func:`solidification_rows` turns a :class:`~mrfoundry.workflow.SolidificationRun` into rows that a
command and a window can both show, :func:`estimate_rows` does the same for the estimate before the
run and :func:`progress_row` for its progress. The module has no Qt, no ``tr()`` and no state. It
simulates nothing: every number is a field of the run, or the largest or a share of its fields. The
labels and sentences around the numbers belong to the caller; those of the window are in
:mod:`mrfoundry.app.solidification_texts`.

Units (rule 1): the run is in SI. Lengths are shown in millimeters, volumes in cubic centimeters,
memory in MB (10^6 bytes) and shares in percent. A time has its seconds and, from one minute on, its
minutes. How long the computer takes (the estimate and the time that is left) has hours from 2 h on
and days from 2 days on instead, rounded up. Numbers have four significant digits, as in
:mod:`mrfoundry.app.feeding_zone_rows`, and the decimal separator is a parameter. A share never
reads 0 % or 100 % unless it is that.

The last place to freeze is the center of the voxel with the latest solidification time. It exists
only when all metal is solid at the end of the run. A casting can have several places that freeze at
nearly the same time, such as two equal bosses; only one of them is given.

Each metal body has a row with its own time. Two risers in one model file are one body.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_CEILING, Context, Decimal
from typing import Final

import numpy as np

from mrfoundry.app.feeding_zone_rows import MISSING, position_mm_texts
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.core.units import format_significant, h_to_s, m3_to_cm3, s_to_min
from mrfoundry.mesh import MaterialCategory, MaterialDomain
from mrfoundry.solid import IsolationCause
from mrfoundry.workflow import (
    CutOffPockets,
    RunEstimate,
    RunProgress,
    SolidificationRun,
    compare_risers_with_casting,
    format_megabytes,
)
from mrfoundry.workflow.solidification import SEPARATE_CASTINGS_QUANTITY, _told_apart

__all__ = [
    "BodyRow",
    "EarlyRiser",
    "EstimateRows",
    "LastPlace",
    "PocketRow",
    "ProgressRow",
    "SolidificationRows",
    "TimeCell",
    "casting_size_m",
    "duration_cell",
    "estimate_rows",
    "pocket_rows",
    "progress_row",
    "solidification_rows",
    "spacing_mm_texts",
    "time_cell",
]

_SIGNIFICANT_DIGITS: Final = 4

_MINUTES_FROM_S: Final = 60.0
"""A shorter time is shown in seconds alone."""

_HOUR_S: Final = h_to_s(1.0)
_DAY_S: Final = h_to_s(24.0)

_HOURS_FROM_S: Final = 2.0 * _HOUR_S
"""A shorter duration on the computer is shown as :func:`time_cell` does."""

_DAYS_FROM_S: Final = 2.0 * _DAY_S
"""A shorter duration on the computer is shown in hours."""

_ROUND_UP: Final = Context(prec=_SIGNIFICANT_DIGITS, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class TimeCell:
    """A time as display texts: seconds, and at most one of the larger units.

    :func:`time_cell` gives minutes from one minute on. Only :func:`duration_cell` gives hours or
    days.
    """

    value_s: float
    seconds: str
    minutes: str | None
    hours: str | None = None
    days: str | None = None


@dataclass(frozen=True)
class BodyRow:
    """One metal body.

    Attributes:
        name: name of the body in the inputs; that of the casting is fixed.
        category: casting, riser or gating.
        volume_cm3: volume of its metal, as the run counts it.
        solid_after: when its last voxel became solid; ``None`` when it was not all solid at the
            end of the run, or has no voxel.
        unfinished_percent: share of its volume that was not solid at the end; ``None`` when it has
            no voxel.
    """

    name: str
    category: MaterialCategory
    volume_cm3: str
    solid_after: TimeCell | None
    unfinished_percent: str | None


@dataclass(frozen=True)
class EarlyRiser:
    """A riser that was solid before the casting, as
    :meth:`~mrfoundry.workflow.RiserComparison.describe_early` tells it.

    Attributes:
        name: name of the riser in the inputs.
        solid_after_s: when it was solid.
        casting_solid_after_s: when the casting was solid; ``None`` when a part of it was not at the
            end of the run.
        end_s: simulated time at the end of the run, for a casting that was not solid by then.
        separate_castings: the casting model holds separate bodies, and the riser is compared with
            all of them together.
    """

    name: str
    solid_after_s: str
    casting_solid_after_s: str | None
    end_s: str
    separate_castings: bool


@dataclass(frozen=True)
class LastPlace:
    """The last place to freeze: ``x``, ``y`` and ``z`` in millimeters, and its kind of metal."""

    position_mm: tuple[str, str, str]
    category: MaterialCategory


@dataclass(frozen=True)
class PocketRow:
    """Metal that was cut off from every riser while it was not solid.

    Attributes:
        cause: why.
        time: when; ``None`` for metal that had no riser from the start.
        position_mm: a place in the middle of it, in millimeters.
        volume_cm3: volume of the metal in its casting voxels that were not solid then.
        casting_percent: share of these voxels in those of the casting.
        connected_again: when it was connected with a riser again, or ``None``.
    """

    cause: IsolationCause
    time: TimeCell | None
    position_mm: tuple[str, str, str]
    volume_cm3: str
    casting_percent: str
    connected_again: TimeCell | None


@dataclass(frozen=True)
class SolidificationRows:
    """The display texts of a run.

    Attributes:
        solid_after: when all metal was solid; ``None`` when it was not at the end of the run.
        end: simulated time at the end of the run.
        unfinished_percent: share of the metal that was not solid at the end.
        stopped: whether the user stopped the run.
        bodies: one row for each metal body, the casting first.
        early_risers: the risers that were solid before the casting.
        last_place: the last place to freeze; ``None`` when not all metal was solid.
        remelted_cells: voxels that were solid and melted again.
        spacing_mm: voxel edges along x, y and z.
        warning_count: number of different warning texts of the run.
    """

    solid_after: TimeCell | None
    end: TimeCell
    unfinished_percent: str
    stopped: bool
    bodies: tuple[BodyRow, ...]
    early_risers: tuple[EarlyRiser, ...]
    last_place: LastPlace | None
    remelted_cells: int
    spacing_mm: tuple[str, str, str]
    warning_count: int


@dataclass(frozen=True)
class EstimateRows:
    """The display texts of an estimate.

    ``time_steps``, ``time_step_s`` and ``duration`` are the missing text or ``None`` when the
    estimate does not have them.
    """

    cells: str
    metal_cells: str
    memory_mb: str
    time_steps: str
    time_step_s: str
    duration: TimeCell | None


@dataclass(frozen=True)
class ProgressRow:
    """The display texts of the progress.

    ``remaining`` is a projection: the time for all steps that are left, at the mean speed so far.
    A run that stops when the metal is solid usually ends earlier; one that slows down takes longer.
    """

    time: TimeCell
    end: TimeCell
    solid_percent: str
    remaining: TimeCell


def _number(value: float, decimal_point: str) -> str:
    return localize_number(format_significant(value, _SIGNIFICANT_DIGITS), decimal_point)


def time_cell(time_s: float, decimal_point: str = C_DECIMAL_POINT) -> TimeCell:
    """The texts of a time."""
    minutes = _number(s_to_min(time_s), decimal_point) if time_s >= _MINUTES_FROM_S else None
    return TimeCell(time_s, _number(time_s, decimal_point), minutes)


def duration_cell(duration_s: float, decimal_point: str = C_DECIMAL_POINT) -> TimeCell:
    """The texts of the time a run takes on the computer.

    Hours from 2 h on and days from 2 days on; a shorter one is that of :func:`time_cell`. Hours,
    days and the seconds beside them are rounded up, because the duration is given as "at most".
    """
    if duration_s < _HOURS_FROM_S:
        return time_cell(duration_s, decimal_point)
    seconds = _number_up(duration_s, 1.0, decimal_point)
    if duration_s < _DAYS_FROM_S:
        hours = _number_up(duration_s, _HOUR_S, decimal_point)
        return TimeCell(duration_s, seconds, None, hours=hours)
    days = _number_up(duration_s, _DAY_S, decimal_point)
    return TimeCell(duration_s, seconds, None, days=days)


def _number_up(duration_s: float, unit_s: float, decimal_point: str) -> str:
    """``duration_s`` in units of ``unit_s``, rounded up."""
    # Decimal divides without the rounding of a float, which could add one to the last digit.
    rounded = _ROUND_UP.divide(Decimal(duration_s), Decimal(unit_s))
    return _number(float(rounded), decimal_point)


def _percent(share: float, decimal_point: str) -> str:
    """``share`` with one decimal; one that is not 0 or 1 does not read 0 or 100."""
    text = f"{100.0 * share:.1f}"
    if text == "0.0":
        text = "0" if share <= 0.0 else "<0.1"
    elif text == "100.0":
        text = "100" if share >= 1.0 else ">99.9"
    return localize_number(text, decimal_point)


def solidification_rows(
    run: SolidificationRun, decimal_point: str = C_DECIMAL_POINT
) -> SolidificationRows:
    """The display texts of ``run``."""
    result = run.result
    bodies = tuple(
        BodyRow(
            name=body.name,
            category=body.category,
            volume_cm3=_number(m3_to_cm3(body.volume_m3), decimal_point),
            solid_after=(
                None
                if body.last_solidification_time_s is None
                else time_cell(body.last_solidification_time_s, decimal_point)
            ),
            unfinished_percent=(
                _percent(body.unfinished_volume_m3 / body.volume_m3, decimal_point)
                if body.volume_m3 > 0.0
                else None
            ),
        )
        for body in run.bodies
    )
    times = [region.last_solidification_time_s for region in run.regions]
    known = [time_s for time_s in times if time_s is not None]
    all_solid = len(known) == len(times)
    volume_m3 = math.fsum(region.volume_m3 for region in run.regions)
    unfinished_m3 = math.fsum(region.unfinished_volume_m3 for region in run.regions)
    return SolidificationRows(
        solid_after=time_cell(max(known), decimal_point) if all_solid else None,
        end=time_cell(result.end_time_s, decimal_point),
        unfinished_percent=_percent(unfinished_m3 / volume_m3, decimal_point),
        stopped=result.stopped_by_caller,
        bodies=bodies,
        early_risers=_early_risers(run, decimal_point),
        last_place=_last_place(run, decimal_point) if all_solid else None,
        remelted_cells=result.remelted_cells,
        spacing_mm=spacing_mm_texts(result.domain, decimal_point),
        warning_count=len({warning.message for warning in run.warnings}),
    )


def _early_risers(run: SolidificationRun, decimal_point: str) -> tuple[EarlyRiser, ...]:
    """The risers for which ``mrf solidify`` prints a note, with the numbers of that note."""
    separate = any(warning.quantity == SEPARATE_CASTINGS_QUANTITY for warning in run.warnings)
    early = []
    for riser in compare_risers_with_casting(run.bodies, run.result.end_time_s):
        if riser.describe_early() is None:
            continue
        assert riser.riser_time_s is not None  # it was solid
        casting_s = riser.casting_time_s
        # Two times that differ do not read the same.
        first, second = (
            localize_number(text, decimal_point)
            for text in _told_apart(
                riser.riser_time_s, riser.end_time_s if casting_s is None else casting_s
            )
        )
        early.append(
            EarlyRiser(
                name=riser.name,
                solid_after_s=first,
                casting_solid_after_s=None if casting_s is None else second,
                end_s=second if casting_s is None else _number(riser.end_time_s, decimal_point),
                separate_castings=separate,
            )
        )
    return tuple(early)


def pocket_rows(
    found: CutOffPockets, domain: MaterialDomain, decimal_point: str = C_DECIMAL_POINT
) -> tuple[PocketRow, ...]:
    """The display texts of the pockets of a run on ``domain``, the largest first."""
    return tuple(
        PocketRow(
            cause=pocket.cause,
            time=None if pocket.time_s == 0.0 else time_cell(pocket.time_s, decimal_point),
            position_mm=position_mm_texts(pocket.center_m, domain.spacing_m, decimal_point),
            volume_cm3=_number(m3_to_cm3(pocket.volume_m3), decimal_point),
            casting_percent=_percent(pocket.casting_share, decimal_point),
            connected_again=(
                None
                if pocket.connected_again_s is None
                else time_cell(pocket.connected_again_s, decimal_point)
            ),
        )
        for pocket in found.pockets
    )


def spacing_mm_texts(
    domain: MaterialDomain, decimal_point: str = C_DECIMAL_POINT
) -> tuple[str, str, str]:
    """The voxel edges of ``domain`` along x, y and z in millimeters."""
    return position_mm_texts(domain.spacing_m, domain.spacing_m, decimal_point)


def casting_size_m(domain: MaterialDomain) -> tuple[float, float, float]:
    """The size of the box around the voxels of the casting along x, y and z."""
    casting = domain.mask_of(MaterialCategory.CASTING)
    sizes = []
    for axis, spacing_m in enumerate(domain.spacing_m):
        others = tuple(other for other in range(3) if other != axis)
        layers = np.flatnonzero(casting.any(axis=others))
        sizes.append(float((layers[-1] - layers[0] + 1) * spacing_m) if layers.size else 0.0)
    return sizes[0], sizes[1], sizes[2]


def _last_place(run: SolidificationRun, decimal_point: str) -> LastPlace:
    grid = run.result.domain
    times = run.result.solidification_time_s  # NaN outside the metal
    cell = np.unravel_index(int(np.nanargmax(times)), times.shape)
    x, y, z = (
        float(origin + (index + 0.5) * spacing)
        for origin, index, spacing in zip(grid.origin_m, cell, grid.spacing_m, strict=True)
    )
    return LastPlace(
        position_mm=position_mm_texts((x, y, z), grid.spacing_m, decimal_point),
        category=grid.table[int(grid.material_ids[cell])].category,
    )


def estimate_rows(
    estimate: RunEstimate, decimal_point: str = C_DECIMAL_POINT, missing: str = MISSING
) -> EstimateRows:
    """The display texts of ``estimate``."""
    return EstimateRows(
        cells=str(estimate.cells),
        metal_cells=str(estimate.metal_cells),
        memory_mb=localize_number(format_megabytes(estimate.memory_bytes)[0], decimal_point),
        time_steps=missing if estimate.time_steps is None else str(estimate.time_steps),
        time_step_s=(
            missing
            if estimate.time_step_s is None
            else _number(estimate.time_step_s, decimal_point)
        ),
        duration=(
            None
            if estimate.duration_s is None
            else duration_cell(estimate.duration_s, decimal_point)
        ),
    )


def progress_row(progress: RunProgress, decimal_point: str = C_DECIMAL_POINT) -> ProgressRow:
    """The display texts of ``progress``."""
    return ProgressRow(
        time=time_cell(progress.time_s, decimal_point),
        end=time_cell(progress.end_time_s, decimal_point),
        solid_percent=_percent(progress.solid_share, decimal_point),
        remaining=duration_cell(progress.max_remaining_s, decimal_point),
    )
