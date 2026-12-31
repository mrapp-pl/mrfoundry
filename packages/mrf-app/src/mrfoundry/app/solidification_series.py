"""The fields of a solidification result as time series for the player.

:func:`temperature_series` and :func:`solid_fraction_series` give what
:class:`~mrfoundry.app.time_series_view.TimeSeriesSource` asks for: one frame for each output
state of a :class:`~mrfoundry.solid.SolidificationResult`, in SI units (K, and a fraction from 0
to 1). :func:`solidification_time_series` gives one frame for the whole run: when each metal cell
became solid, in seconds. :func:`load_playback` reads a results file and keeps only what a window
shows: these series and the curves of the thermocouples (:func:`thermocouple_curves`).

**Only the metal is shown**: the cells of the casting, the risers and the gating system. The player
draws the outside of the cells it gets. With the mold among them that is the outside of the sand
box, which hides the casting, and the much colder sand would take most of the color range.

A series is a copy, cut to the box around the metal: 8 bytes for each cell of that box and output
state, and once more for the solidification time. The result can be dropped once the series are
made, which frees the fields of the mold. A cell of the box outside the metal is NaN.

The module has no Qt and no texts for the user. It calculates nothing: every value is one of the
result. :func:`last_places` gives where each body froze last. :func:`older_solver_can_differ`
decides whether the solver of today can give other times than the one that wrote the file.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.app.last_places import BodyLastPlace, find_last_places
from mrfoundry.mesh import MaterialCategory, VoxelGrid
from mrfoundry.mesh.material_domain import INTERFACE_AREA_RTOL
from mrfoundry.solid import OutputState, SolidificationResult, load_solidification_result
from mrfoundry.solid.solver import UNFINISHED_QUANTITY

__all__ = [
    "DECIDED_SOLVER_VERSION",
    "SOLIDIFICATION_TIME",
    "SOLID_FRACTION",
    "TEMPERATURE",
    "FieldSeries",
    "SolidificationPlayback",
    "ThermocoupleCurve",
    "last_places",
    "load_playback",
    "older_solver_can_differ",
    "playback_of",
    "solid_fraction_series",
    "solidification_time_series",
    "temperature_series",
    "thermocouple_curves",
]

TEMPERATURE: Final = "temperature"
"""Quantity of :func:`temperature_series`."""
SOLID_FRACTION: Final = "solid_fraction"
"""Quantity of :func:`solid_fraction_series`."""
SOLIDIFICATION_TIME: Final = "solidification_time"
"""Quantity of :func:`solidification_time_series`."""

DECIDED_SOLVER_VERSION: Final = "6"
"""The ``SOLVER_VERSION`` that :func:`older_solver_can_differ` was last decided for. A test fails
when the two differ; the comment in that function says what to decide."""


@dataclass(frozen=True, eq=False)
class FieldSeries:
    """One field of a result over its output states (a ``TimeSeriesSource``).

    Attributes:
        quantity: :data:`TEMPERATURE`, :data:`SOLID_FRACTION` or :data:`SOLIDIFICATION_TIME`.
        unit: SI unit of the values.
        grid: the box around the metal; its mask holds the metal cells.
        times_s: times of the output states, increasing; for the solidification time only the end
            of the run.
        frames: the values at these times, read-only; NaN outside the metal, and for the
            solidification time also in metal that was not solid at the end of the run.
    """

    quantity: str
    unit: str
    grid: VoxelGrid
    times_s: tuple[float, ...]
    frames: tuple[NDArray[np.float64], ...] = field(repr=False)

    @property
    def frame_count(self) -> int:
        """Number of frames."""
        return len(self.frames)

    def frame_time_s(self, index: int) -> float:
        """Time of frame ``index`` in seconds."""
        return self.times_s[index]

    def frame_values(self, index: int) -> NDArray[np.float64]:
        """Values of frame ``index`` (read-only)."""
        return self.frames[index]


@dataclass(frozen=True, eq=False)
class ThermocoupleCurve:
    """The recorded temperatures of one thermocouple.

    Attributes:
        name: name of the thermocouple.
        interpolated: ``False`` where the value is that of the voxel, or on a face the mean of the
            voxels there, and not interpolated to the point (:mod:`mrfoundry.solid.probes`).
        times_s: time zero and the end of every step, read-only; all curves share one array.
        temperature_k: the temperatures at these times, read-only.
    """

    name: str
    interpolated: bool
    times_s: NDArray[np.float64] = field(repr=False)
    temperature_k: NDArray[np.float64] = field(repr=False)


@dataclass(frozen=True, eq=False)
class SolidificationPlayback:
    """What a window shows of a results file, without the result itself.

    Attributes:
        temperature: the temperature of the metal, in K.
        solid_fraction: its solid fraction; ``None`` for an alloy that has none.
        solidification_time: when each metal cell became solid, in s; one frame.
        last_places: where each metal body froze last, in the order of the file, as voxels of the
            grid of the series; one entry for all metal when the file has no times of the bodies.
        thermocouples: the curves of the thermocouples, in the order of the file.
        end_time_s: simulated time at the end of the run.
        stopped: whether the user stopped the run before its end time.
        unfinished: whether the run ended before all metal was solid, stopped or not. The solver
            says so with a warning in the same case in which ``mrf solidify`` prints
            ``INCOMPLETE``.
        warnings: the messages of all warnings in the file, each once, in English.
        has_workflow_record: whether the file has the record of a workflow. A file without it can
            lack warnings of the run (``docs/solidification-results-format.md``, section 7).
        older_solver: whether an older version of the solver calculated the file and the one of
            today can give other times (:func:`older_solver_can_differ`).
    """

    temperature: FieldSeries
    solid_fraction: FieldSeries | None
    solidification_time: FieldSeries
    last_places: tuple[BodyLastPlace, ...]
    thermocouples: tuple[ThermocoupleCurve, ...]
    end_time_s: float
    stopped: bool
    unfinished: bool
    warnings: tuple[str, ...]
    has_workflow_record: bool
    older_solver: bool


def temperature_series(result: SolidificationResult) -> FieldSeries:
    """The temperature of the metal cells in K, one frame for each output state."""
    grid, box = _metal(result)
    return _series(result, TEMPERATURE, "K", grid, box, lambda state: state.temperature_k)


def solid_fraction_series(result: SolidificationResult) -> FieldSeries | None:
    """The solid fraction by mass of the metal cells, from 0 to 1; ``None`` without one."""
    if any(state.solid_fraction is None for state in result.outputs):
        return None

    def values(state: OutputState) -> NDArray[np.float64]:
        assert state.solid_fraction is not None  # checked above
        return state.solid_fraction

    grid, box = _metal(result)
    return _series(result, SOLID_FRACTION, "1", grid, box, values)


def solidification_time_series(result: SolidificationResult) -> FieldSeries:
    """When each metal cell became fully solid for the last time, in s, as one frame.

    It is the field of the result. Its time is the end of the run: metal that was not solid then is
    NaN, also when it had been solid before and melted again.
    """
    grid, box = _metal(result)
    return FieldSeries(
        quantity=SOLIDIFICATION_TIME,
        unit="s",
        grid=grid,
        times_s=(result.end_time_s,),
        frames=(_frame(grid, result.solidification_time_s[box]),),
    )


def last_places(result: SolidificationResult) -> tuple[BodyLastPlace, ...]:
    """Where each metal body froze last, as voxels of the grid of the series."""
    _grid, box = _metal(result)
    record = result.workflow_provenance
    return find_last_places(
        result.solidification_time_s[box],
        {
            category: result.domain.mask_of(category)[box]
            for category in MaterialCategory
            if category.is_metal
        },
        None if record is None else record["bodies"],
    )


def thermocouple_curves(result: SolidificationResult) -> tuple[ThermocoupleCurve, ...]:
    """The curves of the thermocouples of ``result``, as copies."""
    records = result.thermocouples
    if not records:
        return ()
    times_s = _copy(records[0].time_s)  # a results file has one time axis for all curves
    return tuple(
        ThermocoupleCurve(
            name=record.name,
            interpolated=record.interpolated,
            times_s=times_s,
            temperature_k=_copy(record.temperature_k),
        )
        for record in records
    )


def _copy(values: NDArray[np.float64]) -> NDArray[np.float64]:
    copy = np.array(values, dtype=np.float64)
    copy.flags.writeable = False
    return copy


def playback_of(result: SolidificationResult) -> SolidificationPlayback:
    """What a window shows of ``result``; it holds no array of the result."""
    return SolidificationPlayback(
        temperature=temperature_series(result),
        solid_fraction=solid_fraction_series(result),
        solidification_time=solidification_time_series(result),
        last_places=last_places(result),
        thermocouples=thermocouple_curves(result),
        end_time_s=result.end_time_s,
        stopped=result.stopped_by_caller,
        unfinished=any(warning.quantity == UNFINISHED_QUANTITY for warning in result.warnings),
        warnings=tuple(dict.fromkeys(warning.message for warning in result.warnings)),
        has_workflow_record=result.workflow_provenance is not None,
        older_solver=older_solver_can_differ(
            _solver_version(result.provenance), _area_ratios(result.provenance)
        ),
    )


def older_solver_can_differ(version: int | None, area_ratios: Sequence[float | None]) -> bool:
    """Whether a run of solver ``version`` can have other times than the solver of today gives.

    Args:
        version: the ``SOLVER_VERSION`` of the run; ``None`` when its file does not tell.
        area_ratios: for each metal region the area of its voxel faces over that of its surface
            (``MetalInterface.area_ratio``), ``None`` where it is not known; empty when the file
            does not tell.

    A run about which the file does not say enough counts as one that can differ. The ratios are a
    hint and no proof: a gap that the grid closes and a step that does not lie on a face of the
    voxels change them too, and a closed gap and a round wall in one region could cancel each other.
    """
    # When SOLVER_VERSION goes up, decide for which of the older runs the new method changes the
    # times enough to tell the user, and what in the file shows such a run. Then set
    # DECIDED_SOLVER_VERSION. If most castings change, every version below the new one returns True.
    # If only some do, add a case like that of version 4. If the change is too small to matter,
    # nothing else changes here.
    if version is None or version < 4:
        # Versions 2 to 4 changed the liquidus times and the place where a thermocouple is read. The
        # ratios say nothing about that.
        return True
    if version == 4:
        # Version 5 corrects the contact conductance of round and inclined walls, whose voxel faces
        # have more area than the wall. Walls on the faces of the voxels have the ratio 1 and the
        # same times.
        return not area_ratios or any(
            ratio is None or not abs(ratio - 1.0) <= INTERFACE_AREA_RTOL for ratio in area_ratios
        )
    # Version 6 takes longer steps in the mold: below 0.06 % in most cases, 0.34 % in the worst one
    # found (#3335). That is not worth a note.
    return False


def _solver_version(provenance: dict[str, Any]) -> int | None:
    """The version of the solver in the provenance of a result; ``None`` if it is not there."""
    version = _entry(provenance, "solver", "version")
    if not isinstance(version, str) or not version.isdecimal():
        return None
    try:
        return int(version)
    except ValueError:  # more digits than Python converts
        return None


def _area_ratios(provenance: dict[str, Any]) -> tuple[float | None, ...]:
    """The area ratio of each metal region in the provenance; empty if they are not there."""
    regions = _entry(provenance, "domain", "generation", "interfaces")
    if not isinstance(regions, list):
        return ()
    ratios = (_entry(region, "area_ratio") for region in regions)
    return tuple(ratio if isinstance(ratio, float) else None for ratio in ratios)


def _entry(record: object, *names: str) -> object:
    """The value below ``names`` in nested JSON objects; ``None`` where one is missing."""
    for name in names:
        if not isinstance(record, dict):
            return None
        record = record.get(name)
    return record


def load_playback(path: Path) -> SolidificationPlayback:
    """Read the results file ``path``; raise as ``load_solidification_result`` does.

    The whole result is in memory while this runs, and is freed when it returns.
    """
    return playback_of(load_solidification_result(path))


type _Box = tuple[slice, slice, slice]


def _metal(result: SolidificationResult) -> tuple[VoxelGrid, _Box]:
    """The box around the metal as a grid, and its place in the grid of the result."""
    domain = result.domain
    mask = domain.mask_of(*(category for category in MaterialCategory if category.is_metal))
    x, y, z = (_extent(mask, axis) for axis in range(3))
    origin = tuple(
        start + part.start * edge
        for start, part, edge in zip(domain.origin_m, (x, y, z), domain.spacing_m, strict=True)
    )
    grid = VoxelGrid(
        mask=mask[x, y, z],
        origin_m=(origin[0], origin[1], origin[2]),
        spacing_m=domain.spacing_m,
    )
    return grid, (x, y, z)


def _extent(mask: NDArray[np.bool_], axis: int) -> slice:
    """The layers along ``axis`` from the first to the last with a true cell; all without one."""
    others = tuple(other for other in range(mask.ndim) if other != axis)
    layers = np.flatnonzero(mask.any(axis=others))
    if layers.size == 0:
        return slice(0, mask.shape[axis])
    return slice(int(layers[0]), int(layers[-1]) + 1)


def _frame(grid: VoxelGrid, values: NDArray[np.float64]) -> NDArray[np.float64]:
    """A read-only copy of ``values`` with NaN outside the metal."""
    frame = np.where(grid.mask, values, np.nan)
    frame.flags.writeable = False
    return frame


def _series(
    result: SolidificationResult,
    quantity: str,
    unit: str,
    grid: VoxelGrid,
    box: _Box,
    values: Callable[[OutputState], NDArray[np.float64]],
) -> FieldSeries:
    return FieldSeries(
        quantity=quantity,
        unit=unit,
        grid=grid,
        times_s=tuple(state.time_s for state in result.outputs),
        frames=tuple(_frame(grid, values(state)[box]) for state in result.outputs),
    )
