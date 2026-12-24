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
* **At an outer face that lets no heat pass**, for example a symmetry plane, the metal goes on as
  in a mirror: the missing neighbor has the temperature of the cell itself. This is no surface.
* **In metal one cell thick** between two surfaces, or between a surface and a mirror, the
  gradient is not known. It is NaN, with a warning, as leaving that axis out would make it too
  small.
* **Cooling rate.** The fall of the cell's temperature from the start of the step to the moment of
  passage, over that time. The rest of the step does not count: at the end of freezing the cell
  cools much faster after the passage than before it. Where freezing begins between the start of
  the step and the passage, the rate still mixes fast and slow cooling, and the value is too
  **low**; the run warns about these cells.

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
  much of its heat in a small part of its range, such as a eutectic remainder. Up to a ratio of 1
  the measured errors were -12 to +25 % (-7 to +14 % for a straight line), up to 4 at most
  +125 %, and beyond 10 up to about +380 %. Cells above
  :data:`MAX_CELL_STEP_OVER_FREEZING_WIDTH` are marked in :attr:`NiyamaResult.unusable`, and the
  run warns. They keep their value, because the error grows evenly with the ratio and has no
  second limit from which on it would be of another kind.
* **Cells near the surface.** Next to a face held at a temperature, where the profile is steepest,
  the outermost cell was often 20 to 70 % too low, on any grid, and too high where the freezing
  zone is not resolved. A curved or oblique wall is a staircase of cell faces in this model, and
  cells that should have one value scatter: from 19 % below to 24 % above the mean of their ring
  in the outermost layer of a cylinder in sand, and about 5 % to either side in the third and
  fourth. A finer grid makes the layer thinner, not better.
  :attr:`NiyamaResult.surface_layer` marks these cells, so that a display can leave them out, and
  the run warns about them (:data:`SURFACE_LAYER_COUNT`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.materials import AlloyFamily
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.solid._arrays import checked_positive
from mrfoundry.solid.conduction import AXES, lower_cells, upper_cells
from mrfoundry.solid.enthalpy import EnthalpyTable
from mrfoundry.solid.observers import ObservedRun, ObservedStep, ObserverReport

__all__ = [
    "MAX_CELL_STEP_OVER_FREEZING_WIDTH",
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

NIYAMA_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same run would give other values."""

MAX_CELL_STEP_OVER_FREEZING_WIDTH: Final = 1.0
"""Largest :attr:`NiyamaResult.cell_step_over_freezing_width` without a warning.

A numerical parameter of the method, not a physical constant. At 1 the freezing zone is as wide
as a cell. The error of the cells up to this limit, without those at the surface, was -12 to +25 %
in docs/measurements/niyama.md."""

SURFACE_LAYER_COUNT: Final = 4
"""Number of cell layers at the surface of the metal whose values are marked as uncertain.

A numerical parameter of the method. In docs/measurements/niyama.md the scatter along a staircase
wall falls over the first layers and no further after the third or fourth."""

_SMALLEST_SHARE: Final = 1e-6
"""Smallest part of a step over which a cooling rate is taken; far above the rounding of float64."""

NIYAMA_COARSE_GRID_QUANTITY: Final = "niyama_coarse_grid_volume_m3"
"""Quantity of the warning that the freezing zone is thinner than a cell."""

NIYAMA_MIXED_RATE_QUANTITY: Final = "niyama_mixed_rate_volume_m3"
"""Quantity of the warning that the cooling rate mixes freezing with cooling before or after."""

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
        self._mixed = np.zeros(count, dtype=np.bool_)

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
            old = step.old.enthalpy_j_per_m3.reshape(-1)[at]
            new = step.new.enthalpy_j_per_m3.reshape(-1)[at]
            # From the start of the step to the passage. A cell that starts almost at the point is
            # followed over a small part of the step, so that the difference is not rounding.
            fall = np.maximum(old - self._enthalpy, _SMALLEST_SHARE * (old - new))
            above_k = self._run.metal_table.temperature_k(self._enthalpy + fall)
            per_second = (old - new) / step.length_s
            self._rate[passed] = (above_k - self._temperature_k) / fall * per_second
            ends = _freezing_ends_j_per_m3(self._run.metal_table)
            self._mixed[passed] = np.any(
                [(self._enthalpy < end) & (end < old) for end in ends], axis=0
            )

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
            slope = np.full(cells.size, np.nan)
            np.divide(high_k - low_k, distance_m, out=slope, where=known)
            squares += slope**2
            one_sided |= low.surface | high.surface
        gradient = np.sqrt(squares)
        return gradient, one_sided & np.isfinite(gradient)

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
        layers = self._surface_layers()
        at_surface = layers.reshape(-1)[self._run.metal_cells] > 0
        warnings = tuple(self._warnings(value, ratio, unusable, at_surface, width_k))
        self._result = NiyamaResult(
            point=self._point,
            evaluation_temperature_k=self._temperature_k,
            gradient_k_per_m=self._on_grid(self._gradient),
            cooling_rate_k_per_s=self._on_grid(self._rate),
            niyama_sqrt_k_sqrt_s_per_m=self._on_grid(value),
            freezing_width_k=width_k,
            cell_step_over_freezing_width=self._on_grid(ratio),
            unusable=self._mask_on_grid(unusable),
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
                    f"{MAX_CELL_STEP_OVER_FREEZING_WIDTH:g} times. Measured errors: up to 25 % at "
                    "1 times, 125 % at 4, 200 % at 10 and 380 % at 40. Use smaller cells"
                )
            else:
                text += (
                    f"{alloy.id} freezes at one temperature, so its freezing zone has no width and "
                    "no grid resolves it"
                )
            warnings += self._volume_warning(NIYAMA_COARSE_GRID_QUANTITY, unusable, text)
        warnings += self._volume_warning(
            NIYAMA_MIXED_RATE_QUANTITY,
            known & self._mixed,
            "of the metal passed an end of its freezing range and the evaluation point in the same "
            "time step, so its cooling rate mixes fast and slow cooling and its Niyama value is "
            "too low",
        )
        warnings += self._volume_warning(
            NIYAMA_SURFACE_QUANTITY,
            known & at_surface,
            f"of the metal lies in the {SURFACE_LAYER_COUNT} cell layers at the surface, where "
            "the Niyama value is uncertain: the outermost cell at a flat face was often 20 to 70 % "
            "too low, and along a curved wall cells of one ring lay from 19 % below to 24 % above "
            "their mean. Smaller cells make this layer thinner, not better",
        )
        warnings += self._volume_warning(
            NIYAMA_UNRESOLVED_QUANTITY,
            passed & ~known,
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
