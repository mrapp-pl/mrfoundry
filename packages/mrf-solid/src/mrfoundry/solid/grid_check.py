"""Whether the grid was fine enough for the solidification times of a run.

Sand takes up heat in a layer next to the metal that is thin at first and grows with the square
root of time. As long as it is thinner than a voxel, the first mold cells take up heat too slowly,
and the solidification times come out too long. The number of voxels across the wall does not show
this: with 4 of them the last solidification time was 2 % too long for one plate and 66 % for a
cube (issue #2409). What the error follows is the thickness of the heated layer in voxels, at the
time ``t`` when the last metal is solid::

    layer = sqrt(a * t) / voxel size,    a = k / (dH/dT)

with ``a`` the thermal diffusivity of the mold material at the pouring temperature. A material that
conducts much worse at lower temperatures holds the heat back there, so ``a`` counts with at most
:data:`MAX_CONDUCTIVITY_OVER_LEAST` times the least conductivity over the mean heat capacity
between the lowest temperature of the run and the pouring temperature (issue #2492). All of it is
known after a run, so nothing about the material has to be assumed. For cells that are not cubes the
longest edge counts, also where it lies along the wall and does no harm.

**The limit** :data:`MIN_HEATED_LAYER_VOXELS` is a numerical parameter, not a property of any
material, and so is :data:`MAX_CONDUCTIVITY_OVER_LEAST`. Both come from test cases with fictitious
materials. In all, 616 cases were compared with finer grids or with one-dimensional solutions:
plates, square bars, cubes, cylinders and spheres in sand, with walls of a whole number of voxels
(docs/measurements/solid-convergence.md). In the 203 cases with a layer of 4 voxels or more the last
solidification time was up to 8.7 % too long. :data:`LARGEST_MEASURED_ERRORS` gives the same for
thinner layers. **These numbers are no bounds**: they grow with the number of cases. A claim that
the error stays below 100 % with a layer of 1 to 2 voxels failed in a test with 60 new cases, and
one of them was 100.9 % too long (issue #2492).

**Next to a chill** the metal itself limits the heat flow, and the grid can be too coarse for the
temperature drop in it although the layer in the chill is thick. The time can then be too short or
too long. The same measure shows it, with the least conductivity of the metal between the lowest
temperature of the run and the pouring temperature, over its mean heat capacity there, without
latent heat (:data:`MIN_HEATED_METAL_LAYER_VOXELS`, issue #2473). The limit was set on random
fictitious materials: plates between two chills, plates between a chill and sand, and square bars.
It was then tried on 54 new cases of the same kinds, all with at least 4 voxels in the chill: the 37
without this warning were between 4 % too short and 7 % too long, and the 17 with it between 13 %
too short and 13 % too long. Many of the warnings are needless: 11 of these 17 errors were below
5 %. These numbers are no bounds. Plates of 2 voxels between chills, with little latent heat and a
narrow freezing range, came out up to 42 % too short with this warning alone, so it names no size
of the error. Plates of 4 voxels with a freezing range of 5 K were up to 7 % too short without a
warning. Only castings that touch a chill are checked: in the measured cases in sand the layer in
the metal was never the thinner one.

**A run that ends before all metal is solid** has no last solidification time, so the thickness of
the layer at that time is not known. A coarse grid makes the times too long and can be the reason
why the metal was not solid in time. When the layer was below the limit at the end of the run, the
warning therefore names the time from which on it is thick enough, ``(limit * voxel size)^2 / a``,
to be compared with the time that the casting takes to become solid. A run that the caller stopped
before any metal was solid has no solidification time that could be wrong, and gets no warning. Nor
does one in which nothing is cold enough to make the metal solid.

**What it does not show.** No warning is no proof of a small error:

* It speaks for the *last* solidification time. A region that is solid earlier had a thinner layer
  at that time, so its times are less exact.
* A plain :class:`~mrfoundry.mesh.MaterialDomain` has no factors for the contact area. The larger
  area of the voxel faces on a curved or oblique surface then makes the times too short where the
  contact has a resistance: 24 % for a sphere at 288 W/(m2 K). A finer grid does not help there
  (issue #2408).
* With a layer below 4 voxels in a chill the times were wrong by up to
  :data:`LARGEST_ERROR_NEXT_TO_A_CHILL`, too short or too long, for plates between fictitious
  chills. The number of voxels across the wall gives no safe limit here either: with 8 of them the
  time was still 14 % too long in one case.
* Cylinders in a chill were less exact than plates and bars: without a warning their times were
  between 7 % too short and 14 % too long, with the larger area of the voxel faces taken out.
* A wall that is not a whole number of voxels comes out too thick or too thin on the grid, by up to
  one voxel. The layer does not show this: a plate of 8.5 voxels that got 9 had a layer of 4.1
  voxels and a time 14.5 % too long, and one that got 8 had 4.6 voxels and a time 8 % too short
  (docs/measurements/solid-convergence.md).
* The effect of :data:`MAX_CONDUCTIVITY_OVER_LEAST` was measured in sand only. For a chill or a
  sleeve it can only add warnings.
* A mold material that is itself thinner than the heated layer, such as a sleeve, was not measured.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry
from mrfoundry.solid.conduction import ConductionProblem

__all__ = [
    "HEATED_LAYER_QUANTITY",
    "HEATED_METAL_LAYER_QUANTITY",
    "LARGEST_ERROR_NEXT_TO_A_CHILL",
    "LARGEST_MEASURED_ERRORS",
    "MAX_CONDUCTIVITY_OVER_LEAST",
    "MIN_HEATED_LAYER_VOXELS",
    "MIN_HEATED_METAL_LAYER_VOXELS",
    "heated_layer_warnings",
]

MIN_HEATED_LAYER_VOXELS: Final = 4.0
"""Thickness of the heated layer of the mold in voxels, when the last metal is solid or the run
ends, from which on the run gives no warning. A numerical parameter (module docstring)."""

MAX_CONDUCTIVITY_OVER_LEAST: Final = 1.5
"""How many times its least conductivity over its mean heat capacity the diffusivity of a mold
material counts at most. A numerical parameter as well (module docstring)."""

LARGEST_MEASURED_ERRORS: Final = (
    (3.0, 85, 0.27),
    (2.0, 112, 0.31),
    (1.0, 151, 1.01),
    (0.0, 65, 3.86),
)
"""How much too long the last solidification time was at most in the test cases with a layer of at
least so many voxels, and less than the row before: voxels, number of cases, and share of the time,
rounded up. No bounds, but numerical results for fictitious materials (module docstring). The
thinnest layer measured had 0.33 voxels."""

LARGEST_ERROR_NEXT_TO_A_CHILL: Final = 0.6
"""Largest error of the last solidification time, too short or too long, as a share of it, for a
plate between chills with a heated layer below the limit. A numerical result for fictitious
materials (module docstring)."""

MIN_HEATED_METAL_LAYER_VOXELS: Final = 2.5
"""The same for the metal next to a chill, with the diffusivity of the metal. A numerical parameter
as well (module docstring)."""

HEATED_LAYER_QUANTITY: Final = "heated_mold_layer_voxels"
"""Quantity of the warning that the grid is too coarse for the heated layer of the mold."""

HEATED_METAL_LAYER_QUANTITY: Final = "heated_metal_layer_voxels"
"""Quantity of the warning that the grid is too coarse for the metal next to a chill."""


def heated_layer_warnings(
    domain: MaterialDomain,
    problem: ConductionProblem,
    pour_k: float,
    time_s: float,
    *,
    all_solid: bool = True,
) -> list[RuleWarning]:
    """The warnings about the grid, at most one for the mold and one for the metal.

    The first is for the mold material next to the metal with the thinnest heated layer. The second
    is for the metal, where it touches a chill.

    Args:
        domain: the casting and its mold.
        problem: the conduction problem of the run.
        pour_k: the pouring temperature.
        time_s: the time at which the last metal cell became solid, or the end of the run.
        all_solid: whether all metal was solid at ``time_s``.
    """
    metal = [
        entry
        for entry in domain.table.entries
        if entry.category.is_metal and entry.material_id in problem.enthalpy_tables  # has cells
    ]
    diffusivity: dict[MaterialEntry, float] = {}
    for entry in domain.table.entries:
        number = entry.material_id
        if entry.category.is_metal or not any(
            domain.face_area_m2(m.material_id, number) > 0.0 for m in metal
        ):
            continue
        capacity = problem.enthalpy_tables[number].minimum_heat_capacity_j_per_m3_k(pour_k, pour_k)
        conductivity = problem.conductivity_tables[number].maximum_w_per_m_k(pour_k, pour_k)
        diffusivity[entry] = min(
            conductivity / capacity,
            MAX_CONDUCTIVITY_OVER_LEAST * _least_diffusivity_m2_per_s(problem, number, pour_k),
        )
    if not diffusivity:
        return []
    thinnest = min(diffusivity, key=lambda entry: diffusivity[entry])
    warnings = _mold_warnings(domain, thinnest, diffusivity[thinnest], time_s, all_solid)
    if any(entry.category is MaterialCategory.CHILL for entry in diffusivity):
        warnings += _metal_warnings(domain, problem, metal[0], pour_k, time_s, all_solid)
    return warnings


def _mold_warnings(
    domain: MaterialDomain,
    thinnest: MaterialEntry,
    diffusivity_m2_per_s: float,
    time_s: float,
    all_solid: bool,
) -> list[RuleWarning]:
    layer_m = math.sqrt(diffusivity_m2_per_s * time_s)
    voxel_m = max(domain.spacing_m)
    voxels = layer_m / voxel_m
    if voxels >= MIN_HEATED_LAYER_VOXELS:
        return []
    shown = math.floor(10.0 * voxels) / 10.0  # rounded down: never the 4 it should have
    if not all_solid:
        text = (
            f"the grid may be too coarse for the heat that {thinnest.material} takes up, so "
            f"that the metal freezes too late: the heated layer was {_layer_text(voxels)} thick "
            "when the run ended"
        )
        chill = thinnest.category is MaterialCategory.CHILL
        error = "inexact, too short or too long" if chill else "inexact, mostly too long"
        enough_s = _time_of_layer_s(domain, MIN_HEATED_LAYER_VOXELS, diffusivity_m2_per_s)
        return [
            _unfinished_warning(
                HEATED_LAYER_QUANTITY, voxels, MIN_HEATED_LAYER_VOXELS, enough_s, text, error
            )
        ]
    if thinnest.category is MaterialCategory.CHILL:
        error = (
            "In test cases with such a layer in fictitious chills the last solidification time was "
            f"wrong by up to {100.0 * LARGEST_ERROR_NEXT_TO_A_CHILL:.0f} %, too short or too long, "
            "and it can be more"
        )
    else:
        least, cases, share = next(row for row in LARGEST_MEASURED_ERRORS if voxels >= row[0])
        error = (
            f"In {cases} test cases with fictitious materials and a layer of {least:g} to "
            f"{least + 1.0:g} voxels the last solidification time was up to {100.0 * share:.0f} % "
            "too long, and it can be more. On curved or oblique walls, next to a chill and where a "
            "wall is not a whole number of voxels it can also be too short"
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
                f"and at least {MIN_HEATED_LAYER_VOXELS:g} are needed. {error}. Regions "
                "that are solid earlier are less exact. It takes voxels of about "
                f"{layer_m / MIN_HEATED_LAYER_VOXELS:.2g}"
                " m or smaller to avoid "
                "this. A run without this warning can still be inexact: compare the times of two "
                "voxel sizes"
            ),
        )
    ]


def _metal_warnings(
    domain: MaterialDomain,
    problem: ConductionProblem,
    metal: MaterialEntry,
    pour_k: float,
    time_s: float,
    all_solid: bool,
) -> list[RuleWarning]:
    diffusivity = _least_diffusivity_m2_per_s(problem, metal.material_id, pour_k)
    layer_m = math.sqrt(diffusivity * time_s)
    voxels = layer_m / max(domain.spacing_m)
    if voxels >= MIN_HEATED_METAL_LAYER_VOXELS:
        return []
    shown = math.floor(10.0 * voxels) / 10.0
    if not all_solid:
        text = (
            f"the grid may be too coarse for {metal.material} next to a chill: the layer of metal "
            f"that heat crosses was {_layer_text(voxels)} thick when the run ended"
        )
        enough_s = _time_of_layer_s(domain, MIN_HEATED_METAL_LAYER_VOXELS, diffusivity)
        return [
            _unfinished_warning(
                HEATED_METAL_LAYER_QUANTITY,
                voxels,
                MIN_HEATED_METAL_LAYER_VOXELS,
                enough_s,
                text,
                "inexact, too short or too long",
            )
        ]
    return [
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=HEATED_METAL_LAYER_QUANTITY,
            value=voxels,
            valid_range=ValidityRange(min=MIN_HEATED_METAL_LAYER_VOXELS, max=math.inf, unit="1"),
            message=(
                f"the grid is coarse for {metal.material} next to a chill: the layer of metal that "
                f"heat crosses in the time to the last solidification was about {shown:g} voxels "
                f"thick, and at least {MIN_HEATED_METAL_LAYER_VOXELS:g} are needed. The last "
                "solidification time can be clearly too short or too long. "
                "It takes voxels of about "
                f"{layer_m / MIN_HEATED_METAL_LAYER_VOXELS:.2g}"
                " m or smaller to avoid "
                "this. A run without this warning can still be inexact: compare the times of two "
                "voxel sizes"
            ),
        )
    ]


def _time_of_layer_s(domain: MaterialDomain, voxels: float, diffusivity_m2_per_s: float) -> float:
    """When the heated layer is ``voxels`` thick."""
    return (voxels * max(domain.spacing_m)) ** 2 / diffusivity_m2_per_s


def _rounded_up(time_s: float) -> str:
    """Two digits, never less than the time: a run that ends at it gets no warning."""
    step = 10.0 ** (math.floor(math.log10(time_s)) - 1)
    return f"{float(f'{math.ceil(time_s / step * (1.0 - 1e-9)) * step:.2g}'):.12g}"


def _layer_text(voxels: float) -> str:
    """The thickness of the layer, rounded down: never the number that it should have."""
    shown = math.floor(10.0 * voxels) / 10.0
    return f"about {shown:g} voxels" if shown > 0.0 else "less than 0.1 voxels"


def _unfinished_warning(
    quantity: str, voxels: float, needed: float, enough_s: float, text: str, error: str
) -> RuleWarning:
    """The warning of a run that ended before all metal was solid (module docstring)."""
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=quantity,
        value=voxels,
        valid_range=ValidityRange(min=needed, max=math.inf, unit="1"),
        message=(
            f"{text}, and at least {needed:g} are needed when the last metal becomes solid. These "
            f"voxels give that only if it takes about {_rounded_up(enough_s)} s or longer. If it "
            f"is sooner, the solidification times are {error}, and a later end time alone does "
            "not help: take smaller voxels. A run without this warning can still be inexact: "
            "compare the times of two voxel sizes"
        ),
    )


def _least_diffusivity_m2_per_s(problem: ConductionProblem, material: int, pour_k: float) -> float:
    """The least conductivity of a material over its mean heat capacity without latent heat, from
    the lowest temperature of the run to the pouring temperature.

    The mean keeps a narrow peak of the heat capacity from counting like a wide one. The slope of
    an enthalpy table holds the latent heat, so the freezing range is left out of its mean. A table
    that is steep beyond the solidus or the liquidus makes the layer too thin here, so the warning
    can be needless then.
    """
    enthalpy = problem.enthalpy_tables[material]
    conductivity = problem.conductivity_tables[material]
    low_k = min(problem.temperature_range_k[0], pour_k)
    inside = (conductivity.temperature_k > low_k) & (conductivity.temperature_k < pour_k)
    ends = conductivity.at(np.array([low_k, pour_k]))
    least = float(min(*ends, *conductivity.conductivity_w_per_m_k[inside]))
    nodes = enthalpy.node_temperature_k
    heat, width_k = 0.0, 0.0
    ranges_k = [(low_k, pour_k)]
    solid = enthalpy.fully_solid_enthalpy_j_per_m3
    liquid = enthalpy.fully_liquid_enthalpy_j_per_m3
    if enthalpy.node_solid_fraction is None and solid is not None and liquid is not None:
        solidus_k, liquidus_k = enthalpy.temperature_k([solid, liquid]).tolist()
        ranges_k = [(low_k, min(solidus_k, pour_k)), (max(liquidus_k, low_k), pour_k)]
    for start_k, end_k, (left, right) in zip(
        nodes[:-1], nodes[1:], enthalpy.segment_heat_capacity_j_per_m3_k, strict=True
    ):
        for from_k, to_k in ranges_k:
            a, b = max(start_k, from_k), min(end_k, to_k)
            if a < b:  # linear in between, so the value in the middle is the mean
                middle = (0.5 * (a + b) - start_k) / (end_k - start_k)
                heat += (b - a) * (left + middle * (right - left))
                width_k += b - a
    return least * width_k / heat
