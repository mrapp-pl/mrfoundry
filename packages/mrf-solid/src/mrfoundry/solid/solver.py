"""Solidification of a casting in its mold: the run (ADR 0014).

:func:`simulate_solidification` conducts heat through the casting and the mold box, cell by
cell, with explicit steps on the volumetric enthalpy. The scheme, its step limit and the proof
that no temperature leaves the range of the initial and outer temperatures are in
:mod:`mrfoundry.solid.conduction`; the step itself is in :mod:`mrfoundry.solid.update_step` and
can be replaced by another implementation.

Times inside a step
-------------------

During an explicit step the heat flows are constant, so the enthalpy of a cell changes linearly
in time. The state at a time inside the step is therefore exactly the state of a shorter step,
with the same energy balance and the same bounds. Both kinds of times that fall inside a step
use this, and neither changes the steps of the run:

* **Output times.** The enthalpy is interpolated and the temperature recovered from it.
* **Liquidus and solidification time.** A cell is fully liquid down to the enthalpy ``H_l`` at
  its liquidus, and fully solid from the enthalpy ``H_s`` downwards. The time at which its
  enthalpy falls to one of them is interpolated linearly in the step. For an alloy that freezes at
  one temperature the liquidus time is that at which :data:`FREEZING_BEGUN_SHARE` of the latent
  heat is gone.

The run can take longer steps in the mold away from the metal
(:mod:`mrfoundry.solid.long_steps`). The metal still takes the short ones, and an output time gets
the state of a long step that ends there. A thermocouple whose value needs a cell
with long steps has a value for every short step as well: within a long one it is interpolated
linearly in time between its two ends.

A solid cell can melt again when hotter metal lies next to it. Its time is then taken back, and
set again when it freezes again, so the times describe the last freezing. The result counts
these cells.

Stopping a run
--------------

``stop_requested`` is asked after every step but the one that ends the run anyway. When it returns
``True``, the run ends there, as it does at its end time: the last state is stored, the observers
finish, and the result carries the warning :data:`STOPPED_QUANTITY`.

Size of the voxels
------------------

After the run :mod:`mrfoundry.solid.grid_check` compares the heated layer of the mold with the voxel
size, and next to a chill also the layer of metal that the heat crosses. It warns when the grid was
too coarse for the solidification times, or may have been when the run ended before all metal was
solid.

The time between liquidus and solidus of a cell needs more: a freezing zone several voxels wide.
:mod:`mrfoundry.solid.local_time_check` takes its width during the run and warns where it is thin.

Size of the mold box
--------------------

The outer sides of the mold are adiabatic unless the caller says otherwise. That is no
disturbance as long as the heat has not reached them. The run warns when the temperature of an
outer mold cell has changed by more than :data:`BOX_HEATING_TOLERANCE` of the difference between
pouring and mold temperature before all metal is solid:

* **The box is too small** when the change goes beyond every temperature given for an outer face.
  Only the metal can do that. It does no harm where the side is a real surface of the mold.
* **The given temperatures act on the mold** when the change stays between the mold temperature and
  those given. It can come from them, but an effect of the metal can hide in it. The warning then
  also gives the largest warming and cooling, if above the limit, of the outer cells without a side
  whose given temperature is more than the limit from that of the mold. Another side can act on them
  through the mold, so this does not prove that the metal did it.

Where a side is held at a temperature or cooled by convection, the cell next to it hardly changes,
however near the metal is. There the heat through the side counts instead
(:data:`SIDE_HEAT_TOLERANCE`): the side is too near when it takes up that much heat although all
sides are at the temperature of the mold. A side at another temperature can cause it as well.

The mold beside the empty shaft above an open metal surface does not count: it is warm because the
metal is near. A side given as :class:`~mrfoundry.solid.conditions.SymmetryPlane` is left out: the
sand there may get hot. So is the upper side when the height of the mold above an open top and a
:class:`~mrfoundry.solid.conditions.Convection` for that side are given: the mold ends there. The
other sides are still judged as above, and the temperature of that condition is one of those given.
"""

from __future__ import annotations

import importlib.metadata
import json
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import ResolvedMaterial, ScalarProperty, TableProperty
from mrfoundry.core.units import cm3_text
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import GeneratedMaterialDomain, MaterialDomain
from mrfoundry.mesh.metal_contents import MetalContents
from mrfoundry.solid.conditions import (
    DEFAULT_SAFETY_FACTOR,
    Convection,
    InstantFill,
    OuterConditions,
    RunSettings,
    Side,
    SymmetryPlane,
    Thermocouple,
)
from mrfoundry.solid.conduction import ConductionProblem, OuterFaces, StepLimit, step_limit
from mrfoundry.solid.grid_check import (
    MAX_CONDUCTIVITY_OVER_LEAST,
    MIN_HEATED_LAYER_VOXELS,
    MIN_HEATED_METAL_LAYER_VOXELS,
    heated_layer_warnings,
)
from mrfoundry.solid.local_time_check import MIN_FREEZING_ZONE_VOXELS, LocalTimeCheck
from mrfoundry.solid.long_steps import LongSteps, plan_long_steps
from mrfoundry.solid.observers import ObservedRun, ObservedStep, StepObserver
from mrfoundry.solid.probes import Probe, locate_probe, placement_warnings
from mrfoundry.solid.result import (
    STOPPED_QUANTITY,
    OutputState,
    SolidificationResult,
    ThermocoupleRecord,
    TimeStepRecord,
)
from mrfoundry.solid.run_setup import (
    COLDEST_TEMPERATURE_QUANTITY,
    OPEN_METAL_QUANTITY,
    RunSetup,
    set_up_run,
)
from mrfoundry.solid.update_step import (
    NumpyUpdateStep,
    ThermalState,
    UpdateStep,
    UpdateStepFactory,
    split_step,
)

__all__ = [
    "ASSUMPTIONS",
    "BOX_HEATING_QUANTITY",
    "BOX_HEATING_TOLERANCE",
    "CONTACT_AREA_ASSUMPTIONS",
    "DOMAIN_CHECKS_QUANTITY",
    "SIDE_HEAT_QUANTITY",
    "SIDE_HEAT_TOLERANCE",
    "SOLVER_VERSION",
    "STOPPED_QUANTITY",
    "UNFINISHED_QUANTITY",
    "simulate_solidification",
]

SOLVER_VERSION: Final = "7"
"""Version of the method. Bump it whenever the same input would give other results. Since version 2
every cell of a metal poured just above its liquidus has a liquidus time. Version 3 takes the
liquidus time of an alloy that freezes at one temperature a little below the liquid end of its
latent heat (:data:`FREEZING_BEGUN_SHARE`). Version 4 reads a thermocouple on the contact of two
materials in the metal, then in the chill or sleeve, then in the sand. Version 5 corrects the
contact conductance of the voxel faces of curved and oblique walls for their larger area. Version 6
takes longer steps in the mold away from the metal. Version 7 gives a voxel at the surface of the
metal the metal that the model has there (:mod:`mrfoundry.mesh.metal_contents`), unless a run asks
for full voxels."""

FREEZING_BEGUN_SHARE: Final = 1e-6
"""Share of the latent heat that a cell must have given off to count as freezing, for an alloy
that freezes at one temperature. A numerical parameter.

A cell between neighbors at the melting temperature loses its superheat ever more slowly and never
quite passes the liquid end. Whether rounding puts it on that end or just above it was chance, and
the liquidus time jumped with it. The share lies far above rounding, so the time is always the
later one, when the cell begins to give off latent heat.

An inner cell begins only when a neighbor is solid. Its local freezing time is therefore a matter of
the grid and tends to zero on finer grids; it is not the time that a thermocouple there stays at
the melting temperature. An alloy with a freezing range of a few thousandths of a kelvin or less can
have the same jump, and the share does not apply to it."""

BOX_HEATING_TOLERANCE: Final = 0.01
"""Change of the temperature of an outer mold cell that is still accepted before all metal is
solid, as a share of the difference between pouring and mold temperature. A numerical parameter.

An adiabatic side acts like a mirror: the heat that would pass it stays inside. While little heat
has arrived, an outer cell is therefore about twice as much warmer as it would be in an endless
mold, so the error of the temperature there is about half its warming, and less elsewhere.
The solidification times are far less sensitive. Measured on blocks of 4 x 4 x 4, 2 x 8 x 8 and
3 x 3 x 10 cells with 2 to 16 cells of sand and five sets of fictitious properties, against the
largest box: up to a warming of 1 % the last solidification time changed by less than 0.001 %,
up to 5 % by less than 0.02 %, and at 9 to 10 % by up to 0.1 %.

That was measured with adiabatic sides. For the others see :data:`SIDE_HEAT_TOLERANCE`."""

SIDE_HEAT_TOLERANCE: Final = 0.03
"""Heat through an outer mold face that is still accepted before all metal is solid, per area, as a
share of the heat that the metal gives off until it is solid, per area of its faces toward the
mold. A numerical parameter; the largest share of any face counts.

An endless mold would keep this heat. A side at the temperature of the mold draws it off, which
makes the solidification times too short. Measured with fictitious materials against the largest
box, sides held or cooled by convection. 728 runs with 5 sets of sand-like properties on 6 blocks,
walls and bars served to choose the limit: a share of up to 3 % at sides held at the temperature of
the mold went with an error of the last solidification time of up to 0.011 %, one of up to 20 % with
up to 0.9 %. 1582 runs with 12 other sets on 11 shapes served to check it: in the 308 that gave
neither this warning nor that of :data:`BOX_HEATING_TOLERANCE` the time was off by at most 0.03 %.
Both are needed, because little heat passes a side that is almost insulated.

A separate search for exceptions found two:

- a mold that takes up very little heat. With a heat capacity of 2e4 J/(m3*K) the time was 1.4 %
  too short at 2.7 %, and with 4e3 J/(m3*K) at least 4.5 % at 2.8 %;
- a thin wall in the same mold as a far heavier body that is cooled strongly from outside. That body
  raises the average that the heat is compared with. The time of the wall was up to 1.7 % too
  short."""

BOX_HEATING_QUANTITY: Final = "outer_mold_temperature_rise_k"
"""Quantity of the warnings about the sides of the mold box: the largest change of the temperature
of an outer mold cell, negative where it cooled."""

SIDE_HEAT_QUANTITY: Final = "outer_mold_heat_share"
"""Quantity of the warnings about the heat through held or convective sides of the mold box: the
largest share (:data:`SIDE_HEAT_TOLERANCE`), negative where the heat came in."""

UNFINISHED_QUANTITY: Final = "metal_not_solid_volume_m3"
"""Quantity of the warning that the run ended before all metal was solid."""

DOMAIN_CHECKS_QUANTITY: Final = "domain_checks"
"""Quantity of the warning that the checks of the domain are not known."""

ASSUMPTIONS: Final = (
    "The mold is full at time zero, with all metal at the pouring temperature: the heat lost "
    "during filling and the hotter metal along the flow path are ignored.",
    "The liquid metal does not move; heat passes by conduction only.",
    "Each material has one constant density, that of the solid.",
    "The gap that opens between casting and mold counts only through the heat transfer "
    "coefficient of the interface.",
    "Mold materials that touch each other are in perfect contact.",
)
"""What the model leaves out, one sentence each. Every report of a run states them, and one of
:data:`CONTACT_AREA_ASSUMPTIONS`."""

CONTACT_AREA_ASSUMPTIONS: Final = {
    True: (
        "Curved and oblique walls are staircases of voxel faces with more area than the wall; the "
        "heat transfer coefficient is reduced there to make up for it."
    ),
    False: (
        "Curved and oblique walls are staircases of voxel faces with more area than the wall; "
        "this run does not make up for it, so too much heat passes there."
    ),
}
"""The assumption about the voxel faces of a run with and without contact area factors."""

METAL_CONTENTS_ASSUMPTION: Final = (
    "Every metal cell holds the metal that the model has there, apart from the amounts that the "
    "record of the metal contents and its warnings give; the heat paths are those of whole voxels."
)
"""The assumption of a run with metal contents (:mod:`mrfoundry.mesh.metal_contents`)."""

type FloatArray = NDArray[np.float64]
type IndexArray = NDArray[np.intp]


def simulate_solidification(
    domain: GeneratedMaterialDomain | MaterialDomain,
    materials: Mapping[str, ResolvedMaterial],
    *,
    initial: InstantFill,
    settings: RunSettings,
    outer: OuterConditions | None = None,
    thermocouples: Sequence[Thermocouple] = (),
    observers: Sequence[StepObserver] = (),
    update_step: UpdateStepFactory = NumpyUpdateStep,
    stop_requested: Callable[[], bool] | None = None,
) -> SolidificationResult:
    """Simulate how the casting in ``domain`` freezes.

    Args:
        domain: the casting and its mold. Pass what
            :func:`mrfoundry.mesh.generate_material_domain` returns: its warnings about the grid
            go into the result. A bare :class:`~mrfoundry.mesh.MaterialDomain` is accepted, with
            a warning that these checks are not known.
        materials: the resolved materials by id, for example a
            :class:`~mrfoundry.core.materials.MaterialRegistry`: the alloy, the mold materials
            and the interface of each pair of them that touches. Others are ignored.
        initial: the temperatures at time zero.
        settings: the end time, the output times and the time step.
        outer: conditions on the outer faces; without it the mold is adiabatic there, and open
            metal surfaces are refused.
        thermocouples: points where the temperature of every step is recorded.
        observers: see every step and add results of their own, with their warnings
            (:mod:`mrfoundry.solid.observers`). They do not change the run.
        update_step: makes the implementation of the time step
            (:mod:`mrfoundry.solid.update_step`).
        stop_requested: asked after a step whether to end the run there (module docstring,
            "Stopping a run"). An error it raises reaches the caller.

    Raises:
        TypeError: ``stop_requested`` cannot be called or does not return a bool.
        ValueError: for an input the run cannot use (:mod:`mrfoundry.solid.run_setup`), a time step
            above the step limit, a thermocouple outside the domain, or a name used by two
            thermocouples or by two observers.
    """
    outer = OuterConditions() if outer is None else outer
    grid = domain.domain if isinstance(domain, GeneratedMaterialDomain) else domain
    probes = _locate(thermocouples, grid)
    if stop_requested is not None and not callable(stop_requested):
        raise TypeError(f"stop_requested must be a function, not {stop_requested!r}")
    observers = tuple(observers)
    observer_names = [observer.name for observer in observers]
    _require_own_names("observer", observer_names)
    contact_area = domain.contact_area if isinstance(domain, GeneratedMaterialDomain) else None
    contents = domain.metal_contents if isinstance(domain, GeneratedMaterialDomain) else None
    setup = set_up_run(
        grid, materials, initial, outer, _mold_end(domain, outer), contact_area, contents
    )
    limit = step_limit(setup.problem)
    step_s = _time_step(settings, limit)
    step = update_step(setup.problem)
    long_steps = _long_steps(setup, step) if settings.long_mold_steps else None

    run = _Run(setup, step, long_steps, probes, initial, settings, step_s, observers)
    observed = ObservedRun(
        domain=grid,
        alloy=setup.materials[setup.metal_table.material_id],
        problem=setup.problem,
        metal_table=setup.metal_table,
        metal_cells=run.metal_cells,
        input_warnings=(*setup.warnings, *placement_warnings(probes)),
    )
    for observer in observers:
        observer.start(observed)
    run.execute(stop_requested)
    # The names from before the run, which are known to differ: no report replaces another.
    finished = [observer.finish() for observer in observers]
    reports = dict(zip(observer_names, finished, strict=True))

    warnings = [*_domain_warnings(domain), *observed.input_warnings]
    warnings += _box_warnings(run, initial, _heat_per_cooling_area_j_per_m2(grid, setup, contents))
    warnings += _stopped_warnings(run)
    # No time to judge: the caller stopped the run before any metal was solid, or none can be.
    too_warm = any(w.quantity == COLDEST_TEMPERATURE_QUANTITY for w in setup.warnings)
    if np.any(run.solidus.reached) or not (run.stopped or too_warm):
        warnings += heated_layer_warnings(
            grid,
            setup.problem,
            initial.pour_temperature_k,
            float(np.nanmax(run.solidus.time_s)) if run.is_solid else run.time_s,
            all_solid=run.is_solid,
        )
    warnings += run.local_times.warnings(
        np.isfinite(run.solidus.time_s) & np.isfinite(run.liquidus.time_s)
    )
    warnings += _unfinished_warnings(run)
    for report in reports.values():
        warnings += report.warnings
    limiting = None if limit.material_id is None else grid.table[limit.material_id].material
    record = TimeStepRecord(
        time_step_s=step_s,
        limit_s=limit.time_step_s,
        safety_factor=step_s / limit.time_step_s,
        limiting_material=limiting,
        step_count=run.step_count,
    )
    unique = tuple(dict.fromkeys(warnings))
    corrected = isinstance(domain, GeneratedMaterialDomain) and domain.contact_area is not None
    assumptions = (
        *ASSUMPTIONS,
        CONTACT_AREA_ASSUMPTIONS[corrected],
        *([] if contents is None else [METAL_CONTENTS_ASSUMPTION]),
    )
    return SolidificationResult(
        domain=grid,
        outputs=tuple(run.outputs),
        liquidus_time_s=run.on_grid(run.liquidus.time_s),
        solidification_time_s=run.on_grid(run.solidus.time_s),
        remelted_cells=int(np.count_nonzero(run.solidus.undone)),
        thermocouples=run.records(),
        time_step=record,
        end_time_s=run.time_s,
        assumptions=assumptions,
        warnings=unique,
        source_keys=setup.source_keys,
        provenance={
            "solver": {
                "name": "mrfoundry.solid.simulate_solidification",
                "version": SOLVER_VERSION,
                "package": "mrf-solid",
                "package_version": _package_version(),
                "update_step": step.name,
            },
            "domain": domain.to_provenance(),
            "materials": [
                _material_provenance(setup.materials[k]) for k in sorted(setup.materials)
            ],
            "initial": initial.to_provenance(),
            "outer": outer.to_provenance(),
            "settings": {
                "end_time_s": settings.end_time_s,
                "output_times_s": list(settings.output_times_s),
                "stop_when_solid": settings.stop_when_solid,
                "long_mold_steps": settings.long_mold_steps,
                "box_heating_tolerance": BOX_HEATING_TOLERANCE,
                "min_heated_layer_voxels": MIN_HEATED_LAYER_VOXELS,
                "max_conductivity_over_least": MAX_CONDUCTIVITY_OVER_LEAST,
                "side_heat_tolerance": SIDE_HEAT_TOLERANCE,
                "min_heated_metal_layer_voxels": MIN_HEATED_METAL_LAYER_VOXELS,
                "min_freezing_zone_voxels": MIN_FREEZING_ZONE_VOXELS,
            },
            "time_step": {
                "time_step_s": record.time_step_s,
                "limit_s": record.limit_s if math.isfinite(record.limit_s) else None,
                "safety_factor": record.safety_factor,
                "limiting_material": record.limiting_material,
                "step_count": record.step_count,
                "long_mold_steps": None
                if long_steps is None
                else {**long_steps.plan.to_provenance(), "step_count": long_steps.count},
            },
            "temperature_range_k": list(setup.problem.temperature_range_k),
            "end_time_s": run.time_s,
            "stopped_by_caller": run.stopped,
            "observers": {name: dict(report.provenance) for name, report in reports.items()},
            "assumptions": list(assumptions),
            "warnings": [_as_json(warning) for warning in unique],
        },
    )


def _long_steps(setup: RunSetup, step: UpdateStep) -> LongSteps | None:
    """The longer steps in the mold, where the update step can take them and they save time."""
    plan = plan_long_steps(setup.problem, _metal_ids(setup))
    if plan is None:
        return None
    apart = split_step(step, plan.box)
    return None if apart is None else LongSteps(plan, apart, setup.problem.shape)


def _metal_ids(setup: RunSetup) -> tuple[int, ...]:
    """The material IDs of the metal."""
    tables = setup.problem.enthalpy_tables
    return tuple(number for number, table in tables.items() if table is setup.metal_table)


def _package_version() -> str:
    """Installed version of ``mrf-solid``, or ``"unknown"`` where its metadata is missing.

    A bundled application holds only the metadata it was told to collect.
    """
    try:
        return importlib.metadata.version("mrf-solid")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _locate(thermocouples: Sequence[Thermocouple], grid: MaterialDomain) -> list[Probe]:
    _require_own_names("thermocouple", [thermocouple.name for thermocouple in thermocouples])
    return [locate_probe(thermocouple, grid) for thermocouple in thermocouples]


def _require_own_names(what: str, names: Sequence[str]) -> None:
    if len(set(names)) != len(names):
        raise ValueError(f"every {what} needs its own name, got {list(names)}")


def _time_step(settings: RunSettings, limit: StepLimit) -> float:
    """The length of the steps: the given one, or the safety factor times the limit."""
    if settings.time_step_s is not None:
        if settings.time_step_s > limit.time_step_s:
            raise ValueError(
                f"time_step_s {settings.time_step_s} s is above the step limit "
                f"{limit.time_step_s} s of this run"
            )
        return min(settings.time_step_s, settings.end_time_s)
    factor = settings.safety_factor
    factor = DEFAULT_SAFETY_FACTOR if factor is None else factor
    return min(factor * limit.time_step_s, settings.end_time_s)


class _Crossing:
    """The time at which the enthalpy of each metal cell last fell to a threshold."""

    def __init__(self, threshold_j_per_m3: float, cells: int) -> None:
        self._threshold = threshold_j_per_m3
        self.reached = np.zeros(cells, dtype=np.bool_)
        """Cells at or below the threshold now."""
        self.undone = np.zeros(cells, dtype=np.bool_)
        """Cells that were at or below it before and rose above it again."""
        self.time_s = np.full(cells, np.nan)

    def record(
        self, start_s: float, step_s: float, old: FloatArray, cells: IndexArray, after: FloatArray
    ) -> None:
        """Take in one step.

        ``old`` holds the enthalpy of all cells of the grid before the step, ``after`` that of the
        metal ``cells`` alone after it. Only few cells cross the threshold in a step, and only
        those are looked up in ``old``: collecting the values of all metal cells is what costs
        the time here.
        """
        now = after <= self._threshold
        changed = np.flatnonzero(now != self.reached)
        falling, rising = changed[now[changed]], changed[~now[changed]]
        before = old[cells[falling]]
        above = before - self._threshold
        # A cell poured so little above the threshold that rounding puts it there is at it from the
        # start, also when its enthalpy did not change in the step.
        fallen = before - after[falling]
        share = np.divide(above, fallen, out=np.zeros_like(above), where=above > 0.0)
        self.time_s[falling] = start_s + step_s * share
        self.time_s[rising] = np.nan
        self.undone[rising] = True
        self.reached = now


@dataclass(frozen=True)
class _Span:
    """One step of the run: its start and its length."""

    index: int
    start_s: float
    length_s: float
    end_s: float


class _SideHeat:
    """The heat that left through each of some outer mold faces."""

    def __init__(self, problem: ConductionProblem, faces: OuterFaces) -> None:
        self._outside_k = faces.temperature_k
        self._resistance = faces.resistance_m2_k_per_w
        self._half_cell_m = problem.spacing_m[faces.axis] / 2.0
        self._cells = faces.cells
        numbers = problem.material_ids.reshape(-1)[self._cells]
        self._conductivities = [
            (np.flatnonzero(numbers == number), problem.conductivity_tables[number])
            for number in np.unique(numbers).tolist()
        ]
        self.heat_j_per_m2 = np.zeros(self._cells.size, dtype=np.float64)

    def add(self, temperature_k: FloatArray, step_s: float) -> None:
        """One step from the temperatures of all cells at its start, as the update step takes it."""
        at_k = temperature_k.reshape(-1)[self._cells]
        for faces, table in self._conductivities:
            resistance = self._half_cell_m / table.at(at_k[faces]) + self._resistance
            self.heat_j_per_m2[faces] += step_s * (at_k[faces] - self._outside_k) / resistance

    @property
    def largest_j_per_m2(self) -> float:
        """The largest heat per area through one face; negative where it came in."""
        return max(self.heat_j_per_m2.tolist(), key=abs)


class _Run:
    """The state of a run and the loop over its steps."""

    def __init__(
        self,
        setup: RunSetup,
        step: UpdateStep,
        long_steps: LongSteps | None,
        probes: Sequence[Probe],
        initial: InstantFill,
        settings: RunSettings,
        step_s: float,
        observers: Sequence[StepObserver],
    ) -> None:
        self._setup = setup
        self._problem = setup.problem
        self._step = step
        self._long = long_steps
        self._solid_at_start = False
        """Whether all metal was solid at the start of the step, or of the long step under way."""
        self._probes = probes
        self._settings = settings
        self._mold_start_k = initial.mold_temperature_k
        self._pour_k = initial.pour_temperature_k
        self._step_s = step_s
        self._observers = observers
        self._old = ThermalState(
            enthalpy_j_per_m3=self._problem.per_cell(
                lambda number, _: setup.initial_enthalpy_j_per_m3[number]
            ),
            temperature_k=self._problem.per_cell(
                lambda number, _: setup.initial_temperature_k[number]
            ),
        )
        self._new = ThermalState.empty(self._problem.shape)
        # The same memory as the two states, for the observers; swapped together with them.
        self._old_view, self._new_view = _read_only_view(self._old), _read_only_view(self._new)
        table = setup.metal_table
        assert table.fully_liquid_enthalpy_j_per_m3 is not None  # checked by set_up_run
        assert table.fully_solid_enthalpy_j_per_m3 is not None
        self.metal_cells = np.sort(
            np.concatenate(
                [
                    cells
                    for number, cells in self._problem.cells_of.items()
                    if self._problem.enthalpy_tables[number] is table
                ]
            )
        )
        self.metal_cells.setflags(write=False)
        liquid, solid = table.fully_liquid_enthalpy_j_per_m3, table.fully_solid_enthalpy_j_per_m3
        if table.plateau_temperature_k is not None:
            liquid -= FREEZING_BEGUN_SHARE * (liquid - solid)
        self.liquidus = _Crossing(liquid, self.metal_cells.size)
        self.solidus = _Crossing(solid, self.metal_cells.size)
        self.local_times = LocalTimeCheck(self._problem, table, self.metal_cells)
        self.time_s = 0.0
        self.stopped = False
        self.step_count = 0
        self.outputs: list[OutputState] = []
        self.outer_warming_k = 0.0
        """Largest warming of an outer mold cell while some metal was not solid."""
        self.outer_cooling_k = 0.0
        """Largest cooling of an outer mold cell in that time, as a change: not above zero."""
        self.other_warming_k = 0.0
        """The same as :attr:`outer_warming_k`, only of the cells without an outer face at a
        temperature more than :attr:`box_limit_k` from that of the mold."""
        self.other_cooling_k = 0.0
        """The same for :attr:`outer_cooling_k`."""
        self.box_limit_k = BOX_HEATING_TOLERANCE * abs(self._pour_k - self._mold_start_k)
        """Accepted change of an outer mold cell."""
        # All faces with a condition, also those that the heat through the sides leaves out.
        self._is_other = np.ones(setup.outer_mold_cells.size, dtype=np.bool_)
        for faces in self._problem.outer_faces:
            if abs(faces.temperature_k - self._mold_start_k) > self.box_limit_k:
                self._is_other &= ~np.isin(setup.outer_mold_cells, faces.cells)
        near, far = _by_box(setup, long_steps)
        self._near_side_heats = [_SideHeat(self._problem, faces) for faces in near]
        self._far_side_heats = [_SideHeat(self._problem, faces) for faces in far]
        self._outer_heat_j = 0.0
        self._pending = list(settings.output_times_s)
        self._probe_times = [0.0]
        self._probe_values = [[probe.temperature_k(self._old.temperature_k)] for probe in probes]
        shape = self._problem.shape
        self._far_probes = [
            number
            for number, probe in enumerate(probes)
            if long_steps is not None and not probe.is_in(long_steps.plan.box, shape)
        ]
        """The thermocouples that need a cell with long steps."""
        self._probed_whole = 0
        """Index of the last value at which all cells were known."""

    @property
    def side_heats(self) -> list[_SideHeat]:
        """The heat through the outer mold faces that are not adiabatic, while some metal was not
        solid."""
        return [*self._near_side_heats, *self._far_side_heats]

    @property
    def setup_warnings(self) -> tuple[RuleWarning, ...]:
        """The warnings of the inputs."""
        return self._setup.warnings

    @property
    def given_outer_temperatures_k(self) -> tuple[float, ...]:
        """The temperatures given for outer faces that can change the mold, in rising order.

        A temperature given for open metal counts only outside the range from the mold to the
        pouring temperature: within it, it only takes the metal closer to the mold.
        """
        low_k, high_k = sorted((self._mold_start_k, self._pour_k))
        return tuple(
            sorted(
                {
                    faces.temperature_k
                    for faces in self._problem.outer_faces
                    if not low_k <= faces.temperature_k <= high_k
                    or not np.isin(faces.cells[0], self.metal_cells)
                }
            )
        )

    @property
    def is_solid(self) -> bool:
        """Whether all metal is fully solid now."""
        return bool(np.all(self.solidus.reached))

    @property
    def unfinished_volume_m3(self) -> float:
        """Volume of the metal cells that are not fully solid now."""
        return self._problem.volume_of_m3(self.metal_cells[~self.solidus.reached])

    def execute(self, stop_requested: Callable[[], bool] | None) -> None:
        """Take the steps up to the end time, or until all metal is solid or the caller stops."""
        if self._pending and self._pending[0] == 0.0:
            self._pending.pop(0)
            self._store(0.0, self._old, 0.0)
        for span in self._spans():
            self._advance(span)
            if self._settings.stop_when_solid and self.is_solid:
                break
            if (
                stop_requested is not None
                and self.time_s < self._settings.end_time_s
                and _asked_to_stop(stop_requested)
            ):
                self.stopped = True
                break
        if self._long is not None and self._long.is_open:  # stopped by the caller
            self._end_long_step(self._new, self._old, self.time_s)
        if not self.outputs or self.outputs[-1].time_s != self.time_s:
            self._store(self.time_s, self._old, self._outer_heat_j)

    def _spans(self) -> Iterator[_Span]:
        """The steps of equal length up to the end time; the last one may be shorter."""
        end_s, step_s = self._settings.end_time_s, self._step_s
        index = 0
        while index * step_s < end_s:
            start_s, stop_s = index * step_s, (index + 1) * step_s
            if stop_s < end_s:
                yield _Span(index, start_s, step_s, stop_s)
            else:
                yield _Span(index, start_s, min(step_s, end_s - start_s), end_s)
            index += 1

    def _advance(self, span: _Span) -> None:
        old, new, long = self._old, self._new, self._long
        if long is None or not long.is_open:
            self._solid_at_start = self.is_solid
            if long is not None:
                long.begin(old, new, span.index, span.start_s)
        is_apart = long is not None and long.is_open
        if long is not None and is_apart:
            due = bool(self._pending) and self._pending[0] <= span.end_s
            heat_j = long.advance_box(old, new, span.length_s, keep_heat=due)
        else:
            heat_j = self._step.advance(old, new, span.length_s)

        before = old.enthalpy_j_per_m3.reshape(-1)
        after = new.enthalpy_j_per_m3.reshape(-1)[self.metal_cells]
        self.liquidus.record(span.start_s, span.length_s, before, self.metal_cells, after)
        self.solidus.record(span.start_s, span.length_s, before, self.metal_cells, after)
        self.local_times.record(old, new, after)
        is_complete = not is_apart or self._ends_long_step(span)

        stored_at_end = False
        while self._pending and self._pending[0] <= span.end_s:
            at_s = self._pending.pop(0)
            if at_s == span.end_s and is_complete:
                stored_at_end = True
                continue
            share = (at_s - span.start_s) / span.length_s
            state, around_j = self._state_between(share, at_s)
            self._store(at_s, state, self._outer_heat_j + share * heat_j + around_j)
            del state  # so that two of them are never held at the same time

        if not self._solid_at_start:
            for side_heat in self._near_side_heats:
                side_heat.add(old.temperature_k, span.length_s)
        self._outer_heat_j += heat_j
        self._probe_times.append(span.end_s)
        for probe, values in zip(self._probes, self._probe_values, strict=True):
            values.append(probe.temperature_k(new.temperature_k))
        if is_apart and is_complete:
            self._end_long_step(old, new, span.end_s)
        elif is_complete:
            if not self._solid_at_start:
                for side_heat in self._far_side_heats:
                    side_heat.add(old.temperature_k, span.length_s)
            self._look_at_whole_mold(new)
        if stored_at_end:
            self._store(span.end_s, new, self._outer_heat_j)
        self.time_s = span.end_s
        self.step_count += 1
        if self._observers:
            seen = ObservedStep(
                span.start_s,
                span.length_s,
                span.end_s,
                self._old_view,
                self._new_view,
                is_complete,
            )
            for observer in self._observers:
                observer.observe(seen)
        self._old, self._new = new, old
        self._old_view, self._new_view = self._new_view, self._old_view

    def _ends_long_step(self, span: _Span) -> bool:
        """Whether the long step under way ends with this short one."""
        assert self._long is not None
        return (
            self._long.is_due
            or span.end_s >= self._settings.end_time_s
            or (self._settings.stop_when_solid and self.is_solid)
        )

    def _end_long_step(self, old: ThermalState, new: ThermalState, end_s: float) -> None:
        """End the long step with the short one from ``old`` to ``new``, already recorded."""
        long = self._long
        assert long is not None
        if not self._solid_at_start:
            for side_heat in self._far_side_heats:
                side_heat.add(long.start.temperature_k, end_s - long.start_s)
        self._outer_heat_j += long.end(old, new, end_s)
        first, last = self._probed_whole, len(self._probe_times) - 1
        for number in self._far_probes:
            values = self._probe_values[number]
            at_end = self._probes[number].temperature_k(new.temperature_k)
            times = self._probe_times[first : last + 1]
            ends = ([times[0], times[-1]], [values[first], at_end])
            values[first + 1 :] = np.interp(times[1:], *ends).tolist()
        self._look_at_whole_mold(new)

    def _look_at_whole_mold(self, new: ThermalState) -> None:
        """Take in a state that is valid in all cells."""
        self._probed_whole = len(self._probe_times) - 1
        outer = new.temperature_k.reshape(-1)[self._setup.outer_mold_cells]
        if not outer.size or self._solid_at_start:
            return
        self.outer_warming_k = max(self.outer_warming_k, float(np.max(outer)) - self._mold_start_k)
        self.outer_cooling_k = min(self.outer_cooling_k, float(np.min(outer)) - self._mold_start_k)
        other = outer[self._is_other]
        if other.size:
            self.other_warming_k = max(
                self.other_warming_k, float(np.max(other)) - self._mold_start_k
            )
            self.other_cooling_k = min(
                self.other_cooling_k, float(np.min(other)) - self._mold_start_k
            )

    def _state_between(self, share: float, at_s: float) -> tuple[ThermalState, float]:
        """The state at a part of the last step, and the heat in J that entered around the box since
        the start of a long step."""
        old, new = self._old.enthalpy_j_per_m3, self._new.enthalpy_j_per_m3
        # old + share * (new - old). In place, because NumPy reuses the memory of the intermediate
        # results by itself only on some systems, and not on Windows.
        long = self._long
        if long is None or not long.is_open:
            enthalpy = new - old
            enthalpy *= share
            enthalpy += old
            return ThermalState(enthalpy, self._problem.temperature_k(enthalpy)), 0.0
        shape = self._problem.shape
        state = ThermalState(np.zeros(shape), np.zeros(shape))
        around_j = long.around_at(state, at_s, share)
        cells = long.plan.box.slices
        part = new[cells] - old[cells]
        part *= share
        part += old[cells]
        state.enthalpy_j_per_m3[cells] = part
        state.temperature_k[cells] = self._problem.temperature_of_block_k(cells, part)
        return state, around_j

    def _store(self, time_s: float, state: ThermalState, outer_heat_j: float) -> None:
        temperature = np.where(self._problem.material_ids == 0, np.nan, state.temperature_k)
        fraction: FloatArray | None = None
        if self._setup.metal_table.node_solid_fraction is not None:
            enthalpy = state.enthalpy_j_per_m3.reshape(-1)[self.metal_cells]
            fraction = self.on_grid(self._setup.metal_table.solid_fraction(enthalpy))
        self.outputs.append(
            OutputState(
                time_s=time_s,
                temperature_k=_read_only(temperature),
                solid_fraction=fraction,
                stored_heat_change_j=self._stored_heat_change_j(state),
                outer_heat_j=outer_heat_j,
            )
        )

    def _stored_heat_change_j(self, state: ThermalState) -> float:
        """Heat stored in the cells of the domain, over that at time zero."""
        flat = state.enthalpy_j_per_m3.reshape(-1)
        initial = self._setup.initial_enthalpy_j_per_m3
        changes: list[float] = []
        for number, cells in self._problem.cells_of.items():
            change = flat[cells]
            change -= initial[number]  # in place: this is the peak of the memory of a run
            changes.append(float(np.sum(change)))
            del change  # before the next material takes its own
        contents = self._problem.metal_contents
        if contents is not None:  # only the difference, so the full cells keep every bit
            starts = np.zeros(int(self._problem.material_ids.max()) + 1)
            for number, value in initial.items():
                if number < starts.size:
                    starts[number] = value
            change = flat[contents.cells]
            change -= starts[self._problem.material_ids.reshape(-1)[contents.cells]]
            changes.append(float(np.sum(change * (contents.contents - 1.0))))
        return math.fsum(changes) * self._problem.cell_volume_m3

    def on_grid(self, metal_values: FloatArray) -> FloatArray:
        """Values of the metal cells on the whole grid, with NaN elsewhere."""
        field = np.full(self._problem.shape, np.nan)
        field.reshape(-1)[self.metal_cells] = metal_values
        return _read_only(field)

    def records(self) -> tuple[ThermocoupleRecord, ...]:
        """The curves of the thermocouples."""
        times = _read_only(np.array(self._probe_times))
        return tuple(
            ThermocoupleRecord(
                name=probe.thermocouple.name,
                position_m=probe.thermocouple.position_m,
                cell=probe.cell,
                material=probe.material,
                interpolated=probe.interpolated,
                time_s=times,
                temperature_k=_read_only(np.array(values)),
            )
            for probe, values in zip(self._probes, self._probe_values, strict=True)
        )


def _by_box(
    setup: RunSetup, long_steps: LongSteps | None
) -> tuple[list[OuterFaces], list[OuterFaces]]:
    """The outer mold faces of cells in the box of the short steps, and the others."""
    if long_steps is None:
        return [], list(setup.outer_mold_faces)
    near, far = [], []
    for faces in setup.outer_mold_faces:
        inside = long_steps.plan.box.holds(faces.cells, setup.problem.shape)
        if inside.any():
            near.append(replace(faces, cells=faces.cells[inside]))
        if not inside.all():
            far.append(replace(faces, cells=faces.cells[~inside]))
    return near, far


def _read_only(array: FloatArray) -> FloatArray:
    array.setflags(write=False)
    return array


def _read_only_view(state: ThermalState) -> ThermalState:
    """The same memory, which cannot be written through this state."""
    return ThermalState(
        _read_only(state.enthalpy_j_per_m3.view()), _read_only(state.temperature_k.view())
    )


def _domain_warnings(domain: GeneratedMaterialDomain | MaterialDomain) -> tuple[RuleWarning, ...]:
    if isinstance(domain, GeneratedMaterialDomain):
        return domain.warnings
    return (
        RuleWarning(
            code=WarningCode.LOW_CONFIDENCE,
            quantity=DOMAIN_CHECKS_QUANTITY,
            message=(
                "the grid was given without the checks of its generation, so it is not known "
                "whether it resolves the walls, and the contact area of curved and oblique walls "
                "is not corrected: their times can be too short"
            ),
        ),
    )


def _mold_end(
    domain: GeneratedMaterialDomain | MaterialDomain, outer: OuterConditions
) -> Side | None:
    """The upper side, when the height of the mold and a ``Convection`` for it are given.

    ``Adiabatic`` does not count: a surface that takes no heat away gets as warm as the end of a
    box that is too small, so the warning stays. ``PrescribedTemperature`` does not count either:
    it is for verification cases, not for the surface of a mold.

    Raises:
        ValueError: if a symmetry plane lies there: the mold ends there, and the plane would close
            a top at that level.
    """
    if not isinstance(domain, GeneratedMaterialDomain) or domain.mold_above_open_top_m is None:
        return None
    top = domain.open_tops[0]
    side = Side(f"{'xyz'[top.axis]}_{'max' if top.upwards else 'min'}")
    condition = outer.sides.get(side)
    if isinstance(condition, SymmetryPlane):
        raise ValueError(
            f"the mold ends at the upper side {side.value}, so it cannot be a SymmetryPlane, "
            "which would close an open top at that level; give the side a condition of the upper "
            "surface of the mold"
        )
    return side if isinstance(condition, Convection) else None


def _heat_per_cooling_area_j_per_m2(
    domain: MaterialDomain, setup: RunSetup, contents: MetalContents | None = None
) -> float:
    """What the metal gives off until it is solid, per area of its faces toward the mold; infinite
    without such faces, so that no heat through the mold counts then."""
    solid = setup.metal_table.fully_solid_enthalpy_j_per_m3
    assert solid is not None  # checked by set_up_run
    metal = [entry for entry in domain.table.entries if entry.category.is_metal]
    mold = [entry for entry in domain.table.entries if not entry.category.is_metal]
    area_m2 = math.fsum(
        domain.face_area_m2(one.material_id, other.material_id) for one in metal for other in mold
    )
    extra = np.zeros(max(domain.table.metal_ids) + 1)
    if contents is not None:
        numbers = domain.material_ids.reshape(-1)[contents.cells]
        extra = contents.sums(numbers, extra.size)
    heat_j = domain.cell_volume_m3 * math.fsum(
        (domain.cells_of(entry.material_id) + float(extra[entry.material_id]))
        * (setup.initial_enthalpy_j_per_m3[entry.material_id] - solid)
        for entry in metal
        if domain.cells_of(entry.material_id)
    )
    return heat_j / area_m2 if area_m2 > 0.0 else math.inf


def _box_warnings(
    run: _Run, initial: InstantFill, heat_per_area_j_per_m2: float
) -> list[RuleWarning]:
    """Warnings about the sides of the mold box (module docstring, "Size of the mold box")."""
    mold_k = initial.mold_temperature_k
    limit_k = run.box_limit_k
    accepted = ValidityRange(min=-limit_k, max=limit_k, unit="K")
    given_k = [at_k for at_k in run.given_outer_temperatures_k if not math.isclose(at_k, mold_k)]
    low_k = min([0.0, *(at_k - mold_k for at_k in given_k)])
    high_k = max([0.0, *(at_k - mold_k for at_k in given_k)])
    by_metal: list[float] = []
    by_given: list[float] = []
    for change_k in (run.outer_warming_k, run.outer_cooling_k):
        if not accepted.contains(change_k):
            beyond = not low_k - limit_k <= change_k <= high_k + limit_k
            (by_metal if beyond else by_given).append(change_k)
    open_metal = any(w.quantity == OPEN_METAL_QUANTITY for w in run.setup_warnings)
    too_small = (
        f"the mold box {'may be' if open_metal else 'is'} too small, so that its outer sides "
        "change the result, unless they are real surfaces of the mold; if the box ends at a "
        "plane of symmetry, give that side as a SymmetryPlane; if the mold really ends at the "
        "level of an open top, give the domain mold_above_open_top_m and that side a Convection"
    )
    if open_metal:
        too_small += (
            "; where a side of the box passes next to an open metal surface, the sand there "
            "changes in a box of any size"
        )
    given = ", ".join(f"{at_k:.6g} K" for at_k in given_k)
    part_of_input = (
        f"the conditions of the outer faces ({given}; the mold starts at {mold_k:.6g} K) can "
        "cause this and are then part of the input, but an effect of the metal can hide in it; "
        "compare the solidification times with those of a larger box"
    )
    others = [
        f"{'warmed' if change_k > 0.0 else 'cooled'} by up to {abs(change_k):.6g} K"
        for change_k in (run.other_warming_k, run.other_cooling_k)
        if not accepted.contains(change_k)
    ]
    if others:
        part_of_input += (
            f"; the outer mold cells without a side more than {limit_k:.6g} K off the mold "
            f"temperature {' and '.join(others)}, because of the metal or of another side"
        )
    found = [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=BOX_HEATING_QUANTITY,
            value=change_k,
            valid_range=accepted,
            message=(
                f"the outer mold cells {'warmed' if change_k > 0.0 else 'cooled'} by up to "
                f"{abs(change_k):.6g} K before all metal was solid, more than the accepted "
                f"{limit_k:.6g} K; {text}"
            ),
        )
        for changes, text in ((by_metal, too_small), (by_given, part_of_input))
        if changes
        for change_k in (max(changes, key=abs),)
    ]
    # The heat through the sides. A side at a temperature other than that of the mold passes heat
    # in a box of any size, also to the sides beside it.
    heat_j_per_m2 = max((side.largest_j_per_m2 for side in run.side_heats), key=abs, default=0.0)
    share = heat_j_per_m2 / heat_per_area_j_per_m2
    is_said = by_metal or by_given
    if abs(share) > SIDE_HEAT_TOLERANCE and not is_said:
        when = (
            "before all metal was solid"
            if run.is_solid
            else f"up to the end of the run at {run.time_s:.6g} s, with some metal not solid yet"
        )
        found.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=SIDE_HEAT_QUANTITY,
                value=share,
                valid_range=ValidityRange(
                    min=-SIDE_HEAT_TOLERANCE, max=SIDE_HEAT_TOLERANCE, unit="1"
                ),
                message=(
                    f"up to {abs(heat_j_per_m2):.3g} J/m2 {'left' if share > 0.0 else 'came in'} "
                    f"through an outer side of the mold {when}. That is "
                    f"{100.0 * abs(share):.3g} % of what the metal gives off per area of its "
                    f"surface toward the mold, more than the accepted "
                    f"{100.0 * SIDE_HEAT_TOLERANCE:g} %; "
                    f"{part_of_input if given_k else too_small}"
                ),
            )
        )
    return found


def _asked_to_stop(stop_requested: Callable[[], bool]) -> bool:
    """The answer; anything but a bool, such as an event instead of its state, is an error."""
    answer = stop_requested()
    if not isinstance(answer, bool | np.bool_):
        raise TypeError(f"stop_requested must return a bool, not {answer!r}")
    return bool(answer)


def _stopped_warnings(run: _Run) -> list[RuleWarning]:
    if not run.stopped:
        return []
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=STOPPED_QUANTITY,
            value=run.time_s,
            message=(
                f"the caller stopped the run at {run.time_s:.6g} s, before its end time; nothing "
                "is known about the time after that"
            ),
        )
    ]


def _unfinished_warnings(run: _Run) -> list[RuleWarning]:
    if run.is_solid:
        return []
    volume_m3 = run.unfinished_volume_m3
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=UNFINISHED_QUANTITY,
            value=volume_m3,
            message=(
                f"{cm3_text(volume_m3)} cm3 of the metal was not fully solid when the run ended at "
                f"{run.time_s:.6g} s; the solidification time is not known there. Metal that was "
                "solid by then can melt again beside metal that was not, so its time may not be "
                "the last one"
            ),
        )
    ]


def _material_provenance(material: ResolvedMaterial) -> dict[str, Any]:
    """The resolved material: its identity and every property with its layer (ADR 0010)."""
    fields = material.material.model_dump(
        mode="json", exclude={"properties", "tables"}, exclude_none=True
    )
    return {
        **fields,
        "entries": [
            {
                "layer": resolved.layer.value,
                "overrides": None if resolved.overridden is None else _as_json(resolved.overridden),
                **_as_json(resolved.entry),
            }
            for resolved in material.entries.values()
        ],
    }


def _as_json(model: RuleWarning | ScalarProperty | TableProperty) -> Any:
    """A model as JSON values; infinite bounds become strings (strict JSON has no infinity)."""
    return json.loads(model.model_dump_json(by_alias=True, exclude_none=True))
