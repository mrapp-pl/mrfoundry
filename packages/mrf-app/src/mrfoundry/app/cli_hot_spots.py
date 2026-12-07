"""``mrf hot-spots``: hot spots and feeding zones of a stored distance analysis.

Usage::

    mrf hot-spots <project.mrcast> [--analysis N] [--min-prominence-mm X]

The command reads the distance field stored in the project (``mrf analyze`` without
``--no-field``), imports the casting model of the project again for the cooling surface and
runs :func:`mrfoundry.workflow.analyze_hot_spots` (ADR 0011, geometric method). It prints the
zones to stdout and the warnings to stderr, like ``mrf analyze``. Nothing is stored in the
project: the ``.mrcast`` schema has no place for zones yet.

Lengths are printed in millimeters, volumes in cm3 and areas in cm2, as ``mrf info`` does.
The numbers come from :mod:`mrfoundry.app.feeding_zone_rows`, the formatter of the desktop
table (four significant digits, no exponent), so both show the same text; a missing value is
printed as ``-`` (``MISSING_ASCII``: the output stays ASCII for the Windows console code
pages, which have no common em dash). The shape factor ``k`` is a number for comparison only, not
a classification. Exit codes as for the other commands: 0 success (warnings allowed), 1 error,
2 invalid command line. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Final, TextIO

from mrfoundry.app.feeding_zone_rows import (
    MISSING_ASCII,
    ZoneRow,
    length_mm_text,
    neck_rows,
    zone_rows,
)
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.core.units import mm_to_m
from mrfoundry.project import AnalysisRecord, load_project
from mrfoundry.workflow import (
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
)

__all__ = ["add_hot_spots_parser", "run_hot_spots"]

_POSITION_SEPARATOR: Final = ", "
"""Joins the three coordinates in the line of a zone (the table cell uses ``"; "``)."""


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
        help=(
            "number of the stored analysis as 'mrf info' lists it "
            "(default: the last one that stored a distance field)"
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
    for row in zone_rows(result.zones, missing=MISSING_ASCII):
        print(_zone_line(row), file=out)
    print(f"necks: {len(result.necks)}", file=out)
    for neck in neck_rows(result.necks, missing=MISSING_ASCII):
        print(f"neck: zones {neck.zone_a}-{neck.zone_b}, radius {neck.neck_radius_mm} mm", file=out)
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
        noun = "analysis" if len(analyses) == 1 else "analyses"
        raise ValueError(f"the project has {len(analyses)} {noun}, no analysis {requested}")
    record = analyses[requested - 1]
    if record.results_file is None:
        raise ValueError(
            f"analysis {requested} stored no distance field (it was run with --no-field)"
        )
    return requested, record


def _zone_line(row: ZoneRow) -> str:
    position = _POSITION_SEPARATOR.join(row.position_mm)
    return (
        f"zone {row.zone}: position ({position}) mm, r = {row.inscribed_radius_mm} mm, "
        f"prominence {_with_unit(row.prominence_mm, 'mm')}, V = {row.volume_cm3} cm3, "
        f"M = {_with_unit(row.modulus_mm, 'mm')}, "
        f"A cooling = {row.cooling_area_cm2} cm2, "
        f"A contact = {row.contact_area_cm2} cm2, k = {row.shape_factor}, "
        f"warnings: {row.warning_count}"
    )


def _with_unit(text: str, unit: str) -> str:
    return text if text == MISSING_ASCII else f"{text} {unit}"


def _mm(length_m: float) -> str:
    return length_mm_text(length_m, missing=MISSING_ASCII)
