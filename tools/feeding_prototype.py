"""Prototype: shrinkage and feeding from the temperatures of a solidification run.

**A study, not a part of the program.** No result of mrFOUNDRY uses it. The derivation, the limits
and the numbers are in ``docs/measurements/feeding-from-simulation.md``.

:class:`FeedingLedger` keeps the metal of every cell while the cells freeze. All amounts are
volumes in units of one cell; one unit of metal is the mass that fills a cell when solid. A cell
holds ``solid`` and ``liquid`` metal. Solid metal takes up its own amount as volume, liquid metal
``liquid / d`` with the density ratio ``d`` of liquid to solid metal, which is below 1. What is
left of the cell is void.

The solver gives each cell the mass of a full solid cell. The solid fraction ``f`` it reports is
therefore the volume of solid metal in a cell that is kept full. Such a cell holds
``f + (1 - f) * d(f)``, and that amount grows while the cell freezes. The growth is what has to be
fed.

In each step the ledger takes the connected regions of cells through which metal can still flow,
lets their cells freeze, and spreads the liquid that is left over the cells of the same region
from the bottom up. No metal enters or leaves a region, so the metal of the casting is constant to
rounding, and the void at the end is the shrinkage of the metal that was poured.

The inputs of :class:`Shrinkage` have no default. The study has only fictitious ones.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import MaterialCategory, MaterialDomain
from mrfoundry.solid import EnthalpyTable, ObservedRun, ObservedStep, ObserverReport
from mrfoundry.solid.liquid_regions import label_regions

type FloatArray = NDArray[np.float64]
type BoolArray = NDArray[np.bool_]
type IndexArray = NDArray[np.intp]

CONNECTIVITY: Final = 6


class Donor(StrEnum):
    """Which cells of a region give the metal that the freezing cells need."""

    BOOKKEEPING = "bookkeeping"
    """None: every cell stays full. The volume is booked on the riser, or on the region."""
    HIGHEST = "highest"
    """The highest cells of the region, in the riser or not."""
    RISER_FIRST = "riser_first"
    """The highest riser cells; the casting only when its region has no liquid riser left."""


class Moving(StrEnum):
    """What leaves a cell that gives metal."""

    SLURRY = "slurry"
    """Liquid and solid together."""
    LIQUID = "liquid"
    """Liquid only; the solid stays where it formed."""


@dataclass(frozen=True)
class Shrinkage:
    """How the metal shrinks.

    Attributes:
        solidification: ``(rho_s - rho_l) / rho_s`` at the liquidus, the definition
            ``relative_to_solid_density`` of the material files.
        liquid_per_k: relative loss of density of the liquid per kelvin above the liquidus.
        split: points (solid fraction, share of the solidification shrinkage that has happened),
            from (0, 0) to (1, 1). The straight line is a liquid of constant density.
    """

    solidification: float
    liquid_per_k: float
    split: tuple[tuple[float, float], ...] = ((0.0, 0.0), (1.0, 1.0))

    def __post_init__(self) -> None:
        if not 0.0 <= self.solidification < 1.0:
            raise ValueError("solidification must lie from 0 to below 1")
        if not (math.isfinite(self.liquid_per_k) and self.liquid_per_k >= 0.0):
            raise ValueError("liquid_per_k must not be negative")
        points = np.array(self.split, dtype=np.float64)
        if (
            not np.all(np.isfinite(points))
            or tuple(points[0]) != (0.0, 0.0)
            or tuple(points[-1]) != (1.0, 1.0)
            or np.any(np.diff(points[:, 0]) <= 0.0)
            or np.any(np.diff(points[:, 1]) < 0.0)
        ):
            raise ValueError("split must rise from (0, 0) to (1, 1)")

    def liquid_density(self, solid_fraction: FloatArray, superheat_k: FloatArray) -> FloatArray:
        """Density of the liquid over that of the solid."""
        at, share = np.array(self.split, dtype=np.float64).T
        left = 1.0 - solid_fraction
        # Up to a hair below 1, where the quotient loses its digits.
        safe = np.maximum(left, 1e-9)
        open_share = 1.0 - np.interp(1.0 - safe, at, share)
        ratio = 1.0 - self.solidification * open_share / safe
        if np.any(ratio <= 0.0):
            raise ValueError("this split needs a liquid of no density")
        hot = 1.0 - self.liquid_per_k * superheat_k
        if np.any(hot <= 0.0):
            raise ValueError("liquid_per_k gives a liquid of no density at this superheat")
        return np.asarray(ratio * hot, dtype=np.float64)


@dataclass(frozen=True)
class FeedingModel:
    """One variant of the model.

    Attributes:
        shrinkage: the inputs of the alloy.
        donor: which cells give metal.
        moving: what leaves them.
        flow_limit: metal flows in a cell while its solid fraction is below this.
        up_axis, up_sign: the direction against gravity.
    """

    shrinkage: Shrinkage
    donor: Donor = Donor.HIGHEST
    moving: Moving = Moving.SLURRY
    flow_limit: float = 1.0
    up_axis: int = 2
    up_sign: int = 1

    def __post_init__(self) -> None:
        if not 0.0 < self.flow_limit <= 1.0:
            raise ValueError("flow_limit must lie above 0 and at most at 1")
        if self.up_axis not in (0, 1, 2) or self.up_sign not in (-1, 1):
            raise ValueError("up_axis must be 0, 1 or 2 and up_sign 1 or -1")


@dataclass(eq=False)
class _Regions:
    """The regions of one labeling, with their cells in the order in which they fill."""

    cells: IndexArray
    """Positions among the metal cells: by region, and in it from the first to fill to the last."""
    region: IndexArray
    """Region of each, from 0."""
    count: int
    layer: IndexArray
    """Layer of each: cells of one region and one height."""
    layer_region: IndexArray
    first_layer: IndexArray
    """First layer of the region of each layer."""
    has_riser: BoolArray


class FeedingLedger:
    """The metal in every cell (module docstring).

    Args:
        domain: the grid.
        table: enthalpy curve of the alloy; it must have a solid fraction.
        cells: flat indices of the metal cells, increasing.
        enthalpy_j_per_m3: their enthalpy at time zero.
        model: the variant.
    """

    def __init__(
        self,
        domain: MaterialDomain,
        table: EnthalpyTable,
        cells: IndexArray,
        enthalpy_j_per_m3: FloatArray,
        model: FeedingModel,
    ) -> None:
        if table.node_solid_fraction is None or table.fully_liquid_enthalpy_j_per_m3 is None:
            raise ValueError("the alloy has no solid fraction")
        self.domain, self.model, self.cells = domain, model, cells
        self._table = table
        self._liquidus_k = float(table.temperature_k(table.fully_liquid_enthalpy_j_per_m3))
        self._place = np.unravel_index(cells, domain.shape)
        height = self._place[model.up_axis]
        self.height = height if model.up_sign > 0 else height.max() - height
        ids = domain.material_ids.reshape(-1)[cells]
        self.riser: BoolArray = np.isin(ids, domain.table.ids_of(MaterialCategory.RISER))
        self.casting: BoolArray = np.isin(ids, domain.table.ids_of(MaterialCategory.CASTING))
        self.fraction, self._density = self._state(enthalpy_j_per_m3)
        self.solid = self.fraction.copy()
        self.liquid = (1.0 - self.solid) * self._density
        self.poured = float(np.sum(self.solid + self.liquid))
        self.booked_on_riser = 0.0
        """Volume the riser gave, in cells; only with :attr:`Donor.BOOKKEEPING`."""
        self.owed = np.zeros(cells.size)
        """Void of the regions without a riser, in cells; only with that donor."""
        self.active = self.fraction < model.flow_limit
        self._regions: _Regions | None = None

    # --- one step ---------------------------------------------------------------------------

    def advance(self, enthalpy_j_per_m3: FloatArray) -> None:
        """Take in the enthalpy of the metal cells after a step."""
        new, density = self._state(enthalpy_j_per_m3)
        # Metal that was closed and melts again belongs to its region from this step on.
        limit = self.model.flow_limit
        reopened = (self.fraction >= limit) & (new < limit) & (self.solid + self.liquid > 0.0)
        if np.any(reopened & ~self.active):
            self.active = self.active | reopened
            self._regions = None
        if self._regions is None:
            self._regions = self._label()
        regions = self._regions
        at = regions.cells
        if at.size:
            before = self.solid[at] + self.liquid[at]
            if self.model.donor is Donor.BOOKKEEPING:
                self._keep_full(regions, new, density, before)
            elif self.model.moving is Moving.SLURRY:
                full = new[at] + (1.0 - new[at]) * density[at]
                fill = self._from_below(regions, before, full)
                self.solid[at] = fill * new[at]
                self.liquid[at] = fill * full - self.solid[at]
            else:
                self._freeze_and_drain(regions, new, density)
        self._density, self.fraction = density, new
        active = new < self.model.flow_limit
        if self.model.donor is not Donor.BOOKKEEPING:
            active &= self.liquid > 0.0
        if not np.array_equal(active, self.active):
            self.active = active
            self._regions = None

    def _state(self, enthalpy: FloatArray) -> tuple[FloatArray, FloatArray]:
        """Solid fraction up to the flow limit, and the density of the liquid there."""
        fraction = np.minimum(self._table.solid_fraction(enthalpy), self.model.flow_limit)
        superheat = np.maximum(self._table.temperature_k(enthalpy) - self._liquidus_k, 0.0)
        return fraction, self.model.shrinkage.liquid_density(fraction, superheat)

    def _keep_full(
        self, regions: _Regions, new: FloatArray, density: FloatArray, before: FloatArray
    ) -> None:
        at = regions.cells
        self.solid[at] = new[at]
        self.liquid[at] = (1.0 - new[at]) * density[at]
        added = self.solid[at] + self.liquid[at] - before
        needed = np.bincount(regions.region, added, regions.count)
        self.booked_on_riser += float(np.sum(needed[regions.has_riser]))
        needed[regions.has_riser] = 0.0
        # The debt of a region stays with the cells that are still open, and so ends up in those
        # that freeze last.
        debt = needed + np.bincount(regions.region, self.owed[at], regions.count)
        still = (new[at] < self.model.flow_limit).astype(np.float64)
        still_open = np.bincount(regions.region, still, regions.count)
        weight = np.where(still_open[regions.region] > 0.0, still, 1.0)
        total = np.bincount(regions.region, weight, regions.count)
        self.owed[at] = debt[regions.region] * weight / total[regions.region]

    def _freeze_and_drain(self, regions: _Regions, new: FloatArray, density: FloatArray) -> None:
        at, region, count = regions.cells, regions.region, regions.count
        old, solid, liquid = self.fraction[at], self.solid[at], self.liquid[at]
        melting = new[at] < old
        kept = np.divide(new[at], old, out=np.ones_like(old), where=melting)
        melted = solid * (1.0 - kept)
        solid, liquid = solid - melted, liquid + melted
        # A full cell has solid == fraction. In one that is not full, the same share of the liquid
        # freezes.
        space = 1.0 - solid
        filled = np.divide(
            liquid, space * self._density[at], out=np.zeros_like(space), where=space > 0
        )
        share = np.divide(new[at] - old, 1.0 - old, out=np.zeros_like(old), where=~melting)
        wanted = filled * space * share
        there = np.bincount(region, liquid, count)
        needed = np.bincount(region, wanted, count)
        # When there is too little liquid for all, the highest cells go without.
        short = needed > there
        served = self._fill(regions, np.where(short, there, needed), wanted)
        freezing = np.where(short[region], served, 1.0) * wanted
        solid = solid + freezing
        left = np.where(short, 0.0, there - needed)
        room = np.where(new[at] < 1.0, np.maximum(1.0 - solid, 0.0) * density[at], 0.0)
        fill = self._fill(regions, left, room)
        self.solid[at], self.liquid[at] = solid, fill * room
        # Metal that melted again needs more room; what finds none stays in the last cell.
        rest = left - np.bincount(region, self.liquid[at], count)
        stuck = rest > 1e-12 * left
        if np.any(stuck):
            ends = np.searchsorted(region, np.flatnonzero(stuck), side="right") - 1
            self.liquid[at[ends]] += rest[stuck]

    def _from_below(self, regions: _Regions, amount: FloatArray, room: FloatArray) -> FloatArray:
        return self._fill(regions, np.bincount(regions.region, amount, regions.count), room)

    def _fill(self, regions: _Regions, amount: FloatArray, room: FloatArray) -> FloatArray:
        """How full each cell is when ``amount`` per region fills ``room`` from the first layer.

        Above 1 in the last layer when a region has more metal than room, which happens only when
        metal melted again or became hotter.
        """
        layers = regions.layer_region.size
        in_layer = np.bincount(regions.layer, room, layers)
        up_to = np.cumsum(in_layer)
        below = up_to - in_layer
        below = below - below[regions.first_layer]
        last = np.append(regions.layer_region[1:] != regions.layer_region[:-1], True)
        rest = amount[regions.layer_region] - below
        fill = np.divide(rest, in_layer, out=np.zeros(layers), where=in_layer > 0.0)
        fill = np.where(last, np.maximum(fill, 0.0), np.clip(fill, 0.0, 1.0))
        return np.asarray(fill[regions.layer])

    def _label(self) -> _Regions:
        chosen = np.flatnonzero(self.active)
        mask = np.zeros(self.domain.shape, dtype=np.bool_)
        mask.reshape(-1)[self.cells[chosen]] = True
        labels, count = label_regions(mask, CONNECTIVITY)
        region = labels.reshape(-1)[self.cells[chosen]].astype(np.intp) - 1
        riser = self.riser[chosen]
        key = self.height[chosen]
        if self.model.donor is Donor.RISER_FIRST:
            key = key + np.where(riser, self.height.max() + 1, 0)
        order = np.lexsort((key, region))
        region, key = region[order], key[order]
        starts = np.ones(order.size, dtype=np.bool_)
        starts[1:] = (region[1:] != region[:-1]) | (key[1:] != key[:-1])
        layer = np.cumsum(starts) - 1
        layer_region = region[starts]
        first = np.searchsorted(layer_region, np.arange(count))
        return _Regions(
            cells=chosen[order],
            region=region,
            count=count,
            layer=layer,
            layer_region=layer_region,
            first_layer=first[layer_region],
            has_riser=np.bincount(region, riser[order], count) > 0,
        )

    # --- what it holds ----------------------------------------------------------------------

    @property
    def imbalance(self) -> float:
        """Metal now minus metal poured, over the metal poured."""
        now = float(np.sum(self.solid + self.liquid))
        booked = self.booked_on_riser + float(np.sum(self.owed))
        return (now - booked - self.poured) / self.poured

    def open_void(self) -> FloatArray:
        """Void of each cell that metal could not fill while it could still flow, in cells."""
        if self.model.donor is Donor.BOOKKEEPING:
            return self.owed.copy()
        return np.asarray(1.0 - self.solid - self.liquid / self._density)

    def late_void(self) -> FloatArray:
        """Void from the liquid that freezes above the flow limit, in cells."""
        return np.asarray(self.liquid / self._density - self.liquid)


@dataclass(frozen=True)
class RiserPipe:
    """The pipe of the riser and the cavities of the casting, lengths in m and volumes in m3.

    Attributes:
        sink_m: from the top of the riser to the lowest riser cell that is at least half empty.
            With several risers, that of the riser with the smallest margin.
        margin_m: from there to the lowest cell of that riser. It is no proof of sound metal:
            cells less than half empty may lie in it, above all with :attr:`Moving.LIQUID`.
        riser_void_m3, casting_void_m3: void that metal could have filled. With
            :attr:`Donor.BOOKKEEPING` the riser can give more than it holds.
        other_void_m3: the same in metal that is neither, such as the gating.
        late_void_m3: void from metal that freezes above the flow limit, everywhere.
        lowest_casting_void_m: from the bottom of the lowest riser down to the lowest casting cell
            that is at least half empty; ``None`` without such a cell or without a riser.
    """

    sink_m: float
    margin_m: float
    riser_void_m3: float
    casting_void_m3: float
    other_void_m3: float
    late_void_m3: float
    lowest_casting_void_m: float | None


def riser_pipe(ledger: FeedingLedger) -> RiserPipe:
    """What an engineer reads off a finished ledger."""
    domain, axis = ledger.domain, ledger.model.up_axis
    width, cell = domain.spacing_m[axis], domain.cell_volume_m3
    void, riser, casting = ledger.open_void(), ledger.riser, ledger.casting
    booked = ledger.model.donor is Donor.BOOKKEEPING
    riser_void = ledger.booked_on_riser if booked else float(np.sum(void[riser]))
    sink = margin = 0.0
    lowest_casting: float | None = None
    if np.any(riser):
        mask = np.zeros(domain.shape, dtype=np.bool_)
        mask.reshape(-1)[ledger.cells[riser]] = True
        labels, count = label_regions(mask, CONNECTIVITY)
        body = labels.reshape(-1)[ledger.cells]
        found = []
        for number in range(1, count + 1):
            own = body == number
            height = ledger.height[own]
            low, high = int(height.min()), int(height.max())
            if booked:
                # A flat surface that sinks through the whole section; the bookkeeping does not
                # know which riser gave, so each gives in proportion to its size.
                layers = np.bincount(height - low)[::-1].astype(np.float64)
                taken = np.concatenate([[0.0], np.cumsum(layers)])
                gave = riser_void * height.size / np.count_nonzero(riser)
                depth = float(np.interp(gave, taken, np.arange(taken.size))) * width
            else:
                empty = height[void[own] >= 0.5]
                depth = (high + 1 - int(empty.min())) * width if empty.size else 0.0
            found.append(((high + 1 - low) * width - depth, depth))
        margin, sink = min(found)
        empty = ledger.height[casting & (void >= 0.5)]
        if empty.size:
            lowest_casting = (int(ledger.height[riser].min()) - int(empty.min())) * width
    return RiserPipe(
        sink_m=sink,
        margin_m=margin,
        riser_void_m3=riser_void * cell,
        casting_void_m3=float(np.sum(void[casting])) * cell,
        other_void_m3=float(np.sum(void[~casting & ~riser])) * cell,
        late_void_m3=float(np.sum(ledger.late_void())) * cell,
        lowest_casting_void_m=lowest_casting,
    )


def pipe_depth_m(ledger: FeedingLedger, area_m2: float) -> float:
    """From the top of the riser to the lowest layer in which the void of the riser has that area.

    The tip of a pipe has no depth of its own: on a finer grid it is thinner and deeper. For one
    riser, and not for :attr:`Donor.BOOKKEEPING`, which has no pipe.
    """
    if ledger.model.donor is Donor.BOOKKEEPING or not np.any(ledger.riser):
        raise ValueError("a depth needs a riser and a donor that empties cells")
    domain, axis = ledger.domain, ledger.model.up_axis
    face_m2 = domain.cell_volume_m3 / domain.spacing_m[axis]
    height = ledger.height[ledger.riser]
    low, high = int(height.min()), int(height.max())
    void_m2 = np.bincount(height - low, ledger.open_void()[ledger.riser]) * face_m2
    wide = np.flatnonzero(void_m2 >= area_m2)
    return (high + 1 - low - int(wide[0])) * domain.spacing_m[axis] if wide.size else 0.0


@dataclass(eq=False)
class FeedingObserver:
    """Keeps a ledger during a run of the solver; see ``mrfoundry.solid.observers``.

    Attributes:
        model: the variant.
        every_steps: how many steps of the run make one step of the ledger.
        name: name in the provenance; one run can carry several variants.
        history: time and :attr:`FeedingLedger.open_void` in the riser and in the casting, in
            cells, after every step of the ledger.
    """

    model: FeedingModel
    every_steps: int = 1
    name: str = "feeding_prototype"
    history: list[tuple[float, float, float]] = field(default_factory=list)
    _ledger: FeedingLedger | None = None
    _run: ObservedRun | None = None
    _steps: int = 0

    @property
    def ledger(self) -> FeedingLedger:
        """The ledger of the last run."""
        if self._ledger is None:
            raise RuntimeError("no run was observed")
        return self._ledger

    def __post_init__(self) -> None:
        if self.every_steps < 1:
            raise ValueError("every_steps must be at least 1")

    def start(self, run: ObservedRun) -> None:
        """See ``StepObserver.start``."""
        self._run, self._ledger, self._steps, self.history = run, None, 0, []

    def observe(self, step: ObservedStep) -> None:
        """See ``StepObserver.observe``."""
        run = self._run
        assert run is not None
        if self._ledger is None:
            start = step.old.enthalpy_j_per_m3.reshape(-1)[run.metal_cells]
            self._ledger = FeedingLedger(
                run.domain, run.metal_table, run.metal_cells, start, self.model
            )
        self._steps += 1
        self._last = step.new.enthalpy_j_per_m3.reshape(-1)[run.metal_cells], step.end_s
        if self._steps % self.every_steps == 0:
            self._advance()

    def finish(self) -> ObserverReport:
        """See ``StepObserver.finish``."""
        if self._steps % self.every_steps:
            self._advance()
        return ObserverReport(provenance={"name": "feeding_prototype", "status": "study"})

    def _advance(self) -> None:
        ledger = self.ledger
        enthalpy, time_s = self._last
        ledger.advance(enthalpy)
        void, riser = ledger.open_void(), ledger.riser
        in_riser = ledger.booked_on_riser + float(np.sum(void[riser]))
        self.history.append((time_s, in_riser, float(np.sum(void[~riser]))))
