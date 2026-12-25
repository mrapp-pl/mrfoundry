"""Thermal gradient, cooling rate and the Niyama value of a run (ADR 0014).

For every metal cell, at the moment it cools through one state near the end of freezing, the
*evaluation point*::

    Ny = G / sqrt(R)

with the thermal gradient ``G`` in K/m and the cooling rate ``R`` in K/s, so ``Ny`` is in
K^0.5*s^0.5/m. :class:`Niyama` is an observer of the run (:mod:`mrfoundry.solid.observers`)::

    niyama = Niyama(EvaluationTemperature(..., source=...))
    simulate_solidification(..., observers=[niyama])
    niyama.result

``mrfoundry.workflow.run_solidification`` takes the same ``observers``.
``mrfoundry.core.units.niyama_per_m_to_per_mm`` converts to the unit used in the literature,
for reports.

This is a value and not a verdict. The module holds no threshold and does not say whether a
casting is sound.

The evaluation point
--------------------

It is a temperature or a solid fraction. Which one is right has no agreed source yet
(TODO(source)), so the caller must give it, with its source, and there is no default. ``Ny``
changes with the point: values from different points, and limits found with another point, must
not be compared.

How the numbers are taken
-------------------------

* **Moment.** The heat flows are constant during a step, so the enthalpy of every cell changes
  linearly in it (:mod:`mrfoundry.solid.solver`). That gives the time at which the enthalpy of
  a cell falls to that of the evaluation point, and the enthalpies of its neighbors then.
* **Gradient.** Along each axis the difference of the temperatures of the two neighbors at that
  moment, over two cell widths. Only metal counts: the temperature jumps at the mold, and a
  difference across it is no gradient in the metal. Casting, riser and gating are one alloy.
* **At the surface** of the metal one of the two neighbors is missing. The difference to the
  other one over one cell width is used, which is less accurate (first order in the cell width
  instead of second). :attr:`NiyamaResult.one_sided` marks these cells.
* **At an outer face that lets no heat pass**, for example a symmetry plane, the metal goes on as
  in a mirror: the missing neighbor has the temperature of the cell itself. This is no surface.
* **In metal one or two cells thick** between two surfaces, or one cell thick between a surface
  and a mirror, the gradient is not known. It is NaN, with a warning. Leaving that axis out would
  make it too small, and so does the difference between two cells that both lie at a surface: it
  is 0 in a wall that cools alike from both sides. The thickness is counted along each axis, so
  this also happens in single cells of the outermost layer of round and oblique parts: 17 % of
  the cells of a ball 8 cells across, 4 % at 16 and 0.3 % at 32.
* **Cooling rate.** The fall of the cell's temperature over the step, divided by its length. How
  fast a cell cools depends on dH/dT, the heat it gives off per kelvin, which can change in a
  corner of the curve: at the start and at the end of freezing, and inside the range, for example
  where a eutectic part ends. A step that contains such a corner mixes slow and fast cooling, and
  how much of each depends on where the step happens to begin. A cell also needs several steps
  to settle to its new speed. Where dH/dT falls in the corner, the usual case, the value is too
  **low**; where it rises, the value can be too **high**. It is off by up to the square root of
  the change of dH/dT and scatters from cell to cell, also on a fine grid. Shorter steps do not
  help. :attr:`NiyamaResult.mixed_rate` marks the cells for which dH/dT changes by more than
  :data:`MAX_SLOPE_CHANGE` between :data:`LOOK_BACK_CELL_STEPS` above the point, or the start of
  the step if that is higher, and the end of the step. The run warns about them. With a point at
  the very end of freezing that is all of them.

A cell that warms up through the evaluation point again loses its values, and gets new ones when
it cools through it again, so they describe the last passage.

How accurate they are
---------------------

Measured with fictitious materials (docs/measurements/niyama.md); the numbers are errors of the
method, not of the data.

* **The freezing zone must be wider than a cell.** The method spreads the latent heat over whole
  cells. Where the temperature differs too much between neighboring cells, a cell freezes as a
  block and holds back the cooling of the next one, and the value becomes too **high**. That is
  the unsafe direction: a high value looks sound, so the risk of porosity is understated.
  :attr:`NiyamaResult.cell_step_over_freezing_width` compares the difference with the *freezing
  width* of the alloy::

      width = (H_liquid - H_solid) / (largest dH/dT between solid and liquid)

  That is the freezing range where H(T) is a straight line, and less for an alloy that releases
  much of its heat in a small part of its range, such as a eutectic remainder. The measured
  errors were -24 to +19 % up to a ratio of 1, in cells without a mixed cooling rate and below
  the outermost layer; with much superheat and a straight line they were -7 to +14 %. For alloys
  that release much of their heat within a few kelvin a check in a sand mold found single cells
  without a warning up to about 60 % too low and 45 % too high. The errors reached +125 % up to a
  ratio of 4 and about +380 % beyond 10. Cells above
  :data:`MAX_CELL_STEP_OVER_FREEZING_WIDTH` are marked in :attr:`NiyamaResult.unusable`, and the
  run warns. They keep their value, because the error grows evenly with the ratio and has no
  second limit from which on it would be of another kind.
* **Cells near the surface.** Next to a face held at a temperature, where the profile is steepest,
  the outermost cell was often 20 to 70 % too low, with little superheat up to 90 %, on any grid,
  and too high where the freezing zone is not resolved. A curved or oblique wall is a staircase of
  cell faces in this model, and cells that should have one value scatter: from 19 % below to 24 %
  above the mean of their ring in the outermost layer of a cylinder in sand, and up to 10 % to
  either side in the third and fourth. A finer grid makes the layer thinner, not better.
  :attr:`NiyamaResult.surface_layer` marks these cells, so that a display can leave them out, and
  the run warns about them (:data:`SURFACE_LAYER_COUNT`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import AlloyFamily
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid._arrays import checked_positive
from mrfoundry.solid.conduction import AXES, lower_cells, upper_cells
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.observers import ObservedRun, ObservedStep, ObserverReport

__all__ = [
    "LOOK_BACK_CELL_STEPS",
    "MAX_CELL_STEP_OVER_FREEZING_WIDTH",
    "MAX_SLOPE_CHANGE",
    "NIYAMA_ALLOY_FAMILY_QUANTITY",
    "NIYAMA_COARSE_GRID_QUANTITY",
    "NIYAMA_MIXED_RATE_QUANTITY",
    "NIYAMA_NOT_REACHED_QUANTITY",
    "NIYAMA_POINT_QUANTITY",
    "NIYAMA_SURFACE_QUANTITY",
    "NIYAMA_TEMPERATURE_QUANTITY",
    "NIYAMA_UNRESOLVED_QUANTITY",
    "NIYAMA_VERSION",
    "SURFACE_LAYER_COUNT",
    "EvaluationSolidFraction",
    "EvaluationTemperature",
    "Niyama",
    "NiyamaResult",
]

NIYAMA_VERSION: Final = "2"
"""Version of the method. Bump it whenever the same run would give other values."""

MAX_CELL_STEP_OVER_FREEZING_WIDTH: Final = 1.0
"""Largest :attr:`NiyamaResult.cell_step_over_freezing_width` without a warning.

A numerical parameter of the method, not a physical constant. At 1 the freezing zone is as wide
as a cell. The error of the cells up to this limit, without those at the surface and those of
:attr:`NiyamaResult.mixed_rate`, was -24 to +19 % in docs/measurements/niyama.md."""

SURFACE_LAYER_COUNT: Final = 4
"""Number of cell layers at the surface of the metal whose values are marked as uncertain.

A numerical parameter of the method. In docs/measurements/niyama.md the scatter along a staircase
wall falls over the first layers and no further after the third or fourth."""

MAX_SLOPE_CHANGE: Final = 1.5
"""Largest change of dH/dT around the evaluation point, as a factor, without a warning.

A numerical parameter of the method. ``Ny`` goes with the square root of dH/dT, so that a factor
of 1.5 is an error of up to about 20 %; see docs/measurements/niyama.md."""

LOOK_BACK_CELL_STEPS: Final = 0.5
"""How far above the evaluation point a change of dH/dT counts for :data:`MAX_SLOPE_CHANGE`.

In temperature differences from cell to cell. A numerical parameter of the method, from
docs/measurements/niyama.md."""

_BYTES_PER_CELL: Final = 37
_BYTES_PER_METAL_CELL: Final = 56
"""Most memory held at one time, per cell of the domain and on top of it per metal cell. Numerical
parameters.

37 bytes are the arrays over the grid when the result is made: four of float64, four of one byte,
and the mask of the metal. The other number is measured with ``tracemalloc`` in ``finish``, where
the most is held: 53 to 55 bytes in runs of 73 000 to 605 000 cells, 4 to 86 % of them metal, until
all metal was solid (fictitious materials)."""

NIYAMA_COARSE_GRID_QUANTITY: Final = "niyama_coarse_grid_volume_m3"
"""Quantity of the warning that the freezing zone is thinner than a cell."""

NIYAMA_MIXED_RATE_QUANTITY: Final = "niyama_mixed_rate_volume_m3"
"""Quantity of the warning that the cooling rate mixes parts of the freezing."""

NIYAMA_SURFACE_QUANTITY: Final = "niyama_surface_volume_m3"
"""Quantity of the warning about the values in the layers at the surface."""

NIYAMA_ALLOY_FAMILY_QUANTITY: Final = "niyama_alloy_family"
"""Quantity of the warning about what the value does not cover for the alloy family."""

NIYAMA_POINT_QUANTITY: Final = "niyama_evaluation_point"
"""Quantity of the warning that the evaluation point has no source."""

NIYAMA_TEMPERATURE_QUANTITY: Final = "niyama_evaluation_temperature_k"
"""Quantity of the warning that the evaluation point is not in the freezing range."""

NIYAMA_NOT_REACHED_QUANTITY: Final = "niyama_not_reached_volume_m3"
"""Quantity of the warning that metal was still above the evaluation point at the end."""

NIYAMA_UNRESOLVED_QUANTITY: Final = "niyama_unresolved_volume_m3"
"""Quantity of the warning that metal passed the evaluation point without a value."""

type FloatArray = NDArray[np.float64]
type IndexArray = NDArray[np.intp]


@dataclass(frozen=True)
class EvaluationTemperature:
    """Evaluate when the cell cools through a temperature.

    Attributes:
        temperature_k: the temperature.
        source: where this choice comes from. ``"TODO(source)"`` is accepted and gives the
            result a ``missing_source`` warning.
    """

    temperature_k: float
    source: str

    def __post_init__(self) -> None:
        value = checked_positive(self.temperature_k, "temperature_k")
        object.__setattr__(self, "temperature_k", value)
        _require_source(self.source)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "kind": "temperature",
            "temperature_k": self.temperature_k,
            "source": self.source,
        }


@dataclass(frozen=True)
class EvaluationSolidFraction:
    """Evaluate when the solid fraction of the cell rises to a value.

    Attributes:
        solid_fraction: the solid fraction by mass, above 0 and at most 1.
        source: as in :class:`EvaluationTemperature`.
    """

    solid_fraction: float
    source: str

    def __post_init__(self) -> None:
        value = checked_positive(self.solid_fraction, "solid_fraction")
        if value > 1.0:
            raise ValueError(f"solid_fraction must be at most 1, not {value}")
        object.__setattr__(self, "solid_fraction", value)
        _require_source(self.source)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "kind": "solid_fraction",
            "solid_fraction": self.solid_fraction,
            "basis": "mass",
            "source": self.source,
        }


@dataclass(frozen=True, eq=False)
class NiyamaResult:
    """Gradient, cooling rate and Niyama value of every metal cell (module docstring).

    The fields have the shape of the grid, are read-only, and are NaN outside the metal and
    where the value is not known.

    Attributes:
        point: the evaluation point.
        evaluation_temperature_k: its temperature.
        gradient_k_per_m: magnitude of the thermal gradient when the cell passed the point.
        cooling_rate_k_per_s: cooling rate then; zero where the cell crept through the point so
            slowly that its temperature did not change in float64, which leaves no Niyama value.
        niyama_sqrt_k_sqrt_s_per_m: the gradient over the square root of the cooling rate.
        freezing_width_k: how many kelvin the alloy would need to freeze if it released all its
            heat as fast as in the steepest part of its enthalpy curve. It is the freezing range
            where the curve is a straight line, less for any other, and 0 for an alloy that
            freezes at one temperature.
        cell_step_over_freezing_width: the gradient times the largest cell width, over
            ``freezing_width_k``; infinite where that is 0. The value of a cell above
            :data:`MAX_CELL_STEP_OVER_FREEZING_WIDTH` is unusable.
        unusable: the cells above that limit. Their value is as a rule too high, which
            understates the risk of porosity; it must not be shown as a good one.
        mixed_rate: cells whose cooling rate mixes parts of the freezing with different speeds (see
            the module text). Their value can be far off, as a rule too low.
        one_sided: cells whose gradient uses a one-sided difference along at least one axis.
        surface_layer: 1 in the metal cells at the surface of the metal, 2 in the next ones and
            so on to :data:`SURFACE_LAYER_COUNT`; 0 in deeper metal and outside the metal. Cells
            that share only an edge or a corner count as next to each other.
        warnings: warnings about these values. The run carries them as well.
    """

    point: EvaluationTemperature | EvaluationSolidFraction
    evaluation_temperature_k: float
    gradient_k_per_m: FloatArray
    cooling_rate_k_per_s: FloatArray
    niyama_sqrt_k_sqrt_s_per_m: FloatArray
    freezing_width_k: float
    cell_step_over_freezing_width: FloatArray
    unusable: NDArray[np.bool_]
    mixed_rate: NDArray[np.bool_]
    one_sided: NDArray[np.bool_]
    surface_layer: NDArray[np.uint8]
    warnings: tuple[RuleWarning, ...]


class Niyama:
    """Observer that takes the gradient and the cooling rate at the evaluation point."""

    name = "niyama"

    def __init__(self, point: EvaluationTemperature | EvaluationSolidFraction) -> None:
        if not isinstance(point, EvaluationTemperature | EvaluationSolidFraction):
            raise TypeError(f"{point!r} is not an evaluation point")
        self._point = point
        self._result: NiyamaResult | None = None

    @property
    def result(self) -> NiyamaResult:
        """The values of the last run that called ``finish``; use them only if it returned.

        A run that is refused before ``start`` leaves the values of the one before.

        Raises:
            RuntimeError: before a run has finished, or when a started one ended with an error.
        """
        if self._result is None:
            raise RuntimeError("there is no complete run to report on")
        return self._result

    def memory_bytes(self, domain: MaterialDomain) -> int:
        """Most memory held at one time during a run on ``domain``."""
        metal_cells = sum(domain.cells_of(number) for number in domain.table.metal_ids)
        return _BYTES_PER_CELL * domain.cell_count + _BYTES_PER_METAL_CELL * metal_cells

    def start(self, run: ObservedRun) -> None:
        """See :meth:`StepObserver.start`."""
        self._result = None
        self._run = run
        self._temperature_k = _point_temperature_k(self._point, run)
        self._enthalpy = float(run.metal_table.enthalpy_j_per_m3(self._temperature_k))
        self._is_metal = np.zeros(run.problem.material_ids.size, dtype=np.bool_)
        self._is_metal[run.metal_cells] = True
        self._open_faces = _open_faces(run)
        count = run.metal_cells.size
        self._gradient = np.full(count, np.nan)
        self._rate = np.full(count, np.nan)
        self._one_sided = np.zeros(count, dtype=np.bool_)
        self._slope_change = np.ones(count, dtype=np.float64)

    def observe(self, step: ObservedStep) -> None:
        """See :meth:`StepObserver.observe`."""
        cells = self._run.metal_cells
        below_before = step.old.enthalpy_j_per_m3.reshape(-1)[cells] <= self._enthalpy
        below_after = step.new.enthalpy_j_per_m3.reshape(-1)[cells] <= self._enthalpy
        warmed = np.flatnonzero(below_before & ~below_after)
        self._gradient[warmed] = self._rate[warmed] = np.nan
        self._one_sided[warmed] = False
        passed = np.flatnonzero(below_after & ~below_before)
        if passed.size:
            at = cells[passed]
            self._gradient[passed], self._one_sided[passed] = self._gradient_at(step, at)
            old_k = step.old.temperature_k.reshape(-1)[at]
            new_k = step.new.temperature_k.reshape(-1)[at]
            self._rate[passed] = (old_k - new_k) / step.length_s
            self._slope_change[passed] = _slope_change(
                self._run.metal_table,
                step.new.enthalpy_j_per_m3.reshape(-1)[at],
                np.maximum(
                    step.old.enthalpy_j_per_m3.reshape(-1)[at],
                    self._enthalpy_above(self._look_back_k(passed)),
                ),
            )

    def _look_back_k(self, passed: IndexArray) -> FloatArray:
        """How far above the point a corner of H(T) still acts on the cooling rate."""
        step_k = np.nan_to_num(self._gradient[passed]) * max(self._run.problem.spacing_m)
        return np.asarray(LOOK_BACK_CELL_STEPS * step_k, dtype=np.float64)

    def _enthalpy_above(self, by_k: FloatArray) -> FloatArray:
        """H ``by_k`` above the point; that of the liquid at a melting temperature."""
        table = self._run.metal_table
        above_k = self._temperature_k + by_k
        at_plateau = above_k == table.plateau_temperature_k
        # H is not unique there, and the table refuses it: take the next number above.
        above_k = np.where(at_plateau, np.nextafter(above_k, np.inf), above_k)
        return table.enthalpy_j_per_m3(np.minimum(above_k, table.temperature_range_k[1]))

    def _gradient_at(
        self, step: ObservedStep, cells: IndexArray
    ) -> tuple[FloatArray, NDArray[np.bool_]]:
        """The gradient in ``cells`` when each passes the point, and where it is one-sided."""
        problem = self._run.problem
        old = step.old.enthalpy_j_per_m3.reshape(-1)
        new = step.new.enthalpy_j_per_m3.reshape(-1)
        share = (old[cells] - self._enthalpy) / (old[cells] - new[cells])

        def temperature_k(at: IndexArray) -> FloatArray:
            enthalpy = old[at] + share * (new[at] - old[at])
            return self._run.metal_table.temperature_k(enthalpy)

        squares = np.zeros(cells.size, dtype=np.float64)
        one_sided = np.zeros(cells.size, dtype=np.bool_)
        for axis in AXES:
            stride = _stride(problem.shape, axis)
            low, high = self._sides(cells, axis)
            # Where there is no neighbor, the cell itself takes its place. In a mirror that is
            # the temperature one cell width away; at a surface it is no other point at all.
            low_k = temperature_k(cells - stride * low.metal)
            high_k = temperature_k(cells + stride * high.metal)
            distance_m = problem.spacing_m[axis] * (
                (low.metal | low.mirror).astype(np.float64) + (high.metal | high.mirror)
            )
            known = (low.metal | high.metal) | (low.mirror & high.mirror)
            known &= ~self._in_pair(cells, axis, low, high)
            slope = np.full(cells.size, np.nan)
            np.divide(high_k - low_k, distance_m, out=slope, where=known)
            squares += slope**2
            one_sided |= low.surface | high.surface
        gradient = np.sqrt(squares)
        return gradient, one_sided & np.isfinite(gradient)

    def _in_pair(self, cells: IndexArray, axis: int, low: _Side, high: _Side) -> NDArray[np.bool_]:
        """Whether the metal is two cells thick along ``axis``, with a surface on both sides."""
        stride = _stride(self._run.problem.shape, axis)
        pair = np.zeros(cells.size, dtype=np.bool_)
        above = np.flatnonzero(low.surface & high.metal)
        pair[above] = self._sides(cells[above] + stride, axis)[1].surface
        below = np.flatnonzero(high.surface & low.metal)
        pair[below] = self._sides(cells[below] - stride, axis)[0].surface
        return pair

    def _sides(self, cells: IndexArray, axis: int) -> tuple[_Side, _Side]:
        """What lies next to ``cells`` along ``axis``, on the low and on the high side."""
        problem = self._run.problem
        ids = problem.material_ids.reshape(-1)
        stride = _stride(problem.shape, axis)
        place = cells // stride % problem.shape[axis]
        open_cells = self._open_faces.get(axis)
        sides = []
        for step, inside in ((-stride, place > 0), (stride, place < problem.shape[axis] - 1)):
            metal, outer = np.zeros_like(inside), ~inside
            metal[inside] = self._is_metal[cells[inside] + step]
            outer[inside] = ids[cells[inside] + step] == 0
            # A cell with outer faces on both sides, one of them open, counts as open on both.
            mirror = outer if open_cells is None else outer & ~open_cells[cells]
            sides.append(_Side(metal, mirror))
        return sides[0], sides[1]

    def _surface_layers(self) -> NDArray[np.uint8]:
        """See :attr:`NiyamaResult.surface_layer`."""
        cells, shape = self._run.metal_cells, self._run.problem.shape
        near = np.zeros(shape, dtype=np.bool_)
        for axis in AXES:
            low, high = self._sides(cells, axis)
            near.reshape(-1)[cells] |= low.surface | high.surface
        metal = self._is_metal.reshape(shape)
        layers = np.zeros(shape, dtype=np.uint8)
        for layer in range(1, SURFACE_LAYER_COUNT + 1):
            layers[near & metal & (layers == 0)] = layer
            for axis in AXES:  # one cell further in every direction, corners included
                grown = near.copy()
                grown[upper_cells(axis)] |= near[lower_cells(axis)]
                grown[lower_cells(axis)] |= near[upper_cells(axis)]
                near = grown
        layers.setflags(write=False)
        return layers

    def finish(self) -> ObserverReport:
        """See :meth:`StepObserver.finish`."""
        value = np.full(self._rate.size, np.nan)
        # Two temperatures can round to the same number when a cell creeps through the point.
        # Its rate is then not known, and neither is the value.
        np.divide(self._gradient, np.sqrt(self._rate), out=value, where=self._rate > 0.0)
        width_k = _freezing_width_k(self._run.metal_table)
        cell_step_k = self._gradient * max(self._run.problem.spacing_m)  # the widest direction
        ratio = np.where(np.isnan(cell_step_k), np.nan, np.inf)
        np.divide(cell_step_k, width_k, out=ratio, where=width_k > 0.0)
        unusable = np.isfinite(value) & (ratio > MAX_CELL_STEP_OVER_FREEZING_WIDTH)
        mixed = np.isfinite(value) & (self._slope_change > MAX_SLOPE_CHANGE)
        layers = self._surface_layers()
        at_surface = layers.reshape(-1)[self._run.metal_cells] > 0
        warnings = tuple(self._warnings(value, ratio, unusable, mixed, at_surface, width_k))
        self._result = NiyamaResult(
            point=self._point,
            evaluation_temperature_k=self._temperature_k,
            gradient_k_per_m=self._on_grid(self._gradient),
            cooling_rate_k_per_s=self._on_grid(self._rate),
            niyama_sqrt_k_sqrt_s_per_m=self._on_grid(value),
            freezing_width_k=width_k,
            cell_step_over_freezing_width=self._on_grid(ratio),
            unusable=self._mask_on_grid(unusable),
            mixed_rate=self._mask_on_grid(mixed),
            one_sided=self._mask_on_grid(self._one_sided),
            surface_layer=layers,
            warnings=warnings,
        )
        return ObserverReport(
            warnings=warnings,
            provenance={
                "version": NIYAMA_VERSION,
                "evaluation_point": self._point.to_provenance(),
                "evaluation_temperature_k": self._temperature_k,
                "max_cell_step_over_freezing_width": MAX_CELL_STEP_OVER_FREEZING_WIDTH,
                "freezing_width_k": width_k,
                "max_slope_change": MAX_SLOPE_CHANGE,
                "look_back_cell_steps": LOOK_BACK_CELL_STEPS,
                "surface_layer_count": SURFACE_LAYER_COUNT,
            },
        )

    def _on_grid(self, values: FloatArray) -> FloatArray:
        field = np.full(self._run.problem.shape, np.nan)
        field.reshape(-1)[self._run.metal_cells] = values
        field.setflags(write=False)
        return field

    def _mask_on_grid(self, values: NDArray[np.bool_]) -> NDArray[np.bool_]:
        field = np.zeros(self._run.problem.shape, dtype=np.bool_)
        field.reshape(-1)[self._run.metal_cells] = values
        field.setflags(write=False)
        return field

    def _warnings(
        self,
        value: FloatArray,
        ratio: FloatArray,
        unusable: NDArray[np.bool_],
        mixed: NDArray[np.bool_],
        at_surface: NDArray[np.bool_],
        width_k: float,
    ) -> list[RuleWarning]:
        alloy = self._run.alloy
        warnings = []
        family = alloy.material.family
        if family is None or family is AlloyFamily.OTHER:
            text = (
                f"{alloy.id} has no known alloy family, so it could not be checked whether it is "
            )
            text += f"cast iron; {_CAST_IRON}"
        elif family in _FAMILY_WARNINGS:
            text = f"{alloy.id} belongs to the family {family}: {_FAMILY_WARNINGS[family]}"
        else:
            text = ""
        if text:
            warnings.append(
                RuleWarning(
                    code=WarningCode.LOW_CONFIDENCE,
                    quantity=NIYAMA_ALLOY_FAMILY_QUANTITY,
                    message=text,
                )
            )
        if "TODO(source)" in self._point.source:
            warnings.append(
                RuleWarning(
                    code=WarningCode.MISSING_SOURCE,
                    quantity=NIYAMA_POINT_QUANTITY,
                    message=(
                        "the point at which the Niyama value is evaluated has no source yet "
                        "(TODO(source)); the value changes with it"
                    ),
                )
            )
        freezing = _freezing_range(self._run.metal_table)
        if not freezing.contains(self._temperature_k):
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=NIYAMA_TEMPERATURE_QUANTITY,
                    value=self._temperature_k,
                    valid_range=freezing,
                    message=(
                        f"the Niyama value is evaluated at {self._temperature_k:.6g} K, but "
                        f"{alloy.id} freezes from {freezing.max:.6g} to {freezing.min:.6g} K; the "
                        "value is meant for the end of freezing"
                    ),
                )
            )
        passed = np.isfinite(self._rate)
        warnings += self._volume_warning(
            NIYAMA_NOT_REACHED_QUANTITY,
            ~passed,
            f"of the metal was above {self._temperature_k:.6g} K when the run ended, so it has no "
            "Niyama value",
        )
        known = np.isfinite(value)
        if np.any(unusable):
            count, total = int(np.count_nonzero(unusable)), int(np.count_nonzero(known))
            text = (
                f"of the metal ({count} of {total} cells with a Niyama value, "
                f"{count / total:.1%}) has an unusable Niyama value, as a rule too high, which "
                "understates the risk of porosity: "
            )
            if width_k > 0.0:
                text += (
                    "the temperature differs from cell to cell by up to "
                    f"{float(np.max(ratio[unusable])):.3g} times the freezing width of {alloy.id} "
                    f"({width_k:.4g} K), and the grid resolves the freezing zone only up to "
                    f"{MAX_CELL_STEP_OVER_FREEZING_WIDTH:g} times. Measured errors: about 25 % at "
                    "1 times for smooth curves, 125 % at 4, 200 % at 10 and 380 % at 40. Use "
                    "smaller cells"
                )
            else:
                text += (
                    f"{alloy.id} freezes at one temperature, so its freezing zone has no width and "
                    "no grid resolves it"
                )
            warnings += self._volume_warning(NIYAMA_COARSE_GRID_QUANTITY, unusable, text)
        if np.any(mixed):
            counted = mixed & ~unusable if np.any(mixed & ~unusable) else mixed
            change = math.sqrt(float(np.max(self._slope_change[counted])))
            if math.isfinite(change):
                size = (
                    f"up to about {1.0 - 1.0 / change:.0%} too low where less heat is released "
                    f"below that place, up to about {change - 1.0:.0%} too high where more is"
                )
            else:
                size = f"by any amount, as {alloy.id} freezes at one temperature"
            warnings += self._volume_warning(
                NIYAMA_MIXED_RATE_QUANTITY,
                mixed,
                "of the metal passed the evaluation point where the heat released per kelvin "
                "changes, for example at the end of freezing or at a corner of the solid fraction "
                "curve, so its cooling rate mixes slow and fast cooling and its Niyama value "
                f"scatters from cell to cell, {size}. Shorter time steps do not help; an "
                "evaluation point further away from such a place does",
            )
        warnings += self._volume_warning(
            NIYAMA_SURFACE_QUANTITY,
            known & at_surface,
            f"of the metal lies in the {SURFACE_LAYER_COUNT} cell layers at the surface, where "
            "the Niyama value is uncertain: the outermost cell at a flat face was often 20 to 70 % "
            "too low, or too high where the grid does not resolve the freezing zone, and along a "
            "curved wall cells of one ring lay from 19 % below to 24 % above "
            "their mean. Smaller cells make this layer thinner, not better",
        )
        warnings += self._volume_warning(
            NIYAMA_UNRESOLVED_QUANTITY,
            passed & ~known,
            "of the metal has no Niyama value although it passed the evaluation point: along "
            "an axis it is one or two cells thick, so its gradient is not known, or it cooled too "
            "slowly to give a cooling rate",
        )
        return warnings

    def _volume_warning(
        self, quantity: str, cells: NDArray[np.bool_], text: str
    ) -> list[RuleWarning]:
        count = int(np.count_nonzero(cells))
        if not count:
            return []
        volume_m3 = count * self._run.problem.cell_volume_m3
        return [
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=quantity,
                value=volume_m3,
                message=f"{volume_m3:.6g} m3 {text}",
            )
        ]


# Cast iron: Ignaszak 2017, doi:10.1515/afe-2017-0115, page TODO(source). Aluminum:
# TODO(source). Both warnings are decided in ADR 0014.
_CAST_IRON: Final = (
    "the Niyama value alone is not a porosity verdict for cast iron, whatever its size"
)
_FAMILY_WARNINGS: Final = {
    AlloyFamily.GRAY_IRON: _CAST_IRON,
    AlloyFamily.DUCTILE_IRON: _CAST_IRON,
    AlloyFamily.ALUMINUM: (
        "gas porosity may dominate, and a thermal simulation does not cover it, so the Niyama "
        "value says nothing about it"
    ),
}


@dataclass(frozen=True, eq=False)
class _Side:
    """What some cells have next to them on one side."""

    metal: NDArray[np.bool_]
    mirror: NDArray[np.bool_]
    """An outer face that lets no heat pass."""

    @property
    def surface(self) -> NDArray[np.bool_]:
        """The mold, or an outer face that lets heat pass."""
        return ~(self.metal | self.mirror)


def _stride(shape: tuple[int, int, int], axis: int) -> int:
    """Distance between the flat indices of two neighbors along ``axis``."""
    return int(np.prod(shape[axis + 1 :], dtype=np.intp))


def _open_faces(run: ObservedRun) -> dict[int, NDArray[np.bool_]]:
    """For each axis with outer faces that let heat pass, a mask of the cells that have one."""
    masks: dict[int, NDArray[np.bool_]] = {}
    for faces in run.problem.outer_faces:
        if faces.axis not in masks:
            masks[faces.axis] = np.zeros(run.problem.material_ids.size, dtype=np.bool_)
        masks[faces.axis][faces.cells] = True
    return masks


def _require_source(source: object) -> None:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("the evaluation point needs a source")


def _freezing_ends_j_per_m3(table: EnthalpyTable) -> tuple[float, float]:
    """The enthalpies at which the alloy is fully solid and fully liquid."""
    solid, liquid = table.fully_solid_enthalpy_j_per_m3, table.fully_liquid_enthalpy_j_per_m3
    assert solid is not None  # an ObservedRun has both
    assert liquid is not None
    return solid, liquid


def _freezing_range(table: EnthalpyTable) -> ValidityRange:
    """From fully solid to fully liquid."""
    solid, liquid = _freezing_ends_j_per_m3(table)
    solid_k, liquid_k = float(table.temperature_k(solid)), float(table.temperature_k(liquid))
    return ValidityRange(min=solid_k, max=liquid_k, unit="K")


def _slope_change(table: EnthalpyTable, low: FloatArray, high: FloatArray) -> FloatArray:
    """Largest slope of H(T) over the smallest one from ``low`` to ``high`` (in J/m3), per cell."""
    nodes = table.node_enthalpy_j_per_m3
    rising = np.diff(nodes) > 0.0
    start, end = nodes[:-1][rising], nodes[1:][rising]
    kelvin = np.diff(table.node_temperature_k)[rising] / (end - start)  # dT/dH
    largest, smallest = np.zeros(low.size), np.full(low.size, np.inf)
    # One part of the curve at a time, so that memory does not grow with cells times parts.
    near = (start < np.max(high, initial=-np.inf)) & (end > np.min(low, initial=np.inf))
    for part in np.flatnonzero(near):
        met = (start[part] < high) & (end[part] > low)
        largest[met] = np.maximum(largest[met], kelvin[part])
        smallest[met] = np.minimum(smallest[met], kelvin[part])
    change = np.full(low.size, np.inf)  # a part that freezes at one temperature
    np.divide(largest, smallest, out=change, where=smallest > 0.0)
    return change


def _freezing_width_k(table: EnthalpyTable) -> float:
    """The heat released from liquid to solid over the largest slope of H(T) on the way."""
    solid, liquid = _freezing_ends_j_per_m3(table)
    nodes = table.node_enthalpy_j_per_m3
    enthalpy = np.concatenate([[solid], nodes[(nodes > solid) & (nodes < liquid)], [liquid]])
    # The width each part of the curve would have if all the heat were released at its slope.
    widths_k = np.diff(table.temperature_k(enthalpy)) / np.diff(enthalpy) * (liquid - solid)
    return float(np.min(widths_k))


def _point_temperature_k(
    point: EvaluationTemperature | EvaluationSolidFraction, run: ObservedRun
) -> float:
    """The temperature of the evaluation point; an error if a run cannot be evaluated there."""
    table = run.metal_table
    plateau_k = table.plateau_temperature_k
    if plateau_k is not None and (
        isinstance(point, EvaluationSolidFraction) or point.temperature_k == plateau_k
    ):
        raise ValueError(
            f"{run.alloy.id} freezes at {plateau_k} K and does not cool while it freezes, so it "
            "has no cooling rate there; evaluate it at a temperature below that"
        )
    if isinstance(point, EvaluationTemperature):
        temperature_k = point.temperature_k
    else:
        temperature_k = _temperature_at_solid_fraction_k(table, point.solid_fraction)
    low_k, high_k = run.problem.temperature_range_k
    if not low_k < temperature_k < high_k:
        raise ValueError(
            f"the temperatures of the run lie from {low_k} to {high_k} K, so no metal cell can "
            f"cool through the evaluation temperature {temperature_k} K"
        )
    return temperature_k


def _temperature_at_solid_fraction_k(table: EnthalpyTable, solid_fraction: float) -> float:
    """The highest temperature with at least ``solid_fraction``: the first one met in cooling."""
    fractions = table.node_solid_fraction
    if fractions is None:
        raise ValueError(
            f"{table.material_id} has no solid fraction, because it is described by an enthalpy "
            "table; give the evaluation point as a temperature"
        )
    # The solid fraction does not rise with temperature, and it reaches 0 within the table.
    last = int(np.flatnonzero(fractions >= solid_fraction)[-1])
    s = (fractions[last] - solid_fraction) / (fractions[last] - fractions[last + 1])
    low_k, high_k = table.node_temperature_k[last : last + 2]
    return float(low_k + s * (high_k - low_k))
