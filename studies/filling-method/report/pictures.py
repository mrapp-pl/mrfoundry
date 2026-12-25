"""Draw the pictures of the report from out/ and data/summary.json.

python -m report.pictures            # from studies/filling-method
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib as mpl
import numpy as np

mpl.use("Agg")
import matplotlib.pyplot as plt
from common.case import CellType

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "report" / "images"
NAMES = {
    "vof": "A: volume of fluid",
    "lbm": "B: lattice Boltzmann",
    "quasistatic": "C: quasi-static",
}
SECTION = {"ring": 2}
"""The axis across the picture; the plate, the steps and the sprue are cut across y."""


def _find(folder: str, method: str, stem: str, kind: str) -> Path | None:
    """A file of a run; the default model of C may carry its name as a tag."""
    for tag in ("", "_combined"):
        path = ROOT / folder / method / f"{stem}{tag}.{kind}"
        if path.exists():
            return path
    return None


def _load(method: str, stem: str) -> dict[str, Any] | None:
    path = _find("out", method, stem, "npz")
    if path is None:
        return None
    with np.load(path) as data:
        return {k: data[k] for k in data.files}


def _middle(field: Any, axis: int, index: int) -> Any:
    return np.take(field, index, axis=axis).T


def arrival(name: str, n: int) -> None:
    """The time at which the metal comes to stay, side by side for the methods."""
    found = [(m, f) for m in NAMES if (f := _load(m, f"{name}_n{n}")) is not None]
    if not found:
        return
    axis = SECTION.get(name, 1)
    # The steps share one side wall: cut inside the thinnest one.
    index = 1 + (n // 4 if name == "steps" else n // 2)
    top = max(float(np.nanpercentile(f["settled_s"], 99)) for _, f in found)
    fig, axes = plt.subplots(
        1, len(found), figsize=(4.2 * len(found), 3.9), layout="constrained", squeeze=False
    )
    levels = np.linspace(0, top, 13)
    image = None
    for ax, (method, f) in zip(axes[0], found, strict=True):
        t = _middle(f["settled_s"], axis, index)
        kind = _middle(f["cell_type"], axis, index)
        solid = (kind == CellType.WALL) | (kind == CellType.SLIP)
        ax.imshow(np.where(solid, 0.75, np.nan), origin="lower", cmap="gray", vmin=0, vmax=1)
        norm = mpl.colors.BoundaryNorm(levels, 256)
        image = ax.imshow(t, origin="lower", cmap="viridis", norm=norm)
        ax.set_title(NAMES[method], fontsize=10)
        ax.set_xticks([])
        ax.set_yticks([])
    assert image is not None
    fig.colorbar(image, ax=axes[0].tolist(), label="metal comes to stay, s", shrink=0.8)
    fig.suptitle(f"{name}, {n} cells per 12 mm (white: not filled)", fontsize=10)
    fig.savefig(TARGET / f"arrival_{name}_n{n}.png", dpi=110)
    plt.close(fig)


def moments(name: str, n: int, picks: tuple[int, ...]) -> None:
    """The liquid at a few times; one row per method."""
    found = [(m, f) for m in NAMES if (f := _load(m, f"{name}_n{n}")) is not None]
    if not found:
        return
    axis = SECTION.get(name, 1)
    fig, axes = plt.subplots(
        len(found),
        len(picks),
        figsize=(2.9 * len(picks), 2.5 * len(found)),
        layout="constrained",
        squeeze=False,
    )
    for row, (method, f) in zip(axes, found, strict=True):
        index = f["cell_type"].shape[axis] // 2
        kind = _middle(f["cell_type"], axis, index)
        for ax, k in zip(row, picks, strict=True):
            liquid = _middle(f["snapshots"][k], axis, index)
            ax.imshow(liquid, origin="lower", cmap="Blues", vmin=0, vmax=1)
            wall = (kind == CellType.WALL) | (kind == CellType.SLIP)
            ax.imshow(np.where(wall, 0.6, np.nan), origin="lower", cmap="gray", vmin=0, vmax=1)
            ax.set_title(f"{method}, {f['snapshot_times_s'][k]:.3g} s", fontsize=9)
            ax.set_xticks([])
            ax.set_yticks([])
    fig.savefig(TARGET / f"moments_{name}_n{n}.png", dpi=110)
    plt.close(fig)


def oscillation(n: int) -> None:
    """The level in the U-shaped vessel against the exact period."""
    fig, ax = plt.subplots(figsize=(7, 3), layout="constrained")
    info = None
    for method, label in NAMES.items():
        path = _find("data", method, f"u_oscillation_n{n}", "json")
        if path is None:
            continue
        record = json.loads(path.read_text())
        info = record["info"]
        case = record["history"]["case"]
        x = [500 * (c["left_level_m"] - c["right_level_m"]) for c in case]
        ax.plot(record["history"]["time_s"], x, label=label)
    if info is None:
        plt.close(fig)
        return
    t = np.linspace(0, 3 * info["period_s"], 400)
    x = 1000 * info["amplitude_m"] * np.cos(2 * np.pi * t / info["period_s"])
    ax.plot(t, x, "k:", label="ideal liquid")
    ax.set_xlabel("time, s")
    ax.set_ylabel("rise of the left level, mm")
    ax.legend(ncols=4, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, 1.18), frameon=False)
    fig.savefig(TARGET / f"u_oscillation_n{n}.png", dpi=110)
    plt.close(fig)


def main() -> None:
    TARGET.mkdir(exist_ok=True)
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    for name in ("plate", "plate_two_ingates", "steps", "ring", "sprue_plate"):
        arrival(name, n)
    moments("column_collapse", 2 * n, (0, 2, 4, 6, 9))
    moments("plate", n, (0, 2, 4, 6, 8))
    oscillation(n)


if __name__ == "__main__":
    main()
