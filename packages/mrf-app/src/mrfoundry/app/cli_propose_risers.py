"""``mrf propose-risers PROJECT``: a riser for every feeding zone group of a project.

The command finds the hot spots and feeding zones of a stored analysis, as ``mrf hot-spots`` does,
and prints the risers of :func:`mrfoundry.workflow.propose_risers`: the zone that carries each
riser, the zones it feeds, its size and what decided it. When the project has a mold top, it also
prints the places of :func:`mrfoundry.workflow.place_risers`. This module has no formula of its own,
and it stores nothing in the project.

``-o RISERS.json --kind open|blind`` also writes the risers that have a place, as the list of
``RiserSpec`` records that ``mrf risers`` and the panel "Risers" of the window read. A riser without
a place is not in the file, and a warning names it. When no riser has a place, no file is written
and the exit code is 1.

The values of the alloy, the riser type and the foundry practice have the option names of
``mrf size-riser`` and no default (rules 2 and 4 in AGENTS.md); here the feed efficiency and the
shrinkage are required too. ``--riser-zone N`` (repeatable) gives the zones instead of letting the
program choose them; the zones that no riser feeds are then listed.

Only a current analysis is used: one with a distance field, made from the present model by the
present version of the method, by default the last of them. Any other ends the command with an error
that asks for a new analysis, because a riser sized from it could be wrong and look right.

The results go to stdout and the warnings to stderr: those stored with the analysis, of reading the
model, of the zones, of the feeding routes and of the rules. A fed zone keeps the warning of its
route about the Heuvers criterion, because the criterion compares radii and the choice of the risers
compares moduli. Exit codes: 0 success (warnings allowed), 1 error, 2 invalid command line. This
module does not import Qt.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE
from mrfoundry.app.cli_fill import _require_replaceable
from mrfoundry.app.cli_hot_spots import (
    add_analysis_options,
    hot_spot_position_text,
    without_reworded_import,
    zone_number,
)
from mrfoundry.app.cli_size_riser import (
    COOLING_FACES,
    SOURCE_OPTIONS,
    SOURCE_REMEDY,
    add_feed_options,
    add_riser_options,
    add_source_options,
    check_lines,
    cm3_text,
    exponent_problem,
    exponent_source_problem,
    feed_input_texts,
    mm_text,
    riser_input_texts,
    riser_lines,
    source_keys_text,
)
from mrfoundry.app.cli_sources import warning_texts_with_one_source_line
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.riser_file import write_riser_file
from mrfoundry.core.units import format_significant, m_to_mm, mm_to_m
from mrfoundry.project import LoadedProject, load_project

if TYPE_CHECKING:
    from mrfoundry.workflow import (
        ImportResult,
        NeckModuli,
        NoRiserPlace,
        ProposedRiser,
        RiserInputs,
        RiserPlace,
        RiserProposals,
    )

_CURRENT: Final = (
    "has a distance field and was made from the present model by this version of the program"
)
"""What an analysis needs, after "that"."""

NO_MOLD_TOP: Final = (
    "places of the risers: not looked for, because the project has no mold top; set it with "
    "'mrf set-mold --top'"
)
"""Printed instead of the places when the direction of the riser axis is not known."""

_POSITION_SEPARATOR: Final = ", "

__all__ = ["add_propose_risers_parser", "run_propose_risers"]


def add_propose_risers_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register ``propose-risers`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "propose-risers",
        help="propose risers for the feeding zones of a stored analysis (nothing is stored)",
        description=(
            "Propose a cylindrical riser for every group of feeding zones of a project and print "
            "the zones it feeds and its size by the modulus method, enlarged when it holds too "
            "little metal. A riser feeds a zone when no neck between them solidifies before the "
            "metal behind it. When the project has a mold top, each riser gets a place on a flat "
            "face of its zone, if one has room for it. No value has a default: enter the ones of "
            "your alloy, riser type and foundry practice, with the BibTeX keys of their sources. "
            "The feeding distance is not checked. Nothing is written to the project; -o writes the "
            "risers that have a place to a file for 'mrf risers'."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file")
    add_analysis_options(
        parser, default_analysis="the last current one that stored a distance field"
    )
    parser.add_argument(
        "--riser-zone",
        type=zone_number,
        action="append",
        metavar="N",
        help=(
            "zone that carries a riser, as numbered by 'mrf hot-spots'; repeat for several "
            "(default: the program chooses the zones)"
        ),
    )
    add_riser_options(parser)
    add_feed_options(parser, required=True)
    add_source_options(parser)
    parser.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        help="also write the risers that have a place to this .json file, for 'mrf risers'",
    )
    parser.add_argument(
        "--kind",
        choices=("open", "blind"),
        help="whether the risers are open or blind; required with -o, and only there",
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite the file of -o if it exists"
    )
    parser.set_defaults(handler=run_propose_risers)


def run_propose_risers(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf propose-risers``; errors are raised as the exceptions ``cli.main`` reports."""
    problem = exponent_problem(args) or exponent_source_problem(args)
    if problem is None and (args.output is None) != (args.kind is None):
        problem = "-o and --kind go together: give both or neither"
    if problem is not None:
        print(f"error: {problem}", file=err)
        return EXIT_USAGE

    from mrfoundry.analysis.stored_analysis import with_casting_named
    from mrfoundry.app.feeding_zone_rows import without_repeated_wall
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.workflow import (
        FEEDING_DISTANCE_NOTE,
        NoRiserPlace,
        analyze_hot_spots,
        import_casting_model_from_project,
        load_distance_field,
        overlapping_risers,
        place_risers,
        propose_risers,
        riser_specs,
        risers_below_the_top,
    )

    path = Path(args.project)
    if not path_is_file(path):
        raise FileNotFoundError(f"project file not found: {path}")
    output = None if args.output is None else Path(args.output)
    if output is not None:
        _require_replaceable("risers", output, (".json",), overwrite=args.force)
    loaded = load_project(path)
    casting = loaded.project.casting_model
    top = None if casting is None else casting.mold_orientation
    if output is not None and top is None:
        raise ValueError(
            "the project has no mold top, so no riser gets a place and there is nothing to write "
            "with -o; set it with 'mrf set-mold --top'"
        )
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    index = _current_analysis(loaded, imported, args.analysis)
    record = loaded.project.analyses[index]
    prominence_mm: float | None = args.min_prominence_mm
    zones = analyze_hot_spots(
        load_distance_field(loaded, record),
        imported.mesh,
        min_prominence_m=None if prominence_mm is None else mm_to_m(prominence_mm),
    )
    count = len(zones.zones)
    for zone in args.riser_zone or ():
        if not 1 <= zone <= count:
            print(
                f"error: riser zone {zone} is not a zone label of the analysis (1 to {count})",
                file=err,
            )
            return EXIT_USAGE
    proposals = propose_risers(zones, _inputs(args), riser_zones=args.riser_zone)

    places = {} if top is None else place_risers(zones, imported.mesh, proposals, top)

    spacing_m = zones.hot_spots.field.grid.spacing_m
    chosen_by = "the program" if args.riser_zone is None else "--riser-zone"
    # Every text is made before the first one is printed, so an error leaves no partial output.
    lines = [
        f"risers for {path} (analysis {index + 1}, geometric method)",
        *(f"input {text}" for text in (*riser_input_texts(args), *feed_input_texts(args))),
        f"zones: {count}",
        f"risers: {len(proposals.risers)} (zones chosen by {chosen_by}){_without_size(proposals)}",
        *(
            line
            for riser in proposals.risers
            for line in _proposal_lines(
                riser,
                hot_spot_position_text(riser.position_m, spacing_m),
                proposals.blocked_by.get(riser.zone),
                places.get(riser.zone),
            )
        ),
        *_unfed_lines(proposals),
        *([NO_MOLD_TOP] if top is None else []),
        source_keys_text(key for riser in proposals.risers for key in riser.source_keys),
        f"note: {FEEDING_DISTANCE_NOTE}",
    ]
    stored = without_reworded_import(
        without_repeated_wall(with_casting_named(record.warnings), zones.warnings),
        imported.warnings,
    )
    specs = () if output is None else riser_specs(proposals, places, args.kind)
    if output is not None and specs:
        write_riser_file(output, specs)
        lines.append(f"risers written to {output}: {len(specs)}")
    for line in lines:
        print(line, file=out)
    last_number = len(loaded.project.analyses)
    if args.analysis is None and index + 1 < last_number:
        print(
            f"note: analysis {last_number}, the last one, has no distance field or is not current, "
            f"so analysis {index + 1} is used",
            file=err,
        )
    texts = warning_texts_with_one_source_line(
        (*stored, *imported.warnings, *zones.warnings, *proposals.warnings),
        SOURCE_OPTIONS,
        remedy=SOURCE_REMEDY,
    )
    for text in dict.fromkeys(text for _, text in texts):
        print(f"warning: {text}", file=err)
    for first, second in overlapping_risers(proposals, places):
        print(
            f"warning: the risers on zones {first} and {second} overlap at their places; "
            "'mrf risers' does not build them together",
            file=err,
        )
    if output is None:
        return EXIT_OK
    if not specs:
        kept = "; the file that is there was not changed" if path_exists(output) else ""
        print(f"error: no riser has a place, so {output} was not written{kept}", file=err)
        return EXIT_ERROR
    if args.kind == "open":
        for zone in risers_below_the_top(proposals, places, imported.mesh):
            print(
                f"warning: the riser on zone {zone} ends below the highest point of the casting, "
                "but an open riser reaches the top of the mold; make it higher in the file or use "
                "a blind one",
                file=err,
            )
    missing = [zone for zone, place in places.items() if isinstance(place, NoRiserPlace)]
    if missing:
        print(
            f"warning: not in {output}, because it has no place: "
            + ", ".join(f"the riser on zone {zone}" for zone in missing),
            file=err,
        )
    return EXIT_OK


def _current_analysis(loaded: LoadedProject, imported: ImportResult, requested: int | None) -> int:
    """The index of the analysis to use; ``ValueError`` when it is missing or not current."""
    from mrfoundry.app.analysis_version_text import (
        analyzed_in_another_size,
        newer_analysis_version,
        old_distance_analysis_warnings,
        predates_grid_checks,
        surface_turned_since_stored,
    )
    from mrfoundry.app.workflow_status import current_analyses

    analyses = loaded.project.analyses
    if requested is not None and requested > len(analyses):
        noun = "analysis" if len(analyses) == 1 else "analyses"
        raise ValueError(f"the project has {len(analyses)} {noun}, no analysis {requested}")
    usable = [
        index
        for index in current_analyses(loaded)
        if analyses[index].results_file is not None
        and not old_distance_analysis_warnings(analyses[index])
        and newer_analysis_version(analyses[index]) is None
        and not predates_grid_checks(analyses[index])
        and analyzed_in_another_size(analyses[index], imported) is None
        and not surface_turned_since_stored(analyses[index], imported)
    ]
    if requested is None and usable:
        return usable[-1]
    if requested is not None and requested - 1 in usable:
        return requested - 1
    # A new analysis would only add a result of an older method to one of a newer version.
    asked = analyses if requested is None else [analyses[requested - 1]]
    own = [record for record in asked if record.input_model.sha256 == imported.sha256]
    if any(newer_analysis_version(record) is not None for record in own):
        raise ValueError(
            "the analysis was made by a newer version of mrFOUNDRY, so no riser is sized from it; "
            "update mrFOUNDRY"
        )
    if requested is None:
        raise ValueError(f"the project has no analysis that {_CURRENT}; run 'mrf analyze' first")
    raise ValueError(
        f"analysis {requested} is not one that {_CURRENT}; run 'mrf analyze' for a new one"
    )


def _inputs(args: argparse.Namespace) -> RiserInputs:
    from mrfoundry.workflow import RiserInputs, SourcedValue

    top_cools, bottom_cools = COOLING_FACES[args.cooling_faces]
    exponent: float | None = args.chvorinov_exponent
    return RiserInputs(
        margin=SourcedValue(args.margin, tuple(args.margin_source)),
        margin_basis=args.margin_basis,
        chvorinov_exponent=(
            None
            if exponent is None
            else SourcedValue(exponent, tuple(args.chvorinov_exponent_source))
        ),
        height_to_diameter=SourcedValue(
            args.height_to_diameter, tuple(args.height_to_diameter_source)
        ),
        top_cools=top_cools,
        bottom_cools=bottom_cools,
        feed_efficiency=SourcedValue(args.feed_efficiency, tuple(args.feed_efficiency_source)),
        shrinkage=SourcedValue(args.shrinkage, tuple(args.shrinkage_source)),
    )


def _moduli_text(neck: NeckModuli) -> str:
    return (
        f"neck between zones {neck.near_zone} and {neck.far_zone}, modulus as a round bar "
        f"{mm_text(neck.neck_modulus_m)}"
    )


def _unfed_lines(proposals: RiserProposals) -> list[str]:
    from mrfoundry.workflow import TOO_COARSE_GRID_REASON

    if not proposals.unfed_zones:
        return ["zones without feed: none"]
    lines = [f"zones without feed: {_labels(proposals.unfed_zones)} (no riser is sized for them)"]
    for zone in proposals.unfed_zones:
        if zone in proposals.blocked_by:
            lines.append(f"  zone {zone} is not fed: {_blocked_text(proposals.blocked_by[zone])}")
        elif zone in proposals.zones_on_too_coarse_a_grid:
            lines.append(f"  zone {zone} is not fed: {TOO_COARSE_GRID_REASON}")
        elif (route := proposals.routes.route(zone)) is not None and route.gaps:
            lines.append(f"  zone {zone} is not fed: a gap between bodies on its route")
        elif route is not None and (
            unknown := [z for z in route.zones if z in proposals.zones_on_too_coarse_a_grid]
        ):
            lines.append(
                f"  zone {zone} is not fed: its route leads through zone {unknown[0]}, for which "
                "the voxel grid gives no modulus for a riser"
            )
    return lines


def _blocked_text(neck: NeckModuli) -> str:
    if not neck.bound_known:
        return (
            f"{_moduli_text(neck)} by its measured radius, against {mm_text(neck.zone_modulus_m)} "
            f"of zone {neck.zone}; not counted, because the error of the grid is not known"
        )
    return f"{_moduli_text(neck)}, less than the {mm_text(neck.zone_modulus_m)} of zone {neck.zone}"


def _proposal_lines(
    riser: ProposedRiser,
    position: str,
    blocked_by: NeckModuli | None,
    place: RiserPlace | NoRiserPlace | None,
) -> list[str]:
    """The lines of one riser; those below the first are indented."""
    texts = [
        *([] if blocked_by is None else [f"needed because of: {_blocked_text(blocked_by)}"]),
        f"feeds zones: {_labels(riser.fed_zones)}",
        *(
            f"zone {zone} is fed through: {_moduli_text(neck)}, at least the "
            f"{mm_text(neck.zone_modulus_m)} of zone {neck.zone}"
            for zone, neck in riser.fed_through.items()
        ),
        *_carrier_lines(riser),
        f"zone modulus: {mm_text(riser.zone_modulus_m)} (zone {riser.sizing_zone})",
        f"fed volume: {cm3_text(riser.fed_volume_m3)}",
        f"required riser modulus: {mm_text(riser.required_modulus_m)}",
        *_size_lines(riser),
        *([] if place is None else _place_lines(riser.zone, place)),
    ]
    return [
        f"riser on zone {riser.zone}: hot spot at ({position}) mm",
        *(f"  {text}" for text in texts),
    ]


def _without_size(proposals: RiserProposals) -> str:
    zones = [riser.zone for riser in proposals.risers if riser.riser is None]
    return f"; no size found for the riser on zone {_labels(zones)}" if zones else ""


def _carrier_lines(riser: ProposedRiser) -> list[str]:
    alone = f"modulus of zone {riser.zone} without the riser: {mm_text(riser.carrier_modulus_m)}"
    if riser.carrier_modulus_with_riser_m is not None:
        with_riser = mm_text(riser.carrier_modulus_with_riser_m)
        return [alone, f"modulus of zone {riser.zone} with the riser on it: {with_riser}"]
    if riser.no_size is None:
        return [f"{alone}; not corrected for the contact, because the bottom of the riser cools"]
    return [alone]


def _size_lines(riser: ProposedRiser) -> list[str]:
    if riser.riser is not None and riser.feed_volume is not None:
        return [
            *riser_lines(riser.riser),
            f"size decided by: {riser.decided_by}",
            *check_lines(riser.feed_volume),
        ]
    reason = riser.no_size
    if reason is None or reason.needed_diameter_m is None or reason.largest_diameter_m is None:
        return [
            "no size: with any diameter, a base that lies on zone "
            f"{riser.zone} as a whole takes so much of its cooling surface that the riser does not "
            "keep the margin over it"
        ]
    asked_by = "the feed volume" if riser.decided_by == "feed volume" else "another zone"
    return [
        f"no size: {asked_by} asks for a diameter of {mm_text(reason.needed_diameter_m)}, but "
        f"above {mm_text(reason.largest_diameter_m)} a base that lies on zone "
        f"{riser.zone} as a whole takes so much of its cooling surface that the riser does not "
        "keep the margin over it"
    ]


def _place_lines(zone: int, place: RiserPlace | NoRiserPlace) -> list[str]:
    """Where the riser stands; nothing for a riser without a size, which has a line of its own."""
    from mrfoundry.workflow import RiserPlace

    if isinstance(place, RiserPlace):
        base = _POSITION_SEPARATOR.join(f"{m_to_mm(value):.1f}" for value in place.placement.base_m)
        axis = _POSITION_SEPARATOR.join(format_significant(value) for value in place.placement.axis)
        side = "above" if place.height_m >= 0.0 else "below"
        return [
            f"place: center of the base at ({base}) mm, axis ({axis}), "
            f"{m_to_mm(place.offset_m):.1f} mm beside and {m_to_mm(abs(place.height_m)):.1f} mm "
            f"{side} the hot spot"
        ]
    if place.reason == "no size":
        return []
    if place.reason == "on a neck":
        return ["no place: the riser stands on a neck, whose size is not known"]
    if place.reason == "no flat face" or place.largest_diameter_m is None:
        return [
            f"no place: zone {zone} has no flat face that points to the mold top with free space "
            "above it"
        ]
    return [
        f"no place: the base is too wide for the flat faces of zone {zone} that point to the mold "
        f"top; the largest that fits has a diameter of {m_to_mm(place.largest_diameter_m):.1f} mm"
    ]


def _labels(zones: Iterable[int]) -> str:
    return ", ".join(str(zone) for zone in zones)
