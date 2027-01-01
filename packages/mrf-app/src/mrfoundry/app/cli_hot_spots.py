"""``mrf hot-spots``: hot spots and feeding zones of a stored distance analysis.

Usage::

    mrf hot-spots <project.mrcast> [--analysis N] [--min-prominence-mm X]
                  [--convergence] [--riser-zone N ...]

The command reads the distance field stored in the project (``mrf analyze`` without
``--no-field``), imports the casting model of the project again for the cooling surface and
runs :func:`mrfoundry.workflow.analyze_hot_spots` (ADR 0011, geometric method). It prints the
zones to stdout and the warnings to stderr, like ``mrf analyze``. Nothing is stored in the
project yet: the ``.mrcast`` schema 4 has a place for zones, which no step fills.

Without ``--analysis`` the command takes the last analysis that stored a distance field, also when
an earlier one is current and this one is not: the number of the analysis used never changes without
a word, and the first warning names the current one (issue #2775). When the last analysis of the
project stored no field, a ``note:`` on stderr before the warnings says which one is used.

The first warning says when an older or a newer version of the distance analysis stored the field.
Then come those stored with the chosen analysis (its grid and its import), those of
reading the model now, and those of the hot spot step and of the two checks below, in this
order. A warning with the same text as an earlier one is left out, and so is the stored one on
too few voxels across the thinnest wall when the hot spot step reports the same wall. A stored
import warning is also left out when reading the model now gives one with the same code in other
words: an older version can have stored advice that has been corrected since. For an analysis from
before the import turned triangles, the stored warnings caused by such triangles are left out when
reading the model now turns them: the first warning says what to do instead, and no repair in CAD is
needed (:func:`~mrfoundry.app.analysis_version_text.without_unturned_triangles`). The volumes of
such an analysis are counted in whole voxels because of the triangles, and not because the model is
another one (:func:`~mrfoundry.app.analysis_version_text.with_turned_surface_reason`). An analysis
of the model in another size gets one first warning for this and for its version, and the warnings
that only follow from the size are left out, with the advice of a finer voxel spacing
(:func:`~mrfoundry.app.analysis_version_text.without_other_size_results`). When its grid lies
outside the model, no hot spots can be found, and the error gives the same text. An analysis from
before a check of the voxel grid was added gets a warning that one can be missing, unless one of
these is there (:func:`~mrfoundry.app.analysis_version_text.grid_checks_warnings`). The
``warnings:`` line counts what is printed. The count at the end of a zone line is only about that
zone.

Two checks run only on request, as in the feeding-zone panel of the window. They print to stdout
after the zones and store nothing either:

* ``--convergence`` runs :func:`~mrfoundry.app.feeding_zone_extras_job.run_hot_spot_convergence`:
  the hot spots at the spacing h of the chosen analysis and at h/2, and their comparison. The
  grid at h/2 has about eight times as many voxels, hence the flag. Every match line gives the
  offset and its limit, and a last ``result:`` line gives the verdict of the panel
  (``HotSpotComparison.agrees``; the shift alone does not decide). Where the grids agree but the
  one at h/2 has a warning, it says "not confirmed" (``HotSpotConvergence.is_confirmed``). A
  ``result note:`` line follows when a grid of the check joins separate bodies of the model. A
  ``neck match:`` line gives both radii of a neck, the change of the widest way between its zones
  and its limit. From the size where the window asks, a ``note:`` with the indicative cost goes to
  stderr before the slow run.
  When the grid at h/2 would exceed the cell limit, there is no such note and no check: everything
  found at h is printed and the command then ends with an error (exit code 1). So it does without
  the check for an analysis of the model in another size: the check compares its field with a grid
  of the model.
* ``--riser-zone N`` (repeatable, no default) runs
  :func:`~mrfoundry.app.feeding_zone_extras_job.run_feeding_routes`: the feeding route of every
  other zone to the riser zones and the Heuvers check at its necks. A number that is not a zone
  of the analysis (1 to the number of zones) is an invalid command line: exit code 2, before any
  output.

With both, :func:`~mrfoundry.analysis.feeding_convergence.compare_feeding_routes` finds the routes
at h/2 as well. A ``route match:`` line gives both routes of a zone and their largest deficits, the
``route limit:`` line below it the largest change that is no difference and the true deficits that
each grid allows, an ``unmatched route:`` line a zone that exists on one grid only. The
``route result:`` line is a verdict of its own next to that of the hot spots and necks.

The ``radii:`` line below the zones says how much larger than the printed ``r`` the radius of the
largest inscribed sphere can be because of the voxel grid
(:func:`~mrfoundry.analysis.hot_spots.max_radius_shortfall_m`), or that this is not known.
Every neck line says how much smaller and larger than the printed radius the true one can be
because of the voxel grid (:attr:`~mrfoundry.analysis.hot_spots.ZoneConnection.
neck_radius_uncertainty_m`), or that this is not known.

With a field of a distance analysis before version 5, a ``convergence note:`` line after the
results of the check says that it calculates new fields, and a ``padding note:`` line after the
routes that the padding of the necks can be too small. When the import turns triangles of the model
that it did not turn for the chosen analysis, the check can be about another shape than the zones
printed: a ``result note:`` line after ``result:`` and a ``route result note:`` line after
``route result:`` say not to take the result for them. All these notes are repeated on stderr
after the warnings (:mod:`mrfoundry.app.analysis_version_text`).

Lengths are printed in millimeters, volumes in cm3 and areas in cm2, as ``mrf info`` does.
The numbers come from :mod:`mrfoundry.app.feeding_zone_rows`, the formatter of the desktop
table (four significant digits, no exponent; a position is rounded to at most half the voxel
spacing, which far from the origin takes more digits), so both show the same text; a missing value
is printed as ``-`` (``MISSING_ASCII``: the output stays ASCII for the Windows console code
pages, which have no common em dash). The shape factor ``k`` is a number for comparison only, not
a classification. The ``volumes:`` line says whether the volumes of the zones are exact,
estimated in part or counted in whole voxels, and why. Exit codes as for the
other commands: 0 success (warnings allowed), 1 error, 2 invalid command line. This module does not
import Qt.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, TextIO

from mrfoundry.app.cli_analysis import volume_method_text
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.core.units import mm_to_m
from mrfoundry.project import AnalysisRecord, AnalysisWarning, load_project

if TYPE_CHECKING:
    # Imported in the functions that run the command: they load trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.analysis.edt_field import DistanceField
    from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, NeckCheck
    from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison, RouteComparison
    from mrfoundry.analysis.hot_spot_convergence import (
        HotSpotComparison,
        HotSpotConvergence,
        NeckComparison,
    )
    from mrfoundry.analysis.hot_spots import HotSpotAnalysis, ZoneConnection
    from mrfoundry.app.feeding_zone_rows import ZoneRow
    from mrfoundry.app.hot_spot_cost import HotSpotCost
    from mrfoundry.core.validity import RuleWarning
    from mrfoundry.geometry.surface_mesh import ImportWarning
    from mrfoundry.mesh.errors import CellLimitError

__all__ = [
    "add_analysis_options",
    "add_hot_spots_parser",
    "hot_spot_position_text",
    "run_hot_spots",
    "without_reworded_import",
    "zone_number",
]

_POSITION_SEPARATOR: Final = ", "
"""Joins the three coordinates in the line of a zone (the table cell uses ``"; "``)."""
_IMPORT_QUANTITY: Final = "import"
"""Quantity of the import warnings that a stored analysis carries (``mrfoundry.workflow``)."""


class _HasMessage(Protocol):
    """A warning of any step: stored, of the import or of a rule."""

    @property
    def message(self) -> str: ...


def add_hot_spots_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``hot-spots`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "hot-spots",
        help="list the hot spots and feeding zones of a stored analysis (nothing is stored)",
        description=(
            "Find the hot spots and feeding zones in the distance field stored in the "
            "project and print them with their moduli (geometric method, ADR 0011: "
            "overheated corners, cores and chills are not modeled). The shape factor k is "
            "a number for comparison only. Nothing is written to the project."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file")
    add_analysis_options(parser, default_analysis="the last one that stored a distance field")
    parser.add_argument(
        "--convergence",
        action="store_true",
        help=(
            "also compare the hot spots at the spacing of the analysis (h) with those at h/2 "
            "(about 8 times as many voxels: slower, needs more memory)"
        ),
    )
    parser.add_argument(
        "--riser-zone",
        type=zone_number,
        action="append",
        metavar="N",
        help=(
            "also print the feeding routes and the Heuvers check for a riser at zone N, as "
            "numbered in the zone list; repeat for several risers (no default); with "
            "--convergence, also compare the routes at h and h/2"
        ),
    )
    parser.set_defaults(handler=run_hot_spots)


def add_analysis_options(parser: argparse.ArgumentParser, *, default_analysis: str) -> None:
    """``--analysis`` and ``--min-prominence-mm``, also for ``mrf propose-risers``."""
    parser.add_argument(
        "--analysis",
        type=_analysis_number,
        metavar="N",
        help=(
            f"number of the stored analysis as 'mrf info' lists it (default: {default_analysis})"
        ),
    )
    parser.add_argument(
        "--min-prominence-mm",
        type=_non_negative_length,
        metavar="X",
        help="prominence a maximum needs to be a hot spot, in mm (default: one voxel diagonal)",
    )


def _non_negative_length(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (math.isfinite(value) and value >= 0.0):
        raise argparse.ArgumentTypeError(f"must be 0 or more and finite, got {text!r}")
    return value


def _analysis_number(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, got {text!r}")
    return value


def zone_number(text: str) -> int:
    """A whole number; whether it is a zone of the analysis is checked by the routes job."""
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None


def _no_stage(_stage: str) -> None:
    """Stage reporter of the jobs: the command prints no progress."""


def run_hot_spots(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf hot-spots``; errors are raised as the exceptions ``cli.main`` reports.

    Two errors are printed here and returned as an exit code instead: a riser zone that does
    not exist, and a convergence check over the cell limit, which comes after the results at h.
    """
    from mrfoundry.analysis.modulus import is_volume_sampled
    from mrfoundry.analysis.stored_analysis import (
        with_casting_named,
        with_closed_gaps_of_today,
    )
    from mrfoundry.app.analysis_version_text import (
        CONVERGENCE_NOTE,
        PADDING_NOTE,
        TURNED_CONVERGENCE_NOTE,
        TURNED_SURFACE_REASON,
        advises_padding,
        analyzed_in_another_size,
        grid_checks_warnings,
        lacks_grid_checks,
        measured_to_voxel_centers,
        newer_analysis_version,
        newer_distance_analysis_warnings,
        old_distance_analysis_warnings,
        other_size_warnings,
        surface_turned_since_stored,
        with_current_closed_gaps_advice,
        with_turned_surface_reason,
        without_new_analysis_advice,
        without_other_size_results,
        without_past_import_warnings,
        without_unturned_triangles,
    )
    from mrfoundry.app.feeding_zone_rows import (
        MISSING_ASCII,
        neck_rows,
        without_old_volume_check,
        without_repeated_wall,
        zone_rows,
    )
    from mrfoundry.app.hot_spot_cost import convergence_check_cost
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.app.modulus_text import outdated_modulus_version
    from mrfoundry.app.workflow_status import checked_field_analysis, current_field_analysis
    from mrfoundry.mesh import VolumeFallback
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import (
        analyze_hot_spots,
        import_casting_model_from_project,
        load_distance_field,
    )

    path = Path(args.project)
    if not path_is_file(path):
        raise FileNotFoundError(f"project file not found: {path}")
    loaded = load_project(path)
    number, record = _select_analysis(loaded.project.analyses, args.analysis)
    field = load_distance_field(loaded, record)
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    mesh = imported.mesh
    prominence_mm: float | None = args.min_prominence_mm
    other_size = analyzed_in_another_size(record, imported)
    try:
        result = analyze_hot_spots(
            field, mesh, min_prominence_m=None if prominence_mm is None else mm_to_m(prominence_mm)
        )
    except ValueError as error:
        if other_size is None:
            raise
        # A grid of another size can lie outside the model; the size is the reason to give.
        index = current_field_analysis(loaded, imported)
        reason = other_size_warnings(other_size, record, None if index is None else index + 1)
        raise ValueError(reason[0].message) from error
    if other_size is not None:
        result = without_other_size_results(result)
    riser_zones: list[int] = args.riser_zone or []
    routes: FeedingAnalysis | None = None
    if riser_zones:
        count = len(result.hot_spots.hot_spots)
        for zone in riser_zones:  # range check: before any output and before the slow convergence
            if not 1 <= zone <= count:
                print(
                    f"error: riser zone {zone} is not a zone label of the analysis (1 to {count})",
                    file=err,
                )
                return EXIT_USAGE
        from mrfoundry.app.feeding_zone_extras_job import run_feeding_routes

        routes = run_feeding_routes(result.hot_spots, riser_zones, _no_stage)
    convergence: HotSpotConvergence | None = None
    cell_limit_error: CellLimitError | None = None
    if args.convergence and other_size is None:
        from mrfoundry.app.feeding_zone_extras_job import (
            convergence_cell_limit_error,
            run_hot_spot_convergence,
        )
        from mrfoundry.app.field_analysis import ShownAnalysis

        shown = ShownAnalysis.from_record(record, field)
        # Reported after the results at h, which are complete.
        cell_limit_error = convergence_cell_limit_error(mesh, shown.spacing_m)
        if cell_limit_error is None:
            cost = convergence_check_cost(shown.inside_count, cells_at_h=field.grid.cell_count)
            _print_convergence_cost(cost, err)
            try:
                convergence = run_hot_spot_convergence(
                    shown,
                    mesh,
                    result.requested_min_prominence_m,
                    _no_stage,
                )
            except CellLimitError as exc:
                cell_limit_error = exc

    route_comparison: FeedingRouteComparison | None = None
    if convergence is not None and routes is not None:
        from mrfoundry.analysis.feeding_convergence import compare_feeding_routes

        route_comparison = compare_feeding_routes(routes, convergence.comparison)

    stored = with_casting_named(
        without_unturned_triangles(record.warnings, record, imported.warnings)
    )
    if other_size is not None:
        stored = without_past_import_warnings(stored, imported.warnings)
    stored = with_closed_gaps_of_today(
        stored, record, (w for zone in result.zones for w in zone.warnings)
    )
    turned = surface_turned_since_stored(record, imported)
    old_analysis = old_distance_analysis_warnings(record)
    # The distances of such a field can be measured to another surface.
    other_surface = (
        bool(old_analysis or newer_distance_analysis_warnings(record))
        or turned
        or other_size is not None
    )
    current_number: int | None = None
    found = with_turned_surface_reason(result.warnings) if turned else result.warnings
    grid_checks: tuple[AnalysisWarning, ...] = ()
    if other_size is None and lacks_grid_checks(record):
        if (checked := checked_field_analysis(loaded, imported)) is not None:
            current_number = checked + 1
            found = without_new_analysis_advice(found)
        grid_checks = grid_checks_warnings(record, current_number)
    old_modulus = outdated_modulus_version(record.modulus) is not None
    if (old_analysis or old_modulus or other_size is not None) and (
        index := current_field_analysis(loaded, imported)
    ) is not None:
        stored = with_current_closed_gaps_advice(stored, index + 1)
        if old_analysis or other_size is not None:
            current_number = index + 1
            old_analysis = old_distance_analysis_warnings(record, current_number)
            found = without_new_analysis_advice(found)
        else:  # the command does not use the stored modulus, so there is no notice about it
            found = without_new_analysis_advice(found, index + 1)
    if other_size is not None:
        old_analysis = other_size_warnings(other_size, record, current_number)
    messages = _distinct_messages(
        old_analysis,
        newer_distance_analysis_warnings(record),
        grid_checks,
        without_reworded_import(
            without_repeated_wall(
                without_old_volume_check(stored, record.modulus), result.warnings
            ),
            imported.warnings,
        ),
        imported.warnings,
        found,
        _named_grid_warnings(convergence) if convergence is not None else (),
        routes.warnings if routes is not None else (),
        route_comparison.warnings if route_comparison is not None else (),
    )
    print(f"hot spots of {path} (analysis {number}, geometric method)", file=out)
    print(f"min prominence: {_mm(result.min_prominence_m)} mm", file=out)
    print(f"zones: {len(result.zones)}", file=out)
    spacing_m = result.hot_spots.field.grid.spacing_m
    for row in zone_rows(result.zones, spacing_m, missing=MISSING_ASCII):
        print(_zone_line(row), file=out)
    print(
        f"radii: {_radius_uncertainty(result.hot_spots.field, other_surface=other_surface)}",
        file=out,
    )
    print(f"necks: {len(result.necks)}", file=out)
    for neck, neck_row in zip(
        result.necks, neck_rows(result.necks, missing=MISSING_ASCII), strict=True
    ):
        print(
            f"neck: zones {neck_row.zone_a}-{neck_row.zone_b}, radius {neck_row.neck_radius_mm} mm "
            f"{_uncertainty(neck)}",
            file=out,
        )
    counted = result.volumes.fallback is not None
    volumes = volume_method_text(
        counted,
        result.volumes.fallback,
        sampled=any(map(is_volume_sampled, result.moduli)),
    )
    if turned and result.volumes.fallback is VolumeFallback.OTHER_SOLID:
        volumes = f"{volume_method_text(counted, None)} ({TURNED_SURFACE_REASON})"
    print(f"volumes: {volumes}", file=out)
    print("k = r / M is a number for comparison only, not a classification", file=out)
    print(f"warnings: {len(messages)}", file=out)
    print(f"total time: {result.total_time_s:.3f} s", file=out)
    old_field = measured_to_voxel_centers(record)
    old_convergence = old_field and convergence is not None
    old_padding = old_field and routes is not None and advises_padding(routes)
    turned_convergence = turned and convergence is not None
    if convergence is not None:
        _print_convergence(convergence, out)
        if turned_convergence:
            print(f"result note: {TURNED_CONVERGENCE_NOTE}", file=out)
    if routes is not None:
        _print_routes(routes, out)
        if old_padding:
            print(f"padding note: {PADDING_NOTE}", file=out)
    if route_comparison is not None:
        _print_route_comparison(
            route_comparison, out, confirmed=convergence is None or convergence.is_confirmed
        )
        if turned_convergence:
            print(f"route result note: {TURNED_CONVERGENCE_NOTE}", file=out)
    if old_convergence:
        # last: the comparison of the routes belongs to the check too
        print(f"convergence note: {CONVERGENCE_NOTE}", file=out)
    last_number = len(loaded.project.analyses)
    if args.analysis is None and number < last_number:
        # A new analysis here would only add a result of an older method to a newer one.
        advise = current_number is None and newer_analysis_version(record) is None
        print(f"note: {_skipped_analysis_text(last_number, number, advise=advise)}", file=err)
    for message in messages:
        print(f"warning: {message}", file=err)
    # The advice to pad the necks and what the check finds are warnings, so stderr can be all that a
    # terminal shows.
    if turned_convergence:
        print(f"note: {TURNED_CONVERGENCE_NOTE}", file=err)
    if old_convergence:
        print(f"note: {CONVERGENCE_NOTE}", file=err)
    if old_padding:
        print(f"note: {PADDING_NOTE}", file=err)
    if cell_limit_error is not None:
        # not raised: main() flushes stdout, which now holds results, only when a code is returned
        print(f"error: {_convergence_cell_limit_text(cell_limit_error)}", file=err)
        return EXIT_ERROR
    if args.convergence and other_size is not None:
        print(
            "error: the convergence check was not run, because the analysis was calculated with "
            "the model in another size (see the first warning); the results at h are printed on "
            "stdout",
            file=err,
        )
        return EXIT_ERROR
    return EXIT_OK


def _convergence_cell_limit_text(error: CellLimitError) -> str:
    """The cell-limit error of the convergence check with a hint for this command.

    The analysis at h is stored, so the error comes from the check's own grid at h/2. The grid
    generator's text ends in a hint about its ``max_cells`` argument, which the command does not
    have; only the part before it is kept.
    """
    reason = str(error).split(";", 1)[0]
    return (
        f"the convergence check needs a finer grid (h/2), which would exceed the cell limit: "
        f"{reason}; the results at h are printed on stdout; for the check, run a coarser "
        f"analysis first (mrf analyze --spacing-mm), or run without --convergence"
    )


def _print_convergence_cost(cost: HotSpotCost, err: TextIO) -> None:
    """The note before a slow check: what the window asks from the same size on."""
    from mrfoundry.app.hot_spot_cost import BYTES_PER_GIB, REFINEMENT_VOXEL_FACTOR

    if not cost.warn:
        return
    factor = REFINEMENT_VOXEL_FACTOR

    def grouped(count: float) -> str:
        return f"{round(count):,}".replace(",", " ")

    inside, fine_inside = grouped(cost.inside_voxels), grouped(cost.inside_voxels * factor)
    cells, fine_cells = grouped(cost.cells), grouped(cost.cells * factor)
    if cost.many_inside_voxels and cost.many_cells:
        size = (
            f"{fine_inside} inside voxels and {fine_cells} cells in the box around the solid "
            f"({inside} and {cells} at h, times {factor:g})"
        )
    elif cost.many_cells:
        size = f"{fine_cells} cells in the box around the solid ({cells} at h times {factor:g})"
    else:
        size = f"{fine_inside} inside voxels ({inside} at h times {factor:g})"
    parts = [f"note: the convergence check at h/2 runs on about {size}"]
    if cost.time_range_s is not None:
        low_s, high_s = cost.time_range_s
        parts.append(
            f"the whole check took about {low_s:.1f} to {high_s:.1f} s on the measurement "
            f"computer for shapes with few triangles and 1 million inside voxels or more at h"
        )
        parts.append("a model with many triangles can take longer, even with fewer voxels")
    parts.append(
        f"memory estimate about {cost.memory_estimate_bytes / BYTES_PER_GIB:.1f} GiB, from the "
        f"cells of the box and the inside voxels at h"
    )
    if cost.only_block_measured:
        parts.append(
            "sizes like this were measured only on a plain block; shapes with many maxima "
            "need more time and memory"
        )
    elif cost.outside_measured_range:
        parts.append(
            "the size is outside the measured sizes, so these figures are an extrapolation"
        )
    parts.append(
        "each figure comes from one computer only and is a rough guide: a slower computer takes "
        "longer"
    )
    print("; ".join(parts), file=err)


def _print_convergence(result: HotSpotConvergence, out: TextIO) -> None:
    from mrfoundry.app.feeding_zone_rows import grids_joining_bodies, warning_count_at_h

    comparison = result.comparison
    coarse_spacing = result.study.coarse.field.grid.spacing_m
    fine_spacing = result.study.fine.field.grid.spacing_m
    print(
        f"convergence: spacing h = {_spacing(coarse_spacing)} mm, "
        f"h/2 = {_spacing(fine_spacing)} mm",
        file=out,
    )
    print(
        f"hot spots: {comparison.coarse_count} at h, {comparison.fine_count} at h/2, "
        f"{len(comparison.matches)} matched",
        file=out,
    )
    for match in comparison.matches:
        print(
            f"match: zone {match.coarse_zone} at h = zone {match.fine_zone} at h/2: "
            f"position ({hot_spot_position_text(match.coarse_position_m, coarse_spacing)}) mm -> "
            f"({hot_spot_position_text(match.fine_position_m, fine_spacing)}) mm, "
            f"shift {_mm(match.shift_m)} mm, offset {_mm(match.offset_m)} mm "
            f"(limit {_mm(match.offset_limit_m)} mm), "
            f"r = {_mm(match.coarse_inscribed_radius_m)} -> "
            f"{_mm(match.fine_inscribed_radius_m)} mm",
            file=out,
        )
    for spot in (*comparison.unmatched_coarse, *comparison.unmatched_fine):
        grid, spacing = ("h", coarse_spacing) if spot.grid == "coarse" else ("h/2", fine_spacing)
        print(
            f"unmatched: zone {spot.zone} at {grid}: "
            f"position ({hot_spot_position_text(spot.position_m, spacing)}) mm, "
            f"r = {_mm(spot.inscribed_radius_m)} mm",
            file=out,
        )
    for line in _undecided_lines(result.fine):
        print(line, file=out)
    for neck in comparison.necks:
        print(_neck_comparison_line(neck), file=out)
    # the same numbers and the same rule as the feeding zone panel (HotSpotConvergence.is_confirmed)
    offset = max((m.offset_m for m in comparison.matches), default=None)
    limit = max((m.offset_limit_m for m in comparison.matches), default=None)
    print(
        f"largest shift {_mm(comparison.max_shift_m)} mm, largest offset {_mm(offset)} mm, "
        f"limit {_mm(limit)} mm",
        file=out,
    )
    if comparison.agrees:
        verdict, coarse = "converged", ""
        at_h, doubtful = warning_count_at_h(result), len(result.doubtful_warnings)
        if not result.is_confirmed:
            reason = (
                f"{_warning_count(doubtful)} about the grid at h/2"
                if doubtful
                else "the warning that the two fields are not measured to the same thing"
            )
            verdict = f"no difference found, but not confirmed, because of {reason}"
        elif at_h:
            coarse = f" (the grid at h has {_warning_count(at_h)})"
        print(
            f"result: {verdict}: every hot spot has a counterpart on the other grid and its "
            "position is within its offset limit (the shift can exceed the limit where the "
            f"geometry does not fix one position){_necks_verdict(comparison)}{coarse}",
            file=out,
        )
    else:
        subjects = [
            name
            for name, agree in (
                ("hot spots", comparison.hot_spots_agree),
                ("necks", comparison.necks_agree),
            )
            if not agree
        ]
        print(f"result: not converged: the {' and '.join(subjects)} depend on the grid", file=out)
    joining = grids_joining_bodies(result)
    if joining:
        both = len(joining) > 1
        grids = "grids at h and h/2 join" if both else f"grid at {joining[0]} joins"
        print(
            f"result note: the {grids} separate bodies that have a gap between them in the model, "
            "so this result is about the joined shape; close the gap in CAD or resolve it with the "
            f"voxel grid (see the {'warnings' if both else 'warning'} about the bodies)",
            file=out,
        )


def _warning_count(count: int) -> str:
    return "1 warning" if count == 1 else f"{count} warnings"


def _named_grid_warnings(result: HotSpotConvergence) -> tuple[RuleWarning, ...]:
    """The warnings of the check; those about the grid at h/2, with its own zone numbers, say so."""
    from mrfoundry.app.feeding_zone_rows import convergence_warnings

    _, fine = result.grid_warnings
    return tuple(
        warning.model_copy(update={"message": f"at h/2: {warning.message}"})
        if any(warning is other for other in fine)
        else warning
        for warning in convergence_warnings(result)
    )


def _undecided_lines(fine: HotSpotAnalysis) -> list[str]:
    """The undecided share of each zone at h/2 when one warning stands for all of them.

    The list of zones has only those at h."""
    from mrfoundry.analysis.hot_spots import (
        HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
        HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
        zone_list_text,
    )
    from mrfoundry.app.feeding_zone_rows import undecided_percent_text

    if all(warning.quantity != HOT_SPOT_UNDECIDED_ZONES_QUANTITY for warning in fine.warnings):
        return []
    return [
        f"undecided: zone {spot.zone} at h/2: {undecided_percent_text(warning.value)} % of V "
        f"(could be in: {zone_list_text(spot.undecided_with)})"
        for spot in fine.hot_spots
        for warning in spot.warnings
        if warning.quantity == HOT_SPOT_UNDECIDED_VOLUME_QUANTITY and warning.value is not None
    ]


def _necks_verdict(comparison: HotSpotComparison) -> str:
    """What the verdict "converged" says about the necks; empty without necks."""
    count, unchecked = len(comparison.necks), comparison.unchecked_neck_count
    if not count:
        return ""
    if unchecked:
        return f"; not checked: the radius of {unchecked} of {count} necks (no limit is known)"
    return (
        "; the necks change by no more than their limits, which does not show that a radius is "
        "accurate (see the true radius that each grid allows)"
    )


def _neck_comparison_line(neck: NeckComparison) -> str:
    """The two radii, their change and its limit, and what each grid says about the true radius."""
    line = (
        f"neck match: zones {_zones(neck.coarse_zones)} at h = zones {_zones(neck.fine_zones)} at "
        f"h/2: radius {_mm(neck.coarse_radius_m)} -> {_mm(neck.fine_radius_m)} mm, "
    )
    if (neck.coarse_way_m, neck.fine_way_m) != (neck.coarse_radius_m, neck.fine_radius_m):
        line += f"widest way {_mm(neck.coarse_way_m)} -> {_mm(neck.fine_way_m)} mm, its "
    line += f"change {_mm(neck.way_change_m)} mm "
    if neck.converged is False and 0.0 in (neck.coarse_way_m, neck.fine_way_m):
        return line + "(joined on one grid only)"
    if neck.limit_m is None or neck.coarse_range_m is None or neck.fine_range_m is None:
        return line + "(no limit known, not checked)"
    coarse, fine = (
        f"{_mm(low)} to {_mm(high)} mm" for low, high in (neck.coarse_range_m, neck.fine_range_m)
    )
    return line + (
        f"(limit {_mm(neck.limit_m)} mm), true radius {coarse} by the grid at h, {fine} at h/2"
    )


def _zones(zones: tuple[int, int]) -> str:
    return f"{zones[0]}-{zones[1]}"


def _radius_uncertainty(field: DistanceField, *, other_surface: bool = False) -> str:
    """How far the radius of the largest sphere at a zone can be from the printed r."""
    from mrfoundry.analysis.hot_spots import max_radius_shortfall_m

    shortfall_m = max_radius_shortfall_m(field)
    if shortfall_m is None:
        return "uncertainty of r not known: the distances were not measured to the surface"
    if other_surface:
        return "uncertainty of r not known for this analysis: see the warnings"
    return (
        f"the largest sphere at a zone can have a radius up to {_mm(shortfall_m)} mm larger than r "
        "because of the voxel grid"
    )


def _uncertainty(neck: ZoneConnection | NeckCheck) -> str:
    """How far the true radius of a neck can be from the printed one."""
    below_m, above_m = neck.neck_radius_uncertainty_m, neck.neck_radius_uncertainty_above_m
    if below_m is None or above_m is None:
        return "(uncertainty not known: the distances were not measured to the surface)"
    text = (
        f"the true radius can be up to {_mm(below_m)} mm smaller or {_mm(above_m)} mm larger "
        "because of the voxel grid"
    )
    if not neck.connection_shown:
        text += "; the grid cannot tell whether the zones are connected here"
    return f"({text})"


def _print_routes(result: FeedingAnalysis, out: TextIO) -> None:
    risers = ", ".join(str(zone) for zone in result.riser_zones)
    print(f"feeding routes: riser zones {risers}", file=out)
    for route in result.routes:
        print(_route_line(route), file=out)
        for neck in route.necks:
            print(
                f"neck: zones {neck.near_zone}-{neck.far_zone}, "
                f"radius {_mm(neck.neck_radius_m)} mm {_uncertainty(neck)}, "
                f"far peak zone {neck.far_peak_zone} r = {_mm(neck.far_peak_radius_m)} mm, "
                f"deficit {_mm(neck.deficit_m)} mm",
                file=out,
            )
    unfed = ", ".join(str(zone) for zone in result.unfed_zones) or "none"
    print(f"unfed zones: {unfed}", file=out)


def _route_line(route: FeedingRoute) -> str:
    if route.riser_zone is None:
        return f"route: zone {route.zone} unfed"
    path = " -> ".join(str(zone) for zone in route.zones)
    line = (
        f"route: zone {route.zone} to riser zone {route.riser_zone} via {path}, "
        f"bottleneck radius {_mm(route.bottleneck_radius_m)} mm, "
        f"max deficit {_mm(route.max_deficit_m)} mm"
    )
    if route.inversion is not None:
        farther, nearer = route.inversion
        line += (
            f", radius inversion: zone {farther} is {_mm(route.inversion_m)} mm larger "
            f"than zone {nearer} nearer the riser"
        )
    return line


def _print_route_comparison(
    result: FeedingRouteComparison, out: TextIO, *, confirmed: bool
) -> None:
    """Print the routes at h and h/2. ``confirmed`` is that of the hot spots on the same grids."""
    for route in result.routes:
        for line in _route_comparison_lines(route):
            print(line, file=out)
    for zone in result.unmatched_zones:
        print(f"unmatched route: zone {zone} at h has no counterpart at h/2", file=out)
    for zone in result.unmatched_fine_zones:
        print(f"unmatched route: zone {zone} at h/2 has no counterpart at h", file=out)
    changed = [str(route.coarse.zone) for route in result.routes if route.agrees is False]
    if changed:
        verdict = f"not converged: the feeding depends on the grid (zones: {', '.join(changed)})"
    elif result.not_compared is not None:
        verdict = f"not compared: {result.not_compared}"
    elif result.agrees is None:
        verdict = "not fully checked: see the lines above"
    elif not result.routes:
        verdict = "no zone without a riser, so there is no route to compare"
    else:
        found = "converged" if confirmed else "no difference found, but not confirmed"
        verdict = (
            f"{found}: every zone is fed on both grids or on none, and no largest deficit changes "
            "by more than its limit"
        )
    print(f"route result: {verdict}", file=out)


def _route_comparison_lines(route: RouteComparison) -> list[str]:
    """Both routes of a zone in the zone numbers at h and both largest deficits, then the limit."""
    line = f"route match: zone {route.coarse.zone} at h = zone {route.fine.zone} at h/2: "
    if route.deficit_change_m is None:
        fed_h, fed_h2 = ("fed" if fed else "unfed" for fed in (route.coarse.fed, route.fine.fed))
        return [line + f"{fed_h} at h, {fed_h2} at h/2"]
    path = " -> ".join(str(zone) for zone in route.coarse.zones)
    line += (
        f"same route {path}, "
        if route.same_route
        else f"route {path} at h, {route.fine_route_text} at h/2 (zone numbers at h), "
    )
    line += f"max deficit {_mm(route.coarse.max_deficit_m)} -> {_mm(route.fine.max_deficit_m)} mm"
    if route.limit_m is None or route.coarse_range_m is None or route.fine_range_m is None:
        return [line + " (no limit known, not checked)"]
    coarse, fine = (
        f"{_mm(low)} to {_mm(high)} mm" for low, high in (route.coarse_range_m, route.fine_range_m)
    )
    return [
        line,
        f"route limit: zone {route.coarse.zone}: change of the max deficit up to "
        f"{_mm(route.limit_m)} mm, true deficit {coarse} by the grid at h, {fine} at h/2",
    ]


def without_reworded_import(
    stored: Iterable[AnalysisWarning], current: Iterable[ImportWarning]
) -> list[AnalysisWarning]:
    """``stored`` without the import warnings that ``current`` gives again in other words.

    ``current`` are the warnings of reading the model now. The code tells which finding a stored
    import warning is about, because its text is that of the version that stored it. One with a
    text of ``current`` stays, so that :func:`_distinct_messages` keeps it in its place, and so
    does one whose code does not come again. Two findings with one code are not told apart.
    """
    found = tuple(current)
    codes = {warning.code.value for warning in found}
    texts = {warning.message for warning in found}
    return [
        warning
        for warning in stored
        if warning.quantity != _IMPORT_QUANTITY
        or warning.code not in codes
        or warning.message in texts
    ]


def _distinct_messages(*sources: Iterable[_HasMessage]) -> list[str]:
    """The texts of the warnings of ``sources`` in their order, each text once."""
    return list(dict.fromkeys(warning.message for source in sources for warning in source))


def hot_spot_position_text(
    position_m: tuple[float, float, float], spacing_m: tuple[float, float, float]
) -> str:
    """The position of a hot spot found on a grid with the voxel spacing ``spacing_m``."""
    from mrfoundry.app.feeding_zone_rows import MISSING_ASCII, position_mm_texts

    return _POSITION_SEPARATOR.join(position_mm_texts(position_m, spacing_m, missing=MISSING_ASCII))


def _spacing(spacing_m: tuple[float, float, float]) -> str:
    """One number when the three edges print the same, otherwise the three joined by " x ".

    The decision is made on the printed texts, as ``format_spacing_mm`` of the field panel
    does: the stored spacing is rounded to float32 per axis, so the edges of a cubic voxel
    can differ in the last bits.
    """
    texts = [_mm(edge) for edge in spacing_m]
    if len(set(texts)) == 1:
        return texts[0]
    return " x ".join(texts)


def _select_analysis(
    analyses: list[AnalysisRecord], requested: int | None
) -> tuple[int, AnalysisRecord]:
    if not analyses:
        raise ValueError("the project has no analysis; run 'mrf analyze' first")
    if requested is None:
        for number in range(len(analyses), 0, -1):
            if analyses[number - 1].results_file is not None:
                return number, analyses[number - 1]
        raise ValueError(
            "no analysis of the project stored a distance field (it was run with "
            "--no-field); run 'mrf analyze' without --no-field"
        )
    if requested > len(analyses):
        noun = "analysis" if len(analyses) == 1 else "analyses"
        raise ValueError(f"the project has {len(analyses)} {noun}, no analysis {requested}")
    record = analyses[requested - 1]
    if record.results_file is None:
        raise ValueError(
            f"analysis {requested} stored no distance field (it was run with --no-field)"
        )
    return requested, record


def _skipped_analysis_text(last: int, used: int, *, advise: bool) -> str:
    """Why analysis ``used`` is taken and not the ``last`` one, which stored no distance field.

    With ``advise`` it also says how to get the hot spots of a new analysis.
    """
    text = (
        f"analysis {last}, the last one, stored no distance field (it was run with --no-field), "
        f"so analysis {used} is used"
    )
    if not advise:
        return text
    return f"{text}; for the hot spots of a new analysis, run 'mrf analyze' without --no-field"


def _zone_line(row: ZoneRow) -> str:
    position = _POSITION_SEPARATOR.join(row.position_mm)
    # Values of the warnings of this zone: the list of warnings can have one text for many zones.
    thick_part = (
        f"M thick part = {row.thick_part_modulus_mm} mm, " if row.thick_part_modulus_mm else ""
    )
    with_gaps = (
        f"M with the gaps = {row.modulus_with_gaps_mm} mm, " if row.modulus_with_gaps_mm else ""
    )
    riser = f"M for a riser >= {row.riser_modulus_mm} mm, " if row.riser_modulus_mm else ""
    if row.riser_modulus_unknown:
        riser = "M not for a riser (see the warning), "
    undecided = (
        f"V undecided = {row.undecided_percent} % (could be in: {row.undecided_with}), "
        if row.undecided_percent
        else ""
    )
    return (
        f"zone {row.zone}: position ({position}) mm, r = {row.inscribed_radius_mm} mm, "
        f"prominence {_with_unit(row.prominence_mm, 'mm')}, V = {row.volume_cm3} cm3, "
        f"M = {_with_unit(row.modulus_mm, 'mm')}, {with_gaps}{thick_part}{riser}{undecided}"
        f"A cooling = {row.cooling_area_cm2} cm2, "
        f"A contact = {row.contact_area_cm2} cm2, k = {row.shape_factor}, "
        f"warnings: {row.warning_count}"
    )


def _with_unit(text: str, unit: str) -> str:
    from mrfoundry.app.feeding_zone_rows import MISSING_ASCII

    return text if text == MISSING_ASCII else f"{text} {unit}"


def _mm(length_m: float | None) -> str:
    from mrfoundry.app.feeding_zone_rows import MISSING_ASCII, length_mm_text

    return length_mm_text(length_m, missing=MISSING_ASCII)
