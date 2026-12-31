"""Accuracy of the solidification solver on simple solids in a sand box (issue #2185).

Usage::

    uv run python tools/solid_convergence_study.py PART [PART ...]
        [--contacts 300 3000 perfect] [--voxels 4 8 16 32] [--out study.json]

**Every material in this tool is fictitious.** The values are chosen to have the size of steel
and sand, they describe no real material, and none of them may be copied into ``data/``.

Parts, independent of each other. Each takes from ten seconds to two minutes. ``grid-sphere``,
``grid-cube``, ``staircase``, ``voxels-cube``, ``voxels-curved`` and ``voxels-offset`` take that
for each contact, so give ``--contacts`` to split them:

* ``reference``, ``reference-checks``: checks of the one-dimensional reference itself, and against
  the solver on the same cells.
* ``grid-plate``, ``grid-cylinder``, ``grid-sphere``, ``grid-cube``: last solidification time and
  temperature curves at fixed points for a voxel size h, h/2, h/4 and h/8, with the observed
  order.
* ``time-step``, ``time-step-coarse``, ``time-step-plates``: the effect of the step safety factor
  at 8 voxels per wall, at 2 and 4, and on the plates of issue #2409.
* ``staircase``, ``staircase-fine``: solids that are turned or curved against the grid.
* ``sand-box``: the thickness of the sand and the warning about it.
* ``voxels-plate``, ``voxels-cube``, ``voxels-curved``: the error against the number of voxels
  across the wall.
* ``voxels-offset``: the same for walls that are no whole number of voxels.
* ``sand-or-metal``: which of the two materials needs the fine grid.
* ``materials``, ``materials-cube``: other fictitious materials.

``--contacts`` changes the grid parts, ``staircase``, ``voxels-cube``, ``voxels-curved``,
``voxels-offset`` and ``sand-or-metal``; ``--voxels`` changes the grid parts only.

The solids are those of ``mrfoundry.geometry.t0``, voxelized with ``generate_voxel_grid`` and put
into sand with ``generate_material_domain``. To save time only a part of the domain is computed
where planes of symmetry allow it: one eighth of the sphere and the cube, a quarter of one layer
of the cylinder, one column of the plate. No heat passes the cuts, so the plate and the cylinder
stand for endless ones. The part is refused when the cells are not mirror images.

References:

* **independent:** plate, cylinder and sphere against ``tools/radial_solidification.py``, a
  one-dimensional solution that shares no code with ``mrfoundry.solid``. It does share the
  physical model and the formula of the heat flow between two cells.
* **not independent:** the cube against the solver itself on finer grids, extrapolated.

The comparison with the Neumann solution of freezing is not here: TODO(source), it waits for a
page of a handbook.

The tool prints Markdown tables. It has no pass or fail limit and returns 0 when it ran. Lengths
are printed in millimeters; the conversion happens only there (rule 1). ``--out`` writes all
numbers as JSON in SI units. Report: ``docs/measurements/solid-convergence.md``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from itertools import pairwise, product
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.units import m_to_mm
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    DEFAULT_ALIGNMENT,
    Alignment,
    DomainBody,
    MaterialCategory,
    MaterialDomain,
    PlanePlacement,
    ReferencePlane,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.alignment import AXES
from mrfoundry.solid import (
    BOX_HEATING_TOLERANCE,
    DEFAULT_SAFETY_FACTOR,
    Adiabatic,
    InstantFill,
    OuterConditions,
    RunSettings,
    Thermocouple,
    simulate_solidification,
)

# Sibling tools are not a package; they are found through the script directory above.
radial = importlib.import_module("radial_solidification")
_CONVERGENCE_REPORT = importlib.import_module("convergence_report")
out_path_error = _CONVERGENCE_REPORT.out_path_error
write_out = _CONVERGENCE_REPORT.write_out

type FloatArray = NDArray[np.float64]
type Record = dict[str, Any]

# --- the fictitious case --------------------------------------------------------------------

METAL = radial.Medium(
    density_kg_per_m3=7000.0,
    temperature_k=(300.0, 1700.0, 1750.0, 1800.0),
    specific_heat_j_per_kg_k=(500.0, 800.0, 850.0, 850.0),
    conductivity_w_per_m_k=(45.0, 28.0, 25.0, 25.0),
    latent_heat_j_per_kg=250e3,
    solidus_k=1700.0,
    liquidus_k=1750.0,
)
"""The fictitious alloy, the one of issues #2408 and #2409, so that numbers can be compared."""

SAND = radial.Medium(
    density_kg_per_m3=1600.0,
    temperature_k=(300.0, 800.0, 1800.0),
    specific_heat_j_per_kg_k=(800.0, 1100.0, 1200.0),
    conductivity_w_per_m_k=(0.8, 0.6, 1.4),
)
"""The fictitious sand, from the same issues."""

SAND_WITH_PEAK = radial.Medium(
    density_kg_per_m3=1600.0,
    temperature_k=(300.0, 360.0, 380.0, 400.0, 800.0, 1800.0),
    specific_heat_j_per_kg_k=(800.0, 836.0, 10000.0, 860.0, 1100.0, 1200.0),
    conductivity_w_per_m_k=(0.8, 0.776, 0.768, 0.76, 0.6, 1.4),
)
"""The fictitious sand with a peak of its specific heat, the form in which a table could hold the
heat that evaporates moisture. The size of the peak is fictitious as well."""

POUR_K = 1800.0
MOLD_K = 300.0

PERFECT = math.inf
PERFECT_CONTACT_W_PER_M2_K = 1e12
"""Stands for a perfect contact in the solver, which needs a number. Its resistance is less than
a millionth of a millionth of a kelvin per W/m2; half a voxel of sand has more than 1e-4."""

CONTACTS = (300.0, 3000.0, PERFECT)
END_TIME_S = 1e4
"""Longer than any case that freezes at all; every run stops when the metal is solid. With too
little sand the metal never becomes solid, because no heat leaves the box."""

REFERENCE_SHELLS = 200
REFERENCE_GRADING = 20.0
"""The widest shell over the narrowest. Numerical parameters; part ``reference`` checks them."""

HISTORY_SAMPLES = 400
"""Times at which two temperature curves are compared."""


# --- solids ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Body:
    """A solid, the part of its domain that is computed, and its reference.

    Attributes:
        name: what the tables call it.
        wall_m: thickness, diameter or edge: the length that "voxels per wall" divides.
        solid: makes the T0 solid for a voxel size. Endless solids get a height of two voxels.
        keep: per axis ``"all"``, ``"half"`` (from the middle plane up) or ``"one"`` (one layer).
        probe_axis: the axis the probes lie on.
        shape: the shape of the one-dimensional reference, or ``None``.
    """

    name: str
    wall_m: float
    solid: Callable[[float], t0.T0Solid]
    keep: tuple[str, str, str]
    probe_axis: int
    shape: str | None


def plate(wall_m: float) -> Body:
    """An endless plate."""
    return Body(
        "plate",
        wall_m,
        lambda h_m: t0.plate(wall_m, 2.0 * h_m, 2.0 * h_m),
        ("one", "one", "all"),
        2,
        "plate",
    )


def cylinder(diameter_m: float) -> Body:
    """An endless cylinder along the grid."""
    return Body(
        "cylinder",
        diameter_m,
        lambda h_m: t0.cylinder(diameter_m / 2.0, 2.0 * h_m),
        ("half", "half", "one"),
        0,
        "cylinder",
    )


@cache
def _sphere(diameter_m: float) -> t0.T0Solid:
    return t0.sphere(diameter_m / 2.0, 5)


def sphere(diameter_m: float) -> Body:
    """A sphere."""
    return Body("sphere", diameter_m, lambda _: _sphere(diameter_m), ("half",) * 3, 0, "sphere")


def cube(edge_m: float) -> Body:
    """A cube along the grid."""
    return Body("cube", edge_m, lambda _: t0.cube(edge_m), ("half",) * 3, 0, None)


def turned(solid: t0.T0Solid, degrees: float) -> t0.T0Solid:
    """``solid`` turned about the z axis."""
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    turn = np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]])
    mesh = SurfaceMesh.from_arrays(solid.mesh.vertices_m @ turn, solid.mesh.faces)
    return replace(solid, mesh=mesh)


def turned_cube(edge_m: float) -> Body:
    """The cube turned by 45 degrees about z; its four side faces are oblique, two stay flat."""
    return replace(cube(edge_m), name="cube, 45 deg", solid=lambda _: turned(t0.cube(edge_m), 45.0))


# --- the solver under test ------------------------------------------------------------------


def _material(name: str, entries: Sequence[Record], **fields: Any) -> ResolvedMaterial:
    common = {
        "description": "Fictitious value of a numerical study.",
        "confidence": "low",
        "origin": "default",
        "source": "TODO(source)",
        "reason": "Fictitious: it describes no real material.",
    }
    given = [{**common, **entry} for entry in entries]
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material of a numerical study, not a real one.",
            "properties": [entry for entry in given if "value" in entry],
            "tables": [entry for entry in given if "values" in entry],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def _scalar(prop: str, unit: str, value: float, **extra: Any) -> Record:
    valid = {"min": 0.0, "max": math.inf, "unit": unit}
    return {"property": prop, "unit": unit, "value": value, "valid_range": valid, **extra}


def _table(
    prop: str, unit: str, at_k: Sequence[float], values: Sequence[float], **x: Any
) -> Record:
    return {"property": prop, "unit": unit, "temperature_k": [*at_k], "values": [*values], **x}


def _medium_entries(medium: Any) -> list[Record]:
    at = medium.temperature_k
    return [
        _scalar(
            "density_solid_kg_per_m3", "kg/m3", medium.density_kg_per_m3, at_temperature_k=MOLD_K
        ),
        _table("specific_heat_j_per_kg_k", "J/(kg*K)", at, medium.specific_heat_j_per_kg_k),
        _table("thermal_conductivity_w_per_m_k", "W/(m*K)", at, medium.conductivity_w_per_m_k),
    ]


def solver_materials(
    metal: Any, sand: Any, contact_w_per_m2_k: float
) -> dict[str, ResolvedMaterial]:
    """The fictitious materials in the format of the solver."""
    contact = min(contact_w_per_m2_k, PERFECT_CONTACT_W_PER_M2_K)
    ends_k = (metal.temperature_k[0], metal.solidus_k, metal.liquidus_k, metal.temperature_k[-1])
    materials = [
        _material(
            "fictitious_alloy",
            [
                *_medium_entries(metal),
                _scalar("latent_heat_j_per_kg", "J/kg", metal.latent_heat_j_per_kg),
                _table("solid_fraction", "1", ends_k, (1.0, 1.0, 0.0, 0.0), basis="mass"),
            ],
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        _material("fictitious_sand", _medium_entries(sand), kind="mold"),
        _material(
            "fictitious_contact",
            [_scalar("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", contact)],
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_sand",
        ),
    ]
    return {material.id: material for material in materials}


def keep_part(domain: MaterialDomain, keep: Sequence[str]) -> tuple[MaterialDomain, list[str]]:
    """The part of ``domain`` that is computed (:class:`Body`), and what was kept per axis.

    An odd number of cells has no face in the middle to cut at, so there all are kept.

    Raises:
        ValueError: if a half is asked for and the cells are not mirror images.
    """
    ids = domain.material_ids
    slices = []
    kept = []
    for axis, wanted in enumerate(keep):
        count = ids.shape[axis]
        if wanted == "half" and not np.array_equal(ids, np.flip(ids, axis)):
            raise ValueError(f"the {count} cells along axis {axis} are not mirror images")
        how = "all" if wanted == "half" and count % 2 else wanted
        kept.append(how)
        start = 0 if how == "all" else count // 2
        slices.append(slice(start, start + 1 if how == "one" else None))
    origin = [
        at + cut.start * width
        for at, cut, width in zip(domain.origin_m, slices, domain.spacing_m, strict=True)
    ]
    part = MaterialDomain(
        ids[tuple(slices)].copy(),
        (origin[0], origin[1], origin[2]),
        domain.spacing_m,
        domain.table,
        domain.alignment,
    )
    return part, kept


def outer_warming_k(
    domain: MaterialDomain, temperature_k: FloatArray, keep: Sequence[str]
) -> float:
    """Largest warming of the mold cells at the real outer sides, without the cuts.

    The runs of this study leave the cuts adiabatic and do not name them as ``SymmetryPlane``, so
    the warning of the solver takes the cells there as well, which are as hot as the casting. It
    says nothing about a part of a domain.
    """
    mold = domain.mask_of(MaterialCategory.SAND)
    warmest = 0.0
    for axis, how in enumerate(keep):
        for layer in {"all": (0, -1), "half": (-1,), "one": ()}[how]:
            at = tuple(layer if a == axis else slice(None) for a in range(3))
            warmest = max(warmest, float(np.max(temperature_k[at][mold[at]])) - MOLD_K)
    return warmest


def wall_area_m2(
    body: Body, solid: t0.T0Solid, domain: MaterialDomain, keep: Sequence[str]
) -> float:
    """Area of the ideal wall towards the sand in the part that is computed, without the cuts."""
    hx_m, hy_m, hz_m = domain.spacing_m
    if body.keep.count("one") == 2:
        return 2.0 * hx_m * hy_m
    area_m2 = math.pi * body.wall_m * hz_m if body.keep.count("one") else solid.area_m2
    return float(area_m2 / 2.0 ** list(keep).count("half"))


@dataclass(frozen=True, eq=False)
class Run:
    """What the study takes from a run of the solver.

    ``volume_ratio`` is the volume of the metal voxels over that of the ideal solid, and
    ``area_ratio`` that of their faces towards the sand over its surface. ``solid_s`` is NaN when
    the metal was not solid at the end.
    """

    voxel_m: float
    voxels: float
    solid_s: float
    history_s: FloatArray
    history_k: FloatArray
    warming_k: float
    box_warning_k: float | None
    area_ratio: float
    volume_ratio: float
    cells: int
    steps: int
    wall_time_s: float


def run_solver(
    body: Body,
    voxel_m: float,
    contact_w_per_m2_k: float,
    sand_m: float,
    *,
    whole: bool = False,
    safety_factor: float | None = None,
    probes_m: Sequence[float] = (),
    media: tuple[Any, Any] = (METAL, SAND),
    alignment: Alignment = DEFAULT_ALIGNMENT,
) -> Run:
    """Freeze ``body`` with the solver under test.

    The default alignment shrinks the voxels until the bounding box is a whole number of them.
    """
    started = time.perf_counter()
    solid = body.solid(voxel_m)
    mesh = solid.mesh
    grid = generate_voxel_grid(mesh, voxel_m, thinnest_wall_m=body.wall_m, alignment=alignment).grid
    generated = generate_material_domain(
        [DomainBody("casting", MaterialCategory.CASTING, "fictitious_alloy", mesh)],
        grid,
        sand_thickness_m=sand_m,
        sand_material="fictitious_sand",
    )
    # This study measures the scheme without the factors of the contact area, which the domain has
    # since solver version 5: tools/contact_area_study.py measures those.
    generated = replace(generated, contact_area=None)
    domain, keep = keep_part(generated.domain, ("all",) * 3 if whole else body.keep)
    # The middle of the cylinder and the plate lies on a face of the kept layer, off its center;
    # nothing changes along those axes.
    positions = np.zeros((len(probes_m), 3))
    positions[:, body.probe_axis] = probes_m
    result = simulate_solidification(
        generated if whole else domain,
        solver_materials(*media, contact_w_per_m2_k),
        initial=InstantFill(pour_temperature_k=POUR_K, mold_temperature_k=MOLD_K),
        # Nor with longer steps in the mold: docs/measurements/long-mold-steps.md measures those.
        settings=RunSettings(
            END_TIME_S, safety_factor=safety_factor, stop_when_solid=True, long_mold_steps=False
        ),
        outer=OuterConditions(open_metal=Adiabatic()),
        thermocouples=[
            Thermocouple(f"probe {index}", (float(x), float(y), float(z)))
            for index, (x, y, z) in enumerate(positions)
        ],
    )
    box = [w.value for w in result.warnings if w.quantity == "outer_mold_temperature_rise_k"]
    unfinished = any(w.quantity == "metal_not_solid_volume_m3" for w in result.warnings)
    curves = [record.temperature_k for record in result.thermocouples]
    metal_and_sand = (
        *domain.table.ids_of(MaterialCategory.CASTING),
        *domain.table.ids_of(MaterialCategory.SAND),
    )
    return Run(
        voxel_m=max(domain.spacing_m),
        voxels=body.wall_m / max(domain.spacing_m),
        solid_s=math.nan if unfinished else float(np.nanmax(result.solidification_time_s)),
        history_s=result.thermocouples[0].time_s if curves else np.zeros(0),
        history_k=np.column_stack(curves) if curves else np.zeros((0, 0)),
        warming_k=outer_warming_k(domain, result.outputs[-1].temperature_k, keep),
        box_warning_k=box[0] if box and whole else None,
        area_ratio=domain.face_area_m2(*metal_and_sand) / wall_area_m2(body, solid, domain, keep),
        volume_ratio=generated.domain.volume_of_m3(MaterialCategory.CASTING) / solid.volume_m3,
        cells=domain.cell_count,
        steps=result.time_step.step_count,
        wall_time_s=time.perf_counter() - started,
    )


# --- the reference --------------------------------------------------------------------------


@cache
def reference(
    shape: str,
    wall_m: float,
    contact_w_per_m2_k: float,
    sand_m: float,
    *,
    probes_m: tuple[float, ...] = (),
    media: tuple[Any, Any] = (METAL, SAND),
    shells: int = REFERENCE_SHELLS,
    metal_voxel_m: float | None = None,
    sand_voxel_m: float | None = None,
) -> Any:
    """The one-dimensional solution, on graded shells or, where a voxel is given, on even ones."""
    half_m = wall_m / 2.0
    metal_edges_m = (
        radial.graded_edges_m(half_m, 0.0, shells, REFERENCE_GRADING)[::-1]
        if metal_voxel_m is None
        else radial.uniform_edges_m(0.0, half_m, round(half_m / metal_voxel_m))
    )
    sand_edges_m = (
        radial.graded_edges_m(half_m, half_m + sand_m, shells, REFERENCE_GRADING)
        if sand_voxel_m is None
        else radial.uniform_edges_m(half_m, half_m + sand_m, round(sand_m / sand_voxel_m))
    )
    case = radial.RadialCase(shape, half_m, sand_m, contact_w_per_m2_k, POUR_K, MOLD_K)
    solution = radial.solve(case, *media, metal_edges_m, sand_edges_m, end_time_s=END_TIME_S)
    if not probes_m:
        return solution
    times = np.linspace(0.0, solution.solidification_time_s, HISTORY_SAMPLES + 1)[1:-1]
    return radial.solve(
        case,
        *media,
        metal_edges_m,
        sand_edges_m,
        end_time_s=END_TIME_S,
        probes_m=probes_m,
        output_times_s=tuple(times),
    )


# --- numbers and tables ---------------------------------------------------------------------


def observed_order(coarse: float, middle: float, fine: float) -> float | None:
    """The order p of three values at h, h/2 and h/4 whose error falls as h**p.

    ``None`` where the two differences do not have one sign or do not fall: there is no order.
    """
    first, second = coarse - middle, middle - fine
    if second == 0.0 or not first / second > 1.0:
        return None
    return math.log2(first / second)


def extrapolated(coarse: float, middle: float, fine: float) -> float | None:
    """The limit of three values at h, h/2 and h/4 with their observed order."""
    order = observed_order(coarse, middle, fine)
    return None if order is None else fine + (fine - middle) / (2.0**order - 1.0)


def curve_errors(run: Run, times_s: FloatArray, curves_k: FloatArray) -> list[Record]:
    """Root mean square and largest difference of every probe curve of ``run``."""
    at = times_s[times_s <= run.history_s[-1]]
    errors = []
    for column in range(curves_k.shape[1]):
        own = np.interp(at, run.history_s, run.history_k[:, column])
        difference = own - curves_k[: at.size, column]
        errors.append(
            {
                "rms_k": float(np.sqrt(np.mean(difference**2))),
                "max_k": float(np.max(np.abs(difference))),
                "at_s": float(at[np.argmax(np.abs(difference))]),
            }
        )
    return errors


def contact_name(value: float) -> str:
    """The contact for a table."""
    return "perfect" if math.isinf(value) else f"{value:g}"


def percent(value: float | None, digits: int = 2) -> str:
    """A share as a signed percentage."""
    return "-" if value is None or math.isnan(value) else f"{100.0 * value:+.{digits}f} %"


def number(value: float | None, digits: int = 2) -> str:
    """A number, or ``-``."""
    return "-" if value is None or math.isnan(value) else f"{value:.{digits}f}"


def markdown(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """A Markdown table; the first column is text."""
    lines = [headers, ["---", *["---:"] * (len(headers) - 1)], *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


@dataclass(frozen=True)
class Options:
    """What the command line changes."""

    contacts: tuple[float, ...] = CONTACTS
    voxels: tuple[int, ...] = (4, 8, 16, 32)


def progress(text: str) -> None:
    """A line on stderr."""
    print(text, file=sys.stderr, flush=True)


# --- parts ----------------------------------------------------------------------------------

STAIRCASE_AREA_RATIO = {"plate": 1.0, "cylinder": 4.0 / math.pi, "sphere": 1.5}
"""Area of fine voxel faces over that of the ideal wall: the mean of ``|nx| + |ny| + |nz|`` over
the wall with the unit normal n. The bodies lie along the grid."""


def grid_study(body: Body, sand_m: float, options: Options) -> tuple[str, list[Record]]:
    """h, h/2, h/4 and h/8 for one solid."""
    half_m = body.wall_m / 2.0
    probes_m = (0.0, half_m / 2.0, half_m + 0.005, half_m + 0.010)
    records: list[Record] = []
    rows, curve_rows = [], []
    for contact in options.contacts:
        runs = []
        for voxels in options.voxels:
            run = run_solver(body, body.wall_m / voxels, contact, sand_m, probes_m=probes_m)
            progress(f"{body.name} {contact_name(contact)} N={voxels}: {run.wall_time_s:.1f} s")
            runs.append(run)
        times = [run.solid_s for run in runs]
        # On a staircase the volume and the area of the voxels jump from grid to grid, so the
        # times do not follow a power of the voxel size and have no limit to extrapolate to.
        smooth = body.shape in (None, "plate")
        limit = extrapolated(*times[-3:]) if smooth and len(times) >= 3 else None
        staircase_s = None
        if body.shape is None:
            exact_s, curves_s, curves_k = limit, runs[-1].history_s, runs[-1].history_k
        else:
            solution = reference(body.shape, body.wall_m, contact, sand_m, probes_m=probes_m)
            exact_s, curves_s, curves_k = (
                solution.solidification_time_s,
                solution.time_s,
                solution.temperature_k,
            )
            ratio = STAIRCASE_AREA_RATIO[body.shape]
            if ratio > 1.0 and math.isfinite(contact):
                wide = reference(body.shape, body.wall_m, contact * ratio, sand_m)
                staircase_s = wide.solidification_time_s
        for index, run in enumerate(runs):
            error = None if exact_s is None else run.solid_s / exact_s - 1.0
            order = observed_order(*times[index - 2 : index + 1]) if index >= 2 else None
            compared = body.shape is not None or index < len(runs) - 1
            curves = curve_errors(run, curves_s, curves_k) if compared else []
            records.append(
                {
                    "body": body.name,
                    "wall_m": body.wall_m,
                    "sand_m": sand_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "voxel_m": run.voxel_m,
                    "voxels": run.voxels,
                    "cells": run.cells,
                    "steps": run.steps,
                    "solid_s": run.solid_s,
                    "reference_s": exact_s,
                    "reference_with_staircase_area_s": staircase_s,
                    "extrapolated_s": limit,
                    "error": error,
                    "observed_order": order,
                    "outer_warming_k": run.warming_k,
                    "area_ratio": run.area_ratio,
                    "volume_ratio": run.volume_ratio,
                    "probes_m": list(probes_m),
                    "curve_errors": curves,
                }
            )
            label = contact_name(contact) if index == 0 else ""
            rows.append(
                [
                    label,
                    number(m_to_mm(run.voxel_m), 3),
                    f"{run.voxels:.0f}",
                    number(run.solid_s),
                    percent(error),
                    number(order),
                    percent(run.volume_ratio - 1.0, 1),
                ]
            )
            if curves:
                curve_rows.append(
                    [label, f"{run.voxels:.0f}"]
                    + [f"{c['rms_k']:.1f} / {c['max_k']:.1f}" for c in curves]
                )
        note = "" if staircase_s is None else f" (area of the staircase: {staircase_s:.2f})"
        rows.append(["", "limit", "", number(limit), "", "", ""])
        rows.append(["", "reference", "", number(exact_s) + note, "", "", ""])
    text = [
        f"### {body.name}, wall {m_to_mm(body.wall_m):g} mm, {m_to_mm(sand_m):g} mm of sand",
        "",
        "Last solidification time. "
        + (
            "Reference: one-dimensional, independent."
            if body.shape
            else "Reference: the solver itself, extrapolated from its three finest grids."
        ),
        "",
        markdown(
            [
                "h, W/(m2 K)",
                "voxel, mm",
                "voxels per wall",
                "time, s",
                "error",
                "observed order",
                "volume",
            ],
            rows,
        ),
        "",
        "Temperature curves until the metal is solid, root mean square / largest difference in K"
        + (" from the reference." if body.shape else " from the finest grid."),
        "",
        markdown(
            ["h, W/(m2 K)", "voxels per wall"]
            + [
                f"{'metal' if p < half_m else 'sand'}, {m_to_mm(p):g} mm from the middle"
                for p in probes_m
            ],
            curve_rows,
        ),
    ]
    return "\n".join(text), records


def time_step_study(voxel_numbers: Sequence[int]) -> tuple[str, list[Record]]:
    """The step safety factor: the default, half of it, just below the limit."""
    factors = (0.05, DEFAULT_SAFETY_FACTOR / 2.0, DEFAULT_SAFETY_FACTOR, 0.999)
    records: list[Record] = []
    rows = []
    bodies = ((plate(0.02), 0.1), (cylinder(0.04), 0.06), (cube(0.04), 0.03))
    for (body, sand_m), voxels in product(bodies, voxel_numbers):
        voxel_m = body.wall_m / voxels
        # The middle, and the center of the metal voxel at the contact.
        probes_m = (0.0, body.wall_m / 2.0 - voxel_m / 2.0)
        for contact in CONTACTS:
            runs = [
                run_solver(body, voxel_m, contact, sand_m, safety_factor=f, probes_m=probes_m)
                for f in factors
            ]
            finer = run_solver(body, voxel_m / 2.0, contact, sand_m)
            row = [body.name, str(voxels), contact_name(contact), number(runs[0].solid_s, 3)]
            for factor, run in zip(factors, runs, strict=True):
                change = run.solid_s / runs[0].solid_s - 1.0
                curves = curve_errors(run, runs[0].history_s, runs[0].history_k)
                rise = float(np.max(np.diff(run.history_k[:, 1])))
                records.append(
                    {
                        "body": body.name,
                        "contact_w_per_m2_k": contact_name(contact),
                        "voxels": run.voxels,
                        "safety_factor": factor,
                        "steps": run.steps,
                        "solid_s": run.solid_s,
                        "change_from_smallest_factor": change,
                        "curve_changes": curves,
                        "largest_rise_in_a_step_k": rise,
                    }
                )
                if factor != factors[0]:
                    row.append(percent(change, 4))
            row.append(percent(finer.solid_s / runs[2].solid_s - 1.0))
            row += [number(float(np.max(np.diff(run.history_k[:, 1])))) for run in runs[2:]]
            rows.append(row)
            progress(f"{body.name} {voxels} voxels {contact_name(contact)}: done")
    text = [
        "### Step safety factor",
        "",
        f"Change of the last solidification time against a factor of {factors[0]:g}. Last two "
        "columns: largest rise of the temperature of the metal voxel at the contact in one step.",
        "",
        markdown(
            ["solid", "voxels per wall", "h, W/(m2 K)", f"time at {factors[0]:g}, s"]
            + [f"factor {f:g}" for f in factors[1:]]
            + ["half the voxel instead", "rise at 0.5, K", "rise at 0.999, K"],
            rows,
        ),
    ]
    return "\n".join(text), records


def time_step_plates_study(_options: Options) -> tuple[str, list[Record]]:
    """The change that issue #2409 gives, from a factor of 0.1 to 1, on its plates."""
    records: list[Record] = []
    # One column of cells has no neighbors at its sides, so its step
    # limit is three times that of a block of the same voxels; a third of it is the block's step.
    rows = []
    for wall_m, contact in ((0.008, 400.0), (0.02, 400.0), (0.02, 2000.0), (0.06, 2000.0)):
        row = [f"plate {m_to_mm(wall_m):g} mm", contact_name(contact)]
        for voxels in (4, 8):
            for share in (1.0, 1.0 / 3.0):
                small, large = (
                    run_solver(
                        plate(wall_m),
                        wall_m / voxels,
                        contact,
                        sand_layer_m(wall_m),
                        safety_factor=factor * share,
                    ).solid_s
                    for factor in (0.1, 1.0)
                )
                change = large / small - 1.0
                records.append(
                    {
                        "body": "plate",
                        "wall_m": wall_m,
                        "contact_w_per_m2_k": contact_name(contact),
                        "voxels": voxels,
                        "share_of_column_limit": share,
                        "change_from_factor_0.1_to_1": change,
                    }
                )
                row.append(percent(change, 3))
        rows.append(row)
        progress(f"{row[0]} {row[1]}: done")
    text = [
        "### Step safety factor, plates of issue #2409",
        "",
        "Change of the time from a factor of 0.1 to 1, for one column of cells (as everywhere in "
        "this study) and for the steps of a block of the same voxels.",
        "",
        markdown(
            ["solid", "h, W/(m2 K)"]
            + [f"{n} voxels, {what}" for n in (4, 8) for what in ("column", "block")],
            rows,
        ),
    ]
    return "\n".join(text), records


LIMIT_VOXELS = (6, 12, 24)
"""Voxels per edge of the three grids whose extrapolated value is the reference of the cube, other
than in part ``grid-cube``."""


def cube_limit_s(
    edge_m: float,
    contact_w_per_m2_k: float,
    sand_m: float,
    voxels: Sequence[int] = LIMIT_VOXELS,
    *,
    media: tuple[Any, Any] = (METAL, SAND),
) -> float:
    """The time of the cube along the grid, extrapolated from three grids of the solver itself."""
    coarse_s, middle_s, fine_s = (
        run_solver(cube(edge_m), edge_m / n, contact_w_per_m2_k, sand_m, media=media).solid_s
        for n in voxels
    )
    limit_s = extrapolated(coarse_s, middle_s, fine_s)
    if limit_s is None:
        raise ValueError(f"the cube on {[*voxels]} voxels has no limit")
    return limit_s


def staircase_study(
    contacts: Sequence[float],
    voxels: Sequence[int],
    *,
    short: bool = False,
    limit_voxels: Sequence[int] = LIMIT_VOXELS,
) -> tuple[str, list[Record]]:
    """The same cube along the grid and turned; cylinder and sphere with the area corrected.

    ``short`` leaves out the corrected area and the bodies that the grid parts hold at the same
    voxels or finer ones along the grid. The reference of both cubes is extrapolated from
    ``limit_voxels``, three grids along the edges.
    """
    sand_m = 0.03
    edge_m = 0.04
    voxels_m = [edge_m / n for n in voxels]
    records: list[Record] = []
    rows = []
    for contact in contacts:
        cube_s = cube_limit_s(edge_m, contact, sand_m, limit_voxels)
        for body, exact_s in (
            (cube(edge_m), cube_s),
            (turned_cube(edge_m), cube_s),
            (cylinder(edge_m), None),
            (sphere(edge_m), None),
        ):
            if body.shape is not None:
                exact_s = reference(body.shape, edge_m, contact, sand_m).solidification_time_s
            assert exact_s is not None
            if short and body.name in ("cube", "cylinder"):
                continue
            area_ratios: list[float] = []
            for divided in (False, True):
                if divided and (short or math.isinf(contact) or body.name == "cube"):
                    continue
                row = [body.name, contact_name(contact), "yes" if divided else "no"]
                row.append(number(exact_s, 1))
                for index, voxel_m in enumerate(voxels_m):
                    ratio = area_ratios[index] if divided else 1.0
                    run = run_solver(body, voxel_m, contact / ratio, sand_m)
                    if not divided:
                        area_ratios.append(run.area_ratio)
                    error = run.solid_s / exact_s - 1.0
                    records.append(
                        {
                            "body": body.name,
                            "contact_w_per_m2_k": contact_name(contact),
                            "contact_divided_by": ratio,
                            "area_ratio": run.area_ratio,
                            "voxel_m": run.voxel_m,
                            "solid_s": run.solid_s,
                            "reference_s": exact_s,
                            "error": error,
                        }
                    )
                    row.append(percent(error, 1))
                row.insert(3, f"{min(area_ratios):.2f} to {max(area_ratios):.2f}")
                rows.append(row)
                progress(f"{' '.join(row[:3])}: done")
    text = [
        "### Oblique and curved walls, wall 40 mm, 30 mm of sand",
        "",
        markdown(
            ["solid", "h, W/(m2 K)", "h divided by the area ratio", "area ratio", "reference, s"]
            + [f"{m_to_mm(v):.2f} mm" for v in voxels_m],
            rows,
        ),
    ]
    return "\n".join(text), records


def sand_box_study(
    thicknesses_m: Sequence[float] = (0.01, 0.015, 0.02, 0.025, 0.03, 0.04, 0.05, 0.07),
    shares: Sequence[float] = (0.75, 1.0, 1.25, 1.5, 2.0, 3.0),
) -> tuple[str, list[Record]]:
    """Whole domains with little and much sand, and endless ones with the reference.

    ``shares`` are the thicknesses of the endless ones over the wall.
    """
    records: list[Record] = []
    text = [
        "### Sand box, whole domains at 5 mm voxels",
        "",
        "Change of the last solidification time against the thickest box (the solver itself), and "
        f"the warming of the outer sand. The solver warns above {BOX_HEATING_TOLERANCE:.0%} of "
        f"the difference between pouring and mold temperature, "
        f"{BOX_HEATING_TOLERANCE * (POUR_K - MOLD_K):g} K here.",
        "",
    ]
    whole_plate = Body(
        "plate 20 x 100 x 100 mm",
        0.02,
        lambda _: t0.plate(0.02, 0.1, 0.1),
        ("all",) * 3,
        2,
        None,
    )
    rows = []
    for body in (replace(cube(0.04), name="cube 40 mm"), whole_plate):
        for contact in (300.0, PERFECT):
            runs = [run_solver(body, 0.005, contact, s, whole=True) for s in thicknesses_m]
            for sand_m, run in zip(thicknesses_m, runs, strict=True):
                change = run.solid_s / runs[-1].solid_s - 1.0
                records.append(
                    {
                        "body": body.name,
                        "contact_w_per_m2_k": contact_name(contact),
                        "sand_m": sand_m,
                        "solid_s": None if math.isnan(run.solid_s) else run.solid_s,
                        "change_from_thickest": None if math.isnan(change) else change,
                        "outer_warming_k": run.warming_k,
                        "warned": run.box_warning_k is not None,
                        "warning_value_k": run.box_warning_k,
                        "independent": False,
                    }
                )
                rows.append(
                    [
                        body.name,
                        contact_name(contact),
                        f"{m_to_mm(sand_m):g}",
                        number(run.solid_s),
                        percent(change, 3),
                        number(run.warming_k, 1),
                        "yes" if run.box_warning_k is not None else "no",
                    ]
                )
            progress(f"{body.name} {contact_name(contact)}: done")
    headers = ["solid", "h, W/(m2 K)", "sand, mm", "time, s", "change", "warming, K", "warning"]
    text += [markdown(headers, rows), "", "### Sand box, endless plate and cylinder", ""]
    text += [
        "The one-dimensional reference alone, against its own thickest layer; the warning is what "
        "the rule of the solver would give.",
        "",
    ]
    rows = []
    shell_m = 0.25e-3  # the same shells for every thickness, so that only the thickness differs
    for shape, wall_m in (("plate", 0.02), ("cylinder", 0.04)):
        solutions = [
            reference(shape, wall_m, PERFECT, share * wall_m, sand_voxel_m=shell_m)
            for share in shares
        ]
        for share, solution in zip(shares, solutions, strict=True):
            change = solution.solidification_time_s / solutions[-1].solidification_time_s - 1.0
            warned = solution.outer_warming_k > BOX_HEATING_TOLERANCE * (POUR_K - MOLD_K)
            records.append(
                {
                    "body": f"endless {shape}",
                    "wall_m": wall_m,
                    "contact_w_per_m2_k": "perfect",
                    "sand_m": share * wall_m,
                    "solid_s": solution.solidification_time_s,
                    "change_from_thickest": change,
                    "outer_warming_k": solution.outer_warming_k,
                    "warned": warned,
                    "independent": True,
                }
            )
            rows.append(
                [
                    f"{shape} {m_to_mm(wall_m):g} mm",
                    "perfect",
                    f"{m_to_mm(share * wall_m):g}",
                    number(solution.solidification_time_s),
                    percent(change, 3),
                    number(solution.outer_warming_k, 1),
                    "yes" if warned else "no",
                ]
            )
    text.append(markdown(headers, rows))
    return "\n".join(text), records


WALL_VOXELS = (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 24)
CURVED_VOXELS = (4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 24)


def sand_layer_m(wall_m: float) -> float:
    """Enough sand for a wall: part ``sand-box`` shows less changes nothing at three walls."""
    return 5.0 * wall_m


def plate_voxels_study(_options: Options) -> tuple[str, list[Record]]:
    """The error against the number of voxels across a flat wall along the grid."""
    records: list[Record] = []
    rows = []
    cases = [
        (body, contact)
        for body in (plate(0.008), plate(0.02), plate(0.06))
        for contact in (400.0, 2000.0, PERFECT)
        if not (math.isinf(contact) and body.wall_m in (0.008, 0.06))
    ]
    for body, contact in cases:
        assert body.shape is not None
        sand_m = sand_layer_m(body.wall_m)
        exact_s = reference(body.shape, body.wall_m, contact, sand_m).solidification_time_s
        row = [
            f"{body.name} {m_to_mm(body.wall_m):g} mm",
            contact_name(contact),
            "-" if math.isinf(contact) else f"{contact * body.wall_m:g}",
            number(exact_s, 1),
        ]
        for voxels in WALL_VOXELS:
            run = run_solver(body, body.wall_m / voxels, contact, sand_m)
            error = run.solid_s / exact_s - 1.0
            records.append(
                {
                    "body": body.name,
                    "wall_m": body.wall_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "voxels": voxels,
                    "solid_s": run.solid_s,
                    "reference_s": exact_s,
                    "error": error,
                }
            )
            row.append(percent(error, 1))
        rows.append(row)
        progress(f"{row[0]} {row[1]}: done")
    text = [
        "### Error of the last solidification time against voxels per wall",
        "",
        "Reference: one-dimensional, independent.",
        "",
        markdown(
            ["solid", "h, W/(m2 K)", "h times wall, W/(m K)", "reference, s"]
            + [str(n) for n in WALL_VOXELS],
            rows,
        ),
    ]

    return "\n".join(text), records


def sand_or_metal_study(options: Options) -> tuple[str, list[Record]]:
    """Which of the two materials needs the fine grid: the reference on even shells."""
    records: list[Record] = []
    wall_m = 0.02
    voxel_m = wall_m / 4
    rows = []
    for contact in options.contacts:
        exact_s = reference("plate", wall_m, contact, 0.1).solidification_time_s
        row = [contact_name(contact)]
        for metal_voxel_m, sand_voxel_m in ((voxel_m, voxel_m), (voxel_m, None), (None, voxel_m)):
            coarse_s = reference(
                "plate",
                wall_m,
                contact,
                0.1,
                metal_voxel_m=metal_voxel_m,
                sand_voxel_m=sand_voxel_m,
            ).solidification_time_s
            error = coarse_s / exact_s - 1.0
            records.append(
                {
                    "body": "plate, reference on even shells",
                    "wall_m": wall_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "metal_shell_m": metal_voxel_m,
                    "sand_shell_m": sand_voxel_m,
                    "error": error,
                }
            )
            row.append(percent(error, 1))
        rows.append(row)
    text = [
        "### Where the error comes from",
        "",
        "The reference program on the plate of 20 mm with shells as wide as 4 voxels per wall in "
        "both materials or in one of them only.",
        "",
        markdown(["h, W/(m2 K)", "both coarse", "only metal coarse", "only sand coarse"], rows),
    ]
    return "\n".join(text), records


CUBE_VOXELS = (4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 24)


def cube_voxels_study(options: Options) -> tuple[str, list[Record]]:
    """The error against the number of voxels along the edge of a cube along the grid."""
    records: list[Record] = []
    rows = []
    body, sand_m = cube(0.04), 0.03
    for contact in options.contacts:
        limit_s = cube_limit_s(body.wall_m, contact, sand_m)
        row = [contact_name(contact), number(limit_s, 1)]
        for voxels in CUBE_VOXELS:
            run = run_solver(body, body.wall_m / voxels, contact, sand_m)
            error = run.solid_s / limit_s - 1.0
            records.append(
                {
                    "body": body.name,
                    "wall_m": body.wall_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "voxels": voxels,
                    "solid_s": run.solid_s,
                    "reference_s": limit_s,
                    "error": error,
                }
            )
            row.append(percent(error, 1))
        rows.append(row)
        progress(f"cube {row[0]}: done")
    text = [
        "### Cube of 40 mm against voxels per edge",
        "",
        "Reference: the solver itself, extrapolated from "
        f"{', '.join(str(n) for n in LIMIT_VOXELS)} voxels. Not independent.",
        "",
        markdown(["h, W/(m2 K)", "reference, s", *(str(n) for n in CUBE_VOXELS)], rows),
    ]
    return "\n".join(text), records


OFFSET_WALLS = (3.5, 3.9, 4.1, 4.5, 5.5, 8.5, 16.5)
"""Walls over the voxel size, for part ``voxels-offset``."""


def offset_alignment(body: Body, *, even: bool) -> Alignment:
    """Keep the voxel size and put a layer of voxel faces or centers in the middle of the body.

    The wall is then covered by an even or an odd number of voxel layers: the nearest such number
    to the wall over the voxel size. Endless sides keep their two voxels.
    """
    placement = PlanePlacement.VOXEL_FACES if even else PlanePlacement.VOXEL_CENTERS
    axes = AXES[2:] if "one" in body.keep else AXES
    return Alignment.reference_planes(
        *(ReferencePlane(f"middle_{axis}", axis, 0.0, placement) for axis in axes)
    )


def offset_study(
    options: Options, walls: Sequence[float] = OFFSET_WALLS
) -> tuple[str, list[Record]]:
    """A wall that is not a whole number of voxels, as most walls of a casting are."""
    records: list[Record] = []
    rows = []
    for body, sand_m in ((plate(0.02), 0.1), (cube(0.04), 0.03)):
        exact = [
            cube_limit_s(body.wall_m, contact, sand_m)
            if body.shape is None
            else reference(body.shape, body.wall_m, contact, sand_m).solidification_time_s
            for contact in options.contacts
        ]
        for wall in walls:
            for layers in (math.floor(wall), math.ceil(wall)):
                errors = []
                for contact, exact_s in zip(options.contacts, exact, strict=True):
                    run = run_solver(
                        body,
                        body.wall_m / wall,
                        contact,
                        sand_m,
                        alignment=offset_alignment(body, even=layers % 2 == 0),
                    )
                    error = run.solid_s / exact_s - 1.0
                    records.append(
                        {
                            "body": body.name,
                            "wall_m": body.wall_m,
                            "contact_w_per_m2_k": contact_name(contact),
                            "voxels": run.voxels,
                            "layers": layers,
                            "volume_ratio": run.volume_ratio,
                            "solid_s": run.solid_s,
                            "reference_s": exact_s,
                            "error": error,
                        }
                    )
                    errors.append(percent(error, 1))
                rows.append(
                    [
                        f"{body.name} {m_to_mm(body.wall_m):g} mm",
                        f"{wall:g}",
                        str(layers),
                        percent(run.volume_ratio - 1.0, 1),
                        *errors,
                    ]
                )
        progress(f"{body.name}: done")
    text = [
        "### Walls that are no whole number of voxels",
        "",
        "The voxel size is kept, and the place of the wall on the grid decides how many layers of "
        "voxels it gets. Plate: independent reference. Cube: the solver itself, extrapolated.",
        "",
        markdown(
            ["solid", "wall over voxel", "layers", "volume"]
            + [f"h = {contact_name(contact)}" for contact in options.contacts],
            rows,
        ),
    ]
    return "\n".join(text), records


def equal_volume_wall_m(body: Body, volume_ratio: float) -> float:
    """The diameter of the ideal solid that has the volume of the voxels."""
    assert body.shape is not None
    # The exponent of the geometry is that of the area; the volume has one more.
    dimensions = radial.GEOMETRIES[body.shape] + 1
    return float(body.wall_m * volume_ratio ** (1.0 / dimensions))


def curved_voxels_study(options: Options) -> tuple[str, list[Record]]:
    """The error against the voxels across a diameter, and what the volume of the voxels does."""
    records: list[Record] = []
    rows = []
    for body, sand_m in ((cylinder(0.04), 0.06), (sphere(0.04), 0.03)):
        for contact in options.contacts:
            assert body.shape is not None
            exact_s = reference(body.shape, body.wall_m, contact, sand_m).solidification_time_s
            errors, own_errors, volumes = [], [], []
            for voxels in CURVED_VOXELS:
                run = run_solver(body, body.wall_m / voxels, contact, sand_m)
                own_wall_m = equal_volume_wall_m(body, run.volume_ratio)
                own_s = reference(body.shape, own_wall_m, contact, sand_m, shells=100)
                error = run.solid_s / exact_s - 1.0
                own_error = run.solid_s / own_s.solidification_time_s - 1.0
                records.append(
                    {
                        "body": body.name,
                        "wall_m": body.wall_m,
                        "contact_w_per_m2_k": contact_name(contact),
                        "voxels": voxels,
                        "solid_s": run.solid_s,
                        "reference_s": exact_s,
                        "error": error,
                        "volume_ratio": run.volume_ratio,
                        "error_from_equal_volume": own_error,
                    }
                )
                errors.append(percent(error, 1))
                own_errors.append(percent(own_error, 1))
                volumes.append(percent(run.volume_ratio - 1.0, 1))
            if contact == options.contacts[0]:
                rows.append([body.name, "", "volume of the voxels", *volumes])
            rows.append(["", contact_name(contact), "error", *errors])
            rows.append(["", "", "error from equal volume", *own_errors])
            progress(f"{body.name} {contact_name(contact)}: done")
    text = [
        "### Curved walls, diameter 40 mm, against voxels per diameter",
        "",
        "Reference: one-dimensional, independent. Third line: against the reference for a "
        "cylinder or sphere with the volume of the voxels.",
        "",
        markdown(["solid", "h, W/(m2 K)", "", *(str(n) for n in CURVED_VOXELS)], rows),
    ]
    return "\n".join(text), records


def material_variants() -> dict[str, tuple[Any, Any]]:
    """Other fictitious materials: one property changed by a round factor at a time."""

    def times(values: Sequence[float], factor: float) -> tuple[float, ...]:
        return tuple(factor * value for value in values)

    k_metal, k_sand = METAL.conductivity_w_per_m_k, SAND.conductivity_w_per_m_k
    return {
        "as above": (METAL, SAND),
        "latent heat x 0.5": (replace(METAL, latent_heat_j_per_kg=125e3), SAND),
        "latent heat x 2": (replace(METAL, latent_heat_j_per_kg=500e3), SAND),
        "solidus 1500 K instead of 1700 K": (replace(METAL, solidus_k=1500.0), SAND),
        "metal conductivity x 0.5": (
            replace(METAL, conductivity_w_per_m_k=times(k_metal, 0.5)),
            SAND,
        ),
        "metal conductivity x 4": (
            replace(METAL, conductivity_w_per_m_k=times(k_metal, 4.0)),
            SAND,
        ),
        "sand conductivity x 0.5": (
            METAL,
            replace(SAND, conductivity_w_per_m_k=times(k_sand, 0.5)),
        ),
        "sand conductivity x 2": (METAL, replace(SAND, conductivity_w_per_m_k=times(k_sand, 2.0))),
        "sand conductivity 1 everywhere": (
            METAL,
            replace(SAND, conductivity_w_per_m_k=(1.0,) * len(k_sand)),
        ),
        "heat peak in the sand at 380 K": (METAL, SAND_WITH_PEAK),
    }


def materials_study(_options: Options) -> tuple[str, list[Record]]:
    """How far the error depends on the materials."""
    wall_m, sand_m = 0.02, 0.1
    records: list[Record] = []
    rows = []
    for name, media in material_variants().items():
        row = [name]
        for contact in (300.0, 3000.0):
            exact_s = reference("plate", wall_m, contact, sand_m, media=media).solidification_time_s
            row.append(number(exact_s, 1))
            for voxels in (4, 8):
                run = run_solver(plate(wall_m), wall_m / voxels, contact, sand_m, media=media)
                error = run.solid_s / exact_s - 1.0
                records.append(
                    {
                        "materials": name,
                        "wall_m": wall_m,
                        "contact_w_per_m2_k": contact,
                        "voxels": voxels,
                        "solid_s": run.solid_s,
                        "reference_s": exact_s,
                        "error": error,
                    }
                )
                row.append(percent(error, 1))
        rows.append(row)
        progress(f"{name}: done")
    text = [
        "### Other fictitious materials, plate of 20 mm",
        "",
        markdown(
            ["materials"]
            + [
                head
                for h in ("h = 300", "h = 3000")
                for head in (f"{h}: reference, s", "4 voxels", "8 voxels")
            ],
            rows,
        ),
    ]
    return "\n".join(text), records


def materials_cube_study(
    _options: Options, limit_voxels: Sequence[int] = LIMIT_VOXELS
) -> tuple[str, list[Record]]:
    """The two changes that raise the error of the plate most, on the cube."""
    edge_m, sand_m, contact = 0.04, 0.03, PERFECT
    records: list[Record] = []
    rows = []
    for name in ("as above", "latent heat x 0.5", "sand conductivity x 0.5"):
        media = material_variants()[name]
        limit_s = cube_limit_s(edge_m, contact, sand_m, limit_voxels, media=media)
        row = [name, number(limit_s, 1)]
        for voxels in (4, 8):
            run = run_solver(cube(edge_m), edge_m / voxels, contact, sand_m, media=media)
            error = run.solid_s / limit_s - 1.0
            records.append(
                {
                    "body": "cube",
                    "materials": name,
                    "wall_m": edge_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "voxels": voxels,
                    "solid_s": run.solid_s,
                    "reference_s": limit_s,
                    "error": error,
                }
            )
            row.append(percent(error, 1))
        rows.append(row)
        progress(f"cube, {name}: done")
    text = [
        "### Other fictitious materials, cube of 40 mm, perfect contact",
        "",
        "Reference: the solver itself, extrapolated from "
        f"{', '.join(str(n) for n in limit_voxels)} voxels. Not independent.",
        "",
        markdown(["materials", "reference, s", "4 voxels", "8 voxels"], rows),
    ]
    return "\n".join(text), records


def reference_study(_options: Options) -> tuple[str, list[Record]]:
    """The reference on its own: its grid and its heat balance."""
    records: list[Record] = []
    rows = []
    for shape, wall_m, sand_m in (
        ("plate", 0.02, 0.1),
        ("cylinder", 0.04, 0.06),
        ("sphere", 0.04, 0.03),
    ):
        for contact in (300.0, PERFECT):
            solutions = [
                reference(shape, wall_m, contact, sand_m, shells=shells)
                for shells in (100, 200, 400)
            ]
            times = [solution.solidification_time_s for solution in solutions]
            heat = max(abs(solution.heat_error) for solution in solutions)
            records.append(
                {
                    "shape": shape,
                    "wall_m": wall_m,
                    "contact_w_per_m2_k": contact_name(contact),
                    "solid_s_with_100_200_400_shells": times,
                    "largest_heat_error": heat,
                }
            )
            rows.append(
                [shape, contact_name(contact)]
                + [number(at, 3) for at in times]
                + [percent(times[1] / times[2] - 1.0, 4), f"{heat:.0e}"]
            )
            progress(f"{shape} {contact_name(contact)}: done")
    text = [
        "### The reference on 100, 200 and 400 shells per material",
        "",
        markdown(
            ["shape", "h, W/(m2 K)", "100, s", "200, s", "400, s", "200 against 400", "heat error"],
            rows,
        ),
    ]

    return "\n".join(text), records


def reference_checks_study(_options: Options) -> tuple[str, list[Record]]:
    """The reference program against the solver on the same cells, and against the issues."""
    records: list[Record] = []

    # On shells as wide as the voxels both programs divide the plate alike. What is left is the
    # step in time and the curve H(T): two codes for one set of equations.
    rows = []
    for contact in CONTACTS:
        voxel_m = 0.02 / 8
        even_s = reference(
            "plate", 0.02, contact, 0.1, metal_voxel_m=voxel_m, sand_voxel_m=voxel_m
        ).solidification_time_s
        run = run_solver(plate(0.02), voxel_m, contact, 0.1, safety_factor=0.05)
        difference = run.solid_s / even_s - 1.0
        records.append(
            {
                "check": "plate, both programs on 8 even cells per wall",
                "contact_w_per_m2_k": contact_name(contact),
                "solver_s": run.solid_s,
                "reference_program_s": even_s,
                "difference": difference,
            }
        )
        rows.append(
            [
                contact_name(contact),
                number(run.solid_s, 4),
                number(even_s, 4),
                percent(difference, 4),
            ]
        )
    text = [
        "### Both programs on the same 8 even cells across the plate",
        "",
        markdown(["h, W/(m2 K)", "solver, s", "reference program, s", "difference"], rows),
    ]

    # The reference values of the issues, computed again.
    rows = []
    published = (
        ("#2408", "cylinder", 0.04, 300.0, 228.4),
        ("#2408", "cylinder", 0.04, 1000.0, 163.7),
        ("#2408", "cylinder", 0.04, 300.0 * 4.0 / math.pi, 209.4),
        ("#2408", "cylinder", 0.04, 1000.0 * 4.0 / math.pi, 157.3),
        ("#2408", "sphere", 0.04, 300.0, 125.1),
        ("#2409", "plate", 0.008, 400.0, 52.9),
        ("#2409", "plate", 0.008, 2000.0, 30.0),
        ("#2409", "plate", 0.02, 400.0, 225.8),
        ("#2409", "plate", 0.02, 2000.0, 162.8),
        ("#2409", "plate", 0.06, 400.0, 1564.0),
        ("#2409", "plate", 0.06, 2000.0, 1362.0),
    )
    for issue, shape, wall_m, contact, given_s in published:
        own_s = reference(shape, wall_m, contact, sand_layer_m(wall_m)).solidification_time_s
        records.append(
            {
                "issue": issue,
                "shape": shape,
                "wall_m": wall_m,
                "contact_w_per_m2_k": contact,
                "published_s": given_s,
                "own_s": own_s,
            }
        )
        rows.append(
            [
                f"{issue}, {shape} {m_to_mm(wall_m):g} mm",
                f"{contact:.1f}",
                f"{given_s:g}",
                number(own_s),
            ]
        )
    text += [
        "",
        "### Reference values of the issues",
        "",
        markdown(["case", "h, W/(m2 K)", "in the issue, s", "here, s"], rows),
    ]
    return "\n".join(text), records


PARTS: dict[str, Callable[[Options], tuple[str, list[Record]]]] = {
    "reference": reference_study,
    "reference-checks": reference_checks_study,
    "grid-plate": lambda options: grid_study(plate(0.02), 0.1, options),
    "grid-cylinder": lambda options: grid_study(cylinder(0.04), 0.06, options),
    "grid-sphere": lambda options: grid_study(sphere(0.04), 0.03, options),
    "grid-cube": lambda options: grid_study(cube(0.04), 0.03, options),
    "time-step": lambda _: time_step_study((8,)),
    "time-step-coarse": lambda _: time_step_study((2, 4)),
    "time-step-plates": time_step_plates_study,
    "staircase": lambda options: staircase_study(options.contacts, (8, 16)),
    "staircase-fine": lambda _: staircase_study((300.0,), (24,), short=True),
    "sand-box": lambda _: sand_box_study(),
    "sand-or-metal": sand_or_metal_study,
    "voxels-plate": plate_voxels_study,
    "voxels-cube": cube_voxels_study,
    "voxels-curved": curved_voxels_study,
    "voxels-offset": offset_study,
    "materials": materials_study,
    "materials-cube": materials_cube_study,
}


# --- command line ---------------------------------------------------------------------------


def _contact(text: str) -> float:
    if text == "perfect":
        return PERFECT
    value = float(text)
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be above zero or 'perfect', got {text!r}")
    return value


def _even(text: str) -> int:
    value = int(text)
    if value < 2 or value % 2:
        raise argparse.ArgumentTypeError(f"must be an even number of voxels, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        prog="solid_convergence_study",
        description="Accuracy of the solidification solver on simple solids.",
    )
    parser.add_argument(
        "parts", nargs="+", choices=list(PARTS), metavar="PART", help=", ".join(PARTS)
    )
    parser.add_argument(
        "--contacts",
        nargs="+",
        type=_contact,
        default=list(CONTACTS),
        metavar="H",
        help="heat transfer coefficients in W/(m2 K), or 'perfect' (some parts only)",
    )
    parser.add_argument(
        "--voxels",
        nargs="+",
        type=_even,
        default=list(Options.voxels),
        metavar="N",
        help="grid parts: voxels across the wall, each twice the one before",
    )
    parser.add_argument("--out", type=Path, help="write all numbers as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the parts and print their tables."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.out is not None and (out_error := out_path_error(args.out)) is not None:
        parser.error(f"argument --out: {out_error}")
    voxels = tuple(args.voxels)
    if any(fine != 2 * coarse for coarse, fine in pairwise(voxels)):
        parser.error("argument --voxels: each number must be twice the one before")
    options = Options(tuple(args.contacts), voxels)
    print("All materials are fictitious.")
    record: Record = {"materials": "fictitious", "parts": {}}
    for name in args.parts:
        started = time.perf_counter()
        text, records = PARTS[name](options)
        seconds = time.perf_counter() - started
        print(f"\n## Part `{name}` ({seconds:.0f} s)\n\n{text}", flush=True)
        record["parts"][name] = records
    if args.out is not None:
        # Round trip through a string first: a value JSON cannot hold must fail loudly.
        write_out(args.out, json.loads(json.dumps(record, allow_nan=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
