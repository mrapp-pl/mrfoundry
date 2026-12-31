"""``mrf fill``: the order in which the casting of a project fills, an approximate preview.

Usage::

    mrf fill <project.mrcast> --flow-cm3-per-s Q --ingate-mm X Y Z [--ingate-mm X Y Z ...]
             [--ingate-area-cm2 A ...] [--gravity-m-per-s2 G]
             [--spacing-mm X] [--thinnest-wall-mm T] [--results <results.h5>]
             [-o <field.vti>] [--force]

It runs :func:`mrfoundry.workflow.preview_filling` for the casting model and the mold top of the
project. The method and its limits are in :mod:`mrfoundry.analysis.fill_order`. The command prints
the ingates on the grid and the places that fill last, each with the part of the metal that is
poured by then. It prints no ingate velocity and no filling time, because both only repeat the given
flow. ``--results`` writes the results file (``docs/filling-results-format.md``), which holds
everything. ``-o`` writes the fill time of every voxel for ParaView
(:mod:`mrfoundry.app.fill_export`).

``--ingate-area-cm2`` is given once for every ``--ingate-mm``, in the same order, or not at all.
Nothing is stored in the project. The result goes to stdout and the warnings to stderr. Exit codes:
0 success (warnings allowed), 1 error, 2 invalid command line. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import (
    _cell_limit_text,
    add_grid_options,
    analysis_threads,
    print_progress,
)
from mrfoundry.app.cli_args import EXIT_OK, EXIT_USAGE, finite_length, require_output_folder
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.position_text import format_position_mm
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.wall_text import format_length_mm
from mrfoundry.core.units import cm2_to_m2, cm3_to_m3, format_significant, m3_to_cm3, mm_to_m
from mrfoundry.project import load_project

if TYPE_CHECKING:
    # Imported in the functions that use them: they load NumPy, trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.workflow import FillPreview

__all__ = ["add_fill_parser", "fill_lines", "run_fill"]

MAX_PLACES: Final = 10
"""Last places that are printed; the number of the others is said."""


def add_fill_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``fill`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "fill",
        help="preview the order in which the casting fills, approximate (nothing is stored)",
        description=(
            "Preview the order in which the casting model of the project fills: level pools that "
            "spill over their rims, without inertia. The result is approximate and was not "
            "compared with measured castings. The mold top is that of the project. The project "
            "file is not changed."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file (not changed)")
    parser.add_argument(
        "--flow-cm3-per-s",
        required=True,
        type=_positive,
        metavar="Q",
        help="volume flow of all ingates together, in cm3/s; the largest one if it changes",
    )
    parser.add_argument(
        "--ingate-mm",
        required=True,
        action="append",
        nargs=3,
        type=finite_length,
        metavar=("X", "Y", "Z"),
        help=(
            "lowest point where an ingate meets the casting, in mm in model coordinates; once per "
            "ingate"
        ),
    )
    parser.add_argument(
        "--ingate-area-cm2",
        action="append",
        type=_positive,
        metavar="A",
        help=(
            "area of an ingate in cm2; once for every --ingate-mm, in the same order. The areas "
            "divide the flow, which is equal without them, and are needed for the check of the "
            "ingate velocity"
        ),
    )
    parser.add_argument(
        "--gravity-m-per-s2",
        type=_positive,
        metavar="G",
        help="gravitational acceleration in m/s2, only for the check of the ingate velocity",
    )
    add_grid_options(parser)
    parser.add_argument(
        "-o", "--output", metavar="PATH", help="also write the fill times as a ParaView .vti file"
    )
    parser.add_argument(
        "--results", metavar="PATH", help="also write the results file (HDF5, .h5 or .hdf5)"
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite the .vti and the results file if they exist"
    )
    parser.set_defaults(handler=run_fill)


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def run_fill(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf fill``; errors are raised as the exceptions ``cli.main`` reports."""
    points: list[list[float]] = args.ingate_mm
    areas: list[float] | None = args.ingate_area_cm2
    output = None if args.output is None else Path(args.output)
    results = None if args.results is None else Path(args.results)
    if areas is not None and len(areas) != len(points):
        print(
            f"error: {len(areas)} --ingate-area-cm2 for {len(points)} --ingate-mm: give one for "
            "every ingate or none",
            file=err,
        )
        return EXIT_USAGE
    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there).
    project = Path(args.project)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    if output is not None:
        _require_replaceable("fill times", output, (".vti",), overwrite=args.force)
    if results is not None:
        _require_replaceable("results", results, (".h5", ".hdf5"), overwrite=args.force)
        _require_h5py()
    loaded = load_project(project)
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model")
    if reference.mold_orientation is None:
        raise ValueError(
            "the project has no mold top, which says what is up: set it with "
            f"mrf set-mold {project} --top AXIS"
        )

    from mrfoundry.analysis.fill_order import FillIngate
    from mrfoundry.app.model_readers import build_reader_registry, close_idle_step_readers
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import import_casting_model_from_project, preview_filling

    print_progress("reading the casting model of the project...", err)
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    close_idle_step_readers()
    for import_warning in imported.warnings:
        print(f"warning: {import_warning.message}", file=err)
    print_progress("calculating the order of filling...", err)
    spacing_mm: float | None = args.spacing_mm
    wall_mm: float | None = args.thinnest_wall_mm
    try:
        preview = preview_filling(
            imported.mesh,
            reference.mold_orientation.up,
            cm3_to_m3(args.flow_cm3_per_s),
            [
                FillIngate(
                    (mm_to_m(x), mm_to_m(y), mm_to_m(z)),
                    None if areas is None else cm2_to_m2(areas[i]),
                )
                for i, (x, y, z) in enumerate(points)
            ],
            gravity_m_per_s2=args.gravity_m_per_s2,
            spacing_m=None if spacing_mm is None else mm_to_m(spacing_mm),
            thinnest_wall_m=None if wall_mm is None else mm_to_m(wall_mm),
            parallel=analysis_threads(),
        )
    except CellLimitError as exc:
        raise ValueError(_cell_limit_text(exc, spacing_given=spacing_mm is not None)) from exc
    for line in fill_lines(preview):
        print(line, file=out)
    for warning in preview.warnings:
        print(f"warning: {warning.message}", file=err)
    if output is not None:
        from mrfoundry.app.fill_export import write_fill_order_vti

        print_progress("writing the fill times...", err)
        try:
            write_fill_order_vti(preview.order, output)
        except OSError as exc:
            raise OSError(
                f"cannot write the fill times to {output}: {exc.strerror or exc}"
            ) from exc
        print(f"fill times: {output}", file=out)
    if results is not None:
        from mrfoundry.app.report_export import write_report_bytes
        from mrfoundry.workflow import fill_results_bytes

        print_progress("writing the results file...", err)
        content = fill_results_bytes(preview, model_sha256=imported.sha256)
        try:
            write_report_bytes(results, content, error_prefix="")
        except OSError as exc:
            raise OSError(f"cannot write the results to {results}: {exc.strerror or exc}") from exc
        print(f"results: {results}", file=out)
    return EXIT_OK


def _require_h5py() -> None:
    """Stop before the calculation when its result could not be written."""
    from mrfoundry.workflow import filling_file

    try:
        filling_file.require_h5py()
    except ImportError as exc:
        raise ValueError(
            "this installation cannot write a results file, because it has no h5py; leave out "
            "--results"
        ) from exc


def fill_lines(preview: FillPreview) -> list[str]:
    """The printed lines of a preview, without its warnings (only counted)."""
    from mrfoundry.analysis.fill_order import FILL_ORDER_METHOD, FILL_ORDER_VERSION

    order, grid = preview.order, preview.order.grid

    def position(point_m: tuple[float, float, float]) -> str:
        texts = [format_position_mm(p, h) for p, h in zip(point_m, grid.spacing_m, strict=True)]
        return f"({', '.join(texts)}) mm"

    lines = [
        "result: order of filling, preview (approximate)",
        f"model: {FILL_ORDER_METHOD} v{FILL_ORDER_VERSION}, not compared with measured castings; "
        "no inertia, no friction, no air",
        "stored: nothing is stored in the project",
        f"grid: {' x '.join(str(n) for n in grid.shape)} voxels",
        f"spacing: {' x '.join(format_length_mm(h) for h in grid.spacing_m)} mm",
    ]
    for number, ingate in enumerate(order.ingates, start=1):
        lines.append(
            f"ingate {number}: {position(ingate.center_m)}, "
            f"{format_length_mm(ingate.distance_m)} mm from the given point, "
            f"{ingate.flow_share * 100.0:.1f} % of the flow"
        )
    lines.append(
        f"last to fill: {len(order.last_places)} place(s) with the last "
        f"{order.last_places_share * 100.0:.1f} % of the metal"
    )
    for number, place in enumerate(order.last_places[:MAX_PLACES], start=1):
        lines.append(
            f"  {number}: {position(place.point_m)}, "
            f"{format_significant(m3_to_cm3(place.volume_m3), 3)} cm3, "
            f"reached after {place.poured_share * 100.0:.1f} % of the metal"
        )
    if len(order.last_places) > MAX_PLACES:
        lines.append(f"  and {len(order.last_places) - MAX_PLACES} more")
    lines.append(f"warnings: {len(preview.warnings)}")
    return lines


def _require_replaceable(
    kind: str, output: Path, suffixes: tuple[str, ...], *, overwrite: bool
) -> None:
    """Refuse another suffix, a project file or a link to one, and an existing file."""
    require_output_folder(output)
    # The name itself and, for a link, the file that would be written.
    names = (output, Path(os.path.realpath(output)))
    if any(file_suffix(name).lower() not in suffixes for name in names):
        raise ValueError(
            f"the file of the {kind} must end in {' or '.join(suffixes)}, and so must the target "
            f"of a link: {output}"
        )
    # Before the check for an existing file, whose message suggests --force.
    if writes_to_project_name(output):
        raise ValueError(f"the file of the {kind} is a link to a project file: {output}")
    if path_exists(output) and not overwrite:
        raise FileExistsError(f"file of the {kind} already exists: {output} (use --force)")
