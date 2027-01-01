"""Measure the effect of the STEP tessellation deflection on what the analysis uses.

Usage::

    uv run python tools/step_tessellation_tolerance.py [--cases cube cylinder ...]
        [--ratios 0.003 0.005 ...] [--spacing-factor 1 0.5 ...] [--worst-up-to 0.01 ...]
        [--out results.json] [--markdown]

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
   spacing, as ``mrf analyze`` does today. Its requested spacing, times the spacing factor
   (1 by default; below 1 for a finer grid), is the requested spacing of every later grid
   of the case, and ``h`` is the largest voxel edge of that grid on the default mesh;
3. reads the file again for every ratio, with
   ``relative_linear_deflection = ratio x h / diagonal`` (the diagonal is the one the reader
   reports), and generates the grid with that fixed requested spacing, so only the
   tessellation changes between the rows (the bounding-box alignment still follows the
   bounding box of each mesh, as in the analysis);
4. compares every row with the exact solid and with the reference row, the one at
   :data:`REFERENCE_RATIO`, whose tessellation error is far below every other row's.

Several spacing factors (``--spacing-factor 1 0.5 0.333333``) repeat steps 2 to 4 on other
grids. A grid also moves with the bounding box of each mesh, so the voxel volume and the
modulus of one grid jump by a small amount whenever the mesh changes at all: one grid is one
sample of that jitter, and of the voxel error. A case whose grid has too many cells at a
factor is skipped and reported (``CellLimitError``). ``--worst-up-to R`` adds a summary per
case (:func:`summarize`): the worst change over every requested ratio up to ``R`` and every
grid, next to the largest voxel error of the reference rows over the grids. A row whose
measured ``deflection / h`` differs from the requested ratio by more than
:data:`RATIO_NOTE_TOLERANCE` (the reader clamps the deflection to OCCT's
``Precision::Confusion``; the grid of a coarser mesh can have another ``h``) gets a note.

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

An ``--out`` whose folder is missing or not a folder, or that is a directory, ends with exit
code 2 before any case runs, and so does a ``--worst-up-to`` bound below every ``--ratios``
value (its summary would cover no ratio). A run in which every case is skipped measures no
row: it prints the skipped cases and a one-line error, writes no ``--out``, and ends with exit
code 1. Skipping only some cases still ends with exit code 0.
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
from typing import Any, Protocol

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
from mrfoundry.mesh import CellLimitError, GeneratedVoxelGrid, generate_voxel_grid

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The sibling tool is not a package; it is found through the script directory above.
_BENCH_TESSELLATION = importlib.import_module("bench_tessellation")

__all__ = [
    "CASES",
    "DEFAULT_RATIOS",
    "RATIO_NOTE_TOLERANCE",
    "REFERENCE_RATIO",
    "Case",
    "Row",
    "Summary",
    "measure_case",
    "ratio_notes",
    "relative_deflection_for",
    "render_markdown",
    "render_summary_markdown",
    "run",
    "summarize",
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
"""Tube height, chosen here (#240 and #399 used 600 mm) to keep the grid small. The exact
wall does not depend on it, but the ``default`` row does: the default deflection is a
fraction of the bounding-box diagonal (300 mm here, 663 mm at 600 mm)."""

REFERENCE_RATIO = 0.001
"""Deflection over voxel spacing of the reference row. A measurement setting."""

DEFAULT_RATIOS = (0.003, 0.005, 0.007, 0.01, 0.012, 0.015, 0.02, 0.03, 0.1, 0.3, 1.0, 3.0)
"""Deflections over voxel spacing that are measured, dense around 0.01. Measurement
settings."""

RATIO_NOTE_TOLERANCE = 0.01
"""Relative difference between the measured and the requested ``deflection / h`` above which
a row gets a note (:func:`ratio_notes`). A reporting setting."""


class TubeLike(Protocol):
    """What the tool needs of a ``TubeSpec`` of ``tools/bench_tessellation.py``."""

    @property
    def wall_m(self) -> float:
        """The exact wall thickness."""
        ...


@dataclass(frozen=True)
class Case:
    """A test solid: its exact B-rep builder and its exact thinnest wall in meters.

    ``tube`` is the tube geometry (a ``TubeSpec`` of ``tools/bench_tessellation.py``) for
    which the smallest wall of the surface mesh itself is measured too, else ``None``.
    """

    build: Callable[[], TopoDS_Shape]
    exact_wall_m: float
    tube: TubeLike | None = None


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
        ValueError: A value is not positive and finite, or the result is not (an underflow
            or an overflow).
    """
    for name, value in (("ratio", ratio), ("spacing_m", spacing_m), ("diagonal_m", diagonal_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    relative = ratio * spacing_m / diagonal_m
    if not (math.isfinite(relative) and relative > 0.0):
        raise ValueError(
            f"the relative deflection {relative!r} of ratio {ratio!r}, spacing {spacing_m!r} m "
            f"and diagonal {diagonal_m!r} m is not positive and finite (underflow or overflow)"
        )
    return relative


def surface_shift_voxels(
    volume_m3: float, exact_volume_m3: float, exact_area_m2: float, spacing_m: float
) -> float:
    """A volume difference as the equivalent shift of the whole surface, in voxels.

    ``(volume - exact) / (area x spacing)``: the distance, in voxel edges, by which the
    whole surface would have to move along its normal to change the volume that much.

    Raises:
        ValueError: A volume is not finite, or the area or the spacing is not positive and
            finite.
    """
    for name, value in (("volume_m3", volume_m3), ("exact_volume_m3", exact_volume_m3)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")
    for name, value in (("exact_area_m2", exact_area_m2), ("spacing_m", spacing_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return (volume_m3 - exact_volume_m3) / (exact_area_m2 * spacing_m)


@dataclass(frozen=True)
class Row:
    """Measured values of one case at one deflection (SI units; shifts in voxels).

    ``label`` is ``"reference"``, ``"default"`` (the reader's default relative deflection)
    or ``"ratio"`` (one of the measured ratios). Changes are against the reference row of
    the same case and spacing factor. ``requested_ratio`` is the ratio asked for (``None``
    for the default row); ``deflection_over_spacing`` is the one measured.
    """

    case: str
    label: str
    spacing_factor: float
    requested_ratio: float | None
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
    measured: list[tuple[str, float | None, _Measured]] = [
        ("reference", REFERENCE_RATIO, reference),
        ("default", None, run(DEFAULT_RELATIVE_LINEAR_DEFLECTION)),
        *(("ratio", r, run(relative_deflection_for(r, spacing, diagonal))) for r in ratios),
    ]
    reference_wall = _wall(reference.grid)
    exact_modulus = exact_volume / exact_area
    rows = []
    for label, requested_ratio, m in measured:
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
                spacing_factor=spacing_factor,
                requested_ratio=requested_ratio,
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


def run(
    cases: Sequence[str], ratios: Sequence[float], spacing_factors: Sequence[float] = (1.0,)
) -> tuple[list[Row], list[str]]:
    """Measure every case at every spacing factor (see :func:`measure_case`).

    Returns the rows and, for every case skipped because its grid has too many cells at a
    factor (``CellLimitError``), a line that says so.
    """
    rows: list[Row] = []
    skipped: list[str] = []
    with tempfile.TemporaryDirectory(prefix="step_tessellation_tolerance_") as tmp:
        for factor in spacing_factors:
            for name in cases:
                try:
                    rows.extend(measure_case(name, ratios, Path(tmp), factor))
                except CellLimitError as error:
                    skipped.append(f"{name} at spacing factor {factor:g} skipped: {error}")
    return rows, skipped


def ratio_notes(rows: Sequence[Row]) -> list[str]:
    """A note for every row whose measured ``deflection / h`` is not the requested ratio.

    The difference counts when it is more than :data:`RATIO_NOTE_TOLERANCE` of the request.
    """
    notes = []
    for r in rows:
        requested = r.requested_ratio
        if requested is None:
            continue
        if abs(r.deflection_over_spacing - requested) > RATIO_NOTE_TOLERANCE * requested:
            notes.append(
                f"{r.case} at spacing factor {r.spacing_factor:g}: requested deflection / h "
                f"{requested:.3g}, measured {r.deflection_over_spacing:.3g}"
            )
    return notes


@dataclass(frozen=True)
class Summary:
    """The worst case of one case over all requested ratios up to ``max_ratio`` and all grids.

    The changes are the largest absolute values over the ``rows`` ratio rows with a requested
    ratio of at most ``max_ratio`` (the default row is not one of them), on every grid of
    ``spacing_factors``. The voxel errors are the largest absolute values of the reference
    rows over the same grids. Units as in :class:`Row`.
    """

    case: str
    max_ratio: float
    spacing_factors: tuple[float, ...]
    rows: int
    mesh_shift_voxels: float
    mesh_area_deviation_percent: float
    voxel_change_voxels: float
    modulus_change_percent: float | None
    wall_change_voxels: float | None
    mesh_wall_error_voxels: float | None
    voxel_shift_error_voxels: float
    modulus_error_percent: float | None
    wall_error_voxels: float | None


def _worst(values: Sequence[float | None]) -> float | None:
    present = [abs(v) for v in values if v is not None]
    return max(present) if present else None


def summarize(rows: Sequence[Row], max_ratio: float) -> list[Summary]:
    """One :class:`Summary` per case of ``rows``, in the order the cases first appear.

    A case without a ratio row up to ``max_ratio`` or without a reference row is left out.
    """
    summaries = []
    for case in dict.fromkeys(r.case for r in rows):
        own = [r for r in rows if r.case == case]
        ratio_rows = [
            r
            for r in own
            if r.label == "ratio"
            and r.requested_ratio is not None
            and r.requested_ratio <= max_ratio
        ]
        references = [r for r in own if r.label == "reference"]
        if not ratio_rows or not references:
            continue
        summaries.append(
            Summary(
                case=case,
                max_ratio=max_ratio,
                spacing_factors=tuple(dict.fromkeys(r.spacing_factor for r in own)),
                rows=len(ratio_rows),
                mesh_shift_voxels=max(abs(r.mesh_shift_voxels) for r in ratio_rows),
                mesh_area_deviation_percent=max(
                    abs(r.mesh_area_deviation_percent) for r in ratio_rows
                ),
                voxel_change_voxels=max(abs(r.voxel_change_voxels) for r in ratio_rows),
                modulus_change_percent=_worst([r.modulus_change_percent for r in ratio_rows]),
                wall_change_voxels=_worst([r.wall_change_voxels for r in ratio_rows]),
                mesh_wall_error_voxels=_worst([r.mesh_wall_error_voxels for r in ratio_rows]),
                voxel_shift_error_voxels=max(abs(r.voxel_shift_voxels) for r in references),
                modulus_error_percent=_worst([r.modulus_deviation_percent for r in references]),
                wall_error_voxels=_worst([r.wall_error_voxels for r in references]),
            )
        )
    return summaries


def _signed(value: float | None, places: int) -> str:
    return "" if value is None else f"{value:+.{places}f}"


def _mm(value_m: float | None, places: int) -> str:
    return "" if value_m is None else f"{m_to_mm(value_m):.{places}f}"


def render_markdown(rows: Sequence[Row]) -> str:
    """The rows as two Markdown tables: the surface mesh, then what the analysis uses.

    Lengths are in millimeters, shifts and wall changes in voxels of the case's grid;
    *factor* is the spacing factor of the grid.
    """
    mesh_table = [
        "| case | factor | row | deflection mm | h mm | deflection / h | triangles "
        "| mesh volume dev % | mesh area dev % | mesh shift vox | mesh wall error vox |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    analysis_table = [
        "| case | factor | row | deflection / h | voxel volume dev % | voxel shift vox "
        "| voxel change vox | modulus dev % | modulus change % | wall estimate mm "
        "| wall error vox | wall change vox |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        mesh_table.append(
            f"| {r.case} | {r.spacing_factor:g} | {r.label} | {m_to_mm(r.linear_deflection_m):.4g} "
            f"| {_mm(r.spacing_m, 3)} | {r.deflection_over_spacing:.3g} | {r.triangles} "
            f"| {_signed(r.mesh_volume_deviation_percent, 3)} "
            f"| {_signed(r.mesh_area_deviation_percent, 3)} "
            f"| {_signed(r.mesh_shift_voxels, 4)} | {_signed(r.mesh_wall_error_voxels, 2)} |"
        )
        analysis_table.append(
            f"| {r.case} | {r.spacing_factor:g} | {r.label} | {r.deflection_over_spacing:.3g} "
            f"| {_signed(r.voxel_volume_deviation_percent, 3)} "
            f"| {_signed(r.voxel_shift_voxels, 3)} | {_signed(r.voxel_change_voxels, 3)} "
            f"| {_signed(r.modulus_deviation_percent, 3)} "
            f"| {_signed(r.modulus_change_percent, 3)} | {_mm(r.wall_estimate_m, 3)} "
            f"| {_signed(r.wall_error_voxels, 2)} | {_signed(r.wall_change_voxels, 2)} |"
        )
    return "\n".join([*mesh_table, "", *analysis_table])


def _abs(value: float | None, places: int) -> str:
    return "" if value is None else f"{value:.{places}f}"


def render_summary_markdown(summaries: Sequence[Summary]) -> str:
    """The summaries as a Markdown table: worst changes, then the largest voxel errors."""
    lines = [
        "| case | ratios up to | grids | rows | mesh shift vox | mesh area dev % "
        "| voxel change vox | modulus change % | wall change vox | mesh wall error vox "
        "| voxel shift error vox | modulus error % | wall error vox |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        lines.append(
            f"| {s.case} | {s.max_ratio:g} | {len(s.spacing_factors)} | {s.rows} "
            f"| {s.mesh_shift_voxels:.4f} | {s.mesh_area_deviation_percent:.3f} "
            f"| {s.voxel_change_voxels:.4f} | {_abs(s.modulus_change_percent, 3)} "
            f"| {_abs(s.wall_change_voxels, 3)} | {_abs(s.mesh_wall_error_voxels, 3)} "
            f"| {s.voxel_shift_error_voxels:.3f} | {_abs(s.modulus_error_percent, 3)} "
            f"| {_abs(s.wall_error_voxels, 2)} |"
        )
    return "\n".join(lines)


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


def _check_out(parser: argparse.ArgumentParser, out: Path | None) -> None:
    """Refuse an ``--out`` that cannot be written, before any case runs (exit code 2)."""
    if out is None:
        return
    folder = out.parent
    if not folder.exists():
        parser.error(f"argument --out: folder '{folder}' does not exist")
    if not folder.is_dir():
        parser.error(f"argument --out: '{folder}' is not a directory")
    if out.is_dir():
        parser.error(f"argument --out: '{out}' is a directory, not a file")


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
        nargs="+",
        type=float,
        default=[1.0],
        help=(
            "voxel spacing as a multiple of the automatic one (below 1: a finer grid); several "
            "values measure on several grids. A case whose grid gets too many cells is skipped "
            "(tube_r100_w4 needs a factor of at least 0.5)"
        ),
    )
    parser.add_argument(
        "--worst-up-to",
        nargs="+",
        type=float,
        default=[],
        metavar="RATIO",
        help=(
            "also summarize the worst case per case over the ratios up to each RATIO; a RATIO "
            "below every --ratios value is rejected"
        ),
    )
    parser.add_argument("--out", type=Path, help="also write the results as JSON")
    parser.add_argument("--markdown", action="store_true", help="print Markdown tables")
    args = parser.parse_args(argv)
    for value in [*args.ratios, *args.worst_up_to]:
        if not (math.isfinite(value) and value > 0.0):
            parser.error(f"a ratio must be positive and finite, got {value!r}")
    for value in args.spacing_factor:
        if not (math.isfinite(value) and value > 0.0):
            parser.error(f"a spacing factor must be positive and finite, got {value!r}")
    smallest_ratio = min(args.ratios)
    for bound in args.worst_up_to:
        if bound < smallest_ratio:
            parser.error(
                f"argument --worst-up-to: {bound} is below every --ratios value "
                f"(the smallest is {smallest_ratio}), so its summary would cover no ratio"
            )
    _check_out(parser, args.out)

    rows, skipped = run(args.cases, args.ratios, args.spacing_factor)
    if not rows:
        for line in skipped:
            print(f"- {line}", file=sys.stderr)
        print(
            "error: no case was measured (every case was skipped); no results written",
            file=sys.stderr,
        )
        return 1
    notes = ratio_notes(rows)
    summaries = [s for bound in args.worst_up_to for s in summarize(rows, bound)]
    meta: dict[str, Any] = {
        "commit": _git_commit(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "processor": platform.processor(),
        "default_relative_linear_deflection": DEFAULT_RELATIVE_LINEAR_DEFLECTION,
        "default_angular_deflection_rad": DEFAULT_ANGULAR_DEFLECTION_RAD,
        "reference_ratio": REFERENCE_RATIO,
        "spacing_factors": args.spacing_factor,
        "skipped": skipped,
        "notes": notes,
    }
    if args.out is not None:
        results = {
            "meta": meta,
            "rows": [asdict(r) for r in rows],
            "summary": [asdict(s) for s in summaries],
        }
        args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    if args.markdown:
        parts = [render_markdown(rows)]
        if summaries:
            parts.append(render_summary_markdown(summaries))
        if skipped or notes:
            parts.append("\n".join(f"- {line}" for line in [*skipped, *notes]))
        print("\n\n".join(parts))
    else:
        print(json.dumps(meta, indent=2))
        for r in rows:
            print(json.dumps(asdict(r)))
        for s in summaries:
            print(json.dumps(asdict(s)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
