"""Regions of metal that is not solid yet, and where each of them freezes last (ADR 0014).

While a casting freezes, the metal that is not fully solid falls apart into separate regions.
:class:`LiquidRegions` watches a run (:mod:`mrfoundry.solid.observers`), follows these regions
from step to step and says when a region split, how large the parts were, which regions were
without a riser and why, and which cells of each region froze last::

    regions = LiquidRegions()
    simulate_solidification(..., observers=[regions])
    regions.result.isolated_regions

``mrfoundry.workflow.run_solidification`` takes the same ``observers``.

What a region is
----------------

* A cell is **not solid** while its enthalpy is above the one at which the alloy is fully solid,
  the same limit as for the solidification time. Casting, riser and gating cells all count. In
  this module "liquid" means these cells, also where they are nearly solid; a volume here is
  that of all metal in these cells, not of the liquid metal alone.
* Two such cells are connected when they share a face (connectivity 6, the default). With
  connectivity 26 an edge or a corner is enough. At any one time 6 gives at least as many regions
  as 26, and at least as many without a riser cell, because every region with 26 consists of
  whole regions with 6. This does not hold for the numbers over a whole run: with 26, two bodies
  that touch at an edge are one region that can split later, and each part counts again.
* The regions are **labeled** at time zero, after every ``every_steps``-th step, and at the end
  of the run. Labels, and with them the numbers of regions that begin at the same time, are in
  the order of the lowest linear cell index of the regions.

How a region is followed
------------------------

A region at one labeling and a region at the next one are related when they share a cell.

* Related to each other and to nothing else: the same region, whether it shrank or grew.
* Related to several later regions: it **split**. It ends, and each part begins as a new region.
* Several regions related to one later region: they **merged**, because metal between them
  melted again. They end, and a new region begins. When one of them split in the same step, the
  split is recorded as well, and the merged region is one of its parts, with its whole volume.
* Related to no later region: it is **solid**.
* A region related to no earlier one is metal that **melted again** after it was solid. So is
  one that seems to be an old region moved to other cells.

Time of an event
----------------

An event has the time of the labeling that shows it, the end of a step. It happened after the
last time the old state was seen, which is recorded next to it (``seen_s``). Between the two
nothing is known: a part that separates and freezes within that time is not seen as a part, and
the region only shrinks. ``every_steps`` above 1 makes that time longer: splits and frozen
risers are found later and with fewer cells left, some are missed, and the last-to-freeze regions
are larger. Metal that melts and freezes again between two labelings is not seen at all.

Isolated regions
----------------

A region is **isolated** while it holds no riser cell that is not solid. Each time a region
comes into that state, an :class:`Isolation` records the time, the cells left then, and one
:class:`IsolationCause`:

* ``no_riser``: it was there at time zero without a riser cell. All of a casting without any
  riser is such a region.
* ``cut_off``: it is a part of a split. The region that split held a riser cell, and so does
  another part.
* ``riser_froze``: the last riser cell of the region was solid while other cells were not. No
  split is needed. The cause is the same when the region split or merged in that same step and
  none of the parts holds a riser cell.
* ``remelted``: solid metal melted again, without a riser cell.
* ``inherited``: it came, by a split or a merge, from regions that were all isolated already.
  Its ``parents`` lead to the event that took the riser away; the split did not.

When a riser cell melts again in an isolated region, the region has a riser again. The record
stays and gets that time as ``fed_again_s``; if the riser cell freezes once more, a second record
follows. :attr:`LiquidRegion.isolated` says whether there is any record. A region in which the
riser and all the rest were solid at the same labeling was never seen isolated and has none.

A region and the parts it split into can all be isolated, and each is in
:attr:`LiquidRegionsResult.isolated_regions`. They hold the same metal at different times, so
their volumes must not be added up. The volumes of the parts of one split can be.

One riser cell that is not fully solid is enough for a region not to count as isolated, however
little liquid is left in it. Such a region is therefore not shown to be fed, and an empty list of
isolated regions is no sign of a sound casting.

An isolated region is a result of the thermal calculation. It is not a verdict on porosity, and
no warning is given for it. No region is left out because it is small: on a voxel grid a region
of one or two cells can be an effect of the grid, and its cell count is given to judge that.

Last-to-freeze region
---------------------

The cells of a region that were still not solid the last time it was seen, before all of it was
solid. They are connected, but they may be many: whatever was left at that labeling belongs to
them, for example the whole middle of an even plate. The exact time of each is in
``SolidificationResult.solidification_time_s``. The centroid of a curved set of cells can lie
outside of it.

A region that split or merged has none; its parts have. A region that is not solid when the run
ends has none either, and a warning gives the volume that is left (rule 11). When metal melts
again after its region was solid, a later region covers it.

Limits
------

The regions are as good as the run they come from: a wall with few voxels and the staircase of
an oblique surface change when and where the liquid is cut, and a neck thinner than a voxel or
two can close too early or not exist on the grid.

Memory
------

Held during a run: two bytes per cell of the box around the metal for the states, one for the
metal, one more if there is a riser, and four per cell of the box around the liquid for the
labels. Regions are labeled only when the set of cells that are not solid changed.

Measured on a cube of 128 x 128 x 128 metal cells, with a riser, as the most memory held at one
time per metal cell: 10 to 20 bytes at the first labeling and 20 to 25 at a split, more the more
of the metal is riser, and 9 at a step without a change. A region that becomes solid takes about
80 bytes more for each of its last cells for a moment. That is little when a few cells are left,
and about 90 bytes per metal cell in all when the whole cube becomes solid between two labelings.

The result keeps :attr:`LastToFreeze.cells`, eight bytes for each last cell of every region.

Time
----

:meth:`LiquidRegions.step_duration_s` measures the time of a labeling of all the metal. Steps in
which no cell became solid take less, and so do the later ones, with less metal to label. A step in
which a region begins or ends takes several times longer, and far longer when there are thousands of
regions, because each is worked out. Such steps are few in a run: the mean of a step stayed below
the measured time in all of 20 runs until the metal was solid. A run of a few steps can take more.
"""

from __future__ import annotations

import math
import statistics
import time
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import cm3_text
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain
from mrfoundry.solid.observers import ObservedRun, ObservedStep, ObserverReport
from mrfoundry.solid.update_step import ThermalState

__all__ = [
    "LIQUID_REGIONS_VERSION",
    "OPEN_REGIONS_QUANTITY",
    "Isolation",
    "IsolationCause",
    "LastToFreeze",
    "LiquidRegion",
    "LiquidRegions",
    "LiquidRegionsResult",
    "RegionEnd",
    "RegionOrigin",
    "RegionSplit",
    "label_regions",
]

LIQUID_REGIONS_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same run would give other regions."""

OPEN_REGIONS_QUANTITY: Final = "liquid_regions_not_solid_volume_m3"
"""Quantity of the warning that the run ended before all regions were solid."""

_BYTES_PER_BOX_CELL: Final = 25
"""Most memory held at one time per cell of the box around the metal; the highest figure for a split
in the module docstring. A numerical parameter."""

_PIECES: Final = 32
"""Pieces, at least, into which the box around the liquid is cut to look for the casting cells of
its regions, unless a row of it is longer than a piece. A numerical parameter: more pieces need less
memory."""

_TIMED_LABELINGS: Final = 3
"""Labelings that are timed for :meth:`LiquidRegions.step_duration_s`. A numerical parameter: the
median leaves out the first one, which also warms up the caches."""

# The connectivities of ADR 0014, as the number of coordinates in which a neighbor may differ.
_STEPS_TO_NEIGHBOR: Final = {6: 1, 26: 3}

type BoolArray = NDArray[np.bool_]
type IndexArray = NDArray[np.intp]
type FloatArray = NDArray[np.float64]
type LabelArray = NDArray[np.int32]


class RegionOrigin(StrEnum):
    """How a region began."""

    START = "start"
    """It was there at time zero."""
    SPLIT = "split"
    """It is a part of a region that split."""
    MERGE = "merge"
    """Several regions became one."""
    REMELT = "remelt"
    """Solid metal melted again."""


class RegionEnd(StrEnum):
    """How a region ended."""

    SOLID = "solid"
    """All of it was solid."""
    SPLIT = "split"
    """It fell apart into several regions."""
    MERGED = "merged"
    """It became one with another region."""


class IsolationCause(StrEnum):
    """Why a region held no riser cell that was not solid (module docstring)."""

    NO_RISER = "no_riser"
    """It had none at time zero."""
    CUT_OFF = "cut_off"
    """A split separated it from the part with the riser."""
    RISER_FROZE = "riser_froze"
    """Its riser froze first."""
    REMELTED = "remelted"
    """It is solid metal that melted again."""
    INHERITED = "inherited"
    """All regions it came from were isolated already."""


@dataclass(frozen=True)
class Isolation:
    """A region came to hold no riser cell that was not solid.

    Attributes:
        cause: why.
        seen_s: the last time the state before was seen; ``None`` for a region at time zero.
        time_s: the time of the labeling that showed the region without a riser cell.
        cell_count: number of cells of the region at ``time_s``.
        volume_m3: volume of the metal in these cells.
        centroid_m: mean of their centers, in the coordinates of the model.
        casting_cell_count: how many of them are cells of the casting; the others are gating.
        casting_center_m: center of the one of these casting cells that is nearest to the mean of
            their centers, so that it lies in the metal of the region; ``None`` without any.
        fed_again_s: the time of the labeling at which the region held a riser cell again,
            because one melted; ``None`` if that did not happen before the region ended.
    """

    cause: IsolationCause
    seen_s: float | None
    time_s: float
    cell_count: int
    volume_m3: float
    centroid_m: tuple[float, float, float]
    casting_cell_count: int
    casting_center_m: tuple[float, float, float] | None
    fed_again_s: float | None = None


@dataclass(frozen=True, eq=False)
class LastToFreeze:
    """The cells of a region that froze last (module docstring, "Last-to-freeze region").

    Attributes:
        cells: their linear indices in the grid of the run, increasing; read-only.
        volume_m3: volume of the metal in these cells.
        centroid_m: mean of the cell centers, in the coordinates of the model.
        seen_s: the last time these cells were seen not solid.
        solid_by_s: the time by which all of them were solid.
    """

    cells: IndexArray
    volume_m3: float
    centroid_m: tuple[float, float, float]
    seen_s: float
    solid_by_s: float

    @property
    def cell_count(self) -> int:
        """Number of cells."""
        return int(self.cells.size)


@dataclass(frozen=True, eq=False)
class LiquidRegion:
    """One region from its beginning to its end.

    Attributes:
        number: its place in :attr:`LiquidRegionsResult.regions`.
        origin: how it began.
        parents: numbers of the regions it came from.
        start_s: the time of the labeling at which it began.
        start_cell_count: number of its cells then.
        start_volume_m3: volume of the metal in these cells.
        start_centroid_m: mean of their centers, in the coordinates of the model.
        start_riser_cell_count: how many of them were riser cells.
        isolations: when and why it was without a riser cell that was not solid, by time; empty
            if it always held one.
        end: how it ended; ``None`` if it was not solid when the run ended.
        end_s: the time of the labeling that showed its end, or ``None``.
        last_to_freeze: its last cells, if it ended solid.
    """

    number: int
    origin: RegionOrigin
    parents: tuple[int, ...]
    start_s: float
    start_cell_count: int
    start_volume_m3: float
    start_centroid_m: tuple[float, float, float]
    start_riser_cell_count: int
    isolations: tuple[Isolation, ...]
    end: RegionEnd | None
    end_s: float | None
    last_to_freeze: LastToFreeze | None

    @property
    def isolated(self) -> bool:
        """Whether it was isolated at any time (module docstring)."""
        return bool(self.isolations)


@dataclass(frozen=True, eq=False)
class RegionSplit:
    """A region fell apart.

    Attributes:
        region: number of the region that split.
        seen_s: the last time it was seen in one piece.
        time_s: the time of the labeling that showed the parts.
        parts: the parts; their volumes at that time are ``start_volume_m3``.
    """

    region: int
    seen_s: float
    time_s: float
    parts: tuple[LiquidRegion, ...]


@dataclass(frozen=True, eq=False)
class LiquidRegionsResult:
    """The regions of a run.

    Attributes:
        regions: all regions, in the order in which they began; those that began at the same
            time in the order of their lowest cell.
        splits: all splits, by time and then in the order of the lowest cell of the region.
        end_time_s: the end of the run.
        connectivity: 6 or 26.
        every_steps: number of steps from one labeling to the next.
    """

    regions: tuple[LiquidRegion, ...]
    splits: tuple[RegionSplit, ...]
    end_time_s: float
    connectivity: int
    every_steps: int

    @property
    def isolated_regions(self) -> tuple[LiquidRegion, ...]:
        """The regions that were isolated at any time.

        A region and the parts it split into can all be here. They hold the same metal, so adding
        up their volumes counts it more than once.
        """
        return tuple(region for region in self.regions if region.isolated)


def label_regions(mask: BoolArray, connectivity: int) -> tuple[LabelArray, int]:
    """Label the connected cells of a 3-D ``mask``; also returns the number of labels.

    Labels count from 1 in the order of the lowest linear index of each region; 0 is outside.
    SciPy gives them in this order without promising it, so a test compares it with a search.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    structure = ndimage.generate_binary_structure(3, _STEPS_TO_NEIGHBOR[connectivity])
    labels, count = ndimage.label(mask, structure=structure, output=np.int32)
    return labels, int(count)


@dataclass(eq=False)
class _Labeling:
    """The labels at one time, on the box around the liquid."""

    low: tuple[int, ...]
    """First cell of the box, within the box around the metal."""
    labels: LabelArray
    riser_cells: IndexArray
    """Number of riser cells of each label; entry 0 has no meaning."""
    regions: IndexArray
    """Number of the region of each label; entry 0 has no meaning."""

    @property
    def count(self) -> int:
        return self.regions.size - 1


@dataclass(eq=False)
class _Track:
    """What is known of a region so far."""

    origin: RegionOrigin
    parents: tuple[int, ...]
    start_s: float
    cell_count: int
    volume_m3: float
    centroid_m: tuple[float, float, float]
    riser_cell_count: int
    isolations: list[Isolation] = field(default_factory=list)
    end: RegionEnd | None = None
    end_s: float | None = None
    last: LastToFreeze | None = None


@dataclass(eq=False)
class _Watch:
    """The state of the observer during one run."""

    run: ObservedRun
    solid_j_per_m3: float
    box: tuple[slice, ...]
    """The box around the metal."""
    metal: BoolArray
    riser: BoolArray | None
    """Riser cells within that box, or ``None`` without any."""
    labeled: BoolArray
    """Cells that were not solid at the last labeling."""
    now: BoolArray
    """Cells that are not solid at ``now_s``."""
    labeling: _Labeling
    now_s: float = 0.0
    seen_s: float | None = None
    """The last time the cells were compared with ``labeled``; ``None`` before time zero."""
    step_count: int = 0
    tracks: list[_Track] = field(default_factory=list)
    splits: list[tuple[int, float, float, tuple[int, ...]]] = field(default_factory=list)


class LiquidRegions:
    """Follows the regions of metal that is not solid during a run (module docstring).

    Args:
        connectivity: 6 (cells that share a face) or 26 (an edge or a corner is enough).
        every_steps: label the regions after every so many steps. The end of the run is always
            labeled.
        name: name in the provenance; give another one to watch a run with both connectivities.
    """

    def __init__(
        self, *, connectivity: int = 6, every_steps: int = 1, name: str = "liquid_regions"
    ) -> None:
        for setting, value in (("connectivity", connectivity), ("every_steps", every_steps)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{setting} must be an integer, not {value!r}")
        if connectivity not in _STEPS_TO_NEIGHBOR:
            raise ValueError(f"connectivity must be 6 or 26, not {connectivity}")
        if every_steps < 1:
            raise ValueError(f"every_steps must be at least 1, not {every_steps}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"name must be a text that is not blank, not {name!r}")
        self._connectivity = connectivity
        self._every_steps = every_steps
        self._name = name
        self._watch: _Watch | None = None
        self._result: LiquidRegionsResult | None = None

    @property
    def name(self) -> str:
        """Name in the provenance."""
        return self._name

    @property
    def result(self) -> LiquidRegionsResult:
        """The regions of the last run that called ``finish``; use them only if it returned.

        A run that is refused before ``start`` leaves the regions of the one before.

        Raises:
            RuntimeError: before a run has finished, or when a started one ended with an error.
        """
        if self._result is None:
            raise RuntimeError("there is no complete run to report on")
        return self._result

    def memory_bytes(self, domain: MaterialDomain) -> int:
        """Most memory held at one time during a run on ``domain``, with a mask of all its cells.

        It can be more when a large part of the metal becomes solid between two labelings, above all
        with a large ``every_steps`` (module docstring, "Memory"), or when the metal is in very many
        separate parts: 64 cells or less in each were seen to need more. A bar of one or two cells
        across took up to five times as much, about 130 bytes per cell.
        """
        metal = np.isin(domain.material_ids, domain.table.metal_ids)
        if not np.any(metal):
            return domain.cell_count
        box = _box_around(metal)
        box_cells: int = math.prod(side.stop - side.start for side in box)
        return domain.cell_count + _BYTES_PER_BOX_CELL * box_cells

    def step_duration_s(self, domain: MaterialDomain) -> float:
        """Wall-clock time per step of a run on ``domain``, measured on this machine.

        As if some metal became solid in every step while nearly all of it is liquid. The mean of a
        whole run is normally below it, a single step is not (module docstring, "Time"). It holds no
        more memory than a run on ``domain``.
        """
        metal = np.isin(domain.material_ids, domain.table.metal_ids)
        if not np.any(metal):
            return 0.0
        box = _box_around(metal)
        metal = metal[box].copy()
        riser = np.isin(domain.material_ids[box], domain.table.ids_of(MaterialCategory.RISER))
        enthalpy = np.ones(domain.shape)
        now, before = np.zeros_like(metal), metal.copy()
        labeling = _labeling(before, riser, self._connectivity)
        looks_s, labelings_s = [], []
        for _ in range(_TIMED_LABELINGS):
            begin = time.perf_counter()
            np.greater(enthalpy[box], 0.0, out=now)
            now &= metal
            np.array_equal(now, before)
            looked = time.perf_counter()
            new = _labeling(now, riser, self._connectivity)
            _related(labeling, new)
            looks_s.append(looked - begin)
            labelings_s.append(time.perf_counter() - looked)
            labeling = new
        return statistics.median(looks_s) + statistics.median(labelings_s) / self._every_steps

    def start(self, run: ObservedRun) -> None:
        """See :meth:`StepObserver.start`."""
        self._result = None
        solid = run.metal_table.fully_solid_enthalpy_j_per_m3
        if solid is None:
            raise ValueError(f"the enthalpy at which {run.alloy.id} is fully solid is not known")
        shape = run.domain.shape
        metal = np.zeros(shape, dtype=np.bool_)
        metal.reshape(-1)[run.metal_cells] = True
        box = _box_around(metal)
        riser_ids = run.domain.table.ids_of(MaterialCategory.RISER)
        riser = np.isin(run.domain.material_ids[box], riser_ids)
        metal = metal[box].copy()  # lets go of the array over the whole domain
        self._watch = _Watch(
            run=run,
            solid_j_per_m3=solid,
            box=box,
            metal=metal,
            riser=riser if np.any(riser) else None,
            labeled=np.zeros_like(metal),
            now=np.zeros_like(metal),
            labeling=_nothing(),
        )

    def observe(self, step: ObservedStep) -> None:
        """See :meth:`StepObserver.observe`."""
        watch = self._watch
        assert watch is not None  # start comes first
        if watch.seen_s is None:
            _look(watch, step.old, step.start_s)
            self._label(watch)
        # Seen at every step, because any step can be the last one.
        _look(watch, step.new, step.end_s)
        watch.step_count += 1
        if watch.step_count % self._every_steps == 0:
            self._label(watch)

    def finish(self) -> ObserverReport:
        """See :meth:`StepObserver.finish`."""
        watch = self._watch
        assert watch is not None
        self._label(watch)
        regions = tuple(
            LiquidRegion(
                number=number,
                origin=track.origin,
                parents=track.parents,
                start_s=track.start_s,
                start_cell_count=track.cell_count,
                start_volume_m3=track.volume_m3,
                start_centroid_m=track.centroid_m,
                start_riser_cell_count=track.riser_cell_count,
                isolations=tuple(track.isolations),
                end=track.end,
                end_s=track.end_s,
                last_to_freeze=track.last,
            )
            for number, track in enumerate(watch.tracks)
        )
        self._result = LiquidRegionsResult(
            regions=regions,
            splits=tuple(
                RegionSplit(region, seen_s, time_s, tuple(regions[part] for part in parts))
                for region, seen_s, time_s, parts in watch.splits
            ),
            end_time_s=watch.now_s,
            connectivity=self._connectivity,
            every_steps=self._every_steps,
        )
        warnings = _open_warnings(watch)
        self._watch = None  # its arrays are as large as the casting
        return ObserverReport(
            warnings=warnings,
            provenance={
                "name": "mrfoundry.solid.liquid_regions",
                "version": LIQUID_REGIONS_VERSION,
                "connectivity": self._connectivity,
                "every_steps": self._every_steps,
            },
        )

    def _label(self, watch: _Watch) -> None:
        """Label the cells of ``watch.now`` and relate the regions to the last ones."""
        if watch.seen_s == watch.now_s:  # done already; ``now`` holds an older state since then
            return
        if not np.array_equal(watch.now, watch.labeled):
            old = watch.labeling
            new = _labeling(watch.now, watch.riser, self._connectivity)
            _follow(watch, old, new)
            watch.labeling = new
            watch.now, watch.labeled = watch.labeled, watch.now
        watch.seen_s = watch.now_s


def _labeling(now: BoolArray, riser: BoolArray | None, connectivity: int) -> _Labeling:
    """Label the cells of ``now``, on the box around the metal; they have no regions yet."""
    if not np.any(now):
        return _nothing()
    box = _box_around(now)
    labels, count = label_regions(now[box], connectivity)
    riser_cells = np.zeros(count + 1, dtype=np.intp)
    if riser is not None:
        riser_cells = np.bincount(labels[riser[box]], minlength=count + 1)
    return _Labeling(
        low=tuple(part.start for part in box),
        labels=labels,
        riser_cells=riser_cells,
        regions=np.full(count + 1, -1, dtype=np.intp),
    )


def _nothing() -> _Labeling:
    """The labeling without any region."""
    return _Labeling(
        low=(0, 0, 0),
        labels=np.zeros((0, 0, 0), dtype=np.int32),
        riser_cells=np.zeros(1, dtype=np.intp),
        regions=np.full(1, -1, dtype=np.intp),
    )


def _look(watch: _Watch, state: ThermalState, time_s: float) -> None:
    """Note which metal cells are not solid; values outside the metal have no meaning here."""
    np.greater(state.enthalpy_j_per_m3[watch.box], watch.solid_j_per_m3, out=watch.now)
    watch.now &= watch.metal
    watch.now_s = time_s


def _box_around(mask: BoolArray) -> tuple[slice, ...]:
    """The smallest box that holds all true cells of ``mask``; there must be one."""
    box = []
    for others in ((1, 2), (0, 2), (0, 1)):
        planes = np.flatnonzero(np.any(mask, axis=others))
        box.append(slice(int(planes[0]), int(planes[-1]) + 1))
    return tuple(box)


def _follow(watch: _Watch, old: _Labeling, new: _Labeling) -> None:
    """Give every label of ``new`` its region and end the regions that did not go on."""
    first, seen_s, now_s = watch.seen_s is None, watch.seen_s, watch.now_s
    before, after = _related(old, new)
    relatives_before = np.bincount(before, minlength=old.count + 1)
    relatives_after = np.bincount(after)

    same = (relatives_before[before] == 1) & (relatives_after[after] == 1)
    kept, still = before[same], after[same]
    new.regions[still] = old.regions[kept]
    fed_before, fed_now = old.riser_cells > 0, new.riser_cells > 0
    for label in still[~fed_before[kept] & fed_now[still]]:
        events = watch.tracks[new.regions[label]].isolations
        events[-1] = replace(events[-1], fed_again_s=now_s)
    lost = np.zeros(new.count + 1, dtype=np.bool_)
    lost[still] = fed_before[kept] & ~fed_now[still]
    begins = np.ones(new.count + 1, dtype=np.bool_)
    begins[still] = begins[0] = False
    if np.any(lost | begins):
        cell_counts, centroids_m = _sizes(watch, new)
        volumes_m3 = _volumes_m3(watch, new, cell_counts)
        casting = _casting_parts(watch, new, lost | (begins & ~fed_now))
    for label in np.flatnonzero(lost).tolist():
        event = _isolation(
            watch,
            IsolationCause.RISER_FROZE,
            int(cell_counts[label]),
            float(volumes_m3[label]),
            centroids_m[label],
            casting[label],
        )
        watch.tracks[new.regions[label]].isolations.append(event)

    came_from: defaultdict[int, list[int]] = defaultdict(list)
    became: defaultdict[int, list[int]] = defaultdict(list)
    for a, b in zip(before[~same].tolist(), after[~same].tolist(), strict=True):
        came_from[b].append(a)
        became[a].append(b)

    for label in np.flatnonzero(begins).tolist():
        parents = came_from[label]
        if first:
            origin = RegionOrigin.START
        elif not parents:
            origin = RegionOrigin.REMELT
        else:
            origin = RegionOrigin.SPLIT if len(parents) == 1 else RegionOrigin.MERGE
        track = _Track(
            origin=origin,
            parents=tuple(sorted(int(old.regions[parent]) for parent in parents)),
            start_s=now_s,
            cell_count=int(cell_counts[label]),
            volume_m3=float(volumes_m3[label]),
            centroid_m=centroids_m[label],
            riser_cell_count=int(new.riser_cells[label]),
        )
        if not fed_now[label]:
            fed_parents = [parent for parent in parents if fed_before[parent]]
            if first:
                cause = IsolationCause.NO_RISER
            elif not parents:
                cause = IsolationCause.REMELTED
            elif not fed_parents:
                cause = IsolationCause.INHERITED
            elif any(fed_now[part] for parent in fed_parents for part in became[parent]):
                cause = IsolationCause.CUT_OFF
            else:
                cause = IsolationCause.RISER_FROZE
            track.isolations.append(
                _isolation(
                    watch,
                    cause,
                    track.cell_count,
                    track.volume_m3,
                    track.centroid_m,
                    casting[label],
                )
            )
        new.regions[label] = len(watch.tracks)
        watch.tracks.append(track)

    if seen_s is None:
        return
    for label, parts in became.items():  # in the order of the old labels
        region = int(old.regions[label])
        track = watch.tracks[region]
        track.end_s = now_s
        if len(parts) == 1:
            track.end = RegionEnd.MERGED
            continue
        track.end = RegionEnd.SPLIT
        numbers = tuple(int(new.regions[part]) for part in parts)
        watch.splits.append((region, seen_s, now_s, numbers))
    gone = relatives_before == 0
    gone[0] = False
    for label, cells in _cells_of(watch, old, gone).items():
        track = watch.tracks[old.regions[label]]
        track.end, track.end_s = RegionEnd.SOLID, now_s
        cells.setflags(write=False)
        track.last = LastToFreeze(
            cells=cells,
            volume_m3=watch.run.problem.volume_of_m3(cells),
            centroid_m=_centroid_m(watch.run, cells),
            seen_s=seen_s,
            solid_by_s=now_s,
        )


def _isolation(
    watch: _Watch,
    cause: IsolationCause,
    cell_count: int,
    volume_m3: float,
    centroid_m: tuple[float, float, float],
    casting: tuple[int, tuple[float, float, float] | None],
) -> Isolation:
    """A region of that size holds no riser cell that is not solid now."""
    return Isolation(
        cause=cause,
        seen_s=watch.seen_s,
        time_s=watch.now_s,
        cell_count=cell_count,
        volume_m3=volume_m3,
        centroid_m=centroid_m,
        casting_cell_count=casting[0],
        casting_center_m=casting[1],
    )


def _casting_parts(
    watch: _Watch, labeling: _Labeling, wanted: BoolArray
) -> dict[int, tuple[int, tuple[float, float, float] | None]]:
    """Of each label that ``wanted`` marks, the number of casting cells and the center of the one
    nearest to their mean; of several, the one with the lowest index.

    Worked out in pieces of the box, in the order of the cells, so no index of every cell is held
    unless the metal is a thin bar.
    """
    found: dict[int, tuple[int, tuple[float, float, float] | None]] = {
        int(label): (0, None) for label in np.flatnonzero(wanted)
    }
    if not found:
        return found
    domain = watch.run.domain
    casting_ids = domain.table.ids_of(MaterialCategory.CASTING)
    low = [first + metal.start for first, metal in zip(labeling.low, watch.box, strict=True)]
    columns, layers = labeling.labels.shape[1:]
    # A plane of a plate that is thin along x is a large part of it, so planes are cut as well.
    rows = max(1, labeling.labels.size // (_PIECES * layers))
    spacing = np.array(domain.spacing_m)

    def pieces() -> Iterator[tuple[LabelArray, NDArray[np.float64]]]:
        """The labels of the wanted casting cells of each piece, and their cell indices."""
        for index, plane in enumerate(labeling.labels):
            for row in range(0, columns, rows):
                piece = plane[row : row + rows]
                first = low[1] + row
                ids = domain.material_ids[
                    low[0] + index, first : first + piece.shape[0], low[2] : low[2] + layers
                ]
                y, z = np.nonzero(wanted[piece] & np.isin(ids, casting_ids))
                indices = np.column_stack([np.full(y.size, index), y + row, z])
                yield piece[y, z], indices.astype(np.float64)

    counts = np.zeros(wanted.size, dtype=np.intp)
    totals = np.zeros((wanted.size, 3))
    for labels, cells in pieces():
        counts += np.bincount(labels, minlength=wanted.size)
        for axis in range(3):
            totals[:, axis] += np.bincount(labels, cells[:, axis], minlength=wanted.size)
    means = totals / np.maximum(counts, 1)[:, np.newaxis]
    nearest = np.full(wanted.size, np.inf)
    places = np.zeros((wanted.size, 3))
    for labels, cells in pieces():
        distances = np.sum(((cells - means[labels]) * spacing) ** 2, axis=1)
        order = np.lexsort((distances, labels))  # stable: the lowest index of equal ones is first
        first = order[np.flatnonzero(np.diff(labels[order], prepend=0))]
        first = first[distances[first] < nearest[labels[first]]]
        nearest[labels[first]] = distances[first]
        places[labels[first]] = cells[first]
    for label in found:
        if counts[label]:
            x, y, z = (np.array(domain.origin_m) + (places[label] + low + 0.5) * spacing).tolist()
            found[label] = (int(counts[label]), (x, y, z))
    return found


def _sizes(
    watch: _Watch, labeling: _Labeling
) -> tuple[IndexArray, list[tuple[float, float, float]]]:
    """Number of cells and centroid of each label; entry 0 has no meaning.

    Counted plane by plane along each axis, so no index of every cell is held.
    """
    cell_counts = np.zeros(labeling.count + 1, dtype=np.intp)
    centroids_m = []
    for axis, (low, metal) in enumerate(zip(labeling.low, watch.box, strict=True)):
        cell_counts[:] = 0
        total = np.zeros_like(cell_counts)
        for index, plane in enumerate(np.moveaxis(labeling.labels, axis, 0)):
            here = np.bincount(plane.reshape(-1), minlength=cell_counts.size)
            cell_counts += here
            total += index * here
        mean = total / np.maximum(cell_counts, 1)  # label 0 may have no cell
        domain = watch.run.domain
        position_m = (
            domain.origin_m[axis] + (mean + low + metal.start + 0.5) * domain.spacing_m[axis]
        )
        centroids_m.append(position_m.tolist())
    return cell_counts, list(zip(*centroids_m, strict=True))


def _volumes_m3(watch: _Watch, labeling: _Labeling, cell_counts: IndexArray) -> FloatArray:
    """The volume of the metal of each label, whose cells ``cell_counts`` gives."""
    return _metal_m3(watch, labeling.labels, labeling.low, cell_counts)


def _metal_m3(
    watch: _Watch, labels: NDArray[Any], low: Sequence[int], cell_counts: IndexArray
) -> FloatArray:
    """The volume of the metal of each value in ``labels``, a block that starts at ``low`` in the
    box around the metal. It counts the contents of the cells, not the cells."""
    problem = watch.run.problem
    contents = problem.metal_contents
    volumes = cell_counts.astype(np.float64) * problem.cell_volume_m3
    if contents is None:
        return volumes
    at = np.array(np.unravel_index(contents.cells, problem.shape))
    at -= np.array([part.start + first for part, first in zip(watch.box, low, strict=True)])[
        :, None
    ]
    inside = np.all((at >= 0) & (at < np.array(labels.shape)[:, None]), axis=0)
    own = np.zeros(len(contents.cells), dtype=np.int64)  # 0 is no region
    own[inside] = labels[tuple(at[:, inside])]
    return volumes + contents.sums(own, len(cell_counts)) * problem.cell_volume_m3


def _related(old: _Labeling, new: _Labeling) -> tuple[IndexArray, IndexArray]:
    """The pairs of an old and a new label that share a cell, by old and then new label."""
    low = np.maximum(old.low, new.low)
    high = np.minimum(
        np.add(old.low, old.labels.shape),
        np.add(new.low, new.labels.shape),
    )
    if np.any(high <= low):
        nothing = np.zeros(0, dtype=np.intp)
        return nothing, nothing
    base = new.count + 1
    # In place, because "a * b + c" holds two such arrays at one time where NumPy cannot use the
    # first one again, as on Windows.
    pair = _part(old, low, high).astype(np.intp)
    pair *= base
    pair += _part(new, low, high)
    pairs = (old.count + 1) * base
    if pairs <= pair.size:
        found = np.flatnonzero(np.bincount(pair.reshape(-1), minlength=pairs))
    else:  # so many regions that sorting the cells is cheaper than counting every pair
        found = np.unique(pair)
    before, after = np.divmod(found, base)
    both = (before > 0) & (after > 0)
    return before[both], after[both]


def _part(labeling: _Labeling, low: IndexArray, high: IndexArray) -> LabelArray:
    """The labels from cell ``low`` up to ``high`` of the box around the metal."""
    return labeling.labels[
        tuple(
            slice(int(a) - start, int(b) - start)
            for a, b, start in zip(low, high, labeling.low, strict=True)
        )
    ]


def _cells_of(watch: _Watch, labeling: _Labeling, wanted: BoolArray) -> dict[int, IndexArray]:
    """The linear cell indices in the domain of each label that ``wanted`` marks, increasing."""
    if not np.any(wanted):
        return {}
    flat = labeling.labels.reshape(-1)
    places = np.flatnonzero(wanted[flat])
    places = places[np.argsort(flat[places], kind="stable")]
    labels = flat[places]
    in_box = np.unravel_index(places, labeling.labels.shape)
    in_domain = tuple(
        index + start + metal.start
        for index, start, metal in zip(in_box, labeling.low, watch.box, strict=True)
    )
    cells = np.ravel_multi_index(in_domain, watch.run.domain.shape)
    starts = np.flatnonzero(np.diff(labels, prepend=0))
    ends = [*starts[1:].tolist(), labels.size]
    # Copies, so that a small region does not keep the cells of all others in memory.
    return {int(labels[a]): cells[a:b].copy() for a, b in zip(starts.tolist(), ends, strict=True)}


def _centroid_m(run: ObservedRun, cells: IndexArray) -> tuple[float, float, float]:
    """Mean of the centers of ``cells``."""
    x, y, z = (
        origin + (float(np.mean(index)) + 0.5) * spacing
        for origin, spacing, index in zip(
            run.domain.origin_m,
            run.domain.spacing_m,
            np.unravel_index(cells, run.domain.shape),
            strict=True,
        )
    )
    return x, y, z


def _open_warnings(watch: _Watch) -> tuple[RuleWarning, ...]:
    count = watch.labeling.count
    if count == 0:
        return ()
    everything = watch.labeling.labels > 0
    cells = np.array([0, np.count_nonzero(everything)])
    volume_m3 = float(_metal_m3(watch, everything, watch.labeling.low, cells)[1])
    return (
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=OPEN_REGIONS_QUANTITY,
            value=volume_m3,
            message=(
                f"{count} region{'' if count == 1 else 's'} of metal with "
                f"{cm3_text(volume_m3)} cm3 were not solid when the run ended at "
                f"{watch.now_s:.6g} s; where they freeze last, and whether they split "
                "before, is not known"
            ),
        ),
    )
