"""Thermal gradient, cooling rate and the Niyama value of a run (ADR 0014).

For every metal cell, at the moment it cools through one state near the end of freezing, the
*evaluation point*::

    Ny = G / sqrt(R)

with the thermal gradient ``G`` in K/m and the cooling rate ``R`` in K/s, so ``Ny`` is in
K^0.5*s^0.5/m. :class:`Niyama` is an observer of the run (:mod:`mrfoundry.solid.observers`)::

    niyama = Niyama(EvaluationTemperature(..., source=...))
    simulate_solidification(..., observers=[niyama])
    niyama.result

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
* **In metal one cell thick** along an axis both are missing. The gradient is not known there: it
  is NaN, with a warning, as leaving that axis out would make it too small.
* **Cooling rate.** The fall of the cell's temperature over the step, divided by its length.

A cell that warms up through the evaluation point again loses its values, and gets new ones when
it cools through it again, so they describe the last passage.

How accurate they are
---------------------

Measured with fictitious materials; the numbers are errors of the method, not of the data.

* **The freezing zone must be wider than a cell.** The method spreads the latent heat over whole
  cells. Where the temperature differs between neighboring cells by more than the freezing range,
  a cell freezes as a block and holds back the cooling of the next one, and the value becomes
  too **high**, on the side that looks safe. See :data:`MAX_CELL_STEP_OVER_FREEZING_RANGE`: the
  run warns about these cells.
* **Cells at the surface.** Next to a face held at a temperature, where the profile is steepest,
  the outermost cell was up to 66 % too low, on any grid. A finer grid makes that layer thinner,
  not better.
* **Staircase walls.** A curved or oblique wall is a staircase of cell faces in this model. In a
  cylinder in sand all cells of one ring should have one value. In the outermost ring they
  spread from 19 % below to 24 % above its mean, in the second from 11 % below to 16 % above, and
  from the fifth ring on within 2 %. Twice as many cells changed the outermost ring by little.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import AlloyFamily
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.solid._arrays import checked_positive
from mrfoundry.solid.conduction import AXES
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.observers import ObservedRun, ObservedStep, ObserverReport

__all__ = [
    "MAX_CELL_STEP_OVER_FREEZING_RANGE",
    "NIYAMA_ALLOY_FAMILY_QUANTITY",
    "NIYAMA_COARSE_GRID_QUANTITY",
    "NIYAMA_NOT_REACHED_QUANTITY",
    "NIYAMA_POINT_QUANTITY",
    "NIYAMA_TEMPERATURE_QUANTITY",
    "NIYAMA_UNRESOLVED_QUANTITY",
    "NIYAMA_VERSION",
    "EvaluationSolidFraction",
    "EvaluationTemperature",
    "Niyama",
    "NiyamaResult",
]

NIYAMA_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same run would give other values."""

MAX_CELL_STEP_OVER_FREEZING_RANGE: Final = 1.0
"""Largest temperature difference from cell to cell at the evaluation point, over the freezing
range of the alloy, that is still accepted without a warning. A numerical parameter.

At 1 the freezing zone is as wide as a cell. Measured on a half-infinite casting cooled from one
face, whose exact value follows from an ordinary differential equation, with freezing ranges of
5 to 200 K and cells of 2.5 to 10 mm. The error of a cell that is not at the surface depends on
this ratio and not on the cell width alone: up to 0.4 it was at most 6 %, up to 1 at most 14 %,
at 2 to 3 up to 33 %, at 8 about 100 % and at 30 about 300 %, nearly always upwards."""

NIYAMA_COARSE_GRID_QUANTITY: Final = "niyama_coarse_grid_volume_m3"
"""Quantity of the warning that the freezing zone is thinner than a cell."""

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
        one_sided: cells whose gradient uses a one-sided difference along at least one axis.
        warnings: warnings about these values. The run carries them as well.
    """

    point: EvaluationTemperature | EvaluationSolidFraction
    evaluation_temperature_k: float
    gradient_k_per_m: FloatArray
    cooling_rate_k_per_s: FloatArray
    niyama_sqrt_k_sqrt_s_per_m: FloatArray
    one_sided: NDArray[np.bool_]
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
        """The values of the last run.

        Raises:
            RuntimeError: before a run has ended, or when the last one ended with an error.
        """
        if self._result is None:
            raise RuntimeError("there is no complete run to report on")
        return self._result

    def start(self, run: ObservedRun) -> None:
        """See :meth:`StepObserver.start`."""
        self._result = None
        self._run = run
        self._temperature_k = _point_temperature_k(self._point, run)
        self._enthalpy = float(run.metal_table.enthalpy_j_per_m3(self._temperature_k))
        self._is_metal = np.zeros(run.problem.material_ids.size, dtype=np.bool_)
        self._is_metal[run.metal_cells] = True
        count = run.metal_cells.size
        self._gradient = np.full(count, np.nan)
        self._rate = np.full(count, np.nan)
        self._one_sided = np.zeros(count, dtype=np.bool_)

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
        position = np.unravel_index(cells, problem.shape)
        for axis in AXES:
            stride = int(np.prod(problem.shape[axis + 1 :], dtype=np.intp))
            has_low = position[axis] > 0
            has_low[has_low] = self._is_metal[cells[has_low] - stride]
            has_high = position[axis] < problem.shape[axis] - 1
            has_high[has_high] = self._is_metal[cells[has_high] + stride]
            # Where a neighbor is missing, the cell itself takes its place.
            low, high = cells - stride * has_low, cells + stride * has_high
            distance_m = problem.spacing_m[axis] * (has_low.astype(np.float64) + has_high)
            slope = np.full(cells.size, np.nan)
            np.divide(
                temperature_k(high) - temperature_k(low),
                distance_m,
                out=slope,
                where=distance_m > 0.0,
            )
            squares += slope**2
            one_sided |= has_low != has_high
        gradient = np.sqrt(squares)
        return gradient, one_sided & np.isfinite(gradient)

    def finish(self) -> ObserverReport:
        """See :meth:`StepObserver.finish`."""
        value = np.full(self._rate.size, np.nan)
        # Two temperatures can round to the same number when a cell creeps through the point.
        # Its rate is then not known, and neither is the value.
        np.divide(self._gradient, np.sqrt(self._rate), out=value, where=self._rate > 0.0)
        warnings = tuple(self._warnings(value))
        self._result = NiyamaResult(
            point=self._point,
            evaluation_temperature_k=self._temperature_k,
            gradient_k_per_m=self._on_grid(self._gradient),
            cooling_rate_k_per_s=self._on_grid(self._rate),
            niyama_sqrt_k_sqrt_s_per_m=self._on_grid(value),
            one_sided=self._mask_on_grid(self._one_sided),
            warnings=warnings,
        )
        return ObserverReport(
            warnings=warnings,
            provenance={
                "version": NIYAMA_VERSION,
                "evaluation_point": self._point.to_provenance(),
                "evaluation_temperature_k": self._temperature_k,
                "max_cell_step_over_freezing_range": MAX_CELL_STEP_OVER_FREEZING_RANGE,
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

    def _warnings(self, value: FloatArray) -> list[RuleWarning]:
        alloy = self._run.alloy
        warnings = []
        family = alloy.material.family
        text = _FAMILY_WARNINGS.get(family) if family is not None else None
        if text is not None:
            warnings.append(
                RuleWarning(
                    code=WarningCode.LOW_CONFIDENCE,
                    quantity=NIYAMA_ALLOY_FAMILY_QUANTITY,
                    message=f"{alloy.id} belongs to the family {family}: {text}",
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
            f"of the metal had not cooled through {self._temperature_k:.6g} K when the run "
            "ended, so it has no Niyama value",
        )
        cell_step_k = self._gradient * max(self._run.problem.spacing_m)  # the widest direction
        warnings += self._volume_warning(
            NIYAMA_COARSE_GRID_QUANTITY,
            np.isfinite(value)
            & (cell_step_k > MAX_CELL_STEP_OVER_FREEZING_RANGE * (freezing.max - freezing.min)),
            "of the metal has a Niyama value that is probably too high: the temperature there "
            f"differs from cell to cell by more than the freezing range of {alloy.id} "
            f"({freezing.max - freezing.min:.6g} K), so the grid does not resolve the freezing "
            "zone; use smaller cells",
        )
        warnings += self._volume_warning(
            NIYAMA_UNRESOLVED_QUANTITY,
            passed & ~np.isfinite(value),
            "of the metal has no Niyama value although it passed the evaluation point: it is "
            "one cell thick, so its gradient is not known, or it cooled too slowly to give a "
            "cooling rate",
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


def _require_source(source: object) -> None:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("the evaluation point needs a source")


def _freezing_range(table: EnthalpyTable) -> ValidityRange:
    """From fully solid to fully liquid."""
    solid, liquid = table.fully_solid_enthalpy_j_per_m3, table.fully_liquid_enthalpy_j_per_m3
    assert solid is not None  # an ObservedRun has both
    assert liquid is not None
    solid_k, liquid_k = float(table.temperature_k(solid)), float(table.temperature_k(liquid))
    return ValidityRange(min=solid_k, max=liquid_k, unit="K")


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
