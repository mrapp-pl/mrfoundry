"""``mrf analyze`` and ``mrf run``: the distance-field analysis of a project.

Usage::

    mrf analyze <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
    mrf run <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]

Both commands run :func:`mrfoundry.workflow.run_distance_analysis` with the same options and
differ only in their output; the module docstring of :mod:`mrfoundry.app.cli` describes them.
While they work, they name each stage on stderr when stderr is a terminal
(:func:`print_progress`).
This module also prints a stored analysis record (:func:`_print_analysis`), which ``mrf info``
uses for every analysis of a project. Exit codes as for the other commands: 0 success
(warnings allowed), 1 error, 2 invalid command line. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import contextlib
import os
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_args import EXIT_OK, positive_length
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.app.separate_bodies_text import separate_bodies_line
from mrfoundry.app.time_text import format_seconds, total_time_s
from mrfoundry.core.units import format_significant, mm_to_m
from mrfoundry.project import AnalysisRecord

if TYPE_CHECKING:
    # The modules of the analysis are imported in the functions that use them: they load
    # trimesh and SciPy, which ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.analysis.distance_analysis import DistanceAnalysis
    from mrfoundry.core.validity import RuleWarning
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.mesh import VoxelGrid
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.mesh.volume_attribution import VolumeFallback

__all__ = [
    "add_analysis_parsers",
    "add_grid_options",
    "analysis_threads",
    "positive_length",
    "print_progress",
    "volume_method_text",
]

# By the value of the VolumeFallback, whose module this one does not import at the top.
_COUNT_REASONS: Final = {
    "undetermined_cells": "overlapping bodies or voids have surfaces in the same voxel",
    "count_out_of_range": "a body encloses part of the space twice or inside out",
    "open_surface": "the surface is not closed, or bodies cannot be told apart",
    "unknown_orientation": "the triangles are not consistently oriented",
    "other_solid": "the surface mesh is not the one of the voxel grid",
}
"""Why a volume was counted, in the ``modulus volume:`` line; the warning says what to do."""


def add_analysis_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``analyze`` and ``run`` on the subparsers of the ``mrf`` parser."""
    analyze = commands.add_parser(
        "analyze",
        help="run the distance-field analysis and store it in the project",
        description=(
            "Generate the voxel grid of the project's casting model, compute the distance "
            "field and the thinnest-wall check, and store the analysis provenance (and the "
            "distance field) in the project."
        ),
    )
    _add_analysis_options(analyze)
    analyze.set_defaults(handler=_analyze)

    run = commands.add_parser(
        "run",
        help="run the project's whole pipeline and store the results in the project",
        description=(
            "Run the pipeline of the project: every step available today (the "
            "distance-field analysis, the one 'mrf analyze' runs), store the results in the "
            "project and print a short summary. Exit code 0: every step finished (warnings "
            "allowed); 1: an error; 2: invalid command line."
        ),
    )
    _add_analysis_options(run)
    run.set_defaults(handler=_run)


def analysis_threads() -> int:
    """Threads for the distance-field analysis: the CPUs this process may run on.

    ``os.process_cpu_count()`` honors ``PYTHON_CPU_COUNT`` everywhere and, where the platform
    reports it (Linux), the CPU affinity set by ``taskset``, a cpuset or a batch scheduler;
    on Windows and macOS it equals ``os.cpu_count()``, every logical processor of the machine.
    A CPU quota (``docker --cpus``) is not an affinity and is not seen. The window's analysis
    jobs (:mod:`mrfoundry.app.analysis_worker`) use this too.
    """
    return os.process_cpu_count() or 1


def _add_analysis_options(parser: argparse.ArgumentParser) -> None:
    """Add the project argument and the options shared by ``analyze`` and ``run``."""
    parser.add_argument("project", help="the .mrcast project file (updated in place)")
    add_grid_options(parser)
    parser.add_argument(
        "--no-field",
        action="store_true",
        help="store only the provenance, not the distance field",
    )


def add_grid_options(parser: argparse.ArgumentParser) -> None:
    """Add the voxel grid options shared by ``analyze``, ``run`` and ``mesh``."""
    parser.add_argument(
        "--spacing-mm",
        type=positive_length,
        metavar="X",
        help=(
            "largest voxel edge length in mm, fitted to the model per axis "
            "(default: chosen from the thinnest wall, and finer for the hot spots)"
        ),
    )
    parser.add_argument(
        "--thinnest-wall-mm",
        type=positive_length,
        metavar="T",
        help=(
            "thickness of the thinnest relevant wall in mm, used as given instead of the "
            "estimate (for the spacing, unless --spacing-mm is given, and for the check)"
        ),
    )


def print_progress(message: str, err: TextIO | None, *, end: str = "\n") -> None:
    """Print ``message`` on stderr at once, if stderr is a terminal.

    Logs and scripts that capture stderr get no progress lines. The terminal is checked for
    every line, because it can go away during a long run. A line that cannot be written is
    dropped: unlike a warning, it carries no result, so it does not stop the command.
    ``err`` is ``None`` when ``mrf`` runs without a console (``pythonw``). ``end`` is that of
    :func:`print`.
    """
    if err is None:
        return
    try:
        if err.isatty():
            print(message, end=end, file=err, flush=True)
    except (OSError, ValueError):  # a closed or broken stderr
        with contextlib.suppress(OSError, ValueError):  # no file descriptor: nothing to drop
            _drop_unwritten(err)


def _drop_unwritten(stream: TextIO) -> None:
    """Empty the buffer of ``stream`` after a failed write; the stream itself is unchanged.

    Python flushes stderr again at shutdown. A line left in the buffer would fail once more
    there and turn the exit code of a finished command into 120. The buffer is flushed to the
    null device, and then the file descriptor is put back, so a later warning that cannot be
    written is still an error.
    """
    fd = stream.fileno()
    saved = os.dup(fd)
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, fd)
        finally:
            os.close(devnull)
        stream.flush()
    finally:
        os.dup2(saved, fd)
        os.close(saved)


def _stage_text(stage: str) -> str:
    """The progress line of an analysis stage (a workflow ``STAGE_*`` key)."""
    from mrfoundry.workflow import distance_analysis as stages

    texts = {
        stages.STAGE_MODEL_IMPORT: "reading the casting model of the project...",
        stages.STAGE_GRID_GENERATION: "generating the voxel grid...",
        stages.STAGE_FINER_GRID: "generating a finer voxel grid for the hot spots...",
        stages.STAGE_DISTANCE_FIELD: "computing the distance field...",
        stages.STAGE_MODULUS: "computing the solidification modulus...",
        stages.STAGE_RESULTS_FILE: "saving the results in the project...",
    }
    # A stage added to the workflow later is still named, by its key.
    return texts.get(stage, f"{stage.replace('_', ' ')}...")


def _run_analysis_step(
    args: argparse.Namespace, err: TextIO | None
) -> tuple[Path, AnalysisRecord, DistanceAnalysis | None]:
    """Run the distance-field analysis on ``args.project`` and store it in the project.

    Each stage is named on ``err`` when it starts (:func:`print_progress`). The analysis with its
    grid comes back too, for the lines that are printed but not stored.
    """
    from mrfoundry.app.model_readers import build_reader_registry, close_idle_step_readers
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import STAGE_MODEL_IMPORT, run_distance_analysis

    def report_stage(stage: str) -> None:
        if stage != STAGE_MODEL_IMPORT:
            # The model is read, and the command reads no other: free the memory of the reader.
            close_idle_step_readers()
        print_progress(_stage_text(stage), err)

    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there), as in cli_hot_spots.run_hot_spots.
    project = Path(args.project)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    spacing_mm: float | None = args.spacing_mm
    wall_mm: float | None = args.thinnest_wall_mm
    try:
        run = run_distance_analysis(
            project,
            None if spacing_mm is None else mm_to_m(spacing_mm),
            store_field=not args.no_field,
            registry=build_reader_registry(),
            thinnest_wall_m=None if wall_mm is None else mm_to_m(wall_mm),
            parallel=analysis_threads(),
            report_stage=report_stage,
        )
    except CellLimitError as exc:
        raise ValueError(_cell_limit_text(exc, spacing_given=spacing_mm is not None)) from exc
    return project, run.record, run.analysis


def _cell_limit_text(error: CellLimitError, *, spacing_given: bool) -> str:
    """The cell-limit error with a hint for the command line.

    The grid generator's text ends in a hint about its ``max_cells`` argument, which
    ``mrf analyze``, ``mrf run`` and ``mrf mesh`` do not have; only the part before it is kept.
    """
    reason = str(error).split(";", 1)[0]
    if spacing_given:
        return f"{reason}; use a coarser --spacing-mm"
    return f"{reason}; try giving the voxel spacing with --spacing-mm"


def _run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.workflow import ANALYSIS_STEP_NAME

    project, record, analysis = _run_analysis_step(args, err)
    print(f"pipeline: {ANALYSIS_STEP_NAME}", file=out)
    print(f"ran {project}", file=out)
    _print_analysis(record, out, "")
    print(f"total time: {format_seconds(total_time_s(record.timings_s.values()))} s", file=out)
    _print_analysis_notes(record, err, args, None if analysis is None else analysis.grid)
    return EXIT_OK


def _analyze(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    project, record, analysis = _run_analysis_step(args, err)
    print(f"analyzed {project}", file=out)
    _print_analysis(record, out, "")
    if analysis is not None and analysis.field.surface_mesh is not None:
        codes = {warning.code for warning in record.warnings}
        bodies = separate_bodies_line(analysis.field.surface_mesh, codes)
        if bodies is not None:
            print(bodies, file=out)
        for line in _flat_walls_lines(
            analysis.grid, analysis.field.surface_mesh, analysis.warnings
        ):
            print(line, file=out)
    timings = ", ".join(
        f"{stage} {format_seconds(seconds)} s" for stage, seconds in record.timings_s.items()
    )
    print(f"timings: {timings}", file=out)
    print(f"total time: {format_seconds(total_time_s(record.timings_s.values()))} s", file=out)
    _print_analysis_notes(record, err, args, None if analysis is None else analysis.grid)
    return EXIT_OK


def _flat_walls_lines(
    grid: VoxelGrid, surface_mesh: SurfaceMesh, warnings: Iterable[RuleWarning]
) -> list[str]:
    """The thickness of the flat walls on the grid (:mod:`mrfoundry.app.flat_walls_text`).

    A number and no warning; only the proposal has a limit. The first line says how much of the
    surface it covers, so that a model with curved or oblique walls is not taken for an exact one. A
    second line names the walls that the grid misses, when there are any. The desktop app shows the
    same figures.
    """
    from mrfoundry.app.flat_walls_text import FlatWallText, flat_walls_text

    def place_text(wall: FlatWallText) -> str:
        return f"from {wall.axis} = {wall.start_mm} to {wall.end_mm} mm"

    title = "flat walls along the grid axes"
    walls = flat_walls_text(grid, surface_mesh, warnings)
    lines = []
    if walls.share_percent is None:
        lines.append(f"{title}: none found, so no thickness error is stated")
    elif (worst := walls.worst) is None:
        lines.append(
            f"{title}: no thickness error on the grid; these walls make up about "
            f"{walls.share_percent} % of the surface"
        )
    else:
        line = (
            f"{title}: largest thickness error {worst.error_percent} %: the wall "
            f"{place_text(worst.wall)} is too {'thin' if worst.too_thin else 'thick'} on the grid "
            f"({worst.wall.thickness_mm} mm thick, {worst.grid_thickness_mm} mm on the grid = "
            f"{worst.voxels} voxel{'' if worst.voxels == 1 else 's'}, area "
            f"{worst.wall.area_cm2} cm2); these walls "
            f"make up about {walls.share_percent} % of the surface"
        )
        if (better := walls.better) is not None:
            left = (
                "no error"
                if better.error_percent is None
                else f"at most {better.error_percent} % error"
            )
            line += (
                f"; --spacing-mm {better.spacing_mm} would leave {left} on them, "
                f"with {better.cell_factor} times as many voxels"
            )
        lines.append(line)
    if (missing := walls.largest_missing) is not None:
        lines.append(
            f"flat walls missing on the grid: {walls.missing_count}, the one with the largest area "
            f"{place_text(missing)} ({missing.thickness_mm} mm thick, area {missing.area_cm2} cm2)"
        )
    return lines


def _spacing_given(args: argparse.Namespace | None) -> bool:
    """Whether the command line sets the grid with ``--spacing-mm``."""
    return args is not None and args.spacing_mm is not None


def _wall_no_help(args: argparse.Namespace | None) -> str:
    """The remark of a hint about a gap that a thinnest wall does not help, or an empty text.

    Without ``--spacing-mm`` a thin enough wall makes the grid finer, so it can open or close a gap.
    """
    return " (the thinnest wall does not change this)" if _spacing_given(args) else ""


def _print_analysis_notes(
    record: AnalysisRecord,
    err: TextIO,
    args: argparse.Namespace | None = None,
    grid: VoxelGrid | None = None,
) -> None:
    """Print the warnings of an analysis and the hint that names the options to use.

    ``args`` is the command line, ``None`` for one without grid options. With ``--spacing-mm``
    the grid comes from that value alone, so a thinnest wall helps only instead of it. The
    exception is a section next to a thicker one, or a narrow place, that has enough voxels: a finer
    spacing often does not remove that warning, and its thickness does next to ``--spacing-mm``.
    Without ``--spacing-mm`` neither needs a hint: the thickness would change the grid,
    which the warning calls fine enough. For the same reason the hints about a closed gap say only
    with ``--spacing-mm`` that the thinnest wall does not change it.

    ``grid`` is the grid of the analysis. With it, no hint advises a voxel spacing for a gap between
    bodies that the cell limit would refuse (:mod:`mrfoundry.app.near_bodies_advice`).
    """
    from mrfoundry.app.near_bodies_advice import gap_spacing_exceeds_cell_limit
    from mrfoundry.app.wall_text import UNRESOLVED_SOLID_QUANTITIES
    from mrfoundry.mesh.fill_check import (
        FINER_NOT_POSSIBLE,
        SURFACE_ORIENTATION_QUANTITY,
        THIN_SECTION_QUANTITY,
        UNRESOLVED_GAP_QUANTITY,
    )
    from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY, WALL_ESTIMATE_QUANTITY
    from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY, PLACE_RESOLVED
    from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
    from mrfoundry.mesh.resolution import (
        HIDDEN_SECTION_QUANTITY,
        SECTION_RESOLVED,
        VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
    )

    # Warnings about an unreliable thinnest-wall estimate, answered by the hint.
    estimate_quantities = {
        WALL_ESTIMATE_QUANTITY,
        HIDDEN_SECTION_QUANTITY,
        NARROW_PLACE_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
    }
    # Warnings that a finer spacing answers; some of them come without a hint of their own.
    coarse_grid_quantities = {
        WALL_ESTIMATE_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
        VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
        THIN_SECTION_QUANTITY,
    }
    finer_spacing_or_wall_instead = (
        "give a finer voxel spacing with --spacing-mm, or replace --spacing-mm with the "
        "thinnest wall in --thinnest-wall-mm"
    )

    for warning in record.warnings:
        print(f"warning: {warning.message}", file=err)
    quantities = {w.quantity for w in record.warnings}
    at_cell_limit = CELL_LIMIT_QUANTITY in quantities
    if SURFACE_ORIENTATION_QUANTITY in quantities:
        print(
            "hint: repair the orientation of the triangles in CAD first; no voxel spacing fills "
            "the overlap of bodies without it",
            file=err,
        )
    elif UNRESOLVED_GAP_QUANTITY in quantities:
        remedy = (
            f"{FINER_NOT_POSSIBLE} for this model"
            if at_cell_limit
            else f"if it is real, give a finer voxel spacing with --spacing-mm{_wall_no_help(args)}"
        )
        print(
            f"hint: a gap narrower than a voxel is closed on the voxel grid; {remedy}; if "
            "separate bodies touch there, join them in the CAD program",
            file=err,
        )
    elif quantities & UNRESOLVED_SOLID_QUANTITIES:
        spacing_given = _spacing_given(args)
        wall_given = record.thinnest_wall_source == "given"
        if at_cell_limit:
            remedy = f"{FINER_NOT_POSSIBLE} for this model"
        elif spacing_given and wall_given:
            remedy = "give a finer voxel spacing with --spacing-mm"
        elif spacing_given:
            remedy = finer_spacing_or_wall_instead
        elif wall_given:
            remedy = (
                "give a finer voxel spacing with --spacing-mm or a smaller thinnest wall with "
                "--thinnest-wall-mm"
            )
        else:
            remedy = (
                "give a finer voxel spacing with --spacing-mm or the thinnest wall with "
                "--thinnest-wall-mm"
            )
        print(f"hint: part of the solid is missing from the voxel grid; {remedy}", file=err)
    elif (
        NEAR_BODIES_QUANTITY in quantities
        and record.thinnest_wall_source == "estimated"
        and record.thinnest_wall_m is None
    ):
        if grid is not None and any(
            gap_spacing_exceeds_cell_limit(warning.message, grid)
            for warning in record.warnings
            if warning.quantity == NEAR_BODIES_QUANTITY
        ):
            otherwise = (
                "if the gap is meant, no voxel spacing within the cell limit is sure to keep the "
                "bodies apart: close the gap, or accept that the grid joins the bodies"
            )
        elif at_cell_limit:
            otherwise = f"{FINER_NOT_POSSIBLE} for this model"
        else:
            otherwise = (
                "otherwise give a voxel spacing smaller than the narrowest gap with "
                f"--spacing-mm{_wall_no_help(args)}"
            )
        print(
            "hint: separate bodies nearly touch; if they belong together, close the gap and merge "
            f"them in CAD; {otherwise}",
            file=err,
        )
    elif record.thinnest_wall_source == "estimated" and quantities & estimate_quantities:
        doubts = quantities & (estimate_quantities | coarse_grid_quantities)
        if not _spacing_given(args):
            # These two ask for nothing, so the hint is about the others, if there are any.
            doubts &= {
                w.quantity
                for w in record.warnings
                if not w.message.endswith((SECTION_RESOLVED, PLACE_RESOLVED))
            }
            if not doubts:
                return
        if at_cell_limit:
            remedy = (
                f"{FINER_NOT_POSSIBLE} for this model; if you know its thinnest wall, give it "
                "with --thinnest-wall-mm"
            )
        elif not _spacing_given(args) and doubts == {NARROW_PLACE_QUANTITY}:
            # A finer spacing often leaves the estimate as it is; the thickness sets the spacing.
            remedy = "if that place matters, give its thickness with --thinnest-wall-mm"
        elif not _spacing_given(args):
            remedy = (
                "give the thinnest wall with --thinnest-wall-mm or the voxel spacing with "
                "--spacing-mm"
            )
        elif not doubts & coarse_grid_quantities and not any(
            w.quantity == NARROW_PLACE_QUANTITY and not w.message.endswith(PLACE_RESOLVED)
            for w in record.warnings
        ):
            # Only a section, or a place that has enough voxels of the given spacing across it.
            remedy = (
                "if the thinner section or place matters, keep --spacing-mm and add its "
                "thickness with --thinnest-wall-mm"
            )
        else:
            remedy = finer_spacing_or_wall_instead
        print(f"hint: {remedy}", file=err)


def _print_analysis(record: AnalysisRecord, out: TextIO, indent: str) -> None:
    from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
    from mrfoundry.app.analysis_version_text import (
        GRID_CHECKS_NOTE,
        lacks_grid_checks,
        newer_analysis_version,
        outdated_analysis_version,
        predates_triangle_repair,
    )
    from mrfoundry.app.modulus_text import (
        comparison_mm,
        current_modulus_version,
        newer_modulus_version,
        outdated_modulus_version,
    )
    from mrfoundry.app.wall_text import (
        format_length_mm,
        voxels_across_significant_text,
        wall_hidden_by_near_bodies,
        wall_not_determined,
    )

    print(f"{indent}analysis: {record.name} v{record.version}", file=out)
    stored_analysis = outdated_analysis_version(record)
    if stored_analysis is not None:
        print(
            f"{indent}analysis note: computed with an older distance analysis (v{stored_analysis}, "
            f"current v{ANALYSIS_VERSION}); run the analysis again (mrf analyze)",
            file=out,
        )
    if predates_triangle_repair(record):
        print(
            f"{indent}analysis note: stored before the program turned triangles that face the "
            "wrong way at import; the modulus, the hot spots and the necks can be wrong; run the "
            "analysis again (mrf analyze)",
            file=out,
        )
    newer_analysis = newer_analysis_version(record)
    if newer_analysis is not None:
        print(
            f"{indent}analysis note: computed with a newer version of mrFOUNDRY (distance analysis "
            f"v{newer_analysis}, this program v{ANALYSIS_VERSION}); update mrFOUNDRY",
            file=out,
        )
    # The note about an older modulus method below asks for a new analysis, too.
    if lacks_grid_checks(record) and outdated_modulus_version(record.modulus) is None:
        print(
            f"{indent}analysis note: {GRID_CHECKS_NOTE}; run the analysis again (mrf analyze)",
            file=out,
        )
    print(f"{indent}created: {record.created_at.isoformat()}", file=out)
    print(f"{indent}grid: {_grid_shape(record)} voxels", file=out)
    # One number when the three edges print the same, otherwise the three joined by " x ".
    # The decision is made on the printed texts, as the field panel and mrf hot-spots do:
    # the stored spacing is rounded to float32 per axis, so the edges of a cubic voxel can
    # differ in the last bits.
    edges = [format_length_mm(h) for h in record.spacing_m]
    spacing = edges[0] if len(set(edges)) == 1 else " x ".join(edges)
    print(f"{indent}spacing: {spacing} mm", file=out)
    if record.first_grid_spacing_m is not None:
        print(
            f"{indent}finer grid: the hot spots were unclear on the first grid, with voxels of "
            f"{format_length_mm(record.first_grid_spacing_m)} mm",
            file=out,
        )
    if wall_not_determined(record.thinnest_wall_m, record.thinnest_wall_source, record.warnings):
        reason = (
            "separate bodies nearly touch"
            if wall_hidden_by_near_bodies(record.warnings)
            else "part of the solid is not resolved"
        )
        print(f"{indent}thinnest wall: not determined ({reason})", file=out)
    elif record.thinnest_wall_m is None:
        print(f"{indent}thinnest wall: not found", file=out)
    else:
        voxels = record.voxels_across_thinnest_wall
        across = ""
        if voxels is not None:
            count = voxels_across_significant_text(
                voxels, record.min_voxels_across_wall, record.warnings
            )
            across = f", {count} voxels across"
        print(
            f"{indent}thinnest wall: {_wall_text(record)} "
            f"({record.thinnest_wall_source}{_settled_text(record)}{across}; "
            f"at least {format_significant(record.min_voxels_across_wall)} needed)",
            file=out,
        )
    sampled = (
        ""
        if record.sampled_max_distance_m is None
        else f" (at a voxel center: {format_length_mm(record.sampled_max_distance_m)} mm)"
    )
    print(f"{indent}max distance: {format_length_mm(record.max_distance_m)} mm{sampled}", file=out)
    print(f"{indent}modulus: {_modulus_text(record)}", file=out)
    stored_version = outdated_modulus_version(record.modulus)
    if stored_version is not None:
        print(
            f"{indent}modulus note: computed with an older modulus method (v{stored_version}, "
            f"current v{current_modulus_version()}); run the analysis again (mrf analyze)",
            file=out,
        )
    newer_modulus = newer_modulus_version(record.modulus)
    if newer_modulus is not None:
        print(
            f"{indent}modulus note: computed with a newer version of mrFOUNDRY (modulus method "
            f"v{newer_modulus}, this program v{current_modulus_version()}); update mrFOUNDRY",
            file=out,
        )
    _print_modulus_volume(record, out, indent)
    comparison = ", ".join(
        f"r/{k} = {value} mm ({shape})" for shape, k, value in comparison_mm(record.max_distance_m)
    )
    print(
        f"{indent}shape-factor comparison, r = max distance (not the modulus): {comparison}",
        file=out,
    )
    print(f"{indent}warnings: {len(record.warnings)}", file=out)
    print(f"{indent}results file: {record.results_file or 'none'}", file=out)


def _modulus_text(record: AnalysisRecord) -> str:
    """``"7.143 mm (V = 200 cm3, A = 280 cm2)"``, or why there is no modulus. With a note
    when V/A counts surface on walls that the grid does not resolve."""
    from mrfoundry.app.modulus_text import modulus_texts

    if record.modulus is None:
        return "not computed (analysis stored before the modulus was added)"
    texts = modulus_texts(record.modulus, warnings=record.warnings)
    parts = f"(V = {texts.volume_cm3} cm3, A = {texts.area_cm2} cm2)"
    if texts.modulus_mm is None:
        return f"undefined {parts}"
    if texts.not_for_riser:
        parts += "; not for a riser, see the warning"
    return f"{texts.modulus_mm} mm {parts}"


def volume_method_text(
    counted: bool, reason: VolumeFallback | None, *, sampled: bool = False
) -> str:
    """How the volume of a modulus was taken, as the ``modulus volume:`` line says it."""
    if not counted and sampled:
        return (
            "from the part of every voxel that is metal, estimated where bodies overlap (see the "
            "warnings)"
        )
    if not counted:
        return "exact, from the part of every voxel that is metal"
    if reason is None:
        return "counted in whole voxels"
    return f"counted in whole voxels ({_COUNT_REASONS[reason.value]})"


def _print_modulus_volume(record: AnalysisRecord, out: TextIO, indent: str) -> None:
    """How the volume was taken and what error the modulus can have from it.

    Nothing without a modulus record or without a voxel in the casting.
    """
    from mrfoundry.app.modulus_text import (
        has_volume,
        modulus_texts,
        volume_count_reason,
        volume_is_counted,
        volume_is_sampled,
    )

    if record.modulus is None or not has_volume(record.modulus):
        return
    counted = volume_is_counted(record.modulus, record.warnings)
    text = volume_method_text(
        counted,
        volume_count_reason(record.warnings),
        sampled=volume_is_sampled(record.warnings),
    )
    print(f"{indent}modulus volume: {text}", file=out)
    texts = modulus_texts(record.modulus, counted=counted, warnings=record.warnings)
    interval = texts.interval
    if interval is not None:
        print(
            f"{indent}modulus interval: {interval.low_mm} mm to {interval.high_mm} mm "
            f"({interval.missing_percent} % of the casting surface has no voxel near it and is "
            f"missing from A)",
            file=out,
        )
    deviation = _deviation_text(record) if counted else None
    if deviation is not None:
        print(f"{indent}modulus voxel volume deviation: {deviation}", file=out)


def _deviation_text(record: AnalysisRecord) -> str | None:
    """``"+20.5 % from the model volume (the modulus carries this error; tolerance 8 %)"``.

    For a volume counted in whole voxels.
    """
    from mrfoundry.app.modulus_text import DEVIATION_LIMIT_PERCENT, modulus_texts

    if record.modulus is None:
        return None
    deviation = modulus_texts(record.modulus).volume_deviation_percent
    if deviation is None:
        return None
    return (
        f"{deviation} % from the model volume (the modulus carries this error; "
        f"tolerance {DEVIATION_LIMIT_PERCENT} %)"
    )


def _wall_text(record: AnalysisRecord) -> str:
    """``"38 mm ± 6 mm"`` for an estimate, ``"40 mm"`` without a stated uncertainty.

    An estimate whose value or uncertainty is too large to be shown in millimeters (a stored
    1e306 m) is shown as the value alone, as a given wall of that size, so ``mrf info``
    prints the rest of the project instead of stopping with an error.
    """
    from mrfoundry.app.wall_text import PLUS_MINUS, format_length_mm, format_with_uncertainty_mm

    assert record.thinnest_wall_m is not None
    uncertainty = record.thinnest_wall_uncertainty_m
    if record.thinnest_wall_source == "estimated" and uncertainty is not None and uncertainty > 0:
        try:
            value, plus_minus = format_with_uncertainty_mm(record.thinnest_wall_m, uncertainty)
        except ValueError:
            pass  # too large for millimeters: fall through to the value alone
        else:
            return f"{value} mm {PLUS_MINUS} {plus_minus} mm"
    return f"{format_length_mm(record.thinnest_wall_m)} mm"


def _settled_text(record: AnalysisRecord) -> str:
    """``", settled after N passes"`` or ``", not settled ..."`` for an automatic estimate.

    With the voxels of the pass that gave the wall, when the analyzed grid is finer.
    """
    from mrfoundry.app.wall_text import format_length_mm

    generation = record.grid.get("generation")
    if not isinstance(generation, dict):
        return ""
    stable, passes = generation.get("estimate_stable"), generation.get("estimate_passes")
    passes = passes if isinstance(passes, list) else []
    count = len(passes)
    at = ""
    for one in passes:
        if isinstance(one, dict) and one.get("selected") is True:
            spacing_m = one.get("spacing_m")
            if isinstance(spacing_m, float) and spacing_m > max(record.spacing_m) * (1.0 + 1e-6):
                at = f" on voxels of {format_length_mm(spacing_m)} mm"
    if stable is True:
        return f", settled after {count} grid passes{at}"
    if stable is False:
        return f", NOT settled after {count} grid passes{at}"
    return ""


def _grid_shape(record: AnalysisRecord) -> str:
    shape = record.grid.get("shape")
    if isinstance(shape, list) and all(isinstance(n, int) for n in shape):
        return " x ".join(str(n) for n in shape)
    return "unknown"
