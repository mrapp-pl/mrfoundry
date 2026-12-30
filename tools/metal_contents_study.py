"""What metal cells with their true content do to a run (prototype, issue #3131).

``python tools/metal_contents_study.py wall`` compares an endless wall that does not fit the grid
with the one-dimensional program ``tools/radial_solidification.py``.

``python tools/metal_contents_study.py castings`` runs turned castings with full cells and with
contents, and gives the last solidification time, the number of steps and the time of the run.

``python tools/metal_contents_study.py share`` repeats it for several values of ``MIN_STEP_SHARE``.

``python tools/metal_contents_study.py cost`` measures time and memory of the contents.

All materials are fictitious.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import time
import tracemalloc
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import cache, partial
from pathlib import Path
from typing import Any, Final

import numpy as np

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    DomainBody,
    GeneratedMaterialDomain,
    MaterialCategory,
    generate_material_domain,
    generate_voxel_grid,
)
from mrfoundry.mesh.metal_contents import MetalContents, metal_contents
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    NativeUpdateStep,
    OuterConditions,
    RunSettings,
    simulate_solidification,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
contact = importlib.import_module("contact_area_study")
study = contact.study
# As a plain object, so that the study can replace what the domain calls.
material_domain: Any = importlib.import_module("mrfoundry.mesh.material_domain")

VOXEL_M: Final = 0.0025
WALL_SAND_M: Final = 0.04
WALL_VOXELS: Final = (6.6, 7.0, 7.2, 7.4, 7.499, 7.501, 7.6, 7.8, 8.0)
SHARES: Final = (0.05, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 1.0)
POSES: Final = ((0, 0, 0), (0, 30, 0), (20, 30, 10), (45, 0, 0))
CASTINGS: Final[dict[str, Callable[[], SurfaceMesh]]] = {
    "mixed": contact.mixed_mesh,
    "plate": contact.plate_mesh,
}


def domain_of(
    mesh: SurfaceMesh,
    voxel_m: float,
    sand_m: Any = contact.ALL_SIDES,
    alignment: Alignment | None = None,
    share: float | None = None,
) -> GeneratedMaterialDomain:
    """The casting in fictitious sand, with contents; ``share`` replaces ``MIN_STEP_SHARE``."""
    grid = (
        generate_voxel_grid(mesh, voxel_m)
        if alignment is None
        else generate_voxel_grid(mesh, voxel_m, alignment=alignment)
    ).grid
    original = metal_contents
    if share is not None:
        material_domain.metal_contents = partial(original, min_step_share=share)
    try:
        return generate_material_domain(
            [DomainBody("casting", MaterialCategory.CASTING, "fictitious_alloy", mesh)],
            grid,
            sand_thickness_m=sand_m,
            sand_material="fictitious_sand",
            with_metal_contents=True,
        )
    finally:
        material_domain.metal_contents = original


def run(
    domain: GeneratedMaterialDomain,
    contact_w_per_m2_k: float,
    *,
    end_time_s: float | None = None,
    long_mold_steps: bool = True,
    update_step: Any = None,
) -> Any:
    """A run until the metal is solid, or to ``end_time_s``."""
    return simulate_solidification(
        domain,
        study.solver_materials(study.METAL, study.SAND, contact_w_per_m2_k),
        initial=InstantFill(pour_temperature_k=study.POUR_K, mold_temperature_k=study.MOLD_K),
        settings=RunSettings(
            study.END_TIME_S if end_time_s is None else end_time_s,
            stop_when_solid=end_time_s is None,
            long_mold_steps=long_mold_steps,
        ),
        outer=OuterConditions(open_metal=Adiabatic()),
        update_step=update_step or partial(NativeUpdateStep, threads=4),
    )


def metal_volume_m3(domain: GeneratedMaterialDomain) -> float:
    """All metal that the cells hold."""
    grid, contents = domain.domain, domain.metal_contents
    full = sum(map(grid.cells_of, grid.table.metal_ids))
    change = 0.0 if contents is None else float(np.sum(contents.contents - 1.0))
    return float((full + change) * grid.cell_volume_m3)


@cache
def wall_reference_s(voxels: float, contact_w_per_m2_k: float) -> float:
    """The time of the wall from the one-dimensional program."""
    solution = study.reference("plate", voxels * VOXEL_M, contact_w_per_m2_k, WALL_SAND_M)
    return float(solution.solidification_time_s)


def wall_domain(voxels: float, share: float | None = None) -> GeneratedMaterialDomain:
    """An endless wall of so many voxels.

    The wall starts on a voxel face, so that only the other side does not fit.
    """
    mesh = t0.plate(voxels * VOXEL_M, 4 * VOXEL_M, 4 * VOXEL_M).mesh
    sides = tuple((WALL_SAND_M,) * 2 if axis == 2 else (0.0, 0.0) for axis in range(3))
    return domain_of(mesh, VOXEL_M, sides, Alignment.none(), share)


def wall_errors(voxels: float, contact_w_per_m2_k: float) -> tuple[float, float]:
    """The errors of an endless wall of so many voxels, with full cells and with contents."""
    domain = wall_domain(voxels)
    reference_s = wall_reference_s(voxels, contact_w_per_m2_k)
    today, corrected = (
        float(np.nanmax(run(one, contact_w_per_m2_k).solidification_time_s)) / reference_s - 1.0
        for one in (replace(domain, metal_contents=None), domain)
    )
    return today, corrected


def wall_table(contacts: Sequence[float] = (100.0, 300.0, 1000.0)) -> str:
    """The errors of the wall in percent, without and with contents."""
    rows = []
    for voxels in WALL_VOXELS:
        cells = []
        for value in contacts:
            today, corrected = wall_errors(voxels, value)
            cells.append(f"{100 * today:+.1f} -> {100 * corrected:+.1f}")
        rows.append([f"{voxels:g}", *cells])
    return str(study.markdown(["Voxels", *(f"h = {value:g}" for value in contacts)], rows))


def measured(domain: GeneratedMaterialDomain, long_mold_steps: bool) -> tuple[float, int, float]:
    """Last solidification time, number of short steps and time of the run (the best of two)."""
    took = []
    for _ in range(2):
        started = time.perf_counter()
        result = run(domain, 300.0, long_mold_steps=long_mold_steps)
        took.append(time.perf_counter() - started)
    return (
        float(np.nanmax(result.solidification_time_s)),
        result.time_step.step_count,
        min(took),
    )


def castings_table(voxels_m: Sequence[float]) -> str:
    """Today's program (full cells, equal steps) against contents with long steps in the mold."""
    rows = []
    for name, mesh in CASTINGS.items():
        for voxel_m in voxels_m:
            for pose in POSES:
                domain = domain_of(contact.turned(mesh(), *pose), voxel_m)
                plain = replace(domain, metal_contents=None)
                now, now_steps, now_s = measured(plain, False)
                _, _, split_s = measured(plain, True)
                then, steps, both_s = measured(domain, True)
                rows.append(
                    [
                        name,
                        f"{1e3 * voxel_m:.3g}",
                        "/".join(map(str, pose)),
                        f"{now:.1f} -> {then:.1f}",
                        f"{steps / now_steps:.2f}",
                        f"{now_s:.1f}",
                        f"{split_s:.1f}",
                        f"{both_s:.1f}",
                        f"{now_s / both_s:.2f}",
                    ]
                )
                study.progress(" ".join(rows[-1]))
    return str(
        study.markdown(
            [
                "Casting",
                "Voxel, mm",
                "Pose",
                "Last time, s",
                "Steps, times",
                "Main, s",
                "Long steps, s",
                "With contents, s",
                "Net gain, times",
            ],
            rows,
        )
    )


def wall_share_table() -> str:
    """The error of a wall at h = 300 and the steps against full cells, for each share."""
    rows = []
    for voxels in (3.501, 5.501, 7.501, 7.6):
        reference_s = wall_reference_s(voxels, 300.0)
        for share in SHARES:
            domain = wall_domain(voxels, share)
            result = run(domain, 300.0)
            full = run(replace(domain, metal_contents=None), 300.0)
            error = float(np.nanmax(result.solidification_time_s)) / reference_s - 1.0
            steps = full.time_step.time_step_s / result.time_step.time_step_s
            rows.append([f"{voxels:g}", f"{share:g}", f"{100 * error:+.2f}", f"{steps:.2f}"])
    return str(study.markdown(["Voxels", "Share", "Error, %", "Steps per time"], rows))


def share_table(voxel_m: float) -> str:
    """The last time and the number of steps for each ``MIN_STEP_SHARE``."""
    rows = []
    for name, mesh in CASTINGS.items():
        for pose in POSES[1:]:
            for share in SHARES:
                domain = domain_of(contact.turned(mesh(), *pose), voxel_m, share=share)
                contents = domain.metal_contents
                assert contents is not None
                result = run(domain, 300.0)
                rows.append(
                    [
                        name,
                        "/".join(map(str, pose)),
                        f"{share:g}",
                        f"{contents.contents.min():.3f}",
                        f"{np.nanmax(result.solidification_time_s):.2f}",
                        f"{np.nanmean(result.solidification_time_s):.2f}",
                        str(result.time_step.step_count),
                        f"{1e6 * contents.added_m3:.3g}",
                    ]
                )
                study.progress(" ".join(rows[-1]))
    return str(
        study.markdown(
            ["Casting", "Pose", "Share", "Smallest", "Last, s", "Mean, s", "Steps", "Added, cm3"],
            rows,
        )
    )


def cost_table(voxels_m: Sequence[float]) -> str:
    """Time and memory of the contents on a ball of 200 mm."""
    ball = t0.sphere(0.1, 6).mesh
    rows = []
    kept: list[tuple[Any, ...]] = []

    def keep(*given: Any, **named: Any) -> MetalContents | None:
        kept.append((given, named))
        return original(*given, **named)

    original = metal_contents
    for voxel_m in voxels_m:
        material_domain.metal_contents = keep
        try:
            started = time.perf_counter()
            domain = domain_of(ball, voxel_m)
            whole_s = time.perf_counter() - started
        finally:
            material_domain.metal_contents = original
        given, named = kept.pop()
        started = time.perf_counter()
        contents = original(*given, **named)
        own_s = time.perf_counter() - started
        assert contents is not None
        tracemalloc.start()
        original(*given, **named)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        size = contents.cells.nbytes + contents.contents.nbytes
        rows.append(
            [
                f"{1e3 * voxel_m:g}",
                f"{domain.domain.cell_count / 1e6:.1f}",
                f"{len(contents.cells) / 1e3:.0f}",
                f"{own_s:.1f}",
                f"{whole_s:.1f}",
                f"{size / 1e6:.1f}",
                f"{peak / 1e6:.0f}",
            ]
        )
    return str(
        study.markdown(
            [
                "Voxel, mm",
                "Cells, million",
                "Contents, thousand",
                "Time, s",
                "Whole domain, s",
                "Kept, MB",
                "Peak, MB",
            ],
            rows,
        )
    )


def main(arguments: Sequence[str] | None = None) -> None:
    """Print one table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("wall", "castings", "share", "cost"))
    parser.add_argument("--voxels-mm", type=float, nargs="+", default=None)
    options = parser.parse_args(arguments)
    voxels_m = [value / 1e3 for value in options.voxels_mm or (2.5,)]
    if options.part == "wall":
        print(wall_table())
    elif options.part == "castings":
        print(castings_table(voxels_m))
    elif options.part == "share":
        print(wall_share_table())
        print(share_table(voxels_m[0]))
    else:
        print(cost_table(voxels_m))


if __name__ == "__main__":
    main()
