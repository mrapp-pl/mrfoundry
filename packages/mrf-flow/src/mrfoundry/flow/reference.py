"""Reference solver for the filling of a mold: slow, plain, for small grids.

It calculates the flow of a liquid of constant density with a free surface, without viscosity and
without surface tension. ``docs/theory/filling-solver.md`` derives every step; the names of the
methods here are the headings there. A faster solver has to agree with this one.

Every array has two layers of solid cells around the grid and is stored flat. ``u[a][c]`` is the
velocity along the axis ``a`` through the low face of the cell ``c``, the face toward ``c - s[a]``.
Within the solver the fill is counted in cells and lengths in voxels where the text says so.
"""

from __future__ import annotations

import math
from itertools import product
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import label
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import splu

from mrfoundry.flow.problem import FillingProblem, FillingState
from mrfoundry.flow.surface_planes import liquid_below_plane, plane_offset

__all__ = ["ReferenceFillingSolver"]

Floats = NDArray[np.float64]
Ints = NDArray[np.intp]
Bools = NDArray[np.bool_]

# Numbers of the scheme. None is a property of a material or of a mold, and none was fitted to a
# measurement. docs/theory/filling-solver.md ("Numbers of the scheme") gives the reason of each.
COURANT_NUMBER = 0.4
"""Share of a cell that may flow through it in one step."""
MAX_TRANSPORT_COURANT_NUMBER = 0.5
"""The transport of the metal is split into shorter steps above this share."""
WAVE_STEP_FACTOR = 0.25
"""Longest step over ``sqrt(voxel / gravity)``, the time scale of the shortest waves."""
SOLVED_FILL = 0.5
"""A cell with more metal than this has a pressure: its center lies in the metal."""
CAPPED_FILL = 0.95
"""Up to this fill, air below a ceiling keeps the pressure 0 in its cell."""
ALMOST_FULL = 1.0 - 1e-5
"""Above this fill a cell needs no surface plane."""
ALMOST_EMPTY = 1e-6
"""Up to this fill a cell gives no plane for the distance to the surface."""
MIN_SURFACE_DISTANCE = 1e-4
"""Smallest distance of a cell center to the surface, in voxels."""
MAX_SURFACE_DISTANCE = 1.5
"""Largest distance between a cell center and a surface in the next cell, in voxels."""
DROP_END_FILL = 1e-2
"""The rear of a free drop with less metal than this moves on as a whole."""
ROUNDING_FILL = 1e-12
"""A fill this close to 0 or 1 is set to 0 or 1; the state reports the sum."""
FULL_REGION_ROOM = 1e-9
"""A region with less room than this share of its cells is full. Larger than what the rounding of
:data:`ROUNDING_FILL` adds up to in a run, or a full region would get one more, tiny step."""
EXTRAPOLATED_LAYERS = 3
"""Layers of faces around the metal that get a velocity. The advection reads two."""
SETTLE_PASSES = 8
"""Largest number of passes that move metal from overfull cells to their neighbors."""

_LAYERS = 2
_SWEEPS = ((0, 1, 2), (2, 1, 0), (1, 2, 0), (0, 2, 1), (2, 0, 1), (1, 0, 2))
_AROUND = tuple(o for o in product((-1, 0, 1), repeat=3) if o != (0, 0, 0))


def _limited(p: Floats, q: Floats) -> Floats:
    """Slope from two differences: their mean, at most twice the smaller, 0 at an extremum."""
    size = np.minimum(2.0 * np.minimum(np.abs(p), np.abs(q)), 0.5 * np.abs(p + q))
    return np.where(p * q > 0.0, np.copysign(size, p), 0.0)


class ReferenceFillingSolver:
    """Fills the mold of ``problem`` step by step."""

    def __init__(self, problem: FillingProblem) -> None:
        self.problem = problem
        self.time_s = 0.0
        self.steps = 0
        self.inflow_cells = 0.0
        self.rounded_cells = 0.0
        self.full_time_s: float | None = None
        """Time at which the last region with an inlet was full, or None."""
        self._last_step_s = 0.0
        self._shape = tuple(n + 2 * _LAYERS for n in problem.open_cells.shape)
        self._s = (self._shape[1] * self._shape[2], self._shape[2], 1)
        self._dx = problem.voxel_size_m
        self._g = problem.gravity_m_per_s2
        self._pull = math.hypot(*self._g)
        places = np.indices(self._shape).reshape(3, -1)
        self._height: Floats = -(np.asarray(self._g) @ places)  # grows against gravity
        self._open = self._padded(problem.open_cells)
        self._inlet = self._padded(problem.inlet_cells)
        self._regions = label(self._open.reshape(self._shape))[0].ravel()
        self._shut = np.zeros(int(self._regions.max()) + 1, bool)  # regions without inflow
        self._fill: Floats = self._padded(problem.initial_fill)
        self._pressure = np.zeros(self._open.size)  # over density, m2/s2
        self._solved = np.zeros(self._open.size, bool)
        self._u = [np.zeros(self._open.size) for _ in range(3)]
        self._set_faces()
        if problem.inlet_stop_time_s <= 0.0:
            self._shut_regions(np.ones_like(self._shut))
        self._extrapolate()

    # ---- results --------------------------------------------------------------------------

    def state(self) -> FillingState:
        """The flow now, as arrays of the grid."""
        wet = self._open & (self._fill > 0.0)
        mean = [0.5 * (self._u[a] + self._at(self._u[a], a, 1)) for a in range(3)]
        cell_m3 = self._dx**3
        return FillingState(
            time_s=self.time_s,
            steps=self.steps,
            fill=self._inner(np.where(self._open, self._fill, 0.0)),
            velocity_m_per_s=np.stack([self._inner(np.where(wet, v, 0.0)) for v in mean], axis=-1),
            pressure_pa=self._inner(self._pressure * self.problem.density_kg_per_m3),
            inflow_m3=self.inflow_cells * cell_m3,
            rounded_volume_m3=self.rounded_cells * cell_m3,
        )

    def advance(self, time_s: float) -> None:
        """Go on to exactly ``time_s``."""
        if not math.isfinite(time_s) or time_s < self.time_s:
            raise ValueError(f"time_s must be from {self.time_s} on and finite, not {time_s}")
        stop = self.problem.inlet_stop_time_s
        while self.time_s < time_s:
            room_s = self._time_until_full()
            if self._inlet_open and self.time_s >= stop:
                self._shut_regions(np.ones_like(self._shut))
                room_s = math.inf
            goal = min(time_s, self.time_s + room_s)
            if self._inlet_open:
                goal = min(goal, stop)
            left = goal - self.time_s
            step = self._step_limit()
            if step >= left:
                step = left
            elif 2.0 * step > left:
                step = 0.5 * left  # two equal steps instead of a long and a tiny one
            self._step(step)
            self.time_s = goal if step == left else self.time_s + step

    # ---- grid -----------------------------------------------------------------------------

    def _padded(self, values: NDArray[Any] | None) -> NDArray[Any]:
        assert values is not None  # set in FillingProblem.__post_init__
        return np.pad(values, _LAYERS).ravel()

    def _inner(self, values: Floats) -> Floats:
        inside = (slice(_LAYERS, -_LAYERS),) * 3
        return values.reshape(self._shape)[inside].copy()

    def _at(self, values: NDArray[Any], axis: int, cells: int) -> NDArray[Any]:
        """The value ``cells`` further along ``axis``. What wraps around ends in solid cells."""
        return np.roll(values, -cells * self._s[axis])

    def _set_faces(self) -> None:
        solid = ~(self._open | self._inlet)
        shut = self._open & self._shut[self._regions]
        self._dynamic = []  # between two open cells: the velocity is calculated
        self._blocked = []  # no flow
        self._feeds = []  # open cells that an inlet feeds through their low and their high face
        for a in range(3):
            low_open, low_inlet = self._at(self._open, a, -1), self._at(self._inlet, a, -1)
            self._dynamic.append(self._open & low_open)
            closed = (shut & low_inlet) | (self._inlet & self._at(shut, a, -1))
            given = (self._inlet | low_inlet) & ~closed
            self._blocked.append(((solid | self._at(solid, a, -1)) & ~given) | closed)
            self._u[a][~self._dynamic[a]] = 0.0
            self._u[a][given] = self.problem.inlet_velocity_m_per_s[a]
            feeding = self._open & ~shut
            self._feeds.append((feeding & low_inlet, feeding & self._at(self._inlet, a, 1)))
        self._inlet_open = any(cells.any() for pair in self._feeds for cells in pair)
        self._fill = np.where(self._open, self._fill, np.where(self._inlet, 1.0, 0.0))
        # A face between an inlet and a solid cell carries the velocity of the metal in the inlet,
        # which only the advection beside it reads. Metal moves through no such face.

    def _shut_regions(self, which: Bools) -> None:
        """Close the inlets of these regions of connected open cells, face by face."""
        self._shut = self._shut | which
        self._set_faces()
        self._extrapolate()

    def _inflow_per_group(self, groups: Ints, count: int) -> Floats:
        """Metal that enters each group of open cells, in cells per second."""
        inflow = np.zeros(count)
        for a in range(3):
            speed = self.problem.inlet_velocity_m_per_s[a] / self._dx
            for cells, sign in zip(self._feeds[a], (1.0, -1.0), strict=True):
                inflow += np.bincount(groups[cells], minlength=count) * sign * speed
        return inflow

    # ---- length of a step -----------------------------------------------------------------

    def _throughflow_m_per_s(self) -> float:
        """The largest sum of the speeds into or out of a cell that holds or may get metal."""
        into, out = np.zeros(self._open.size), np.zeros(self._open.size)
        for a in range(3):
            low, high = self._u[a], self._at(self._u[a], a, 1)
            into += np.maximum(low, 0.0) + np.maximum(-high, 0.0)
            out += np.maximum(-low, 0.0) + np.maximum(high, 0.0)
        wet = self._fill > 0.0
        near = wet | self._inlet
        for a in range(3):
            near = near | self._at(wet | self._inlet, a, 1) | self._at(wet | self._inlet, a, -1)
        return float(np.max(np.maximum(into, out), where=near & self._open, initial=0.0))

    def _step_limit(self) -> float:
        speed = self._throughflow_m_per_s()
        if self._inlet_open:
            speed = max(speed, sum(map(abs, self.problem.inlet_velocity_m_per_s)))
        way = COURANT_NUMBER * self._dx
        limit = math.inf
        if speed > 0.0 or self._pull > 0.0:
            # The time for the way with the speed now and the acceleration of gravity.
            limit = 2.0 * way / (speed + math.sqrt(speed**2 + 4.0 * self._pull * way))
        if self._pull > 0.0:
            limit = min(limit, WAVE_STEP_FACTOR * math.sqrt(self._dx / self._pull))
        return limit

    def _time_until_full(self) -> float:
        """The time in which an inlet fills its region. Inlets of full regions are closed."""
        if not self._inlet_open:
            return math.inf
        inflow = self._inflow_per_group(self._regions, self._shut.size)
        room = np.bincount(self._regions, weights=np.where(self._open, 1.0 - self._fill, 0.0))
        cells = np.bincount(self._regions, weights=self._open)
        full = (inflow > 0.0) & (room <= FULL_REGION_ROOM * cells)
        if full.any():
            self._shut_regions(full)
            if not self._inlet_open:
                self.full_time_s = self.time_s
            return self._time_until_full()
        times = np.full(inflow.size, math.inf)
        np.divide(room, inflow, out=times, where=inflow > 0.0)
        return float(times.min())

    # ---- one step -------------------------------------------------------------------------

    def _step(self, step_s: float) -> None:
        # The velocities live half a step before the fill, so they move from the middle of the last
        # step to the middle of this one.
        kick_s = 0.5 * (self._last_step_s + step_s)
        self._add_gravity_and_advection(kick_s)
        self._project(kick_s, step_s)
        self._extrapolate()
        self._move_metal(step_s)
        self._last_step_s = step_s
        self.steps += 1

    # ---- momentum -------------------------------------------------------------------------

    def _add_gravity_and_advection(self, kick_s: float) -> None:
        c0 = kick_s / self._dx
        wet = self._fill > 0.0
        new = []
        for a in range(3):
            v = self._u[a]
            thin = ~(self._solved | self._at(self._solved, a, -1))
            rate, gained, total = np.zeros(v.size), np.zeros(v.size), np.ones(v.size)
            for d in range(3):
                low, high = self._speeds_across(a, d)
                near = [self._velocity_beside(a, d, cells) for cells in (-2, -1, 1, 2)]
                rate += self._advection(v, low, high, near, c0)
                for speed, side, there in ((low, -1, near[1]), (-high, 1, near[2])):
                    share = c0 * np.maximum(speed, 0.0) * self._metal_beside(a, d, side)
                    gained += share * (there - v)
                    total += share
            # Metal without a pressure mixes with what joins it, by the amounts of metal.
            change = np.where(thin, gained / total, -c0 * rate)
            moving = self._dynamic[a] & (wet | self._at(wet, a, -1))
            new.append(np.where(moving, v + change + kick_s * self._g[a], v))
        self._u = new

    def _velocity_beside(self, a: int, d: int, cells: int) -> Floats:
        """The velocity along ``a``, ``cells`` faces further along ``d``, as the metal here sees it.

        Without metal there it is the velocity of the face between, or of the face itself.
        """
        v, step = self._u[a], 1 if cells > 0 else -1
        # Metal at a wall across `a` has no velocity toward it. Beside the way, `v` goes on along
        # walls (no friction). Only metal without a pressure takes the 0 of metal that slides off
        # the edge of a wall: in the bulk this rule would brake the flow around every corner.
        still = self._blocked[a]
        beside = d != a
        if beside:
            still = still & (self._open | self._at(self._open, a, -1))
            thin = ~(self._solved | self._at(self._solved, a, -1))
        result = v
        for place in range(step, cells + step, step):
            zero = self._at(still, d, place)
            result = np.where(zero & thin if beside else zero, 0.0, result)
            result = np.where(self._at(self._known[a], d, place), self._at(v, d, place), result)
        return result

    def _speeds_across(self, a: int, d: int) -> tuple[Floats, Floats]:
        """Velocities along ``d`` at the low and the high side of the volume around a face."""
        if d == a:
            v = self._u[a]
            down, up = (self._velocity_beside(a, d, side) for side in (-1, 1))
            return 0.5 * (v + down), 0.5 * (v + up)
        usable = self._known[d] | self._blocked[d]
        speed = np.where(usable, self._u[d], 0.0)
        count = usable.astype(float) + self._at(usable, a, -1)
        low = (speed + self._at(speed, a, -1)) / np.maximum(count, 1.0)
        return low, self._at(low, d, 1)

    def _metal_beside(self, a: int, d: int, side: int) -> Floats:
        """Metal around the next face along ``d`` over the metal around the face itself."""
        fill = np.where(self._open | self._inlet, self._fill, 0.0)
        metal = fill + self._at(fill, a, -1)
        ratio: Floats = self._at(metal, d, side) / np.where(metal > 0.0, metal, 1.0)
        return ratio

    def _advection(
        self, v: Floats, low: Floats, high: Floats, near: list[Floats], c0: float
    ) -> Floats:
        """``U (v_high - v) - U (v_low - v)`` of the velocity ``v`` between two sides."""
        down2, down, up, up2 = near
        own = _limited(up - v, v - down)
        above, below = _limited(up2 - up, up - v), _limited(v - down, down - down2)
        # The value on a face of the control volume comes from upstream, at the middle of the way
        # that passes the face in this step.
        out_high = 0.5 * (1.0 - high * c0) * own
        in_high = up - 0.5 * (1.0 + high * c0) * above - v
        out_low = -0.5 * (1.0 + low * c0) * own
        in_low = down + 0.5 * (1.0 - low * c0) * below - v
        rate: Floats = high * np.where(high > 0.0, out_high, in_high) - low * np.where(
            low > 0.0, in_low, out_low
        )
        return rate

    # ---- surface --------------------------------------------------------------------------

    def _normals(self, cells: Ints) -> tuple[Floats, Bools]:
        """Normals from the metal to the air, components scaled to the sum 1, and which exist."""
        fill, fluid, s = self._fill, self._open | self._inlet, self._s
        e = np.zeros((cells.size, 3))
        for o in _AROUND:
            there = cells + o[0] * s[0] + o[1] * s[1] + o[2] * s[2]
            f = np.where(fluid[there], fill[there], self._beside_wall(cells, o))
            for a in range(3):
                others = [2 - abs(o[b]) for b in range(3) if b != a]
                e[:, a] -= o[a] * others[0] * others[1] * f
        size = np.abs(e).sum(axis=1)
        exists = size > 1e-9
        return e / np.where(exists, size, 1.0)[:, None], exists

    def _beside_wall(self, cells: Ints, o: tuple[int, ...]) -> Floats:
        """The fill that a solid cell at the offset ``o`` repeats, so that metal meets it squarely.

        The mean of the cells with one part of the offset left out, then of those with one part
        kept, then the cell itself.
        """
        fill, fluid = self._fill, self._open | self._inlet
        parts = [o[a] * self._s[a] for a in range(3) if o[a]]
        result = fill[cells]
        for places in (parts, [sum(parts) - p for p in parts]):
            total, count = np.zeros(cells.size), np.zeros(cells.size)
            for place in places:
                ok = fluid[cells + place]
                total += np.where(ok, fill[cells + place], 0.0)
                count += ok
            result = np.where(count > 0, total / np.maximum(count, 1.0), result)
        return result

    def _surface(self) -> tuple[Floats, Bools]:
        """Depth of the cell centers below the surface in voxels, and cells below a ceiling."""
        s = self._s
        partial = self._open & (self._fill > ALMOST_EMPTY) & (self._fill < ALMOST_FULL)
        cells = np.flatnonzero(partial)
        e, exists = self._normals(cells)
        cells, e = cells[exists], e[exists]
        length = np.sqrt((e**2).sum(axis=1))
        normal = np.zeros((self._open.size, 3))
        normal[cells] = e / length[:, None]
        own = np.zeros(self._open.size)
        own[cells] = (plane_offset(np.abs(e), self._fill[cells]) - 0.5) / length
        has = np.zeros(self._open.size, bool)
        has[cells] = True
        # Cells without a plane: the weighted mean of the planes around them, carried on.
        total, weight = np.zeros(own.size), np.zeros(own.size)
        for o in _AROUND:
            shift = -(o[0] * s[0] + o[1] * s[1] + o[2] * s[2])
            w = np.where(np.roll(has, shift), 1.0 / sum(map(abs, o)) ** 2, 0.0)
            plane = np.roll(own, shift)
            for a in range(3):
                plane = plane + o[a] * np.roll(normal[:, a], shift)
            total += w * plane
            weight += w
        liquid = self._fill > SOLVED_FILL
        carried = np.where(
            weight > 0.0, total / np.where(weight > 0.0, weight, 1.0), np.where(liquid, 0.5, -0.5)
        )
        carried = np.where(liquid, np.maximum(carried, 0.0), np.minimum(carried, 0.0))
        depth = np.where(has, own, carried)

        capped = np.zeros(own.size, bool)
        main = np.argmax(np.abs(e), axis=1)
        toward = np.where(e[np.arange(cells.size), main] > 0.0, 1, -1) * np.asarray(s)[main]
        solid = ~(self._open | self._inlet)
        capped[cells] = solid[cells + toward] & (self._fill[cells] < CAPPED_FILL)
        return depth, capped

    # ---- pressure -------------------------------------------------------------------------

    def _net_outflow(self) -> Floats:
        """Flow out of each cell less the flow into it, in m/s times the area of a face."""
        total = np.zeros(self._open.size)
        for a in range(3):
            total += self._at(self._u[a], a, 1) - self._u[a]
        return total

    def _wanted_outflow(self, capped: Bools, filled: Bools, step_s: float) -> tuple[Bools, Floats]:
        """The cells with a pressure, and the metal each has to lose in the step, in cells."""
        fill = self._fill
        # Air below a ceiling keeps the pressure 0 until the step in which its cell gets full.
        solved = self._open & (((fill > SOLVED_FILL) & ~capped) | filled)
        # Metal without any emptier cell around it: a small void that closes under gravity.
        enclosed = np.ones(fill.size, bool)
        wall = ~self._open
        for a in range(3):
            for side in (-1, 1):
                enclosed &= self._at(wall, a, side) | (self._at(fill, a, side) > SOLVED_FILL)
        goal = np.where(enclosed | (fill > 1.0), (fill - 1.0) * self._closing_share(step_s), 0.0)
        goal = np.where(filled, fill - 1.0, goal)
        return solved, np.where(solved, goal, 0.0)

    def _closing_share(self, step_s: float) -> float:
        """Share of a small void that closes, and of an excess that leaves its cell, in a step.

        Both take the time in which metal falls over one cell. A share that did not shrink with the
        step would give velocities that grow without limit as the steps get shorter.
        """
        if self._pull > 0.0:
            time_s = math.sqrt(2.0 * self._dx / self._pull)
        else:  # nothing falls: the time in which the fastest metal crosses a cell
            speed = self._throughflow_m_per_s()
            time_s = self._dx / speed if speed > 0.0 else math.inf
        return min(1.0, step_s / time_s)

    def _balance_closed_regions(
        self, solved: Bools, to_air: Bools, goal: Floats, step_s: float
    ) -> Ints:
        """Make the goals of regions without a surface possible; returns one cell of each.

        Such a region can only take what flows in. Its voids share that, each by its size.
        """
        regions, count = label(solved.reshape(self._shape))
        flat = regions.ravel()
        surface = np.bincount(flat[to_air], minlength=count + 1) > 0
        inflow = self._inflow_per_group(flat, count + 1) * step_s
        pinned = []
        for region in range(1, count + 1):
            if surface[region]:
                continue
            cells = np.flatnonzero(flat == region)
            void = np.maximum(1.0 - self._fill[cells], 0.0)
            excess = np.maximum(self._fill[cells] - 1.0, 0.0) * self._closing_share(step_s)
            share = void / void.sum() if void.sum() > 0.0 else np.full(cells.size, 1 / cells.size)
            goal[cells] = excess - share * (excess.sum() + inflow[region])
            # The pressure is 0 where air is: at the highest void, or at the top without any.
            airy = void > 1.0 - ALMOST_FULL
            pinned.append(
                cells[np.argmax(np.where(airy | ~airy.any(), self._height[cells], -np.inf))]
            )
        return np.asarray(pinned, dtype=np.intp)

    def _project(self, kick_s: float, step_s: float) -> None:
        """Let the pressure act, with every cell that gets full in this step taking no more."""
        depth, capped = self._surface()
        before = self._u
        filled = np.zeros(self._open.size, bool)
        while True:
            self._u = [v.copy() for v in before]
            self._solve_pressure(
                depth, *self._wanted_outflow(capped, filled, step_s), kick_s, step_s
            )
            # Only the flow after the pressure says which cells without one get too full.
            after = self._fill - self._net_outflow() * step_s / self._dx
            too_full = self._open & ~self._solved & (after > 1.0)
            if not too_full.any():
                return
            filled |= too_full

    def _solve_pressure(
        self, depth: Floats, solved: Bools, goal: Floats, kick_s: float, step_s: float
    ) -> None:
        """Find the pressure that gives every cell its wanted outflow, and let it act."""
        self._solved = solved
        self._pressure = np.zeros(self._open.size)
        cells = np.flatnonzero(solved)
        if not cells.size:
            return
        row = np.full(self._open.size, -1)
        row[cells] = np.arange(cells.size)
        here = np.maximum(depth[cells], MIN_SURFACE_DISTANCE)
        to_air = np.zeros(self._open.size, bool)
        diagonal = np.zeros(cells.size)
        entries = []
        faces = []
        for a in range(3):
            for side in (-1, 1):
                there = cells + side * self._s[a]
                face = there if side > 0 else cells
                dynamic = self._dynamic[a][face]
                inner = dynamic & solved[there]
                air = dynamic & ~solved[there]
                beyond = depth[there]
                covered = (beyond >= 0.0) & (self._fill[there] > SOLVED_FILL)
                gap = np.where(covered, 1.0, here - beyond)
                distance = np.where(
                    covered,
                    np.minimum(1.0 + beyond, MAX_SURFACE_DISTANCE),
                    np.maximum(here / gap, MIN_SURFACE_DISTANCE),
                )
                weight = np.where(inner, 1.0, np.where(air, 1.0 / distance, 0.0))
                diagonal += weight
                to_air[cells[air]] = True
                entries.append((np.flatnonzero(inner), row[there[inner]]))
                faces.append((a, side, face, there, inner, weight))
        pinned = row[self._balance_closed_regions(solved, to_air, goal, step_s)]
        diagonal[pinned] += 1.0
        rows = np.concatenate([np.arange(cells.size), *(i for i, _ in entries)])
        columns = np.concatenate([np.arange(cells.size), *(j for _, j in entries)])
        values = np.concatenate([diagonal, *(np.full(i.size, -1.0) for i, _ in entries)])
        matrix = csc_matrix((values, (rows, columns)), shape=(cells.size, cells.size))
        source = goal[cells] * self._dx / step_s - self._net_outflow()[cells]
        factors = splu(matrix, permc_spec="MMD_AT_PLUS_A", options={"SymmetricMode": True})
        x = factors.solve(source)  # pressure over density, times kick_s / voxel
        everywhere = np.zeros(self._open.size)
        everywhere[cells] = x
        for a, side, face, there, inner, weight in faces:
            change = side * weight * (x - everywhere[there])
            # A face between two cells with a pressure is met from both sides: take it once.
            use = (weight > 0.0) & (~inner | (side > 0))
            self._u[a][face[use]] += change[use]
        self._pressure = everywhere * self._dx / kick_s

    # ---- velocities around the metal ------------------------------------------------------

    def _extrapolate(self) -> None:
        """Keep the calculated velocities and carry them on into the air around the metal."""
        # Metal too thin for a pressure flies on its own.
        free = self._open & (self._fill > 0.0) & ~self._solved
        self._known = []
        for a in range(3):
            v, dynamic = self._u[a], self._dynamic[a]
            from_low = v > 0.0
            known = self._solved | self._at(self._solved, a, -1)
            known |= np.where(from_low, self._at(free, a, -1), free)
            if self.steps == 0 and not self._solved.any():  # the start: metal at rest
                known |= (self._fill > 0.0) | self._at(self._fill > 0.0, a, -1)
            known = (known & dynamic) | (~dynamic & ~self._blocked[a])
            v = np.where(known, v, 0.0)
            unknown = dynamic & ~known
            for _ in range(EXTRAPOLATED_LAYERS):
                total, count = np.zeros(v.size), np.zeros(v.size)
                for d in range(3):
                    for side in (-1, 1):
                        total += self._at(np.where(known, v, 0.0), d, side)
                        count += self._at(known, d, side)
                new = unknown & (count > 0)
                v = np.where(new, total / np.maximum(count, 1.0), v)
                known, unknown = known | new, unknown & ~new
            self._u[a] = v
            self._known.append(known)

    # ---- transport of the metal -----------------------------------------------------------

    def _move_metal(self, step_s: float) -> None:
        share = self._throughflow_m_per_s() * step_s / self._dx
        parts = max(1, math.ceil(share / MAX_TRANSPORT_COURANT_NUMBER))
        c0 = step_s / parts / self._dx
        for part in range(parts):
            dense = self._open & (self._fill > 0.5)
            for a in _SWEEPS[(self.steps + part) % len(_SWEEPS)]:
                flux = self._flux(a, c0)
                stretch = np.where(dense, (self._at(self._u[a], a, 1) - self._u[a]) * c0, 0.0)
                self._fill = self._fill + np.where(
                    self._open, flux - self._at(flux, a, 1) + stretch, 0.0
                )
                from_low = self._open & self._at(self._inlet, a, -1)
                to_high = self._inlet & self._at(self._open, a, -1)
                self.inflow_cells += float(flux[from_low].sum() - flux[to_high].sum())
            self._fill = self._fill - np.where(dense, self._net_outflow() * c0, 0.0)
            self._settle()

    def _flux(self, a: int, c0: float) -> Floats:
        """Metal through the low faces along ``a``, in cells, positive toward higher cells."""
        fluid = self._open | self._inlet
        way = self._u[a] * c0
        passable = (self._open & self._at(fluid, a, -1)) | (fluid & self._at(self._open, a, -1))
        face = np.flatnonzero(passable & (way != 0.0))
        donor = np.where(way[face] > 0.0, face - self._s[a], face)
        wet = self._fill[donor] > 0.0
        face, donor = face[wet], donor[wet]
        side = np.where(way[face] > 0.0, 1, -1)
        flux = np.zeros(self._open.size)
        flux[face] = side * self._slab(donor, a, side, np.abs(way[face]))
        return flux

    def _slab(self, cells: Ints, a: int, side: Ints, depth: Floats) -> Floats:
        """Metal in the layer of the thickness ``depth`` at one side of each cell."""
        f = self._fill[cells]
        spread = f * depth  # as if the metal were spread evenly
        volume = np.where(f >= 1.0, depth, spread)
        partial = f < ALMOST_FULL
        # Metal that falls away from cells with a pressure is spread evenly in its cell. A plane
        # would lean on the metal behind it and keep it at the upper side while its speed grows.
        step = side * self._s[a]
        solved = self._solved
        attached = solved[cells - step] | solved[cells] | solved[cells + step]
        falls = partial & (side * self._g[a] > 0.0) & ~attached
        rear = falls & (self._fill[cells - step] <= ROUNDING_FILL)
        volume = np.where(rear & (f < DROP_END_FILL), f, volume)
        some = np.flatnonzero(partial & ~falls)
        e, exists = self._normals(cells[some])
        some, e = some[exists], e[exists]
        k = np.abs(e)
        offset = plane_offset(k, f[some])
        far = e[:, a] * side[some] > 0.0
        offset = offset - np.where(far, k[:, a] * (1.0 - depth[some]), 0.0)
        k[:, a] *= depth[some]
        size = k.sum(axis=1)
        flat = size > 0.0  # false only for a plane across `a` in a layer without thickness
        size = np.where(flat, size, 1.0)
        cut = depth[some] * liquid_below_plane(k / size[:, None], offset / size)
        volume[some] = np.where(flat, cut, volume[some])
        bounded: Floats = np.clip(
            volume, np.maximum(0.0, f - (1.0 - depth)), np.maximum(np.minimum(f, depth), 0.0)
        )
        return np.where(f >= 1.0, depth, bounded)

    def _settle(self) -> None:
        """Move metal above 1 to neighbors with room, and take metal below 0 from neighbors.

        All cells ask at once and a cell that is asked for more than it has shares it out, so the
        result does not depend on an order of the cells.
        """
        fill = np.where(self._open, self._fill, 0.0)
        for _ in range(SETTLE_PASSES):
            for near, level in (
                (np.abs(fill) < ROUNDING_FILL, 0.0),
                (self._open & (np.abs(fill - 1.0) < ROUNDING_FILL), 1.0),
            ):
                self.rounded_cells += float((level - fill[near]).sum())
                fill = np.where(near, level, fill)
            if not np.any(self._open & ((fill > 1.0) | (fill < 0.0))):
                break
            for sign in (1.0, -1.0):
                need = np.where(self._open, np.maximum(sign * fill - max(sign, 0.0), 0.0), 0.0)
                room = np.where(self._open, np.maximum(max(sign, 0.0) - sign * fill, 0.0), 0.0)
                offered = self._around(room)
                asked = np.where(offered > 0.0, np.minimum(need, offered), 0.0)
                rate = asked / np.where(offered > 0.0, offered, 1.0)
                demand = room * self._around(rate)
                accepted = np.where(demand > room, room / np.where(demand > 0.0, demand, 1.0), 1.0)
                moved_in = room * accepted
                gain, loss = np.zeros(fill.size), np.zeros(fill.size)
                for a in range(3):
                    for side in (-1, 1):
                        gain += moved_in * self._at(rate, a, side)
                        loss += rate * self._at(moved_in, a, side)
                fill = fill + sign * (gain - loss)
        self._fill = np.where(self._open, fill, self._fill)

    def _around(self, values: Floats) -> Floats:
        total = np.zeros(values.size)
        for a in range(3):
            for side in (-1, 1):
                total += self._at(values, a, side)
        return total
