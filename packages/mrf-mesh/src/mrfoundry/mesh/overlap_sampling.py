"""Metal in the voxels that the surfaces of several overlapping bodies cut (issue #1070).

Where two overlapping bodies cut the same voxel, the volume fractions of the single bodies give
only two bounds of the metal in it (:mod:`mrfoundry.mesh.volume_fractions`). The lower one is
right where faces of the bodies coincide, the upper one where the bodies only touch, and neither
between. This module finds the place between the bounds from **sample lines**.

**Method.** Through every such voxel go :data:`LINES_PER_EDGE` squared lines along each grid axis.
Along a line the crossings with the triangles give the exact length in the metal (the material count
of :mod:`mrfoundry.geometry.shells` is positive) and in every single body. The exact fractions of
the single bodies correct what the lines see too much or too little of. With the body of the
largest exact fraction ``f`` and the sum ``s`` of all of them, and the mean lengths ``m`` in the
metal, ``a`` in that body and ``b`` in all bodies added up, the metal is ::

    f + (m - a) + share * ((s - f) - (b - a)),    share = (m - a) / (b - a) over all three axes

where ``share`` is the part of the other bodies that lies outside the largest one. So the result is
exact, however few the lines are, where the largest body holds the others (``m = a``, the lower
bound) and where the bodies do not overlap in the voxel (``m = b``, the upper bound). The body has
to be the one with the largest *exact* fraction: the largest length that the lines see is on
average too long, which made the metal too small along whole edges of a model whose faces lie along
the grid. In a voxel that a void cuts too, the length in the metal is taken as it is. Every result
is limited to the two bounds.

**Remaining error.** The error of a voxel is estimated as :data:`ERROR_FACTOR` times the largest
deviation of one axis from the mean of the three, but not more than the distance to the farther
bound. Summed over the voxels without regard to the sign, that is an estimate and not a proven
limit: only the two bounds of every voxel are certain.

Measured on 5760 random models of twelve kinds (risers sunk by 0 to 45 mm, bars end to end, with
flush sides and crossing, three bodies in one voxel, round risers, three walls at a corner), most
turned, on the automatic grid with up to 0.7 million voxels: the volume was within 0.07 %, 95 of 100
models within 0.01 %. On 3000 models that are harder, mostly along the grid axes, on 2 to 6 voxels
across the thinnest side (a block and its copy shifted by 0.1 to 2 mm, bars joined with an offset
below 1 mm, crossing bars), it was within 0.25 %. The estimate was nowhere below the error by more
than 0.001 % of the volume there. On 8898 other models (up to six bodies, thin ribs, stacks of
plates, wedges, spheres, down to one voxel across) the error reached 0.8 % and was above the
estimate in 35, mostly several nearly equal bodies on a coarse grid; no model was more than 0.1 %
off with an estimate below that. A finer grid does not always make the estimate smaller: nearly
coplanar faces share more voxels there, which then get fewer lines. The lower bound was up to 2.3 %
too low, the count of whole voxels up to 13 % off in models like the first ones.

**Same model, same result.** The lines of a voxel column are shifted by a fixed pattern in the
column's indices, so that the errors along a flat face do not all have the same sign. There are no
random numbers, and the order of the triangles matters only to the rounding.

**Ties.** An edge function is computed with the corners of the edge in a fixed order, so both
triangles of an edge decide the same way on which side of it a line passes. A line on which the
count of a body does not return to 0 behind the last crossing (rounding at a vertex) is left out.

**Memory.** Voxels and pairs of triangles and lines are processed in blocks
(:data:`_BLOCK_VOXELS`, :data:`_BLOCK_LINES`), so only the lists of the voxels grow with their
number, by a few dozen numbers for each. In the worst case tried, two boxes in a cube of 100 mm
that overlap with flush sides, turned against the grid, 0.65 million of 105 million voxels were
sampled in 21 s, two thirds of the time of the step. For two boxes that only touch it was 0.12
million voxels in 6 s.

Lengths are in voxels. Nothing here is a physical constant.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import ShellRole, ShellStructure
from mrfoundry.mesh.alignment import GridLayout

__all__ = ["ERROR_FACTOR", "LINES_PER_EDGE", "KnownFractions", "sample_overlaps"]

LINES_PER_EDGE: Final = (4, 16)
"""Fewest and most sample lines along each edge of a voxel face; the square of it goes along every
axis. A numerical parameter."""

LINES_PER_AXIS: Final = 1 << 19
"""Lines along every axis in the whole model that the number per voxel aims at, between the two of
:data:`LINES_PER_EDGE`: a coarse grid has few such voxels, which weigh much, so they get more
lines. A numerical parameter for the time, about one second for a surface with few triangles."""

ERROR_FACTOR: Final = 2.0
"""Factor on the deviation between the axes in the estimate of the error. A numerical parameter:
the deviation alone was below the error of the volume in 1 of 1680 random models, so this is a
margin for models that are worse."""

# Steps of the pattern that shifts the lines from one voxel column to the next: the inverse of
# the plastic number and its square, whose multiples fill the unit square evenly.
_PATTERN: Final = (0.7548776662466927, 0.5698402909980532)

# Mean lengths below this, in voxels, count as none. A numerical tolerance, above the rounding.
_NO_LENGTH: Final = 1e-6

# Voxels, and lines of the pairs of a triangle and a voxel column, processed at once. Software
# parameters for the memory.
_BLOCK_VOXELS: Final = 1 << 14
_BLOCK_LINES: Final = 1 << 21

_Floats = NDArray[np.float64]
_Ints = NDArray[np.int64]


@dataclass(frozen=True)
class KnownFractions:
    """What the fractions of the single bodies tell about each voxel, all of shape ``(n,)``."""

    lower: _Floats
    """Lower bound of the metal in the voxel."""
    upper: _Floats
    """Upper bound."""
    body_sum: _Floats
    """Sum of the fractions of the bodies that cut the voxel; can be above 1."""
    largest_body: _Ints
    """The shell with the largest of these fractions, -1 without a body."""

    @staticmethod
    def joined(parts: Sequence[KnownFractions]) -> KnownFractions:
        return KnownFractions(
            lower=np.concatenate([part.lower for part in parts]),
            upper=np.concatenate([part.upper for part in parts]),
            body_sum=np.concatenate([part.body_sum for part in parts]),
            largest_body=np.concatenate([part.largest_body for part in parts]),
        )


def sample_overlaps(
    triangles_m: _Floats,
    shells: ShellStructure,
    layout: GridLayout,
    voxels: _Ints,
    known: KnownFractions,
) -> tuple[_Floats, _Floats]:
    """The part of ``voxels`` that is metal, between its two bounds.

    Args:
        triangles_m: The triangles of the closed surface, shape ``(m, 3, 3)``.
        shells: Its shells, consistently oriented.
        layout: The grid.
        voxels: Flat indices (C order) into the grid, shape ``(n,)``.
        known: What is known of these voxels.

    Returns:
        The fractions, and the estimate of their error (module docstring), both shape ``(n,)``.
    """
    weights = shells.face_weights
    if weights is None:
        raise ValueError("sample lines need a consistently oriented surface")
    corners = (np.asarray(triangles_m) - np.asarray(layout.origin_m)) / np.asarray(layout.spacing_m)
    cells = np.stack(np.unravel_index(voxels, layout.shape), axis=1).astype(np.int64)
    seen = _Seen.none(len(voxels))
    per_edge = int(np.clip(math.isqrt(LINES_PER_AXIS // max(len(voxels), 1)), *LINES_PER_EDGE))
    for axis in range(3):
        # The lines run along the last of the three.
        order = [(axis + 1) % 3, (axis + 2) % 3, axis]
        surface = _Surface.of(corners[:, :, order], weights, shells)
        turned = cells[:, order]
        sorted_cells = np.lexsort((turned[:, 2], turned[:, 1], turned[:, 0]))
        for start in range(0, len(sorted_cells), _BLOCK_VOXELS):
            block = sorted_cells[start : start + _BLOCK_VOXELS]
            seen.set(axis, block, _see(surface, turned[block], known.largest_body[block], per_edge))
    usable = seen.usable
    count = usable.sum(axis=0)
    others = np.where(usable, seen.bodies - seen.largest, 0.0)
    exposed = np.where(usable, seen.metal - seen.largest, 0.0)
    all_others = others.sum(axis=0)
    tells = all_others > _NO_LENGTH
    share = np.full(len(voxels), 0.5)
    share[tells] = np.clip(exposed.sum(axis=0)[tells] / all_others[tells], 0.0, 1.0)
    # What the lines see, corrected by what they see too much or too little of the bodies.
    per_axis = np.where(
        seen.in_void,
        seen.metal,
        known.lower
        + (seen.metal - seen.largest)
        + share * (known.body_sum - known.lower - (seen.bodies - seen.largest)),
    )
    mean = np.where(usable, per_axis, 0.0).sum(axis=0) / np.maximum(count, 1)
    spread = np.where(usable, np.abs(per_axis - mean), 0.0).max(axis=0, initial=0.0)
    unknown = (count == 0) | ~(tells | seen.in_void.any(axis=0))
    mean[unknown] = 0.5 * (known.lower + known.upper)[unknown]
    fractions = np.clip(mean, known.lower, known.upper)
    farther = np.maximum(fractions - known.lower, known.upper - fractions)
    error = np.minimum(ERROR_FACTOR * spread, farther)
    error[unknown] = farther[unknown]
    return fractions, error


@dataclass(frozen=True)
class _Seen:
    """Mean lengths on the lines of each voxel, shape ``(3, voxels)`` or ``(voxels,)``."""

    metal: _Floats
    largest: _Floats
    """In the body with the largest exact fraction."""
    bodies: _Floats
    """In every body, added up."""
    in_void: NDArray[np.bool_]
    usable: NDArray[np.bool_]
    """Whether any line of the voxel can be used."""

    @classmethod
    def none(cls, voxels: int) -> _Seen:
        shape = (3, voxels)
        return cls(
            np.zeros(shape),
            np.zeros(shape),
            np.zeros(shape),
            np.zeros(shape, dtype=bool),
            np.zeros(shape, dtype=bool),
        )

    def set(self, axis: int, voxels: _Ints, seen: _Seen) -> None:
        self.metal[axis, voxels] = seen.metal
        self.largest[axis, voxels] = seen.largest
        self.bodies[axis, voxels] = seen.bodies
        self.in_void[axis, voxels] = seen.in_void
        self.usable[axis, voxels] = seen.usable


@dataclass(frozen=True)
class _Surface:
    """The triangles in voxels, turned so that the lines run along the last axis."""

    corners: _Floats
    low: _Floats
    high: _Floats
    weights: _Ints
    face_shell: _Ints
    is_body: NDArray[np.bool_]

    @classmethod
    def of(cls, corners: _Floats, weights: NDArray[np.int8], shells: ShellStructure) -> _Surface:
        return cls(
            corners=corners,
            low=corners[:, :, :2].min(axis=1),
            high=corners[:, :, :2].max(axis=1),
            weights=weights.astype(np.int64),
            face_shell=shells.face_shell,
            is_body=np.array([shell.role is ShellRole.BODY for shell in shells.shells]),
        )


@dataclass(frozen=True)
class _Crossings:
    """Where the lines meet the triangles."""

    line: _Ints
    height: _Floats
    step: _Ints
    """Change of the material count from below the crossing to above it."""
    shell: _Ints

    def of(self, chosen: NDArray[np.bool_]) -> _Crossings:
        return _Crossings(
            self.line[chosen], self.height[chosen], self.step[chosen], self.shell[chosen]
        )


def _see(surface: _Surface, cells: _Ints, largest_body: _Ints, per_edge: int) -> _Seen:
    """What ``per_edge`` x ``per_edge`` lines along one axis see in each of ``cells``."""
    columns, column_of = np.unique(cells[:, :2], axis=0, return_inverse=True)
    column_of = column_of.reshape(-1)
    lines = per_edge**2
    crossings = _crossings(surface, columns, per_edge)
    closed = np.ones(len(columns) * lines, dtype=bool)
    shells = np.unique(crossings.shell)
    for shell in shells:
        part = crossings.of(crossings.shell == shell)
        closed &= np.bincount(part.line, weights=part.step, minlength=len(closed)) == 0.0
    crossings = crossings.of(closed[crossings.line])
    # Shape (cells, lines).
    line = column_of[:, None] * lines + np.arange(lines)
    used = closed[line]
    count = used.sum(axis=1)
    bottom = cells[:, 2].astype(np.float64)

    def mean_length(part: _Crossings) -> _Floats:
        lengths = np.where(used, _lengths(part, line, bottom), 0.0)
        mean: _Floats = lengths.sum(axis=1) / np.maximum(count, 1)
        return mean

    largest = np.zeros(len(cells))
    bodies = np.zeros(len(cells))
    in_void = np.zeros(len(cells), dtype=bool)
    for shell in shells:
        part = crossings.of(crossings.shell == shell)
        if surface.is_body[shell]:
            length = mean_length(part)
            bodies += length
            largest += np.where(largest_body == shell, length, 0.0)
        else:
            in_void |= mean_length(replace(part, step=-part.step)) > _NO_LENGTH
    return _Seen(mean_length(crossings), largest, bodies, in_void, count > 0)


def _line_positions(columns: _Ints, per_edge: int) -> _Floats:
    """The places of the lines of every column, shape ``(columns, lines, 2)``."""
    first, second = columns[:, 0], columns[:, 1]
    a, b = _PATTERN
    shift = np.stack([(first * a + second * b) % 1.0, (first * b + second * a) % 1.0], axis=1)
    steps = np.stack(np.divmod(np.arange(per_edge**2), per_edge), axis=1)
    positions: _Floats = columns[:, None, :] + (steps + shift[:, None, :]) / per_edge
    return positions


def _crossings(surface: _Surface, columns: _Ints, per_edge: int) -> _Crossings:
    """The crossings of the lines of ``columns`` (sorted) with the surface."""
    positions = _line_positions(columns, per_edge)
    found: list[_Crossings] = []
    lines = per_edge**2
    for triangle, column in _pairs(surface, columns, max(_BLOCK_LINES // lines, 1)):
        corners = surface.corners[triangle]
        point = positions[column]
        edges = [
            _edge_function(corners[:, (k + 1) % 3, :2], corners[:, (k + 2) % 3, :2], point)
            for k in range(3)
        ]
        left = [side for side, _ in edges]
        pair, at = np.nonzero((left[0] == left[1]) & (left[1] == left[2]))
        if not len(pair):
            continue
        parts = np.stack([np.abs(value[pair, at]) for _, value in edges], axis=1)
        heights = surface.corners[triangle[pair], :, 2]
        area = parts.sum(axis=1)
        flat = area <= 0.0
        parts[flat], area[flat] = 1.0, 3.0
        height = (parts * heights).sum(axis=1) / area
        np.clip(height, heights.min(axis=1), heights.max(axis=1), out=height)
        # Counterclockwise seen from above: the line leaves the shell there.
        up = np.where(left[0][pair, at], 1, -1)
        found.append(
            _Crossings(
                line=column[pair] * lines + at,
                height=height,
                step=-up * surface.weights[triangle[pair]],
                shell=surface.face_shell[triangle[pair]],
            )
        )
    if not found:
        none = np.zeros(0, dtype=np.int64)
        return _Crossings(none, np.zeros(0), none, none)
    return _Crossings(
        line=np.concatenate([part.line for part in found]),
        height=np.concatenate([part.height for part in found]),
        step=np.concatenate([part.step for part in found]),
        shell=np.concatenate([part.shell for part in found]),
    )


def _pairs(surface: _Surface, columns: _Ints, at_once: int) -> Iterator[tuple[_Ints, _Ints]]:
    """Pairs of a triangle and the index of a column that its bounding box reaches into.

    ``columns`` are sorted, so those of one first index follow each other. The triangles are paired
    with these rows first, and in each row with the columns between their two ends.
    """
    rows, first = np.unique(columns[:, 0], return_index=True)
    ends = np.append(first, len(columns))
    start = np.searchsorted(rows, np.floor(surface.low[:, 0]))
    stop = np.searchsorted(rows, np.floor(surface.high[:, 0]), side="right")
    reach = np.flatnonzero(
        (stop > start)
        & (surface.low[:, 1] <= columns[:, 1].max() + 1)
        & (surface.high[:, 1] >= columns[:, 1].min())
    )
    # A sorted key of the columns, to look the two ends up in all rows at once.
    width = int(columns[:, 1].max()) + 2
    row_of = np.repeat(np.arange(len(rows)), np.diff(ends))
    key = row_of * width + columns[:, 1]
    for some, step in _split(reach, (stop - start)[reach], at_once):
        row = start[some] + step
        low = np.clip(np.floor(surface.low[some, 1]), 0, width - 1).astype(np.int64)
        high = np.clip(np.floor(surface.high[some, 1]), -1, width - 2).astype(np.int64)
        begin = np.searchsorted(key, row * width + low)
        end = np.searchsorted(key, row * width + high, side="right")
        full = end > begin
        for part, along in _split(np.flatnonzero(full), (end - begin)[full], at_once):
            yield some[part], begin[part] + along


def _split(items: _Ints, counts: _Ints, at_once: int) -> Iterator[tuple[_Ints, _Ints]]:
    """Every item ``counts`` times with the numbers 0, 1, ..., in blocks of ``at_once``."""
    ends = np.cumsum(counts)
    total = int(ends[-1]) if len(ends) else 0
    for low in range(0, total, at_once):
        number = np.arange(low, min(low + at_once, total))
        at = np.searchsorted(ends, number, side="right")
        yield items[at], number - (ends[at] - counts[at])


def _edge_function(
    start: _Floats, end: _Floats, point: _Floats
) -> tuple[NDArray[np.bool_], _Floats]:
    """Whether the points lie to the left of the edges, and twice the signed areas.

    ``start`` and ``end`` have shape ``(n, 2)``, ``point`` ``(n, lines, 2)``. The two directions of
    an edge give opposite answers for every point (module docstring, "Ties").
    """
    swap = (start[:, 0] > end[:, 0]) | ((start[:, 0] == end[:, 0]) & (start[:, 1] > end[:, 1]))
    a = np.where(swap[:, None], end, start)
    b = np.where(swap[:, None], start, end)
    along = (b - a)[:, None, :]
    offset = point - a[:, None, :]
    value = along[..., 0] * offset[..., 1] - along[..., 1] * offset[..., 0]
    left = value >= 0.0
    turned = swap[:, None]
    return left != turned, np.where(turned, -value, value)


def _lengths(crossings: _Crossings, line: _Ints, bottom: _Floats) -> _Floats:
    """Length with a positive count between ``bottom`` and ``bottom + 1`` on the lines.

    ``line`` has shape ``(cells, lines)`` and ``bottom`` ``(cells,)``.
    """
    order = np.lexsort((crossings.step, crossings.height, crossings.line))
    on, height, step = crossings.line[order], crossings.height[order], crossings.step[order]
    # The count returns to 0 behind the last crossing of every line, so one sum serves all lines.
    metal = np.cumsum(step) > 0
    before = np.concatenate([[False], metal[:-1]])
    change = metal.astype(np.int64) - before[: len(metal)].astype(np.int64)
    kept = change != 0
    on, height, change = on[kept], height[kept], change[kept]
    counts = np.concatenate([[0], np.cumsum(change)])
    moments = np.concatenate([[0.0], np.cumsum(change * height)])
    if not len(on):
        return np.zeros(line.shape)
    base = float(min(height.min(), bottom.min())) - 1.0
    span = float(max(height.max(), bottom.max() + 1.0)) - base + 1.0
    key = on * span + (height - base)

    def below(top: _Floats) -> _Floats:
        index = np.searchsorted(key, line * span + (top[:, None] - base))
        length: _Floats = counts[index] * top[:, None] - moments[index]
        return length

    return below(bottom + 1.0) - below(bottom)
