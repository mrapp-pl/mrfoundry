"""``mrf size-riser``: a cylindrical riser for the entered modulus of a zone.

Usage::

    mrf size-riser --zone-modulus-mm M --margin X --margin-basis modulus|time
                   [--chvorinov-exponent N] --height-to-diameter R
                   --cooling-faces none|top|bottom|both
                   [--fed-volume-cm3 V --feed-efficiency E --shrinkage B]
                   [--margin-source KEY ...] [--chvorinov-exponent-source KEY ...]
                   [--height-to-diameter-source KEY ...]
                   [--feed-efficiency-source KEY ...] [--shrinkage-source KEY ...]

A calculator on the rules of :mod:`mrfoundry.rules.riser`: it calls
:func:`~mrfoundry.rules.riser.required_riser_modulus_m`, then
:func:`~mrfoundry.rules.riser.size_cylindrical_riser` and, when the fed volume, the feed
efficiency and the shrinkage are given,
:func:`~mrfoundry.rules.riser.riser_feed_volume_check`. This module has no formula of its own:
it converts the units and prints what the rules return. It reads and writes no project; the
modulus of the zone is a number the user enters.

No option has a default, because each value depends on the alloy, the riser type and the foundry
practice (rules 2 and 4 in AGENTS.md). Every value the rules take with source keys has a
``--...-source`` option, which can be repeated; one warning lists the values without a key.
Some of the three inputs of the feed volume check without the others, the exponent of
Chvorinov's rule missing on the ``time`` basis or given on the ``modulus`` basis, and a source
key for a value that is not given are invalid command lines (exit code 2).

The modulus is entered in millimeters and the fed volume in cm3; lengths are printed in
millimeters and volumes in cm3, as the other commands do, with up to six significant digits. Every
value the rules got has a line that starts with ``input``, with up to 12 significant digits and,
for a value that can have a source, its own source keys: a value in the wrong unit can then be seen.
The results go to stdout and the warnings to stderr. The rules write the text of a warning, with
volumes in m3. Exit codes: 0 success (warnings allowed, so also when the riser holds too little
metal), 1 error, 2 invalid command line. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Iterable
from typing import Final, TextIO, get_args

from mrfoundry.app.cli_args import EXIT_OK, EXIT_USAGE, positive_length
from mrfoundry.app.cli_sources import warning_texts_with_one_source_line
from mrfoundry.core.units import cm3_to_m3, format_significant, m3_to_cm3, m_to_mm, mm_to_m
from mrfoundry.core.validity import Result
from mrfoundry.rules.riser import (
    CHVORINOV_EXPONENT_QUANTITY,
    FEED_EFFICIENCY_QUANTITY,
    HEIGHT_TO_DIAMETER_QUANTITY,
    MODULUS_MARGIN_QUANTITY,
    SHRINKAGE_QUANTITY,
    TIME_MARGIN_QUANTITY,
    CylindricalRiser,
    FeedVolumeCheck,
    MarginBasis,
    required_riser_modulus_m,
    riser_feed_volume_check,
    size_cylindrical_riser,
)
from mrfoundry.rules.sources import without_placeholder_keys

__all__ = [
    "COOLING_FACES",
    "SOURCE_OPTIONS",
    "SOURCE_REMEDY",
    "add_feed_options",
    "add_riser_options",
    "add_size_riser_parser",
    "add_source_options",
    "check_lines",
    "cm3_text",
    "exponent_problem",
    "exponent_source_problem",
    "feed_input_texts",
    "mm_text",
    "riser_input_texts",
    "riser_lines",
    "run_size_riser",
    "source_keys_text",
]

COOLING_FACES: Final[dict[str, tuple[bool, bool]]] = {
    "none": (False, False),
    "top": (True, False),
    "bottom": (False, True),
    "both": (True, True),
}
"""The choices of ``--cooling-faces`` as ``(top_cools, bottom_cools)`` of the rule."""

_CHECK_OPTIONS: Final = ("--fed-volume-cm3", "--feed-efficiency", "--shrinkage")
"""The inputs of the feed volume check: all of them or none."""

SOURCE_OPTIONS: Final[dict[str, tuple[str, str]]] = {
    MODULUS_MARGIN_QUANTITY: ("margin", "--margin-source"),
    TIME_MARGIN_QUANTITY: ("margin", "--margin-source"),
    CHVORINOV_EXPONENT_QUANTITY: ("Chvorinov exponent", "--chvorinov-exponent-source"),
    HEIGHT_TO_DIAMETER_QUANTITY: ("height-to-diameter ratio", "--height-to-diameter-source"),
    FEED_EFFICIENCY_QUANTITY: ("feed efficiency", "--feed-efficiency-source"),
    SHRINKAGE_QUANTITY: ("shrinkage", "--shrinkage-source"),
}
"""For the quantity of a warning about a missing source: the name of the value on its ``input`` line
and the option for the source."""

SOURCE_REMEDY: Final = "give the BibTeX key of the source with the option in parentheses"

_RESULT_DIGITS: Final = 6
"""Significant digits of a result."""

_INPUT_DIGITS: Final = 12
"""Significant digits of an input: enough to show it as it was entered, few enough to hide the
rounding of a unit conversion."""


def add_size_riser_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``size-riser`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "size-riser",
        help="size a cylindrical riser for an entered zone modulus (nothing is stored)",
        description=(
            "Size a cylindrical riser by the modulus method for a zone whose modulus you "
            "enter, and check its feed volume when --fed-volume-cm3, --feed-efficiency and "
            "--shrinkage are given. No value has a default: enter the ones of your alloy, "
            "riser type and foundry practice, with the BibTeX keys of their sources. A value "
            "without a source key is used with a warning. The exponent, the height-to-diameter "
            "ratio and a margin above 1 have no validity range: a mistyped one gives a wrong "
            "riser without a warning about it. No project is read or written."
        ),
    )
    parser.add_argument(
        "--zone-modulus-mm",
        type=positive_length,
        required=True,
        metavar="M",
        help="solidification modulus of the fed zone, in mm",
    )
    add_riser_options(parser)
    parser.add_argument(
        "--fed-volume-cm3",
        type=positive_length,
        metavar="V",
        help="volume of the fed zone, in cm3 (feed volume check)",
    )
    add_feed_options(parser, required=False)
    add_source_options(parser)
    parser.set_defaults(handler=run_size_riser)


def add_riser_options(parser: argparse.ArgumentParser) -> None:
    """The options for the margin and the shape of the riser, without those for the sources."""
    parser.add_argument(
        "--margin",
        type=positive_length,
        required=True,
        metavar="X",
        help="safety margin of the riser over the zone, dimensionless; 1 means no margin",
    )
    parser.add_argument(
        "--margin-basis",
        choices=get_args(MarginBasis),
        required=True,
        help="what the margin multiplies: the modulus or the solidification time",
    )
    parser.add_argument(
        "--chvorinov-exponent",
        type=positive_length,
        metavar="N",
        help="exponent of Chvorinov's rule; required with --margin-basis time, and only there",
    )
    parser.add_argument(
        "--height-to-diameter",
        type=positive_length,
        required=True,
        metavar="R",
        help="height of the riser divided by its diameter",
    )
    parser.add_argument(
        "--cooling-faces",
        choices=tuple(COOLING_FACES),
        required=True,
        help=(
            "end faces of the riser that give off heat (the side always does); the bottom of a "
            "riser with its whole base on the casting does not, the ring around a neck does"
        ),
    )


def add_feed_options(parser: argparse.ArgumentParser, *, required: bool) -> None:
    """The feed efficiency and the shrinkage, without the options for the sources."""
    parser.add_argument(
        "--feed-efficiency",
        type=positive_length,
        required=required,
        metavar="E",
        help=(
            "largest fraction of the riser volume the shrinkage cavity may take up, the riser's "
            "own shrinkage included; above 0, at most 1 (feed volume check)"
        ),
    )
    parser.add_argument(
        "--shrinkage",
        type=_non_negative_number,
        required=required,
        metavar="B",
        help=(
            "volumetric shrinkage of the alloy on solidification, as a fraction from 0 to below "
            "1 (feed volume check)"
        ),
    )


def add_source_options(parser: argparse.ArgumentParser) -> None:
    """A repeatable ``--...-source`` option for every value that can have a source."""
    for option in (
        "--margin",
        "--chvorinov-exponent",
        "--height-to-diameter",
        "--feed-efficiency",
        "--shrinkage",
    ):
        parser.add_argument(
            f"{option}-source",
            action="append",
            default=[],
            metavar="KEY",
            help=f"BibTeX key of the source of {option}; repeat for several",
        )


def _non_negative_number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan  # positive_length reports it
    if value == 0.0:
        return 0.0  # also for "-0", so that no "-0" is printed
    if value < 0.0:
        raise argparse.ArgumentTypeError(f"must be 0 or more and finite, got {text!r}")
    return positive_length(text)


def run_size_riser(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf size-riser``; errors are raised as the exceptions ``cli.main`` reports."""
    problem = _usage_problem(args)
    if problem is not None:
        print(f"error: {problem}", file=err)
        return EXIT_USAGE

    zone_modulus_m = mm_to_m(args.zone_modulus_mm)
    required = required_riser_modulus_m(
        zone_modulus_m,
        margin=args.margin,
        basis=args.margin_basis,
        source_keys=tuple(args.margin_source),
        chvorinov_exponent=args.chvorinov_exponent,
        chvorinov_exponent_source_keys=tuple(args.chvorinov_exponent_source),
    )
    top_cools, bottom_cools = COOLING_FACES[args.cooling_faces]
    sized = size_cylindrical_riser(
        required.value,
        height_to_diameter=args.height_to_diameter,
        height_to_diameter_source_keys=tuple(args.height_to_diameter_source),
        top_cools=top_cools,
        bottom_cools=bottom_cools,
    )
    inputs = [
        f"zone modulus: {mm_text(zone_modulus_m, _INPUT_DIGITS)}",
        *riser_input_texts(args),
    ]
    check: Result[FeedVolumeCheck] | None = None
    if args.fed_volume_cm3 is not None:  # then the other two are given, see _usage_problem
        fed_volume_m3 = cm3_to_m3(args.fed_volume_cm3)
        check = riser_feed_volume_check(
            sized.value.volume_m3,
            fed_volume_m3,
            feed_efficiency=args.feed_efficiency,
            feed_efficiency_source_keys=tuple(args.feed_efficiency_source),
            shrinkage=args.shrinkage,
            shrinkage_source_keys=tuple(args.shrinkage_source),
        )
        inputs += [
            f"fed volume: {cm3_text(fed_volume_m3, _INPUT_DIGITS)}",
            *feed_input_texts(args),
        ]

    # Every text is made before the first one is printed, so an error leaves no partial output.
    lines = [
        *(f"input {text}" for text in inputs),
        f"required riser modulus: {mm_text(required.value)}",
        *riser_lines(sized.value),
    ]
    warnings = [*required.warnings, *sized.warnings]
    keys = [*required.source_keys, *sized.source_keys]
    if check is None:
        lines.append(f"feed volume check: not run (needs {', '.join(_CHECK_OPTIONS)})")
    else:
        lines.extend(check_lines(check.value))
        warnings.extend(check.warnings)
        keys.extend(check.source_keys)
    lines.append(source_keys_text(keys))
    for line in lines:
        print(line, file=out)
    for _, text in warning_texts_with_one_source_line(
        warnings, SOURCE_OPTIONS, remedy=SOURCE_REMEDY
    ):
        print(f"warning: {text}", file=err)
    return EXIT_OK


def riser_input_texts(args: argparse.Namespace) -> list[str]:
    """The values of :func:`add_riser_options` as they are printed after ``input``."""
    texts = [
        _sourced("margin", args.margin, args.margin_source),
        f"margin basis: {args.margin_basis}",
    ]
    if args.chvorinov_exponent is not None:
        texts.append(
            _sourced("Chvorinov exponent", args.chvorinov_exponent, args.chvorinov_exponent_source)
        )
    return [
        *texts,
        _sourced(
            "height-to-diameter ratio", args.height_to_diameter, args.height_to_diameter_source
        ),
        f"cooling end faces: {args.cooling_faces}",
    ]


def feed_input_texts(args: argparse.Namespace) -> list[str]:
    """The values of :func:`add_feed_options` as they are printed after ``input``."""
    return [
        _sourced("feed efficiency", args.feed_efficiency, args.feed_efficiency_source),
        _sourced("shrinkage", args.shrinkage, args.shrinkage_source),
    ]


def exponent_problem(args: argparse.Namespace) -> str | None:
    """What is wrong with the exponent of Chvorinov's rule, or ``None``."""
    if args.margin_basis == "time" and args.chvorinov_exponent is None:
        return "--margin-basis time needs --chvorinov-exponent"
    if args.margin_basis != "time" and args.chvorinov_exponent is not None:
        return "--chvorinov-exponent is used only with --margin-basis time"
    return None


def exponent_source_problem(args: argparse.Namespace) -> str | None:
    """What is wrong with the source of that exponent, or ``None``."""
    if args.chvorinov_exponent_source and args.chvorinov_exponent is None:
        return "--chvorinov-exponent-source is given without --chvorinov-exponent"
    return None


def _usage_problem(args: argparse.Namespace) -> str | None:
    """Return what is wrong with the combination of options, or ``None``."""
    problem = exponent_problem(args)
    if problem is not None:
        return problem
    values = (args.fed_volume_cm3, args.feed_efficiency, args.shrinkage)
    missing = [
        option for option, value in zip(_CHECK_OPTIONS, values, strict=True) if value is None
    ]
    if 0 < len(missing) < len(_CHECK_OPTIONS):
        return (
            f"the feed volume check needs {', '.join(_CHECK_OPTIONS)} together; "
            f"missing: {', '.join(missing)}"
        )
    problem = exponent_source_problem(args)
    if problem is not None:
        return problem
    for option, value, keys in (
        ("--feed-efficiency", args.feed_efficiency, args.feed_efficiency_source),
        ("--shrinkage", args.shrinkage, args.shrinkage_source),
    ):
        if keys and value is None:
            return f"{option}-source is given without {option}"
    return None


def riser_lines(riser: CylindricalRiser) -> list[str]:
    return [
        f"riser diameter: {mm_text(riser.diameter_m)}",
        f"riser height: {mm_text(riser.height_m)}",
        f"riser modulus: {mm_text(riser.modulus_m)}",
        f"riser volume: {cm3_text(riser.volume_m3)}",
    ]


def check_lines(check: FeedVolumeCheck) -> list[str]:
    minimum = check.minimum_riser_volume_m3
    return [
        f"feed volume check: {'sufficient' if check.sufficient else 'not sufficient'}",
        f"feed volume available: {cm3_text(check.available_m3)}",
        f"feed volume required: {cm3_text(check.required_m3)}",
        "minimum riser volume: "
        + ("none (no riser volume is enough)" if minimum is None else cm3_text(minimum)),
    ]


def _sourced(label: str, value: float, keys: Iterable[str]) -> str:
    """A dimensionless input with the source keys of that input alone."""
    return f"{label}: {_shown(value, _INPUT_DIGITS)}, {source_keys_text(keys)}"


def source_keys_text(keys: Iterable[str]) -> str:
    # The text for no key is not a valid BibTeX key; "none" is one. A key such as "TODO" is left
    # out, as the rules do.
    named = dict.fromkeys(without_placeholder_keys(keys))
    return f"source keys: {', '.join(named) or '(no key given)'}"


def mm_text(length_m: float, digits: int = _RESULT_DIGITS) -> str:
    return f"{_shown(m_to_mm(length_m), digits)} mm"


def cm3_text(volume_m3: float, digits: int = _RESULT_DIGITS) -> str:
    return f"{_shown(m3_to_cm3(volume_m3), digits)} cm3"


def _shown(value: float, digits: int) -> str:
    # The rules return finite SI values; only the conversion of a huge one can overflow.
    if not math.isfinite(value):
        raise ValueError("a result is too large to show; the inputs are too large")
    return format_significant(value, digits)
