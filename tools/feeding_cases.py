"""Fictitious materials, voxel castings and runs for the study of the feeding prototype.

**Every material here is fictitious** and none of the values may be copied into ``data/``. The
castings are invented. They are drawn directly in cells, so their volumes are exact.
"""

from __future__ import annotations

import importlib
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mrfoundry.core.materials import ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    Convection,
    InstantFill,
    NativeUpdateStep,
    OuterCondition,
    OuterConditions,
    RunSettings,
    Side,
    SolidificationResult,
    SymmetryPlane,
    simulate_solidification,
)

_STUDY: Any = importlib.import_module("solid_convergence_study")
_PROTOTYPE: Any = importlib.import_module("feeding_prototype")

CASTING, RISER, SAND = 1, 2, 3
TABLE = MaterialTable(
    (
        MaterialEntry(CASTING, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    )
)
POUR_K, MOLD_K, SOLIDUS_K = 1800.0, 300.0, 1700.0
CONTACT_W_PER_M2_K = 1000.0
"""Fictitious, TODO(source)."""

SHRINKAGE = _PROTOTYPE.Shrinkage(solidification=0.05, liquid_per_k=1e-4)
"""Fictitious, TODO(source): 5 % on solidification and 0.5 % in the 50 K above the liquidus."""

type Ids = NDArray[np.uint8]


@cache
def materials(
    freezing_range_k: float = 50.0, density_factor: float = 1.0
) -> dict[str, ResolvedMaterial]:
    """The fictitious alloy and sand of ``solid_convergence_study``.

    The liquidus stays at 1750 K. A freezing range of 0 is an alloy that freezes at 1750 K.
    ``density_factor`` below 1 gives every cell less metal, and so less heat.
    """
    metal = replace(_STUDY.METAL, density_kg_per_m3=_STUDY.METAL.density_kg_per_m3 * density_factor)
    if freezing_range_k > 0.0:
        solidus = 1750.0 - freezing_range_k
        metal = replace(metal, solidus_k=solidus, temperature_k=(300.0, solidus, 1750.0, 1800.0))
        return dict(_STUDY.solver_materials(metal, _STUDY.SAND, CONTACT_W_PER_M2_K))
    given = dict(_STUDY.solver_materials(metal, _STUDY.SAND, CONTACT_W_PER_M2_K))
    scalar = _STUDY._scalar
    given["fictitious_alloy"] = _STUDY._material(
        "fictitious_alloy",
        [
            *_STUDY._medium_entries(metal),
            scalar("latent_heat_j_per_kg", "J/kg", metal.latent_heat_j_per_kg),
            scalar("melting_temperature_k", "K", 1750.0),
        ],
        kind="alloy",
        family="cast_steel",
        thermal_model="cp_latent",
    )
    return given


@dataclass(frozen=True, eq=False)
class Case:
    """A casting in its mold.

    Attributes:
        name: what the tables call it.
        domain: the grid, with z upwards unless it was turned.
        open_top: whether the mold ends level with the top of the metal.
    """

    name: str
    domain: MaterialDomain
    open_top: bool
    quarter: bool = False
    """Whether only the part from the two middle planes on is in the grid."""


def mold(
    name: str,
    metal: Ids,
    spacing_m: float,
    sand_cells: int,
    *,
    open_top: bool,
    quarter: bool = False,
) -> Case:
    """Put ``metal`` (0 where there is none) into sand.

    With ``quarter`` the metal must mirror in x and y and have an even number of cells there.
    """
    side = (sand_cells, sand_cells)
    if quarter:
        half = [n // 2 for n in metal.shape[:2]]
        mirrored = all(np.array_equal(metal, np.flip(metal, axis)) for axis in (0, 1))
        if not mirrored or any(n % 2 for n in metal.shape[:2]):
            raise ValueError("this casting cannot be cut into quarters")
        metal, side = metal[half[0] :, half[1] :], (0, sand_cells)
    ids = np.pad(metal, (side, side, (sand_cells, 0 if open_top else sand_cells)))
    ids[ids == 0] = SAND
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (spacing_m,) * 3, TABLE)
    return Case(name, domain, open_top, quarter)


def outer_conditions(case: Case, top: OuterCondition | None = None) -> OuterConditions:
    """The open top loses no heat unless ``top`` says so."""
    sides = (Side.X_MIN, Side.Y_MIN) if case.quarter else ()
    condition = (Adiabatic() if top is None else top) if case.open_top else None
    return OuterConditions({side: SymmetryPlane() for side in sides}, open_metal=condition)


def blocks(*boxes: tuple[int, Sequence[int], Sequence[int]]) -> Ids:
    """Boxes of (ID, first cell, size), later ones on top of earlier ones, from cell 0."""
    shape = np.max([np.add(low, size) for _, low, size in boxes], axis=0)
    ids = np.zeros(tuple(int(n) for n in shape), dtype=np.uint8)
    for number, low, size in boxes:
        ids[tuple(slice(a, a + n) for a, n in zip(low, size, strict=True))] = number
    return ids


def with_riser(
    casting: Ids, center: tuple[float, float], diameter: float, height: int, *, square: bool = False
) -> Ids:
    """``casting`` with a riser on its top at ``center`` (in cells), standing on the metal there.

    The riser may be wider than the casting; the grid grows with it.
    """
    reach = math.ceil(diameter / 2.0) + 1
    grown = np.pad(casting, ((reach, reach), (reach, reach), (0, height)))
    x, y = (np.arange(n) + 0.5 - reach for n in grown.shape[:2])
    dx, dy = np.abs(x[:, None] - center[0]), np.abs(y[None, :] - center[1])
    half = diameter / 2.0
    inside = (np.maximum(dx, dy) if square else np.hypot(dx, dy)) < half
    top = casting.shape[2]
    grown[:, :, top:][inside] = RISER
    keep = [np.flatnonzero(np.any(grown, axis=axes)) for axes in ((1, 2), (0, 2), (0, 1))]
    return np.ascontiguousarray(grown[tuple(slice(k[0], k[-1] + 1) for k in keep)])


def run(
    case: Case,
    observers: Sequence[Any],
    *,
    freezing_range_k: float = 50.0,
    density_factor: float = 1.0,
    top: OuterCondition | None = None,
    end_time_s: float = 2e5,
    safety_factor: float | None = None,
) -> SolidificationResult:
    """Freeze ``case``; the open top loses no heat unless ``top`` says so."""
    return simulate_solidification(
        case.domain,
        materials(freezing_range_k, density_factor),
        initial=InstantFill(POUR_K, MOLD_K),
        settings=RunSettings(
            end_time_s=end_time_s, stop_when_solid=True, safety_factor=safety_factor
        ),
        outer=outer_conditions(case, top),
        observers=observers,
        update_step=NativeUpdateStep,
    )


def hot_top(coefficient_w_per_m2_k: float) -> Convection:
    """An open top that gives off heat; the coefficient is fictitious."""
    return Convection(coefficient_w_per_m2_k, MOLD_K, "TODO(source)")
