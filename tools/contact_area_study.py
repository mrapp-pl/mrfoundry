"""What the factors of the contact area do to the solidification times (issue #2408).

``python tools/contact_area_study.py errors`` freezes simple castings with and without the factors
of :mod:`mrfoundry.mesh.contact_area` and compares the last solidification time with a reference:

* a plate, an endless cylinder and a ball with the one-dimensional program
  ``tools/radial_solidification.py``;
* a cube and a mixed casting that are turned against the grid, with the same casting along the
  grid, extrapolated to a voxel size of zero.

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
CONTACTS: Final = (300.0, 1000.0, math.inf)
VOXELS_M: Final = (0.005, 0.0025)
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
        middle: whether the time of its middle is taken instead of the last one.
    """

    mesh: Callable[[float], SurfaceMesh]
    reference_s: Callable[[float], float]
    sand_m: SidePairs = ALL_SIDES
    middle: bool = False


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


def time_s(case: Case, domain: GeneratedMaterialDomain, contact_w_per_m2_k: float) -> float:
    """The time of ``case`` that is compared."""
    times = times_s(domain, contact_w_per_m2_k)
    if case.middle:
        low, high = case.mesh(domain.domain.spacing_m[0]).bounds_m
        at = (0.5 * (low + high) - domain.domain.origin_m) / domain.domain.spacing_m
        nearest = tuple(slice(math.ceil(n - 1.001), math.floor(n + 0.001) + 1) for n in at)
        times = times[nearest]
    return float(np.nanmax(times))


def one_dimensional_s(shape: str, wall_m: float = 0.04) -> Callable[[float], float]:
    """The reference for a wall or a diameter."""
    return lambda contact: float(
        study.reference(shape, wall_m, contact, SAND_M).solidification_time_s
    )


@cache
def _limit_s(mesh: Callable[[], SurfaceMesh], contact: float) -> float:
    coarse, fine = (
        float(np.nanmax(times_s(domain_of(mesh(), voxel, ALL_SIDES), contact)))
        for voxel in LIMIT_VOXELS_M
    )
    # On walls along the grid the error falls with about the square of the voxel size.
    ratio = (LIMIT_VOXELS_M[0] / LIMIT_VOXELS_M[1]) ** 2
    return fine + (fine - coarse) / (ratio - 1.0)


def cube_mesh() -> SurfaceMesh:
    """A cube of 40 mm."""
    return t0.cube(0.04).mesh


def along_the_grid_s(mesh: Callable[[], SurfaceMesh]) -> Callable[[float], float]:
    """The reference of a turned casting."""
    return lambda contact: _limit_s(mesh, contact)


ONE_LAYER: Final[SidePairs] = ((SAND_M, SAND_M), (SAND_M, SAND_M), (0.0, 0.0))
PLATE: Final = t0.plate(0.02, 0.12, 0.12).mesh
"""So wide that its edges do not reach its middle before that is solid."""
CASES: Final[dict[str, Case]] = {
    "plate, along the grid": Case(lambda _: PLATE, one_dimensional_s("plate", 0.02), middle=True),
    "plate, turned 0/30/0": Case(
        lambda _: turned(PLATE, 0, 30, 0), one_dimensional_s("plate", 0.02), middle=True
    ),
    "plate, turned 20/30/10": Case(
        lambda _: turned(PLATE, 20, 30, 10), one_dimensional_s("plate", 0.02), middle=True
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
                plain = time_s(case, replace(domain, contact_area=None), contact)
                corrected = time_s(case, domain, contact)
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
                [name, f"{1e3 * voxel_m:g}", *(cells[c] for c in contacts)]
                for (name, voxel_m), cells in lines.items()
            ],
        )
    )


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
    parser.add_argument("part", choices=("errors", "cost"))
    part = parser.parse_args(argv).part
    print(errors_table(errors()) if part == "errors" else cost_table((0.004, 0.002, 0.001)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
