"""Volumetric enthalpy H(T) of a material and its exact inverse T(H) (ADR 0014).

The solver stores the enthalpy per unit volume, H in J/m3, in every cell and recovers the
temperature from it after each step. :func:`build_enthalpy_table` builds the curve of one
resolved material from the points of its tables (ADR 0010), and :class:`EnthalpyTable`
evaluates it on arrays in both directions.

The curve
---------

``rho`` is the constant ``density_solid_kg_per_m3`` of the material; a ``density_kg_per_m3``
table is not used. ``T_0`` is the lowest temperature of the table.

* Alloy with ``thermal_model = "cp_latent"``: heating from ``T_0`` takes the sensible heat and
  melts a part of the solid, so ``H(T) = rho * (integral of c_p from T_0 to T) + rho * L * f_l(T)``
  with the liquid fraction by mass ``f_l = 1 - f_s``. H is zero for the solid at ``T_0``.
* Alloy with ``thermal_model = "enthalpy"``: ``H(T) = rho * h(T)``, with the zero of ``h`` at the
  material's ``reference_temperature_k``.
* Mold material: ``H(T) = rho * (integral of c_p from T_0 to T)``. It has no latent heat.

Only differences of H within one material have a meaning; the zero is a convention.

The tables are linear between their points. On the union of the points of c_p and f_s, both are
therefore linear in every segment, so H is a quadratic of T there. With ``s`` from 0 to 1 across
a segment of width ``w`` that starts at the enthalpy ``H_i``::

    H = H_i + A * s + B * s**2
    A = w * rho * c_left + rho * L * (f_s_left - f_s_right)
    B = w * rho * (c_right - c_left) / 2

This is the exact integral, not a quadrature. The inverse solves the quadratic for ``s``. With
``r = (H - H_i) / A`` and ``q = B / A`` the root that starts at zero is::

    s = 2 * r / (1 + sqrt(1 + 4 * q * r))

This form subtracts no nearly equal numbers and needs no special case for a constant c_p
(``q = 0`` gives ``s = r``). The root is real: ``1 + 4*q*r`` equals ``(1 + 2*q*s)**2``, and
``1 + 2*q*s`` is the slope of H at ``s`` relative to the slope at the start of the segment,
which is above zero because c_p is.

An alloy with ``melting_temperature_k`` takes up its whole latent heat at one temperature. Its
plateau is a segment of width zero at that temperature, with ``A = rho * L`` and ``B = 0``, and
``f_s`` falling from 1 to 0 along it. The same formulas then give the temperature and the solid
fraction on the plateau. The way back is not unique: at exactly the melting temperature any
enthalpy of the plateau is possible, so asking for H there is an error.

Solid fraction by volume
------------------------

A ``solid_fraction`` table with ``basis = "volume"`` is converted point by point to fractions by
mass with ``density_solid_kg_per_m3`` and ``density_liquid_kg_per_m3``
(:mod:`mrfoundry.solid.solid_fraction`), and the converted table is linear between its points.
Converting the interpolated volume fraction instead would give a slightly different curve
between the points. For a table that goes from 1 to 0 in a single segment the two differ by at
most ``abs(1 - k) / (1 + k)`` with ``k = sqrt(rho_l / rho_s)``, and by less with more points. At
the points, and so in the total latent heat, they agree.

Range
-----

Nothing is extrapolated (rule 11): the curve exists only where every table it needs has data,
that is on the common part of the c_p and f_s tables. A temperature or an enthalpy outside it,
or a NaN, is an error, which names the property that ends the range.

The table may end exactly at the lowest or the highest temperature of a run. With a step within
the limit of ADR 0014 no cell passes that temperature in exact arithmetic, but a cell that
approaches it can pass it by rounding, typically when it is already within rounding of the end.
The lookups from an enthalpy therefore take a value outside by no more than
:attr:`EnthalpyTable.enthalpy_rounding_j_per_m3` as the end of the table. The enthalpy itself is
not changed, so the solver keeps the energy balance by storing it as it is.

The size of that rounding for one explicit step in float64, with ``eps`` the spacing of floats
at 1, has two sources:

* The step adds the heat through the faces to H. Those are about a dozen operations on numbers
  no larger than the span of H, so each contributes up to about ``eps * max|H|``.
* The temperatures it uses are rounded by about ``eps * T``. The step limit keeps the step
  times the sum of the conductances over the cell volume at or below the smallest heat capacity
  of the run, which is not above the heat capacity at the end of the table (``C`` is the larger
  one of the two ends). This error of T therefore moves H by up to about ``eps * C * T``. In a
  narrow table at a high temperature that is far more than ``eps * max|H|``.

Together: ``16 * eps * (max|H| + C * T_max)``, where 16 covers the dozen operations. The excess
does not grow over the steps: a cell beyond the end counts as being at the end, so its
neighbors, which are not beyond it, no longer push it further. In 1200 random runs of 3000
steps (every kind of table, one to three dimensions, one or two materials, steps of 0.5 to 1
times the limit) the largest excess was 2.7 % of this tolerance.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.materials import (
    MaterialKind,
    ResolvedMaterial,
    ScalarProperty,
    TableProperty,
    ThermalModel,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import RuleWarning
from mrfoundry.solid._arrays import float64_array
from mrfoundry.solid.solid_fraction import mass_from_volume_solid_fraction

__all__ = ["EnthalpyTable", "build_enthalpy_table"]

type FloatArray = NDArray[np.float64]

_ROUNDING_OPERATIONS = 16.0
"""Operations of one explicit step whose rounding may add up (module docstring, "Range")."""

_BLOCK_SIZE = 1 << 14
"""Values looked up at once. It does not change a result, only the memory for work arrays."""


@dataclass(frozen=True, eq=False)
class EnthalpyTable:
    """H(T) of one material and its inverse; build it with :func:`build_enthalpy_table`.

    The curve is stored as nodes with one segment between each two. A plateau is a segment
    whose two nodes have the same temperature. The arrays are read-only.

    Attributes:
        material_id: the material the table belongs to.
        node_temperature_k: temperature at each node, not decreasing.
        node_enthalpy_j_per_m3: volumetric enthalpy at each node, not decreasing.
        node_solid_fraction: solid fraction by mass at each node, not increasing; ``None`` for
            a mold material and for an alloy with ``thermal_model = "enthalpy"``.
        segment_heat_capacity_j_per_m3_k: volumetric heat capacity without latent heat at the
            start and the end of each segment, shape ``(segments, 2)``. For
            ``thermal_model = "enthalpy"`` it is the slope of the table, which includes the
            latent heat.
        fully_solid_enthalpy_j_per_m3: the alloy is fully solid at and below this enthalpy.
            For ``cp_latent`` it is the enthalpy at the highest temperature with a solid
            fraction of 1, or at the start of the plateau; for ``enthalpy`` it is
            ``H(solidus)``. ``None`` for a mold material and where the solid fraction does not
            reach 1 within the table.
        fully_liquid_enthalpy_j_per_m3: the alloy is fully liquid at and above this enthalpy:
            the lowest temperature with a solid fraction of 0, the end of the plateau, or
            ``H(liquidus)``. ``None`` as above.
        range_set_by: the property that ends the range at its lowest and at its highest
            temperature; two of them, joined by "and", where both end there.
        warnings: warnings of every property the table was built from (low confidence, missing
            source). A result computed with the table must carry them (rule 11).
        source_keys: BibTeX keys of those properties, each once.
    """

    material_id: str
    node_temperature_k: FloatArray
    node_enthalpy_j_per_m3: FloatArray
    node_solid_fraction: FloatArray | None
    segment_heat_capacity_j_per_m3_k: FloatArray
    fully_solid_enthalpy_j_per_m3: float | None
    fully_liquid_enthalpy_j_per_m3: float | None
    range_set_by: tuple[str, str]
    warnings: tuple[RuleWarning, ...]
    source_keys: tuple[str, ...]
    _linear_j_per_m3: FloatArray
    """``A`` of each segment (module docstring)."""
    _quadratic_j_per_m3: FloatArray
    """``B`` of each segment."""

    @property
    def temperature_range_k(self) -> tuple[float, float]:
        """Lowest and highest temperature of the table."""
        return float(self.node_temperature_k[0]), float(self.node_temperature_k[-1])

    @property
    def enthalpy_range_j_per_m3(self) -> tuple[float, float]:
        """Lowest and highest enthalpy of the table."""
        return float(self.node_enthalpy_j_per_m3[0]), float(self.node_enthalpy_j_per_m3[-1])

    @property
    def enthalpy_rounding_j_per_m3(self) -> float:
        """How far outside the table an enthalpy may lie and still count as its end.

        It covers the rounding of one explicit step in float64 (module docstring, "Range").
        """
        largest = float(np.max(np.abs(self.node_enthalpy_j_per_m3[[0, -1]])))
        capacity = float(np.max(self.segment_heat_capacity_j_per_m3_k[[0, -1], [0, 1]]))
        highest_k = float(self.node_temperature_k[-1])
        eps = float(np.finfo(np.float64).eps)
        return _ROUNDING_OPERATIONS * eps * (largest + capacity * highest_k)

    @property
    def plateau_temperature_k(self) -> float | None:
        """The temperature at which all latent heat is released, or ``None`` without a plateau."""
        plateaus = np.flatnonzero(np.diff(self.node_temperature_k) == 0.0)
        return float(self.node_temperature_k[plateaus[0]]) if plateaus.size else None

    def enthalpy_j_per_m3(self, temperature_k: ArrayLike) -> FloatArray:
        """H at ``temperature_k``, in the same shape.

        Raises:
            TypeError: if the temperatures are not real numbers.
            ValueError: if a temperature is NaN, outside the table or exactly the melting
                temperature of an alloy with a plateau, where H is not unique.
        """
        temperature = float64_array(temperature_k, "temperature_k")
        self._require_inside(temperature, self.temperature_range_k, 0.0, "temperature", "K")
        plateau_k = self.plateau_temperature_k
        nodes = self.node_temperature_k

        def evaluate(at: FloatArray) -> FloatArray:
            if plateau_k is not None and np.any(at == plateau_k):
                raise ValueError(
                    f"{self.material_id}: the enthalpy at the melting temperature {plateau_k} K "
                    "is not unique; it depends on the solid fraction"
                )
            segment = self._segments(nodes, at)
            start = nodes[segment]
            # The width is above zero: only a temperature equal to the plateau's lies in it.
            s = (at - start) / (nodes[segment + 1] - start)
            rise = s * (self._linear_j_per_m3[segment] + self._quadratic_j_per_m3[segment] * s)
            return np.asarray(self.node_enthalpy_j_per_m3[segment] + rise, dtype=np.float64)

        return _in_blocks(evaluate, temperature)

    def temperature_k(self, enthalpy_j_per_m3: ArrayLike) -> FloatArray:
        """The temperature at ``enthalpy_j_per_m3``, in the same shape.

        Raises:
            TypeError: if the enthalpies are not real numbers.
            ValueError: if an enthalpy is NaN or outside the table by more than
                ``enthalpy_rounding_j_per_m3``.
        """
        return self._at_enthalpy(self.node_temperature_k, enthalpy_j_per_m3)

    def solid_fraction(self, enthalpy_j_per_m3: ArrayLike) -> FloatArray:
        """The solid fraction by mass at ``enthalpy_j_per_m3``, in the same shape.

        Raises:
            TypeError: if the enthalpies are not real numbers.
            ValueError: if an enthalpy is NaN or outside the table by more than
                ``enthalpy_rounding_j_per_m3``, or the material has no solid fraction (a mold
                material, or ``thermal_model = "enthalpy"``).
        """
        if self.node_solid_fraction is None:
            raise ValueError(
                f"{self.material_id} has no solid fraction: only an alloy with thermal_model "
                "'cp_latent' has one"
            )
        return self._at_enthalpy(self.node_solid_fraction, enthalpy_j_per_m3)

    def minimum_heat_capacity_j_per_m3_k(self, low_k: float, high_k: float) -> float:
        """A lower bound of dH/dT from ``low_k`` to ``high_k``, as the step limit needs.

        It is the smallest volumetric heat capacity in that range, without the latent heat for
        ``cp_latent`` (which only adds to dH/dT). For ``thermal_model = "enthalpy"`` it is the
        smallest slope of the table there. Both temperatures may be the same, as in a run where
        nothing changes; at a corner of the table the smaller of the two slopes counts then.

        Raises:
            ValueError: if ``low_k`` is above ``high_k`` or one is NaN, or the range leaves the
                table.
        """
        if not low_k <= high_k:
            raise ValueError(f"low_k {low_k} must not be above high_k {high_k}")
        self._require_inside(
            np.array([low_k, high_k], dtype=np.float64),
            self.temperature_range_k,
            0.0,
            "temperature",
            "K",
        )
        start, end = self.node_temperature_k[:-1], self.node_temperature_k[1:]
        if low_k < high_k:  # segments that share more than a point with the range
            used = np.maximum(start, low_k) < np.minimum(end, high_k)
        else:  # segments that contain the point
            used = (start <= low_k) & (low_k <= end)
        used &= start < end  # never a plateau
        start, end = start[used], end[used]
        left, right = self.segment_heat_capacity_j_per_m3_k[used].T
        # Linear within a segment, so the smallest value is at an end of the used part.
        ends = [
            left + (right - left) * ((at - start) / (end - start))
            for at in (np.maximum(start, low_k), np.minimum(end, high_k))
        ]
        return float(np.min(ends))

    def _at_enthalpy(self, values_at_nodes: FloatArray, enthalpy_j_per_m3: ArrayLike) -> FloatArray:
        """Temperature or solid fraction, both linear in ``s`` along a segment."""
        enthalpy = float64_array(enthalpy_j_per_m3, "enthalpy_j_per_m3")
        bounds = self.enthalpy_range_j_per_m3
        self._require_inside(enthalpy, bounds, self.enthalpy_rounding_j_per_m3, "enthalpy", "J/m3")
        return _in_blocks(
            lambda at: self._between(values_at_nodes, *self._locate(np.clip(at, *bounds))),
            enthalpy,
        )

    def _locate(self, enthalpy: FloatArray) -> tuple[NDArray[np.intp], FloatArray]:
        """The segment of each enthalpy and its position ``s`` from 0 to 1 in the segment."""
        nodes = self.node_enthalpy_j_per_m3
        segment = self._segments(nodes, enthalpy)
        linear = self._linear_j_per_m3[segment]
        r = (enthalpy - nodes[segment]) / linear
        q = self._quadratic_j_per_m3[segment] / linear
        # Both limits only remove rounding: the exact root is real and at most 1.
        root = np.sqrt(np.maximum(1.0 + 4.0 * q * r, 0.0))
        s = np.minimum(2.0 * r / (1.0 + root), 1.0)
        # The last node belongs to the last segment, where rounding could leave s below 1.
        return segment, np.where(enthalpy == nodes[-1], 1.0, s)

    @staticmethod
    def _segments(nodes: FloatArray, at: FloatArray) -> NDArray[np.intp]:
        """Index of the segment ``[node, next node)``; the last node is in the last segment."""
        return np.minimum(np.searchsorted(nodes, at, side="right") - 1, nodes.size - 2)

    @staticmethod
    def _between(nodes: FloatArray, segment: NDArray[np.intp], s: FloatArray) -> FloatArray:
        left, right = nodes[segment], nodes[segment + 1]
        return np.asarray(np.where(s == 1.0, right, left + (right - left) * s), dtype=np.float64)

    def _require_inside(
        self,
        values: FloatArray,
        bounds: tuple[float, float],
        tolerance: float,
        name: str,
        unit: str,
    ) -> None:
        low, high = bounds
        accepted_low, accepted_high = low - tolerance, high + tolerance
        # The smallest and the largest value need no work array; both are NaN if one value is.
        if not values.size or (np.min(values) >= accepted_low and np.max(values) <= accepted_high):
            return
        outside = ~((values >= accepted_low) & (values <= accepted_high))  # also true for NaN
        first = float(values[outside].flat[0])
        low_k, high_k = self.temperature_range_k
        low_set_by, high_set_by = self.range_set_by
        raise ValueError(
            f"{self.material_id}: {name} {first} {unit} is outside the table "
            f"({low} to {high} {unit}) and it is not extrapolated "
            f"({int(np.count_nonzero(outside))} of {values.size} values); the table ends at "
            f"{low_k} K by {low_set_by} and at {high_k} K by {high_set_by}"
        )


def _in_blocks(evaluate: Callable[[FloatArray], FloatArray], values: FloatArray) -> FloatArray:
    """``evaluate`` applied to one block of values after the other, in the shape of ``values``.

    The work arrays then have the size of a block and not of the whole grid.
    """
    result = np.empty(values.shape, dtype=np.float64)
    flat, flat_result = values.reshape(-1), result.reshape(-1)
    for first in range(0, flat.size, _BLOCK_SIZE):
        block = slice(first, first + _BLOCK_SIZE)
        flat_result[block] = evaluate(flat[block])
    return result


def build_enthalpy_table(material: ResolvedMaterial) -> EnthalpyTable:
    """The enthalpy curve of ``material``, an alloy or a mold material.

    Raises:
        ValueError: if the material is an interface, an alloy without a thermal model, lacks a
            property the curve needs, gives one of them twice (a density at two temperatures, a
            solid fraction on both bases), has a solid fraction that rises with temperature,
            tables without a common temperature range, or a value too large to compute with.
    """
    with np.errstate(over="ignore", invalid="ignore"):  # _curve refuses values that overflow
        return _build(material)


def _build(material: ResolvedMaterial) -> EnthalpyTable:
    kind = material.material.kind
    if kind is MaterialKind.INTERFACE:
        raise ValueError(f"{material.id} is an interface, which stores no heat")
    properties = _Properties(material)
    density = properties.scalar("density_solid_kg_per_m3")
    if kind is MaterialKind.MOLD:
        specific_heat = properties.table("specific_heat_j_per_kg_k").table()
        return _sensible_and_latent(properties, density, specific_heat, None, 0.0)
    thermal_model = material.material.thermal_model
    if thermal_model is ThermalModel.CP_LATENT:
        return _cp_latent(properties, density)
    if thermal_model is ThermalModel.ENTHALPY:
        return _enthalpy_model(properties, density)
    raise ValueError(f"{material.id} has no thermal_model, so its enthalpy is not known")


class _Properties:
    """Reads the properties of a material and remembers which ones were used."""

    def __init__(self, material: ResolvedMaterial) -> None:
        self.material_id = material.id
        self._entries = [resolved.entry for resolved in material.entries.values()]
        self._used: list[ScalarProperty | TableProperty] = []

    def has(self, prop: str) -> bool:
        return any(entry.prop == prop for entry in self._entries)

    def _single(self, prop: str) -> ScalarProperty | TableProperty:
        found = [entry for entry in self._entries if entry.prop == prop]
        if not found:
            raise ValueError(f"{self.material_id} has no {prop}, which its enthalpy needs")
        if len(found) > 1:
            keys = "; ".join(", ".join(entry.key[1:]) for entry in found)
            raise ValueError(
                f"{self.material_id} gives {prop} {len(found)} times ({keys}); its enthalpy "
                "needs exactly one"
            )
        self._used.append(found[0])
        return found[0]

    def scalar(self, prop: str) -> float:
        entry = self._single(prop)
        assert isinstance(entry, ScalarProperty)  # fixed by the property catalog
        return entry.value

    def table(self, prop: str) -> TableProperty:
        entry = self._single(prop)
        assert isinstance(entry, TableProperty)  # fixed by the property catalog
        return entry

    def warnings(self) -> tuple[RuleWarning, ...]:
        return tuple(
            warning
            for entry in self._used
            for warning in entry.warnings(material_id=self.material_id)
        )

    def source_keys(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(key for entry in self._used for key in entry.source_keys))


def _cp_latent(properties: _Properties, density: float) -> EnthalpyTable:
    specific_heat = properties.table("specific_heat_j_per_kg_k").table()
    latent_heat = properties.scalar("latent_heat_j_per_kg")
    freezing: PiecewiseLinearTable | float
    if properties.has("solid_fraction"):
        freezing = _mass_solid_fraction_table(properties, density)
    elif not properties.has("melting_temperature_k"):
        raise ValueError(
            f"{properties.material_id} has neither a solid_fraction table nor a "
            "melting_temperature_k, so it does not say where its latent heat is released"
        )
    else:  # the material format allows only one of the two
        freezing = properties.scalar("melting_temperature_k")
        if not specific_heat.x_min < freezing < specific_heat.x_max:
            raise ValueError(
                f"{properties.material_id}: melting_temperature_k {freezing} K must lie inside "
                f"the specific heat table ({specific_heat.x_min} to {specific_heat.x_max} K), "
                "which must cover the solid and the liquid"
            )
    return _sensible_and_latent(properties, density, specific_heat, freezing, latent_heat)


def _mass_solid_fraction_table(
    properties: _Properties, density_solid_kg_per_m3: float
) -> PiecewiseLinearTable:
    """The solid fraction table by mass, checked not to rise with temperature."""
    entry = properties.table("solid_fraction")
    for index in range(1, len(entry.values)):
        if entry.values[index] > entry.values[index - 1]:
            raise ValueError(
                f"{properties.material_id}: solid_fraction rises from {entry.values[index - 1]} "
                f"to {entry.values[index]} between {entry.temperature_k[index - 1]} and "
                f"{entry.temperature_k[index]} K; it must not rise with temperature"
            )
    if entry.basis == "mass":
        return entry.table()
    density_liquid = properties.scalar("density_liquid_kg_per_m3")
    by_mass = mass_from_volume_solid_fraction(entry.values, density_solid_kg_per_m3, density_liquid)
    return PiecewiseLinearTable.from_points(
        entry.temperature_k, by_mass.tolist(), x_unit="K", y_unit="1"
    )


def _sensible_and_latent(
    properties: _Properties,
    density: float,
    specific_heat: PiecewiseLinearTable,
    freezing: PiecewiseLinearTable | float | None,
    latent_heat: float,
) -> EnthalpyTable:
    """The curve from c_p and, for an alloy, a solid fraction table or a melting temperature."""
    tables = {"specific_heat_j_per_kg_k": specific_heat}
    if isinstance(freezing, PiecewiseLinearTable):
        tables["solid_fraction"] = freezing
    low = max(table.x_min for table in tables.values())
    high = min(table.x_max for table in tables.values())
    if not low < high:
        raise ValueError(
            f"{properties.material_id}: the specific heat table ({specific_heat.x_min} to "
            f"{specific_heat.x_max} K) and the solid fraction table have no common range"
        )
    points = {at for table in tables.values() for at in table.x if low <= at <= high}
    if isinstance(freezing, float):
        points.add(freezing)
    temperature = sorted(points)
    fraction: list[float] | None = None
    if isinstance(freezing, PiecewiseLinearTable):
        fraction = [_at(freezing, at) for at in temperature]
    elif freezing is not None:
        # The plateau: the melting temperature twice, fully solid and then fully liquid.
        first = temperature.index(freezing)
        temperature.insert(first, freezing)
        fraction = [1.0] * (first + 1) + [0.0] * (len(temperature) - first - 1)
    capacity = density * np.array([_at(specific_heat, at) for at in temperature])
    solid = None if fraction is None else np.array(fraction)
    latent = density * latent_heat
    return _curve(
        properties,
        temperature_k=np.array(temperature),
        capacity=np.stack([capacity[:-1], capacity[1:]], axis=1),
        latent_j_per_m3=np.zeros(capacity.size - 1) if solid is None else -latent * np.diff(solid),
        first_enthalpy=0.0 if solid is None else latent * (1.0 - float(solid[0])),
        solid_fraction=solid,
        range_set_by=(
            " and ".join(name for name, table in tables.items() if table.x_min == low),
            " and ".join(name for name, table in tables.items() if table.x_max == high),
        ),
    )


def _enthalpy_model(properties: _Properties, density: float) -> EnthalpyTable:
    table = properties.table("enthalpy_j_per_kg").table()
    temperature = np.array(table.x)
    slope = density * (np.diff(np.array(table.y)) / np.diff(temperature))
    curve = _curve(
        properties,
        temperature_k=temperature,
        capacity=np.stack([slope, slope], axis=1),
        latent_j_per_m3=np.zeros(slope.size),
        first_enthalpy=density * table.y[0],
        solid_fraction=None,
        range_set_by=("enthalpy_j_per_kg", "enthalpy_j_per_kg"),
    )
    # The solidification times need these two, because this model has no solid fraction.
    limits = []
    for prop in ("solidus_temperature_k", "liquidus_temperature_k"):
        value = properties.scalar(prop)
        if not table.covers(value, value):
            raise ValueError(
                f"{properties.material_id}: {prop} {value} K is outside the enthalpy_j_per_kg "
                f"table ({table.x_min} to {table.x_max} K)"
            )
        limits.append(float(curve.enthalpy_j_per_m3(value)))
    return replace(
        curve,
        fully_solid_enthalpy_j_per_m3=limits[0],
        fully_liquid_enthalpy_j_per_m3=limits[1],
        warnings=properties.warnings(),
        source_keys=properties.source_keys(),
    )


def _curve(
    properties: _Properties,
    *,
    temperature_k: FloatArray,
    capacity: FloatArray,
    latent_j_per_m3: FloatArray,
    first_enthalpy: float,
    solid_fraction: FloatArray | None,
    range_set_by: tuple[str, str],
) -> EnthalpyTable:
    """Integrate the segments into the nodes of the table."""
    width = np.diff(temperature_k)
    linear = width * capacity[:, 0] + latent_j_per_m3
    quadratic = width * (capacity[:, 1] - capacity[:, 0]) / 2.0
    enthalpy = np.cumsum(np.concatenate([[first_enthalpy], linear + quadratic]))
    if not (np.all(np.isfinite(enthalpy)) and np.all(linear > 0.0)):
        raise ValueError(
            f"{properties.material_id}: the volumetric enthalpy is too large or too small to be "
            "computed; check the units of the density, the specific heat and the latent heat"
        )
    limits: tuple[float | None, float | None] = (None, None)
    if solid_fraction is not None:
        solid_nodes = np.flatnonzero(solid_fraction == 1.0)
        liquid_nodes = np.flatnonzero(solid_fraction == 0.0)
        limits = (
            float(enthalpy[solid_nodes[-1]]) if solid_nodes.size else None,
            float(enthalpy[liquid_nodes[0]]) if liquid_nodes.size else None,
        )
    arrays = [temperature_k, enthalpy, capacity, linear, quadratic]
    for array in arrays if solid_fraction is None else [*arrays, solid_fraction]:
        array.setflags(write=False)
    return EnthalpyTable(
        material_id=properties.material_id,
        node_temperature_k=temperature_k,
        node_enthalpy_j_per_m3=enthalpy,
        node_solid_fraction=solid_fraction,
        segment_heat_capacity_j_per_m3_k=capacity,
        fully_solid_enthalpy_j_per_m3=limits[0],
        fully_liquid_enthalpy_j_per_m3=limits[1],
        range_set_by=range_set_by,
        warnings=properties.warnings(),
        source_keys=properties.source_keys(),
        _linear_j_per_m3=linear,
        _quadratic_j_per_m3=quadratic,
    )


def _at(table: PiecewiseLinearTable, at: float) -> float:
    value = table.evaluate(at)
    assert value is not None  # the caller stays inside the table
    return value
