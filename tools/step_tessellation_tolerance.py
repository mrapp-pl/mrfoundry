"""Measure the effect of the STEP tessellation deflection on what the analysis uses.

Usage::

    uv run python tools/step_tessellation_tolerance.py [--cases cube cylinder ...]
        [--ratios 0.003 0.01 0.03 0.1 0.3 1 3] [--spacing-factor 1] [--out results.json]
        [--markdown]

The STEP import (:class:`mrfoundry.cad.StepReader`) tessellates the exact B-rep solid with a
linear deflection of ``relative_linear_deflection x bounding-box diagonal`` and an angular
deflection of ``DEFAULT_ANGULAR_DEFLECTION_RAD``. The analysis then voxelizes that surface
mesh. This tool measures, for a range of linear deflections given as a fraction of the voxel
spacing ``h`` (the *ratio* ``deflection / h``), how much the tessellation changes

* the volume enclosed by the surface mesh and its area (against the exact B-rep), and for
  the tube the smallest wall of the mesh itself (``min_wall_thickness_m`` of
  ``tools/bench_tessellation.py``);
* the voxel volume of the grid;
* the modulus of the whole casting, :func:`~mrfoundry.analysis.modulus.casting_modulus`
  (voxel volume over the mesh area);
* the thinnest-wall estimate of the grid (the value that chooses and checks the spacing).

For every case (see :data:`CASES`) the tool

1. builds the exact B-rep solid and writes it to a temporary STEP file;
2. reads it with the default ``StepReader`` and generates the voxel grid with automatic
   spacing, as ``mrf analyze`` does today. Its requested spacing, times ``--spacing-factor``
   (1 by default; below 1 for a finer grid), is the requested spacing of every later grid
   of the case, and ``h`` is the largest voxel edge of that grid on the default mesh;
3. reads the file again for every ratio, with
   ``relative_linear_deflection = ratio x h / diagonal`` (the diagonal is the one the reader
   reports), and generates the grid with that fixed requested spacing, so only the
   tessellation changes between the rows (the bounding-box alignment still follows the
   bounding box of each mesh, as in the analysis);
4. compares every row with the exact solid and with the reference row, the one at
   :data:`REFERENCE_RATIO`, whose tessellation error is far below every other row's.

Changes are given in voxels, so they can be compared with the voxel error itself:

* a volume difference ``dV`` as the equivalent shift of the whole surface,
  ``dV / (A x h)`` with the exact area ``A`` (:func:`surface_shift_voxels`; an inscribed
  mesh has a negative shift);
* a wall difference ``dt`` as ``dt / h``;
* the modulus in percent.

The reference row also shows the voxel error: its voxel volume and wall estimate against the
exact values. The angular deflection stays at its default; where it is the stricter of the
two limits (large ratios on small radii), a larger linear deflection changes nothing.

The ratios and the case dimensions are measurement settings, not physical constants, and the
tool changes no default: it reports numbers only. Results are in SI units; the Markdown tables
show millimeters.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from OCP.TopoDS import TopoDS_Shape

from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.cad import StepReader, area_m2, make_t0_solid, volume_m3, write_step
from mrfoundry.cad.step_reader import (
    DEFAULT_ANGULAR_DEFLECTION_RAD,
    DEFAULT_RELATIVE_LINEAR_DEFLECTION,
)
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, generate_voxel_grid

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The sibling tool is not a package; it is found through the script directory above.
_BENCH_TESSELLATION = importlib.import_module("bench_tessellation")

__all__ = [
    "CASES",
    "DEFAULT_RATIOS",
    "REFERENCE_RATIO",
    "Case",
    "Row",
    "measure_case",
    "relative_deflection_for",
    "render_markdown",
    "surface_shift_voxels",
]

SIZE_MM = 100.0
"""Size of the T0 cube, cylinder and sphere (edge, height and diameter) and the span of the
junctions; the same as ``SIZE_M`` in ``tools/m0_acceptance_report.py``. A measurement setting."""

WALL_MM = 20.0
"""Plate thickness of the T0 junctions, as in ``tools/m0_acceptance_report.py``."""

TUBE_OUTER_RADIUS_MM = 100.0
TUBE_WALL_MM = 4.0
"""Outer radius and wall of the thin tube of issue #240 point 8 (see
``docs/measurements/step-tessellation.md``)."""

TUBE_HEIGHT_MM = 100.0
"""Tube height, chosen here (#240 used 600 mm) to keep the grid small; the wall does not
depend on it."""

REFERENCE_RATIO = 0.001
"""Deflection over voxel spacing of the reference row. A measurement setting."""

DEFAULT_RATIOS = (0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0)
"""Deflections over voxel spacing that are measured. Measurement settings."""


@dataclass(frozen=True)
class Case:
    """A test solid: its exact B-rep builder and its exact thinnest wall in meters.

    ``tube`` is the tube geometry (a ``TubeSpec`` of ``tools/bench_tessellation.py``) for
    which the smallest wall of the surface mesh itself is measured too, else ``None``.
    """

    build: Callable[[], TopoDS_Shape]
    exact_wall_m: float
    tube: Any = None


def _t0_case(solid: Callable[[], t0.T0Solid], wall_m: float) -> Case:
    return Case(lambda: make_t0_solid(solid()), wall_m)


def _tube_case() -> Case:
    spec = _BENCH_TESSELLATION.TubeSpec(
        mm_to_m(TUBE_OUTER_RADIUS_MM),
        mm_to_m(TUBE_OUTER_RADIUS_MM - TUBE_WALL_MM),
        mm_to_m(TUBE_HEIGHT_MM),
    )
    return Case(lambda: _BENCH_TESSELLATION.make_tube(spec), spec.wall_m, spec)


_S = mm_to_m(SIZE_MM)
_W = mm_to_m(WALL_MM)

CASES: dict[str, Case] = {
    "cube": _t0_case(lambda: t0.cube(_S), _S),
    "cylinder": _t0_case(lambda: t0.cylinder(_S / 2, _S), _S),
    "sphere": _t0_case(lambda: t0.sphere(_S / 2), _S),
    "l_junction": _t0_case(lambda: t0.l_junction(_W, _S, _S), _W),
    "t_junction": _t0_case(lambda: t0.t_junction(_W, _S, _S - _W, _S), _W),
    "x_junction": _t0_case(lambda: t0.x_junction(_W, _S, _S), _W),
    "tube_r100_w4": _tube_case(),
}
"""Case name -> exact solid and exact thinnest wall. The thinnest wall of the cube, the
cylinder and the sphere is their size (edge, diameter); of the junctions the plate
thickness; of the tube its wall."""


def relative_deflection_for(ratio: float, spacing_m: float, diagonal_m: float) -> float:
    """The ``relative_linear_deflection`` that gives a deflection of ``ratio x spacing_m``.

    ``StepReader`` multiplies the relative deflection by the bounding-box diagonal.

    Raises:
        ValueError: A value is not positive and finite.
    """
    for name, value in (("ratio", ratio), ("spacing_m", spacing_m), ("diagonal_m", diagonal_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return ratio * spacing_m / diagonal_m


def surface_shift_voxels(
    volume_m3: float, exact_volume_m3: float, exact_area_m2: float, spacing_m: float
) -> float:
    """A volume difference as the equivalent shift of the whole surface, in voxels.

    ``(volume - exact) / (area x spacing)``: the distance, in voxel edges, by which the
    whole surface would have to move along its normal to change the volume that much.

    Raises:
        ValueError: The area or the spacing is not positive and finite.
    """
    for name, value in (("exact_area_m2", exact_area_m2), ("spacing_m", spacing_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return (volume_m3 - exact_volume_m3) / (exact_area_m2 * spacing_m)


@dataclass(frozen=True)
class Row:
    """Measured values of one case at one deflection (SI units; shifts in voxels).

    ``label`` is ``"reference"``, ``"default"`` (the reader's default relative deflection)
    or ``"ratio"`` (one of the measured ratios). Changes are against the reference row.
    """

    case: str
    label: str
    relative_linear_deflection: float
    linear_deflection_m: float
    spacing_m: float
    deflection_over_spacing: float
    triangles: int
    exact_volume_m3: float
    exact_area_m2: float
    exact_wall_m: float
    mesh_volume_m3: float
    mesh_area_m2: float
    mesh_volume_deviation_percent: float
    mesh_area_deviation_percent: float
    mesh_shift_voxels: float
    voxel_volume_m3: float
    voxel_volume_deviation_percent: float
    voxel_shift_voxels: float
    voxel_change_voxels: float
    exact_modulus_m: float
    modulus_m: float | None
    modulus_deviation_percent: float | None
    modulus_change_percent: float | None
    wall_estimate_m: float | None
    wall_error_voxels: float | None
    wall_change_voxels: float | None
    mesh_wall_m: float | None
    mesh_wall_error_voxels: float | None
    warnings: int
    time_s: float


@dataclass(frozen=True)
class _Measured:
    relative: float
    deflection_m: float
    mesh: SurfaceMesh
    grid: GeneratedVoxelGrid
    modulus_m: float | None
    time_s: float


def _percent(value: float, exact: float) -> float:
    return (value - exact) / exact * 100.0


def _read(path: Path, relative: float) -> tuple[SurfaceMesh, float]:
    result = StepReader(relative_linear_deflection=relative).read(path, None)
    return result.mesh, float(str(result.parameters["linear_deflection_m"]))


def _wall(grid: GeneratedVoxelGrid) -> float | None:
    estimate = grid.wall_estimate
    return None if estimate is None else estimate.thickness_m


def measure_case(
    name: str, ratios: Sequence[float], work_dir: Path, spacing_factor: float = 1.0
) -> list[Row]:
    """Measure case ``name`` at the reference ratio, the default deflection and ``ratios``.

    ``work_dir`` holds the STEP file. Rows come in that order: reference, default, ratios.
    The grid spacing is the automatic one times ``spacing_factor`` (below 1 for a finer
    grid than the analysis would choose).

    Raises:
        KeyError: ``name`` is not in :data:`CASES`.
        ValueError: ``spacing_factor`` is not positive and finite.
    """
    if not (math.isfinite(spacing_factor) and spacing_factor > 0.0):
        raise ValueError(f"spacing_factor must be positive and finite, got {spacing_factor!r}")
    case = CASES[name]
    shape = case.build()
    exact_volume = volume_m3(shape)
    exact_area = area_m2(shape)
    path = work_dir / f"{name}.step"
    write_step(shape, path, "AP214", verify=True)

    # The spacing the analysis chooses today: automatic, on the default tessellation.
    mesh, default_deflection = _read(path, DEFAULT_RELATIVE_LINEAR_DEFLECTION)
    auto = generate_voxel_grid(mesh)
    requested = tuple(spacing_factor * h for h in auto.requested_spacing_m)
    spacing = generate_voxel_grid(mesh, requested).grid.max_spacing_m
    diagonal = default_deflection / DEFAULT_RELATIVE_LINEAR_DEFLECTION

    def run(relative: float) -> _Measured:
        started = time.perf_counter()
        mesh, deflection = _read(path, relative)
        grid = generate_voxel_grid(mesh, requested)
        modulus = casting_modulus(grid.grid, mesh.triangles_m, reference_volume_m3=mesh.volume_m3)
        elapsed = time.perf_counter() - started
        return _Measured(relative, deflection, mesh, grid, modulus.modulus_m, elapsed)

    reference = run(relative_deflection_for(REFERENCE_RATIO, spacing, diagonal))
    measured = [
        ("reference", reference),
        ("default", run(DEFAULT_RELATIVE_LINEAR_DEFLECTION)),
        *(("ratio", run(relative_deflection_for(r, spacing, diagonal))) for r in ratios),
    ]
    reference_wall = _wall(reference.grid)
    exact_modulus = exact_volume / exact_area
    rows = []
    for label, m in measured:
        grid = m.grid.grid
        wall = _wall(m.grid)
        mesh_wall = (
            None
            if case.tube is None
            else float(
                _BENCH_TESSELLATION.min_wall_thickness_m(m.mesh.vertices_m, m.mesh.faces, case.tube)
            )
        )
        rows.append(
            Row(
                case=name,
                label=label,
                relative_linear_deflection=m.relative,
                linear_deflection_m=m.deflection_m,
                spacing_m=grid.max_spacing_m,
                deflection_over_spacing=m.deflection_m / grid.max_spacing_m,
                triangles=len(m.mesh.faces),
                exact_volume_m3=exact_volume,
                exact_area_m2=exact_area,
                exact_wall_m=case.exact_wall_m,
                mesh_volume_m3=m.mesh.volume_m3,
                mesh_area_m2=m.mesh.area_m2,
                mesh_volume_deviation_percent=_percent(m.mesh.volume_m3, exact_volume),
                mesh_area_deviation_percent=_percent(m.mesh.area_m2, exact_area),
                mesh_shift_voxels=surface_shift_voxels(
                    m.mesh.volume_m3, exact_volume, exact_area, spacing
                ),
                voxel_volume_m3=grid.volume_m3,
                voxel_volume_deviation_percent=_percent(grid.volume_m3, exact_volume),
                voxel_shift_voxels=surface_shift_voxels(
                    grid.volume_m3, exact_volume, exact_area, spacing
                ),
                voxel_change_voxels=surface_shift_voxels(
                    grid.volume_m3, reference.grid.grid.volume_m3, exact_area, spacing
                ),
                exact_modulus_m=exact_modulus,
                modulus_m=m.modulus_m,
                modulus_deviation_percent=(
                    None if m.modulus_m is None else _percent(m.modulus_m, exact_modulus)
                ),
                modulus_change_percent=(
                    None
                    if m.modulus_m is None or reference.modulus_m is None
                    else _percent(m.modulus_m, reference.modulus_m)
                ),
                wall_estimate_m=wall,
                wall_error_voxels=None if wall is None else (wall - case.exact_wall_m) / spacing,
                wall_change_voxels=(
                    None
                    if wall is None or reference_wall is None
                    else (wall - reference_wall) / spacing
                ),
                mesh_wall_m=mesh_wall,
                mesh_wall_error_voxels=(
                    None if mesh_wall is None else (mesh_wall - case.exact_wall_m) / spacing
                ),
                warnings=len(m.grid.warnings),
                time_s=m.time_s,
            )
        )
    return rows


def run(cases: Sequence[str], ratios: Sequence[float], spacing_factor: float = 1.0) -> list[Row]:
    """Measure every case (see :func:`measure_case`)."""
    rows: list[Row] = []
    with tempfile.TemporaryDirectory(prefix="step_tessellation_tolerance_") as tmp:
        for name in cases:
            rows.extend(measure_case(name, ratios, Path(tmp), spacing_factor))
    return rows


def _signed(value: float | None, places: int) -> str:
    return "" if value is None else f"{value:+.{places}f}"


def _mm(value_m: float | None, places: int) -> str:
    return "" if value_m is None else f"{m_to_mm(value_m):.{places}f}"


def render_markdown(rows: Sequence[Row]) -> str:
    """The rows as two Markdown tables: the surface mesh, then what the analysis uses.

    Lengths are in millimeters, shifts and wall changes in voxels of the case's grid.
    """
    mesh_table = [
        "| case | row | deflection mm | h mm | deflection / h | triangles "
        "| mesh volume dev % | mesh area dev % | mesh shift vox | mesh wall error vox |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    analysis_table = [
        "| case | row | deflection / h | voxel volume dev % | voxel shift vox "
        "| voxel change vox | modulus dev % | modulus change % | wall estimate mm "
        "| wall error vox | wall change vox |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        mesh_table.append(
            f"| {r.case} | {r.label} | {m_to_mm(r.linear_deflection_m):.4g} "
            f"| {_mm(r.spacing_m, 3)} | {r.deflection_over_spacing:.3g} | {r.triangles} "
            f"| {_signed(r.mesh_volume_deviation_percent, 3)} "
            f"| {_signed(r.mesh_area_deviation_percent, 3)} "
            f"| {_signed(r.mesh_shift_voxels, 4)} | {_signed(r.mesh_wall_error_voxels, 2)} |"
        )
        analysis_table.append(
            f"| {r.case} | {r.label} | {r.deflection_over_spacing:.3g} "
            f"| {_signed(r.voxel_volume_deviation_percent, 3)} "
            f"| {_signed(r.voxel_shift_voxels, 3)} | {_signed(r.voxel_change_voxels, 3)} "
            f"| {_signed(r.modulus_deviation_percent, 3)} "
            f"| {_signed(r.modulus_change_percent, 3)} | {_mm(r.wall_estimate_m, 3)} "
            f"| {_signed(r.wall_error_voxels, 2)} | {_signed(r.wall_change_voxels, 2)} |"
        )
    return "\n".join([*mesh_table, "", *analysis_table])


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parent,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--cases", nargs="+", choices=list(CASES), default=list(CASES))
    parser.add_argument(
        "--ratios",
        nargs="+",
        type=float,
        default=list(DEFAULT_RATIOS),
        help="linear deflections as a fraction of the voxel spacing",
    )
    parser.add_argument(
        "--spacing-factor",
        type=float,
        default=1.0,
        help="voxel spacing as a multiple of the automatic one (below 1: a finer grid)",
    )
    parser.add_argument("--out", type=Path, help="also write the results as JSON")
    parser.add_argument("--markdown", action="store_true", help="print a Markdown table")
    args = parser.parse_args(argv)
    for value in args.ratios:
        if not (math.isfinite(value) and value > 0.0):
            parser.error(f"a ratio must be positive and finite, got {value!r}")
    if not (math.isfinite(args.spacing_factor) and args.spacing_factor > 0.0):
        parser.error(f"the spacing factor must be positive and finite, got {args.spacing_factor!r}")

    rows = run(args.cases, args.ratios, args.spacing_factor)
    meta: dict[str, Any] = {
        "commit": _git_commit(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "processor": platform.processor(),
        "default_relative_linear_deflection": DEFAULT_RELATIVE_LINEAR_DEFLECTION,
        "default_angular_deflection_rad": DEFAULT_ANGULAR_DEFLECTION_RAD,
        "reference_ratio": REFERENCE_RATIO,
        "spacing_factor": args.spacing_factor,
    }
    if args.out is not None:
        args.out.write_text(
            json.dumps({"meta": meta, "rows": [asdict(r) for r in rows]}, indent=2),
            encoding="utf-8",
        )
    print(render_markdown(rows) if args.markdown else json.dumps(meta, indent=2))
    if not args.markdown:
        for r in rows:
            print(json.dumps(asdict(r)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
