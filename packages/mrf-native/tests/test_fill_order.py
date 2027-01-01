"""The order of filling: hand answers, and a plain Python reference in exact fractions.

Drawings show a vertical section, the top row on top: ``.`` is metal, ``#`` is mold and ``I`` is a
metal cell with an inlet. All numbers are cells.
"""

import math
from collections.abc import Sequence
from fractions import Fraction

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import fill_order

type Cell = tuple[int, int, int]


# --- the reference -----------------------------------------------------------------------------


class Reference:
    """The rules of ``fill_order.hpp``, from the state of the cells alone.

    It knows no pools and no tree: after every filled layer of any pool, each stream is followed
    again. Much slower than the native code, and every number is exact.
    """

    def __init__(self, metal: NDArray[np.bool_]) -> None:
        self.metal = {(int(k), int(i), int(j)) for k, i, j in np.argwhere(metal)}
        self.full: set[Cell] = set()
        self.half: dict[Cell, Fraction] = {}
        self.fill: dict[Cell, Fraction] = {}

    def beside(self, cell: Cell) -> list[Cell]:
        k, i, j = cell
        around = [(k, i - 1, j), (k, i + 1, j), (k, i, j - 1), (k, i, j + 1)]
        return [c for c in around if c in self.metal]

    def body(self, cell: Cell) -> set[Cell]:
        """The connected full cells around a full cell."""
        found, way = {cell}, [cell]
        while way:
            here = way.pop()
            k, i, j = here
            for c in [*self.beside(here), (k - 1, i, j), (k + 1, i, j)]:
                if c in self.full and c not in found:
                    found.add(c)
                    way.append(c)
        return found

    def surface(self, start: Sequence[Cell]) -> tuple[set[Cell], list[Cell]]:
        """The floors and full pools connected to ``start`` in its layer, and the open cells beside
        them, one for each face."""
        found: set[Cell] = set()
        edge: list[Cell] = []
        way: list[Cell] = []

        def enter(cell: Cell) -> None:
            below = (cell[0] - 1, cell[1], cell[2])
            if cell in found:
                return
            if below in self.metal and below not in self.full:
                edge.append(cell)
                return
            found.add(cell)
            way.append(cell)

        for cell in start:
            enter(cell)
        while way:
            cell = way.pop()
            below = (cell[0] - 1, cell[1], cell[2])
            if below in self.full:
                for k, i, j in self.body(below):
                    if k == cell[0] - 1 and (k + 1, i, j) in self.metal:
                        enter((k + 1, i, j))
            for c in self.beside(cell):
                enter(c)
        return found, edge

    def rest(self, cell: Cell) -> Cell | None:
        """Where metal at a cell comes to lie: on a floor or a surface; ``None`` without room."""
        if cell in self.full:
            body = self.body(cell)
            top = max(k for k, _, _ in body)
            above = [(k + 1, i, j) for k, i, j in body if k == top and (k + 1, i, j) in self.metal]
            return min(above, default=None)
        k, i, j = cell
        while (k - 1, i, j) in self.metal and (k - 1, i, j) not in self.full:
            k -= 1
        return (k, i, j)

    def streams(
        self, inlets: Sequence[Cell], shares: Sequence[Fraction]
    ) -> dict[frozenset[Cell], Fraction]:
        """The surfaces that rise now, each with its share of the metal."""
        rising: dict[frozenset[Cell], Fraction] = {}
        waiting: dict[Cell, Fraction] = {}
        for inlet, share in zip(inlets, shares, strict=True):
            cell = self.rest(inlet)
            if cell is not None:
                waiting[cell] = waiting.get(cell, Fraction(0)) + share
        while waiting:
            start = max(waiting)  # the highest one: nothing can come to it from the others
            share = waiting.pop(start)
            found, edge = self.surface([start])
            if not edge:
                key = frozenset(found)
                rising[key] = rising.get(key, Fraction(0)) + share
            for c in edge:
                cell = self.rest(c)
                assert cell is not None
                waiting[cell] = waiting.get(cell, Fraction(0)) + share / len(edge)
        return rising

    def run(self, inlets: Sequence[Cell], shares: Sequence[Fraction]) -> dict[Cell, Fraction]:
        poured = Fraction(0)
        while True:
            rising = self.streams(inlets, shares)
            if not rising:
                return self.half
            level = {cells: self.fill.get(min(cells), Fraction(0)) for cells in rising}
            step = min(len(cells) * (1 - level[cells]) / share for cells, share in rising.items())
            for cells, share in rising.items():
                after = level[cells] + step * share / len(cells)
                for cell in cells:
                    if level[cells] < Fraction(1, 2) <= after:
                        self.half[cell] = (
                            poured + (Fraction(1, 2) - level[cells]) * len(cells) / share
                        )
                    self.fill[cell] = after
                    if after == 1:
                        self.full.add(cell)
            poured += step


def run(
    metal: NDArray[np.bool_], inlets: Sequence[Cell], shares: Sequence[float] | None = None
) -> tuple[NDArray[np.float64], int, float]:
    parts = shares if shares is not None else [1.0 / len(inlets)] * len(inlets)
    cells = np.array([np.ravel_multi_index(c, metal.shape) for c in inlets], dtype=np.int64)
    reached, fall, refused = fill_order(metal, cells, np.array(parts, dtype=np.float64))
    return reached.reshape(metal.shape), fall, refused


def drawn(picture: str) -> tuple[NDArray[np.bool_], list[Cell]]:
    rows = [line.strip() for line in picture.split()][::-1]
    text = np.array([list(row) for row in rows])[:, None, :]
    return np.ascontiguousarray(text != "#"), [
        (int(k), int(i), int(j)) for k, i, j in np.argwhere(text == "I")
    ]


# --- hand answers ------------------------------------------------------------------------------


def test_a_chain_of_basins_fills_one_after_the_other() -> None:
    metal, inlets = drawn(
        """
        #I.........#
        #..#..######
        #..#..##..##
        #..#..##..##
        """
    )
    # The third basin hangs on nothing: it is separate, and stays empty.
    reached, _, refused = run(metal, inlets)
    assert np.isnan(reached[:2, 0, 8:10]).all()
    # First basin 6 cells, then the second 6, then the row of 10 above both.
    assert reached[:, 0, 1].tolist() == [1.0, 3.0, 5.0, 17.0]
    assert reached[:, 0, 4].tolist() == [7.0, 9.0, 11.0, 17.0]
    assert reached[3, 0, 10] == 17.0
    assert refused == 0.0


def test_three_basins_with_falling_rims() -> None:
    metal, inlets = drawn(
        """
        #I.#####
        #....###
        #..#...#
        #..#.#.#
        """
    )
    reached, fall, _ = run(metal, inlets)
    # Layers 0 and 1 of the first basin hold 2 each. Then metal goes over the rim into the second,
    # (1 cell), over its lower rim into the third (1 cell); both rise together by 3 cells.
    assert reached[:2, 0, 1].tolist() == [1.0, 3.0]
    assert reached[0, 0, 4] == 4.5
    assert reached[0, 0, 6] == 5.5
    assert reached[1, 0, 4:7].tolist() == [7.5] * 3
    assert reached[2, 0, 1:5].tolist() == [11.0] * 4
    assert reached[3, 0, 1:3].tolist() == [14.0] * 2
    assert fall == 3


def test_two_basins_over_a_rim() -> None:
    metal, inlets = drawn(
        """
        #.......#
        #...#...#
        #...#...#
        #I..#...#
        """
    )
    reached, fall, _ = run(metal, inlets)
    assert reached[:, 0, 1].tolist() == [1.5, 4.5, 7.5, 21.5]
    assert reached[:, 0, 7].tolist() == [10.5, 13.5, 16.5, 21.5]
    assert fall == 3  # from the rim to the empty floor of the second basin


def test_both_legs_of_a_u_rise_together() -> None:
    metal, inlets = drawn(
        """
        #I##.#
        #.##.#
        #.##.#
        #....#
        """
    )
    reached, _, _ = run(metal, inlets)
    assert reached[0, 0, 1:5].tolist() == [2.0] * 4
    assert reached[1:, 0, 1].tolist() == reached[1:, 0, 4].tolist() == [5.0, 7.0, 9.0]


def test_a_pocket_in_the_floor_fills_first() -> None:
    metal, inlets = drawn(
        """
        #I....#
        ####.##
        ####.##
        """
    )
    reached, fall, _ = run(metal, inlets)
    assert reached[:2, 0, 4].tolist() == [0.5, 1.5]
    assert reached[2, 0, 1:6].tolist() == [4.5] * 5
    assert fall == 2


@pytest.mark.parametrize("width", [8, 9, 16])
def test_metal_on_the_middle_of_a_core_goes_to_both_sides_alike(width: int) -> None:
    height = width
    x = np.arange(width) + 0.5 - width / 2
    z = np.arange(height) + 0.5 - height / 2
    core = (x[None, :] ** 2 + z[:, None] ** 2) < (0.3 * width) ** 2
    metal = np.repeat(~core[:, None, :], 3, axis=1)
    for column in {(width - 1) // 2, width // 2}:
        reached, _, _ = run(metal, [(height - 1, 1, column)])
        np.testing.assert_allclose(reached, reached[:, :, ::-1], rtol=1e-12)
    # One pool from the floor on: the lowest layer is full after its own cells.
    assert reached[0, 0, 0] == pytest.approx(1.5 * width)


def test_a_wall_in_the_middle_shares_the_metal_by_symmetry() -> None:
    metal, inlets = drawn(
        """
        #...I...#
        #...#...#
        #...#...#
        """
    )
    reached, _, _ = run(metal, inlets)
    assert reached[0, 0, 1:4].tolist() == reached[0, 0, 5:8].tolist() == [3.0] * 3


def test_two_streams_on_a_shelf_with_two_pockets_fill_everything() -> None:
    """The shape that the prototype of the study refused to fill."""
    metal, inlets = drawn(
        """
        #####I#####
        #.........#
        #.#######.#
        #.#######.#
        #.#######.#
        #.........#
        ###.##.####
        """
    )
    reached, _, refused = run(metal, inlets)
    assert not np.isnan(reached[metal]).any()
    # The last cell is the inlet: all others are full before it.
    assert reached[6, 0, 5] == metal.sum() - 0.5
    assert refused == 0.0


def test_metal_that_finds_no_room_is_counted() -> None:
    metal, _ = drawn(
        """
        #.#...#
        #.#...#
        """
    )
    reached, _, refused = run(metal, [(1, 0, 1), (1, 0, 3)])
    # Each inlet brings half. The left body, 2 cells, is full after 4; the right one, 6, after 12.
    assert reached[:, 0, 1].tolist() == [1.0, 3.0]
    assert reached[:, 0, 3].tolist() == [3.0, 9.0]
    assert refused == 4.0


def test_metal_outside_the_reach_of_the_inlet_is_nan() -> None:
    metal, inlets = drawn("#I.#..#")
    reached, _, _ = run(metal, inlets)
    assert reached[0, 0, 1:3].tolist() == [1.0, 1.0]
    assert np.isnan(reached[0, 0, [0, 3, 4, 5, 6]]).all()


# --- the reference on random castings ----------------------------------------------------------


def cavity(seed: int) -> tuple[NDArray[np.bool_], list[Cell], list[Fraction]]:
    rng = np.random.default_rng(seed)
    shape = tuple(int(n) for n in rng.integers(2, 8, 3))
    metal = np.ascontiguousarray(rng.random(shape) > rng.uniform(0.05, 0.5))
    metal[-1, 0, 0] = True
    cells = [(int(k), int(i), int(j)) for k, i, j in np.argwhere(metal)]
    count = min(int(rng.integers(1, 4)), len(cells))
    inlets = [cells[int(n)] for n in rng.choice(len(cells), count, replace=False)]
    weights = [int(n) for n in rng.integers(1, 5, count)]
    return metal, inlets, [Fraction(w, sum(weights)) for w in weights]


@pytest.mark.parametrize("seed", range(150))
def test_random_castings_fill_as_the_reference_says(seed: int) -> None:
    metal, inlets, shares = cavity(seed)
    expected = np.full(metal.shape, math.nan)
    for cell, poured in Reference(metal).run(inlets, shares).items():
        expected[cell] = float(poured)
    reached, _, _ = run(metal, inlets, [float(s) for s in shares])
    np.testing.assert_allclose(reached, expected, rtol=1e-11)


@pytest.mark.parametrize("seed", range(150, 200))
def test_turned_and_mirrored_castings_fill_alike(seed: int) -> None:
    metal, inlets, shares = cavity(seed)
    parts = [float(s) for s in shares]
    reached, fall, _ = run(metal, inlets, parts)
    turned = np.ascontiguousarray(metal.transpose(0, 2, 1)[:, ::-1])
    moved = [(k, metal.shape[2] - 1 - j, i) for k, i, j in inlets]
    other, other_fall, _ = run(turned, moved, parts)
    np.testing.assert_allclose(other[:, ::-1].transpose(0, 2, 1), reached, rtol=1e-11)
    assert other_fall == fall


@pytest.mark.parametrize("seed", range(200, 230))
def test_every_cell_of_the_metal_is_paid_for(seed: int) -> None:
    """With one inlet the last level is reached when all other metal is in place."""
    metal, inlets, _ = cavity(seed)
    reached, _, refused = run(metal, inlets[:1])
    last = np.nanmax(reached)
    wet = int(np.isfinite(reached).sum())
    assert last + int((reached == last).sum()) / 2 == pytest.approx(wet, rel=1e-12)
    assert refused == 0.0


# --- the arguments -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("inlets", "shares", "message"),
    [
        ([0], [1.0], "cell of the metal"),
        ([99], [1.0], "cell of the metal"),
        ([-1], [1.0], "cell of the metal"),
        ([], [], "add up to 1"),
        ([1], [0.5], "add up to 1"),
        ([1, 2], [1.0, 0.0], "positive"),
        ([1], [math.nan], "positive"),
    ],
)
def test_wrong_inlets_are_refused(inlets: list[int], shares: list[float], message: str) -> None:
    metal, _ = drawn("#..#")
    with pytest.raises(ValueError, match=message):
        fill_order(metal, np.array(inlets, dtype=np.int64), np.array(shares, dtype=np.float64))
