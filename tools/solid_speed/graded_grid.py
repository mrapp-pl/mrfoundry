"""Prototype (a): cells that grow away from the casting, in blocks of 2x2x2, 4x4x4 and so on.

The grid
--------

The grid of the material domain is cut into cells of several sizes. A cell of LEVEL ``l`` is a cube
of ``2**l`` base cells per edge that starts at a multiple of ``2**l`` (a leaf of an octree). Metal,
chill and sleeve always keep the cells of the domain. Sand keeps ``layers[0]`` base cells next to
them, then ``layers[1]`` cells of level 1, and so on; everything beyond is of the last level. The
distance counts along edges and corners too, so two touching sand cells never differ by more than
one level. With ``refine = p`` the base cells are ``2**p`` times smaller than those of the domain:
the sand near the contact is then FINER than the metal, whose cells have the level ``p``. The shape
of the casting stays that of the domain.

The scheme
----------

It is that of ``mrfoundry.solid.conduction``, written for faces between cells of any two sizes. A
face is as large as the smaller of its two cells. The heat through it is computed once::

    q = A / (d_a / k_a + R + d_b / k_b) * (T_b - T_a)        d: half the width of each cell

One cell gets ``+q``, the other ``-q``.

* **Conserved:** the heat, for any grid, step and conductivity, because each ``q`` cancels in the
  sum over all cells. Without coarse cells the numbers are those of ``NativeUpdateStep`` bit by bit.
* **Bounded:** every coefficient is positive, so the proof of the maximum principle in
  ``docs/theory/solidification-solver.md`` holds word by word, with ``V``, ``C`` and ``S`` of each
  cell. :meth:`GradedGrid.step_limits_s` gives the limit of every cell. A coarse cell allows a step
  4 times as long per level; metal, whose cells and neighbors do not change, limits the step as
  before.

The error at a face between two levels
--------------------------------------

Let the small cell have the width ``h`` and the large one ``2 h``, and take constant ``k``. The
center of the large cell lies ``h / 2`` beside the normal through the center of the small one, in
both directions of the face. With the gradient ``(g_n, g_1, g_2)`` the formula gives, over ``k``::

    g_n  +-  g_1 / 3  +-  g_2 / 3  +  O(h) * second derivatives

* The second and third part come from the shift ``h / 2`` over the distance ``3 h / 2``. **They do
  not become smaller with h**: the flux through one small face is inconsistent, of order 0. Their
  signs are opposite on the four small faces of a large one, so the large cell gets the right heat
  to first order, and heat is only moved around among the four small cells. Those change by about
  ``h * g_1``, a pattern that dies away over a distance of about ``h``. It also changes the heat
  that flows ALONG the face, by a share of order 1 in a layer of the width ``h``. Seen from afar
  that is a source of the size ``h`` times the second derivatives along the face: an error of FIRST
  order everywhere.
* The part ``O(h)`` is there because the face is not in the middle between the centers. A jump of
  the error by ``O(h**2)`` across this one face cancels it, so it stays of second order, as in the
  graded shells of ``tools/radial_solidification.py``.

``graded_study.py interface`` measures both: with an oblique gradient at all faces the error falls
with the first order, near the face and in the mean, where the uniform grid has the second. Around
a casting the gradient is nearly normal to the contact, so ``g_1`` is small; the runs show how
much is left.

A flux with the tangential gradient added would be consistent, but it has negative coefficients: the
maximum principle would be lost or need a limiter. It is not used.
"""

from __future__ import annotations

import ctypes
import hashlib
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import maximum_filter1d
from scipy.sparse import csr_array

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import ConductionProblem, ThermalState, Thermocouple
from mrfoundry.solid.probes import locate_probe

type FloatArray = NDArray[np.float64]
type IntArray = NDArray[Any]
type BoolArray = NDArray[np.bool_]

SOURCE = Path(__file__).with_name("graded_step.cpp")
FLAGS = ("-O3", "-std=c++20", "-ffp-contract=off", "-pthread", "-shared", "-fPIC")
LONGEST_RUN = 256  # kBuffer in graded_step.cpp
CHUNK_BASE_CELLS = 8

RUN = np.dtype(
    [
        ("lower", "i4"),
        ("upper", "i4"),
        ("count", "i4"),
        ("kind", "u2"),
        ("phase", "u1"),
        ("flags", "u1"),
    ]
)
KIND = np.dtype([("area", "f8"), ("path", "f8"), ("contact", "f8")])
SEGMENT = np.dtype([("begin", "i8"), ("count", "i4"), ("level", "i2"), ("material", "i2")])
OUTER = np.dtype(
    [
        ("cell", "i8"),
        ("area", "f8"),
        ("path", "f8"),
        ("temperature", "f8"),
        ("resistance", "f8"),
    ]
)
WRITE_LOWER, WRITE_UPPER, LOWER_COARSE, UPPER_COARSE = 1, 2, 4, 8


@dataclass(frozen=True)
class Grading:
    """Layers of cells kept at each level next to the casting; the last level has no limit.

    ``Grading((4, 2))`` keeps 4 layers of base cells, 2 of level 1, and the rest is of level 2.
    ``Grading(())`` is the uniform grid. See the module docstring for ``refine``.
    """

    layers: tuple[int, ...]
    refine: int = 0

    def __post_init__(self) -> None:
        if any(count < 1 for count in self.layers) or not 0 <= self.refine <= len(self.layers):
            raise ValueError(f"not a grading: {self}")


def _near(cells: BoolArray, distance: int) -> BoolArray:
    """Cells within ``distance`` cells of a marked one, along axes, edges and corners."""
    near = cells.view(np.uint8)
    for axis in range(3):
        near = maximum_filter1d(near, 2 * distance + 1, axis=axis, mode="constant")
    return near.view(np.bool_)


def _halved(cells: BoolArray) -> BoolArray:
    """For each block of 2x2x2 whether all its cells are marked; none in an incomplete block."""
    nx, ny, nz = (n // 2 for n in cells.shape)
    inner = cells[: 2 * nx, : 2 * ny, : 2 * nz]
    whole = np.ones((nx, ny, nz), dtype=np.bool_)
    for i in range(8):
        whole &= inner[i >> 2 :: 2, (i >> 1) & 1 :: 2, i & 1 :: 2]
    return np.pad(whole, [(0, n % 2) for n in cells.shape])


def whole_blocks(is_sand: BoolArray, grading: Grading) -> list[BoolArray]:
    """For each level the blocks of that size that are one cell, or a part of a larger one.

    ``is_sand`` is on the base cells. An incomplete block at the upper end of an axis stays fine.
    """
    active = [np.ones(is_sand.shape, dtype=np.bool_)]
    sand = is_sand
    for level, layers in enumerate(grading.layers):
        held = _near(~sand | ~active[-1], layers)
        if level < grading.refine:
            held &= sand
        merged = _halved(active[-1] & ~held)
        # Blocks of sand only: a block with metal is held unless all of it is metal.
        sand = _halved(sand)
        active.append(merged)
    return active


def count_cells(is_sand: BoolArray, grading: Grading) -> list[int]:
    """The number of cells of each level."""
    counts = [int(np.count_nonzero(blocks)) for blocks in whole_blocks(is_sand, grading)]
    return [n - 8 * m for n, m in zip(counts, [*counts[1:], 0], strict=True)]


def _compiled() -> Any:
    text = SOURCE.read_bytes()
    folder = Path(tempfile.gettempdir()) / "mrf_solid_speed"
    folder.mkdir(exist_ok=True)
    library = folder / f"graded_step_{hashlib.sha256(text).hexdigest()[:12]}.so"
    if not library.exists():
        partial = library.with_suffix(f".{id(text)}.tmp")
        subprocess.run(["g++", *FLAGS, str(SOURCE), "-o", str(partial)], check=True)
        partial.replace(library)
    advance = ctypes.CDLL(str(library)).graded_advance
    advance.restype = ctypes.c_double
    advance.argtypes = [
        ctypes.c_void_p,
        ctypes.c_double,
        ctypes.c_int64,
        ctypes.c_int64,
        ctypes.POINTER(ctypes.c_double),
    ]
    return advance


@dataclass(eq=False)
class _Faces:
    """Faces with one axis, their cells and what decides the kind of a run."""

    lower: IntArray
    upper: IntArray
    fine: IntArray  # the smaller cell, or the lower one
    phase: IntArray
    shift: IntArray
    level: IntArray  # of the smaller cell
    contact: FloatArray
    flags: IntArray


class GradedGrid:
    """The cells, their faces and their state; :meth:`advance` takes steps in place."""

    def __init__(
        self, problem: ConductionProblem, sand_ids: Sequence[int], grading: Grading
    ) -> None:
        self.problem, self.grading = problem, grading
        if np.count_nonzero(np.isin(sand_ids, sorted(problem.enthalpy_tables))) > 1:
            raise ValueError("two sands: blocks across their border are not checked for")
        p = grading.refine
        ids = problem.material_ids
        for axis in range(3 if p else 0):
            ids = np.repeat(ids, 1 << p, axis=axis)
        self.base_ids = ids
        dx, dy, dz = (width / (1 << p) for width in problem.spacing_m)
        self.base_spacing_m = (dx, dy, dz)
        blocks = whole_blocks(np.isin(ids, sand_ids), grading)
        self.levels = len(blocks)

        cell_of = np.full(ids.shape, -1, dtype=np.int32)
        corners, levels = [], []
        first = 0
        for level, active in enumerate(blocks):
            leaf = active.copy()
            if level + 1 < self.levels:
                merged = blocks[level + 1]
                for axis in range(3):
                    merged = np.repeat(merged, 2, axis=axis)
                leaf &= ~merged[tuple(slice(n) for n in leaf.shape)]
            leaf &= ids[:: 1 << level, :: 1 << level, :: 1 << level] != 0
            at = np.stack(np.nonzero(leaf), axis=1).astype(np.int32) << level
            numbers = np.arange(first, first + len(at), dtype=np.int32)
            for i in range(1 << level):
                for j in range(1 << level):
                    for k in range(1 << level):
                        cell_of[at[:, 0] + i, at[:, 1] + j, at[:, 2] + k] = numbers
            corners.append(at)
            levels.append(np.full(len(at), level, dtype=np.int8))
            first += len(at)
        del blocks
        self.cell_of = cell_of
        self.corner = np.concatenate(corners)
        self.level = np.concatenate(levels)
        self.cells = first
        self.cells_per_level = [len(at) for at in corners]
        self.material = ids[tuple(self.corner.T)]
        scale = 2.0 ** np.arange(self.levels)
        self.half_width_m = dx * scale / 2.0
        self.volume_m3 = dx * dy * dz * scale**3
        self.chunk_width = max(CHUNK_BASE_CELLS, 1 << (self.levels - 1))
        self.chunks = -(-ids.shape[0] // self.chunk_width)
        self.chunk = self.corner[:, 0] // self.chunk_width

        self._make_runs()
        self._make_outer()
        self._make_segments()
        self.enthalpy_j_per_m3 = np.zeros(self.cells)
        self.temperature_k = np.zeros(self.cells)
        self._path = np.zeros(self.cells)
        self._rate = np.zeros(self.cells)
        self._advance = _compiled()
        self._struct = self._make_struct()
        self.wall_s = 0.0

    # ---- the lists -------------------------------------------------------------------------

    def _faces(self, axis: int) -> _Faces:
        """Every face normal to ``axis`` once, as a face of its smaller cell."""
        size = (1 << self.level.astype(np.int32)).astype(np.int32)
        parts = []
        for upwards in (True, False):
            at = self.corner.copy()
            at[:, axis] += size if upwards else -1
            inside = (at[:, axis] >= 0) & (at[:, axis] < self.base_ids.shape[axis])
            mine = np.flatnonzero(inside).astype(np.int32)
            other = self.cell_of[tuple(at[mine].T)]
            jump = self.level[other] - self.level[mine]
            keep = (other >= 0) & ((jump >= 0) if upwards else (jump > 0))
            mine, other, jump = mine[keep], other[keep], jump[keep]
            row = self.corner[mine, 2] >> self.level[mine]
            coarse = UPPER_COARSE if upwards else LOWER_COARSE
            parts.append(
                (
                    mine if upwards else other,
                    other if upwards else mine,
                    mine,
                    row & ((1 << jump.astype(np.int32)) - 1),
                    jump,
                    self.level[mine],
                    self.problem.contact_resistance_m2_k_per_w[
                        self.material[mine], self.material[other]
                    ],
                    np.where(jump > 0, coarse | (jump.astype(np.int32) << 4), 0),
                )
            )
        joined = _Faces(*(np.concatenate(pair) for pair in zip(*parts, strict=True)))
        open_to_heat = np.isfinite(joined.contact)
        if not np.all(open_to_heat):
            joined = _Faces(*(values[open_to_heat] for values in joined.__dict__.values()))
        return joined

    def _make_runs(self) -> None:
        kinds: list[tuple[float, float, float]] = []
        tables, chunks, order = [], [], []
        self._limit_sum = np.zeros(self.cells)
        top = self._highest_conductivity()
        self.faces = 0
        for axis in range(3):
            faces = self._faces(axis)
            self.faces += faces.lower.size
            base_area = self.volume_m3[0] / self.base_spacing_m[axis]
            stretch = self.base_spacing_m[axis] / self.base_spacing_m[0]
            half = stretch * self.half_width_m[self.level] / top
            conductance = (base_area * 4.0**faces.level) / (
                half[faces.lower] + faces.contact + half[faces.upper]
            )
            for side in (faces.lower, faces.upper):
                self._limit_sum += np.bincount(side, conductance, self.cells)

            keys = np.stack([faces.level.astype(np.float64), faces.contact], axis=1)
            unique, kind = np.unique(keys, axis=0, return_inverse=True)
            kind = kind.reshape(-1) + len(kinds)
            kinds += [(base_area * 4.0**level, stretch, contact) for level, contact in unique]
            coarse_step = np.where(
                faces.flags & LOWER_COARSE, np.diff(faces.lower, prepend=-9), 0
            ) + np.where(faces.flags & UPPER_COARSE, np.diff(faces.upper, prepend=-9), 0)
            same = np.ones(faces.lower.size, dtype=np.bool_)
            for values in (kind, faces.flags, self.chunk[faces.lower], self.chunk[faces.upper]):
                same &= np.diff(values, prepend=-1) == 0
            same &= np.diff(faces.fine, prepend=-9) == 1
            mixed = faces.shift > 0
            same &= mixed | (np.diff(faces.upper, prepend=-9) == 1)
            next_phase = (np.roll(faces.phase, 1) + 1) & ((1 << faces.shift.astype(np.int32)) - 1)
            same &= ~mixed | (
                (faces.phase == next_phase) & (coarse_step == (faces.phase == 0).astype(np.int32))
            )
            starts = np.flatnonzero(~same)
            counts = np.diff(np.append(starts, same.size))
            # Cut long runs to the buffer of the C++ code.
            pieces = -(-counts // LONGEST_RUN)
            inner = np.arange(pieces.sum()) - np.repeat(np.cumsum(pieces) - pieces, pieces)
            counts = np.minimum(np.repeat(counts, pieces) - inner * LONGEST_RUN, LONGEST_RUN)
            starts = np.repeat(starts, pieces) + inner * LONGEST_RUN
            runs = np.zeros(starts.size, dtype=RUN)
            for name in ("lower", "upper", "phase", "flags"):
                runs[name] = getattr(faces, name)[starts]
            runs["count"], runs["kind"] = counts, kind[starts]
            low, high = self.chunk[runs["lower"]], self.chunk[runs["upper"]]
            for chunk, write in ((low, WRITE_LOWER), (high, WRITE_UPPER)):
                crossing = low != high
                mine = runs[crossing].copy()
                mine["flags"] |= write
                tables.append(mine)
                chunks.append(chunk[crossing])
                order.append(np.full(mine.size, axis))
            own = runs[low == high].copy()
            own["flags"] |= WRITE_LOWER | WRITE_UPPER
            tables.append(own)
            chunks.append(low[low == high])
            order.append(np.full(own.size, axis))
        joined, chunk, axes = (np.concatenate(part) for part in (tables, chunks, order))
        # Falling numbers: a cell then adds up its faces in the order of NumpyUpdateStep.
        index = np.lexsort((-joined["lower"].astype(np.int64), axes, chunk))
        self.runs = joined[index]
        self.chunk_run = np.searchsorted(chunk[index], np.arange(self.chunks + 1)).astype(np.int64)
        self.kinds = np.array(kinds, dtype=KIND)

    def _make_outer(self) -> None:
        """The outer faces of the problem on the cells of this grid."""
        p = self.grading.refine
        rows, top = [], self._highest_conductivity()
        for faces in self.problem.outer_faces:
            axis = faces.axis
            at = np.stack(np.unravel_index(faces.cells, self.problem.shape), axis=1) << p
            across = [a for a in range(3) if a != axis]
            if p:
                last = self.base_ids.shape[axis] - (1 << p)
                whole = self.level[self.cell_of[tuple(at.T)]] >= p
                if not np.all(whole | (at[:, axis] == 0) | (at[:, axis] == last)):
                    raise ValueError("an outer face inside the grid on refined sand")
                at[at[:, axis] == last, axis] += (1 << p) - 1
                i, j = np.meshgrid(np.arange(1 << p), np.arange(1 << p), indexing="ij")
                at = np.repeat(at, i.size, axis=0)
                at[:, across[0]] += np.tile(i.ravel(), len(faces.cells))
                at[:, across[1]] += np.tile(j.ravel(), len(faces.cells))
            cells, base_faces = np.unique(self.cell_of[tuple(at.T)], return_counts=True)
            new = np.zeros(cells.size, dtype=OUTER)
            new["cell"] = cells
            new["area"] = base_faces * (self.volume_m3[0] / self.base_spacing_m[axis])
            new["path"] = self.base_spacing_m[axis] / self.base_spacing_m[0]
            new["temperature"] = faces.temperature_k
            new["resistance"] = faces.resistance_m2_k_per_w
            rows.append(new)
            half = new["path"] * self.half_width_m[self.level[cells]] / top[cells]
            self._limit_sum[cells] += new["area"] / (half + new["resistance"])
        joined = np.concatenate([np.zeros(0, dtype=OUTER), *rows])
        chunk = self.chunk[joined["cell"]]
        index = np.argsort(chunk, kind="stable")
        self.outer = joined[index]
        self.chunk_outer = np.searchsorted(chunk[index], np.arange(self.chunks + 1)).astype("i8")

    def _make_segments(self) -> None:
        change = np.zeros(self.cells, dtype=np.bool_)
        change[0] = True
        for values in (self.level, self.material, self.chunk):
            change[1:] |= values[1:] != values[:-1]
        starts = np.flatnonzero(change)
        segments = np.zeros(starts.size, dtype=SEGMENT)
        segments["begin"] = starts
        segments["count"] = np.diff(np.append(starts, self.cells))
        segments["level"] = self.level[starts]
        self.materials = sorted(self.problem.enthalpy_tables)
        segments["material"] = np.searchsorted(self.materials, self.material[starts])
        chunk = self.chunk[starts]
        index = np.argsort(chunk, kind="stable")
        self.segments = segments[index]
        self.chunk_segment = np.searchsorted(chunk[index], np.arange(self.chunks + 1)).astype("i8")

    def _make_struct(self) -> Any:
        """The Grid of the C++ code: one number and 14 pointers, in its order."""
        problem = self.problem
        curves = np.zeros((len(self.materials), 8), dtype=np.int64)
        self._kept: list[Any] = [curves]
        for row, number in zip(curves, self.materials, strict=True):
            heat, conducts = problem.enthalpy_tables[number], problem.conductivity_tables[number]
            first = [
                heat.node_temperature_k,
                heat.node_enthalpy_j_per_m3,
                heat._linear_j_per_m3,
                heat._quadratic_j_per_m3,
            ]
            second = [conducts.temperature_k, conducts.conductivity_w_per_m_k]
            arrays = [np.ascontiguousarray(a, dtype=np.float64) for a in (*first, *second)]
            self._kept += arrays
            row[0], row[5] = arrays[0].size, arrays[4].size
            row[1:5] = [a.ctypes.data for a in arrays[:4]]
            row[6:8] = [a.ctypes.data for a in arrays[4:]]
        pointers = (
            self.chunk_run,
            self.chunk_segment,
            self.chunk_outer,
            self.runs,
            self.kinds,
            self.segments,
            self.outer,
            curves,
            self.half_width_m,
            self.volume_m3,
            self.enthalpy_j_per_m3,
            self.temperature_k,
            self._path,
            self._rate,
        )
        return np.array([self.chunks, *(a.ctypes.data for a in pointers)], dtype=np.int64)

    # ---- what it knows ---------------------------------------------------------------------

    def _per_material(self, value: Callable[[int], float]) -> FloatArray:
        by_id = np.zeros(256)
        for number in self.problem.enthalpy_tables:
            by_id[number] = value(number)
        return np.asarray(by_id[self.material])

    def _highest_conductivity(self) -> FloatArray:
        span = self.problem.temperature_range_k
        tables = self.problem.conductivity_tables
        return self._per_material(lambda number: tables[number].maximum_w_per_m_k(*span))

    def step_limits_s(self) -> FloatArray:
        """The step limit of every cell on its own: ``V C / S``."""
        span = self.problem.temperature_range_k
        tables = self.problem.enthalpy_tables
        capacity = self._per_material(lambda n: tables[n].minimum_heat_capacity_j_per_m3_k(*span))
        with np.errstate(divide="ignore"):
            return np.asarray(self.volume_m3[self.level] * capacity / self._limit_sum)

    def memory_bytes(self) -> dict[str, int]:
        """What a run on this grid has to hold: the state, the work arrays and the lists."""
        lists = (self.runs, self.segments, self.outer, self.chunk_run, self.chunk_segment)
        return {
            "state": self.enthalpy_j_per_m3.nbytes + self.temperature_k.nbytes,
            "work": self._path.nbytes + self._rate.nbytes,
            "lists": sum(a.nbytes for a in lists),
        }

    def heat_j(self) -> float:
        """The enthalpy times the volume, over all cells."""
        return float(np.sum(self.enthalpy_j_per_m3 * self.volume_m3[self.level]))

    def to_domain(self) -> csr_array:
        """Matrix that gives the mean of each cell of the domain from the cells of this grid."""
        n = 1 << self.grading.refine
        shape = self.problem.shape
        numbers = self.cell_of.reshape(shape[0], n, shape[1], n, shape[2], n)
        rows = numbers.transpose(0, 2, 4, 1, 3, 5).reshape(-1)
        inside = rows >= 0
        ends = np.concatenate([[0], np.cumsum(inside.reshape(-1, n**3).sum(axis=1))])
        size = (int(np.prod(shape)), self.cells)
        matrix = csr_array((np.full(rows[inside].size, 1.0 / n**3), rows[inside], ends), shape=size)
        matrix.sum_duplicates()
        return matrix

    def probe_weights(
        self, domain: MaterialDomain, at: Thermocouple
    ) -> tuple[IntArray, FloatArray]:
        """Cells and weights of the temperature at a point.

        As the thermocouple of the solver on the base cells, where a base cell inside a larger one
        gets its temperature from the gradient there, not simply the value of the larger one.
        """
        base = MaterialDomain(
            self.base_ids,
            domain.origin_m,
            self.base_spacing_m,
            domain.table,
        )
        probe = locate_probe(at, base)
        weights: dict[int, float] = {}
        for flat, weight in zip(probe._cells, probe._weights, strict=True):
            position = np.array(np.unravel_index(int(flat), base.shape))
            for cell, share in self._value_at(position).items():
                weights[cell] = weights.get(cell, 0.0) + float(weight) * share
        return np.array(list(weights), dtype=np.int64), np.array(list(weights.values()))

    def _value_at(self, position: IntArray) -> dict[int, float]:
        cell = int(self.cell_of[tuple(position)])
        size = 1 << int(self.level[cell])
        found = {cell: 1.0}
        for axis in range(3 if size > 1 else 0):
            offset = float(position[axis] - self.corner[cell, axis]) - (size - 1) / 2.0
            sides = []
            for step in (-1, size):
                at = np.stack(np.meshgrid(*[np.arange(size)] * 3, indexing="ij"), -1)
                at = self.corner[cell] + at.reshape(-1, 3)[at.reshape(-1, 3)[:, axis] == 0]
                at[:, axis] += step
                if not 0 <= at[0, axis] < self.base_ids.shape[axis]:
                    continue
                cells, counts = np.unique(self.cell_of[tuple(at.T)], return_counts=True)
                if np.any(cells < 0) or np.any(self.material[cells] != self.material[cell]):
                    continue
                width = float(np.mean(1 << self.level[cells].astype(np.int32)))
                distance = (size + width) / 2.0 * (1 if step > 0 else -1)
                sides.append((distance, dict(zip(cells, counts / counts.sum(), strict=True))))
            if len(sides) == 1:
                sides.append((0.0, {cell: 1.0}))
            if len(sides) < 2:
                continue
            (low, below), (high, above) = sides
            for values, sign in ((above, 1.0), (below, -1.0)):
                for other, share in values.items():
                    change = sign * offset / (high - low) * share
                    found[int(other)] = found.get(int(other), 0.0) + change
        return found

    # ---- the step --------------------------------------------------------------------------

    def advance(self, time_step_s: float, steps: int = 1, threads: int = 1) -> float:
        """Take steps in place; the heat in J that entered through the outer faces."""
        seconds = ctypes.c_double()
        heat_j = self._advance(
            self._struct.ctypes.data, time_step_s, steps, threads, ctypes.byref(seconds)
        )
        self.wall_s += seconds.value
        if np.isnan(heat_j):
            raise ValueError("an enthalpy left the table of its material")
        return float(heat_j)


class GradedUpdateStep:
    """The graded grid behind the contract of ``UpdateStep``, for the comparison only.

    The state lives in ``grid``. After each step the arrays of the uniform grid are filled from it,
    so that the crossing times and the observers of the solver work unchanged; a real version would
    fill the metal only. ``old`` is used at the first step alone: the steps must follow each other.
    Thermocouples are read on the graded grid, at every step.
    """

    def __init__(
        self,
        problem: ConductionProblem,
        *,
        domain: MaterialDomain,
        sand_ids: Sequence[int],
        grading: Grading,
        thermocouples: Sequence[Thermocouple] = (),
        threads: int = 1,
    ) -> None:
        self.name = f"graded grid prototype {grading.layers} refine {grading.refine}"
        self.grid = GradedGrid(problem, sand_ids, grading)
        self.threads = threads
        self._to_domain = self.grid.to_domain()
        self._probes = {tc.name: self.grid.probe_weights(domain, tc) for tc in thermocouples}
        self.time_s = [0.0]
        self.curves_k: dict[str, list[float]] = {name: [] for name in self._probes}
        self.first_heat_j = self.outer_heat_j = 0.0
        self.range_k = (np.inf, -np.inf)
        self._started = False

    def _read(self) -> None:
        temperature = self.grid.temperature_k
        for name, (cells, weights) in self._probes.items():
            self.curves_k[name].append(float(temperature[cells] @ weights))
        low, high = self.range_k
        self.range_k = (min(low, float(temperature.min())), max(high, float(temperature.max())))

    def advance(self, old: ThermalState, new: ThermalState, time_step_s: float) -> float:
        """See ``mrfoundry.solid.UpdateStep``."""
        grid = self.grid
        if not self._started:
            at = tuple((grid.corner >> grid.grading.refine).T)
            grid.enthalpy_j_per_m3[:] = old.enthalpy_j_per_m3[at]
            grid.temperature_k[:] = old.temperature_k[at]
            self.first_heat_j = grid.heat_j()
            self._started = True
            self._read()
        heat_j = grid.advance(time_step_s, 1, self.threads)
        self.outer_heat_j += heat_j
        shape = new.temperature_k.shape
        new.enthalpy_j_per_m3[...] = (self._to_domain @ grid.enthalpy_j_per_m3).reshape(shape)
        new.temperature_k[...] = (self._to_domain @ grid.temperature_k).reshape(shape)
        self.time_s.append(self.time_s[-1] + time_step_s)
        self._read()
        return heat_j
