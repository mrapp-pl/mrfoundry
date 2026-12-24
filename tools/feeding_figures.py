"""Pictures of ``docs/measurements/feeding-from-simulation.md``.

Usage::

    uv run --with matplotlib python tools/feeding_figures.py OUT_DIR SWEEP_JSON [SWEEP_JSON ...]

Writes ``feeding-sections.png``, ``feeding-pipe.png``, ``feeding-bosses.png`` and
``feeding-sweep.png``. Every material and every shrinkage is fictitious.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

study: Any = importlib.import_module("feeding_study")
cases, prototype, C, R = study.cases, study.prototype, study.C, study.R

INK, SOFT, GRID = "#191919", "#666666", "#e7e7e7"
BLUE, ORANGE = "#257de0", "#f47230"
VOID_STEPS = ("#efefef", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e")


def section(ledger: Any, y: int) -> NDArray[np.float64]:
    """Void in the cells of one plane across y, NaN outside the metal, z along the rows."""
    field = np.full(ledger.domain.shape, np.nan)
    field.reshape(-1)[ledger.cells] = ledger.open_void() + ledger.late_void()
    return np.asarray(field[:, y, :].T)


def draw(axes: Any, ledger: Any, y: int, title: str) -> Any:
    """One section, with a line around the casting."""
    from matplotlib.colors import LinearSegmentedColormap

    colors = LinearSegmentedColormap.from_list("void", VOID_STEPS)
    colors.set_bad("#ffffff")
    void = section(ledger, y)
    casting = (ledger.domain.material_ids[:, y, :] == C).T
    height, width = void.shape
    size = ledger.domain.spacing_m[0] * 1e3
    extent = (0.0, width * size, 0.0, height * size)
    image = axes.imshow(void, origin="lower", cmap=colors, vmin=0.0, vmax=1.0, extent=extent)
    for (row, column), inside in np.ndenumerate(casting):
        if not inside:
            continue
        for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            r, c = row + dr, column + dc
            if not (0 <= r < height and 0 <= c < width and casting[r, c]):
                x = [column + (dc > 0), column + (dc > 0)] if dc else [column, column + 1]
                z = [row, row + 1] if dc else [row + (dr > 0), row + (dr > 0)]
                axes.plot(np.multiply(x, size), np.multiply(z, size), color=INK, lw=1.2)
    axes.set_title(title, fontsize=9, color=INK, loc="left")
    rows, columns = np.nonzero(np.isfinite(void))
    axes.set_xlim((columns.min() - 1) * size, (columns.max() + 2) * size)
    axes.set_ylim((rows.min() - 1) * size, (rows.max() + 2) * size)
    axes.set_axis_off()
    return image


def _save(figure: Any, path: Path) -> None:
    figure.savefig(path, dpi=160, facecolor="#ffffff", bbox_inches="tight")
    print(path)


def _bar(figure: Any, image: Any, axes: Any) -> None:
    bar = figure.colorbar(image, ax=axes, shrink=0.7, pad=0.02)
    bar.set_label("share of the cell that is void", color=SOFT, fontsize=8)
    bar.outline.set_visible(False)
    bar.ax.tick_params(colors=SOFT, labelsize=8)


def sections(plt: Any, out: Path) -> None:
    """The cube with three risers, for three variants."""
    names = ("highest, slurry", "highest, liquid only", "highest, slurry, limit 0.7")
    figure, grid = plt.subplots(3, 3, figsize=(8.5, 10.5), layout="constrained")
    for row, (wide, high) in zip(grid, ((14, 16), (8, 10), (6, 6)), strict=True):
        case = study.on_cube(wide, high)
        _, ledgers = study.freeze(case, {name: study.VARIANTS[name] for name in names})
        for axes, name in zip(row, names, strict=True):
            title = f"riser {wide * 5} x {high * 5} mm\n{name}"
            image = draw(axes, ledgers[name], case.domain.shape[1] // 2, title)
    _bar(figure, image, grid)
    _save(figure, out / "feeding-sections.png")


def bosses(plt: Any, out: Path) -> None:
    """Two bosses on walls of two thicknesses, and a boss that is higher than its riser."""
    figure, grid = plt.subplots(2, 2, figsize=(8.5, 7.0), layout="constrained")
    for axes, wall in zip(grid[0], (2, 6), strict=True):
        case = study.two_bosses(wall)
        _, ledgers = study.freeze(case, {"": study.Model(study.SHRINKAGE)})
        title = f"wall of {wall * 5} mm between two bosses"
        image = draw(axes, ledgers[""], case.domain.shape[1] // 2, title)
    names = ("highest, slurry", "riser first, slurry")
    case = study.high_boss()
    _, ledgers = study.freeze(case, {name: study.VARIANTS[name] for name in names})
    for axes, name in zip(grid[1], names, strict=True):
        draw(axes, ledgers[name], case.domain.shape[1] // 2, f"boss above the riser\n{name}")
    _bar(figure, image, grid)
    _save(figure, out / "feeding-bosses.png")


def _plain(axes: Any) -> None:
    axes.grid(color=GRID, lw=0.8)
    axes.set_axisbelow(True)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color("#c2c2c2")
    axes.tick_params(colors=SOFT, labelsize=8)


def pipe(plt: Any, out: Path) -> None:
    """The pipe of a riser that freezes from two sides, against the formula."""
    figure, axes = plt.subplots(figsize=(7.0, 3.8), layout="constrained")
    beta = study.SHRINKAGE.solidification
    at = np.linspace(1e-4, 1.0, 400)
    axes.plot(at, 1.0 - at ** (beta / (1.0 - beta)), color=INK, lw=2, label="formula")
    for color, columns in ((BLUE, 10), (ORANGE, 40)):
        found = study.slab_pipe(2 * columns)
        middle = 1.0 - (np.arange(columns) + 0.5) / columns
        label = f"prototype, {2 * columns} cells wide"
        axes.plot(middle, found, "o", ms=5, color=color, label=label)
    axes.invert_yaxis()
    axes.set_xlabel("distance from the middle, over half the width", color=SOFT, fontsize=9)
    axes.set_ylabel("depth of the pipe, over the height", color=SOFT, fontsize=9)
    axes.legend(frameon=False, fontsize=8, loc="lower right")
    _plain(axes)
    _save(figure, out / "feeding-pipe.png")


def sweep(plt: Any, out: Path, records: list[dict[str, Any]]) -> None:
    """Void left in the casting against the modulus ratio, one panel per kind of casting."""
    kinds = list(dict.fromkeys(record["kind"] for record in records))
    figure, grid = plt.subplots(
        1, len(kinds), figsize=(3.0 * len(kinds), 3.4), sharey=True, layout="constrained"
    )
    for axes, kind in zip(np.atleast_1d(grid), kinds, strict=True):
        for color, is_open, label in ((BLUE, True, "open top"), (ORANGE, False, "covered top")):
            chosen = [r for r in records if r["kind"] == kind and r["open_top"] is is_open]
            ratio = [r["riser_modulus"] / r["casting_modulus"] for r in chosen]
            void = [
                max(1e2 * r["variants"]["highest, slurry"]["casting_void_share"], 1e-4)
                for r in chosen
            ]
            axes.plot(ratio, void, "o", ms=5, color=color, mec="#ffffff", mew=0.6, label=label)
        axes.axvline(1.0, color="#c2c2c2", lw=1)
        axes.set_yscale("log")
        axes.set_title(kind, fontsize=9, color=INK, loc="left")
        axes.set_xlabel("riser modulus / casting modulus", color=SOFT, fontsize=8)
        _plain(axes)
    first = np.atleast_1d(grid)[0]
    first.set_ylabel("void in the casting, % of it\n(1e-4 stands for less)", color=SOFT, fontsize=8)
    first.legend(frameon=False, fontsize=8)
    _save(figure, out / "feeding-sweep.png")


def main() -> int:
    """Write all pictures."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    records = [r for name in sys.argv[2:] for r in json.loads(Path(name).read_text("utf-8"))]
    pipe(plt, out)
    bosses(plt, out)
    sections(plt, out)
    if records:
        sweep(plt, out, sorted(records, key=lambda r: r["seed"] % 5))
    return 0


if __name__ == "__main__":
    sys.exit(main())
