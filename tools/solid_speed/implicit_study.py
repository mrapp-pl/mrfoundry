"""Measurements of the implicit steps of ``implicit_step.py`` against the present solver.

Every material is fictitious (``cases.py``). ``--part`` is one of:

* ``cases``: the seven cases, the present solver at a small safety factor as the reference;
* ``schemes``: backward Euler, BDF2, the trapezoidal rule and one-dimensional steps;
* ``curves``: an alloy that freezes at one temperature, a poor contact and a perfect one;
* ``plate``: a plate on ever finer grids against the integrator of ``radial_solidification``;
* ``range``: a copper cell inside the metal and long first steps, where BDF2 leaves the range;
* ``threads``: whether the bits depend on the number of threads.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import cases  # type: ignore[import-not-found]
import implicit_step  # type: ignore[import-not-found]
import numpy as np
import outcome  # type: ignore[import-not-found]
from implicit_step import Method, run_implicit

from mrfoundry.mesh import MaterialDomain
from mrfoundry.solid import OuterConditions, Side, SymmetryPlane, Thermocouple

study, radial = cases.study, cases.radial

FINE = Method(share=0.05, ending=0.03)
COARSE = Method(share=0.1, ending=0.1)

HEADER = (
    "| run | steps | cycles | last solid | time per cell: median | p99 | max | liquidus p99 | "
    "gradient median | p99 | Niyama median | p99 | metal K | sand K, first cell | balance | "
    "residual K |\n" + "|---|" + "---:|" * 15
)


@contextmanager
def replaced(module: Any, **names: Any) -> Iterator[None]:
    """Puts other functions in the place of those that ``module`` imported."""
    kept = {name: getattr(module, name) for name in names}
    try:
        for name, value in names.items():
            setattr(module, name, value)
        yield
    finally:
        for name, value in kept.items():
            setattr(module, name, value)


def row(name: str, run: Any, reference: Any) -> None:
    """One line of a table: errors in percent and kelvin."""
    result = outcome.compare(run, reference)
    liquidus = outcome._relative(run.liquidus_time_s, reference.liquidus_time_s)

    def percent(errors: dict[str, float], key: str) -> str:
        return f"{100 * errors.get(key, float('nan')):.2f}"

    time, gradient, niyama = result["solid_time"], result["gradient"], result["niyama"]
    curves = result["curves_max_k"]
    metal_k = max(value for key, value in curves.items() if "sand" not in key)
    columns = [
        name,
        str(run.steps),
        str(run.extra.get("cycles", "")),
        f"{100 * result['last_solid_error']:+.3f}",
        *(percent(time, key) for key in ("median_abs", "p99_abs", "max_abs")),
        percent(liquidus, "p99_abs"),
        *(percent(gradient, key) for key in ("median_abs", "p99_abs")),
        *(percent(niyama, key) for key in ("median_abs", "p99_abs")),
        f"{metal_k:.1f}",
        f"{curves['sand, first cell']:.1f}",
        f"{run.heat_error:.0e}",
        f"{run.extra.get('residual_k', 0.0):.2f}",
    ]
    print("| " + " | ".join(columns) + " |", flush=True)


def part_cases(voxel_m: float, safety_factor: float) -> None:
    """The seven cases."""
    for case in cases.variants(voxel_m):
        reference = outcome.run_case(case, safety_factor=safety_factor)
        print(f"\n{case.name}: {reference.steps} steps in the reference\n\n{HEADER}")
        row("explicit, 0.5", outcome.run_case(case), reference)
        row("FINE", run_implicit(case, FINE), reference)
        row("COARSE", run_implicit(case, COARSE), reference)


def part_schemes(voxel_m: float, safety_factor: float) -> None:
    """The schemes, on the first case."""
    case = cases.variants(voxel_m)[0]
    reference = outcome.run_case(case, safety_factor=safety_factor)
    print(HEADER)
    for scheme in ("bdf2", "euler", "trapezoid", "lines"):
        for share in (0.01, 0.02, 0.05, 0.1):
            method = Method(scheme=scheme, share=share, ending=min(share, 0.03), tolerance_k=0.1)
            row(f"{scheme} {share}", run_implicit(case, method), reference)
    for conductivity in ("start", "end"):
        method = replace(FINE, conductivity=conductivity)
        row(f"FINE, conductivity at the {conductivity}", run_implicit(case, method), reference)
    row("FINE, 4 states per step", run_implicit(case, replace(FINE, samples=4)), reference)


def materials_with(contact_w_per_m2_k: float, plateau: bool) -> dict[str, Any]:
    """The materials of the plain case with another contact, and an alloy with a plateau."""
    made: dict[str, Any] = cases.make_materials(cases.variants(0.004)[0])
    if plateau:
        made["fictitious_alloy"] = study._material(
            "fictitious_alloy",
            [
                *study._medium_entries(study.METAL),
                study._scalar("latent_heat_j_per_kg", "J/kg", study.METAL.latent_heat_j_per_kg),
                study._scalar("melting_temperature_k", "K", 1725.0),
            ],
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        )
    made["fictitious_contact"] = study._material(
        "fictitious_contact",
        [study._scalar("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", contact_w_per_m2_k)],
        kind="interface",
        alloy_id="fictitious_alloy",
        mold_id="fictitious_sand",
    )
    return made


def part_curves(voxel_m: float, safety_factor: float) -> None:
    """Other curves and contacts. The Niyama value is not taken on a plateau."""
    case = cases.variants(voxel_m)[0]
    for name, contact, plateau in (
        ("plateau, h = 800", 800.0, True),
        ("freezing range, h = 50", 50.0, False),
        ("plateau, h = 1e12", 1e12, True),
    ):
        made = materials_with(contact, plateau)
        with replaced(outcome, make_materials=lambda _, made=made: made):
            options = {"observe": not plateau}
            reference = outcome.run_case(case, safety_factor=safety_factor, **options)
            print(f"\n{name}: {reference.steps} steps in the reference\n\n{HEADER}")
            row("explicit, 0.5", outcome.run_case(case, **options), reference)
            for label, method in (("FINE", FINE), ("COARSE", COARSE)):
                run = run_implicit(case, method, materials=made, **options)
                row(f"{label}, at most {max(run.extra['cycles_per_step'])}", run, reference)


def part_plate(_voxel_m: float, _safety_factor: float) -> None:
    """A plate of 20 mm on grids down to 0.25 mm. Its reference has the same cells."""
    half_m, sand_m = 0.010, 0.040
    plate = radial.RadialCase("plate", half_m, sand_m, 800.0, study.POUR_K, study.MOLD_K)
    probes_m = [half_m + 0.0015, half_m + 0.005]
    times_s = np.geomspace(0.2, 60.0, 80)
    planes = (Side.X_MIN, Side.X_MAX, Side.Y_MIN, Side.Y_MAX, Side.Z_MIN)
    outer = OuterConditions({side: SymmetryPlane() for side in planes})
    print(
        "| dx, mm | method | steps | cycles per step | longest over present step | last solid, % | "
        "largest error of a cell, % | sand at 1.5 mm, K | at 5 mm, K |\n|---|---|" + "---:|" * 7
    )
    for dx_m in (0.002, 0.001, 0.0005, 0.00025):
        metal, mold = round(half_m / dx_m), round(sand_m / dx_m)
        ids = np.full((1, 1, metal + mold), cases.SAND, dtype=np.uint8)
        ids[..., :metal] = cases.CASTING
        domain = MaterialDomain(ids, (0.0, 0.0, 0.0), (dx_m, dx_m, dx_m), cases.TABLE)
        probes = [Thermocouple(f"{z}", (dx_m / 2, dx_m / 2, z)) for z in probes_m]
        exact = radial.solve(
            plate,
            study.METAL,
            study.SAND,
            radial.uniform_edges_m(0.0, half_m, metal),
            radial.uniform_edges_m(half_m, half_m + sand_m, mold),
            end_time_s=1e4,
            output_times_s=times_s,
            probes_m=probes_m,
        )
        smallest = Method(share=0.002, ending=0.002, first_step_s=0.002, shortest_share=0.0002)
        smallest = replace(smallest, tolerance_k=0.01)
        reference_s = None
        for name, method in (
            ("BDF2, 0.002", smallest),
            ("BDF2, 0.02", Method(share=0.02, ending=0.02)),
            ("BDF2, FINE", FINE),
            ("BDF2, COARSE", COARSE),
            ("Euler, 0.02", Method(scheme="euler", share=0.02, ending=0.02)),
            ("Euler, FINE", replace(FINE, scheme="euler")),
            ("Euler, COARSE", replace(COARSE, scheme="euler")),
        ):
            with replaced(
                implicit_step,
                make_domain=lambda _, domain=domain: domain,
                make_outer=lambda _: outer,
                make_thermocouples=lambda _, probes=probes: probes,
            ):
                run = run_implicit(cases.variants(0.004)[0], method, observe=False)
            solid_s = run.solidification_time_s[0, 0, :metal]
            reference_s = solid_s if reference_s is None else reference_s
            errors_k = [
                np.max(
                    np.abs(
                        np.interp(exact.time_s, run.curve_time_s, run.curves_k[probe.name])
                        - exact.temperature_k[:, i]
                    )
                )
                for i, probe in enumerate(probes)
            ]
            longest = float(np.max(np.diff(run.curve_time_s))) / (0.5 * run.extra["limit_s"])
            last = float(np.max(solid_s)) / exact.solidification_time_s - 1.0
            print(
                f"| {1e3 * dx_m:g} | {name} | {run.steps} | "
                f"{run.extra['cycles'] / run.steps:.2f} | {longest:.0f} | {100 * last:+.3f} | "
                f"{100 * np.max(np.abs(solid_s / reference_s - 1.0)):.2f} | "
                f"{errors_k[0]:.1f} | {errors_k[1]:.1f} |",
                flush=True,
            )


def part_range(voxel_m: float, _safety_factor: float) -> None:
    """One cell of copper in the middle of a cube of 9 cells of metal."""
    ids = np.full((17, 17, 17), cases.SAND, dtype=np.uint8)
    ids[4:13, 4:13, 4:13] = cases.CASTING
    ids[8, 8, 8] = cases.CHILL
    spacing_m = (voxel_m, voxel_m, voxel_m)
    domain = MaterialDomain(ids, (0.0, 0.0, 0.0), spacing_m, cases.TABLE)
    probe = Thermocouple("chill", (8.5 * voxel_m, 8.5 * voxel_m, 8.5 * voxel_m))
    long = Method(first_step_s=3.0, share=0.0, tolerance_k=0.01)
    for name, method in (
        ("Euler, steps of 3 s", replace(long, scheme="euler")),
        ("BDF2, steps of 3 s", long),
        ("BDF2, FINE", FINE),
    ):
        with replaced(
            implicit_step,
            make_domain=lambda _: domain,
            make_thermocouples=lambda _: [probe],
        ):
            case = cases.variants(voxel_m)[2]
            run = run_implicit(case, method, observe=False, end_time_s=60.0)
        low_k, high_k = run.extra["range_k"]
        print(f"{name}: {low_k:.6f} to {high_k:.6f} K, {run.extra['retries']} steps taken again")


def part_threads(voxel_m: float, _safety_factor: float) -> None:
    """The same run with 1, 2, 3 and 7 threads."""
    for case in (cases.variants(voxel_m)[2], cases.variants(voxel_m)[5]):
        runs = [run_implicit(case, replace(COARSE, threads=n)) for n in (1, 2, 3, 7)]
        same = [outcome.compare(run, runs[0])["same_bits"] for run in runs[1:]]
        print(f"{case.name}: same bits with 2, 3 and 7 threads: {same}")


def main() -> int:
    """Runs one part."""
    parts = {
        "cases": part_cases,
        "schemes": part_schemes,
        "curves": part_curves,
        "plate": part_plate,
        "range": part_range,
        "threads": part_threads,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=parts, required=True)
    parser.add_argument("--voxel-mm", type=float, default=4.0)
    parser.add_argument("--safety-factor", type=float, default=0.1, help="of the reference")
    args = parser.parse_args()
    parts[args.part](args.voxel_mm / 1e3, args.safety_factor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
