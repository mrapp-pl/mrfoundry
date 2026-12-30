"""How much metal the metal cells of a domain hold (issue #3131).

A voxel is metal as a whole or not at all, so a wall that does not fit the grid is too thick or too
thin there. The contents correct the heat, not the grid: a metal cell with the content ``c`` holds
``c`` times the metal of a full cell. The heat paths and the faces towards the mold stay as they
are.

Whose metal it is
-----------------

Every metal cell has the part of the metal that lies in it, from the exact volume fractions
(:mod:`mrfoundry.mesh.volume_fractions`). The metal in the other cells goes to the metal cells next
to them, in equal parts: across a face, else across an edge, else across a corner. So the contents
together are the metal of the bodies. Metal with no metal cell around it, in a part thinner than a
voxel, has no place to go: :attr:`MetalContents.without_cell_m3`, with a warning.

The metal between two walls less than a voxel apart goes to the cells on both sides, whichever wall
it belongs to: the sum is right, the share of each wall is not.

Where the surfaces of two overlapping bodies pass through one cell, their fractions leave the
fraction of the union open (:mod:`mrfoundry.mesh.volume_fractions`). Such a cell counts as a whole
voxel, like in :mod:`mrfoundry.mesh.volume_attribution`: full if it is metal, else empty.
:attr:`MetalContents.undecided_m3` is the largest error that this can make. Issue #1070 brings a
better value.

One body that crosses itself by less than about half a voxel has that little metal twice, and
nothing reports it.

Where bodies overlap, metal counts before chills, sleeves and sand, as in the domain. Only metal
gets contents: the cells of chills and sleeves stay full.

The time step
-------------

The longest stable step of a cell falls with its content over the sum of its conductances, which
its faces to other metal set. An inner cell has the content 1 and six such faces. A cell with
``n`` of them therefore should hold at least ``MIN_STEP_SHARE * n / 6``; then its step is at
least about that share of the one of an inner cell. A cell with less takes the rest from the metal
cells next to it that can spare it, so that no metal is lost. What is still missing after that, in a
fin or a single cell, stays missing, down to ``MIN_STEP_SHARE / 6``. Only below that metal is
added (:attr:`MetalContents.added_m3`).
"""

from __future__ import annotations

import itertools
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import find_shells, overlapping_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import GridLayout
from mrfoundry.mesh.volume_fractions import cut_cell_fraction_tiles

__all__ = ["MIN_STEP_SHARE", "MetalContents", "metal_contents"]

type IndexArray = NDArray[np.int64]
type FloatArray = NDArray[np.float64]

METAL_CONTENTS_VERSION: Final = "1"

MIN_STEP_SHARE: Final = 0.8
"""See the module docstring, "The time step". A numerical parameter.

The outer cells of a flat wall are at least half full, need ``5 s / 6`` for the share ``s`` and can
get ``1 - s`` from the full cell behind them. So up to ``s = 9 / 11`` one layer is enough. The runs
of ``tools/metal_contents_study.py share`` show no better share, and no error from it."""

MAX_PASSES: Final = 50
"""How often cells may pass metal on. A software parameter: a pass moves it by one cell."""

_ROUNDING: Final = 1e-9
"""Metal in cell volumes that is not worth moving."""

_STEPS_BY_KIND: Final = tuple(
    tuple(step for step in itertools.product((-1, 0, 1), repeat=3) if sum(map(abs, step)) == kind)
    for kind in (1, 2, 3)
)
"""The steps to the cells across a face, an edge and a corner."""


@dataclass(frozen=True, eq=False)
class MetalContents:
    """The metal cells whose content is not 1.

    Attributes:
        shape: cells of the domain along x, y and z.
        cells: flat index of these cells in the domain, ascending.
        contents: their metal, in cell volumes; above 0.
        without_cell_m3: metal of the bodies with no metal cell around it.
        added_m3: metal added to nearly empty cells for the time step.
        undecided_m3: how far the metal can be off where the surfaces of overlapping bodies pass
            through one cell.
    """

    shape: tuple[int, int, int]
    cells: IndexArray
    contents: FloatArray
    without_cell_m3: float = 0.0
    added_m3: float = 0.0
    undecided_m3: float = 0.0

    def __post_init__(self) -> None:
        cells, contents = self.cells, self.contents
        if cells.ndim != 1 or cells.shape != contents.shape:
            raise ValueError("every cell needs one content")
        count = int(np.prod(self.shape))
        if len(cells) and (cells[0] < 0 or cells[-1] >= count or np.any(np.diff(cells) <= 0)):
            raise ValueError("the cells must be ascending and in the domain")
        if not np.all((contents > 0.0) & np.isfinite(contents)):
            raise ValueError("the content of a cell must be above 0 and finite")
        cells.flags.writeable = False
        contents.flags.writeable = False

    def of_planes(self, begin: int, end: int) -> MetalContents:
        """The contents of the planes from ``begin`` to ``end`` - 1 along x."""
        _, height, depth = self.shape
        low, high = begin * height * depth, end * height * depth
        first, stop = np.searchsorted(self.cells, [low, high])
        return MetalContents(
            (end - begin, height, depth), self.cells[first:stop] - low, self.contents[first:stop]
        )

    def at(self, cells: NDArray[np.integer[Any]]) -> FloatArray:
        """The contents of these cells of the domain."""
        if not len(self.cells):
            return np.ones(len(cells), dtype=np.float64)
        # A run calls this at the peak of its memory: never more than two arrays at a time.
        place = np.searchsorted(self.cells, cells)
        np.minimum(place, len(self.cells) - 1, out=place)
        found = self.cells[place] == cells
        result = np.ones(len(cells), dtype=np.float64)
        result[found] = self.contents[place[found]]
        return result

    def sums(self, labels: NDArray[np.integer[Any]], count: int) -> FloatArray:
        """What to add to the number of cells of each of ``count`` labels for their content.

        ``labels`` holds the label of every one of :attr:`cells`.
        """
        return np.bincount(labels, weights=self.contents - 1.0, minlength=count).astype(np.float64)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable summary."""
        return {
            "version": METAL_CONTENTS_VERSION,
            "min_step_share": MIN_STEP_SHARE,
            "cells": len(self.cells),
            "smallest": float(self.contents.min(initial=1.0)),
            "largest": float(self.contents.max(initial=1.0)),
            "without_cell_m3": self.without_cell_m3,
            "added_m3": self.added_m3,
            "undecided_m3": self.undecided_m3,
        }


def metal_contents(
    around_metal: NDArray[np.uint8],
    metal_ids: Collection[int],
    box: GridLayout,
    surface: SurfaceMesh,
    *,
    box_low: tuple[int, int, int],
    shape: tuple[int, int, int],
    min_step_share: float = MIN_STEP_SHARE,
) -> MetalContents | None:
    """The contents of the metal cells (module docstring), or ``None`` where a body encloses a part
    of the grid twice or inside out: its fractions mean nothing.

    Args:
        around_metal: material IDs of a box with all metal cells, one layer around them and the
            whole model. It can reach beyond the domain, where the model is cut.
        metal_ids: the IDs that are metal.
        box: layout of these cells.
        surface: the closed surface of all metal bodies, consistently oriented.
        box_low: the cell of the domain where the box starts; negative where it reaches beyond it.
        shape: cells of the domain.
        min_step_share: see :data:`MIN_STEP_SHARE`.
    """
    grid = _Metal(np.isin(around_metal, list(metal_ids)))
    shells = find_shells(surface)
    overlapping = overlapping_shells(surface, shells)
    given_cells: list[IndexArray] = []
    given_metal: list[FloatArray] = []
    own_cells: list[IndexArray] = []
    own_metal: list[FloatArray] = []
    undecided = 0.0
    for tile in cut_cell_fraction_tiles(surface.triangles_m, box, shells, overlapping):
        if tile.result.count_out_of_range:
            return None
        fractions = tile.result.fractions
        along_x, along_y = tile.columns
        is_metal = grid.metal[along_x, along_y]
        open_cells = tile.result.undetermined_cells
        if len(open_cells):
            fractions = fractions.copy()
            low, high = fractions.flat[open_cells], tile.result.undetermined_upper
            full = is_metal.reshape(-1)[open_cells]
            fractions.flat[open_cells] = full.astype(np.float64)
            undecided += float(np.sum(np.where(full, 1.0 - low, high)))
        for cell_list, metal_list, wanted in (
            (own_cells, own_metal, is_metal & (fractions != 1.0)),
            (given_cells, given_metal, ~is_metal & (fractions > 0.0)),
        ):
            x, y, z = np.nonzero(wanted)
            index = np.ravel_multi_index((x + along_x.start, y + along_y.start, z), box.shape)
            cell_list.append(index.astype(np.int64))
            metal_list.append(fractions[x, y, z])
    placed, left = grid.give_away(np.concatenate(given_cells), np.concatenate(given_metal))
    # The change against a full cell, for the cells that have one.
    own = (np.concatenate(own_cells), np.concatenate(own_metal) - 1.0)
    cells, change = _summed([own, *placed])
    cells, contents, added = grid.with_enough(cells, 1.0 + change, min_step_share)
    changed = contents != 1.0
    at = np.unravel_index(cells[changed], box.shape)
    in_domain = np.ravel_multi_index(
        tuple(index + low for index, low in zip(at, box_low, strict=True)), shape
    )
    cell_m3 = box.spacing_m[0] * box.spacing_m[1] * box.spacing_m[2]
    return MetalContents(
        shape,
        in_domain.astype(np.int64),
        contents[changed],
        without_cell_m3=left * cell_m3,
        added_m3=added * cell_m3,
        undecided_m3=undecided * cell_m3,
    )


def _summed(parts: list[tuple[IndexArray, FloatArray]]) -> tuple[IndexArray, FloatArray]:
    """One value for every cell, ascending: the sum of all that the parts have for it."""
    cells, place = np.unique(np.concatenate([part[0] for part in parts]), return_inverse=True)
    values = np.concatenate([part[1] for part in parts])
    return cells, np.bincount(place, weights=values, minlength=len(cells)).astype(np.float64)


@dataclass(frozen=True, eq=False)
class _Metal:
    """The metal cells of a grid."""

    metal: NDArray[np.bool_]

    def next_to(self, cells: IndexArray, step: tuple[int, ...]) -> tuple[IndexArray, IndexArray]:
        """The metal cells at ``step`` from ``cells``, and which of ``cells`` have one."""
        at = np.unravel_index(cells, self.metal.shape)
        moved = [index + by for index, by in zip(at, step, strict=True)]
        inside = np.logical_and.reduce(
            [(m >= 0) & (m < n) for m, n in zip(moved, self.metal.shape, strict=True)]
        )
        whose = np.flatnonzero(inside)
        x, y, z = (index[whose] for index in moved)
        metal = self.metal[x, y, z]
        found = np.ravel_multi_index((x[metal], y[metal], z[metal]), self.metal.shape)
        return found.astype(np.int64), whose[metal].astype(np.int64)

    def give_away(
        self, cells: IndexArray, metal: FloatArray
    ) -> tuple[list[tuple[IndexArray, FloatArray]], float]:
        """The metal of ``cells`` that are not metal, by the metal cells that get it; and what is
        left over."""
        placed = []
        for steps in _STEPS_BY_KIND:
            found = [self.next_to(cells, step) for step in steps]
            count = np.zeros(len(cells), dtype=np.int64)
            for _, whose in found:
                count[whose] += 1
            placed += [(taker, metal[whose] / count[whose]) for taker, whose in found]
            open_ = count == 0
            cells, metal = cells[open_], metal[open_]
        return placed, float(metal.sum())

    def with_enough(
        self, cells: IndexArray, contents: FloatArray, share: float
    ) -> tuple[IndexArray, FloatArray, float]:
        """The contents after cells with too little took some from their neighbors, and the metal
        that had to be added."""
        for _ in range(MAX_PASSES):
            missing = self._needed(cells, share) - contents
            short = np.flatnonzero(missing > _ROUNDING)
            if not len(short):
                break
            takers = cells[short]
            found = [self.next_to(takers, step) for step in _STEPS_BY_KIND[0]]
            # The neighbors become part of the list, full ones too.
            cells, contents = _summed(
                [(cells, contents - 1.0), *((taken, np.zeros(len(taken))) for taken, _ in found)]
            )
            contents += 1.0
            spare = np.maximum(contents - self._needed(cells, share), 0.0)
            giver = np.concatenate([np.searchsorted(cells, taken) for taken, _ in found])
            taker = np.concatenate([whose for _, whose in found])
            wanted = missing[short]
            offered = np.bincount(taker, weights=spare[giver], minlength=len(short))
            part = np.divide(
                np.minimum(wanted, offered), offered, out=np.zeros(len(short)), where=offered > 0.0
            )
            asked = spare[giver] * part[taker]
            total = np.bincount(giver, weights=asked, minlength=len(cells))
            most = np.divide(spare, total, out=np.ones(len(cells)), where=total > spare)
            moved = asked * most[giver]
            if not np.any(moved > _ROUNDING):
                break
            contents -= np.bincount(giver, weights=moved, minlength=len(cells))
            to = np.searchsorted(cells, takers)[taker]
            contents += np.bincount(to, weights=moved, minlength=len(cells))
        least = share / 6.0
        added = float(np.maximum(least - contents, 0.0).sum())
        return cells, np.maximum(contents, least), added

    def _needed(self, cells: IndexArray, share: float) -> FloatArray:
        faces = np.zeros(len(cells), dtype=np.float64)
        for step in _STEPS_BY_KIND[0]:
            faces[self.next_to(cells, step)[1]] += 1.0
        return share * faces / 6.0
