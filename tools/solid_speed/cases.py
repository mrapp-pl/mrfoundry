"""The castings on which the prototypes of the solver speed study are compared.

**Every material here is fictitious.** The alloy and the sand are those of
``tools/solid_convergence_study.py``; the chill and the sleeve are made up in the same way. None of
them may be copied into ``data/``.

The casting is a small bracket: a base plate, a thin rib on it, a round boss and a riser on the
boss. It is written into the voxels directly, by the rule "the center decides", so that a grid of
any size is made in a moment. Its options add what a faster solver must not get wrong: a chill, an
insulating sleeve, an open top and a plane of symmetry.
"""

from __future__ import annotations

import importlib
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mrfoundry.core.materials import ResolvedMaterial
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Convection,
    InstantFill,
    OuterCondition,
    OuterConditions,
    Side,
    SymmetryPlane,
    Thermocouple,
)

# A sibling tool, not a package: found through the directory added above.
study = importlib.import_module("solid_convergence_study")
radial = importlib.import_module("radial_solidification")

CASTING, RISER, SAND, CHILL, SLEEVE = 1, 2, 3, 4, 5
TABLE = MaterialTable(
    (
        MaterialEntry(CASTING, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "fictitious_chill", MaterialCategory.CHILL),
        MaterialEntry(SLEEVE, "fictitious_sleeve", MaterialCategory.SLEEVE),
    )
)

CHILL_MEDIUM = radial.Medium(
    density_kg_per_m3=7200.0,
    temperature_k=(300.0, 1800.0),
    specific_heat_j_per_kg_k=(500.0, 800.0),
    conductivity_w_per_m_k=(50.0, 35.0),
)
"""A fictitious chill of the size of cast iron."""

COPPER_LIKE_MEDIUM = radial.Medium(
    density_kg_per_m3=8900.0,
    temperature_k=(300.0, 1800.0),
    specific_heat_j_per_kg_k=(390.0, 480.0),
    conductivity_w_per_m_k=(380.0, 330.0),
)
"""A fictitious chill of the size of copper: it sets a far smaller step limit than the metal."""

SLEEVE_MEDIUM = radial.Medium(
    density_kg_per_m3=500.0,
    temperature_k=(300.0, 1800.0),
    specific_heat_j_per_kg_k=(900.0, 1100.0),
    conductivity_w_per_m_k=(0.15, 0.4),
)
"""A fictitious insulating sleeve."""

SAND_CONTACT_W_PER_M2_K = 800.0
CHILL_CONTACT_W_PER_M2_K = 3000.0
SLEEVE_CONTACT_W_PER_M2_K = 500.0
FILL = InstantFill(pour_temperature_k=study.POUR_K, mold_temperature_k=study.MOLD_K)

BASE_M = (0.120, 0.080, 0.020)
RIB_THICKNESS_M, RIB_TOP_M = 0.016, 0.068
BOSS_RADIUS_M, BOSS_X_M = 0.0183, 0.030  # radii that no cell center lies on
RISER_RADIUS_M, RISER_TOP_M = 0.0223, 0.128
CHILL_SIZE_M = (0.040, 0.040, 0.016)
SLEEVE_WALL_M = 0.008


@dataclass(frozen=True)
class Case:
    """A bracket in its mold."""

    name: str
    voxel_m: float
    sand_m: float = 0.040
    chill: str | None = None
    sleeve: bool = False
    open_top: bool = False
    half: bool = False
    scale: float = 1.0


def variants(voxel_m: float) -> tuple[Case, ...]:
    """The cases every prototype has to run."""
    return (
        Case("plain", voxel_m),
        Case("chill", voxel_m, chill="iron"),
        Case("copper chill", voxel_m, chill="copper"),
        Case("sleeve and open top", voxel_m, sleeve=True, open_top=True),
        Case("half", voxel_m, half=True),
        Case("all", voxel_m, chill="iron", sleeve=True, open_top=True, half=True),
        Case("thin sand", voxel_m, sand_m=0.016),
    )


def make_domain(case: Case) -> MaterialDomain:
    """The material IDs of ``case``; the origin of the coordinates is a lower corner of the base."""
    s, h = case.scale, case.voxel_m
    base = [s * length for length in BASE_M]
    top_m = s * RISER_TOP_M
    # Whole cells of sand on each side, so that the base starts on a cell face.
    margin = math.ceil(case.sand_m / h - 1e-9)
    counts = [math.ceil(length / h - 1e-9) + 2 * margin for length in (*base[:2], top_m)]
    origin = [-margin * h] * 3
    if case.half:
        cells = counts[1]
        if cells % 2:
            raise ValueError("a half needs an even number of cells across")
        counts[1] = cells // 2
        origin[1] += (cells // 2) * h
    if case.open_top:
        counts[2] -= margin
    x, y, z = (origin[axis] + (np.arange(counts[axis]) + 0.5) * h for axis in range(3))
    xx, yy = np.meshgrid(x, y, indexing="ij")
    middle = base[1] / 2.0
    on_base = (xx > 0) & (xx < base[0]) & (yy > 0) & (yy < base[1])
    rib = (xx > 0) & (xx < base[0]) & (np.abs(yy - middle) < s * RIB_THICKNESS_M / 2.0)
    from_boss = np.hypot(xx - s * BOSS_X_M, yy - middle)
    chilled = (np.abs(xx - (base[0] - s * CHILL_SIZE_M[0] / 2)) < s * CHILL_SIZE_M[0] / 2) & (
        np.abs(yy - middle) < s * CHILL_SIZE_M[1] / 2
    )
    ids = np.full(counts, SAND, dtype=np.uint8)
    for k, height in enumerate(z):
        layer = ids[:, :, k]
        if case.chill and -s * CHILL_SIZE_M[2] < height < 0:
            layer[chilled] = CHILL
        if 0 < height < base[2]:
            layer[on_base] = CASTING
        elif base[2] < height < s * RIB_TOP_M:
            layer[rib | (from_boss < s * BOSS_RADIUS_M)] = CASTING
        elif s * RIB_TOP_M < height < top_m:
            if case.sleeve:
                layer[from_boss < s * (RISER_RADIUS_M + SLEEVE_WALL_M)] = SLEEVE
            layer[from_boss < s * RISER_RADIUS_M] = RISER
    return MaterialDomain(ids, (origin[0], origin[1], origin[2]), (h, h, h), TABLE)


def make_materials(case: Case) -> dict[str, ResolvedMaterial]:
    """The fictitious materials of ``case``."""
    materials: dict[str, ResolvedMaterial] = study.solver_materials(
        study.METAL, study.SAND, SAND_CONTACT_W_PER_M2_K
    )
    chill = COPPER_LIKE_MEDIUM if case.chill == "copper" else CHILL_MEDIUM
    for name, medium, contact in (
        ("fictitious_chill", chill, CHILL_CONTACT_W_PER_M2_K),
        ("fictitious_sleeve", SLEEVE_MEDIUM, SLEEVE_CONTACT_W_PER_M2_K),
    ):
        interface = f"{name}_contact"
        materials[name] = study._material(name, study._medium_entries(medium), kind="mold")
        materials[interface] = study._material(
            interface,
            [study._scalar("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", contact)],
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id=name,
        )
    return materials


def make_outer(case: Case) -> OuterConditions:
    """Adiabatic sand; heat transfer at an open top; the plane of a half casting."""
    sides: dict[Side, OuterCondition] = {}
    if case.half:
        sides[Side.Y_MIN] = SymmetryPlane()
    open_metal: OuterCondition | None = None
    if case.open_top:
        open_metal = Convection(60.0, 300.0, "fictitious")
        sides[Side.Z_MAX] = open_metal
    return OuterConditions(sides, open_metal=open_metal)


def make_thermocouples(case: Case) -> list[Thermocouple]:
    """Points in the riser, the boss, the rib, the plate, and in the sand near the plate."""
    s, h = case.scale, case.voxel_m
    y = s * BASE_M[1] / 2.0 + h / 2.0
    x = s * 0.080 + h / 2.0
    points: dict[str, tuple[float, float, float]] = {
        "riser": (s * BOSS_X_M + h / 2, y, s * 0.104 + h / 2),
        "boss": (s * BOSS_X_M + h / 2, y, s * 0.040 + h / 2),
        "rib": (x, y, s * 0.040 + h / 2),
        "plate": (x, y, s * 0.008 + h / 2),
        "sand, first cell": (s * 0.040 + h / 2, y, -h / 2),
        "sand, 5 mm": (s * 0.040 + h / 2, y, -0.005),
        "sand, 12 mm": (s * 0.040 + h / 2, y, -0.012),
    }
    return [Thermocouple(name, at) for name, at in points.items()]


def summary(domain: MaterialDomain) -> dict[str, Any]:
    """Cells of each category."""
    return {
        str(entry.category): domain.cells_of(entry.material_id)
        for entry in domain.table.entries
        if domain.cells_of(entry.material_id)
    }
