"""Solidification simulation of a casting in its mold, from a project or a surface mesh.

:func:`run_solidification` connects the parts of ADR 0014:

1. the casting: the model stored in a project, imported again, or a surface mesh;
2. the process inputs and the materials, each from the caller or from the foundry profile;
3. the voxel grid of the casting (``mrfoundry.mesh``) and on its lattice the domain of casting
   and mold, with the other bodies in their roles (:class:`BodyRole`);
4. an estimate of the time steps, the memory and the duration, checked against the limits the
   caller gives;
5. the run (``mrfoundry.solid``).

:func:`prepare_solidification` does the steps 1 to 4 alone, so that a caller can show the
estimate and start the run later. Nothing is stored and a project file is not changed.

Inputs without a default
------------------------

No physical value has a default. Alloy, sand, pouring temperature, initial mold temperature and
sand thickness, and the properties the run needs of every material, must be given. The two
temperatures can also come from the foundry profile, as the parameters
:data:`POUR_TEMPERATURE_PARAMETER` and :data:`MOLD_TEMPERATURE_PARAMETER`; the value of the caller
wins. The alloy can come from the project; another alloy from the caller is an error, because it
would not be clear which one the result is for.

:class:`MissingInputsError` names everything that is missing at once. Whether an alloy and a mold
material need a heat transfer coefficient is known only when the domain is built: only pairs that
touch need one. When something else is missing already, but the alloy is known, the message also
lists the pairs without a coefficient and says that they need one if they touch.

A temperature without a source gives a ``missing_source`` warning, and so does a material property
(rule 11). Materials of the run that a draft profile holds or changes
give a warning, as its parameters do.

Estimate
--------

The *time steps* follow from the step limit and the end time: an upper bound when the run may stop
earlier because all metal is solid. The *memory* is that of the solver with the native step
(:data:`NATIVE_RUN_BYTES_PER_CELL`) or with another one (:data:`RUN_BYTES_PER_CELL`), of the body
numbers of the metal cells, which the domain holds already, and of the observers. Each observer says
how much it holds at most (:class:`EstimatedObserver`). The sum is as a rule somewhat too high,
because the solver and the observers do not need their most at the same time. The *duration* is
measured: the first :data:`TRIAL_STEPS` steps are computed without observers, timed and thrown away.
Where the run takes longer steps in the mold (:mod:`mrfoundry.solid.long_steps`), the two kinds of
steps are timed as well and counted up to the end time. An observer with a method
``step_duration_s(domain)``, such as
:class:`~mrfoundry.solid.LiquidRegions`, adds the most time it takes per step; the time of the
others is not counted. The duration depends on the machine and on what else runs on it.

This trial is on the whole domain, so the preparation itself takes up to the memory of the run;
output times add memory in the run only. ``report_trial`` of :func:`prepare_solidification` is told
the memory before the trial starts. A run above ``max_memory_bytes`` is refused as early as that is
known: before a pass of the grid of the casting and before the box of a body is filled
(:data:`~mrfoundry.mesh.generate.FILL_BYTES_PER_CELL`), before the cells of the domain are filled,
and before the trial. How much a pass of the grid takes beyond its fill depends on the casting and
is not checked: measured up to 30 bytes per cell in all, for thin walls, and up to 293 MB for the
surface samples of the fill check, whatever the grid.

Time step
---------

The default is :class:`~mrfoundry.solid.NativeUpdateStep` with one thread. It gives the same
temperatures and times as the reference, :class:`~mrfoundry.solid.NumpyUpdateStep`, bit for bit, in
about a third of the time. More threads never change a result and are faster on an idle machine, but
can be slower than one when other programs use the processors, so the caller asks for them::

    run_solidification(..., update_step=partial(NativeUpdateStep, threads=4))

Cancelling
----------

``check_cancelled`` is called before every stage and before every time step, those of the trial
included (ADR 0018), and during the search for separate bodies in the casting or a riser. It
raises to stop the run; the exception reaches the caller unchanged. Any other single stage or step
is not interrupted.

Progress and stopping
---------------------

``report_progress`` gets a :class:`RunProgress` after the first step, then at most once every
:data:`PROGRESS_INTERVAL_S`, and after the last step. It does not change the result.
``stop_requested`` is asked after every step but the one that ends the run anyway. When it returns
``True``, the run ends there and returns its result up to that time, with a warning and
``result.stopped_by_caller``. Before the first step there is no result, so only
``check_cancelled`` ends the preparation. In a step the order is ``check_cancelled``, the step,
``report_progress``, ``stop_requested``; the report of the last step can also come after the
answer that stops the run. A cancel that comes after its check in the step in which
the run ends has no effect. All of them are called in the thread of the run, which waits for them;
``threading.Event().is_set`` will do as ``stop_requested``. An error raised by any of them reaches
the caller, without a result, even when all steps are done.

With ``stop_when_solid`` a run rarely takes all the steps it may take, so show ``solid_share``. The
run is over when the function returns, not when a report has a certain value.

Observers
---------

``observers`` see every step (:mod:`mrfoundry.solid.observers`), for example
:class:`~mrfoundry.solid.Niyama` and :class:`~mrfoundry.solid.LiquidRegions`. They do not change
the times and temperatures. Their warnings are in the ``warnings`` of the run, their settings in its
provenance; their results are read from the observers once the run has returned. A run that is
stopped finishes them. If the run raises, do not use the observers: they may be empty, hold an
earlier run, or hold this one. The estimate and the limits count their memory, for which each needs
the method of :class:`EstimatedObserver`, and their time as said under "Estimate".

An observer that raises at the start or during the steps ends the run without a result, as in the
solver; the error says in a note which observer it was and at what time of the run. One that raises
after the last step, or returns a report that cannot be used, does not lose the result:
:class:`ObserverFailedError` carries the run in ``run``, with a warning, and the observers it does
not name have finished and can be used.

Open tops
---------

The mold covers all metal unless a body has an open top: ``open_top`` of a riser or a gating body,
``open_casting_top`` for the casting. The highest part of such a body is a flat face, the level of
the liquid, and there is no mold above it (:mod:`mrfoundry.mesh.material_domain`, "Open tops").
The direction that is up comes from the inputs or from the mold orientation of the project; two
different ones are an error. What the open surface gives off has no default: ``outer`` must hold a
condition for it, :class:`~mrfoundry.solid.Adiabatic` or a
:class:`~mrfoundry.solid.Convection` with its source. Covers and radiation are not modeled, and
the result says so.

The sand thickness also stands above the open top, unless ``mold_above_open_top_m`` says how high
the mold is there. Without it a warning says so, because a mold that is really level with the top
takes up less heat (#2503).

Half a casting
--------------

A casting with a plane of symmetry can be given cut there. The sand thickness on that side is then
0 and the condition of the side a :class:`~mrfoundry.solid.SymmetryPlane`; one without the other is
an error or, for a plane with mold before it, a warning. Every metal body that reaches the plane
must end there with a flat face (:mod:`mrfoundry.mesh.material_domain`, "Cut faces"). Volumes,
areas and heat in the result are those of the part that was given.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Context
from enum import StrEnum
from functools import partial
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Final, Literal, Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis.distance_analysis import STAGE_GRID_GENERATION
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.materials import Layer, MaterialKind, ResolvedMaterial, ThermalModel
from mrfoundry.core.profile import ProfileQuery, ProfileResolver, ResolutionLayer
from mrfoundry.core.units import m_to_mm
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.separate_bodies import metal_bodies
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_gap_m
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    GeneratedVoxelGrid,
    MaterialCategory,
    MaterialDomain,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.alignment import COUNT_RTOL
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.mesh.fill_check import FINER_INPUT_ADVICE, VOLUME_DEVIATION_QUANTITY
from mrfoundry.mesh.generate import (
    CELL_LIMIT_QUANTITY,
    FILL_BYTES_PER_CELL,
    MAX_CELLS,
    WALL_ESTIMATE_QUANTITY,
    finer_spacing_possible,
)
from mrfoundry.mesh.material_domain import OUTSIDE_DOMAIN_ID, fitting_spacing_m
from mrfoundry.mesh.metal_contents import MetalContents
from mrfoundry.mesh.narrow_places import (
    NARROW_PLACE_QUANTITY,
    PLACE_WALL_ADVICE,
    narrow_place_warning_on,
)
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    HIDDEN_SECTION_QUANTITY,
    MIN_VOXELS_ACROSS_WALL,
    hidden_section_warning_on,
    wall_count_band_voxels,
)
from mrfoundry.project import AnalysisWarning, LoadedProject, load_project
from mrfoundry.rules.sources import check_finite, check_source_keys, missing_source_warning
from mrfoundry.solid import (
    ConductionProblem,
    InstantFill,
    NativeUpdateStep,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    RunSettings,
    Side,
    SolidificationResult,
    StepObserver,
    SymmetryPlane,
    ThermalState,
    Thermocouple,
    UpdateStep,
    UpdateStepFactory,
    simulate_solidification,
)
from mrfoundry.solid.cell_box import BoxHeat, CellBox, SplitStep
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.long_steps import LongStepPlan, plan_long_steps
from mrfoundry.solid.update_step import split_step
from mrfoundry.workflow.distance_analysis import (
    STAGE_MODEL_IMPORT,
    StageReporter,
    _import_warning,
    _rule_warning,
)
from mrfoundry.workflow.gating import SourcedValue
from mrfoundry.workflow.model_import import (
    ImportResult,
    _import_distributions,
    import_casting_model_from_project,
    tool_versions,
)

__all__ = [
    "AUTO_SPACING_CELL_BUDGET",
    "CASTING_BODY_NAME",
    "METAL_BYTES_PER_CELL",
    "MOLD_HEIGHT_QUANTITY",
    "MOLD_TEMPERATURE_PARAMETER",
    "NATIVE_RUN_BYTES_PER_CELL",
    "OBSERVER_FAILED_QUANTITY",
    "OUTPUT_BYTES_PER_CELL",
    "POUR_TEMPERATURE_PARAMETER",
    "PROFILE_MATERIALS_QUANTITY",
    "RISER_COMPARISON_LIMITS",
    "RUN_BYTES_PER_CELL",
    "SEPARATE_CASTINGS_QUANTITY",
    "SEPARATE_RISERS_QUANTITY",
    "STAGE_MATERIAL_DOMAIN",
    "STAGE_RUN_ESTIMATE",
    "STAGE_SOLIDIFICATION",
    "SYMMETRY_PLANE_QUANTITY",
    "TRIAL_STEPS",
    "UNCUT_CASTING_QUANTITY",
    "WORKFLOW_NAME",
    "WORKFLOW_VERSION",
    "BodyRole",
    "BodyTimes",
    "CancelCheck",
    "EstimatedObserver",
    "MissingInputsError",
    "MoldAssemblyBody",
    "ObserverFailedError",
    "PreparedSolidification",
    "RegionTimes",
    "RiserComparison",
    "RunEstimate",
    "RunLimits",
    "RunProgress",
    "RunProgressReporter",
    "RunRefusedError",
    "SolidificationInputs",
    "SolidificationOrder",
    "SolidificationRun",
    "SpacingSource",
    "StopRequest",
    "TrialReporter",
    "compare_risers_with_casting",
    "prepare_solidification",
    "run_solidification",
]

WORKFLOW_NAME: Final = "mrfoundry.workflow.run_solidification"
WORKFLOW_VERSION: Final = "3"
"""Version of this step. Bump it whenever the same input would give other results. Since version 3 a
voxel at the surface of the metal holds the metal that the model has there."""

STAGE_MATERIAL_DOMAIN: Final = "material_domain"
"""Timing key of building the domain of casting and mold."""

STAGE_RUN_ESTIMATE: Final = "run_estimate"
"""Timing key of the estimate, the trial steps included."""

STAGE_SOLIDIFICATION: Final = "solidification"
"""Timing key of the run itself."""

POUR_TEMPERATURE_PARAMETER: Final = "pouring_temperature_target_k"
"""Id of the profile parameter with the pouring temperature."""

MOLD_TEMPERATURE_PARAMETER: Final = "initial_mold_temperature_k"
"""Id of the profile parameter with the temperature of the mold before pouring."""

CASTING_BODY_NAME: Final = "casting"
"""Name of the body of the project or mesh in the domain."""

RUN_BYTES_PER_CELL: Final = 122
"""Peak memory of a run with the NumPy step, or one of the caller, per cell of the domain, without
outputs. A numerical parameter.

The peak lies inside a time step, where the solver holds the output states stored so far. Measured
with ``tracemalloc`` on blocks of metal in sand of 512 000 to 1 000 000 cells, 3 % to 100 % of
them metal, with 0 and 2 output times: 122 bytes per cell, 33 more per metal cell and 8 per cell
and stored field describe all of them within 1 %. With longer steps in the mold the NumPy step took
up to 9 % more, most where the box of the short steps is large. A step of the caller can take less
or more."""

NATIVE_RUN_BYTES_PER_CELL: Final = 75
"""The same with the native step. A numerical parameter.

74 bytes are arrays of NumPy, measured with ``tracemalloc`` on blocks of metal in sand of 118 000 to
15 800 000 cells, 2 % to 70 % of them metal. The last one is for the runs of cells of one
material in the C++ core, which only the memory of the process shows. They take less than that in a
casting, and more only where the material changes every few cells along z. An outer side with a
condition for heat takes about 24 bytes more per voxel face, which is not counted; it matters only
for a domain a few cells thick. The process can hold 15 % more than all this for a while, because
the C library keeps freed memory. The metal cells and the stored fields take the
same as with the NumPy step, and the number of threads makes no difference. With outputs and more
than 70 % metal the arrays take up to 5 % more than estimated. An alloy described by an
enthalpy table has no solid fraction to keep, so its run can take up to 8 bytes per cell less."""

METAL_BYTES_PER_CELL: Final = 33
"""Memory a metal cell takes on top of :data:`RUN_BYTES_PER_CELL` or
:data:`NATIVE_RUN_BYTES_PER_CELL`; measured with them."""

OUTPUT_BYTES_PER_CELL: Final = np.dtype(np.float64).itemsize
"""Memory of one stored field per cell. A state stores the temperature and, unless the alloy is
described by an enthalpy table, the solid fraction."""

_CURVE_BYTES_PER_STEP: Final = 40
"""Memory of one value of a thermocouple curve: a Python float in a list (24 + 8 bytes) and its
copy in the result (8 bytes). The times are one more curve."""

_UP_ATOL: Final = 1e-6
"""Difference per component of two unit vectors that counts as rounding. A numerical tolerance."""

_SIDES: Final = (
    (Side.X_MIN, Side.X_MAX),
    (Side.Y_MIN, Side.Y_MAX),
    (Side.Z_MIN, Side.Z_MAX),
)
"""The sides of the box in the order of the sand thickness."""

TRIAL_STEPS: Final = 3
"""Steps that are timed for the estimate of the duration. A numerical parameter: the median
leaves out the first step, which also warms up the caches."""

TRIAL_PART_CALLS: Final = 3
"""Calls that are timed for each kind of step where the run takes longer steps in the mold. A
numerical parameter, for the same reason."""

AUTO_SPACING_CELL_BUDGET: Final = 500_000
"""Cells, with the mold, that an automatic voxel spacing uses even where the thinnest wall needs
fewer.

A software parameter, not a physical constant: a compromise between error and run time, chosen from
runs of 11 castings with invented materials: the ten of the table in #3057, and a T with a thin rib.
Four voxels across the thinnest wall alone gave a last solidification time that was up to 27 % too
long on small compact castings, after less than a second. (The table gives 22 %: there the grid has
somewhat more than four voxels, because a whole number of them spans the casting.) With this many
cells it was 2 to 4 % for the same ones, in about a minute. It is a
number of cells and not a time, so that the same input gives the same result on every computer.
"""

MIN_VOXELS_LEFT_ACROSS_WALL: Final = 2.0
"""Fewest voxels across the thinnest wall for a spacing that the cell limit sets, not the caller.

A numerical criterion, not a physical constant. A wall of at least two voxels has two layers of
cells wherever it lies on the grid. Below that it can have a single layer: no cell is then without
contact with the mold, and the grid can make the wall a third thinner or thicker. In test runs with
invented materials the last solidification time of a tray with 4 mm walls was 17 % too long with 2
voxels and 86 % with 1.5.
"""

type SpacingSource = Literal["given", "thinnest_wall", "cell_budget", "cell_limit"]
"""What set the voxel spacing: the caller, the thinnest wall, :data:`AUTO_SPACING_CELL_BUDGET` or
the limit ``max_cells``."""

PROGRESS_INTERVAL_S: Final = 0.2
"""Shortest wall-clock time between two reports of the progress. A numerical parameter: short for
the eye, long compared with drawing a progress bar."""

OBSERVER_FAILED_QUANTITY: Final = "solidification_observer_failed"
"""Quantity of the warning that an observer failed after the last step and has no results."""

PROFILE_MATERIALS_QUANTITY: Final = "profile_materials"
"""Quantity of the warning that the materials come from a draft profile."""

SYMMETRY_PLANE_QUANTITY: Final = "symmetry_plane_in_mold"
"""Quantity of the warning that a symmetry plane has mold before it, so it does not cut the
casting."""

MOLD_HEIGHT_QUANTITY: Final = "mold_height_above_open_top_m"
"""Quantity of the warning that the height of the mold above an open top was not given."""

UNCUT_CASTING_QUANTITY: Final = "casting_not_at_symmetry_plane"
"""Quantity of the warning that a side has no sand, but the casting does not reach it."""

SEPARATE_CASTINGS_QUANTITY: Final = "separate_bodies_in_casting"
"""Quantity of the warning that the casting consists of separate bodies, which share one time."""

SEPARATE_RISERS_QUANTITY: Final = "separate_bodies_in_riser"
"""Quantity of the warning that one riser consists of separate bodies, which share one time."""

_TRACKED_DISTRIBUTIONS = (
    "mrf-core",
    "mrf-geometry",
    "mrf-mesh",
    "mrf-project",
    "mrf-solid",
    "mrf-workflow",
    "edt",
    "numpy",
    "scipy",
    "trimesh",
)

type CancelCheck = Callable[[], None]


class BodyRole(StrEnum):
    """What a body is in the mold."""

    CASTING = "casting"
    RISER = "riser"
    GATING = "gating"
    CHILL = "chill"
    SLEEVE = "sleeve"
    CORE = "core"
    """A core, or another body of sand, with a material of its own."""

    @property
    def category(self) -> MaterialCategory:
        """The category of its cells: a core is sand."""
        return MaterialCategory.SAND if self is BodyRole.CORE else MaterialCategory(self.value)


def _require_bool(name: str, value: object) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, not {value!r}")


@dataclass(frozen=True, eq=False)
class MoldAssemblyBody:
    """A body besides the casting.

    Attributes:
        name: name in warnings and the provenance, unique within the run.
        role: what it is.
        surface_mesh: its closed surface in meters, in the coordinates of the casting.
        material: id of its material; left out for metal, which is the alloy of the casting.
        open_top: whether its top is open to the air; for metal only.
    """

    name: str
    role: BodyRole
    surface_mesh: SurfaceMesh
    material: str | None = None
    open_top: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", BodyRole(self.role))
        _require_bool("open_top", self.open_top)


@dataclass(frozen=True, kw_only=True, eq=False)
class SolidificationInputs:
    """The inputs of a run. ``None`` means not given (module docstring).

    Attributes:
        settings: end time, output times and time step.
        alloy_id: the alloy; from the project when left out.
        sand_material: material of the filling sand.
        pour_temperature_k: temperature of all metal at time zero.
        mold_temperature_k: temperature of sand, cores, chills and sleeves at time zero.
        sand_thickness_m: sand around all metal: one value, or a pair (minimum side, maximum
            side) for each axis. 0 on a side means that the casting is cut there at a plane of
            symmetry; ``outer`` must then hold a ``SymmetryPlane`` for it. A value above 0 is needed
            on the side of an open top too, where ``mold_above_open_top_m`` can replace it.
        bodies: the bodies besides the casting.
        materials: the resolved materials by id; from the profile when left out.
        mold_type: mold type for the parameters of the profile, if they depend on it.
        spacing_m: voxel edge length of the grid. When left out, it is chosen from the thinnest
            wall, and finer where :data:`AUTO_SPACING_CELL_BUDGET` cells allow it.
        thinnest_wall_m: known thickness of the thinnest wall, instead of the estimate.
        outer: conditions on the outer sides of the mold box, adiabatic when left out, and on
            the open tops, which have no default. The mold beside the shaft above an open top
            gives off no heat to it, unless ``Side.OUTSIDE`` has a condition. A ``SymmetryPlane``
            cuts the casting where the sand thickness is 0. With mold before it the run warns.
        open_casting_top: whether the top of the casting is open to the air.
        up: the direction that is up, for the open tops; from the mold orientation of the
            project when left out. Without an open top it is not used and not checked.
        mold_above_open_top_m: how far the mold stands above the highest open top; 0 when they are
            level. It replaces the sand thickness on that side. Left out, the sand thickness sets
            the height of the mold, and the run warns.
        thermocouples: points where the temperature of every step is recorded.
        metal_contents: whether a voxel at the surface of the metal holds the metal that the model
            has there (:mod:`mrfoundry.mesh.metal_contents`). Without it every metal voxel counts
            as full, as up to solver version 6.
    """

    settings: RunSettings
    alloy_id: str | None = None
    sand_material: str | None = None
    pour_temperature_k: SourcedValue | None = None
    mold_temperature_k: SourcedValue | None = None
    sand_thickness_m: ArrayLike | None = None
    bodies: Sequence[MoldAssemblyBody] = ()
    materials: Mapping[str, ResolvedMaterial] | None = None
    mold_type: str | None = None
    spacing_m: float | None = None
    thinnest_wall_m: float | None = None
    outer: OuterConditions | None = None
    thermocouples: Sequence[Thermocouple] = ()
    open_casting_top: bool = False
    up: ArrayLike | None = None
    mold_above_open_top_m: float | None = None
    metal_contents: bool = True

    def __post_init__(self) -> None:
        _require_bool("open_casting_top", self.open_casting_top)
        _require_bool("metal_contents", self.metal_contents)


@dataclass(frozen=True, kw_only=True)
class RunLimits:
    """Limits of a run; ``None`` means no limit.

    Attributes:
        max_time_steps: largest number of time steps.
        max_memory_bytes: largest memory of the run.
        max_duration_s: longest duration.
        max_cells: largest number of cells of the grid and of the domain.
    """

    max_time_steps: int | None = None
    max_memory_bytes: int | None = None
    max_duration_s: float | None = None
    max_cells: int = MAX_CELLS

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if value is not None and not 0 < value < math.inf:
                raise ValueError(f"{name} must be a finite number above zero, got {value!r}")


class EstimatedObserver(StepObserver, Protocol):
    """An observer that can say before the run how much memory it needs.

    One that also has a method ``step_duration_s(domain)``, the most wall-clock time per step in
    seconds, has it counted in :attr:`RunEstimate.duration_s`.
    """

    def memory_bytes(self, domain: MaterialDomain) -> int:
        """Most memory it holds at one time during a run on ``domain``; changes nothing."""
        ...


@dataclass(frozen=True)
class RunEstimate:
    """What a run will take (module docstring, "Estimate").

    ``None`` stands for a figure that was not worked out because the memory was found to be above
    its limit before.

    Attributes:
        cells: cells of the domain.
        metal_cells: those of them that hold metal; ``None`` when the run is refused before they
            are known.
        memory_bytes: peak memory of the run with its observers. Without ``metal_cells`` it is a
            part of it: that of the run without its metal and observers or, when a voxel grid or the
            box of a body is too large, the cells and the memory to fill that one.
        time_step_s: length of a time step.
        time_steps: number of time steps up to the end time.
        limiting_material: material of the cell that sets the step limit.
        duration_s: time these steps take on this machine, with the observers that say how long
            they take at most; like the number of steps an upper bound when the run may stop
            earlier because all metal is solid.
    """

    cells: int
    metal_cells: int | None
    memory_bytes: int
    time_step_s: float | None = None
    time_steps: int | None = None
    limiting_material: str | None = None
    duration_s: float | None = None


@dataclass(frozen=True)
class RunProgress:
    """How far a run is.

    Attributes:
        time_s: simulated time.
        end_time_s: simulated time at which the run ends at the latest.
        step_count: number of steps taken.
        max_step_count: number of steps up to ``end_time_s``.
        solid_share: share of the metal volume that is fully solid, from 0 to 1. It falls when
            solid metal melts again next to hotter metal.
        max_remaining_s: wall-clock time for the rest of the steps, at the mean speed so far. With
            ``stop_when_solid`` the run usually ends earlier.
    """

    time_s: float
    end_time_s: float
    step_count: int
    max_step_count: int
    solid_share: float
    max_remaining_s: float


type RunProgressReporter = Callable[[RunProgress], None]
type TrialReporter = Callable[[RunEstimate], None]
type StopRequest = Callable[[], bool]


class MissingInputsError(ValueError):
    """Inputs of a run are missing.

    Attributes:
        missing: one line for each of them.
    """

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = tuple(missing)
        lines = "".join(f"\n- {line}" for line in self.missing)
        super().__init__(
            "the solidification run needs inputs that are missing (there are no defaults):" + lines
        )


def _remedy(estimate: RunEstimate, settings: RunSettings) -> str:
    if estimate.time_steps is None:  # refused for its memory, before the steps were known
        return "A coarser grid or less sand takes less memory"
    if settings.time_step_s is None:
        text = "A coarser grid, less sand or an earlier end time makes it smaller"
        if settings.safety_factor is not None and settings.safety_factor < 1.0:
            text += ", and a larger safety factor takes fewer steps"
        return text
    return (
        f"The inputs give a time step of {settings.time_step_s:.6g} s: a longer one or an earlier "
        "end time takes fewer steps; a coarser grid or less sand takes less memory and time"
    )


def _early_stop(estimate: RunEstimate, settings: RunSettings) -> str:
    if not settings.stop_when_solid or estimate.time_steps is None:
        return ""
    return (
        f". The estimate is for all steps up to the end time of {settings.end_time_s:.6g} s, but "
        "the run stops when all metal is solid: give an end time not far above the time you expect"
    )


class RunRefusedError(ValueError):
    """The estimate of a run is above a limit the caller gave.

    Attributes:
        estimate: the estimate.
        exceeded: one line for each limit it is above.
    """

    def __init__(
        self,
        estimate: RunEstimate,
        exceeded: Sequence[str],
        settings: RunSettings,
        remedy: str | None = None,
    ) -> None:
        self.estimate = estimate
        self.exceeded = tuple(exceeded)
        super().__init__(
            f"the solidification run was not started: {'; '.join(exceeded)}. "
            f"{remedy or _remedy(estimate, settings)}{_early_stop(estimate, settings)}"
        )


class ObserverFailedError(RuntimeError):
    """An observer failed after the last step: the run is complete, the observer is not.

    The error of the observer is the ``__cause__``; with several, that of the first one.

    Keep ``run`` and not the error: its traceback holds the memory of the solver.

    Attributes:
        run: the finished run. Its times and temperatures can be used as always; a warning
            (:data:`OBSERVER_FAILED_QUANTITY`) names the observers without a result.
        observers: names of the observers that failed. Do not use what they hold.
    """

    def __init__(self, run: SolidificationRun, observers: Sequence[str]) -> None:
        self.run = run
        self.observers = tuple(observers)
        names = ", ".join(repr(name) for name in observers)
        super().__init__(
            f"these observers failed after the last step of the solidification run and have no "
            f"result: {names}. The run itself is not affected and is in the attribute 'run' of "
            "this error"
        )

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (self.run, self.observers)


@dataclass(frozen=True)
class RegionTimes:
    """When one kind of metal froze.

    Attributes:
        category: casting, riser or gating.
        volume_m3: volume of the metal in its cells, as the run counts it: with
            :attr:`SolidificationInputs.metal_contents` a cell at the surface is not always full.
        last_solidification_time_s: when its last cell became fully solid; ``None`` when part of
            it was not solid at the end of the run. If the run ended before all metal was solid, a
            region that was solid by then can still have melted again later.
        unfinished_volume_m3: that of the cells that were not fully solid at the end.
    """

    category: MaterialCategory
    volume_m3: float
    last_solidification_time_s: float | None
    unfinished_volume_m3: float


@dataclass(frozen=True)
class BodyTimes:
    """When one metal body froze, such as one of several risers.

    The body has the cells it keeps in the domain: a cell where bodies overlap counts only for the
    body that got it. The volume is that of the metal in these cells, with all metal of a cell where
    two bodies meet. It is not the volume of the drawn body, and two overlapping bodies do not count
    their common part twice. Bodies that come in one file, such as two risers in one mesh, are one
    body with one time.

    Attributes:
        name: name of the body; :data:`CASTING_BODY_NAME` for the casting.
        category: casting, riser or gating.
        volume_m3: volume of the metal in its cells, as in :class:`RegionTimes`; 0 for a body
            without a cell, which a warning of the domain names.
        last_solidification_time_s: when its last cell became fully solid, as in
            :class:`RegionTimes`; ``None`` when part of it was not solid at the end of the run, or
            when it has no cell.
        unfinished_volume_m3: that of the cells that were not fully solid at the end.
    """

    name: str
    category: MaterialCategory
    volume_m3: float
    last_solidification_time_s: float | None
    unfinished_volume_m3: float


RISER_COMPARISON_LIMITS: Final = (
    "This compares each riser with the last voxel of the whole casting, not with the part of the "
    "casting it is meant to feed. A small difference can come from the voxel grid alone, and so "
    "can its sign: repeat the run with a smaller voxel. If the run ended before all metal was "
    "solid, a body that was solid can still have melted again later: the order is then that at the "
    "end of the run. The comparison does not check the riser necks, the feeding distance or "
    "centerline porosity, so it does not show that a riser feeds the casting."
)
"""What a :class:`RiserComparison` leaves out. Show it with the numbers."""


class SolidificationOrder(StrEnum):
    """Whether a riser was solid before or after the casting."""

    BEFORE = "before"
    AFTER = "after"
    SAME = "same"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RiserComparison:
    """Which was solid first, one riser or the whole casting, and by how much.

    Plain times, not a verdict and without a threshold; see :data:`RISER_COMPARISON_LIMITS`. When
    the run ended before all metal was solid, a body that was solid by then can still have melted
    again later, so the comparison is that at the end of the run.

    Attributes:
        name: name of the riser.
        order: whether the riser was solid before or after the last cell of the casting. It is
            known too when only one of the two was solid at the end of the run: that one was
            first. Unknown when neither was solid, or when one of them has no cell.
        riser_time_s: last solidification time of the riser; ``None`` when part of it was not
            solid at the end of the run, or when it has no cell.
        casting_time_s: the same of the whole casting.
        end_time_s: end of the run.
    """

    name: str
    order: SolidificationOrder
    riser_time_s: float | None
    casting_time_s: float | None
    end_time_s: float

    @property
    def solid_after_casting_s(self) -> float | None:
        """Time of the riser minus that of the casting: negative when the riser was solid first.

        ``None`` when one of the two times is not known, even if the order is.
        """
        if self.riser_time_s is None or self.casting_time_s is None:
            return None
        return self.riser_time_s - self.casting_time_s

    def describe_early(self, *, separate_castings: bool = False) -> str | None:
        """One line for a riser that was solid before the casting, ``None`` for any other.

        An observation of the calculated times for the table of results, not a warning and without a
        threshold: a riser can rightly be solid before a part of the casting that another riser
        feeds, and a small lead can come from the grid (:data:`RISER_COMPARISON_LIMITS`). Only
        times that are equal but for the rounding of the calculation count as equal.

        Args:
            separate_castings: whether the run warned that the casting model holds separate bodies
                (:data:`SEPARATE_CASTINGS_QUANTITY`). The line then says that the riser is
                compared with all of them together.
        """
        if self.order is not SolidificationOrder.BEFORE:
            return None
        assert self.riser_time_s is not None
        more = (
            ". The casting model holds separate bodies, and the riser is compared with all of them "
            "together: the casting that this riser feeds may have been solid first"
            if separate_castings
            else ""
        )
        if self.casting_time_s is None:
            riser_s, end_s = _told_apart(self.riser_time_s, self.end_time_s)
            return (
                f"riser {self.name!r} was solid after {riser_s} s, before the casting (part of it "
                f"not solid at the end of the run, {end_s} s): from then on it feeds nothing{more}"
            )
        if math.isclose(self.riser_time_s, self.casting_time_s, rel_tol=_TIME_ROUNDING_RTOL):
            return None
        riser_s, casting_s = _told_apart(self.riser_time_s, self.casting_time_s)
        return (
            f"riser {self.name!r} was solid after {riser_s} s, before the casting "
            f"({casting_s} s): from then on it feeds nothing{more}"
        )

    def describe(self) -> str:
        """The comparison in words. Three digits each; a least lead is rounded down."""
        riser, end = f"Riser {self.name!r}", _three_digits(self.end_time_s)
        difference_s = self.solid_after_casting_s
        if self.order is SolidificationOrder.UNKNOWN:
            return (
                f"{riser}: not known whether it or the casting was solid first, because neither "
                f"was solid at the end of the run ({end} s) or one of them has no voxel."
            )
        if self.riser_time_s is None:
            assert self.casting_time_s is not None
            casting_s = self.casting_time_s
            return (
                f"{riser}: solid after the casting{_lead(self.end_time_s - casting_s)}. The "
                f"last voxel of the casting was solid at {_three_digits(casting_s)} s, and part of "
                f"the riser was not solid at the end of the run ({end} s)."
            )
        riser_s = _three_digits(self.riser_time_s)
        if self.casting_time_s is None:
            return (
                f"{riser}: solid before the casting{_lead(self.end_time_s - self.riser_time_s)}"
                f". The riser was solid at {riser_s} s, and part of the casting was not solid at "
                f"the end of the run ({end} s)."
            )
        assert difference_s is not None
        times = f"(riser {riser_s} s, casting {_three_digits(self.casting_time_s)} s)"
        if self.order is SolidificationOrder.SAME:
            return f"{riser}: solid at the same time as the last voxel of the casting {times}."
        return (
            f"{riser}: solid {_three_digits(abs(difference_s))} s {self.order.value} the last "
            f"voxel of the casting {times}."
        )


def _three_digits(value: float) -> str:
    return f"{float(f'{value:.3g}'):g}"


_TIME_ROUNDING_RTOL: Final = 1e-9
"""Relative difference of two calculated times that is taken as rounding. In a symmetric mold two
equal bodies can differ by the last digit of a float."""


def _digits(value: float, digits: int = 4) -> str:
    return np.format_float_positional(float(f"{value:.{digits}g}"), trim="-")


def _told_apart(first: float, second: float) -> tuple[str, str]:
    """Two values with four digits, or as many as it takes to tell them apart."""
    for digits in range(4, 18):  # 17 digits tell any two floats apart
        texts = _digits(first, digits), _digits(second, digits)
        if texts[0] != texts[1]:
            return texts
    return _digits(first), _digits(second)


def _lead(difference_s: float) -> str:
    """The least lead of the body that was solid first, rounded down so that it stays true."""
    if difference_s <= 0.0:
        return ""
    down = Context(prec=3, rounding=ROUND_DOWN).create_decimal(difference_s)
    return f", by more than {float(down):g} s"


def compare_risers_with_casting(
    bodies: Iterable[BodyTimes], end_time_s: float
) -> tuple[RiserComparison, ...]:
    """Compare the last solidification time of each riser with that of the whole casting.

    Args:
        bodies: the times of the metal bodies: :attr:`SolidificationRun.bodies`, or
            ``BodyTimes(**body)`` for each of ``workflow_provenance["bodies"]`` of a loaded result.
        end_time_s: end of the run, ``end_time_s`` of the result.

    Returns:
        One comparison per riser, in the order given. Show :data:`RISER_COMPARISON_LIMITS` with
        them.
    """
    given = tuple(bodies)
    # The category is a text in a results file, so it is compared with ==.
    casting = [b for b in given if b.category == MaterialCategory.CASTING and b.volume_m3 > 0.0]
    known_s = [
        b.last_solidification_time_s for b in casting if b.last_solidification_time_s is not None
    ]
    casting_s = max(known_s) if known_s and len(known_s) == len(casting) else None

    def order(riser: BodyTimes) -> SolidificationOrder:
        riser_s = riser.last_solidification_time_s
        if not casting or riser.volume_m3 == 0.0 or (riser_s is None and casting_s is None):
            return SolidificationOrder.UNKNOWN
        if riser_s is None:
            return SolidificationOrder.AFTER
        if casting_s is None or riser_s < casting_s:
            return SolidificationOrder.BEFORE
        return SolidificationOrder.AFTER if riser_s > casting_s else SolidificationOrder.SAME

    return tuple(
        RiserComparison(
            name=body.name,
            order=order(body),
            riser_time_s=body.last_solidification_time_s,
            casting_time_s=casting_s,
            end_time_s=end_time_s,
        )
        for body in given
        if body.category == MaterialCategory.RISER
    )


@dataclass(frozen=True, eq=False)
class SolidificationRun:
    """A finished run.

    Attributes:
        result: the fields, times and curves of the solver.
        regions: the times of casting, risers and gating, for those that have cells. With several
            risers this is the time of the last one.
        bodies: the times of each metal body: the casting first, then the others in the order of
            the inputs. When all bodies of a category are solid, the latest of their times is
            that of its region.
        domain: the domain of the run with its bodies and interface areas.
        estimate: the estimate made before it.
        timings_s: wall-clock time of each stage.
        warnings: every warning of the import, the inputs, the grid, the domain, the solver and
            the observers (rule 11), in the form a project stores them.
        source_keys: keys of the sources of the two temperatures and the material properties.
        provenance: JSON-serializable record of the model, the inputs, the materials, the grid,
            the solver and the observers.
    """

    result: SolidificationResult
    regions: tuple[RegionTimes, ...]
    bodies: tuple[BodyTimes, ...]
    domain: GeneratedMaterialDomain
    estimate: RunEstimate
    timings_s: Mapping[str, float]
    warnings: tuple[AnalysisWarning, ...]
    source_keys: tuple[str, ...]
    provenance: dict[str, Any]


@dataclass(frozen=True)
class _Temperature:
    """One of the two temperatures, with where it comes from."""

    value_k: float
    source_keys: tuple[str, ...]
    origin: str
    warnings: tuple[RuleWarning, ...]

    def to_provenance(self) -> dict[str, Any]:
        return {
            "value_k": self.value_k,
            "source_keys": list(self.source_keys),
            "origin": self.origin,
        }


@dataclass(frozen=True, eq=False)
class PreparedSolidification:
    """A run that is ready to start: its inputs are complete and it is within the limits.

    Attributes:
        domain: the domain of casting and mold.
        estimate: what the run will take.
        spacing_source: what set the voxel spacing.
        model_volume_m3: volume of the casting model (:attr:`ImportResult.volume_m3`); ``None``
            when it is not known, as for a run on a surface without a project.
    """

    domain: GeneratedMaterialDomain
    estimate: RunEstimate
    spacing_source: SpacingSource
    model_volume_m3: float | None
    _inputs: SolidificationInputs
    _materials: Mapping[str, ResolvedMaterial]
    _pour: _Temperature
    _mold: _Temperature
    _update_step: UpdateStepFactory
    _observers: tuple[EstimatedObserver, ...]
    _warnings: tuple[AnalysisWarning, ...]
    _provenance: Mapping[str, Any]
    _timings_s: Mapping[str, float] = field(default_factory=dict)

    @property
    def casting_voxel_volume_m3(self) -> float:
        """Volume of the voxels of the casting, each counted whole."""
        # The grid ends outside all metal, and no other body takes a cell from the casting.
        (casting,) = (body for body in self.domain.bodies if body.name == CASTING_BODY_NAME)
        return casting.cell_count * self.domain.domain.cell_volume_m3

    @property
    def casting_volume_m3(self) -> float:
        """Volume of the casting that the run counts, as in :attr:`BodyTimes.volume_m3`.

        With :attr:`SolidificationInputs.metal_contents` a voxel at the joint of two metal bodies
        holds metal of both and counts for the body it belongs to."""
        volume_m3 = self.casting_voxel_volume_m3
        contents = self.domain.metal_contents
        if contents is None:
            return volume_m3
        names = self.domain.metal_bodies
        extra = contents.sums(_bodies_of_contents(self.domain, contents), len(names) + 1)
        number = names.index(CASTING_BODY_NAME) + 1
        return volume_m3 + float(extra[number]) * self.domain.domain.cell_volume_m3

    @property
    def warnings(self) -> tuple[AnalysisWarning, ...]:
        """What is known before the run: about the import, the inputs, the materials, the grid,
        the bodies in it and the places of the thermocouples. The result has these
        warnings and those of the run."""
        return self._warnings

    def run(
        self,
        *,
        check_cancelled: CancelCheck | None = None,
        report_stage: StageReporter | None = None,
        report_progress: RunProgressReporter | None = None,
        stop_requested: StopRequest | None = None,
    ) -> SolidificationRun:
        """Simulate the solidification, with the observers that it was prepared with.

        Args:
            check_cancelled: called before the run and before every time step; raises to stop.
            report_stage: called with :data:`STAGE_SOLIDIFICATION`.
            report_progress: called with the progress (module docstring).
            stop_requested: asked after a step whether to end the run with the result so far.

        Raises:
            ValueError: an observer cannot work with this run.
            ObserverFailedError: an observer failed after the last step; it carries the run.
        """
        watched = [_Watched(observer) for observer in self._observers]
        observers: Sequence[StepObserver] = watched
        _check_callable(report_progress=report_progress, stop_requested=stop_requested)
        stages = _Stages(check_cancelled, report_stage, dict(self._timings_s))
        stages.start(STAGE_SOLIDIFICATION)
        if report_progress is not None:
            assert self.estimate.time_steps is not None  # known for a run that was not refused
            end_time_s = self._inputs.settings.end_time_s
            progress = _Progress(report_progress, end_time_s, self.estimate.time_steps)
            observers = (*watched, progress)
        try:
            result = _simulate(
                self.domain,
                self._inputs,
                self._materials,
                self._pour,
                self._mold,
                lambda problem: _CheckedStep(self._update_step(problem), check_cancelled),
                observers,
                stop_requested,
            )
        except Exception as error:  # of report_progress, after the observers have finished
            for observer in watched:
                if observer.error is not None:
                    _add_note(
                        error,
                        f"before that, the observer {observer.name!r} failed after the last step "
                        f"({type(observer.error).__name__})",
                    )
            raise
        stages.stop()
        warnings = _unique([*self._warnings, *(_rule_warning(w) for w in result.warnings)])
        keys = (*self._pour.source_keys, *self._mold.source_keys, *result.source_keys)
        run = SolidificationRun(
            result=result,
            regions=_region_times(result, self.domain.metal_contents),
            bodies=_body_times(result, self.domain),
            domain=self.domain,
            estimate=self.estimate,
            timings_s=stages.timings_s,
            warnings=warnings,
            source_keys=tuple(dict.fromkeys(keys)),
            provenance={
                **self._provenance,
                "simulation": result.provenance,
                "warnings": [warning.model_dump(mode="json") for warning in warnings],
            },
        )
        failed = [observer for observer in watched if observer.error is not None]
        if failed:
            raise ObserverFailedError(run, [observer.name for observer in failed]) from failed[
                0
            ].error
        return run


def run_solidification(
    model: str | os.PathLike[str] | LoadedProject | SurfaceMesh,
    inputs: SolidificationInputs,
    *,
    registry: ReaderRegistry | None = None,
    resolver: ProfileResolver | None = None,
    limits: RunLimits | None = None,
    update_step: UpdateStepFactory = NativeUpdateStep,
    observers: Sequence[EstimatedObserver] = (),
    check_cancelled: CancelCheck | None = None,
    report_stage: StageReporter | None = None,
    report_trial: TrialReporter | None = None,
    report_progress: RunProgressReporter | None = None,
    stop_requested: StopRequest | None = None,
    now: datetime | None = None,
) -> SolidificationRun:
    """Simulate how the casting freezes in its mold (module docstring).

    The arguments and errors are those of :func:`prepare_solidification` and
    :meth:`PreparedSolidification.run`.
    """
    _check_callable(report_progress=report_progress, stop_requested=stop_requested)
    prepared = prepare_solidification(
        model,
        inputs,
        registry=registry,
        resolver=resolver,
        limits=limits,
        update_step=update_step,
        observers=observers,
        check_cancelled=check_cancelled,
        report_stage=report_stage,
        report_trial=report_trial,
        now=now,
    )
    return prepared.run(
        check_cancelled=check_cancelled,
        report_stage=report_stage,
        report_progress=report_progress,
        stop_requested=stop_requested,
    )


def prepare_solidification(
    model: str | os.PathLike[str] | LoadedProject | SurfaceMesh,
    inputs: SolidificationInputs,
    *,
    registry: ReaderRegistry | None = None,
    resolver: ProfileResolver | None = None,
    limits: RunLimits | None = None,
    update_step: UpdateStepFactory = NativeUpdateStep,
    observers: Sequence[EstimatedObserver] = (),
    check_cancelled: CancelCheck | None = None,
    report_stage: StageReporter | None = None,
    report_trial: TrialReporter | None = None,
    now: datetime | None = None,
) -> PreparedSolidification:
    """Check the inputs, build the domain and estimate the run with its observers.

    Args:
        model: the casting: a ``.mrcast`` file, a loaded project or a surface mesh in meters.
        inputs: the inputs of the run.
        registry: readers for the model of a project; not needed for a surface mesh.
        resolver: the foundry profile, for temperatures and materials the inputs leave out.
        limits: limits of the run; without them only the number of cells is limited.
        update_step: makes the implementation of the time step (module docstring, "Time step").
        check_cancelled: called before every stage and trial step; raises to stop.
        report_stage: called with the key of each stage before it starts.
        report_trial: called once with the cells and the memory of the run, after the check of
            the memory limit and before the trial steps take most of that memory. The figures of
            the time are still ``None``. An exception it raises stops the preparation.
        now: time of the run for the provenance; the current UTC time when left out.

    Raises:
        MissingInputsError: inputs are missing; the error names all of them.
        RunRefusedError: the estimate is above a limit.
        mrfoundry.mesh.errors.CellLimitError: the grid or the domain has too many cells.
        ValueError: an input cannot be used, the project has no casting model, two observers share
            a name, or an observer gives a memory that is not a whole number of bytes.
        TypeError: a project is given without ``registry``, or an observer is a class instead of an
            object, has a name that is not text, or does not say how much memory it needs.
        mrfoundry.core.profile.ProfileResolutionError: the profile gives no clear answer.
        mrfoundry.project.ProjectFileError: the project file cannot be read.
        mrfoundry.geometry.model_readers.ModelImportError: the stored model cannot be read.
    """
    _check_callable(report_trial=report_trial)
    observers = _checked_observers(observers)
    limits = RunLimits() if limits is None else limits
    created_at = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    stages = _Stages(check_cancelled, report_stage, {})

    project: LoadedProject | None = None
    if not isinstance(model, SurfaceMesh):
        project = model if isinstance(model, LoadedProject) else load_project(Path(model))
    alloy_id = _alloy_id(inputs, project)
    _check_bodies(inputs.bodies, alloy_id)
    open_tops = _open_tops(inputs)
    up = _up(inputs, project) if open_tops else None
    given = _Given.collect(
        inputs, alloy_id, resolver, _missing_for_open_tops(inputs, open_tops, up)
    )

    imported: ImportResult | None = None
    if project is not None:
        if registry is None:
            raise TypeError("a project needs the registry of readers for its casting model")
        if project.project.casting_model is None:
            raise ValueError(f"project {project.project.name!r} has no casting model to simulate")
        stages.start(STAGE_MODEL_IMPORT)
        imported = import_casting_model_from_project(project, registry, now=created_at)
        mesh = imported.mesh
    else:
        assert isinstance(model, SurfaceMesh)
        mesh = model

    stages.start(STAGE_GRID_GENERATION)
    casting = MoldAssemblyBody(CASTING_BODY_NAME, BodyRole.CASTING, mesh)
    bodies = (casting, *inputs.bodies)
    domain_bodies = [
        DomainBody(
            body.name, body.role.category, body.material or given.alloy_id, body.surface_mesh
        )
        for body in bodies
    ]

    metal = [body for body in domain_bodies if body.category.is_metal]

    def fitting_m(
        which: Sequence[DomainBody] = domain_bodies, max_cells: int = limits.max_cells
    ) -> float | None:
        return fitting_spacing_m(
            which,
            mesh.bounds_m,
            sand_thickness_m=given.sand_thickness_m,
            open_tops=open_tops,
            up=up,
            mold_above_open_top_m=inputs.mold_above_open_top_m,
            max_cells=max_cells,
        )

    searching = inputs.spacing_m is None and inputs.thinnest_wall_m is None
    try:
        grid = generate_voxel_grid(
            mesh,
            inputs.spacing_m,
            thinnest_wall_m=inputs.thinnest_wall_m,
            max_cells=limits.max_cells,
            check_cell_count=lambda cells: _refuse_large_grid(
                cells, limits, inputs, searching=searching
            ),
        )
    except CellLimitError as error:
        if inputs.spacing_m is None:
            raise
        raise _with_fitting_spacing(error, fitting_m(), mesh) from None
    source: SpacingSource = "given" if inputs.spacing_m is not None else "thinnest_wall"
    if source == "thinnest_wall" and finer_spacing_possible(grid.warnings):
        # A long core is cut off at the end of the mold, so its size does not use up the budget.
        budget_m = fitting_m(metal, AUTO_SPACING_CELL_BUDGET)
        limit_m = fitting_m()
        if budget_m is not None and limit_m is not None:
            finest_m = max(budget_m, limit_m)
            if finest_m < grid.grid.max_spacing_m:
                source = "cell_budget" if budget_m > limit_m else "cell_limit"
                grid = _finer_grid(mesh, inputs, limits, finest_m, source)
    elif source == "thinnest_wall":
        source = "cell_limit"
        _require_two_voxels_across_wall(
            grid, f"the casting alone reaches max_cells={limits.max_cells}", "raise max_cells"
        )
    stages.start(STAGE_MATERIAL_DOMAIN)

    def check_memory(cells: int) -> None:
        memory = cells * _run_bytes_per_cell(inputs, given, update_step)
        _refuse_above(RunEstimate(cells, None, memory), limits, inputs.settings)

    def check_body(name: str, cells: int) -> None:
        remedy = "A smaller body or a coarser spacing_m takes less memory"
        _refuse_large_fill(f"the box of body {name!r}", cells, limits, inputs.settings, remedy)

    def domain_on(grid: GeneratedVoxelGrid) -> GeneratedMaterialDomain:
        return generate_material_domain(
            domain_bodies,
            grid.grid,
            sand_thickness_m=given.sand_thickness_m,
            sand_material=given.sand_material,
            open_tops=open_tops,
            up=up,
            mold_above_open_top_m=inputs.mold_above_open_top_m,
            max_cells=limits.max_cells,
            finer_possible=source != "cell_limit",
            check_cell_count=check_memory,
            check_body_cells=check_body,
            with_metal_contents=inputs.metal_contents,
        )

    too_large: CellLimitError | None = None
    try:
        domain = domain_on(grid)
    except CellLimitError as error:
        if inputs.spacing_m is not None:
            raise _with_fitting_spacing(error, fitting_m(), mesh) from None
        # Without the traceback, which would keep the arrays of the first attempt.
        too_large = error.with_traceback(None)
    if too_large is not None:
        without_m = fitting_m(metal)
        # A core or chill is cut off at the end of the mold, but its whole box has to fit.
        long = [
            body.name
            for body in domain_bodies
            if not body.category.is_metal
            and without_m is not None
            and ((with_m := fitting_m([*metal, body])) is None or with_m > without_m)
        ]
        grid = _coarser_grid(mesh, grid, too_large, fitting_m(), limits, long)
        source = "cell_limit"
        domain = domain_on(grid)
    _require_free_open_tops(domain, inputs.outer)
    _require_contacts(domain.domain, given)
    separate = _separate_bodies_warnings(bodies, check_cancelled)

    stages.start(STAGE_RUN_ESTIMATE)
    estimate, input_warnings = _estimate(
        domain, inputs, given, limits, update_step, observers, check_cancelled, report_trial
    )
    stages.stop()

    if source == "given":
        # Both, before they are compared. The record of the run keeps the warnings of the grid.
        grid = replace(grid, warnings=tuple(map(_finer_spacing_advised, grid.warnings)))
        domain = replace(domain, warnings=tuple(map(_finer_spacing_advised, domain.warnings)))
    domain, on_grid = _casting_checked_once(domain, grid.warnings)
    if domain.metal_contents is not None:
        domain, on_grid = _true_metal_told(domain, on_grid)
    warnings = [
        *([] if imported is None else [_import_warning(w) for w in imported.warnings]),
        *(_rule_warning(w) for w in (*given.warnings, *on_grid)),
        *(_rule_warning(w) for w in _uncut_casting_warnings(domain)),
        *(_rule_warning(w) for w in _mold_height_warnings(domain)),
        *(_rule_warning(w) for w in separate),
        # Those of the solver, in its order: the result has them again, and each only once.
        *(_rule_warning(w) for w in (*domain.warnings, *input_warnings)),
    ]
    return PreparedSolidification(
        domain=domain,
        estimate=estimate,
        spacing_source=source,
        model_volume_m3=None if imported is None else imported.volume_m3,
        _inputs=inputs,
        _materials=given.materials,
        _pour=given.pour,
        _mold=given.mold,
        _update_step=update_step,
        _observers=observers,
        _warnings=_unique(warnings),
        _provenance=_provenance(
            created_at,
            project,
            imported,
            bodies,
            open_tops,
            up,
            inputs,
            given,
            grid,
            limits,
            estimate,
            resolver,
            source,
        ),
        _timings_s=stages.timings_s,
    )


def _with_fitting_spacing(
    error: CellLimitError, fitting_m: float | None, mesh: SurfaceMesh
) -> CellLimitError:
    """The error of a given spacing with the one that would fit.

    None is named where the casting itself would then be fewer than two voxels thick.
    """
    if fitting_m is None:
        return error
    low, high = mesh.bounds_m
    # The layout shortens the voxels until a whole number of them spans the casting.
    if math.ceil(float(np.min(high - low)) / fitting_m) < MIN_VOXELS_LEFT_ACROSS_WALL:
        return error
    reason, found, rest = str(error).partition(";")
    return CellLimitError(f"{reason} (a spacing of {fitting_m:g} m would fit){found}{rest}")


def _require_two_voxels_across_wall(grid: GeneratedVoxelGrid, reason: str, remedy: str) -> None:
    """Refuse an automatic ``grid`` at the cell limit that hardly resolves the thinnest wall."""
    wall_m, left = grid.thinnest_wall_m, grid.voxels_across_thinnest_wall
    if wall_m is None or left is None:
        return  # not determined, and a warning says why
    band_voxels = wall_count_band_voxels(grid.grid)
    if left >= MIN_VOXELS_LEFT_ACROSS_WALL * (1.0 - COUNT_RTOL) - band_voxels:
        return
    left_text, least_text = outside_limit_texts(
        left, MIN_VOXELS_LEFT_ACROSS_WALL, side="below", value_spec=".2g"
    )
    estimated = ""
    if grid.thinnest_wall_source == "estimated":
        estimated = " (an estimate)"
        remedy += ", and give thinnest_wall_m if you know the wall"
    raise CellLimitError(
        f"{reason}, and the finest spacing that fits, {grid.grid.max_spacing_m:.3g} m, leaves "
        f"only {left_text} voxels across the thinnest wall of {wall_m:.3g} m{estimated}, where an "
        "automatic "
        f"spacing needs at least {least_text} (a spacing_m that you give is used all the same); "
        f"{remedy}"
    )


def _finer_grid(
    mesh: SurfaceMesh,
    inputs: SolidificationInputs,
    limits: RunLimits,
    spacing_m: float,
    source: SpacingSource,
) -> GeneratedVoxelGrid:
    """The grid of ``spacing_m``, finer than the thinnest wall needs.

    The wall is estimated again, and a thin one that the coarser grid did not show can have fewer
    than four voxels: a warning of the grid says so. No grid is made for that wall, because it could
    take many times the cells of the budget.
    """
    grid = generate_voxel_grid(
        mesh,
        spacing_m,
        thinnest_wall_m=inputs.thinnest_wall_m,
        max_cells=limits.max_cells,
        finer_possible=source != "cell_limit",
        check_cell_count=lambda cells: _refuse_large_grid(cells, limits, inputs),
    )
    # A section or a narrow place that the estimate leaves out matters for the spacing only. On a
    # fine grid that is every small difference in thickness, as of a draft.
    enough_m = MIN_VOXELS_ACROSS_WALL * grid.grid.max_spacing_m
    warnings = tuple(
        w
        for w in grid.warnings
        if w.quantity not in (HIDDEN_SECTION_QUANTITY, NARROW_PLACE_QUANTITY)
        or w.value is None
        or w.value < enough_m
    )
    return replace(grid, spacing_mode="auto", warnings=warnings)


def _casting_checked_once(
    domain: GeneratedMaterialDomain, on_grid: Sequence[RuleWarning]
) -> tuple[GeneratedMaterialDomain, list[RuleWarning]]:
    """The domain and the warnings of the grid without those that both give for the casting.

    The domain checks the casting on the same grid again and puts its name in front. The text of
    the grid can go on with a denser grid to use, so the domain takes that text: the solver gives
    the warnings of the domain with its result.
    """
    left = list(on_grid)
    warnings = []
    for warning in domain.warnings:
        same = [
            w
            for w in left
            if f"body {CASTING_BODY_NAME!r}: {w.message}".startswith(warning.message)
        ]
        for w in same[:1]:
            left.remove(w)
            named = f"body {CASTING_BODY_NAME!r}: {w.message}"
            warning = warning.model_copy(update={"message": named})
        warnings.append(warning)
    return replace(domain, warnings=tuple(warnings)), left


_TRUE_METAL_NOTE: Final = (
    ". This compares whole voxels; the run counts the metal that the model has in the voxels at "
    "the surface"
)


def _true_metal_told(
    domain: GeneratedMaterialDomain, on_grid: Sequence[RuleWarning]
) -> tuple[GeneratedMaterialDomain, list[RuleWarning]]:
    """The warnings that the voxels of a metal body differ in volume from its model, with a note
    that the run does not use that volume. The record of the grid in the provenance keeps the
    plain text: it is about the grid alone."""
    metal = tuple(f"body {name!r}: " for name in domain.metal_bodies)

    def told(warning: RuleWarning, *, is_metal: bool) -> RuleWarning:
        if warning.quantity != VOLUME_DEVIATION_QUANTITY or not is_metal:
            return warning
        return warning.model_copy(update={"message": warning.message + _TRUE_METAL_NOTE})

    warnings = tuple(told(w, is_metal=w.message.startswith(metal)) for w in domain.warnings)
    # Those of the grid are about the casting.
    return replace(domain, warnings=warnings), [told(w, is_metal=True) for w in on_grid]


_FINER_SPACING_ADVICE: Final = "give a finer voxel spacing"
"""Advice of a warning about a grid whose spacing was given."""


def _finer_spacing_advised(warning: RuleWarning) -> RuleWarning:
    """``warning`` with the only advice that changes a grid whose spacing was given (issue #3247).

    The checks of the grid also advise to give the thinnest wall or the spacing. Next to a
    ``spacing_m`` the thinnest wall does not change it. A warning that a given wall is thicker than
    the model keeps its text: there the wall itself is wrong.
    """
    message = warning.message
    for advice in (EXPLICIT_INPUT_ADVICE, FINER_INPUT_ADVICE, PLACE_WALL_ADVICE):
        message = message.replace(advice, _FINER_SPACING_ADVICE)
    return warning.model_copy(update={"message": message})


def _coarser_grid(
    mesh: SurfaceMesh,
    first: GeneratedVoxelGrid,
    error: CellLimitError,
    spacing_m: float | None,
    limits: RunLimits,
    long_bodies: Sequence[str],
) -> GeneratedVoxelGrid:
    """The grid of ``spacing_m`` in place of ``first``, refused with ``error`` for the cell limit.

    The thinnest wall is the one found on ``first``: a coarser grid shows it less well. The
    warnings say that the limit set the spacing (rule 11), and those of the coarser grid advise no
    finer one.

    ``long_bodies`` are the bodies other than metal without which a finer spacing would fit.
    """
    # What is too large stays in the message: it can be a body whose length unit is wrong.
    reason, _, remedy = str(error).partition("; ")
    remedy = remedy.replace("use a coarser spacing, less", "use less")
    remedy = remedy.removeprefix("use a coarser spacing, ")
    names = ", ".join(repr(name) for name in long_bodies)
    if long_bodies:
        reason = f"the box of {names} is too large for max_cells={limits.max_cells}"
        remedy = f"cut {names} to the region around the casting"
    if spacing_m is None:
        raise CellLimitError(f"{reason}, and no voxel spacing fits; {remedy}")
    wall_m = first.thinnest_wall_m
    grid = generate_voxel_grid(
        mesh,
        spacing_m,
        thinnest_wall_m=wall_m,
        max_cells=limits.max_cells,
        finer_possible=False,
    )
    grid = replace(grid, thinnest_wall_source=first.thinnest_wall_source)
    _require_two_voxels_across_wall(grid, reason, remedy)
    limit = f"the cell limit of {limits.max_cells} cells for the casting with its mold"
    because = "; "
    if long_bodies:
        because = (
            f", because of the size of {names}: cut to the region around the casting for a finer "
            "one; without that "
        )
    wanted_m, used_m = max(first.requested_spacing_m), grid.grid.max_spacing_m
    used_text, wanted_text = outside_limit_texts(m_to_mm(used_m), m_to_mm(wanted_m), side="above")
    limited = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=CELL_LIMIT_QUANTITY,
        value=used_m,
        valid_range=ValidityRange(min=0.0, max=wanted_m, unit="m"),
        message=(
            f"{limit} forces a voxel spacing of {used_text} mm instead of {wanted_text} mm"
            f"{because}a finer one is not possible for this model"
        ),
    )
    # The wall comes from the first grid, so whether it is reliable does too.
    # Whether a hidden section or a narrow place is resolved is told for the grid that is used.
    on_wall = []
    for w in first.warnings:
        if w.quantity == HIDDEN_SECTION_QUANTITY:
            on_wall.append(hidden_section_warning_on(w, grid.grid.spacing_m, finer_possible=False))
        elif w.quantity == NARROW_PLACE_QUANTITY:
            on_wall.append(narrow_place_warning_on(w, grid.grid.max_spacing_m))
        elif w.quantity == WALL_ESTIMATE_QUANTITY:
            message = w.message.replace(EXPLICIT_INPUT_ADVICE, EXPLICIT_WALL_ADVICE)
            on_wall.append(w.model_copy(update={"message": message}))
    return replace(
        grid,
        spacing_mode="auto",
        requested_spacing_m=first.requested_spacing_m,
        thinnest_wall_uncertainty_m=first.thinnest_wall_uncertainty_m,
        warnings=(limited, *on_wall, *grid.warnings),
    )


class _Stages:
    """Announces the stages, checks for a cancel before each and takes their times."""

    def __init__(
        self,
        check_cancelled: CancelCheck | None,
        report_stage: StageReporter | None,
        timings_s: dict[str, float],
    ) -> None:
        self._check = check_cancelled
        self._report = report_stage
        self.timings_s = timings_s
        self._running: tuple[str, float] | None = None

    def start(self, stage: str) -> None:
        self.stop()
        if self._check is not None:
            self._check()
        if self._report is not None:
            self._report(stage)
        self._running = (stage, time.perf_counter())

    def stop(self) -> None:
        if self._running is not None:
            stage, start = self._running
            self.timings_s[stage] = time.perf_counter() - start
            self._running = None


# --- the inputs -----------------------------------------------------------------------------


def _alloy_id(inputs: SolidificationInputs, project: LoadedProject | None) -> str | None:
    stored = None if project is None else project.project.alloy_id
    if inputs.alloy_id is not None and stored is not None and inputs.alloy_id != stored:
        raise ValueError(
            f"the inputs name the alloy {inputs.alloy_id!r}, but the project is for {stored!r}; "
            "give the alloy of the project or leave it out"
        )
    return stored if inputs.alloy_id is None else inputs.alloy_id


def _check_bodies(bodies: Sequence[MoldAssemblyBody], alloy_id: str | None) -> None:
    names = {CASTING_BODY_NAME}
    for body in bodies:
        if body.name in names:
            raise ValueError(
                f"the body name {body.name!r} is taken: every body needs its own name, and "
                f"{CASTING_BODY_NAME!r} is the name of the casting itself"
            )
        names.add(body.name)
        if body.open_top and not body.role.category.is_metal:
            raise ValueError(
                f"only metal has an open top, but {body.name!r} is a {body.role.value}"
            )
        if body.role.category.is_metal and alloy_id and body.material not in (None, alloy_id):
            raise ValueError(
                f"the {body.role.value} {body.name!r} is of {body.material!r}, but the casting is "
                f"of {alloy_id!r}: all metal of a run is one alloy"
            )


def _open_tops(inputs: SolidificationInputs) -> tuple[str, ...]:
    """Names of the bodies with an open top."""
    names = tuple(body.name for body in inputs.bodies if body.open_top)
    if inputs.open_casting_top:
        names = (CASTING_BODY_NAME, *names)
    if not names and inputs.mold_above_open_top_m is not None:
        raise ValueError(
            "mold_above_open_top_m is given, but no body has an open top; set open_top of the "
            "riser or open_casting_top, or leave it out"
        )
    if not names and inputs.outer is not None and inputs.outer.open_metal is not None:
        raise ValueError(
            "outer gives a condition for open metal, but no body has an open top; set open_top of "
            "the riser or open_casting_top, or leave the condition out"
        )
    if not names and inputs.outer is not None and Side.OUTSIDE in inputs.outer.sides:
        raise ValueError(
            "outer gives a condition for the side 'outside', which is the mold beside the shaft "
            "above an open top, but no body has an open top; set open_top of the riser or "
            "open_casting_top, or leave the condition out"
        )
    return names


def _up(
    inputs: SolidificationInputs, project: LoadedProject | None
) -> tuple[float, float, float] | None:
    """The direction that is up as a unit vector, from the inputs or the project."""
    model = None if project is None else project.project.casting_model
    orientation = None if model is None else model.mold_orientation
    stored = None if orientation is None else orientation.up
    if inputs.up is None:
        return None if stored is None else (stored[0], stored[1], stored[2])
    given = np.asarray(inputs.up, dtype=object)
    numbers = given.shape == (3,) and all(
        isinstance(value, Real) and not isinstance(value, bool) for value in given
    )
    values = given.astype(np.float64) if numbers else np.zeros(3)
    length = float(np.linalg.norm(values))
    if not (math.isfinite(length) and length > 0.0):
        raise ValueError(f"up must be a finite vector (x, y, z) other than zero, got {inputs.up!r}")
    x, y, z = (values / length).tolist()
    if stored is not None and not np.allclose((x, y, z), stored, rtol=0.0, atol=_UP_ATOL):
        raise ValueError(
            f"the inputs give up = {(x, y, z)}, but the mold orientation of the project is "
            f"{tuple(stored)}; give that of the project or leave it out"
        )
    return x, y, z


def _missing_for_open_tops(
    inputs: SolidificationInputs, open_tops: Sequence[str], up: object | None
) -> list[str]:
    if not open_tops:
        return []
    missing = []
    names = ", ".join(repr(name) for name in open_tops)
    if up is None:
        missing.append(
            f"up: the direction that is up, for the open top of {names} (or the mold orientation "
            "of the project)"
        )
    if inputs.outer is None or inputs.outer.open_metal is None:
        missing.append(
            f"outer.open_metal: the condition of the open top of {names}: adiabatic, or a heat "
            "transfer coefficient and the temperature of the environment with a source"
        )
    return missing


@dataclass(frozen=True, eq=False)
class _Given:
    """The complete inputs."""

    alloy_id: str
    sand_material: str
    sand_thickness_m: ArrayLike
    pour: _Temperature
    mold: _Temperature
    materials: Mapping[str, ResolvedMaterial]
    materials_from: str
    warnings: tuple[RuleWarning, ...]

    @classmethod
    def collect(
        cls,
        inputs: SolidificationInputs,
        alloy_id: str | None,
        resolver: ProfileResolver | None,
        missing_for_open_tops: Sequence[str],
    ) -> _Given:
        """Take every input from the caller or the profile.

        Raises:
            MissingInputsError: some are in neither.
        """
        known = None if resolver is None else resolver.materials
        materials = inputs.materials if inputs.materials is not None else known
        query = ProfileQuery(mold_type=inputs.mold_type)
        if alloy_id is not None and alloy_id in (known or {}):
            query = ProfileQuery(alloy_id=alloy_id, mold_type=inputs.mold_type)
        elif alloy_id is not None and alloy_id in (materials or {}):
            # The profile does not know the alloy of the caller, but may hold values for its
            # family, or for any alloy.
            family = (materials or {})[alloy_id].material.family
            query = ProfileQuery(alloy_family=family, mold_type=inputs.mold_type)
        pour = _temperature(
            "pour_temperature_k",
            inputs.pour_temperature_k,
            POUR_TEMPERATURE_PARAMETER,
            resolver,
            query,
        )
        mold = _temperature(
            "mold_temperature_k",
            inputs.mold_temperature_k,
            MOLD_TEMPERATURE_PARAMETER,
            resolver,
            query,
        )

        missing: list[str] = []
        if alloy_id is None:
            missing.append("alloy_id: the alloy of the casting (or the alloy of the project)")
        if inputs.sand_material is None:
            missing.append("sand_material: the material of the molding sand")
        if pour is None:
            missing.append(
                "pour_temperature_k: the pouring temperature with its source (or the profile "
                f"parameter {POUR_TEMPERATURE_PARAMETER} for this alloy)"
            )
        if mold is None:
            missing.append(
                "mold_temperature_k: the temperature of the mold before pouring with its source "
                f"(or the profile parameter {MOLD_TEMPERATURE_PARAMETER})"
            )
        if inputs.sand_thickness_m is None:
            missing.append("sand_thickness_m: the thickness of the sand around the metal")
        missing += missing_for_open_tops
        for body in inputs.bodies:
            if body.material is None and not body.role.category.is_metal:
                missing.append(f"material of the {body.role.value} {body.name!r}")
        mold_ids = [
            inputs.sand_material,
            *(body.material for body in inputs.bodies if not body.role.category.is_metal),
        ]
        used = [name for name in dict.fromkeys([alloy_id, *mold_ids]) if name is not None]
        if materials is None:
            missing.append(f"materials: the data of {', '.join(used) or 'all materials'}")
        else:
            if alloy_id is not None:
                missing += _missing_properties(alloy_id, materials, is_alloy=True)
            for mold_id in dict.fromkeys(mold_ids):
                if mold_id is not None:
                    missing += _missing_properties(mold_id, materials, is_alloy=False)
        if missing and alloy_id is not None:
            # Whether they touch is not known without the domain.
            missing += [
                f"{line}, if they touch"
                for mold_id in dict.fromkeys(mold_ids)
                if mold_id is not None
                for line in _missing_contact(alloy_id, mold_id, materials or {})
            ]
        if missing:
            raise MissingInputsError(missing)
        assert alloy_id is not None
        assert inputs.sand_material is not None
        assert inputs.sand_thickness_m is not None
        assert pour is not None
        assert mold is not None
        assert materials is not None
        origin = "caller"
        cut = _cut_sides(
            inputs.sand_thickness_m, inputs.outer, has_open_top=bool(_open_tops(inputs))
        )
        warnings = (*pour.warnings, *mold.warnings, *_symmetry_warnings(inputs.outer, cut))
        if inputs.materials is None and resolver is not None:
            profile = resolver.profile
            origin = "public" if profile is None else "profile"
            own = any(
                resolved.layer is Layer.USER
                for material in materials.values()
                if material.id in used
                or (
                    material.material.kind is MaterialKind.INTERFACE
                    and material.material.alloy_id == alloy_id
                    and material.material.mold_id in mold_ids
                )
                for resolved in material.entries.values()
            )
            if profile is not None and profile.is_draft and own:
                draft = RuleWarning(
                    code=WarningCode.LOW_CONFIDENCE,
                    quantity=PROFILE_MATERIALS_QUANTITY,
                    message=(
                        f"the materials come from the foundry profile {profile.id!r} "
                        f"r{profile.revision}, which is a draft: its values are not reviewed and "
                        "released"
                    ),
                )
                warnings = (*warnings, draft)
        return cls(
            alloy_id=alloy_id,
            sand_material=inputs.sand_material,
            sand_thickness_m=inputs.sand_thickness_m,
            pour=pour,
            mold=mold,
            materials=materials,
            materials_from=origin,
            warnings=warnings,
        )


def _temperature(
    name: str,
    given: SourcedValue | None,
    parameter: str,
    resolver: ProfileResolver | None,
    query: ProfileQuery,
) -> _Temperature | None:
    """The temperature of the caller, or else that of the profile."""
    if given is not None:
        value = check_finite(given.value, name=name)
        keys = check_source_keys(given.source_keys, parameter=name)
        warnings = () if keys else (missing_source_warning(quantity=name, value=value),)
        return _Temperature(value, keys, "caller", warnings)
    if resolver is None:
        return None
    resolved = resolver.parameter(parameter, query, unit="K")
    if resolved is None:
        return None
    result = resolved.result
    origin = "profile" if resolved.layer is ResolutionLayer.PROFILE else resolved.layer.value
    return _Temperature(result.value, tuple(result.source_keys), origin, tuple(result.warnings))


def _missing_properties(
    name: str, materials: Mapping[str, ResolvedMaterial], *, is_alloy: bool
) -> list[str]:
    """What the run needs of one alloy or mold material and does not find.

    Raises:
        ValueError: the material is of another kind.
    """
    material = materials.get(name)
    if material is None:
        return [f"material {name}"]
    kind = MaterialKind.ALLOY if is_alloy else MaterialKind.MOLD
    if material.material.kind is not kind:
        raise ValueError(
            f"the material {name!r} is of the kind {material.material.kind.value!r}, but the run "
            f"uses it as {kind.value!r}"
        )
    has = {resolved.entry.prop for resolved in material.entries.values()}
    needed = ["density_solid_kg_per_m3", "thermal_conductivity_w_per_m_k"]
    missing: list[str] = []
    model = material.material.thermal_model
    if not is_alloy:
        needed.append("specific_heat_j_per_kg_k")
    elif model is ThermalModel.ENTHALPY:
        needed += ["enthalpy_j_per_kg", "liquidus_temperature_k", "solidus_temperature_k"]
    else:
        needed += ["specific_heat_j_per_kg_k", "latent_heat_j_per_kg"]
        if model is None:
            missing.append(f"{name}: thermal_model")
        if not has & {"solid_fraction", "melting_temperature_k"}:
            missing.append(f"{name}: solid_fraction or melting_temperature_k")
        if any(
            resolved.entry.prop == "solid_fraction" and resolved.entry.basis == "volume"
            for resolved in material.entries.values()
        ):
            needed.append("density_liquid_kg_per_m3")
    return [f"{name}: {prop}" for prop in needed if prop not in has] + missing


def _missing_contact(
    alloy_id: str, mold_id: str, materials: Mapping[str, ResolvedMaterial]
) -> list[str]:
    """The heat transfer coefficient of a pair, when it is missing."""
    prop = "heat_transfer_coefficient_w_per_m2_k"
    for material in materials.values():
        pair = (material.material.alloy_id, material.material.mold_id)
        has = any(resolved.entry.prop == prop for resolved in material.entries.values())
        if material.material.kind is MaterialKind.INTERFACE and pair == (alloy_id, mold_id) and has:
            return []
    return [f"interface of {alloy_id} and {mold_id}: {prop}"]


def _require_contacts(domain: MaterialDomain, given: _Given) -> None:
    """Every alloy and mold pair that touches needs its heat transfer coefficient."""
    table = domain.table
    touching = dict.fromkeys(
        table[mold].material
        for mold in table.mold_ids
        if any(domain.face_area_m2(metal, mold) > 0.0 for metal in table.metal_ids)
    )
    missing = [
        line
        for mold_id in touching
        for line in _missing_contact(given.alloy_id, mold_id, given.materials)
    ]
    if missing:
        raise MissingInputsError(missing)


# --- the run and its estimate ---------------------------------------------------------------


def _simulate(
    domain: GeneratedMaterialDomain,
    inputs: SolidificationInputs,
    materials: Mapping[str, ResolvedMaterial],
    pour: _Temperature,
    mold: _Temperature,
    update_step: UpdateStepFactory,
    observers: Sequence[StepObserver] = (),
    stop_requested: StopRequest | None = None,
) -> SolidificationResult:
    result = simulate_solidification(
        domain,
        materials,
        initial=InstantFill(pour_temperature_k=pour.value_k, mold_temperature_k=mold.value_k),
        settings=inputs.settings,
        outer=inputs.outer,
        thermocouples=inputs.thermocouples,
        observers=observers,
        update_step=update_step,
        stop_requested=stop_requested,
    )
    # Reporting the progress changes nothing in a run, so its record does not mention it.
    result.provenance["observers"].pop(_Progress.name, None)
    return result


class _Watched:
    """An observer of the caller: its failure is told and does not cost a finished run."""

    def __init__(self, observer: StepObserver) -> None:
        self._observer = observer
        self.name: Final = observer.name
        self.error: Exception | None = None

    def start(self, run: ObservedRun) -> None:
        try:
            self._observer.start(run)
        except Exception as error:
            _add_note(
                error,
                f"raised by the observer {self.name!r} before the first step of the solidification "
                "run",
            )
            raise

    def observe(self, step: ObservedStep) -> None:
        try:
            self._observer.observe(step)
        except Exception as error:
            _add_note(
                error,
                f"raised by the observer {self.name!r} at {step.end_s:.6g} s of the solidification "
                "run, which ended there without a result",
            )
            raise

    def finish(self) -> ObserverReport:
        try:
            report = _checked_report(self._observer.finish())
        except Exception as error:  # every step is done, so the result is worth keeping
            self.error = error
            return ObserverReport(
                (
                    RuleWarning(
                        code=WarningCode.LOW_CONFIDENCE,
                        message=(
                            f"the observer {self.name!r} failed after the last step of the run "
                            f"({type(error).__name__}), so its results and warnings are missing; "
                            "the times and temperatures of the run are not affected"
                        ),
                        quantity=OBSERVER_FAILED_QUANTITY,
                    ),
                ),
                {"failed": type(error).__name__},
            )
        return report


def _checked_report(report: object) -> ObserverReport:
    """The report with its own copy of the provenance, which the observer may use again.

    One that the solver or the results file cannot take is an error.
    """
    if not isinstance(report, ObserverReport):
        raise TypeError(f"finish() must return an ObserverReport, not {type(report).__name__}")
    warnings: object = report.warnings
    if not isinstance(warnings, tuple) or not all(isinstance(w, RuleWarning) for w in warnings):
        raise TypeError("the warnings of an ObserverReport must be a tuple of RuleWarning")
    provenance: object = report.provenance
    if not isinstance(provenance, Mapping):
        raise TypeError("the provenance of an ObserverReport must be a mapping")
    given = dict(provenance)
    # The results file is strict JSON in UTF-8, which cannot hold half of a surrogate pair.
    copy = json.loads(json.dumps(given, allow_nan=False, ensure_ascii=False).encode("utf-8"))
    if copy != given:
        raise ValueError(
            "the provenance of an ObserverReport would come back changed from JSON; use only dicts "
            "with text keys, lists, text, numbers, booleans and None"
        )
    return ObserverReport(warnings, copy)


def _add_note(error: Exception, note: str) -> None:
    """Add a note, if the error takes one: it must never replace the error itself."""
    with suppress(Exception):
        error.add_note(note)


class _Progress:
    """Observer that reports how far the run is."""

    name: Final = "mrfoundry.workflow.progress"

    def __init__(self, report: RunProgressReporter, end_time_s: float, max_step_count: int) -> None:
        self._report = report
        self._end_time_s = end_time_s
        self._max_step_count = max_step_count

    def start(self, run: ObservedRun) -> None:
        solid_j_per_m3 = run.metal_table.fully_solid_enthalpy_j_per_m3
        assert solid_j_per_m3 is not None  # the solver refuses an alloy without it
        self._solid_j_per_m3 = solid_j_per_m3
        self._metal_cells = run.metal_cells
        self._step_count = 0
        self._started_s = time.perf_counter()
        self._reported_s = -math.inf
        self._waiting: tuple[float, float, NDArray[np.float64]] | None = None

    def observe(self, step: ObservedStep) -> None:
        self._step_count += 1
        now_s = time.perf_counter()
        # Counting the solid cells takes a few percent of a step, so only for a report. The state
        # of the last step may be read in ``finish`` too.
        self._waiting = (step.end_s, now_s, step.new.enthalpy_j_per_m3)
        if now_s - self._reported_s >= PROGRESS_INTERVAL_S:
            self._report_waiting()
            self._reported_s = time.perf_counter()  # so that a slow report does not follow another

    def finish(self) -> ObserverReport:
        self._report_waiting()
        return ObserverReport()

    def _report_waiting(self) -> None:
        waiting, self._waiting = self._waiting, None
        if waiting is None:
            return
        time_s, now_s, enthalpy_j_per_m3 = waiting
        enthalpy = enthalpy_j_per_m3.reshape(-1)[self._metal_cells]
        per_step_s = (now_s - self._started_s) / self._step_count
        self._report(
            RunProgress(
                time_s=time_s,
                end_time_s=self._end_time_s,
                step_count=self._step_count,
                max_step_count=self._max_step_count,
                solid_share=int(np.count_nonzero(enthalpy <= self._solid_j_per_m3)) / enthalpy.size,
                max_remaining_s=per_step_s * (self._max_step_count - self._step_count),
            )
        )


def _checked_observers(observers: Sequence[EstimatedObserver]) -> tuple[EstimatedObserver, ...]:
    """The observers of the caller. Wrong ones are an error before the grid is made."""
    observers = tuple(observers)
    for observer in observers:
        if isinstance(observer, type):
            raise TypeError(
                f"observers takes objects, not classes: use {observer.__name__}(...) instead of "
                f"{observer.__name__}"
            )
        name: object = observer.name
        if not isinstance(name, str):
            raise TypeError(f"the name of an observer must be text, got {name!r}")
        try:
            name.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError(f"the name of an observer is not valid text: {name!r}") from error
        if not callable(getattr(observer, "memory_bytes", None)):
            raise TypeError(
                f"the observer {observer.name!r} needs a method memory_bytes(domain) that says how "
                "much memory it takes at most, for the estimate of the run"
            )
    names = [observer.name for observer in observers]
    if len(set(names)) != len(names):
        raise ValueError(f"every observer needs its own name, got {names}")
    if _Progress.name in names:
        raise ValueError(f"the observer name {_Progress.name!r} is taken by report_progress")
    return observers


def _observer_memory_bytes(observer: EstimatedObserver, domain: MaterialDomain) -> int:
    """The memory an observer says it needs, as an ``int`` that the results file can store."""
    try:
        given: object = observer.memory_bytes(domain)
    except Exception as error:
        _add_note(error, f"raised by memory_bytes of the observer {observer.name!r}")
        raise
    if not isinstance(given, Integral) or isinstance(given, bool) or given < 0:
        raise ValueError(
            f"memory_bytes of the observer {observer.name!r} must return a whole number of bytes, "
            f"at least 0, not {given!r}"
        )
    return int(given)


def _observer_step_s(observer: EstimatedObserver, domain: MaterialDomain) -> float:
    """The most time per step that an observer says it takes; 0 for one that does not say it."""
    measure = getattr(observer, "step_duration_s", None)
    if measure is None:
        return 0.0
    try:
        given: object = measure(domain)
    except Exception as error:
        _add_note(error, f"raised by step_duration_s of the observer {observer.name!r}")
        raise
    if isinstance(given, bool) or not isinstance(given, Real) or not 0.0 <= float(given) < math.inf:
        raise ValueError(
            f"step_duration_s of the observer {observer.name!r} must return a time in seconds, "
            f"got {given!r}"
        )
    return float(given)


def _check_callable(**functions: object) -> None:
    """A wrong callback is an error before the grid is made, not after it."""
    for name, function in functions.items():
        if function is not None and not callable(function):
            raise TypeError(f"{name} must be a function, not {function!r}")


class _CheckedStep:
    """A time step that can be cancelled before it starts."""

    def __init__(self, step: UpdateStep, check_cancelled: CancelCheck | None) -> None:
        self._step = step
        self._check = check_cancelled

    @property
    def name(self) -> str:
        return self._step.name

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        if self._check is not None:
            self._check()
        return self._step.advance(old, new, time_step_s)

    def split(self, box: CellBox) -> SplitStep | None:
        split = split_step(self._step, box)
        return None if split is None else _CheckedSplitStep(split, self._check)


class _CheckedSplitStep:
    """The step of a box and the cells around it, which can be cancelled before a short step."""

    def __init__(self, step: SplitStep, check_cancelled: CancelCheck | None) -> None:
        self._step = step
        self._check = check_cancelled

    def advance_box(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        if self._check is not None:
            self._check()
        return self._step.advance_box(old, new, time_step_s, heat)

    def advance_around(
        self, old: ThermalState, new: ThermalState, time_step_s: float, heat: BoxHeat
    ) -> float:
        return self._step.advance_around(old, new, time_step_s, heat)


class _TrialOver(Exception):
    """Ends the trial once enough steps are timed."""


class _Trial:
    """Times the first steps of a run, everything the solver does in a step included."""

    def __init__(
        self,
        update_step: UpdateStepFactory,
        check_cancelled: CancelCheck | None,
        metal_ids: Collection[int],
    ) -> None:
        self._factory = update_step
        self._check = check_cancelled
        self._metal_ids = metal_ids
        self.starts: list[float] = []
        self.time_step_s = 0.0
        self.problem: ConductionProblem | None = None
        self.limiting_id: int | None = None
        self.plan: LongStepPlan | None = None
        self.step: UpdateStep | None = None
        self.split: SplitStep | None = None
        self.states: tuple[ThermalState, ThermalState] | None = None
        self.input_warnings: tuple[RuleWarning, ...] = ()

    def __call__(self, problem: ConductionProblem) -> UpdateStep:
        self.problem = problem
        # Here and not after the trial, because the states of the trial are not there yet.
        self.limiting_id = step_limit(problem).material_id
        self.plan = plan_long_steps(problem, self._metal_ids)
        self.step = _CheckedStep(self._factory(problem), self._check)
        return _TimedStep(self.step, self)

    def seconds_per_step(self) -> float:
        return statistics.median(np.diff(self.starts).tolist())

    def seconds_of_steps(self, steps: int) -> float:
        """The time of ``steps`` steps, with the long ones that the run takes."""
        whole_s = self.seconds_per_step()
        plan, step, split = self.plan, self.step, self.split
        # Without a split, the settings or the step do without long steps.
        if plan is None or split is None or plan.count(steps).around == 0:
            return steps * whole_s
        assert self.problem is not None
        assert step is not None
        assert self.states is not None
        old, new = self.states
        heat = plan.box.no_heat(self.problem.shape)
        # What the solver does after a step is the same after a short one, so only the steps
        # themselves differ.
        apart_s = _seconds(lambda: step.advance(old, new, self.time_step_s))
        box_s = _seconds(lambda: split.advance_box(old, new, self.time_step_s, heat))
        no_heat = plan.box.no_heat(self.problem.shape)
        around_s = _seconds(lambda: split.advance_around(old, new, self.time_step_s, no_heat))
        count = plan.count(steps)
        return (
            count.whole * whole_s
            + count.box * max(whole_s - apart_s + box_s, box_s)
            + count.around * around_s
        )


def _seconds(function: Callable[[], object]) -> float:
    """The median time of a few calls."""
    times = []
    for _ in range(TRIAL_PART_CALLS):
        start = time.perf_counter()
        function()
        times.append(time.perf_counter() - start)
    return statistics.median(times)


class _InputWarnings:
    """Observer of the trial that keeps what the solver says about the inputs."""

    name: Final = "mrfoundry.workflow.input_warnings"

    def __init__(self, trial: _Trial) -> None:
        self._trial = trial

    def start(self, run: ObservedRun) -> None:
        self._trial.input_warnings = run.input_warnings

    def observe(self, step: ObservedStep) -> None:
        pass

    def finish(self) -> ObserverReport:
        return ObserverReport()


class _TimedStep:
    def __init__(self, step: UpdateStep, trial: _Trial) -> None:
        self._step = step
        self._trial = trial

    @property
    def name(self) -> str:
        return self._step.name

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        trial = self._trial
        trial.starts.append(time.perf_counter())
        if trial.split is not None:
            trial.states = (old, new)
        if len(trial.starts) > TRIAL_STEPS:
            raise _TrialOver
        if len(trial.starts) == 1:
            trial.time_step_s = time_step_s
        return self._step.advance(old, new, time_step_s)

    def split(self, box: CellBox) -> SplitStep | None:
        # The trial ends long before the first long step, so the solver never uses it.
        self._trial.split = split_step(self._step, box)
        return self._trial.split


def _estimate(
    domain: GeneratedMaterialDomain,
    inputs: SolidificationInputs,
    given: _Given,
    limits: RunLimits,
    update_step: UpdateStepFactory,
    observers: Sequence[EstimatedObserver],
    check_cancelled: CancelCheck | None,
    report_trial: TrialReporter | None,
) -> tuple[RunEstimate, tuple[RuleWarning, ...]]:
    """Estimate the run and refuse it above a limit; with the warnings of the solver about the
    inputs, which its trial finds."""
    cells = domain.domain.cell_count
    metal_cells = sum(domain.domain.cells_of(n) for n in domain.domain.table.metal_ids)
    memory = (
        cells * _run_bytes_per_cell(inputs, given, update_step)
        + metal_cells * METAL_BYTES_PER_CELL
        + (0 if domain.body_ids is None else domain.body_ids.nbytes)
        + _contents_bytes(domain.metal_contents)
        + sum(_observer_memory_bytes(observer, domain.domain) for observer in observers)
    )
    estimate = RunEstimate(cells=cells, metal_cells=metal_cells, memory_bytes=memory)
    # The trial takes the memory of the run, so this comes first.
    _refuse_above(estimate, limits, inputs.settings)
    if report_trial is not None:
        report_trial(estimate)

    trial = _Trial(update_step, check_cancelled, domain.domain.table.metal_ids)
    try:
        _simulate(
            domain,
            inputs,
            given.materials,
            given.pour,
            given.mold,
            trial,
            observers=[_InputWarnings(trial)],
        )
        trial.starts.append(time.perf_counter())  # a run of fewer steps than the trial
    except _TrialOver:
        pass
    limiting = trial.limiting_id
    steps = _step_count(inputs.settings.end_time_s, trial.time_step_s)
    curves = len(inputs.thermocouples) + 1
    estimate = RunEstimate(
        cells=cells,
        metal_cells=metal_cells,
        memory_bytes=memory + curves * (steps + 1) * _CURVE_BYTES_PER_STEP,
        time_step_s=trial.time_step_s,
        time_steps=steps,
        limiting_material=None if limiting is None else domain.domain.table[limiting].material,
        duration_s=trial.seconds_of_steps(steps)
        + steps * math.fsum(_observer_step_s(observer, domain.domain) for observer in observers),
    )
    _refuse_above(estimate, limits, inputs.settings)
    return estimate, trial.input_warnings


def _contents_bytes(contents: MetalContents | None) -> int:
    """Memory of the metal contents: those of the domain and those of the box in the metal."""
    return 0 if contents is None else 2 * (contents.cells.nbytes + contents.contents.nbytes)


def _refuse_large_fill(
    what: str, cells: int, limits: RunLimits, settings: RunSettings, remedy: str
) -> None:
    """Refuse the run if to fill the ``cells`` of ``what`` takes more than the memory limit."""
    memory = cells * FILL_BYTES_PER_CELL
    if limits.max_memory_bytes is not None and memory > limits.max_memory_bytes:
        exceeded = (
            f"{what} has {cells} cells, and to fill it takes at least {memory} bytes of memory, "
            f"above the limit of {limits.max_memory_bytes} bytes; the run itself can need more"
        )
        estimate = RunEstimate(cells, None, memory)
        raise RunRefusedError(estimate, [exceeded], settings, remedy=remedy)


def _refuse_large_grid(
    cells: int, limits: RunLimits, inputs: SolidificationInputs, *, searching: bool = False
) -> None:
    """Refuse the run if a pass of the grid of the casting takes more than the memory limit.

    ``searching``: the pass belongs to the search for the thinnest wall, whose grids can be much
    finer than that of the run.
    """
    what, remedy = "the voxel grid of the casting", "A coarser spacing_m takes less memory"
    if searching:
        what = "a voxel grid that the search for the thinnest wall needs"
        remedy = (
            "Give a spacing_m that is coarse enough, or thinnest_wall_m if you know the wall: "
            "then there is no search"
        )
    _refuse_large_fill(what, cells, limits, inputs.settings, remedy)


def _run_bytes_per_cell(
    inputs: SolidificationInputs, given: _Given, update_step: UpdateStepFactory
) -> int:
    """Memory of the run for every cell, metal or not: the time steps and the output times."""
    # The state at the end is stored after the last step, when the memory of the step is free.
    model = given.materials[given.alloy_id].material.thermal_model
    fields = len(inputs.settings.output_times_s) * (1 if model is ThermalModel.ENTHALPY else 2)
    return _bytes_per_cell(update_step) + OUTPUT_BYTES_PER_CELL * fields


def _bytes_per_cell(update_step: UpdateStepFactory) -> int:
    """Peak memory of a run per cell with this step; that of the NumPy step for an unknown one."""
    if isinstance(update_step, partial):  # one of a partial is a single one too
        update_step = update_step.func
    return NATIVE_RUN_BYTES_PER_CELL if update_step is NativeUpdateStep else RUN_BYTES_PER_CELL


def _step_count(end_time_s: float, time_step_s: float) -> int:
    """Steps of equal length up to the end time, the last one shorter, as the solver takes them."""
    quotient = end_time_s / time_step_s
    # From 2^53 on, a float does not hold every whole number: the count would not be exact, and with
    # far more steps the search below would not end.
    if not quotient < 2.0**53:
        raise ValueError(f"a time step of {time_step_s} s is too short to reach {end_time_s} s")
    steps = math.ceil(quotient)
    # The quotient is rounded; the solver compares the products.
    while steps * time_step_s < end_time_s:
        steps += 1
    while steps > 1 and (steps - 1) * time_step_s >= end_time_s:
        steps -= 1
    return steps


def _refuse_above(estimate: RunEstimate, limits: RunLimits, settings: RunSettings) -> None:
    exceeded: list[str] = []
    # The run may stop long before its end time; how long it takes until then is not known.
    about = "at most about" if settings.stop_when_solid else "about"
    if limits.max_memory_bytes is not None and estimate.memory_bytes > limits.max_memory_bytes:
        # Before the domain is filled, the memory for its metal and the observers is not known.
        needs = "needs about" if estimate.metal_cells is not None else "needs at least about"
        exceeded.append(
            f"it {needs} {estimate.memory_bytes} bytes of memory for {estimate.cells} cells, "
            f"above the limit of {limits.max_memory_bytes} bytes"
        )
    steps = estimate.time_steps
    if limits.max_time_steps is not None and steps is not None and steps > limits.max_time_steps:
        reason = f"the material {estimate.limiting_material} sets the step limit"
        if settings.time_step_s is not None:
            reason = "the inputs give the time step"
        elif settings.safety_factor is not None:
            reason += f", times the safety factor {settings.safety_factor:.6g} of the inputs"
        steps_text = f"at most {steps}" if settings.stop_when_solid else str(steps)
        exceeded.append(
            f"it needs {steps_text} time steps of {estimate.time_step_s:.6g} s ({reason}), "
            f"above the limit of {limits.max_time_steps} steps"
        )
    duration = estimate.duration_s
    longest = limits.max_duration_s
    if longest is not None and duration is not None and duration > longest:
        exceeded.append(
            f"it would take {about} {duration:.3g} s on this machine, above the limit of "
            f"{longest:.6g} s"
        )
    if exceeded:
        raise RunRefusedError(estimate, exceeded, settings)


# --- the result -----------------------------------------------------------------------------


def _region_times(
    result: SolidificationResult, contents: MetalContents | None
) -> tuple[RegionTimes, ...]:
    domain = result.domain
    regions = []
    for category in MaterialCategory:
        if not category.is_metal:
            continue
        mask = domain.mask_of(category)
        times = result.solidification_time_s[mask]
        if not times.size:
            continue
        still_open = np.isnan(times)
        unfinished = int(np.count_nonzero(still_open))
        volume_m3 = times.size * domain.cell_volume_m3
        unfinished_m3 = unfinished * domain.cell_volume_m3
        if contents is not None:
            own = mask.reshape(-1)[contents.cells]
            more = (contents.contents - 1.0)[own]
            left = np.isnan(result.solidification_time_s.reshape(-1)[contents.cells[own]])
            volume_m3 += float(np.sum(more)) * domain.cell_volume_m3
            unfinished_m3 += float(np.sum(more[left])) * domain.cell_volume_m3
        regions.append(
            RegionTimes(
                category=category,
                volume_m3=volume_m3,
                last_solidification_time_s=None if unfinished else float(np.max(times)),
                unfinished_volume_m3=unfinished_m3,
            )
        )
    return tuple(regions)


def _bodies_of_contents(
    generated: GeneratedMaterialDomain, contents: MetalContents
) -> NDArray[np.int64]:
    """The number of the metal body of each cell of ``contents``, counted from 1."""
    if generated.body_ids is None:  # one metal body
        return np.ones(len(contents.cells), dtype=np.int64)
    at = np.unravel_index(contents.cells, generated.domain.shape)
    x, y, z = generated.body_ids_low
    return generated.body_ids[at[0] - x, at[1] - y, at[2] - z].astype(np.int64)


def _body_times(
    result: SolidificationResult, generated: GeneratedMaterialDomain
) -> tuple[BodyTimes, ...]:
    domain, names = result.domain, generated.metal_bodies
    x, y, z = generated.body_ids_low
    body_ids: NDArray[Any]
    if generated.body_ids is None:  # one metal body
        body_ids = np.isin(domain.material_ids, domain.table.metal_ids)
    else:
        body_ids = generated.body_ids
    nx, ny, nz = body_ids.shape
    times_s = result.solidification_time_s[x : x + nx, y : y + ny, z : z + nz]
    cells = np.zeros(len(names) + 1, dtype=np.int64)
    unfinished = np.zeros_like(cells)
    last_s = np.full(cells.size, -np.inf)
    # One plane at a time, which takes hardly any memory.
    for plane_ids, plane_s in zip(body_ids, times_s, strict=True):
        metal = plane_ids > 0
        numbers, given_s = plane_ids[metal].astype(np.intp), plane_s[metal]
        still_open = np.isnan(given_s)
        cells += np.bincount(numbers, minlength=cells.size)
        unfinished += np.bincount(numbers[still_open], minlength=cells.size)
        np.maximum.at(last_s, numbers[~still_open], given_s[~still_open])
    volumes, open_volumes = cells.astype(np.float64), unfinished.astype(np.float64)
    contents = generated.metal_contents
    if contents is not None:
        numbers = _bodies_of_contents(generated, contents)
        volumes += contents.sums(numbers, cells.size)
        still_open = np.isnan(result.solidification_time_s.reshape(-1)[contents.cells])
        open_volumes += contents.sums(np.where(still_open, numbers, 0), cells.size)
    material_ids = {body.name: body.material_id for body in generated.bodies}
    return tuple(
        BodyTimes(
            name=name,
            category=domain.table[material_ids[name]].category,
            volume_m3=float(volumes[number]) * domain.cell_volume_m3,
            last_solidification_time_s=(
                float(last_s[number]) if cells[number] and not unfinished[number] else None
            ),
            unfinished_volume_m3=float(open_volumes[number]) * domain.cell_volume_m3,
        )
        for number, name in enumerate(names, start=1)
    )


def _cut_sides(
    sand_thickness_m: ArrayLike, outer: OuterConditions | None, *, has_open_top: bool
) -> frozenset[Side]:
    """The sides without sand, where the casting is cut; each must be a plane of symmetry."""
    thickness = np.asarray(sand_thickness_m, dtype=object)
    if thickness.shape != (len(_SIDES), 2):
        return frozenset()  # one value for all sides, or an error the domain reports
    conditions = {} if outer is None else outer.sides
    cut = {
        side
        for pair, values in zip(_SIDES, thickness, strict=True)
        for side, value in zip(pair, values, strict=True)
        if value == 0
    }
    for side in sorted(cut):
        if not isinstance(conditions.get(side), SymmetryPlane):
            raise ValueError(
                f"the sand thickness on {side.value} is 0, so the casting is cut there and the "
                "side must be a plane of symmetry: give outer.sides a SymmetryPlane for it, or "
                "give that side sand"
                + (
                    "; for a mold that ends level with an open top, give sand and set "
                    "mold_above_open_top_m to 0"
                    if has_open_top
                    else ""
                )
            )
    return frozenset(cut)


def _require_free_open_tops(domain: GeneratedMaterialDomain, outer: OuterConditions | None) -> None:
    """Where the mold ends at an open top, a symmetry plane would replace the open surface."""
    if domain.mold_above_open_top_m is None or outer is None:
        return
    top = domain.open_tops[0]
    side = _SIDES[top.axis][top.upwards]
    if isinstance(outer.sides.get(side), SymmetryPlane):
        raise ValueError(
            f"mold_above_open_top_m says that the mold ends on {side.value}, but outer.sides "
            "gives that side a SymmetryPlane, which would close the open top; give the side a "
            "condition of the upper surface of the mold"
        )


def _symmetry_warnings(
    outer: OuterConditions | None, cut: Collection[Side]
) -> tuple[RuleWarning, ...]:
    """A symmetry plane with mold between it and the metal does not cut the casting (#2482)."""
    conditions = {} if outer is None else outer.sides
    sides = [
        side.value
        for side, given in conditions.items()
        if isinstance(given, SymmetryPlane) and side not in cut
    ]
    if not sides:
        return ()
    return (
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=SYMMETRY_PLANE_QUANTITY,
            message=(
                f"the symmetry plane on {', '.join(sides)} lies in the mold, not in the metal: "
                "the sand thickness there is above 0. If the model is a casting cut in half "
                "there, the cut face gives off heat to that mold and the calculated times can be "
                "much too short; give the side a sand thickness of 0. The plane is right only "
                "where the mold holds the mirror image of the casting on the other side of it"
            ),
        ),
    )


_HEIGHT_DIGITS: Final = 4
"""Significant digits of the height of the mold in its warning, those the app shows of a length."""


def _shown_height_m(height_m: float) -> float:
    """The height rounded down to what the message and the app show, at least to 0.01 mm.

    A height given as input is rounded up to whole cells, so a copied number that is a little too
    large would add a layer of them.
    """
    decimals = min(5, _HEIGHT_DIGITS - 1 - math.floor(math.log10(height_m)))
    scale = 10.0**decimals
    return round(math.floor(round(height_m * scale, 6)) / scale, decimals)


def _mold_height_warnings(domain: GeneratedMaterialDomain) -> tuple[RuleWarning, ...]:
    """The height of the mold above an open top was not given (#2503)."""
    if not domain.open_tops or domain.mold_above_open_top_m is not None:
        return ()
    top = domain.open_tops[0]
    # The cells above an open top are not in the domain: the highest top has the fewest of them.
    above = np.count_nonzero(domain.domain.material_ids == OUTSIDE_DOMAIN_ID, axis=top.axis)
    layers = int(above[above > 0].min())
    height_m = _shown_height_m(layers * domain.domain.spacing_m[top.axis])
    return (
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=MOLD_HEIGHT_QUANTITY,
            value=height_m,
            message=(
                f"the mold ends {height_m:.6g} m above the highest open top, as the sand thickness "
                "says, because its height there was not given. If the open top is "
                "level with the mold, the mold above it takes up heat that it would not take up in "
                "reality, and the metal freezes too soon. Give mold_above_open_top_m, 0 for a "
                "level top"
            ),
        ),
    )


def _separate_bodies_warnings(
    bodies: Sequence[MoldAssemblyBody], check_cancelled: CancelCheck | None = None
) -> tuple[RuleWarning, ...]:
    """Castings and risers whose surface holds more than one separate body: they get one time.

    A gating system often has several bodies, so it gives no warning (#2699, #3007). Neither does a
    surface that is not consistently oriented, because its bodies cannot be told apart reliably, or
    a stray sheet without metal (:func:`~mrfoundry.geometry.separate_bodies.metal_bodies`). A gap
    that the tessellation of a STEP file can leave between bodies that touch does not separate them
    (:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`).
    """
    warnings = []
    for body in bodies:
        if body.role not in (BodyRole.CASTING, BodyRole.RISER):
            continue
        if check_cancelled is not None:
            check_cancelled()
        mesh = body.surface_mesh
        count = len(
            metal_bodies(mesh, contact_gap_m=contact_gap_m(mesh), check_cancelled=check_cancelled)
        )
        if count < 2:
            continue
        if body.role is BodyRole.CASTING:
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=SEPARATE_CASTINGS_QUANTITY,
                    value=float(count),
                    message=(
                        f"the model of the casting holds {count} separate bodies. They have one "
                        "common solidification time, that of the last one, so a body that is solid "
                        "earlier does not show. If they belong to one casting, join them in CAD, "
                        "and delete stray fragments. If they are separate castings, every riser is "
                        "compared with that one time: it can be reported as solid before the "
                        "casting although its own casting was solid first. A results file has the "
                        "time of every voxel"
                    ),
                )
            )
            continue
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=SEPARATE_RISERS_QUANTITY,
                value=float(count),
                message=(
                    f"the model of riser {body.name!r} holds {count} separate bodies. They have "
                    "one common solidification time, that of the last one, so a riser that is "
                    "solid earlier does not show. Give each riser a file of its own"
                ),
            )
        )
    return tuple(warnings)


def _uncut_casting_warnings(domain: GeneratedMaterialDomain) -> tuple[RuleWarning, ...]:
    """Another metal body reaches a side without sand, and the casting ends before it (#2482)."""
    cut = {(face.name, face.axis, face.at_maximum) for face in domain.cut_faces}
    sides = [
        (pair[at_maximum], [name for name, *where in sorted(cut) if where == [axis, at_maximum]])
        for axis, pair in enumerate(_SIDES)
        for at_maximum in (False, True)
        if domain.sand_thickness_m[axis][at_maximum] == 0
        and (CASTING_BODY_NAME, axis, at_maximum) not in cut
    ]
    if not sides:
        return ()
    found = "; ".join(f"{side.value}: {', '.join(names)}" for side, names in sides)
    return (
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=UNCUT_CASTING_QUANTITY,
            message=(
                "the casting does not reach a side with a sand thickness of 0, only other metal "
                f"does ({found}), so the casting is not cut at that plane of symmetry. "
                "If the casting is cut in half at that plane, cut these bodies there too: the cut "
                "face of the casting now gives off heat to the mold, and the calculated times can "
                "be much too short. The run is right only if the plane passes beside the casting "
                "and cuts these bodies alone"
            ),
        ),
    )


def _unique(warnings: Sequence[AnalysisWarning]) -> tuple[AnalysisWarning, ...]:
    unique: list[AnalysisWarning] = []
    for warning in warnings:
        if warning not in unique:
            unique.append(warning)
    return tuple(unique)


def _plain(value: Any) -> Any:
    """A NumPy scalar as the Python number, which JSON can hold."""
    return value.item() if isinstance(value, np.generic) else value


def _surface_sha256(mesh: SurfaceMesh) -> str:
    """Hash of the vertices (float64) and triangles (int64) of a surface, little-endian."""
    digest = hashlib.sha256(np.ascontiguousarray(mesh.vertices_m, dtype="<f8").tobytes())
    digest.update(np.ascontiguousarray(mesh.faces, dtype="<i8").tobytes())
    return digest.hexdigest()


def _provenance(
    created_at: datetime,
    project: LoadedProject | None,
    imported: ImportResult | None,
    bodies: Sequence[MoldAssemblyBody],
    open_tops: Sequence[str],
    up: Sequence[float] | None,
    inputs: SolidificationInputs,
    given: _Given,
    grid: GeneratedVoxelGrid,
    limits: RunLimits,
    estimate: RunEstimate,
    resolver: ProfileResolver | None,
    spacing_source: SpacingSource,
) -> dict[str, Any]:
    model: dict[str, Any] | None = None
    if project is not None and imported is not None:
        reference = project.project.casting_model
        assert reference is not None
        model = {
            "project": project.project.name,
            "path": reference.path,
            "sha256": imported.sha256,
            "source_unit": imported.source_unit,
            "scale_to_m": imported.scale_to_m,
            "reader": imported.reader,
            "import": imported.provenance.model_dump(mode="json"),
        }
    profile = None if resolver is None else resolver.profile
    return {
        "workflow": {"name": WORKFLOW_NAME, "version": WORKFLOW_VERSION},
        "created_at": created_at.isoformat(),
        "tool_versions": tool_versions(
            dict.fromkeys(
                (
                    *_TRACKED_DISTRIBUTIONS,
                    *(() if imported is None else _import_distributions(imported.reader)),
                )
            )
        ),
        "model": model,
        "profile": None
        if profile is None
        else {"id": profile.id, "revision": profile.revision, "draft": profile.is_draft},
        "inputs": {
            "alloy_id": given.alloy_id,
            "sand_material": given.sand_material,
            "pour_temperature": given.pour.to_provenance(),
            "mold_temperature": given.mold.to_provenance(),
            "sand_thickness_m": np.asarray(given.sand_thickness_m, dtype=np.float64).tolist(),
            "materials_from": given.materials_from,
            "mold_type": inputs.mold_type,
            "spacing_m": _plain(inputs.spacing_m),
            "thinnest_wall_m": _plain(inputs.thinnest_wall_m),
            "bodies": [
                {
                    "name": body.name,
                    "role": body.role.value,
                    "material": body.material or given.alloy_id,
                    "surface_sha256": _surface_sha256(body.surface_mesh),
                }
                for body in bodies
            ],
            "open_tops": list(open_tops),
            "up": None if up is None else list(up),
            "mold_above_open_top_m": _plain(inputs.mold_above_open_top_m),
            "metal_contents": inputs.metal_contents,
            "thermocouples": [
                {"name": point.name, "position_m": [float(x) for x in point.position_m]}
                for point in inputs.thermocouples
            ],
        },
        "spacing": {"source": spacing_source, "cell_budget": AUTO_SPACING_CELL_BUDGET},
        "grid": grid.to_provenance(),
        "limits": {name: _plain(value) for name, value in asdict(limits).items()},
        "estimate": asdict(estimate),
    }
