"""Convergence report h vs h/2 of the distance-field analysis (M0 acceptance criteria).

Usage::

    uv run python tools/convergence_report.py [mesh files...] [--t0] [--voxel-mm 5]
        [--t0-size-mm 100] [--t0-wall-mm 20] [--mesh-unit mm] [--out study.json] [--check]

For every input the tool runs :func:`mrfoundry.analysis.convergence.convergence_study` at
the voxel spacing h (``--voxel-mm``) and h/2 and prints Markdown tables:

* the maximum of the distance field and the voxel volume at h and h/2, their relative
  errors against the reference, the observed order of convergence and whether the error
  decreased;
* per grid: shape, voxels inside, the thinnest wall in millimeters and in voxels (the one
  value decided by the grid generator, see ``mrfoundry.mesh.generate``), the warnings
  (rule 11) and the wall-clock time of grid generation (which includes the thinnest-wall
  estimate) and distance transform.

Inputs:

* ``--t0`` (the default when no mesh file is given): the generated T0 solids with a
  characteristic size ``--t0-size-mm`` and a wall ``--t0-wall-mm``. The references are the
  analytic inscribed radius and volume. The grids are placed with the flat faces on voxel
  faces and the symmetry planes through the center of the inscribed sphere on voxel
  centers, the controlled placement under which the error is expected to decrease.
  ``--t0-solids``, ``--t0-size-mm`` and ``--t0-wall-mm`` imply ``--t0`` only when no mesh
  file is given. Given together with a mesh file but without ``--t0`` they are a usage
  error (exit code 2), so they never go unused without notice.
* Casting model files (STL or STEP) given as **local paths**. Customer castings are never
  committed to this repository (it is public); keep them outside it. They are read through
  ``mrfoundry.workflow.import_casting_model`` with the reader registry of the app (ADR
  0008). STL files carry no length unit, so state it with ``--mesh-unit`` (default ``mm``);
  STEP files declare their own. The
  reference of the volume is the volume enclosed by the surface mesh; the distance field
  maximum is compared with the finer grid (no analytic value). The grids use the default
  bounding-box alignment.

The tool exits with a one-line error and prints no table when the grid at h/2 is not
finer than the one at h (for example a voxel spacing larger than the casting, where the grid
generator shortens both spacings to the same value): a study on one grid says nothing about
convergence.

``--check`` exits with status 1 when an error against a given reference did not decrease
from h to h/2. An error within the rounding error of its grid counts as zero, so a result
that is exact on both grids (for example an odd number of voxels across a flat wall, where
only the float32 rounding of the distance field remains) passes. The maximum of the T0 solids
in :data:`PENDING_MAXIMUM` is a known gap: ``--check`` names it when its error does not
decrease, but does not fail on it; their voxel volume is checked like that of the others.
Lengths are shown in
millimeters and volumes in cubic centimeters; the conversion happens only here, on output
(rule 1). ``--out`` writes the full provenance of every study (grid parameters, warnings,
timings) as JSON in SI units. Its folder is checked before any study runs: a missing folder,
a folder that is not a directory, or an ``--out`` that is a directory ends with exit code 2
and a usage message, as in ``tools/bench_hot_spots.py``.

A model file that cannot be read (for example an empty STL file or an unsupported suffix)
ends with one ``error:`` line and exit code 1 before any study runs. A study that cannot
run (for example a model surface that is not watertight, so it cannot be voxelized, or a
``--voxel-mm`` so small that a grid would exceed the cell limit) ends with one ``error:``
line that names the case, and exit code 1, before any table is printed (the same exit
code as ``tools/hot_spot_convergence_report.py``).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mrfoundry.core.units import LENGTH_UNITS, m3_to_cm3, m_to_mm, mm_to_m

DEFAULT_VOXEL_MM = 5.0
"""Default spacing h: four voxels across the default T0 wall."""

DEFAULT_T0_SIZE_MM = 100.0
DEFAULT_T0_WALL_MM = 20.0

T0_SOLIDS = ("cube", "cylinder", "sphere", "plate", "l_junction", "t_junction", "x_junction")

_TESSELLATION = (
    "issue #1068: the maximum is exact for the triangles on both grids, so only the constant "
    "difference between the triangles and the round solid is left"
)
PENDING_MAXIMUM = {
    "cylinder": _TESSELLATION,
    "sphere": _TESSELLATION,
    "t_junction": (
        "issue #1068: the center of the inscribed sphere lies on no symmetry plane along y, so "
        "the maximum is sampled at another distance from it on each grid"
    ),
}
"""T0 solids whose sampled maximum of the distance field need not come closer to the analytic
radius from h to h/2. ADR 0015 states this criterion for the refined inscribed radius against the
radius of the surface mesh, which issue #1068 adds."""


@dataclass(frozen=True)
class Case:
    """One input of the report: a surface mesh, its references and the grid placement."""

    label: str
    mesh: Any
    alignment: Any
    reference_max_distance_m: float | None
    reference_volume_m3: float | None
    reference_label: str
    pending_maximum: str | None = None


def _centered(**planes: float) -> Any:
    """Bounding-box alignment plus symmetry planes through voxel centers."""
    from mrfoundry.mesh import Alignment, PlanePlacement, ReferencePlane
    from mrfoundry.mesh.alignment import AXES

    axes = {str(axis): axis for axis in AXES}
    return Alignment.with_bounding_box(
        *(
            ReferencePlane(f"symmetry_{name}", axes[name], value, PlanePlacement.VOXEL_CENTERS)
            for name, value in planes.items()
        )
    )


def t0_cases(names: Sequence[str], size_m: float, wall_m: float) -> list[Case]:
    """T0 solids with analytic references and their symmetric grid placement."""
    from mrfoundry.geometry import t0

    if wall_m >= size_m:
        raise ValueError("the T0 wall must be thinner than the T0 size")
    s, w = size_m, wall_m
    center = {"x": 0.0, "y": 0.0, "z": 0.0}
    builders: dict[str, tuple[Any, Any]] = {
        "cube": (lambda: t0.cube(s), center),
        "cylinder": (lambda: t0.cylinder(s / 2, s), center),
        "sphere": (lambda: t0.sphere(s / 2), center),
        "plate": (lambda: t0.plate(w, s, s), center),
        "l_junction": (lambda: t0.l_junction(w, s, s), {"z": s / 2}),
        "t_junction": (lambda: t0.t_junction(w, s, s - w, s), {"x": 0.0, "z": s / 2}),
        "x_junction": (lambda: t0.x_junction(w, s, s), {"x": 0.0, "y": 0.0, "z": s / 2}),
    }
    cases = []
    for name in names:
        build, planes = builders[name]
        solid = build()
        cases.append(
            Case(
                label=f"T0 {name}",
                mesh=solid.mesh,
                alignment=_centered(**planes),
                reference_max_distance_m=solid.inscribed_radius_m,
                reference_volume_m3=solid.volume_m3,
                reference_label="analytic",
                pending_maximum=PENDING_MAXIMUM.get(name),
            )
        )
    return cases


def mesh_case(path: Path, unit: str) -> Case:
    """A local model file; the volume reference is the volume enclosed by its surface mesh.

    ``unit`` is the length unit of an STL file; STEP files declare their own.
    """
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.mesh import DEFAULT_ALIGNMENT
    from mrfoundry.workflow import import_casting_model

    result = import_casting_model(path, unit, registry=build_reader_registry())
    for warning in result.warnings:
        print(f"warning: {path.name}: {warning.message}", file=sys.stderr)
    mesh = result.mesh
    volume = abs(mesh.volume_m3) if mesh.is_watertight else None
    return Case(
        label=path.name,
        mesh=mesh,
        alignment=DEFAULT_ALIGNMENT,
        reference_max_distance_m=None,
        reference_volume_m3=volume,
        reference_label="surface mesh" if volume is not None else "h/2",
    )


def out_path_error(path: Path) -> str | None:
    """Why ``--out`` cannot be written, or ``None``; checked before any study runs.

    The checks of ``tools/bench_hot_spots.py``: the folder exists and is a directory, and
    ``path`` itself is not a directory.
    """
    folder = path.parent
    if not folder.exists():
        return f"folder '{folder}' does not exist"
    if not folder.is_dir():
        return f"'{folder}' is not a directory"
    if path.is_dir():
        return f"'{path}' is a directory, not a file"
    return None


def error_line(subject: Path | str, error: BaseException) -> str:
    """A one-line ``error:`` message that names ``subject`` once."""
    message = " ".join(str(error).split())
    if str(subject) not in message:
        message = f"{subject}: {message}"
    return f"error: {message}"


def write_out(path: Path, record: Any) -> None:
    """Write ``record`` as JSON; a failure ends with one ``error:`` line and exit code 1."""
    try:
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    except OSError as error:
        raise SystemExit(error_line(path, error)) from error


def refinement_error(
    label: str,
    coarse_spacing_m: Sequence[float],
    fine_spacing_m: Sequence[float],
) -> str | None:
    """A one-line error when the grid at h/2 is not finer than the grid at h, else ``None``.

    Finer means no longer voxel edge on any axis and a shorter one on at least one axis,
    the condition of ``mrfoundry.analysis.hot_spot_convergence.compare_hot_spots``.
    """
    pairs = list(zip(fine_spacing_m, coarse_spacing_m, strict=True))
    if not any(f > c for f, c in pairs) and any(f < c for f, c in pairs):
        return None
    coarse_mm = " x ".join(f"{m_to_mm(c):.4g}" for c in coarse_spacing_m)
    fine_mm = " x ".join(f"{m_to_mm(f):.4g}" for f in fine_spacing_m)
    return (
        f"{label}: the grid at h/2 (spacing {fine_mm} mm) is not finer than the grid at h "
        f"(spacing {coarse_mm} mm), so there is no convergence study; "
        "use a smaller --voxel-mm"
    )


def _percent(value: float | None) -> str:
    if value is None:
        return "-"
    if not math.isfinite(value):
        return "inf"
    return f"{100.0 * value:.3f} %"


def _order(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _decreased(value: bool | None) -> str:
    return {True: "yes", False: "**no**", None: "-"}[value]


def _seconds(timings: Any, key: str) -> str:
    return f"{timings[key]:.3f}" if key in timings else "-"


def format_report(results: Sequence[tuple[Case, Any]]) -> str:
    """Markdown tables of the convergence studies."""
    edt_lines = [
        "### Distance field maximum (inscribed sphere radius)",
        "",
        "| case | h [mm] | h/2 [mm] | reference | max at h [mm] | max at h/2 [mm] "
        "| reference [mm] | error at h | error at h/2 | change | order | error decreased |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    volume_lines = [
        "### Voxel volume",
        "",
        "| case | h [mm] | h/2 [mm] | reference | V at h [cm^3] | V at h/2 [cm^3] "
        "| reference [cm^3] | error at h | error at h/2 | change | order | error decreased |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    grid_lines = [
        "### Resolution and timing",
        "",
        "| case | level | grid | voxels inside | thinnest wall [mm] | voxels across wall "
        "| warnings | grid generation [s] | distance field [s] | total [s] |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for case, study in results:
        for lines, quantity, scale in (
            (edt_lines, study.max_distance, m_to_mm(1.0)),
            (volume_lines, study.volume, m3_to_cm3(1.0)),
        ):
            reference = case.reference_label if quantity.reference_kind == "given" else "h/2"
            lines.append(
                f"| {case.label} | {m_to_mm(quantity.coarse_spacing_m):.4g} "
                f"| {m_to_mm(quantity.fine_spacing_m):.4g} | {reference} "
                f"| {quantity.coarse * scale:.6g} | {quantity.fine * scale:.6g} "
                f"| {quantity.reference * scale:.6g} | {_percent(quantity.coarse_error)} "
                f"| {_percent(quantity.fine_error)} | {_percent(quantity.relative_change)} "
                f"| {_order(quantity.observed_order)} | {_decreased(quantity.error_decreased)} |"
            )
        for level, analysis in (("h", study.coarse), ("h/2", study.fine)):
            grid = analysis.grid
            wall = (
                "-"
                if analysis.thinnest_wall_m is None
                else f"{m_to_mm(analysis.thinnest_wall_m):.4g}"
            )
            across = (
                "-"
                if analysis.voxels_across_thinnest_wall is None
                else f"{analysis.voxels_across_thinnest_wall:.2f}"
            )
            warnings = "; ".join(w.message for w in analysis.warnings) or "none"
            timings = analysis.timings_s
            grid_lines.append(
                f"| {case.label} | {level} | {'x'.join(str(n) for n in grid.shape)} "
                f"| {grid.inside_count} | {wall} | {across} | {warnings} "
                f"| {_seconds(timings, 'grid_generation')} "
                f"| {_seconds(timings, 'distance_field')} | {analysis.total_time_s:.3f} |"
            )
    comparison_lines = [
        f"- {case.label}: {warning.message}"
        for case, study in results
        for warning in study.comparison_warnings
    ]
    if comparison_lines:
        comparison_lines = ["", "Warnings about the comparison:", "", *comparison_lines]
    return "\n".join([*edt_lines, "", *volume_lines, "", *grid_lines, *comparison_lines])


def _positive(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="convergence_report",
        description="Convergence h vs h/2 of the distance-field analysis (Markdown tables).",
    )
    parser.add_argument("meshes", nargs="*", type=Path, help="local model files (STL/STEP)")
    parser.add_argument("--t0", action="store_true", help="run on the generated T0 solids")
    # The T0 options default to None so that main() can tell whether they were given.
    needs_t0 = "needs --t0 when mesh files are given"
    parser.add_argument(
        "--t0-solids",
        nargs="+",
        choices=T0_SOLIDS,
        metavar="NAME",
        help=f"T0 solids to run (default: all); {needs_t0}",
    )
    parser.add_argument(
        "--t0-size-mm",
        type=_positive,
        help=f"T0 characteristic size (default: {DEFAULT_T0_SIZE_MM:g}); {needs_t0}",
    )
    parser.add_argument(
        "--t0-wall-mm",
        type=_positive,
        help=f"T0 wall (default: {DEFAULT_T0_WALL_MM:g}); {needs_t0}",
    )
    parser.add_argument("--voxel-mm", type=_positive, default=DEFAULT_VOXEL_MM, help="spacing h")
    parser.add_argument(
        "--mesh-unit", choices=LENGTH_UNITS, default="mm", help="length unit of STL files"
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=1,
        help="threads for the exact distance to the surface and for making the grids; the edt "
        "package always runs on one",
    )
    parser.add_argument("--out", type=Path, help="write the provenance of all studies as JSON")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit with status 1 if an error against a given reference did not decrease",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    from mrfoundry.analysis.convergence import convergence_study
    from mrfoundry.geometry.model_readers import ModelImportError

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.out is not None and (out_error := out_path_error(args.out)) is not None:
        parser.error(f"argument --out: {out_error}")
    t0_options = {
        "--t0-solids": args.t0_solids,
        "--t0-size-mm": args.t0_size_mm,
        "--t0-wall-mm": args.t0_wall_mm,
    }
    given = [flag for flag, value in t0_options.items() if value is not None]
    if args.meshes and not args.t0 and given:
        verb = "needs" if len(given) == 1 else "need"
        parser.error(f"{', '.join(given)} {verb} --t0 when a mesh file is given")
    if args.t0_solids is None:
        args.t0_solids = list(T0_SOLIDS)
    if args.t0_size_mm is None:
        args.t0_size_mm = DEFAULT_T0_SIZE_MM
    if args.t0_wall_mm is None:
        args.t0_wall_mm = DEFAULT_T0_WALL_MM
    if args.threads < 1:
        raise SystemExit("--threads must be at least 1")
    missing = [str(p) for p in args.meshes if not p.is_file()]
    if missing:
        raise SystemExit(f"mesh file(s) not found: {', '.join(missing)}")

    cases: list[Case] = []
    if args.t0 or not args.meshes:
        try:
            cases.extend(
                t0_cases(args.t0_solids, mm_to_m(args.t0_size_mm), mm_to_m(args.t0_wall_mm))
            )
        except ValueError as error:
            raise SystemExit(str(error)) from error
    for path in args.meshes:
        try:
            cases.append(mesh_case(path, args.mesh_unit))
        except (OSError, ModelImportError) as error:
            raise SystemExit(error_line(path, error)) from error

    results = []
    for case in cases:
        print(f"running {case.label} at {args.voxel_mm:g} mm ...", file=sys.stderr)
        try:
            study = convergence_study(
                case.mesh,
                mm_to_m(args.voxel_mm),
                alignment=case.alignment,
                reference_max_distance_m=case.reference_max_distance_m,
                reference_volume_m3=case.reference_volume_m3,
                parallel=args.threads,
            )
        except ValueError as error:
            # Raised before any table is printed, e.g. for a surface that is not watertight
            # (OpenSurfaceError) or a grid over the cell limit (CellLimitError).
            raise SystemExit(error_line(case.label, error)) from error
        not_finer = refinement_error(
            case.label, study.coarse.grid.spacing_m, study.fine.grid.spacing_m
        )
        if not_finer is not None:
            raise SystemExit(not_finer)
        results.append((case, study))

    print(f"## Convergence h vs h/2 (h = {args.voxel_mm:g} mm requested)\n")
    print(format_report(results))

    if args.out is not None:
        record: list[dict[str, Any]] = [
            {"case": case.label, "study": study.to_provenance()} for case, study in results
        ]
        write_out(args.out, record)

    if args.check:
        failed = [
            f"{case.label}: {q.name}"
            for case, study in results
            for q in study.quantities
            if q.error_decreased is False
            and not (case.pending_maximum is not None and q is study.max_distance)
        ]
        for case, study in results:
            if case.pending_maximum is not None and study.max_distance.error_decreased is False:
                print(
                    f"pending: {case.label}: {study.max_distance.name}: {case.pending_maximum}",
                    file=sys.stderr,
                )
        if failed:
            print(f"error did not decrease: {', '.join(failed)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
