"""What the engineer reads: from fill fractions, the same code for every method."""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy import ndimage

from common.case import Bools, Case, CellType, Floats

FULL = 0.5
"""A cell counts as reached by the metal from this liquid fraction on."""


class ArrivalRecorder:
    """When metal first reaches a cell and when it comes to stay, linear between two samples.

    A splash or a wave can wet a cell long before the metal stays there.
    """

    def __init__(self, case: Case, fill: Floats, time_s: float = 0.0) -> None:
        self.case = case
        self.arrival_s = np.where(case.open & (fill >= FULL), time_s, np.nan)
        self.settled_s = self.arrival_s.copy()
        self._fill, self._time = fill.copy(), time_s

    def record(self, fill: Floats, time_s: float) -> None:
        rise = (self._fill < FULL) & (fill >= FULL) & self.case.open
        share = (FULL - self._fill[rise]) / (fill[rise] - self._fill[rise])
        self.settled_s[rise] = self._time + share * (time_s - self._time)
        self.settled_s[fill < FULL] = np.nan
        new = np.isnan(self.arrival_s) & rise
        self.arrival_s[new] = self.settled_s[new]
        self._fill, self._time = fill.copy(), time_s


def enclosed_air(case: Case, fill: Floats) -> list[dict[str, Any]]:
    """Regions without metal that no path of such cells joins to a vent, largest first."""
    air = (case.open & (fill < FULL)) | (case.cell_type == CellType.OUTFLOW)
    label, count = ndimage.label(air)
    if not count:
        return []
    vented = set(np.unique(label[case.cell_type == CellType.OUTFLOW])) - {0}
    sizes = ndimage.sum_labels(1.0 - fill, label, np.arange(1, count + 1))
    centers = ndimage.center_of_mass(air, label, np.arange(1, count + 1))
    found = [
        {
            "volume_m3": float(sizes[i - 1]) * case.dx_m**3,
            "center_m": [(c + 0.5) * case.dx_m for c in centers[i - 1]],
        }
        for i in range(1, count + 1)
        if i not in vented
    ]
    return sorted(found, key=lambda r: -r["volume_m3"])


def front_meetings(case: Case, arrival_s: Floats, reach: int, least_s: float) -> Bools:
    """Cells where two fronts meet head on along a grid axis.

    The arrival time has a ridge there: ``reach`` cells away on both sides, without a wall
    between, the metal came at least ``least_s`` earlier. Fronts faster than about
    ``(reach - 1) * dx_m / least_s`` are missed, and so are meetings closer than ``reach`` to a
    wall. A splash that wets cells early can add false ones.
    """
    known = case.open & ~np.isnan(arrival_s)
    t = np.where(known, arrival_s, np.inf)
    ridge = np.zeros(t.shape, bool)
    for axis in range(3):
        if t.shape[axis] <= 2 * reach:
            continue
        a = np.moveaxis(t, axis, 0)
        out = np.moveaxis(ridge, axis, 0)
        middle = a[reach:-reach]
        low, high = a[: -2 * reach], a[2 * reach :]
        free = np.ones(middle.shape, bool)
        top = np.ones(middle.shape, bool)
        for s in range(1, reach + 1):
            before, after = a[reach - s : -reach - s], a[reach + s : a.shape[0] - reach + s]
            free &= np.isfinite(before) & np.isfinite(after)
            top &= (middle >= before) & (middle >= after)
        with np.errstate(invalid="ignore"):
            hit = (middle - low >= least_s) & (middle - high >= least_s)
        out[reach:-reach] |= free & top & hit & np.isfinite(middle)
    return ridge


def largest_meeting_m(case: Case, ridge: Bools) -> list[float] | None:
    """The center of the largest connected ridge."""
    label, count = ndimage.label(ridge, np.ones((3, 3, 3)))
    if not count:
        return None
    biggest = int(np.argmax(np.bincount(label.ravel())[1:])) + 1
    center = np.argwhere(label == biggest).mean(0) + 0.5
    return [float(c) * case.dx_m for c in center]


def gate_values(case: Case, fill: Floats, velocity: Floats) -> dict[str, dict[str, float]]:
    """At each gate: volume flow over area, and the mean speed of the metal in it."""
    result = {}
    for name, gate in case.gates.items():
        f, u = fill[gate.cells], velocity[gate.cells][:, gate.axis]
        wet = float(f.sum())
        result[name] = {
            "flow_over_area_m_per_s": float((f * u).mean()),
            "metal_speed_m_per_s": float((f * u).sum() / wet) if wet > 0 else 0.0,
            "wet_share": wet / f.size,
        }
    return result


def center_of_mass_m(case: Case, fill: Floats) -> Floats:
    x = [(np.arange(n) + 0.5) * case.dx_m for n in fill.shape]
    total = fill.sum()
    return np.array(
        [np.tensordot(fill.sum(axis=tuple({0, 1, 2} - {a})), x[a], 1) / total for a in range(3)]
    )


def energy_over_density_m5_per_s2(
    case: Case, fill: Floats, velocity: Floats
) -> tuple[float, float]:
    """Kinetic and potential energy of the liquid, divided by the density."""
    v = case.dx_m**3
    kinetic = 0.5 * float((fill * (velocity**2).sum(-1)).sum()) * v
    potential = (
        -float(fill.sum()) * v * float(np.dot(case.gravity_m_per_s2, center_of_mass_m(case, fill)))
    )
    return kinetic, potential
