"""Whether the grid was fine enough for the solidification times of a run.

Sand takes up heat in a layer next to the metal that is thin at first and grows with the square
root of time. As long as it is thinner than a voxel, the first mold cells take up heat too slowly,
and the solidification times come out too long. The number of voxels across the wall does not show
this: with 4 of them the last solidification time was 2 % too long for one plate and 66 % for a
cube (issue #2409). What the error follows is the thickness of the heated layer in voxels, at the
time ``t`` when the last metal is solid::

    layer = sqrt(a * t) / voxel size,    a = k / (dH/dT)

with ``a`` the thermal diffusivity of the mold material at the pouring temperature. All of it is
known after a run, so nothing about the material has to be assumed. For cells that are not cubes the
longest edge counts, also where it lies along the wall and does no harm.

**The limit** :data:`MIN_HEATED_LAYER_VOXELS` is a numerical parameter, not a property of any
material. It was measured on 236 cases with fictitious materials, against one-dimensional solutions
or much finer grids: plates, cubes, cylinders, spheres and wedges, along the grid and turned, with
heat transfer coefficients from 300 W/(m2 K) to perfect contact, and in sands (issue #2409). With 4
voxels or more the last solidification time was at most 8.3 % too long.
:data:`LARGEST_MEASURED_ERRORS` gives the largest error for thinner layers; half of the cases had
less than half of it. Cases with the error of oblique and curved surfaces (below) were left out or
corrected for it.

**What it does not show.** No warning is no proof of a small error:

* It speaks for the *last* solidification time. A region that is solid earlier had a thinner layer
  at that time, so its times are less exact.
* The larger area of the voxel faces on a curved or oblique surface makes the times too short where
  the contact has a resistance: 24 % for a sphere at 288 W/(m2 K). A finer grid does not help
  there (issue #2408).
* Next to a chill the metal itself can be too coarse for the grid. The times are then too short, by
  up to 11 % without a warning, in 27 runs of a plate between fictitious chills with 2 to 8 voxels
  across it (issue #2473). With 8 voxels they were at most 2 % too short. With a layer
  below 4 voxels in the chill they were too short by up to :data:`LARGEST_ERROR_NEXT_TO_A_CHILL`.
* A mold material that is itself thinner than the heated layer, such as a sleeve, was not measured.
"""

from __future__ import annotations

import math
from typing import Final

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry
from mrfoundry.solid.conduction import ConductionProblem

__all__ = [
    "ERROR_WITH_ENOUGH_WALL_VOXELS",
    "HEATED_LAYER_QUANTITY",
    "LARGEST_ERROR_NEXT_TO_A_CHILL",
    "LARGEST_MEASURED_ERRORS",
    "MIN_HEATED_LAYER_VOXELS",
    "WALL_VOXELS_NEXT_TO_A_CHILL",
    "heated_layer_warnings",
]

MIN_HEATED_LAYER_VOXELS: Final = 4.0
"""Thickness of the heated layer of the mold in voxels, when the last metal is solid, from which on
the run gives no warning. A numerical parameter (module docstring)."""

LARGEST_MEASURED_ERRORS: Final = ((3.0, 0.12), (2.0, 0.22), (1.5, 0.32), (1.0, 0.66), (0.0, 1.9))
"""Largest error of the last solidification time that was measured with a layer of at least so many
voxels, and less than the row before: pairs of voxels and share of the time. Numerical results
for fictitious materials (module docstring). The thinnest layer measured had 0.59 voxels."""

LARGEST_ERROR_NEXT_TO_A_CHILL: Final = 0.34
"""By how much the last solidification time was too short at most, as a share of it, for a plate
between chills with a heated layer below the limit. A numerical result for fictitious materials
(module docstring)."""

WALL_VOXELS_NEXT_TO_A_CHILL: Final = 8
"""Voxels across the plate between chills with which the time was within
:data:`ERROR_WITH_ENOUGH_WALL_VOXELS`. A numerical result as well."""

ERROR_WITH_ENOUGH_WALL_VOXELS: Final = 0.02
"""By how much the time was too short at most with that many voxels, as a share of it."""

HEATED_LAYER_QUANTITY: Final = "heated_mold_layer_voxels"
"""Quantity of the warning that the grid is too coarse for the heated layer of the mold."""


def heated_layer_warnings(
    domain: MaterialDomain, problem: ConductionProblem, pour_k: float, last_solid_s: float
) -> list[RuleWarning]:
    """The warning for the mold material next to the metal with the thinnest heated layer.

    Args:
        domain: the casting and its mold.
        problem: the conduction problem of the run.
        pour_k: the pouring temperature.
        last_solid_s: the time at which the last metal cell became solid.
    """
    metal = [entry for entry in domain.table.entries if entry.category.is_metal]
    diffusivity: dict[MaterialEntry, float] = {}
    for entry in domain.table.entries:
        number = entry.material_id
        if entry.category.is_metal or not any(
            domain.face_area_m2(m.material_id, number) > 0.0 for m in metal
        ):
            continue
        capacity = problem.enthalpy_tables[number].minimum_heat_capacity_j_per_m3_k(pour_k, pour_k)
        conductivity = problem.conductivity_tables[number].maximum_w_per_m_k(pour_k, pour_k)
        diffusivity[entry] = conductivity / capacity
    if not diffusivity:
        return []
    thinnest = min(diffusivity, key=lambda entry: diffusivity[entry])
    layer_m = math.sqrt(diffusivity[thinnest] * last_solid_s)
    voxel_m = max(domain.spacing_m)
    voxels = layer_m / voxel_m
    if voxels >= MIN_HEATED_LAYER_VOXELS:
        return []
    shown = math.floor(10.0 * voxels) / 10.0  # rounded down: never the 4 it should have
    if thinnest.category is MaterialCategory.CHILL:
        error = (
            f"too short by up to {100.0 * LARGEST_ERROR_NEXT_TO_A_CHILL:.0f} %, and by at "
            f"most {100.0 * ERROR_WITH_ENOUGH_WALL_VOXELS:.0f} % with "
            f"{WALL_VOXELS_NEXT_TO_A_CHILL} voxels across the wall"
        )
    else:
        share = next(share for least, share in LARGEST_MEASURED_ERRORS if voxels >= least)
        error = (
            f"too long by up to {100.0 * share:.0f} %. On curved or oblique walls and next to a "
            "chill it can also be too short, for other reasons"
        )
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=HEATED_LAYER_QUANTITY,
            value=voxels,
            valid_range=ValidityRange(min=MIN_HEATED_LAYER_VOXELS, max=math.inf, unit="1"),
            message=(
                f"the grid is coarse for the heat that {thinnest.material} takes up: its heated "
                f"layer was about {shown:g} voxels thick when the last metal became solid, "
                f"and at least {MIN_HEATED_LAYER_VOXELS:g} are needed. In test cases with "
                f"fictitious materials the last solidification time was then {error}. Regions "
                "that are solid earlier are less exact. Try voxels of about "
                f"{layer_m / MIN_HEATED_LAYER_VOXELS:.2g} m or smaller, and see whether this "
                "warning is gone"
            ),
        )
    ]
