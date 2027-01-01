"""``mrf gating``: calculate the gating system of a project from an input file.

Usage::

    mrf gating <project.mrcast> --inputs FILE [--json PATH] [--html PATH] [--pdf PATH] [--force]

It runs :func:`mrfoundry.workflow.calculate_gating` (ADR 0016) on the casting model and the mold
top of the project with the inputs of a TOML file, whose format is in
:mod:`mrfoundry.app.gating_input_file`, and prints the rows of :mod:`mrfoundry.app.gating_rows`.
This module has no formula and no default for a physical or foundry value: every number is a
field of the calculation. Nothing is stored in the project; the file is only read.

The gate level is the one input the project can give: when the file has no ``gate_level_m``, the
offset of the parting plane of the project is used, and the output says which of the two it was.

The levels are heights along the mold top. When the file names the mold top they were entered for
(``mold_top``) and the project has another one, the command stops with an error: the result would be
for other heights than the entered ones. A file without the key is calculated as it is.

The calculation moves every ingate point to the nearest point of the casting surface and gives no
warning about it, so the output has the distance for every ingate: a point given in millimeters
instead of meters shows there.

An input that is not among the rows of the result (the densities, ``mu``, ``g``, the gating ratio,
the filter data and others) has a line that starts with ``input``, so a value in the wrong unit
shows there. These are the values passed to the calculation; none of them is judged here.

The results go to stdout and the warnings, each in full, to stderr. Warnings with the same text are
printed with their code, so that the lines differ. A pour time chart that does not cover the mass
gives an incomplete result: what exists is printed with the reason, the inputs of the steps left out
are marked ``(not used)``, and the exit code is still 0.

``--json`` also writes the result to a file: every value in SI with its unit, the inputs, the
warnings and the source keys (:func:`gating_json`). It also names the project, the model file with
its SHA-256 and the length unit it was read in, the build commit and the app version, as the page of
``--html`` does: the file is the only record of which model it belongs to. The file is written
before anything is printed, through a temporary file as the other outputs of ``mrf``; an existing
one is replaced only with ``--force``, and the project and the input file never. A name that ends in
``.mrcast``, or a link to such a file, is refused also with ``--force``: the file could replace
another project.

``--html`` writes the same result as one self-contained page
(:func:`mrfoundry.report.gating_page.render_gating_page`) by the same rules. ``--pdf`` writes the
print variant of that page, with the exact SI values in the text, through the draft PDF writer of
the project report (:func:`mrfoundry.app.report_export.render_pdf_bytes`).

Two outputs of one call are never the same file. The content of every file is made before the first
one is written, in the order JSON, HTML, PDF. When one then fails, those written before it stay,
the error names them, and the later ones are not written.

An error of the calculation names the parameters of its functions and counts list entries from 0.
It is printed with the keys of the input file, counted from 1 as the reader of the file does
(:func:`_with_file_keys`).

``mrf report --gating FILE`` makes the same calculation for the project report
(:func:`gating_for_report`).

Exit codes: 0 success (warnings allowed), 1 error, 2 invalid command line. ``cli.py`` registers
the command with :func:`add_gating_parser`. This module imports Qt only to write a PDF.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from itertools import combinations
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import print_progress
from mrfoundry.app.cli_args import EXIT_OK, require_output_folder
from mrfoundry.app.cli_project_edit import _mold_top_text
from mrfoundry.app.cli_sources import warning_texts_with_one_source_line
from mrfoundry.app.model_unit import unit_was_assumed
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.core.profile import SQRT_MASS_COEFFICIENT_UNIT
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.project import load_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.gating_words import (
    CHOKE_ELEMENT_WORDS,
    FILTER_CRITERION_WORDS,
    HEAD_METHOD_WORDS,
    MASS_BASIS_WORDS,
    MOLD_CLASS_WORDS,
    SYSTEM_TYPE_WORDS,
)

if TYPE_CHECKING:
    # Imported in the functions that use them: they load trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.app.gating_input_file import GatingInputFile
    from mrfoundry.app.gating_rows import GatingCell, GatingRow, GatingRows, IngateRow
    from mrfoundry.core.validity import Result, RuleWarning, ValidityRange
    from mrfoundry.geometry import ImportWarning
    from mrfoundry.project import LoadedProject, MoldOrientation
    from mrfoundry.report import ReportedGating
    from mrfoundry.workflow import (
        FilterInput,
        GatingCalculation,
        GatingInputs,
        ImportResult,
        IngateInput,
        PourTimeInput,
        SourcedValue,
    )

__all__ = [
    "add_gating_parser",
    "gating_for_report",
    "gating_json",
    "gating_lines",
    "require_other_than_inputs",
    "run_gating",
]

NOT_VALIDATED: Final = (
    "quasi-steady hydraulic calculation, not validated against measured pours and not a filling "
    "simulation"
)
NOT_STORED: Final = "nothing is stored in the project"

_GATE_LEVEL_SOURCES: Final[Mapping[str, str]] = {
    "input_file": "the input file",
    "parting_plane": "the parting plane of the project (the input file gives no gate_level_m)",
}
"""Where the reference gate level comes from: the word in the JSON file and the printed text."""

_LABELS: Final[Mapping[str, str]] = {
    "casting_height_m": "casting height",
    "casting_height_above_gate_m": "casting height above the reference gate level",
    "bottom_level_m": "level of the casting bottom",
    "top_level_m": "level of the casting top",
    "gate_level_m": "reference gate level",
    "metal_level_m": "metal level",
    "head_m": "metal head",
    "effective_head_m": "effective head from the real shape",
    "literature_effective_head_m": "literature effective head",
    "filled_volume_fraction": "filled volume fraction",
    "level_reached_above_gate_m": "level the metal reaches above the reference gate level",
    "peak_to_mean_flow_ratio": "peak-to-mean flow ratio",
    "casting_mass_kg": "casting mass",
    "riser_mass_kg": "riser mass",
    "gating_mass_kg": "gating system mass",
    "gross_poured_mass_kg": "gross poured mass",
    "yield_fraction": "yield",
    "pour_time_s": "pour time",
    "flow_m3_per_s": "mean volume flow",
    "choke_area_m2": "choke area",
    "literature_choke_area_m2": "choke area from the literature effective head",
    "choke_to_literature_choke_ratio": "choke area over that from the literature effective head",
    "sprue_bottom_area_m2": "sprue bottom area",
    "runner_area_m2": "runner area",
    "ingate_total_area_m2": "total ingate area by the gating ratio",
    "filter_area_from_capacity_m2": "area of one filter from its capacity",
    "filter_area_from_choke_m2": "area of one filter from the choke area",
    "filter_area_required_m2": "required area of one filter",
}
"""Label of every ``GatingQuantity``, by its value: the enum is in a module that loads SciPy."""

_POUR_TIME_METHODS: Final[Mapping[str, str]] = {
    "sqrt_mass": "from the square root of the mass",
    "chart": "from the pour time chart",
    "manual": "entered in the input file",
}

_INPUT_DIGITS: Final = 12
"""Significant digits of an input: enough to show it as it was entered, few enough to hide the
rounding of a unit conversion."""

_DENSITY_UNIT: Final = "kg/m3"
_GRAVITY_UNIT: Final = "m/s2"
_VELOCITY_UNIT: Final = "m/s"
_CAPACITY_UNIT: Final = "kg/m2"

_MISSING_SIZING: Final[Mapping[str, str]] = {
    "mass_outside_pour_time_chart": (
        "the pour time chart does not cover the mass, and a chart is never extrapolated"
    ),
}

_FILE_KEYS: Final[Mapping[str, str]] = {
    "liquid_density_kg_per_m3": "density_liquid_kg_per_m3.value",
    "density_solid_kg_per_m3": "density_solid_kg_per_m3.value",
    "loss_coefficient": "loss_coefficient.value",
    "gravity_m_per_s2": "gravity_m_per_s2.value",
    "coefficient_s_per_sqrt_kg": "pour_time.sqrt_mass.coefficient_s_per_sqrt_kg.value",
    "a pour time chart": "pour_time.chart.pour_time_s",
    "min(chart.y)": "the smallest entry of pour_time.chart.pour_time_s",
    "gating ratio sprue_bottom": "gating_ratio.ratio[1]",
    "gating ratio runner": "gating_ratio.ratio[2]",
    "gating ratio ingate": "gating_ratio.ratio[3]",
    "velocity_limit_m_per_s": "velocity_limit.velocity_limit_m_per_s.value",
    "velocity_limit_verified=False": "velocity_limit.verified = false",
    "filter_count": "filters.count",
    "capacity_kg_per_m2": "filters.capacity_kg_per_m2.value",
    "filter_to_choke_ratio": "filters.filter_to_choke_ratio.value",
}
"""What an error of the calculation calls an input, and its key in the input file. An input that is
not here has the same name in both."""

_FILE_ENTRIES: Final[Mapping[str, str]] = {
    "riser_volumes_m3[{}]": "riser_volumes_m3[{}]",
    "riser_masses_kg[{}]": "the calculated mass of riser_volumes_m3[{}]",
    "flow_split[{}]": "flow_split[{}]",
    "ingate point {}": "ingates[{}].point_m",
}
"""The same for the entry of a list, which the calculation counts from 0 and the file from 1."""

_SOURCE_REMEDY: Final = (
    "enter the BibTeX key of the source in the source_keys of the field in parentheses"
)

_NOT_REPRESENTABLE: Final = "is outside the normal floating-point range"
"""In the error about a calculated value that is too large or too small for a float."""


def add_gating_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``gating`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "gating",
        help="calculate the gating system of a project from an input file (nothing is stored)",
        description=(
            "Calculate the choke, the areas of the gating system and the ingate velocities for "
            "the casting model and the mold top of the project, with the inputs of a TOML file. "
            "No input has a default, except that the gate level is that of the parting plane "
            "of the project when the file gives none. The model is not validated against "
            "measured pours. The project file is not changed."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file (not changed)")
    parser.add_argument(
        "--inputs", required=True, metavar="FILE", help="the TOML file with the inputs, in SI units"
    )
    parser.add_argument(
        "--json",
        metavar="PATH",
        help=(
            "also write the result as JSON, in SI units, with the inputs, the warnings and the "
            "source keys"
        ),
    )
    parser.add_argument(
        "--html",
        metavar="PATH",
        help=(
            "also write the calculation as one self-contained HTML page, with the inputs, the "
            "warnings, the sources and the limits of the model"
        ),
    )
    parser.add_argument(
        "--pdf",
        metavar="PATH",
        help=(
            "also write the content of that page as a draft PDF, with the exact SI values in the "
            "text"
        ),
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite the JSON, HTML or PDF file if it exists"
    )
    parser.set_defaults(handler=run_gating)


@dataclass(frozen=True)
class _ProjectGating:
    """A calculation for the model of a project, and what it was made with."""

    inputs: GatingInputs
    result: Result[GatingCalculation]
    imported: ImportResult
    mold_top: MoldOrientation
    gate_level_source: str
    """A key of :data:`_GATE_LEVEL_SOURCES`."""


def _read_inputs(inputs_path: Path) -> GatingInputFile:
    from mrfoundry.app.gating_input_file import GatingInputFileError, read_gating_input_file

    try:
        return read_gating_input_file(inputs_path)
    except GatingInputFileError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()


def _calculate(
    loaded: LoadedProject,
    given: GatingInputFile,
    project: Path,
    inputs_path: Path,
    err: TextIO,
) -> _ProjectGating:
    """Calculate for ``loaded`` with the content ``given`` of the input file.

    ``project`` and ``inputs_path`` are the two files; the errors name them.
    """
    from mrfoundry.app.gating_input_file import same_mold_top
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.workflow import calculate_gating, import_casting_model_from_project

    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model")
    if reference.mold_orientation is None:
        raise ValueError(
            "the project has no mold top, which the levels are measured along: set it with "
            f"mrf set-mold {project} --top AXIS"
        )
    mold_top = reference.mold_orientation
    if given.mold_top is not None and not same_mold_top(given.mold_top, mold_top):
        entered, present = _mold_top_text(given.mold_top), _mold_top_text(mold_top)
        if entered == present:  # they differ only in digits that are not shown
            entered, present = str(given.mold_top.up), str(mold_top.up)
        raise ValueError(
            f"{inputs_path}: mold_top: the levels were entered for the mold top {entered}, but the "
            f"mold top of the project is {present}, where the same numbers mean other heights in "
            f"the casting: correct the levels and set mold_top = {list(mold_top.up)}"
        )
    plane = reference.parting_plane
    if given.gate_level_m is None and plane is None:
        raise ValueError(
            f"no gate level: give gate_level_m in {inputs_path}, or set the parting plane of the "
            f"project with mrf set-mold {project} --parting-height MM"
        )
    inputs = given.to_inputs(gate_level_if_absent_m=None if plane is None else plane.offset_m)
    gate_level_source = "parting_plane" if given.gate_level_m is None else "input_file"

    print_progress("reading the casting model of the project...", err)
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    print_progress("calculating the gating system...", err)
    try:
        result = calculate_gating(imported.mesh, mold_top.up, inputs)
    except ValueError as exc:
        raise ValueError(
            f"gating calculation with {inputs_path}: {_with_file_keys(str(exc))}"
        ) from exc
    return _ProjectGating(
        inputs=inputs,
        result=result,
        imported=imported,
        mold_top=mold_top,
        gate_level_source=gate_level_source,
    )


def require_other_than_inputs(output: Path, inputs_path: Path) -> None:
    """Refuse to write the report over the input file of its gating calculation."""
    if _same_file(output, inputs_path):
        raise ValueError(f"the report file must differ from the input file: {output}")


def gating_for_report(
    loaded: LoadedProject,
    *,
    project: Path,
    inputs_path: Path,
    warning_lines: list[str],
    err: TextIO,
) -> ReportedGating:
    """Calculate as ``mrf gating`` does, with its errors, for the report of ``loaded``.

    ``project`` is the file ``loaded`` was read from; errors name it. The lines that ``mrf gating``
    prints for the warnings are added to ``warning_lines``, to print once the report is written.
    """
    from mrfoundry.report import ReportedGating

    done = _calculate(loaded, _read_inputs(inputs_path), project, inputs_path, err)
    warning_lines += _warning_lines([*done.imported.warnings, *done.result.warnings])
    return ReportedGating(
        inputs=done.inputs,
        result=done.result,
        # A name that is not valid text could not be written to the report.
        input_file=os.fsencode(inputs_path.name).decode("utf-8", "replace"),
        mold_top=done.mold_top,
        gate_level_source=_GATE_LEVEL_SOURCES[done.gate_level_source],
        model_sha256=done.imported.sha256,
        model_length_unit=done.imported.source_unit,
        model_scale_to_m=done.imported.scale_to_m,
    )


def run_gating(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf gating``; errors are raised as the exceptions ``cli.main`` reports."""
    from mrfoundry.app.feeding_zone_rows import MISSING_ASCII
    from mrfoundry.app.gating_rows import gating_rows
    from mrfoundry.app.report_export import write_report_bytes
    from mrfoundry.report.gating_page import render_gating_page

    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there).
    project, inputs_path = Path(args.project), Path(args.inputs)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    paths = {
        kind: Path(path)
        for kind, path in (("JSON", args.json), ("HTML", args.html), ("PDF", args.pdf))
        if path is not None
    }
    for kind, output in paths.items():
        _require_replaceable(kind, output, project, inputs_path, overwrite=args.force)
    for (first_kind, first), (kind, output) in combinations(paths.items(), 2):
        if _same_file(first, output):
            raise ValueError(f"the {kind} file must differ from the {first_kind} file: {output}")

    given = _read_inputs(inputs_path)
    loaded = load_project(project)
    done = _calculate(loaded, given, project, inputs_path, err)
    inputs, result, imported = done.inputs, done.result, done.imported
    mold_top, gate_level_source = done.mold_top, done.gate_level_source
    reference = loaded.project.casting_model
    assert reference is not None  # the calculation needs its model

    rows = gating_rows(result.value, missing=MISSING_ASCII)
    # Every text is made before the first one is printed, so an error leaves no partial output.
    mold_top_text = _mold_top_text(mold_top)
    import_warnings = [warning.message for warning in imported.warnings]
    unit_assumed = unit_was_assumed(loaded, imported)
    warning_lines = _warning_lines([*imported.warnings, *result.warnings])
    lines = gating_lines(
        rows,
        inputs=inputs,
        mold_top_text=mold_top_text,
        gate_level_source=gate_level_source,
        source_keys=result.source_keys,
        warning_count=len(warning_lines),
    )
    versions = build_versions()
    render_page = partial(
        render_gating_page,
        inputs,
        result,
        project_name=loaded.project.name,
        model_path=reference.path,
        model_sha256=imported.sha256,
        model_length_unit=imported.source_unit,
        model_scale_to_m=imported.scale_to_m,
        model_unit_assumed=unit_assumed,
        mold_top=mold_top_text,
        gate_level_source=_GATE_LEVEL_SOURCES[gate_level_source],
        build_commit=versions[BUILD_COMMIT_KEY],
        app_version=versions[APP_VERSION_KEY],
        import_warnings=import_warnings,
    )
    contents: dict[str, bytes] = {}
    if "JSON" in paths:
        contents["JSON"] = gating_json(
            rows,
            project_name=loaded.project.name,
            model_path=reference.path,
            model_sha256=imported.sha256,
            model_length_unit=imported.source_unit,
            model_scale_to_m=imported.scale_to_m,
            model_unit_assumed=unit_assumed,
            build_commit=versions[BUILD_COMMIT_KEY],
            app_version=versions[APP_VERSION_KEY],
            inputs=inputs,
            gate_level_source=gate_level_source,
            mold_top=mold_top.up,
            source_keys=result.source_keys,
            import_warnings=import_warnings,
            warnings=result.warnings,
        ).encode("utf-8")
    if "HTML" in paths:
        contents["HTML"] = render_page().encode("utf-8")
    if "PDF" in paths:
        contents["PDF"] = _pdf_bytes(render_page(for_print=True))
    written: list[str] = []
    for kind, path in paths.items():
        try:
            write_report_bytes(path, contents[kind], error_prefix=f"cannot write the {kind} file: ")
        except OSError as exc:
            if not written:
                raise
            reason = f"{exc.strerror or exc} ({'; '.join(written)})"
            raise type(exc)(exc.errno, reason, os.fspath(path)) from exc
        written.append(f"the {kind} file was written: {path}")
        lines.append(f"wrote {path}")
    for line in lines:
        print(line, file=out)
    for line in warning_lines:
        print(line, file=err)
    return EXIT_OK


def _warning_lines(warnings: Sequence[ImportWarning | RuleWarning]) -> list[str]:
    """One line per warning, with its code before the text when another warning has the same text.

    A rule can give one text with two codes, as for the choke formula in a permanent mold. The
    values without a source share one line.
    """
    lines = warning_texts_with_one_source_line(warnings, _source_fields(), remedy=_SOURCE_REMEDY)
    count = Counter(text for _, text in lines)
    return [
        f"warning: {code}: {text}" if count[text] > 1 else f"warning: {text}"
        for code, text in lines
    ]


def _source_fields() -> dict[str, tuple[str, str]]:
    """For the quantity of a warning about a missing source: the name of the value on its ``input``
    line and its field in the input file, which has the ``source_keys``."""
    from mrfoundry.rules import gating as rules
    from mrfoundry.workflow import gating as workflow

    return {
        workflow.DENSITY_LIQUID_QUANTITY: ("liquid density", "density_liquid_kg_per_m3"),
        workflow.DENSITY_SOLID_QUANTITY: ("solid density", "density_solid_kg_per_m3"),
        rules.LOSS_COEFFICIENT_QUANTITY: ("loss coefficient mu", "loss_coefficient"),
        rules.GRAVITY_QUANTITY: ("gravity g", "gravity_m_per_s2"),
        rules.POUR_TIME_COEFFICIENT_QUANTITY: (
            "pour time coefficient s",
            "pour_time.sqrt_mass.coefficient_s_per_sqrt_kg",
        ),
        rules.POUR_TIME_CHART_QUANTITY: ("pour time chart", "pour_time.chart"),
        rules.GATING_RATIO_QUANTITY: ("gating ratio", "gating_ratio"),
        rules.VELOCITY_LIMIT_QUANTITY: (
            "ingate velocity limit",
            "velocity_limit.velocity_limit_m_per_s",
        ),
        rules.FILTER_CAPACITY_QUANTITY: ("filter capacity", "filters.capacity_kg_per_m2"),
        rules.FILTER_TO_CHOKE_RATIO_QUANTITY: (
            "filter area over the choke area",
            "filters.filter_to_choke_ratio",
        ),
    }


def _pdf_bytes(page: str) -> bytes:
    """The draft PDF of ``page``. Without the Qt libraries or a font the error is a ``ValueError``,
    which ``cli.main`` reports like any other."""
    from mrfoundry.app.report_export import (
        PdfFontsMissingError,
        PdfQtMissingError,
        render_pdf_bytes,
    )

    try:
        return render_pdf_bytes(page, subject="the PDF file")
    except (PdfFontsMissingError, PdfQtMissingError) as exc:
        raise ValueError(str(exc)) from exc


def _with_file_keys(message: str) -> str:
    """An error of the calculation with the keys of the input file in place of its parameters.

    Only names and entry numbers change; a message without a known name stays as it is. The checks
    themselves are only in the calculation.
    """
    keys, entries = dict(_FILE_KEYS), dict(_FILE_ENTRIES)
    # The calculation has one name for an entered and a calculated pour time or ingate area. An
    # input is never "outside the normal range", so that text marks the calculated one.
    if _NOT_REPRESENTABLE in message:
        keys["pour_time_s"] = "the calculated pour time"
        entries["ingate_areas_m2[{}]"] = "the calculated area of ingate {}"
    else:
        keys["pour_time_s"] = "pour_time.manual.pour_time_s"
        entries["ingate_areas_m2[{}]"] = "ingates[{}].area_m2"
    for name, key in entries.items():
        before = re.escape(name).replace(re.escape("{}"), r"(\d+)")
        # Every piece of the split is text, entry number, text, ...; the text stays.
        pieces = re.split(rf"\b{before}", message)
        pieces[1::2] = [key.format(int(index) + 1) for index in pieces[1::2]]
        message = "".join(pieces)
    # In one pass, so that a name inside a key that was just put in is not replaced again.
    names = "|".join(re.escape(name) for name in keys)
    return re.sub(rf"(?<!\w)(?:{names})(?!\w)", lambda found: keys[found[0]], message)


def _same_file(first: Path, second: Path) -> bool:
    """Whether a write to either path would go to the same file; neither has to exist."""
    if path_exists(first) and path_exists(second):
        return first.samefile(second)
    names = (os.path.normcase(os.path.realpath(path)) for path in (first, second))
    return next(names) == next(names)


def _require_replaceable(
    kind: str, output: Path, project: Path, inputs_path: Path, *, overwrite: bool
) -> None:
    """Refuse a path that cannot be written, a file the command reads, the name of a project, and
    an existing file without ``overwrite``."""
    require_output_folder(output)
    exists = path_exists(output)
    for name, path in (("project", project), ("input", inputs_path)):
        if exists and path_exists(path) and output.samefile(path):
            raise ValueError(f"the {kind} file must differ from the {name} file: {output}")
    # Before the check for an existing file, whose message suggests --force.
    if writes_to_project_name(output):
        raise ValueError(
            f"the {kind} file cannot end in .mrcast, the suffix of a project (nor be a link to "
            f"such a file): {output}"
        )
    if exists and not overwrite:
        raise FileExistsError(f"{kind} file already exists: {output} (use --force)")


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


def gating_lines(
    rows: GatingRows,
    *,
    inputs: GatingInputs,
    mold_top_text: str,
    gate_level_source: str,
    source_keys: Iterable[str],
    warning_count: int,
) -> list[str]:
    """The printed lines of a result, one per row, without its warnings (only counted).

    ``inputs`` are those the result was calculated with.
    """
    lines = [
        f"model: {NOT_VALIDATED}",
        f"stored: {NOT_STORED}",
        f"mold top: {mold_top_text}",
        f"reference gate level from: {_GATE_LEVEL_SOURCES[gate_level_source]}",
        f"pour time method: {_POUR_TIME_METHODS[rows.pour_time_method]}",
    ]
    if rows.choke_element is not None:
        lines.append(f"choke by the gating ratio: {CHOKE_ELEMENT_WORDS[rows.choke_element]}")
    if rows.governing_filter_criterion is not None:
        criterion = FILTER_CRITERION_WORDS[rows.governing_filter_criterion]
        lines.append(f"required filter area from: {criterion}")
    lines += _input_lines(
        inputs,
        sizing_used=rows.missing_sizing is None,
        left_out=[ingate.left_out for ingate in rows.ingates],
    )
    lines += [f"{_label(row)}: {_shown(row.cell)}" for row in rows.rows]
    lines += [f"ingate {ingate.number}: {_ingate_text(ingate)}" for ingate in rows.ingates]
    if rows.missing_sizing is not None:
        lines.append(
            "not calculated: pour time, flow, choke, areas, ingate velocities and filters "
            f"({_MISSING_SIZING[rows.missing_sizing]}; see the warnings)"
        )
    lines.append(f"source keys: {', '.join(source_keys) or 'none'}")
    lines.append(f"warnings: {warning_count}")
    return lines


def _label(row: GatingRow) -> str:
    number = "" if row.number is None else f" {row.number}"
    comparison = " (for comparison only)" if row.comparison else ""
    return f"{_LABELS[row.quantity]}{number}{comparison}"


def _shown(cell: GatingCell) -> str:
    return f"{cell.text} {cell.unit}".rstrip()


def _ingate_text(ingate: IngateRow) -> str:
    parts = [f"moved {_shown(ingate.snap_distance)} to the casting surface"]
    parts += [
        f"{name} {_shown(cell)}"
        for name, cell in (
            ("level above the reference gate level", ingate.level_above_gate),
            ("area", ingate.area),
            ("mean flow", ingate.flow),
            ("mean velocity", ingate.velocity),
            ("velocity limit", ingate.velocity_limit),
        )
        if cell.value_si is not None
    ]
    if ingate.exceeds_limit is not None:
        parts.append("above the limit" if ingate.exceeds_limit else "within the limit")
    if ingate.left_out:
        parts.append("left out: not below the metal level")
    return ", ".join(parts)


def _input_lines(inputs: GatingInputs, *, sizing_used: bool, left_out: Sequence[bool]) -> list[str]:
    """The inputs that are not among the rows of the result: those have the levels, the gating mass
    and an entered pour time.

    Without ``sizing_used`` the steps after the pour time did not run, so their inputs are marked.
    ``left_out`` says which ingates the calculation leaves out: the area of such an ingate is
    marked, and with all of them left out also the velocity limit and the flow split.
    """
    mu, ratio, limit = inputs.loss_coefficient, inputs.gating_ratio, inputs.velocity_limit
    head_method = (
        "effective-head method not stated"
        if mu.effective_head_method is None
        else f"determined with the effective head {HEAD_METHOD_WORDS[mu.effective_head_method]}"
    )
    mu_range = "" if mu.valid_range is None else f", valid range {mu.valid_range.format_bounds()}"
    verified = "verified" if limit.verified else "not verified"
    for_sizing = [
        ("liquid density", _number(inputs.density_liquid_kg_per_m3.value, _DENSITY_UNIT)),
        ("loss coefficient mu", f"{_number(mu.value)}{mu_range}, {head_method}"),
        ("gravity g", _number(inputs.gravity_m_per_s2.value, _GRAVITY_UNIT)),
        ("mold class", MOLD_CLASS_WORDS[inputs.mold_class]),
        (
            "gating ratio",
            f"{' : '.join(_number(part) for part in ratio.ratio)} "
            f"(sprue bottom : runner : ingates), {SYSTEM_TYPE_WORDS[ratio.system_type]}",
        ),
    ]
    for_velocities = [
        (
            "ingate velocity limit",
            f"{_number(limit.velocity_limit_m_per_s.value, _VELOCITY_UNIT)}, {verified}",
        ),
    ]
    velocities_used = sizing_used and not all(left_out)
    if inputs.flow_split is not None:
        for_velocities.append(
            ("flow split", ", ".join(_number(part) for part in inputs.flow_split))
        )
    elif velocities_used:
        for_velocities.append(("flow split", "not given, in proportion to the ingate areas"))
    always = [
        ("solid density", _number(inputs.density_solid_kg_per_m3.value, _DENSITY_UNIT)),
        *(
            (f"riser volume {number}", _number(m3_to_cm3(volume_m3), "cm3"))
            for number, volume_m3 in enumerate(inputs.riser_volumes_m3, start=1)
        ),
        *_pour_time_texts(inputs.pour_time),
        *(
            (f"ingate {number}", _ingate_input_text(ingate, area_used=sizing_used and not out))
            for number, (ingate, out) in enumerate(
                zip(inputs.ingates, left_out, strict=True), start=1
            )
        ),
    ]
    return [
        f"input {label}{'' if used else ' (not used)'}: {text}"
        for texts, used in (
            (for_sizing, sizing_used),
            (for_velocities, velocities_used),
            (_filter_texts(inputs.filters), sizing_used),
            (always, True),
        )
        for label, text in texts
    ]


def _number(value: float, unit: str = "") -> str:
    """An input in ``unit``, as entered."""
    return f"{format_significant(display_zero(value), _INPUT_DIGITS)} {unit}".rstrip()


def _filter_texts(filters: FilterInput | None) -> list[tuple[str, str]]:
    if filters is None:
        return []
    texts = [("number of filters", str(filters.count))]
    if filters.capacity_kg_per_m2 is not None:
        capacity = _number(filters.capacity_kg_per_m2.value, _CAPACITY_UNIT)
        texts.append(("filter capacity", capacity))
    if filters.filter_to_choke_ratio is not None:
        ratio = _number(filters.filter_to_choke_ratio.value)
        texts.append(("filter area over the choke area", ratio))
    return texts


def _pour_time_texts(pour_time: PourTimeInput) -> list[tuple[str, str]]:
    """The parameter of the pour time method; an entered pour time is a row of the result."""
    from mrfoundry.workflow import ChartPourTime, SqrtMassPourTime

    if isinstance(pour_time, SqrtMassPourTime):
        coefficient = _number(pour_time.coefficient_s_per_sqrt_kg.value, SQRT_MASS_COEFFICIENT_UNIT)
        basis = MASS_BASIS_WORDS[pour_time.mass_basis]
        return [("pour time coefficient s", f"{coefficient}, for the {basis}")]
    if isinstance(pour_time, ChartPourTime):
        chart = pour_time.chart
        points = ", ".join(
            f"{_number(time, chart.y_unit)} at {_number(mass, chart.x_unit)}"
            for mass, time in zip(chart.x, chart.y, strict=True)
        )
        return [("pour time chart", f"{points}, for the {MASS_BASIS_WORDS[pour_time.mass_basis]}")]
    return []


def _ingate_input_text(ingate: IngateInput, *, area_used: bool) -> str:
    point = ", ".join(
        _number(m_to_mm(display_zero(coordinate_m, LENGTH_ZERO_BELOW_M)))
        for coordinate_m in ingate.point_m
    )
    text = f"point ({point}) mm"
    if ingate.area_m2 is not None:
        mark = "" if area_used else " (not used)"
        return f"{text}, area {_number(m2_to_cm2(ingate.area_m2), 'cm2')}{mark}"
    return f"{text}, area from the gating ratio" if area_used else text


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def gating_json(
    rows: GatingRows,
    *,
    project_name: str,
    model_path: str,
    model_sha256: str,
    model_length_unit: str,
    model_scale_to_m: float,
    model_unit_assumed: bool,
    build_commit: str,
    app_version: str,
    inputs: GatingInputs,
    gate_level_source: str,
    mold_top: Iterable[float],
    source_keys: Iterable[str],
    import_warnings: Iterable[str],
    warnings: Iterable[RuleWarning],
) -> str:
    """The result as a JSON object (ASCII) and a newline.

    A value is ``{"value": ..., "unit": ...}`` in SI and not rounded; unit ``"1"`` is a number
    without a unit, and ``null`` a value that does not exist or is not finite. In the
    ``valid_range`` of a warning, ``null`` is an open end. ``snap_distance`` is the distance the
    point of an ingate was moved to the casting surface. ``inputs`` has the inputs that are
    not in ``values`` (:func:`_json_inputs`). ``casting_model`` is the file the calculation was made
    with: its path in the project, the SHA-256 of its content, the length unit it was read in,
    whether the import assumed that unit, and the length of one such unit. ``program`` is the
    program that calculated.
    """
    document = {
        "project_name": project_name,
        "casting_model": {
            "path": model_path,
            "sha256": model_sha256,
            "length_unit": model_length_unit,
            "length_unit_assumed": model_unit_assumed,
            "scale_to_meters": {"value": model_scale_to_m, "unit": "m"},
        },
        "program": {"build_commit": build_commit, "app_version": app_version},
        "model": NOT_VALIDATED,
        "validated_against_measured_pours": False,
        "stored_in_project": False,
        "mold_top": list(mold_top),
        "gate_level_source": gate_level_source,
        "pour_time_method": rows.pour_time_method.value,
        "choke_element_by_gating_ratio": rows.choke_element,
        "governing_filter_criterion": rows.governing_filter_criterion,
        "missing_sizing": None if rows.missing_sizing is None else rows.missing_sizing.value,
        "inputs": _json_inputs(
            inputs,
            sizing_used=rows.missing_sizing is None,
            left_out=[ingate.left_out for ingate in rows.ingates],
        ),
        "values": [
            {
                "group": row.group.value,
                "quantity": row.quantity.value,
                "number": row.number,
                "comparison_only": row.comparison,
                **_json_cell(row.cell),
            }
            for row in rows.rows
        ],
        "ingates": [
            {
                "number": ingate.number,
                "snap_distance": _json_cell(ingate.snap_distance),
                "level_above_gate": _json_cell(ingate.level_above_gate),
                "area": _json_cell(ingate.area),
                "flow": _json_cell(ingate.flow),
                "velocity": _json_cell(ingate.velocity),
                "velocity_limit": _json_cell(ingate.velocity_limit),
                "exceeds_limit": ingate.exceeds_limit,
                "left_out": ingate.left_out,
            }
            for ingate in rows.ingates
        ],
        "import_warnings": list(import_warnings),
        "warnings": [_json_warning(warning) for warning in warnings],
        "source_keys": list(source_keys),
    }
    return json.dumps(document, indent=2, allow_nan=False) + "\n"


def _json_cell(cell: GatingCell) -> dict[str, object]:
    return {"value": _finite_or_none(cell.value_si), "unit": cell.si_unit}


def _json_inputs(
    inputs: GatingInputs, *, sizing_used: bool, left_out: Sequence[bool]
) -> dict[str, object]:
    """The inputs of :func:`_input_lines` and an entered pour time, in SI and not rounded, with
    their source keys.

    ``used`` is ``false`` for an input of the steps that did not run, for the area of an ingate
    that is ``left_out`` and, with all of them left out, for the velocity limit and the flow
    split. ``null`` is an input that was not given.
    """
    mu, ratio, limit = inputs.loss_coefficient, inputs.gating_ratio, inputs.velocity_limit
    filters = inputs.filters
    velocities_used = sizing_used and not all(left_out)
    return {
        "density_liquid": _json_sourced(
            inputs.density_liquid_kg_per_m3, _DENSITY_UNIT, used=sizing_used
        ),
        "loss_coefficient": {
            "value": mu.value,
            "unit": "1",
            "valid_range": _json_range(mu.valid_range),
            "effective_head_method": mu.effective_head_method,
            "source_keys": list(mu.source_keys),
            "used": sizing_used,
        },
        "gravity": _json_sourced(inputs.gravity_m_per_s2, _GRAVITY_UNIT, used=sizing_used),
        "mold_class": {"value": str(inputs.mold_class), "used": sizing_used},
        "gating_ratio": {
            "value": list(ratio.ratio),
            "unit": "1",
            "system_type": str(ratio.system_type),
            "source_keys": list(ratio.source_keys),
            "used": sizing_used,
        },
        "velocity_limit": {
            **_json_sourced(limit.velocity_limit_m_per_s, _VELOCITY_UNIT, used=velocities_used),
            "verified": limit.verified,
        },
        "flow_split": None
        if inputs.flow_split is None
        else {"value": list(inputs.flow_split), "unit": "1", "used": velocities_used},
        "filters": None
        if filters is None
        else {
            "count": filters.count,
            "capacity": None
            if filters.capacity_kg_per_m2 is None
            else _json_sourced(filters.capacity_kg_per_m2, _CAPACITY_UNIT, used=sizing_used),
            "filter_to_choke_ratio": None
            if filters.filter_to_choke_ratio is None
            else _json_sourced(filters.filter_to_choke_ratio, "1", used=sizing_used),
            "used": sizing_used,
        },
        "density_solid": _json_sourced(inputs.density_solid_kg_per_m3, _DENSITY_UNIT, used=True),
        "riser_volumes": {"value": list(inputs.riser_volumes_m3), "unit": "m3", "used": True},
        "pour_time": _json_pour_time(inputs.pour_time),
        "ingates": [
            {
                "number": number,
                "point": {"value": list(ingate.point_m), "unit": "m", "used": True},
                "area": None
                if ingate.area_m2 is None
                else {"value": ingate.area_m2, "unit": "m2", "used": sizing_used and not out},
            }
            for number, (ingate, out) in enumerate(
                zip(inputs.ingates, left_out, strict=True), start=1
            )
        ],
    }


def _json_sourced(parameter: SourcedValue, unit: str, *, used: bool) -> dict[str, object]:
    return {
        "value": parameter.value,
        "unit": unit,
        "source_keys": list(parameter.source_keys),
        "used": used,
    }


def _json_pour_time(pour_time: PourTimeInput) -> dict[str, object]:
    """The parameter of the pour time method, which ``pour_time_method`` names."""
    from mrfoundry.workflow import ChartPourTime, SqrtMassPourTime

    if isinstance(pour_time, SqrtMassPourTime):
        coefficient = pour_time.coefficient_s_per_sqrt_kg
        return {
            "coefficient": _json_sourced(coefficient, SQRT_MASS_COEFFICIENT_UNIT, used=True),
            "mass_basis": str(pour_time.mass_basis),
        }
    if isinstance(pour_time, ChartPourTime):
        chart = pour_time.chart
        return {
            "chart": {
                "mass": {"value": list(chart.x), "unit": chart.x_unit},
                "pour_time": {"value": list(chart.y), "unit": chart.y_unit},
                "source_keys": list(pour_time.source_keys),
                "used": True,
            },
            "mass_basis": str(pour_time.mass_basis),
        }
    return {"entered": {"value": pour_time.pour_time_s, "unit": "s", "used": True}}


def _json_range(valid: ValidityRange | None) -> dict[str, object] | None:
    if valid is None:
        return None
    return {
        "min": _finite_or_none(valid.min),
        "max": _finite_or_none(valid.max),
        "unit": valid.unit,
    }


def _json_warning(warning: RuleWarning) -> dict[str, object]:
    return {
        "code": warning.code.value,
        "message": warning.message,
        "quantity": warning.quantity,
        "value": _finite_or_none(warning.value),
        "valid_range": _json_range(warning.valid_range),
    }


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None
