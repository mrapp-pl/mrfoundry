"""``mrf hot-spots``: hot spots and feeding zones of a stored distance analysis.

Usage::

    mrf hot-spots <project.mrcast> [--analysis N] [--min-prominence-mm X]

The command reads the distance field stored in the project (``mrf analyze`` without
``--no-field``), imports the casting model of the project again for the cooling surface and
runs :func:`mrfoundry.workflow.analyze_hot_spots` (ADR 0011, geometric method). It prints the
zones to stdout and the warnings to stderr, like ``mrf analyze``. Nothing is stored in the
project: the ``.mrcast`` schema has no place for zones yet.

Lengths are printed in millimeters, volumes in cm3 and areas in cm2, as ``mrf info`` does
(conversions only here, rule 1). The shape factor ``k`` is a number for comparison only, not
a classification. Exit codes as for the other commands: 0 success (warnings allowed), 1 error,
2 invalid command line. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Final, TextIO

from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.project import AnalysisRecord, load_project
from mrfoundry.workflow import (
    FeedingZone,
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

__all__ = ["add_hot_spots_parser", "run_hot_spots"]

_DIGITS: Final = 6
_NONE: Final = "-"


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
    parser.add_argument(
        "--analysis",
        type=_analysis_number,
        metavar="N",
        help="number of the stored analysis as 'mrf info' lists it (default: the last one)",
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


def run_hot_spots(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf hot-spots``; errors are raised as the exceptions ``cli.main`` reports."""
    path = Path(args.project)
    if not path.is_file():
        raise FileNotFoundError(f"project file not found: {path}")
    loaded = load_project(path)
    number, record = _select_analysis(loaded.project.analyses, args.analysis)
    field = load_distance_field(loaded, record)
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    prominence_mm: float | None = args.min_prominence_mm
    result = analyze_hot_spots(
        field, mesh, min_prominence_m=None if prominence_mm is None else mm_to_m(prominence_mm)
    )

    print(f"hot spots of {path} (analysis {number}, geometric method)", file=out)
    print(f"min prominence: {_mm(result.min_prominence_m)} mm", file=out)
    print(f"zones: {len(result.zones)}", file=out)
    for zone in result.zones:
        _print_zone(zone, out)
    print(f"necks: {len(result.necks)}", file=out)
    for neck in result.necks:
        print(
            f"neck: zones {neck.zone_a}-{neck.zone_b}, radius {_mm(neck.neck_radius_m)} mm",
            file=out,
        )
    print("k = r / M is a number for comparison only, not a classification", file=out)
    print(f"total time: {result.total_time_s:.3f} s", file=out)
    for warning in result.warnings:
        print(f"warning: {warning.message}", file=err)
    return 0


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
        raise ValueError(f"the project has {len(analyses)} analyses, no analysis {requested}")
    record = analyses[requested - 1]
    if record.results_file is None:
        raise ValueError(
            f"analysis {requested} stored no distance field (it was run with --no-field)"
        )
    return requested, record


def _print_zone(zone: FeedingZone, out: TextIO) -> None:
    position = ", ".join(_mm(v) for v in zone.position_m)
    prominence = _NONE if zone.prominence_m is None else f"{_mm(zone.prominence_m)} mm"
    modulus = _NONE if zone.modulus_m is None else f"{_mm(zone.modulus_m)} mm"
    shape = _NONE if zone.shape_factor is None else format_significant(zone.shape_factor, 4)
    print(
        f"zone {zone.zone}: position ({position}) mm, r = {_mm(zone.inscribed_radius_m)} mm, "
        f"prominence {prominence}, V = {_cm3(zone.volume_m3)} cm3, M = {modulus}, "
        f"A cooling = {_cm2(zone.cooling_area_m2)} cm2, "
        f"A contact = {_cm2(zone.contact_area_m2)} cm2, k = {shape}, "
        f"warnings: {len(zone.warnings)}",
        file=out,
    )


def _mm(length_m: float) -> str:
    return format_significant(m_to_mm(display_zero(length_m, LENGTH_ZERO_BELOW_M)), _DIGITS)


def _cm3(volume_m3: float) -> str:
    return format_significant(m3_to_cm3(volume_m3), _DIGITS)


def _cm2(area_m2: float) -> str:
    return format_significant(m2_to_cm2(area_m2), _DIGITS)
