"""The numbers of ``docs/measurements/feeding-from-simulation.md``.

Usage::

    uv run python tools/feeding_study.py PART [PART ...]
    uv run python tools/feeding_study.py sweep --share 0/3 --out sweep0.json
    uv run python tools/feeding_study.py sweep-report sweep0.json sweep1.json sweep2.json

**Every material and every shrinkage here is fictitious.** The parts take up to a minute each:
``box``, ``risers``, ``pipe``, ``bosses``, ``split``, ``height``, ``grid``, ``grid-fine`` (some
minutes), ``sinking``, ``feed-heat``, ``limit``, ``length``. ``sweep`` freezes invented castings
with risers of rising size and takes about fifteen minutes for each of three shares. ``decision``
does so for castings on which the modulus of a zone is weak (#2209, #2527); ``decision-report``
prints it.

Lengths are printed in millimeters and volumes in cubic centimeters; the program calculates in SI
units.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mrfoundry.rules.riser import riser_feed_volume_check
from mrfoundry.solid import LiquidRegions, build_enthalpy_table

cases: Any = importlib.import_module("feeding_cases")
prototype: Any = importlib.import_module("feeding_prototype")
coupled: Any = importlib.import_module("feeding_coupled")
Donor, Moving = prototype.Donor, prototype.Moving
Model, Observer = prototype.FeedingModel, prototype.FeedingObserver
C, R = cases.CASTING, cases.RISER
SHRINKAGE = cases.SHRINKAGE
TOTAL = 1.0 - (1.0 - SHRINKAGE.solidification) * (1.0 - SHRINKAGE.liquid_per_k * 50.0)
"""Shrinkage from the pouring temperature to solid, over the poured volume."""

VARIANTS: dict[str, Any] = {
    "bookkeeping": Model(SHRINKAGE, Donor.BOOKKEEPING),
    "highest, slurry": Model(SHRINKAGE, Donor.HIGHEST, Moving.SLURRY),
    "highest, liquid only": Model(SHRINKAGE, Donor.HIGHEST, Moving.LIQUID),
    "riser first, slurry": Model(SHRINKAGE, Donor.RISER_FIRST, Moving.SLURRY),
    "highest, slurry, limit 0.7": Model(SHRINKAGE, Donor.HIGHEST, Moving.SLURRY, 0.7),
}
H_M = 0.005
CUBE = cases.blocks((C, (0, 0, 0), (12, 12, 12)))
MM, CM3 = 1e3, 1e6
PIPE_AREA_M2 = 1e-4
"""Void area in a layer of the riser that counts as the pipe, for its depth. Numerical."""


def table(head: Sequence[str], rows: Sequence[Sequence[object]]) -> None:
    """Print a Markdown table."""
    print("| " + " | ".join(head) + " |")
    print("|" + "---|" * len(head))
    for row in rows:
        print("| " + " | ".join(str(value) for value in row) + " |")
    print()


def freeze(case: Any, models: dict[str, Any], **kwargs: Any) -> tuple[Any, dict[str, Any]]:
    """The result of the solver and the finished ledger of every model."""
    every = kwargs.pop("every_steps", 4)
    more = kwargs.pop("observers", [])
    watching = {name: Observer(model, every, name) for name, model in models.items()}
    result = cases.run(case, [*watching.values(), *more], **kwargs)
    return result, {name: observer.ledger for name, observer in watching.items()}


def last_solid_s(case: Any, result: Any, number: int) -> float:
    """When the last cell of the casting or the riser is solid."""
    return float(np.nanmax(result.solidification_time_s[case.domain.material_ids == number]))


def on_cube(diameter: float, height: int, *, h_m: float = H_M, square: bool = False) -> Any:
    """The cube of 60 mm with a riser, sizes in cells of 5 mm."""
    metal = cases.with_riser(CUBE, (6.0, 6.0), diameter, height, square=square)
    return cases.mold(f"{diameter:g} x {height}", metal, h_m, 8, open_top=True)


def pipe_row(name: str, ledger: Any, parts: int = 1) -> list[object]:
    """Volumes and depths of one ledger."""
    pipe = prototype.riser_pipe(ledger)
    return [
        name,
        f"{parts * pipe.riser_void_m3 * CM3:.2f}",
        f"{parts * pipe.casting_void_m3 * CM3:.3f}",
        f"{parts * pipe.late_void_m3 * CM3:.2f}",
        f"{pipe.sink_m * MM:.1f}",
        f"{pipe.margin_m * MM:.1f}",
        f"{abs(ledger.imbalance):.0e}",
    ]


PIPE_HEAD = ("variant", "void in riser", "void in casting", "late void", "sink", "margin", "loss")


# --- cases calculated by hand ---------------------------------------------------------------


def box() -> None:
    """A closed box: the void is the shrinkage."""
    rows = []
    for size in ((12, 12, 12), (24, 24, 4), (30, 6, 6)):
        metal = cases.blocks((C, (0, 0, 0), size))
        case = cases.mold("box", metal, H_M, 8, open_top=False)
        expected = math.prod(size) * H_M**3 * TOTAL
        for freezing_range_k in (50.0, 0.0):
            _, ledgers = freeze(case, VARIANTS, freezing_range_k=freezing_range_k)
            for name, ledger in ledgers.items():
                pipe = prototype.riser_pipe(ledger)
                total = pipe.casting_void_m3 + pipe.late_void_m3
                rows.append(
                    [
                        " x ".join(f"{n * 5}" for n in size),
                        f"{freezing_range_k:g}",
                        name,
                        f"{expected * CM3:.4f}",
                        f"{total * CM3:.4f}",
                        f"{total / expected - 1.0:+.0e}",
                    ]
                )
    table(("box, mm", "range, K", "variant", "by hand, cm3", "found, cm3", "difference"), rows)


def risers() -> None:
    """The cube with risers from large to too small."""
    for diameter, height in ((14, 16), (12, 12), (8, 10), (6, 6)):
        case = on_cube(diameter, height)
        result, ledgers = freeze(case, VARIANTS)
        metal = np.count_nonzero(np.isin(case.domain.material_ids, (C, R))) * H_M**3
        print(
            f"Riser {diameter * 5} mm wide, {height * 5} mm high. The casting is solid after "
            f"{last_solid_s(case, result, C):.0f} s, the riser after "
            f"{last_solid_s(case, result, R):.0f} s. All void by hand: "
            f"{metal * TOTAL * CM3:.2f} cm3.\n"
        )
        table(PIPE_HEAD, [pipe_row(name, ledger) for name, ledger in ledgers.items()])


def two_bosses(wall: int) -> Any:
    """Two cubes of 50 mm on a wall of ``wall`` cells; a riser stands on the first."""
    metal = cases.blocks(
        (C, (0, 0, 0), (10, 10, 10)), (C, (10, 0, 0), (8, 10, wall)), (C, (18, 0, 0), (10,) * 3)
    )
    metal = cases.with_riser(metal, (5.0, 5.0), 14, 14)
    return cases.mold(f"wall {wall}", metal, H_M, 8, open_top=True)


def bosses() -> None:
    """Two equal bosses on a thin wall, one with a riser, with the cut-off liquid as a check."""
    rows = []
    for wall in (2, 4, 6, 8, 10):
        case = two_bosses(wall)
        regions = LiquidRegions()
        model = {"": Model(SHRINKAGE)}
        result, ledgers = freeze(case, model, observers=[regions], every_steps=1)
        ledger = ledgers[""]
        x = np.unravel_index(ledger.cells, case.domain.shape)[0] * H_M
        boss_x = float(np.max(x)) + H_M - 10 * H_M  # it ends where the metal ends
        found = float(np.sum(ledger.open_void()[x >= boss_x - 1e-9])) * H_M**3
        cut = [
            event
            for region in regions.result.isolated_regions
            for event in region.isolations
            if event.cause == "cut_off" and event.centroid_m[0] > boss_x
        ]
        if cut:
            first = max(cut, key=lambda event: event.cell_count)
            at_cut, _ = freeze(case, {}, end_time_s=first.time_s)
            fraction = at_cut.outputs[-1].solid_fraction
            late = np.zeros(case.domain.shape, dtype=np.bool_)
            late[round(boss_x / H_M) :] = True
            late &= np.isfinite(fraction) & (fraction < 1.0)
            by_hand = SHRINKAGE.solidification * float(np.sum(1.0 - fraction[late])) * H_M**3
            when, left = f"{first.time_s:.0f}", f"{by_hand * CM3:.2f}"
        else:
            when, left = "never", "0"
        rows.append(
            [
                wall * 5,
                f"{last_solid_s(case, result, C):.0f}",
                when,
                left,
                f"{found * CM3:.2f}",
                f"{100 * found / (1000 * H_M**3):.2f} %",
            ]
        )
    table(
        (
            "wall, mm",
            "casting solid, s",
            "boss cut off, s",
            "by hand, cm3",
            "void in the boss, cm3",
            "share of the boss",
        ),
        rows,
    )


def split() -> None:
    """A closed dumbbell with unequal ends: the parts share the shrinkage after the split."""
    metal = cases.blocks(
        (C, (0, 0, 0), (12, 12, 12)), (C, (12, 4, 4), (8, 4, 4)), (C, (20, 2, 2), (8, 8, 8))
    )
    case = cases.mold("dumbbell", metal, H_M, 8, open_top=False)
    total = np.count_nonzero(metal) * H_M**3 * TOTAL * CM3
    _, ledgers = freeze(case, VARIANTS)
    rows = []
    for name, ledger in ledgers.items():
        void = (ledger.open_void() + ledger.late_void()) * H_M**3 * CM3
        x = np.unravel_index(ledger.cells, case.domain.shape)[0] - 8
        parts = [float(np.sum(void[part])) for part in (x < 12, (x >= 12) & (x < 20), x >= 20)]
        rows.append([name, *(f"{part:.3f}" for part in parts), f"{sum(parts):.3f}", f"{total:.3f}"])
    table(("variant", "large end", "neck", "small end", "sum, cm3", "by hand, cm3"), rows)


def high_boss() -> Any:
    """A boss of 100 mm beside a lower block of 40 mm with a riser of 30 mm."""
    metal = np.zeros((26, 10, 20), dtype=np.uint8)
    metal[:10] = C
    metal[10:, :, :8] = C
    metal[16:, :, 8:14] = R
    return cases.mold("high boss", metal, H_M, 8, open_top=False)


def height() -> None:
    """A boss higher than the riser: who gives the metal?"""
    case = high_boss()
    _, ledgers = freeze(case, VARIANTS)
    rows = []
    for name, ledger in ledgers.items():
        z = ledger.height
        x = np.unravel_index(ledger.cells, case.domain.shape)[0] - 8
        void = ledger.open_void() * H_M**3 * CM3
        rows.append(
            [
                name,
                f"{ledger.booked_on_riser * H_M**3 * CM3 + float(np.sum(void[ledger.riser])):.2f}",
                f"{float(np.sum(void[x < 10])):.2f}",
                f"{float(np.sum(void[(x >= 10) & ~ledger.riser])):.2f}",
                f"{int(z.max()) * 5 + 5}",
            ]
        )
    table(("variant", "riser, cm3", "high boss, cm3", "rest, cm3", "top of the boss, mm"), rows)


def slab_pipe(columns: int) -> Any:
    """Depth of the pipe over the height in half the columns of a slab that freezes from its sides.

    No thermal run: the columns freeze in turn, so the depth has a formula.
    """
    rows = 2 * columns
    ids = np.full((columns, 1, rows), R, dtype=np.uint8)
    domain = cases.MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01,) * 3, cases.TABLE)
    alloy = build_enthalpy_table(cases.materials(0.0)["fictitious_alloy"])
    solid, liquid = alloy.fully_solid_enthalpy_j_per_m3, alloy.fully_liquid_enthalpy_j_per_m3
    assert solid is not None
    assert liquid is not None
    enthalpy = np.full(ids.shape, liquid)
    model = Model(prototype.Shrinkage(SHRINKAGE.solidification, 0.0))
    ledger = prototype.FeedingLedger(
        domain, alloy, np.arange(ids.size), enthalpy.reshape(-1), model
    )
    for column in range(columns // 2):
        enthalpy[[column, -1 - column]] = solid
        ledger.advance(enthalpy.reshape(-1))
    return np.mean(ledger.open_void().reshape(ids.shape), axis=(1, 2))[: columns // 2]


def pipe() -> None:
    """The pipe of a slab against h = H * (w / W) ** (b / (1 - b))."""
    beta = SHRINKAGE.solidification
    rows = []
    for columns in (10, 20, 40, 80, 160):
        found = slab_pipe(columns)
        width = 1.0 - (np.arange(found.size) + 0.5) * 2.0 / columns
        by_hand = 1.0 - width ** (beta / (1.0 - beta))
        at_half = float(np.interp(0.5, width[::-1], found[::-1]))
        error = float(np.max(np.abs(found - by_hand)[:-1]))
        rows.append(
            [columns, f"{at_half:.4f}", f"{found[-1]:.3f}", f"{by_hand[-1]:.3f}", f"{error:.4f}"]
        )
    exact = 1.0 - 0.5 ** (beta / (1.0 - beta))
    print(f"By hand the depth where half the width is left is {exact:.4f} of the height.\n")
    table(
        (
            "cells across",
            "depth at half width",
            "depth of the tip",
            "tip by hand",
            "largest error beside the tip",
        ),
        rows,
    )


# --- grid, sinking level, limit fraction, length --------------------------------------------


def _grid(factors: Sequence[int]) -> None:
    rows = []
    for name, wide, high in (("large", 14, 16), ("just enough", 12, 12), ("too small", 8, 10)):
        for k in factors:
            cube = cases.blocks((C, (0, 0, 0), (12 * k,) * 3))
            metal = cases.with_riser(cube, (6.0 * k,) * 2, wide * k, high * k)
            case = cases.mold(name, metal, H_M / k, 8 * k, open_top=True, quarter=True)
            chosen = {n: VARIANTS[n] for n in ("highest, slurry", "highest, liquid only")}
            result, ledgers = freeze(case, chosen, every_steps=8)
            for variant, ledger in ledgers.items():
                pipe = prototype.riser_pipe(ledger)
                rows.append(
                    [
                        f"{wide * 5} x {high * 5}",
                        f"{5 / k:.2f}",
                        variant,
                        f"{last_solid_s(case, result, C):.0f}",
                        f"{last_solid_s(case, result, R):.0f}",
                        f"{4 * pipe.riser_void_m3 * CM3:.2f}",
                        f"{4 * pipe.casting_void_m3 * CM3:.3f}",
                        f"{pipe.sink_m * MM:.1f}",
                        f"{prototype.pipe_depth_m(ledger, PIPE_AREA_M2 / 4) * MM:.1f}",
                    ]
                )
    table(
        (
            "riser, mm",
            "voxel, mm",
            "variant",
            "casting, s",
            "riser, s",
            "void in riser",
            "void in casting",
            "sink",
            "depth at 1 cm2",
        ),
        rows,
    )


def grid() -> None:
    """Voxels of 5 and 2.5 mm."""
    _grid((1, 2))


def grid_fine() -> None:
    """Voxels of 1.67 mm."""
    _grid((3,))


def sinking() -> None:
    """The run with and without the cells that ran empty."""
    rows = []
    model = Model(SHRINKAGE)
    for diameter, height in ((14, 16), (12, 12), (8, 10)):
        case = on_cube(diameter, height)
        for label, top, wall, remove in (
            ("stays full", None, 0.0, False),
            ("sinks, pipe insulated", None, 0.0, True),
            ("sinks, pipe loses 100 W/(m2 K)", None, 100.0, True),
        ):
            found = coupled.coupled_run(case, model, top=top, pipe_w_per_m2_k=wall, remove=remove)
            riser = found.ledger.riser
            pipe = prototype.riser_pipe(found.ledger)
            rows.append(
                [
                    f"{diameter * 5} x {height * 5}",
                    label,
                    f"{np.nanmax(found.solid_s[~riser]):.0f}",
                    f"{np.nanmax(found.solid_s[riser]):.0f}",
                    f"{pipe.casting_void_m3 * CM3:.3f}",
                    f"{pipe.sink_m * MM:.0f}",
                    f"{prototype.pipe_depth_m(found.ledger, PIPE_AREA_M2) * MM:.0f}",
                ]
            )
    table(
        (
            "riser, mm",
            "riser metal",
            "casting solid, s",
            "riser solid, s",
            "void in casting, cm3",
            "sink, mm",
            "depth at 1 cm2, mm",
        ),
        rows,
    )


def feed_heat() -> None:
    """The heat of the feed metal: in the cells from the start, or never."""
    rows = []
    for diameter, height in ((14, 16), (12, 12), (8, 10)):
        case = on_cube(diameter, height)
        times = {}
        for label, factor in (("solver", 1.0), ("only the poured mass", 1.0 - TOTAL)):
            result, ledgers = freeze(case, {"": Model(SHRINKAGE)}, density_factor=factor)
            pipe = prototype.riser_pipe(ledgers[""])
            times[label] = (last_solid_s(case, result, C), last_solid_s(case, result, R))
            rows.append(
                [
                    f"{diameter * 5} x {height * 5}",
                    label,
                    f"{times[label][0]:.1f}",
                    f"{times[label][1]:.1f}",
                    f"{times[label][1] / times[label][0]:.3f}",
                    f"{pipe.casting_void_m3 * CM3:.3f}",
                    f"{pipe.sink_m * MM:.0f}",
                ]
            )
    table(
        (
            "riser, mm",
            "mass of a cell",
            "casting solid, s",
            "riser solid, s",
            "ratio",
            "void in casting, cm3",
            "sink, mm",
        ),
        rows,
    )


def limit() -> None:
    """The limit fraction of solid, for the riser that just suffices and one that does not."""
    rows = []
    for diameter, height in ((12, 12), (8, 10)):
        case = on_cube(diameter, height)
        models = {
            f"{at:g}/{moving}": Model(SHRINKAGE, Donor.HIGHEST, moving, at)
            for at in (1.0, 0.9, 0.7, 0.5, 0.3)
            for moving in Moving
        }
        _, ledgers = freeze(case, models)
        for name, ledger in ledgers.items():
            at, moving = name.split("/")
            row = pipe_row(moving, ledger)
            rows.append([f"{diameter * 5} x {height * 5}", at, *row[:-1]])
    table(("riser, mm", "limit", *PIPE_HEAD[:-1]), rows)


def steps() -> None:
    """Fewer steps of the ledger than of the run: what does that cost?"""
    rows = []
    chosen = {n: VARIANTS[n] for n in ("highest, slurry", "highest, liquid only")}
    for diameter, height in ((12, 12), (8, 10), (6, 6)):
        case = on_cube(diameter, height)
        for every in (1, 4, 8, 32):
            _, ledgers = freeze(case, chosen, every_steps=every)
            voids = [prototype.riser_pipe(ledger).casting_void_m3 for ledger in ledgers.values()]
            size = f"{diameter * 5} x {height * 5}"
            rows.append([size, every, *(f"{void * CM3:.3f}" for void in voids)])
    table(("riser, mm", "steps of the run per balance", *(f"{n}, cm3" for n in chosen)), rows)


def length() -> None:
    """A bar with a riser at one end: does the model know a feeding distance?"""
    rows = []
    for bar in (16, 32, 48):
        metal = cases.blocks((C, (0, 0, 0), (bar, 4, 4)))
        metal = cases.with_riser(metal, (4.0, 2.0), 10, 10)
        case = cases.mold("bar", metal, H_M, 6, open_top=True)
        _, ledgers = freeze(case, VARIANTS)
        for name, ledger in ledgers.items():
            pipe = prototype.riser_pipe(ledger)
            share = 100 * pipe.casting_void_m3 / (bar * 16 * H_M**3)
            rows.append([bar * 5, f"{bar / 4:g}", name, f"{share:.3f} %"])
    table(("bar of 20 x 20 mm, length", "length / thickness", "variant", "void in the bar"), rows)


# --- many invented castings -----------------------------------------------------------------

SWEEP_VARIANTS = {name: VARIANTS[name] for name in VARIANTS if name != "riser first, slurry"}


def invented(seed: int) -> tuple[str, Any, tuple[float, float], float, float]:
    """An invented casting in cells: kind, metal, place of the riser, modulus and volume.

    The modulus is that of the block under the riser, volume over cooling surface, without the
    faces where another block joins it. That is what the user guide tells the engineer to take.
    """
    rng = np.random.default_rng(seed)
    kind = ("block", "plate", "block on plate", "two bosses", "step")[seed % 5]
    a, b, c = (int(n) for n in rng.integers(6, 15, 3))
    parts: list[tuple[int, tuple[int, int, int], tuple[int, int, int]]] = []
    joined = 0
    if kind == "plate":
        a, b, c = int(rng.integers(16, 31)), int(rng.integers(16, 31)), int(rng.integers(4, 8))
    if kind == "block on plate":
        t = int(rng.integers(3, 6))
        wide, deep = a + int(rng.integers(8, 17)), b + int(rng.integers(0, 9))
        c = max(c, t + 4)
        parts.append((C, (0, 0, 0), (wide, deep, t)))
        joined = b * t + (a * t if deep > b else 0)
    elif kind == "two bosses":
        t, gap = int(rng.integers(3, 6)), int(rng.integers(4, 13))
        second = int(rng.integers(5, 10))
        parts.append((C, (a, 0, 0), (gap, b, t)))
        parts.append((C, (a + gap, 0, 0), (second, b, int(rng.integers(5, c + 1)))))
        joined = b * t
    elif kind == "step":
        low = int(rng.integers(3, max(4, c - 1)))
        parts.append((C, (a, 0, 0), (int(rng.integers(5, 13)), b, low)))
        joined = b * low
    parts.append((C, (0, 0, 0), (a, b, c)))
    metal = cases.blocks(*parts)
    surface = 2 * (a * b + b * c + a * c) - joined
    return kind, metal, (a / 2.0, b / 2.0), a * b * c / surface, float(np.count_nonzero(metal))


def sweep(share: str, out: Path) -> None:
    """Risers of rising size on invented castings; writes one record per run."""
    number, of = (int(part) for part in share.split("/"))
    records: list[dict[str, Any]] = []
    for seed in range(number, 60, of):
        kind, metal, center, modulus, volume = invented(seed)
        top_open = bool(seed % 2)
        for relative in (0.7, 0.85, 1.0, 1.15, 1.3, 1.5, 1.8):
            # A square riser with H = 1.5 D: V/A is D / 4 with an open top that loses no heat and
            # 1.5 D / 7 with a covered one. Nothing is lost through the foot.
            diameter = relative * modulus * (4.0 if top_open else 7.0 / 1.5)
            wide = max(2, 2 * round(diameter / 2.0))
            high = round(1.5 * wide)
            if records and records[-1]["seed"] == seed and records[-1]["wide"] == wide:
                continue
            with_riser = cases.with_riser(metal, center, wide, high, square=True)
            case = cases.mold(kind, with_riser, H_M, 7, open_top=top_open)
            result, ledgers = freeze(case, SWEEP_VARIANTS, every_steps=8)
            riser_volume = float(np.count_nonzero(with_riser == R))
            found = {}
            for name, ledger in ledgers.items():
                pipe = prototype.riser_pipe(ledger)
                found[name] = {
                    "casting_void_share": pipe.casting_void_m3 / (volume * H_M**3),
                    "riser_void_share": pipe.riser_void_m3 / (riser_volume * H_M**3),
                    "margin_share": pipe.margin_m / (high * H_M),
                    "imbalance": ledger.imbalance,
                }
            faces = 4 * wide * high + (0 if top_open else wide * wide)
            records.append(
                {
                    "seed": seed,
                    "kind": kind,
                    "open_top": top_open,
                    "wide": wide,
                    "high": high,
                    "casting_modulus": modulus,
                    "riser_modulus": wide * wide * high / faces,
                    "casting_volume": volume,
                    "riser_volume": riser_volume,
                    "casting_solid_s": last_solid_s(case, result, C),
                    "riser_solid_s": last_solid_s(case, result, R),
                    "variants": found,
                }
            )
            out.write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
        print(f"casting {seed} done", flush=True)


def decision_cases() -> list[dict[str, Any]]:
    """Castings on which the modulus of the whole zone is known to be weak, lengths in cells.

    ``block_modulus`` is the volume of the thick block over its surface without the faces where a
    wall joins it; ``zone_modulus`` takes the block and the walls that belong to it.
    """
    found = []
    # Voxels of 2.5 mm, quarter models. A block of 40 mm.
    for plate, t in ((48, 4), (80, 4), (48, 8), (80, 8)):
        low = (plate - 16) // 2
        metal = cases.blocks((C, (0, 0, 0), (plate, plate, t)), (C, (low, low, 0), (16, 16, 16)))
        volume = plate * plate * t + 16 * 16 * (16 - t)
        surface = 2 * plate * plate + 4 * plate * t + 4 * 16 * (16 - t)
        found.append(
            {
                "name": f"block 40 on plate {plate * 2.5:g} x {plate * 2.5:g} x {t * 2.5:g}",
                "metal": metal,
                "h_m": 0.0025,
                "centers": [(plate / 2.0, plate / 2.0)],
                "zone": volume / surface,
                "volume": volume,
                "block": 16**3 / (6 * 256 - 4 * 16 * t),
            }
        )
    for arm, t in ((16, 4), (32, 4), (16, 8), (32, 8)):
        wide = 16 + 2 * arm
        side = (wide - t) // 2
        metal = cases.blocks(
            (C, (0, side, 0), (wide, t, 16)),
            (C, (side, 0, 0), (t, wide, 16)),
            (C, (arm, arm, 0), (16, 16, 16)),
        )
        volume = 16**3 + 4 * arm * t * 16
        surface = 6 * 256 - 4 * t * 16 + 4 * (2 * arm * 16 + 2 * arm * t + t * 16)
        found.append(
            {
                "name": f"block 40 at the crossing of walls of {t * 2.5:g}, {arm * 2.5:g} long",
                "metal": metal,
                "h_m": 0.0025,
                "centers": [(wide / 2.0, wide / 2.0)],
                "zone": volume / surface,
                "volume": volume,
                "block": 16**3 / (6 * 256 - 4 * t * 16),
            }
        )
    # Voxels of 5 mm, whole models. Two blocks of 40 mm on a bar of 20 x 20 mm.
    for bar in (8, 20, 40):
        metal = cases.blocks(
            (C, (0, 0, 0), (8, 8, 8)), (C, (8, 2, 2), (bar, 4, 4)), (C, (8 + bar, 0, 0), (8, 8, 8))
        )
        for centers in ([(4.0, 4.0)], [(4.0, 4.0), (12.0 + bar, 4.0)]):
            many = "one riser" if len(centers) == 1 else "a riser on each"
            found.append(
                {
                    "name": f"two blocks 40 on a bar of 20 x 20 x {bar * 5}, {many}",
                    "metal": metal,
                    "h_m": 0.005,
                    "centers": centers,
                    # Half the casting: that is the zone when the bar is cut in the middle.
                    "volume": 1024 + 16 * bar,
                    "zone": (512 + 8 * bar) / (6 * 64 - 16 + 8 * bar),
                    "block": 512 / (6 * 64 - 16),
                }
            )
    # Two shapes of the study of thick parts (#2527); the thick step is 35 mm here instead of 36.
    across = np.arange(56) + 0.5 - 28.0
    radius = np.hypot(across[:, None], across[None, :])[:, :, None]
    up = np.arange(16)[None, None, :]
    disk = np.where((radius < 28.0) & (up < 4) | (radius < 8.8), C, 0).astype(np.uint8)
    found.append(
        {
            "name": "round boss 44 x 40 on a disk 140 x 10",
            "metal": disk,
            "h_m": 0.0025,
            "centers": [(28.0, 28.0)],
            "volume": np.pi * (28.0**2 * 4 + 8.8**2 * 12),
            "zone": (28.0**2 * 4 + 8.8**2 * 12) / (2 * 28.0**2 + 2 * 28.0 * 4 + 2 * 8.8 * 12),
            "block": 8.8**2 * 16 / (2 * 8.8**2 + 2 * 8.8 * 12),
        }
    )
    steps_of = (
        (C, (0, 0, 0), (30, 16, 2)),
        (C, (0, 0, 0), (20, 16, 4)),
        (C, (0, 0, 0), (10, 16, 7)),
    )
    found.append(
        {
            "name": "stepped plate 10, 20, 35",
            "metal": cases.blocks(*steps_of),
            "h_m": 0.005,
            "centers": [(5.0, 8.0)],
            "volume": 2080,
            "zone": 2080 / 1444,
            "block": 1120 / 620,
        }
    )
    return found


def decision(share: str, out: Path) -> None:
    """Risers of rising size on :func:`decision_cases`; one record per run."""
    number, of = (int(part) for part in share.split("/"))
    records = []
    for given in decision_cases()[number::of]:
        h_m, metal = given["h_m"], given["metal"]
        # A cell whose center lies on a face can fall on the wrong side: refuse such a grid.
        if abs(np.count_nonzero(metal) / given["volume"] - 1.0) > 0.01:
            raise ValueError(f"{given['name']}: the cells do not have the volume of the shape")
        quarter = h_m < 0.005
        for mm in range(15, 61, 5) if quarter else range(20, 71, 10):
            wide = round(mm * 1e-3 / h_m)
            high = round(1.5 * wide)
            if len(given["centers"]) == 2:
                shape = _both(metal, wide, high)
            else:
                shape = cases.with_riser(metal, given["centers"][0], wide, high, square=True)
            case = cases.mold("", shape, h_m, round(0.035 / h_m), open_top=True, quarter=quarter)
            chosen = {n: VARIANTS[n] for n in ("highest, slurry", "highest, liquid only")}
            result, ledgers = freeze(case, chosen, every_steps=8)
            volume = np.count_nonzero(metal) * h_m**3 / (4 if quarter else 1)
            records.append(
                {
                    "name": given["name"],
                    "width_m": wide * h_m,
                    "riser_modulus_m": wide * h_m / 4.0,
                    "zone_modulus_m": given["zone"] * h_m,
                    "block_modulus_m": given["block"] * h_m,
                    "casting_solid_s": last_solid_s(case, result, C),
                    "riser_solid_s": last_solid_s(case, result, R),
                    "void_share": {
                        name: prototype.riser_pipe(ledger).casting_void_m3 / volume
                        for name, ledger in ledgers.items()
                    },
                }
            )
            out.write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
        print(f"{given['name']} done", flush=True)


def _both(metal: Any, wide: int, high: int) -> Any:
    """The two blocks with a riser on each: one half with its riser and the mirror image of it."""
    left = metal[: metal.shape[0] // 2]
    half = cases.with_riser(left, (4.0, 4.0), wide, high, square=True)
    # A riser wider than the block grows over the low side only, because the bar goes on.
    return np.concatenate([half, np.flip(half, 0)], axis=0)


def decision_report(paths: Sequence[Path]) -> None:
    """The smallest riser that suffices, over the modulus of the zone and that of the block.

    The void allowed is a share of the whole casting, so a large plate makes it generous. The size
    at which riser and casting are solid together does not depend on that share.
    """
    records = [r for path in paths for r in json.loads(path.read_text(encoding="utf-8"))]
    sizes, small = [], []
    for name in dict.fromkeys(record["name"] for record in records):
        runs = sorted((r for r in records if r["name"] == name), key=lambda r: r["width_m"])
        zone, block = runs[0]["zone_modulus_m"], runs[0]["block_modulus_m"]

        def ratios(modulus: float, zone: float = zone, block: float = block) -> str:
            return f"{modulus * MM:.1f} ({modulus / zone:.2f}; {modulus / block:.2f})"

        row = [name, f"{zone * MM:.1f}", f"{block * MM:.1f}"]
        lead = [r["riser_solid_s"] / r["casting_solid_s"] for r in runs]
        moduli = [r["riser_modulus_m"] for r in runs]
        late = max((i for i, value in enumerate(lead) if value < 1.0), default=-1)
        if late < 0:
            row.append("below the scan")
        elif late + 1 == len(runs):
            row.append("above the scan")
        else:
            row.append(
                ratios(float(np.interp(1.0, lead[late : late + 2], moduli[late : late + 2])))
            )
        for variant, allowed in (
            ("highest, slurry", 1e-3),
            ("highest, slurry", 1e-4),
            ("highest, liquid only", 1e-4),
        ):
            good = None
            for record in reversed(runs):
                if record["void_share"][variant] > allowed:
                    break
                good = record
            least = 100 * min(r["void_share"][variant] for r in runs)
            row.append(ratios(good["riser_modulus_m"]) if good else f"none (best {least:.2f} %)")
        sizes.append(row)
        for of, base in (("zone", zone), ("block", block)):
            pick = next((r for r in runs if r["riser_modulus_m"] >= 1.2 * base - 1e-9), runs[-1])
            void = " to ".join(f"{100 * v:.3f}" for v in pick["void_share"].values())
            small.append(
                [
                    name,
                    of,
                    f"{pick['riser_modulus_m'] * MM:.1f}",
                    f"{pick['riser_solid_s'] / pick['casting_solid_s']:.2f}",
                    f"{void} %",
                ]
            )
    print("Riser modulus in mm (over that of the zone; over that of the block).\n")
    table(
        (
            "casting, mm",
            "M zone, mm",
            "M block, mm",
            "solid together",
            "slurry, 0.1 %",
            "slurry, 0.01 %",
            "liquid only, 0.01 %",
        ),
        sizes,
    )
    print("The first riser of the scan with 1.2 times the modulus of the zone or of the block.\n")
    head = ("casting, mm", "1.2 times", "riser, mm", "riser time / casting time", "void in casting")
    table(head, small)


def _smallest(runs: list[dict[str, Any]], variant: str, limit: float) -> dict[str, Any] | None:
    """The smallest riser from which on no larger one leaves more void than ``limit``."""
    good = None
    for record in reversed(runs):
        if record["variants"][variant]["casting_void_share"] > limit:
            break
        good = record
    return good


def _quartiles(values: Sequence[float]) -> str:
    if not values:
        return "-"
    low, middle, high = np.quantile(values, (0.0, 0.5, 1.0))
    return f"{middle:.2f} ({low:.2f} to {high:.2f})"


FICTITIOUS_EFFICIENCY = 0.3
"""Largest share of the riser that the pipe may take, for the volume rule. TODO(source)."""


def _volume_suffices(record: dict[str, Any]) -> bool:
    """The verdict of the volume rule on a run of the sweep."""
    return riser_feed_volume_check(
        record["riser_volume"],
        record["casting_volume"],
        feed_efficiency=FICTITIOUS_EFFICIENCY,
        feed_efficiency_source_keys=(),
        shrinkage=TOTAL,
        shrinkage_source_keys=(),
    ).value.sufficient


def sweep_report(paths: Sequence[Path]) -> None:
    """What the model asks for against what the rules ask for."""
    records = [r for path in paths for r in json.loads(path.read_text(encoding="utf-8"))]
    castings: dict[int, list[dict[str, Any]]] = {}
    for record in sorted(records, key=lambda r: (r["seed"], r["wide"])):
        castings.setdefault(record["seed"], []).append(record)
    kinds = sorted({record["kind"] for record in records})
    loss = max(abs(v["imbalance"]) for r in records for v in r["variants"].values())
    print(f"{len(castings)} castings, {len(records)} runs, largest loss of metal {loss:.0e}.\n")

    print("Riser modulus over casting modulus of the smallest riser that suffices.\n")
    rows = []
    for limit in (1e-2, 1e-3, 1e-4):
        for variant in SWEEP_VARIANTS:
            row: list[object] = [f"{100 * limit:g} %", variant]
            for kind in kinds:
                runs = [r for r in castings.values() if r[0]["kind"] == kind]
                found = [_smallest(r, variant, limit) for r in runs]
                ratios = [r["riser_modulus"] / r["casting_modulus"] for r in found if r]
                never = sum(r is None for r in found)
                row.append(_quartiles(ratios) + (f", {never} never" if never else ""))
            rows.append(row)
    table(("void allowed", "variant", *kinds), rows)

    print("Share of the riser that is void at that size (0.1 % allowed).\n")
    rows = []
    for variant in SWEEP_VARIANTS:
        row = [variant]
        for kind in kinds:
            runs = [r for r in castings.values() if r[0]["kind"] == kind]
            found = [_smallest(r, variant, 1e-3) for r in runs]
            row.append(_quartiles([r["variants"][variant]["riser_void_share"] for r in found if r]))
        rows.append(row)
    table(("variant", *kinds), rows)

    print(
        f"Every run judged by the rules (modulus margin, volume with an efficiency of "
        f"{FICTITIOUS_EFFICIENCY:g}, both fictitious) and by the model (highest, slurry; at most "
        "0.1 % void in the casting).\n"
    )
    rows = []
    for margin in (1.0, 1.2):
        for kind in kinds:
            count = {(rule, model): 0 for rule in (True, False) for model in (True, False)}
            by_modulus = by_volume = 0
            for record in records:
                if record["kind"] != kind:
                    continue
                thick = record["riser_modulus"] >= margin * record["casting_modulus"]
                volume = _volume_suffices(record)
                found = record["variants"]["highest, slurry"]["casting_void_share"] <= 1e-3
                count[thick and volume, found] += 1
                by_modulus += found and not thick
                by_volume += found and thick and not volume
            rows.append(
                [
                    f"{margin:g}",
                    kind,
                    count[True, True],
                    count[False, False],
                    count[True, False],
                    count[False, True],
                    by_modulus,
                    by_volume,
                ]
            )
    table(
        (
            "margin",
            "casting",
            "both enough",
            "both too small",
            "rules enough, model not",
            "model enough, rules not",
            "of these: modulus",
            "volume only",
        ),
        rows,
    )
    print("Runs in which the rules are content (margin 1.2) and the model is not:\n")
    for record in records:
        ratio = record["riser_modulus"] / record["casting_modulus"]
        void = record["variants"]["highest, slurry"]["casting_void_share"]
        if ratio >= 1.2 and _volume_suffices(record) and void > 1e-3:
            print(
                f"- casting {record['seed']} ({record['kind']}), modulus ratio {ratio:.2f}, void "
                f"{100 * void:.2f} %, casting solid {record['casting_solid_s']:.0f} s, riser "
                f"{record['riser_solid_s']:.0f} s"
            )
    print()


PARTS: dict[str, Callable[[], None]] = {
    "box": box,
    "risers": risers,
    "pipe": pipe,
    "bosses": bosses,
    "split": split,
    "height": height,
    "grid": grid,
    "grid-fine": grid_fine,
    "sinking": sinking,
    "feed-heat": feed_heat,
    "steps": steps,
    "limit": limit,
    "length": length,
}


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the parts that were asked for."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parts", nargs="+", metavar="PART")
    parser.add_argument("--share", default="0/1")
    parser.add_argument("--out", type=Path, default=Path("sweep.json"))
    given = parser.parse_args(arguments)
    if given.parts == ["sweep"]:
        sweep(given.share, given.out)
        return 0
    if given.parts == ["decision"]:
        decision(given.share, given.out)
        return 0
    if given.parts[0] == "decision-report":
        decision_report([Path(name) for name in given.parts[1:]])
        return 0
    if given.parts[0] == "sweep-report":
        sweep_report([Path(name) for name in given.parts[1:]])
        return 0
    for part in given.parts:
        if part not in PARTS:
            parser.error(f"no part {part!r}")
        print(f"### {part}\n")
        PARTS[part]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
