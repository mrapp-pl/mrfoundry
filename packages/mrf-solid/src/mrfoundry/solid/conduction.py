"""The discrete heat conduction problem of a run, and its step limit (ADR 0014).

Every cell of the domain is a control volume with one material. :class:`ConductionProblem`
holds all that an update step needs, as plain arrays and tables: which material each cell has,
the enthalpy and conductivity curves, the contact resistances and the outer faces. It knows
nothing of alloys, molds or files, so another implementation of the step can start from it.

Conductances
------------

Heat goes from the center of cell P to the center of its neighbor N through half of P, the
contact between them and half of N, one after the other. The resistances of a face of area
``A`` add up, so the conductance in W/K is::

    K = A / (d_P / k_P + R + d_N / k_N)

with ``d`` half the cell width across the face, ``k`` the conductivity of the cell and ``R`` the
contact resistance: ``1 / (f * h)`` on a face between metal and mold, zero elsewhere, and
infinite towards a cell outside the domain, which makes ``K`` zero. The factor ``f`` is 1 on a
wall along the grid and smaller on a curved or oblique one, whose voxel faces have more area
than the wall (:mod:`mrfoundry.mesh.contact_area`). Only the contact gets it, not the two half
cells. An outer face at the temperature ``T_b`` has one half cell only::

    K_b = A / (d_P / k_P + R_b)

with ``R_b = 1 / h_b`` for convection and zero for a prescribed temperature.

Update
------

An explicit step of length ``dt`` takes temperatures and conductivities at its start::

    H_new = H + dt / V * (sum over faces of K * (T_N - T_P) + sum of K_b * (T_b - T_P))

The heat through a face leaves one cell and enters the other, so the heat stored in the domain
changes only by what passes the outer faces.

Step limit
----------

Let ``[T_lo, T_hi]`` hold all initial and outer temperatures. For each cell take the smallest
volumetric heat capacity ``C`` in that range (without latent heat, which only adds to it) and
the largest conductances (from the largest conductivity of each material in that range). The
limit is::

    dt_max = min over cells of V * C / (sum of K + sum of K_b)

With ``dt <= dt_max`` no temperature leaves ``[T_lo, T_hi]``. Suppose all temperatures are at
most ``M``, and let ``S`` be the sum of all conductances of a cell. The heat it receives in the
step is then at most ``dt * S * (M - T_P)``, which is at most ``V * C * (M - T_P)``. Warming the
cell to ``M`` takes at least that much, so it cannot pass ``M``. The same holds below, and so for
every step of the run.

For cubic cells of one constant material the limit of an inner cell is ``dx**2 / (6 * alpha)``
with ``alpha = k / C``. A face at a prescribed temperature counts twice, since only half a cell
lies before it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh.contact_area import ContactAreaFactors
from mrfoundry.mesh.metal_contents import MetalContents
from mrfoundry.solid.enthalpy import EnthalpyTable

__all__ = [
    "AXES",
    "ConductionProblem",
    "ConductivityTable",
    "OuterFaces",
    "StepLimit",
    "lower_cells",
    "step_limit",
    "upper_cells",
]

type FloatArray = NDArray[np.float64]
type IndexArray = NDArray[np.intp]

AXES: Final = (0, 1, 2)


@dataclass(frozen=True, eq=False)
class ConductivityTable:
    """Thermal conductivity of one material, linear between its points.

    Attributes:
        temperature_k: temperatures of the points, strictly increasing.
        conductivity_w_per_m_k: the values there.
    """

    temperature_k: FloatArray
    conductivity_w_per_m_k: FloatArray

    def at(self, temperature_k: FloatArray) -> FloatArray:
        """The conductivity at each temperature.

        The run checks once, before the first step, that the table covers its whole temperature
        range. A temperature beyond the table can then only be rounding, and it gets the value
        at the end of the table.
        """
        values = np.interp(temperature_k, self.temperature_k, self.conductivity_w_per_m_k)
        return np.asarray(values, dtype=np.float64)

    def maximum_w_per_m_k(self, low_k: float, high_k: float) -> float:
        """The largest value from ``low_k`` to ``high_k``: at a point of the table or an end."""
        inside = (self.temperature_k > low_k) & (self.temperature_k < high_k)
        ends = self.at(np.array([low_k, high_k]))
        return float(np.max(np.concatenate([ends, self.conductivity_w_per_m_k[inside]])))


@dataclass(frozen=True, eq=False)
class OuterFaces:
    """Outer faces with one direction, one temperature and one resistance.

    Attributes:
        cells: flat index of the cell of each face; no cell occurs twice.
        axis: the axis the faces are normal to.
        temperature_k: temperature behind the faces.
        resistance_m2_k_per_w: resistance between the faces and that temperature.
    """

    cells: IndexArray
    axis: int
    temperature_k: float
    resistance_m2_k_per_w: float


@dataclass(frozen=True, eq=False)
class ConductionProblem:
    """Everything an update step needs (module docstring).

    Attributes:
        material_ids: the material ID of each cell, ``uint8``, shape ``(nx, ny, nz)``; 0 is
            outside the domain.
        spacing_m: cell widths along x, y and z.
        enthalpy_tables: the enthalpy curve of each material ID that occurs.
        conductivity_tables: the conductivity of each material ID that occurs.
        contact_resistance_m2_k_per_w: symmetric matrix over pairs of material IDs; infinite
            for ID 0.
        outer_faces: the outer faces that let heat pass.
        temperature_range_k: lowest and highest initial and outer temperature.
        contact_area: the factors of the contact conductance (module docstring); ``None`` stands
            for 1 on every face.
        metal_contents: how much metal the metal cells hold, in cell volumes
            (:mod:`mrfoundry.mesh.metal_contents`); ``None`` stands for full cells. The enthalpy
            stays that of a unit volume of metal, so a cell with the content ``c`` needs ``c`` times
            the heat of a full one, and its step limit is ``c`` times as long.
    """

    material_ids: NDArray[np.uint8]
    spacing_m: tuple[float, float, float]
    enthalpy_tables: Mapping[int, EnthalpyTable]
    conductivity_tables: Mapping[int, ConductivityTable]
    contact_resistance_m2_k_per_w: FloatArray
    outer_faces: tuple[OuterFaces, ...]
    temperature_range_k: tuple[float, float]
    contact_area: ContactAreaFactors | None = None
    metal_contents: MetalContents | None = None

    def __post_init__(self) -> None:
        if self.metal_contents is not None and self.metal_contents.shape != self.shape:
            raise ValueError(
                f"the metal contents are for a grid of {self.metal_contents.shape} cells, but the "
                f"material IDs have {self.shape}"
            )
        if self.contact_area is not None and self.contact_area.shape != self.shape:
            raise ValueError(
                f"the contact area factors are for a grid of {self.contact_area.shape} cells, but "
                f"the material IDs have {self.shape}"
            )

    @property
    def shape(self) -> tuple[int, int, int]:
        """Number of cells along x, y and z."""
        nx, ny, nz = self.material_ids.shape
        return nx, ny, nz

    @property
    def cell_volume_m3(self) -> float:
        """Volume of one cell."""
        dx, dy, dz = self.spacing_m
        return dx * dy * dz

    def volume_of_m3(self, cells: NDArray[np.integer]) -> float:
        """Volume of the material in the cells with these flat indices.

        A volume of metal counts the contents of its cells; a number of cells counts voxels.
        """
        count: float = cells.size
        if self.metal_contents is not None:
            above_one = self.metal_contents.at(cells)
            above_one -= 1.0  # in place: a run calls this at the peak of its memory
            count += float(np.sum(above_one))
        return count * self.cell_volume_m3

    def face_area_m2(self, axis: int) -> float:
        """Area of a cell face normal to ``axis``."""
        return self.cell_volume_m3 / self.spacing_m[axis]

    @cached_property
    def cells_of(self) -> Mapping[int, IndexArray]:
        """Flat indices of the cells of each material ID, without ID 0."""
        flat = self.material_ids.reshape(-1)
        return {number: np.flatnonzero(flat == number) for number in sorted(self.enthalpy_tables)}

    def contact_resistances_m2_k_per_w(self, axis: int) -> FloatArray:
        """Contact resistance of every face between two cells along ``axis``.

        Not kept here: only a step that wants the array should hold its memory.
        """
        ids = self.material_ids
        result: FloatArray = self.contact_resistance_m2_k_per_w[
            ids[lower_cells(axis)], ids[upper_cells(axis)]
        ]
        cells, resistances = self.reduced_contacts(axis)
        result[np.unravel_index(cells, self.shape)] = resistances
        return result

    def reduced_contacts(self, axis: int) -> tuple[NDArray[np.int64], FloatArray]:
        """The faces along ``axis`` with a contact area factor below 1: flat index of the cell on
        their lower side, ascending, and their contact resistance."""
        if self.contact_area is None:
            return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float64)
        cells, factors = self.contact_area.cells[axis], self.contact_area.factors[axis]
        stride = (self.shape[1] * self.shape[2], self.shape[2], 1)[axis]
        ids = self.material_ids.reshape(-1)
        full = self.contact_resistance_m2_k_per_w[ids[cells], ids[cells + stride]]
        return cells, full / factors

    def per_cell(self, value: Callable[[int, IndexArray], FloatArray | float]) -> FloatArray:
        """An array over all cells from ``value(material ID, flat indices of its cells)``.

        Cells outside the domain get zero.
        """
        field = np.zeros(self.shape, dtype=np.float64)
        flat = field.reshape(-1)
        for number, cells in self.cells_of.items():
            flat[cells] = value(number, cells)
        return field

    def temperature_k(self, enthalpy_j_per_m3: FloatArray) -> FloatArray:
        """Temperature of each cell; zero outside the domain."""
        flat = enthalpy_j_per_m3.reshape(-1)
        return self.per_cell(
            lambda number, cells: self.enthalpy_tables[number].temperature_k(flat[cells])
        )

    def temperature_of_block_k(
        self, block: tuple[slice, slice, slice], enthalpy_j_per_m3: FloatArray
    ) -> FloatArray:
        """The same for a block of cells alone, from the enthalpy of these cells."""
        ids = self.material_ids[block]
        result = np.zeros(ids.shape, dtype=np.float64)
        for number, table in self.enthalpy_tables.items():
            cells = ids == number
            result[cells] = table.temperature_k(enthalpy_j_per_m3[cells])
        return result

    def conductivity_w_per_m_k(self, temperature_k: FloatArray) -> FloatArray:
        """Conductivity of each cell; zero outside the domain."""
        flat = temperature_k.reshape(-1)
        return self.per_cell(lambda number, cells: self.conductivity_tables[number].at(flat[cells]))

    def inner_conductances_w_per_k(
        self, conductivity_w_per_m_k: FloatArray, axis: int, contact_m2_k_per_w: FloatArray
    ) -> FloatArray:
        """Conductance of every face between two cells along ``axis``.

        ``contact_m2_k_per_w`` is what :meth:`contact_resistances_m2_k_per_w` gives for the axis.
        """
        half = self._half_cell_resistance(conductivity_w_per_m_k, axis)
        total = half[lower_cells(axis)] + contact_m2_k_per_w + half[upper_cells(axis)]
        return self.face_area_m2(axis) / total

    def outer_conductances_w_per_k(self, conductivity_w_per_m_k: FloatArray) -> list[FloatArray]:
        """Conductance of the faces of every entry of :attr:`outer_faces`."""
        flat = conductivity_w_per_m_k.reshape(-1)
        return [
            self.face_area_m2(faces.axis)
            / (self.spacing_m[faces.axis] / (2.0 * flat[faces.cells]) + faces.resistance_m2_k_per_w)
            for faces in self.outer_faces
        ]

    def _half_cell_resistance(self, conductivity: FloatArray, axis: int) -> FloatArray:
        """``d / k`` of each cell; zero outside the domain, where the contact blocks the heat."""
        resistance = np.zeros(self.shape, dtype=np.float64)
        inside = self.material_ids != 0
        np.divide(self.spacing_m[axis] / 2.0, conductivity, out=resistance, where=inside)
        return resistance


@dataclass(frozen=True)
class StepLimit:
    """The largest stable time step of a problem.

    Attributes:
        time_step_s: the limit; infinite when no heat can flow at all.
        material_id: material ID of the cell that sets it (the first one), or ``None``.
    """

    time_step_s: float
    material_id: int | None


def step_limit(problem: ConductionProblem) -> StepLimit:
    """The step limit of ``problem`` (module docstring, "Step limit")."""
    shortest = StepLimit(float("inf"), None)
    for begin, limits_s in step_limits_by_planes(problem):
        own_s = limits_s.reshape(-1)
        cell = int(np.argmin(own_s))
        if own_s[cell] < shortest.time_step_s:
            ids = problem.material_ids[begin : begin + len(limits_s)].reshape(-1)
            shortest = StepLimit(float(own_s[cell]), int(ids[cell]))
    return shortest


def step_limits_by_planes(problem: ConductionProblem) -> Iterator[tuple[int, FloatArray]]:
    """The longest step that each cell allows, for a few planes along x at a time.

    The arrays behind it would take more memory for the whole grid than the time steps do.

    Yields:
        The index of the first of the planes, and the limits of their cells: infinite where no heat
        can flow and outside the domain.
    """
    planes, height, depth = problem.shape
    at_once = max(1, _LIMIT_BLOCK_CELLS // (height * depth))
    for begin in range(0, planes, at_once):
        end = min(begin + at_once, planes)
        # With the planes next to them, whose cells take part in the conductances.
        first, last = max(begin - 1, 0), min(end + 1, planes)
        limits_s = _cell_step_limits_s(_planes_of(problem, first, last))
        yield begin, limits_s[begin - first : end - first]


_LIMIT_BLOCK_CELLS: Final = 250_000
"""Cells that :func:`step_limits_by_planes` works on at a time, as far as whole planes allow. A
software parameter: it changes the memory and no bit of the result."""


def _planes_of(problem: ConductionProblem, begin: int, end: int) -> ConductionProblem:
    """The problem of the planes from ``begin`` to ``end`` - 1 along x; no heat passes the cuts."""
    if (begin, end) == (0, problem.shape[0]):
        return problem
    plane = problem.shape[1] * problem.shape[2]
    low, high = begin * plane, end * plane
    faces = []
    for group in problem.outer_faces:
        cells = group.cells[(group.cells >= low) & (group.cells < high)]
        faces.append(replace(group, cells=cells - low))
    contact_area, contents = problem.contact_area, problem.metal_contents
    return replace(
        problem,
        material_ids=problem.material_ids[begin:end],
        outer_faces=tuple(faces),
        contact_area=None if contact_area is None else contact_area.of_planes(begin, end),
        metal_contents=None if contents is None else contents.of_planes(begin, end),
    )


def _cell_step_limits_s(problem: ConductionProblem) -> FloatArray:
    """The longest step of each cell; infinite where no heat can flow."""
    low_k, high_k = problem.temperature_range_k
    capacity = problem.per_cell(
        lambda number, _: problem.enthalpy_tables[number].minimum_heat_capacity_j_per_m3_k(
            low_k, high_k
        )
    )
    conductivity = problem.per_cell(
        lambda number, _: problem.conductivity_tables[number].maximum_w_per_m_k(low_k, high_k)
    )
    total = np.zeros(problem.shape, dtype=np.float64)
    for axis in AXES:
        conductance = problem.inner_conductances_w_per_k(
            conductivity, axis, problem.contact_resistances_m2_k_per_w(axis)
        )
        total[lower_cells(axis)] += conductance
        total[upper_cells(axis)] += conductance
    flat = total.reshape(-1)
    for faces, conductance in zip(
        problem.outer_faces, problem.outer_conductances_w_per_k(conductivity), strict=True
    ):
        flat[faces.cells] += conductance
    if problem.metal_contents is not None:
        capacity.reshape(-1)[problem.metal_contents.cells] *= problem.metal_contents.contents
    limits_s = np.full(problem.shape, np.inf)
    np.divide(problem.cell_volume_m3 * capacity, total, out=limits_s, where=total > 0.0)
    return limits_s


def lower_cells(axis: int) -> tuple[slice, ...]:
    """The cells on the lower side of the faces normal to ``axis``."""
    return tuple(slice(None, -1) if a == axis else slice(None) for a in AXES)


def upper_cells(axis: int) -> tuple[slice, ...]:
    """The cells on the upper side of the faces normal to ``axis``."""
    return tuple(slice(1, None) if a == axis else slice(None) for a in AXES)
