"""What the factors of the contact area do to the solidification times (issue #2408).

``python tools/contact_area_study.py errors`` freezes simple castings with and without the factors
of :mod:`mrfoundry.mesh.contact_area` and compares the last solidification time with a reference:

* an endless cylinder and a ball with the one-dimensional program
  ``tools/radial_solidification.py``;
* a plate, a cube and a mixed casting that are turned against the grid, with the same casting along
  the grid, extrapolated to a voxel size of zero.

``python tools/contact_area_study.py slab`` computes an endless oblique slab with the exact factor
and compares it with the one-dimensional program (:func:`slab_time_s`).

``python tools/contact_area_study.py cost`` measures what the factors cost on large castings.

All materials are fictitious. The results are in ``docs/measurements/contact-area.md``.
"""

from __future__ import annotations

import argparse
import importlib
import math
import sys
import time
import tracemalloc
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache, partial
from pathlib import Path
from typing import Any, Final

import numpy as np

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.contact_area import contact_area_factors
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    NativeUpdateStep,
    OuterConditions,
    RunSettings,
    simulate_solidification,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
study = importlib.import_module("solid_convergence_study")

SAND_M: Final = 0.03
CONTACTS: Final = (100.0, 300.0, 1000.0, math.inf)
VOXELS_M: Final = (0.005, 0.0025, 0.005 / 3.0)
LIMIT_VOXELS_M: Final = (0.0025, 0.005 / 3.0)
"""Voxel sizes that the time of a casting along the grid is extrapolated from."""

SidePairs = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
ALL_SIDES: Final[SidePairs] = ((SAND_M, SAND_M),) * 3


def turned(mesh: SurfaceMesh, *degrees: float) -> SurfaceMesh:
    """``mesh`` turned about x, then y, then z."""
    points = np.asarray(mesh.vertices_m)
    for axis, angle in enumerate(math.radians(value) for value in degrees):
        a, b = (axis + 1) % 3, (axis + 2) % 3
        turn = np.eye(3)
        turn[a, a] = turn[b, b] = math.cos(angle)
        turn[a, b], turn[b, a] = -math.sin(angle), math.sin(angle)
        points = points @ turn.T
    return SurfaceMesh.from_arrays(points, mesh.faces)


def mixed_mesh() -> SurfaceMesh:
    """A heavy block of 50 mm with a wall of 20 mm on it and a foot of 20 mm beside it."""
    union = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),
            ((0.05, 0.0, 0.0), (0.09, 0.05, 0.02)),
            ((0.0, 0.0, 0.05), (0.02, 0.05, 0.09)),
        ]
    )
    return SurfaceMesh.from_arrays(union.vertices, union.faces)


@dataclass(frozen=True)
class Case:
    """A casting and what its last solidification time is compared with.

    Attributes:
        mesh: the casting for a voxel size.
        reference_s: the reference for a heat transfer coefficient.
        sand_m: the sand on each side; 0 where the casting is cut.
    """

    mesh: Callable[[float], SurfaceMesh]
    reference_s: Callable[[float], float]
    sand_m: SidePairs = ALL_SIDES


def domain_of(mesh: SurfaceMesh, voxel_m: float, sand_m: SidePairs) -> GeneratedMaterialDomain:
    """The casting in fictitious sand."""
    return generate_material_domain(
        [DomainBody("casting", MaterialCategory.CASTING, "fictitious_alloy", mesh)],
        generate_voxel_grid(mesh, voxel_m).grid,
        sand_thickness_m=sand_m,
        sand_material="fictitious_sand",
    )


def times_s(domain: GeneratedMaterialDomain, contact_w_per_m2_k: float) -> Any:
    """The solidification time of every voxel."""
    return simulate_solidification(
        domain,
        study.solver_materials(study.METAL, study.SAND, contact_w_per_m2_k),
        initial=InstantFill(pour_temperature_k=study.POUR_K, mold_temperature_k=study.MOLD_K),
        settings=RunSettings(study.END_TIME_S, stop_when_solid=True),
        outer=OuterConditions(open_metal=Adiabatic()),
        update_step=partial(NativeUpdateStep, threads=4),
    ).solidification_time_s


def last_time_s(domain: GeneratedMaterialDomain, contact_w_per_m2_k: float) -> float:
    """The last solidification time."""
    return float(np.nanmax(times_s(domain, contact_w_per_m2_k)))


def one_dimensional_s(shape: str) -> Callable[[float], float]:
    """The reference for a diameter of 40 mm."""
    return lambda contact: float(
        study.reference(shape, 0.04, contact, SAND_M).solidification_time_s
    )


@cache
def _limit_s(mesh: Callable[[], SurfaceMesh], contact: float) -> float:
    coarse, fine = (
        last_time_s(domain_of(mesh(), voxel, ALL_SIDES), contact) for voxel in LIMIT_VOXELS_M
    )
    # On walls along the grid the error falls with about the square of the voxel size.
    ratio = (LIMIT_VOXELS_M[0] / LIMIT_VOXELS_M[1]) ** 2
    return fine + (fine - coarse) / (ratio - 1.0)


def plate_mesh() -> SurfaceMesh:
    """A plate of 20 x 120 x 120 mm."""
    return t0.plate(0.02, 0.12, 0.12).mesh


def cube_mesh() -> SurfaceMesh:
    """A cube of 40 mm."""
    return t0.cube(0.04).mesh


def along_the_grid_s(mesh: Callable[[], SurfaceMesh]) -> Callable[[float], float]:
    """The reference of a turned casting."""
    return lambda contact: _limit_s(mesh, contact)


ONE_LAYER: Final[SidePairs] = ((SAND_M, SAND_M), (SAND_M, SAND_M), (0.0, 0.0))
CASES: Final[dict[str, Case]] = {
    "plate, along the grid": Case(lambda _: plate_mesh(), along_the_grid_s(plate_mesh)),
    "plate, turned 0/30/0": Case(
        lambda _: turned(plate_mesh(), 0, 30, 0), along_the_grid_s(plate_mesh)
    ),
    "plate, turned 20/30/10": Case(
        lambda _: turned(plate_mesh(), 20, 30, 10), along_the_grid_s(plate_mesh)
    ),
    "endless cylinder": Case(
        lambda h: t0.cylinder(0.02, 2 * h).mesh, one_dimensional_s("cylinder"), ONE_LAYER
    ),
    "ball": Case(lambda _: study._sphere(0.04).mesh, one_dimensional_s("sphere")),
    "cube, along the grid": Case(lambda _: cube_mesh(), along_the_grid_s(cube_mesh)),
    "cube, turned 0/0/45": Case(
        lambda _: turned(cube_mesh(), 0, 0, 45), along_the_grid_s(cube_mesh)
    ),
    "cube, turned 20/30/10": Case(
        lambda _: turned(cube_mesh(), 20, 30, 10), along_the_grid_s(cube_mesh)
    ),
    "mixed, along the grid": Case(lambda _: mixed_mesh(), along_the_grid_s(mixed_mesh)),
    "mixed, turned 20/30/10": Case(
        lambda _: turned(mixed_mesh(), 20, 30, 10), along_the_grid_s(mixed_mesh)
    ),
}


def errors(
    names: Sequence[str] = tuple(CASES),
    contacts: Sequence[float] = CONTACTS,
    voxels_m: Sequence[float] = VOXELS_M,
) -> list[tuple[str, float, float, float, float]]:
    """For each case the voxel size, the contact and the error without and with the factors."""
    rows = []
    for name in names:
        case = CASES[name]
        for voxel_m in voxels_m:
            domain = domain_of(case.mesh(voxel_m), voxel_m, case.sand_m)
            for contact in contacts:
                reference = case.reference_s(contact)
                plain = last_time_s(replace(domain, contact_area=None), contact)
                corrected = last_time_s(domain, contact)
                rows.append(
                    (name, voxel_m, contact, plain / reference - 1.0, corrected / reference - 1.0)
                )
                study.progress(f"{name}, {1e3 * voxel_m:g} mm, h {contact:g}: done")
    return rows


def errors_table(rows: Sequence[tuple[str, float, float, float, float]]) -> str:
    """One line for each case and voxel size: without -> with, for each contact."""
    contacts = list(dict.fromkeys(row[2] for row in rows))
    lines: dict[tuple[str, float], dict[float, str]] = {}
    for name, voxel_m, contact, plain, corrected in rows:
        cell = f"{100 * plain:+.1f} -> {100 * corrected:+.1f}"
        lines.setdefault((name, voxel_m), {})[contact] = cell
    return str(
        study.markdown(
            ["Casting", "Voxel, mm", *(f"h = {study.contact_name(c)}" for c in contacts)],
            [
                [name, f"{1e3 * voxel_m:.3g}", *(cells[c] for c in contacts)]
                for (name, voxel_m), cells in lines.items()
            ],
        )
    )


SLAB_M: Final = 0.02
SLAB_SAND_M: Final = 0.04
SLAB_VOXELS_M: Final = (0.0025, 0.005 / 3.0, 0.00125, 0.000625)
SLAB_NORMALS: Final = ((3, 4), (5, 12), (8, 15), (1, 2, 2), (2, 3, 6), (1, 4, 8), (2, 6, 9))
"""Normals of whole length, so that whole layers of voxels fill the slab exactly."""


def slab_time_s(normal: Sequence[int], voxel_m: float, contact_w_per_m2_k: float) -> float:
    """The last solidification time of an endless slab on a voxel grid, without a grid.

    The normal has whole components ``n``. The center of the voxel ``i`` then lies in the layer
    ``m = n . i``, all voxels of a layer have the same temperature, and the neighbors across the
    faces are in the layers ``m - n_a`` and ``m + n_a``. The explicit scheme of the solver needs one
    value for each layer. Every contact has the exact factor of a flat wall.
    """
    length = math.sqrt(sum(n * n for n in normal))
    factor = length / sum(normal)
    layer_m = voxel_m / length
    inside, around = round(SLAB_M / layer_m), round(SLAB_SAND_M / layer_m)
    if not math.isclose(inside * layer_m, SLAB_M):
        raise ValueError("whole layers must fill the slab")
    metal = np.zeros(inside + 2 * around, dtype=np.bool_)
    metal[around : around + inside] = True
    media = ((metal, study.METAL), (~metal, study.SAND))
    tables = [(cells, medium, *medium.enthalpy_table()) for cells, medium in media]
    resistance = 0.0 if math.isinf(contact_w_per_m2_k) else 1.0 / (contact_w_per_m2_k * factor)
    # No cell gets hotter or colder than the bounds of the explicit scheme allow.
    diffusivity = max(
        max(medium.conductivity_w_per_m_k)
        / (medium.density_kg_per_m3 * min(medium.specific_heat_j_per_kg_k))
        for _, medium in media
    )
    step_s = 0.9 * voxel_m**2 / (2 * len(normal) * diffusivity)
    temperature = np.where(metal, study.POUR_K, study.MOLD_K)
    enthalpy = np.zeros(len(metal))
    for cells, _, at, heat in tables:
        enthalpy[cells] = np.interp(temperature[cells], at, heat)
    conductivity = np.zeros(len(metal))
    time_s = 0.0
    solidus_k = study.METAL.solidus_k
    while True:
        for cells, medium, _, _ in tables:
            conductivity[cells] = np.interp(
                temperature[cells], medium.temperature_k, medium.conductivity_w_per_m_k
            )
        gain = np.zeros(len(metal))
        half = voxel_m / (2.0 * conductivity)
        for n in normal:
            across = half[:-n] + half[n:] + np.where(metal[:-n] != metal[n:], resistance, 0.0)
            flux = (temperature[n:] - temperature[:-n]) / across
            gain[:-n] += flux
            gain[n:] -= flux
        enthalpy += step_s / voxel_m * gain
        before_k = float(temperature[metal].max())
        for cells, _, at, heat in tables:
            temperature[cells] = np.interp(enthalpy[cells], heat, at)
        after_k = float(temperature[metal].max())
        if after_k <= solidus_k:
            return float(time_s + step_s * (before_k - solidus_k) / (before_k - after_k))
        time_s += step_s


def slab_reference_s(contact_w_per_m2_k: float) -> float:
    """The time of :func:`slab_time_s` from the one-dimensional program."""
    solution = study.reference("plate", SLAB_M, contact_w_per_m2_k, SLAB_SAND_M)
    return float(solution.solidification_time_s)


def slab_table() -> str:
    """The errors of the slab in percent, along the grid and oblique."""
    rows = []
    for contact in CONTACTS:
        reference = slab_reference_s(contact)
        errors = {
            normal: [
                100.0 * (slab_time_s(normal, voxel_m, contact) / reference - 1.0)
                for voxel_m in SLAB_VOXELS_M
            ]
            for normal in ((1,), *SLAB_NORMALS)
        }
        for normal, line in errors.items():
            name = "along the grid" if len(normal) == 1 else ", ".join(map(str, normal))
            rows.append([study.contact_name(contact), name, *(f"{error:+.2f}" for error in line)])
        study.progress(f"slab, h {contact:g}: done")
    voxels = [f"{1e3 * voxel_m:.3g} mm" for voxel_m in SLAB_VOXELS_M]
    return str(study.markdown(["h", "Normal", *voxels], rows))


def cost_table(voxels_m: Sequence[float]) -> str:
    """Time and memory of the factors on a ball of 200 mm."""
    ball = t0.sphere(0.1, 6).mesh
    rows = []
    for voxel_m in voxels_m:
        started = time.perf_counter()
        generated = domain_of(ball, voxel_m, ALL_SIDES)
        whole_s = time.perf_counter() - started
        domain = generated.domain
        tracemalloc.start()
        started = time.perf_counter()
        factors = contact_area_factors(
            domain.material_ids, domain.table.metal_ids, domain.origin_m, domain.spacing_m, ball
        )
        traced_s = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        started = time.perf_counter()
        contact_area_factors(
            domain.material_ids, domain.table.metal_ids, domain.origin_m, domain.spacing_m, ball
        )
        alone_s = time.perf_counter() - started
        kept = sum(a.nbytes for a in (*factors.cells, *factors.factors))
        rows.append(
            [
                f"{1e3 * voxel_m:g}",
                f"{domain.cell_count / 1e6:.1f}",
                f"{whole_s:.1f}",
                f"{alone_s:.1f}",
                f"{peak / 1e6:.0f}",
                f"{kept / 1e6:.1f}",
            ]
        )
        study.progress(f"{1e3 * voxel_m:g} mm: done, {traced_s:.1f} s while traced")
    return str(
        study.markdown(
            [
                "Voxel, mm",
                "Million cells",
                "Whole domain, s",
                "Factors, s",
                "Peak of the factors, MB",
                "Kept, MB",
            ],
            rows,
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("part", choices=("errors", "slab", "cost"))
    parser.add_argument("cases", nargs="*", help="castings of the part errors; all without it")
    args = parser.parse_args(argv)
    if args.part == "errors":
        print(errors_table(errors(args.cases or tuple(CASES))))
    elif args.part == "slab":
        print(slab_table())
    else:
        print(cost_table((0.004, 0.002, 0.001)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
