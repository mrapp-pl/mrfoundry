"""Self-contained HTML report of a ``.mrcast`` project and its stored analyses.

The report is one HTML document with inline CSS: no network access, no scripts. Every
number comes from the stored records of the project; nothing is recomputed. The only
arithmetic is the unit conversion of lengths from meters (the stored SI unit) to
millimeters (the display unit of the app and the CLI). The exact SI value of every
converted length is kept in a ``data-si`` attribute.

All text that comes from the project file goes through :func:`escape_bidi_closed`, which
escapes it for HTML, closes every bidi scope it leaves open and drops every bidi closer
(PDF or PDI) that does not close a scope the text opened itself.

This first version covers what exists today: the project, the import provenance and the
distance analyses. The plan also asks for the source key and validity range of every
number; where no source key is known the report says so (``TODO(source)``) instead of
inventing one.

A project does not store a gating calculation. The caller can pass one
(:class:`ReportedGating`); it is then a section of its own, which says that it is not stored.
"""

import errno
import hashlib
import html
import json
import math
import os
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal
from importlib import metadata
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    PLAIN_DECIMAL_MAX,
    VECTOR_COMPONENT_ZERO_BELOW,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.project import (
    UNIT_LENGTH_TOLERANCE,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    FeedingZonesRecord,
    LoadedProject,
    ModulusRecord,
    MoldOrientation,
    ProvenanceStep,
    load_project_bytes,
)
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY
from mrfoundry.report.digits import format_with_uncertainty_mm

# The gating section imports the helpers of this module, and the workflow package takes time to
# load, so both are imported only when a report has a gating calculation.
if TYPE_CHECKING:
    from mrfoundry.core.validity import Result
    from mrfoundry.workflow.gating import GatingCalculation, GatingInputs

__all__ = [
    "SOURCE_KEYS",
    "ReportedGating",
    "escape_bidi_closed",
    "render_html",
    "render_project_file",
]

# Source key (an entry of docs/theory/refs.bib) per method-derived quantity, keyed by
# ``(quantity, method id)``. The method id is the stable identifier of the method and its
# version (``"<analysis name>@<version>"`` or ``"<modulus method>@<version>"``), never the
# display label, so a new method or version does not inherit the key of an older one.
# Empty: refs.bib has no entry yet, and a key is never invented. A test checks that every
# key listed here exists in refs.bib.
SOURCE_KEYS: dict[tuple[str, str], str] = {}

# Suffixes, in lower case, of the files under ``cad/`` that count as a solid. The same set as
# ``mrfoundry.cad.STEP_SUFFIXES``, which this package must not import; a test compares them.
_STEP_SUFFIXES: Final = frozenset({".step", ".stp"})

_CSS = """
body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b;
overflow-wrap:anywhere}
h1{margin-bottom:.2rem}h2{margin-top:2rem;border-bottom:2px solid #ccc;padding-bottom:.2rem}
table{border-collapse:collapse;width:100%;margin:.5rem 0}
th,td{text-align:left;padding:.25rem .6rem;border-bottom:1px solid #ddd;vertical-align:top}
th{width:16rem;font-weight:600}
code{font-family:ui-monospace,monospace;font-size:.9em;word-break:break-all}
.warnings{border:3px solid #b00020;background:#fdecea;padding:.5rem 1rem;margin:1rem 0}
.warnings h3{color:#b00020;margin:.2rem 0}
.ok{color:#1b5e20}.note{color:#555;font-size:.9em}
pre{background:#f5f5f5;padding:.5rem;overflow-x:auto}
"""

# Screen only: text may wrap anywhere (``overflow-wrap`` above), so on a narrow screen a fixed
# label column would squeeze the value column to a few characters. Without any width a long value
# squeezes the labels instead, until they break inside a word. So a label, the only ``<th>`` of its
# row, keeps the width of its longest usual word, and its value, the only ``<td>``, that of a usual
# number: the label would take the width from it, until a number breaks between its digits. Longer
# text, such as a file name, still wraps anywhere and cannot widen the page.
# Left out of the print variant because Qt's QTextDocument applies a ``screen`` media rule without
# its width test, which would change the PDF.
_SCREEN_CSS = (
    "@media screen and (max-width:40rem){th{width:auto}"
    "th:only-of-type{min-width:7.5rem}td:only-of-type{min-width:5rem}}\n"
)

# Browser print only (a browser's own "Print" of the HTML report): a table row or a single warning
# is not split across pages, and a heading stays on the page of the content after it. A red warning
# block can go on over the next page: it is a table with one row, so the rule of the rows is taken
# back for it. Moved as a whole, a long block left the page before it nearly empty (#3167). Each
# rule is given twice, as ``break-*`` and as the older ``page-break-*`` that older browsers read.
# Left out of the print variant (the source of the PDF) so its output stays as before. A closed
# ``<details>`` (the grid provenance) prints as its summary line only: CSS cannot open it.
_BROWSER_PRINT_CSS = (
    "@media print{tr,.warnings li{break-inside:avoid;page-break-inside:avoid}"
    ".warnings tr{break-inside:auto;page-break-inside:auto}"
    "h1,h2,h3,h4{break-after:avoid;page-break-after:avoid}}\n"
)

# Print only: Qt's QTextDocument reads a ``rem`` length as zero, so the ``th,td`` padding of
# ``_CSS`` would leave the PDF cells without padding (and override the ``cellpadding`` of
# ``_table_open``). The same padding in ``em``, which Qt understands, keeps the columns apart.
# The ``body`` margin and padding of ``_CSS`` would move the tables, but not the paragraphs, in
# from the page margins that the PDF renderer sets.
_PRINT_CSS = "body{margin:0;padding:0}\nth,td{padding:.25em .6em}\n"

# True while a print rendering (``render_html(for_print=True)``) is being built; read by the
# small formatting helpers so the flag need not be threaded through every section.
_FOR_PRINT: ContextVar[bool] = ContextVar("mrf_report_for_print", default=False)

# The modulus method version of the program that renders the report, or ``None`` when the caller
# gave none (the report then has no note about another version). Set by ``render_html``.
_CURRENT_MODULUS_VERSION: ContextVar[str | None] = ContextVar(
    "mrf_report_current_modulus_version", default=None
)

# The version of the distance analysis of that program, or ``None`` (then no note), as above.
_CURRENT_ANALYSIS_VERSION: ContextVar[str | None] = ContextVar(
    "mrf_report_current_analysis_version", default=None
)

# Tells whether an analysis was stored before the import turned wrongly facing triangles, or
# ``None`` (then no note). The versions of the voxel grid are known to the caller, not here.
_PREDATES_TRIANGLE_REPAIR: ContextVar[Callable[[AnalysisRecord], bool] | None] = ContextVar(
    "mrf_report_predates_triangle_repair", default=None
)

# Tells whether a check of the voxel grid was added after an analysis was stored, or ``None`` (then
# no note), as above.
_PREDATES_GRID_CHECKS: ContextVar[Callable[[AnalysisRecord], bool] | None] = ContextVar(
    "mrf_report_predates_grid_checks", default=None
)

# The number in the report of the analysis that the notes about an older one name, or ``None``
# (then they ask for a new one). Which analysis is current is known to the caller, not here.
_CURRENT_ANALYSIS_NUMBER: ContextVar[int | None] = ContextVar(
    "mrf_report_current_analysis_number", default=None
)

# SHA-256 (hex) of each archive member already hashed in the current ``render_html`` call, keyed
# by member name. Several analyses usually refer to the same (often large) model file, and the
# summary, each analysis section and the hash table all show its hash; the cache hashes every
# member at most once per report. ``None`` outside a rendering.
_MEMBER_DIGESTS: ContextVar[dict[str, str] | None] = ContextVar(
    "mrf_report_member_digests", default=None
)


@dataclass(frozen=True, kw_only=True)
class ReportedGating:
    """A gating calculation that the report shows beside what the project stores.

    The calculation does not record its model or the mold top, so the caller names both.
    """

    inputs: "GatingInputs"
    """The inputs the calculation was made with."""
    result: "Result[GatingCalculation]"
    """What :func:`~mrfoundry.workflow.gating.calculate_gating` returned for ``inputs``."""
    input_file: str | None
    """The name of the input file the inputs come from; ``None`` for the open window of the app."""
    mold_top: MoldOrientation
    """The mold-top direction the levels were measured along."""
    gate_level_source: str
    """Where the reference gate level comes from, as text: it can be the parting plane of the
    project instead of the input file or the window."""
    model_sha256: str
    """SHA-256 (hex, lower case) of the model file the calculation was made with."""
    model_length_unit: str
    """The length unit that file was read in, for example ``"mm"``."""
    model_scale_to_m: float
    """Length of one ``model_length_unit`` in meters."""


def render_project_file(
    path: str | os.PathLike[str],
    *,
    for_print: bool = False,
    current_modulus_version: str | None = None,
    current_analysis_version: str | None = None,
    predates_triangle_repair: Callable[[AnalysisRecord], bool] | None = None,
    predates_grid_checks: Callable[[AnalysisRecord], bool] | None = None,
    current_analysis_number: int | None = None,
    gating: ReportedGating | None = None,
) -> str:
    """Load the ``.mrcast`` file at ``path`` and return its HTML report.

    ``for_print``, the two current versions, ``predates_triangle_repair``,
    ``predates_grid_checks``, ``current_analysis_number`` and ``gating`` are passed to
    :func:`render_html`.

    The file is read once: the SHA-256 in the report and the rendered project come from
    the same bytes, so a file replaced during the call cannot make them disagree.

    Raises:
        FileNotFoundError: ``path`` does not exist.
        IsADirectoryError: ``path`` is a directory; its ``filename`` is ``path``.
        PermissionError: The file cannot be read (for example, on Windows, while another
            program holds it locked).
        ProjectFileError: The file is not a valid project (see
            :func:`mrfoundry.project.load_project`).
        ValueError, TypeError: ``gating`` does not fit, see :func:`render_html`.
    """
    source = Path(path)
    # Checked up front because Windows reports opening a directory as PermissionError.
    if source.is_dir():
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(source))
    content = source.read_bytes()
    return render_html(
        load_project_bytes(content, name=source),
        project_sha256=hashlib.sha256(content).hexdigest(),
        for_print=for_print,
        current_modulus_version=current_modulus_version,
        current_analysis_version=current_analysis_version,
        predates_triangle_repair=predates_triangle_repair,
        predates_grid_checks=predates_grid_checks,
        current_analysis_number=current_analysis_number,
        gating=gating,
    )


def render_html(
    loaded: LoadedProject,
    *,
    project_sha256: str,
    for_print: bool = False,
    current_modulus_version: str | None = None,
    current_analysis_version: str | None = None,
    predates_triangle_repair: Callable[[AnalysisRecord], bool] | None = None,
    predates_grid_checks: Callable[[AnalysisRecord], bool] | None = None,
    current_analysis_number: int | None = None,
    gating: ReportedGating | None = None,
) -> str:
    """Return the HTML report of ``loaded``.

    ``project_sha256`` is the SHA-256 (hex) of the ``.mrcast`` file as it is on disk; a
    loaded project does not know the bytes of its own file.

    ``for_print`` selects a variant for renderers without tooltips, ``data-si`` or
    ``<details>`` (a PDF): the exact SI value is printed inline after every converted
    number, the grid provenance sits under a normal heading, and tables carry plain cell
    padding and label widths. The default output (``False``) is unchanged.

    ``current_modulus_version`` is the modulus method version of the calling program. A stored
    modulus with an older version gets a note to run the analysis again, one with a newer version a
    note to update the program; the report package does not depend on the analysis package, so the
    caller passes the version. ``None`` (the default) adds no note. ``current_analysis_version`` is
    the same for the version of the distance analysis.

    ``predates_triangle_repair`` tells whether an analysis was stored before the import turned
    triangles that face the wrong way, on a model that has some; such an analysis gets a note to
    run it again. ``None`` (the default) adds no note.

    ``predates_grid_checks`` tells whether a check of the voxel grid was added after an analysis was
    stored, so that a warning can be missing. Such an analysis gets a note to run it again, unless a
    note about another version is there. ``None`` (the default) adds no note.

    ``current_analysis_number`` is the number in the report of an analysis that is current. The
    notes about an older one then name it instead of asking to run the analysis again. ``None`` (the
    default) names none.

    The two versions and ``predates_triangle_repair`` also tell which analyses an older program
    ran; those do not replace the import warnings of the import step. What is ``None`` is not
    checked.

    ``gating`` is a gating calculation to show with its yield. The project does not store it, and
    its section says so. ``None`` (the default) leaves the report as it is without this option.

    Raises:
        ValueError: ``gating`` was calculated for another model file than the one stored in the
            project, or for that file read in another length unit; or its result was not calculated
            from its inputs (see :func:`~mrfoundry.report.gating_section.render_gating_section`).
        TypeError: See the same function.
    """
    token = _FOR_PRINT.set(for_print)
    version_token = _CURRENT_MODULUS_VERSION.set(current_modulus_version)
    analysis_token = _CURRENT_ANALYSIS_VERSION.set(current_analysis_version)
    repair_token = _PREDATES_TRIANGLE_REPAIR.set(predates_triangle_repair)
    checks_token = _PREDATES_GRID_CHECKS.set(predates_grid_checks)
    number_token = _CURRENT_ANALYSIS_NUMBER.set(current_analysis_number)
    digests_token = _MEMBER_DIGESTS.set({})
    try:
        return _render(loaded, project_sha256, gating)
    finally:
        _MEMBER_DIGESTS.reset(digests_token)
        _CURRENT_ANALYSIS_NUMBER.reset(number_token)
        _PREDATES_GRID_CHECKS.reset(checks_token)
        _PREDATES_TRIANGLE_REPAIR.reset(repair_token)
        _CURRENT_ANALYSIS_VERSION.reset(analysis_token)
        _CURRENT_MODULUS_VERSION.reset(version_token)
        _FOR_PRINT.reset(token)


def _render(loaded: LoadedProject, project_sha256: str, gating: ReportedGating | None) -> str:
    project = loaded.project
    if gating is not None:
        _check_gating_model(gating, loaded)
    has_zones = any(record.feeding_zones is not None for record in project.analyses)
    parts = [
        _document_start(f"{_e(project.name)} - mrFOUNDRY report"),
        f"<h1>{_e(project.name)}</h1>",
        '<p class="note">mrFOUNDRY Cast Design - project report. All numbers are read from '
        "the stored records of the project and are not recomputed"
        f"{_not_stored_note(gating=gating is not None, zones=has_zones)} "
        + _units_note()
        + ("" if gating is None else _STORED_VALUES_NOTE_WITH_GATING)
        + "</p>",
        _summary_section(loaded),
        _import_section(loaded),
    ]
    if project.analyses:
        parts.extend(
            _analysis_section(number, record, loaded)
            for number, record in enumerate(project.analyses, start=1)
        )
    else:
        parts.append("<h2>Analyses</h2><p>No analysis is stored in this project.</p>")
    if has_zones:
        from mrfoundry.report.feeding_zones import feeding_zones_sections

        parts.extend(feeding_zones_sections(project.analyses))
    if gating is not None:
        parts.append(_gating_section(gating, loaded))
    parts.extend(
        [
            _assumptions_section(loaded),
            _sources_section(project.analyses, gating),
            _versions_section(loaded),
            _hash_section(loaded, project_sha256),
        ]
    )
    parts.append(_DOCUMENT_END)
    return "\n".join(parts)


def _not_stored_note(*, gating: bool, zones: bool) -> str:
    """What the program computes and this report lacks because the project does not store it.

    It follows "... and are not recomputed". ``gating`` says that the report shows a gating
    calculation, ``zones`` that an analysis of the project stores its feeding zones. Shorten the
    list when a new schema stores one of the others.
    """
    missing = "" if zones else "hot spots, feeding zones, necks, "
    if gating:
        return (
            ', except those of the section "Gating calculation", which the project does not store. '
            f"Apart from that section the report holds only what the project stores: {missing}"
            "feeding routes, solidification times and riser sizes are not stored in the project "
            "and are therefore not in this report."
        )
    return (
        f". The report holds only what the project stores: {missing}feeding routes, "
        "solidification times, riser sizes, gating results and the casting yield are not stored "
        "in the project and are therefore not in this report."
    )


# Follows the note about the units, which speaks of stored values.
_STORED_VALUES_NOTE_WITH_GATING: Final = (
    ' The section "Gating calculation" holds no stored values and has a note of its own.'
)

_DOCUMENT_END: Final = "</body></html>\n"


def _document_start(title: str) -> str:
    """The start of a self-contained page, up to ``<body>``; ``title`` is HTML."""
    css = _PRINT_CSS if _FOR_PRINT.get() else _SCREEN_CSS + _BROWSER_PRINT_CSS
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">\n'
        f"<title>{title}</title>\n<style>{_CSS}{css}</style></head><body>"
    )


# --- sections ---------------------------------------------------------------------------


def _summary_section(loaded: LoadedProject) -> str:
    project = loaded.project
    total = sum(len(a.warnings) for a in project.analyses)
    rows = [
        ("Project name", _e(project.name)),
        ("Schema version", _e(loaded.stored_schema_version)),
        ("Internal units", _e(project.units)),
        ("Created", _e(project.created_at.isoformat())),
        ("Modified", _e(project.modified_at.isoformat())),
        ("Alloy", _e(project.alloy_id) if project.alloy_id else "not set"),
        ("Stored analyses", _exact(len(project.analyses))),
        ("Warnings in all analyses", _exact(total)),
    ]
    stored_zones = [a.feeding_zones for a in project.analyses if a.feeding_zones is not None]
    if stored_zones:
        zone_total = sum(len(zones.warnings) for zones in stored_zones)
        rows.append(("Warnings of all hot spots and feeding zones", _exact(zone_total)))
    # Only when there is something to count, so a clean project reads as before.
    if newer := _newer_import_warnings(loaded):
        count = _exact(len(newer.kept_codes) + len(newer.warnings))
        rows.append(("Import warnings", f"{count} (read again by analysis {newer.number})"))
    elif import_codes := _import_warning_codes(loaded):
        rows.append(("Import warnings", _exact(len(import_codes))))
    if mismatches := sum(_model_hash_mismatch(r, loaded) is not None for r in project.analyses):
        rows.append(("Analyses with a different model hash", _exact(mismatches)))
    return "<h2>Project</h2>" + _table(rows)


def _import_section(loaded: LoadedProject) -> str:
    reference = loaded.project.casting_model
    if reference is None:
        return "<h2>Model import</h2><p>No casting model is imported.</p>"
    rows = [
        ("Model file", f"<code>{_e(reference.path)}</code>"),
        ("Model file SHA-256", _sha(loaded, reference.path)),
        ("Original length unit", _e(reference.original_units)),
        (
            "Scale to meters",
            _exact(
                reference.scale_to_m,
                "m",
                shown=f"{format_significant(reference.scale_to_m, 12)} m",
            )
            + " per original unit",
        ),
        ("Mold top direction", _orientation(reference.mold_orientation)),
        ("Parting plane", _parting_plane(reference)),
    ]
    rows.extend((_cad_label(name), _cad_file(loaded, name)) for name in loaded.cad_files)
    out = ["<h2>Model import</h2>", _table(rows)]
    if import_block := _import_warnings_block(loaded):
        out.append(import_block)
    steps = loaded.provenance.steps
    if steps:
        out.append(
            "<h3>Workflow steps</h3>"
            + _table_open()
            + _header_row(("Step", "Time", "Details"), group_for_pdf=False)
        )
        for step in steps:
            params = ", ".join(_step_parameter(k, v) for k, v in step.parameters.items())
            outputs = ", ".join(_closed(output) for output in step.outputs)
            detail = params + (f"<br>outputs: {_e(outputs)}" if outputs else "")
            out.append(
                f"<tr><td>{_e(step.name)}</td><td>{_e(step.timestamp.isoformat())}</td>"
                f"<td>{detail}</td></tr>"
            )
        out.append("</table>")
    return "\n".join(out)


def _newer_note(method: str, stored: str, current: str) -> str:
    """The note for a result that a later version of the program stored (HTML).

    It does not advise to run the analysis again: that would only add a result of an older
    method.
    """
    return (
        f"computed with a newer version of mrFOUNDRY ({method} v{_e(stored)}, the program that "
        f"made this report has v{_e(current)}); update mrFOUNDRY"
    )


def _new_analysis_advice() -> str:
    """What to do about a result of an older program: use the current analysis or make one."""
    number = _CURRENT_ANALYSIS_NUMBER.get()
    return "run the analysis again" if number is None else f"analysis {number} is current"


def _triangle_repair_note(record: AnalysisRecord) -> list[tuple[str, str]]:
    predates = _PREDATES_TRIANGLE_REPAIR.get()
    if predates is None or not predates(record):
        return []
    first, asking = (
        ("run the analysis again first, and", "the new analysis")
        if _CURRENT_ANALYSIS_NUMBER.get() is None
        else (f"{_new_analysis_advice()};", "that one")
    )
    return [
        (
            "Analysis note",
            "stored before the program turned triangles that face the wrong way at import; the "
            f"modulus, the hot spots and the necks can be wrong; {first} repair the orientation in "
            f"CAD only if {asking} still asks for it",
        )
    ]


def _analysis_note(record: AnalysisRecord) -> list[tuple[str, str]]:
    current = _CURRENT_ANALYSIS_VERSION.get()
    if current is None:
        return []
    if record.is_newer_than(current):
        return [("Analysis note", _newer_note("distance analysis", record.version, current))]
    if not record.is_older_than(current):
        return []
    return [
        (
            "Analysis note",
            f"computed with an older distance analysis (v{_e(record.version)}, current "
            f"v{_e(current)}); {_new_analysis_advice()}",
        )
    ]


def _grid_checks_note(record: AnalysisRecord, loaded: LoadedProject) -> list[tuple[str, str]]:
    """The note that a warning can be missing, when no note about another version is there.

    It names the current analysis only when that one has all checks.
    """
    predates = _PREDATES_GRID_CHECKS.get()
    modulus = _CURRENT_MODULUS_VERSION.get()
    if (
        predates is None
        or not predates(record)
        or _analysis_note(record)
        or _triangle_repair_note(record)
        or (
            modulus is not None
            and record.modulus is not None
            and (record.modulus.is_older_than(modulus) or record.modulus.is_newer_than(modulus))
        )
    ):
        return []
    number = _CURRENT_ANALYSIS_NUMBER.get()
    analyses = loaded.project.analyses
    named = number is not None and not (number <= len(analyses) and predates(analyses[number - 1]))
    return [
        (
            "Analysis note",
            "stored before a check of the voxel grid was added, so a warning can be missing; the "
            "missing check does not change the numbers; "
            + (_new_analysis_advice() if named else "run the analysis again"),
        )
    ]


def _assumed_unit_note(record: AnalysisRecord) -> list[tuple[str, str]]:
    """The note for an old analysis of a STEP model that may have been read in the wrong size.

    Early versions read some STEP files 1000 times too small, and stored that the unit was assumed
    and the size implausible. The report does not read the model, so it says "may". When a current
    analysis is named, no other advice is needed.
    """
    codes = {w.code for w in record.warnings if w.quantity == _IMPORT_QUANTITY}
    if (
        _CURRENT_ANALYSIS_NUMBER.get() is not None
        or PurePosixPath(record.input_model.path).suffix.lower() not in _STEP_SUFFIXES
        or not codes >= {_UNIT_UNKNOWN_CODE, _IMPLAUSIBLE_SIZE_CODE}
        or not _by_an_older_program(record)
    ):
        return []
    return [
        (
            "Analysis note",
            "the length unit of the STEP file was assumed and the model size was implausible (see "
            "the warnings), so an older program may have read the model in the wrong size; do not "
            "use the results before you have compared the size that the program shows for the "
            "model today with the drawing; if the program refuses the model, the analysis cannot "
            "be run again: create a new project from the STEP file",
        )
    ]


def _analysis_section(number: int, record: AnalysisRecord, loaded: LoadedProject) -> str:
    rows = [
        ("Analysis", f"{_e(record.name)} v{_e(record.version)}"),
        *_assumed_unit_note(record),
        *_analysis_note(record),
        *_triangle_repair_note(record),
        *_grid_checks_note(record, loaded),
        ("Run at (UTC)", _e(record.created_at.isoformat())),
        ("Input model", f"<code>{_e(record.input_model.path)}</code>"),
        ("Input model SHA-256", f"<code>{_e(record.input_model.sha256)}</code>"),
        (
            "Input length unit",
            f"{_e(record.input_model.source_unit)} (scale to meters "
            + _exact(
                record.input_model.scale_to_m,
                "m",
                shown=f"{format_significant(record.input_model.scale_to_m, 12)} m",
            )
            + " per original unit)",
        ),
        ("Grid", f"{_grid_shape(record)} voxels"),
        ("Voxel spacing (x, y, z)", " x ".join(_mm(h) for h in record.spacing_m)),
        ("Thinnest wall", _wall(record)),
        ("Largest distance", _mm(record.max_distance_m)),
        *_modulus_rows(record.modulus, record.warnings),
        (
            "Voxels required across the wall",
            _exact(
                record.min_voxels_across_wall,
                shown=format_significant(record.min_voxels_across_wall),
            ),
        ),
        ("Timings", _timings(record)),
        ("Results file", _results_file(record, loaded)),
    ]
    parts = [
        f'<h2 id="analysis-{number}">Analysis {number}: {_e(record.name)}</h2>',
        _warnings_block(record.warnings),
    ]
    if hash_block := _model_hash_block(record, loaded):
        parts.append(hash_block)  # absent when the hashes agree: the default HTML is unchanged
    parts.extend([_table(rows), _grid_block(record.grid)])
    return "\n".join(parts)


# The inline style is for Qt rich text (the PDF renderer) and has the frame only, no
# background: when Qt breaks a table, or a cell, across pages it paints a background down to
# the foot of the page, over the margin and the page number. The browser gets the pink
# background from the class rule in the stylesheet.
_WARNINGS_FRAME = "border:3px solid #b00020"
_WARNINGS_CELL = f"{_WARNINGS_FRAME};padding:8px 16px"


def _warnings_block(warnings: Iterable[AnalysisWarning], *, none_text: str = "No warnings.") -> str:
    """The warnings (:func:`_warning_message`), or ``none_text`` when there are none."""
    items = list(warnings)
    if not items:
        return f'<p class="ok">{_e(none_text)}</p>'
    # A one-cell table, not a div: Qt rich text (the PDF renderer) draws borders on tables and
    # cells but not on divs. The inline style repeats the class rule for that renderer.
    lines = [
        f'<table class="warnings" style="{_WARNINGS_FRAME}">'
        f'<tr><td style="{_WARNINGS_CELL}">'
        f"<h3>Warnings ({len(items)})</h3><ul>"
    ]
    lines.extend(
        f"<li><strong>{_e(w.code)}</strong>: {_e(_warning_message(w))}{_warning_values(w)}</li>"
        for w in items
    )
    lines.append("</ul></td></tr></table>")
    return "".join(lines)


def _warning_message(warning: AnalysisWarning) -> str:
    """The stored message, or the sentence of the report when its advice was corrected since.

    The analysis keeps the text of the version that ran it. An import warning without the
    corrected advice (:data:`_CORRECTED_IMPORT_ADVICE`) would contradict the import section, so
    it gets the sentence of that section. Every other text stays: it has the figures of the model.
    """
    advice = _CORRECTED_IMPORT_ADVICE.get(warning.code)
    if warning.quantity != _IMPORT_QUANTITY or advice is None or advice in warning.message:
        return warning.message
    return _IMPORT_WARNING_SENTENCES[warning.code]


def _warning_values(warning: AnalysisWarning) -> str:
    """The values a warning refers to, as stored (SI); a stored ``-0.0`` reads ``0``.

    The value and the range ends are rounded to the same number of significant digits: six,
    or more where a value that differs from a range end would otherwise read as equal to it
    (``3.999999`` against ``4``), so a value outside its range never reads as inside it.
    """
    # "1" is the stored marker of a dimensionless value: it is not a unit to print.
    unit = f" {_closed(warning.unit)}" if warning.unit and warning.unit != "1" else ""
    digits = _warning_digits(warning)
    bits = []
    if warning.quantity is not None:
        bits.append(f"quantity {_closed(warning.quantity)}")
    if warning.value is not None:
        bits.append(f"value {_warning_number(warning.value, digits)}{unit}")
    if warning.valid_min is not None or warning.valid_max is not None:
        low = "-inf" if warning.valid_min is None else _warning_number(warning.valid_min, digits)
        high = "+inf" if warning.valid_max is None else _warning_number(warning.valid_max, digits)
        bits.append(f"valid range [{low}, {high}]{unit}")
    if not bits:
        return ""
    return f'<br><span class="note">{_e("; ".join(bits))}</span>'


# Significant digits of a warning value by default, and the most that can be needed: 17 digits
# tell any two different IEEE 754 doubles apart.
_WARNING_DIGITS = 6
_ROUND_TRIP_DIGITS = 17


def _warning_number(value: float, digits: int) -> str:
    """``value`` with ``digits`` significant digits; at the most digits, its shortest exact text.

    The shortest text that reads back as the stored value, so ``0.3`` never reads
    ``0.29999999999999999``; two different doubles still read differently.
    """
    shown = display_zero(value)
    if digits >= _ROUND_TRIP_DIGITS:
        for fewer in range(1, _ROUND_TRIP_DIGITS):
            text = format_significant(shown, fewer)
            if float(text) == shown:
                return text
    return format_significant(shown, digits)


def _warning_digits(warning: AnalysisWarning) -> int:
    """The fewest digits (at least six) at which the value differs from each different end."""
    value = warning.value
    ends = [end for end in (warning.valid_min, warning.valid_max) if end is not None]
    if value is None:
        return _WARNING_DIGITS
    # A NaN differs from every end and reads "nan"; an end equal to the value may read equal.
    different = [end for end in ends if end != value]
    for digits in range(_WARNING_DIGITS, _ROUND_TRIP_DIGITS + 1):
        # Compare the rounded numbers, not their texts: the same number can be written in two
        # notations (1e+15 and 1000000000000000), which would read as equal although they differ.
        shown = float(_warning_number(value, digits))
        if all(float(_warning_number(end, digits)) != shown for end in different):
            return digits
    return _ROUND_TRIP_DIGITS


def _notice_block(title: str, items: list[str], *, note: str = "") -> str:
    """A framed block like the analysis warnings (same frame, for browser and PDF).

    ``note`` is HTML that follows the list.
    """
    return (
        f'<table class="warnings" style="{_WARNINGS_FRAME}">'
        f'<tr><td style="{_WARNINGS_CELL}">'
        f"<h3>{_e(title)} ({len(items)})</h3><ul>{''.join(items)}</ul>{note}</td></tr></table>"
    )


def _import_step(loaded: LoadedProject) -> ProvenanceStep | None:
    """The last stored import step."""
    return next((s for s in reversed(loaded.provenance.steps) if s.name == _IMPORT_STEP), None)


def _import_parameter(loaded: LoadedProject, name: str) -> str | int | float | bool | None:
    """A parameter of the stored import step, ``None`` without it."""
    step = _import_step(loaded)
    return None if step is None else step.parameters.get(name)


def _import_warning_codes(loaded: LoadedProject) -> list[str]:
    """Warning codes the stored import step recorded (empty: none, or no import step)."""
    raw = _import_parameter(loaded, "warnings")
    return [c for c in raw.split(",") if c] if isinstance(raw, str) else []


@dataclass(frozen=True)
class _NewerImportWarnings:
    """The import warnings of an analysis that differ from those of the older import step."""

    number: int  # of the analysis in the report
    record: AnalysisRecord
    kept_codes: list[str]  # of the import step, see _IMPORT_STEP_ONLY_CODES
    warnings: list[AnalysisWarning]


def _by_an_older_program(record: AnalysisRecord) -> bool:
    """Whether an older program than the one that renders the report ran the analysis.

    It is told by the versions of the distance analysis and of the modulus method, each only when
    the caller gave the current one, and by triangles that the program did not turn yet. An
    analysis without a modulus was stored before the modulus was computed.
    """
    analysis, modulus = _CURRENT_ANALYSIS_VERSION.get(), _CURRENT_MODULUS_VERSION.get()
    if analysis is not None and record.is_older_than(analysis):
        return True
    if modulus is not None and (record.modulus is None or record.modulus.is_older_than(modulus)):
        return True
    predates = _PREDATES_TRIANGLE_REPAIR.get()
    return predates is not None and predates(record)


def _newer_import_warnings(loaded: LoadedProject) -> _NewerImportWarnings | None:
    """The import warnings of the newest analysis, when they replace those of the import step.

    An analysis reads the stored model again and stores the warnings of that read; the import
    step keeps those of the version that imported the model. ``None`` when the codes are the same,
    and when no analysis of the stored model (same SHA-256) is newer than the import step. An
    analysis by an older program does not count, also when it ran after the import: it may not
    know every warning that the import gave.
    """
    step = _import_step(loaded)
    reference = loaded.project.casting_model
    if step is None or reference is None:
        return None
    newer = [
        (record.created_at, number, record)
        for number, record in enumerate(loaded.project.analyses, start=1)
        if record.created_at > step.timestamp and not _by_an_older_program(record)
    ]
    # The model is hashed only when there is an analysis to compare it with.
    digest = _member_sha256(loaded, reference.path) if newer else None
    same_model = [entry for entry in newer if entry[2].input_model.sha256 == digest]
    if not same_model:
        return None
    _, number, record = max(same_model, key=lambda entry: entry[:2])
    warnings = [w for w in record.warnings if w.quantity == _IMPORT_QUANTITY]
    codes = [w.code for w in warnings]
    stored = _import_warning_codes(loaded)
    kept = [c for c in stored if c in _IMPORT_STEP_ONLY_CODES and c not in codes]
    if sorted(kept + codes) == sorted(stored):
        return None
    return _NewerImportWarnings(number, record, kept, warnings)


def _import_warnings_block(loaded: LoadedProject) -> str:
    """The box "Import warnings", or an empty text when there is nothing to show."""
    codes = _import_warning_codes(loaded)
    newer = _newer_import_warnings(loaded)
    if newer is None:
        items = [_import_warning_item(code, loaded) for code in codes]
        return _notice_block("Import warnings", items) if items else ""
    source = (
        f"Analysis {newer.number} ({_e(newer.record.created_at.isoformat())}) is newer than the "
        "import and read the stored model again."
    )
    recorded = f"The import step recorded: {_e(', '.join(codes) or 'no warning')}."
    items = [_import_warning_item(code, loaded) for code in newer.kept_codes]
    items.extend(
        # The stored text about the unit names the unit of the repeated read as the requested one.
        _import_warning_item(w.code, loaded)
        if w.code == _UNIT_UNKNOWN_CODE
        else f"<li><strong>{_e(w.code)}</strong>: {_e(_warning_message(w))}</li>"
        for w in newer.warnings
    )
    if not items:
        return (
            f"<p><strong>Import warnings</strong>: none. {source} It found no import warning. "
            f"{recorded}</p>"
        )
    found = "warning above is" if len(newer.warnings) == 1 else "warnings above are"
    if not newer.warnings:
        source += " It found no import warning; the warning above is about the import itself."
    elif newer.kept_codes:
        source += (
            f" The other {found} from that analysis; {_e(', '.join(newer.kept_codes))} is "
            "about the import itself."
        )
    else:
        source += f" The {found} from that analysis."
    return _notice_block("Import warnings", items, note=f'<p class="note">{source} {recorded}</p>')


def _import_warning_item(code: str, loaded: LoadedProject) -> str:
    """One stored import warning code, with its sentence when the code is known."""
    sentence = _IMPORT_WARNING_SENTENCES.get(code)
    tail = "" if sentence is None else f": {_e(sentence)}"
    turned = _import_parameter(loaded, "reader_triangles_turned")
    if code == "triangles_turned" and turned is not None:
        tail += f" Triangles turned: {_e(str(turned))}."
    return f"<li><strong>{_e(code)}</strong>{tail}</li>"


def _model_hash_mismatch(record: AnalysisRecord, loaded: LoadedProject) -> tuple[str, str] | None:
    """``(analysis hash, stored model hash)`` when both name the same file but differ."""
    reference = loaded.project.casting_model
    if reference is None or record.input_model.path != reference.path:
        return None
    actual = _member_sha256(loaded, reference.path)
    if actual is None or actual == record.input_model.sha256:
        return None
    return record.input_model.sha256, actual


def _model_hash_block(record: AnalysisRecord, loaded: LoadedProject) -> str:
    mismatch = _model_hash_mismatch(record, loaded)
    if mismatch is None:
        return ""
    recorded, actual = mismatch
    item = (
        "<li><strong>model_hash_mismatch</strong>: the analysis was run on a model file with a "
        "different SHA-256 than the model stored in this project now.<br>"
        f"Analysis input model SHA-256: <code>{_e(recorded)}</code><br>"
        f"Stored model SHA-256: <code>{_e(actual)}</code></li>"
    )
    return _notice_block("Model hash differs", [item])


_NOT_RECORDED = "not recorded"
_IMPORT_STEP = "import"  # mrfoundry.workflow.model_import.IMPORT_STEP_NAME
# Quantity of the import warnings that a stored analysis carries (mrfoundry.workflow).
_IMPORT_QUANTITY = "import"
# mrfoundry.geometry.surface_mesh.ImportWarningCode; a test in mrf-app keeps them equal.
_UNIT_UNKNOWN_CODE = "unit_unknown"
_IMPLAUSIBLE_SIZE_CODE = "implausible_size"
# Import warning codes about the request at the import, not about the model. An analysis reads the
# model in the unit the project stores, so it never gives them, and they stay true.
_IMPORT_STEP_ONLY_CODES: Final = frozenset({"unit_ignored"})
# One English sentence per mrfoundry.geometry.surface_mesh.ImportWarningCode value, the
# English source texts of mrfoundry.app.model_panel.ModelPanel.message_for_code (the report
# depends on neither package); a test in mrf-app keeps the two equal. A stored code that is
# not listed here is shown without a sentence.
_IMPORT_WARNING_SENTENCES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "implausible_size": "The model size is implausible for a casting; check the length unit.",
        "not_watertight": (
            "The surface is not watertight, so it does not enclose a volume; repair the "
            "model in CAD before the analysis. If the model has several separate bodies, "
            "overlaps between them were not checked."
        ),
        "inconsistent_winding": (
            "Neighboring triangles have opposite orientation; the volume is unreliable. Where "
            "bodies overlap, the voxel grid is empty; repair the orientation in CAD. If "
            "the model has several separate bodies, overlaps between them were not checked."
        ),
        "triangles_turned": (
            "Some triangles of the surface faced the other way than their neighbors and were "
            "turned at import. Each closed part of the surface now faces the way most of its "
            "area does in the file. If a repaired part contains, lies in or crosses another "
            "one, check that a cavity was not taken for metal, or metal for a cavity."
        ),
        "inverted": (
            "The surface, or one of the separate bodies of the model, is closed but its "
            "normals point inwards, so the volume of the surface is wrong. Fix the "
            "orientation in CAD."
        ),
        "overlapping_shells": (
            "Separate bodies of the model overlap; the analysis uses the union of the bodies, but"
            " the volume of the surface is not that of the union. A body whose normals point "
            "inwards can count as a void and is then cut out of the metal: if a void is meant as "
            "a body, reverse its normals. If a body inside another one is meant as a void, its "
            "normals must point into the void, or it is filled with metal; do not merge it. Merge"
            " the other bodies in CAD if they form one casting."
        ),
        "self_crossing": (
            "The surface of the model runs through itself, so its volume is wrong: it counts "
            "places more than once or inside out. The analysis counts metal that is there twice "
            "only once, but the modulus is wrong where a part is turned inside out. Join the parts "
            "that run through each other into one solid in CAD, or repair the part that is turned "
            "inside out."
        ),
        "unit_ignored": "The file declares its own length unit; the chosen unit was ignored.",
        "unit_unknown": (
            "The file declares no length unit or inconsistent units; an assumption was made."
        ),
        "hidden_bodies": (
            "The file has bodies that are hidden in CAD; they were read as part of the "
            "casting. If they do not belong to it, delete them in CAD and export the model "
            "again."
        ),
        "several_representations": (
            "The file has a part with two shape representations in the same place; both were "
            "read. If they show the same part, the model has it twice: export the part again "
            "with only one of them."
        ),
    }
)
# Import warning codes whose advice was corrected, each with words that every text since then has
# and no text before it. Add a code here when the advice of its message in mrf-geometry or mrf-cad
# is corrected; a test in mrf-app checks the words against the message of today.
_CORRECTED_IMPORT_ADVICE: Final[Mapping[str, str]] = MappingProxyType(
    # Up to #2561 the text advised to merge the bodies, which deletes a void. Up to #3030 it said
    # that the analysis uses "their union", also where a body was cut out as a void.
    {"overlapping_shells": "the union of the bodies"}
)
# Mirrors mrfoundry.app.wall_text.UNRESOLVED_SOLID_QUANTITIES plus the gap quantity (the
# report does not depend on mrf-mesh); a test in mrf-app keeps it equal to the three mesh
# quantity constants.
_UNRESOLVED_SOLID_QUANTITIES = frozenset(
    {"voxel_volume_deviation", "unresolved_surface_fraction", "unresolved_gap_fraction"}
)
# Mirror mrfoundry.app.modulus_text.FIRST_EXACT_VOLUME_VERSION and the values of
# mrfoundry.analysis.modulus.MODULUS_VOLUME_COUNTED_QUANTITIES (the report does not depend on
# mrf-analysis); a test in mrf-app keeps them equal.
_FIRST_EXACT_VOLUME_VERSION = "8"
_VOLUME_COUNTED_QUANTITY_PREFIX = "modulus_volume_counted_"
# Mirrors mrfoundry.analysis.modulus.MODULUS_VOLUME_SAMPLED_QUANTITY; the same test keeps it equal.
_VOLUME_SAMPLED_QUANTITY = "modulus_volume_uncertain_share"
# Mirrors mrfoundry.mesh.near_bodies.NEAR_BODIES_QUANTITY; a test in mrf-app keeps it equal.
_NEAR_BODIES_QUANTITY = "near_body_pairs"
# Mirrors mrfoundry.analysis.modulus.MODULUS_UNRESOLVED_WALLS_QUANTITY; a test in mrf-app keeps it
# equal.
_UNRESOLVED_WALLS_QUANTITY = "modulus_unresolved_walls"
# The warnings of a feeding zone that give another modulus for its riser than V/A, or say that the
# grid gives none: this one and mrfoundry.analysis.zone_block.ZONE_BLOCK_MODULUS_QUANTITY and
# mrfoundry.analysis.modulus.MODULUS_FOR_RISER_UNKNOWN_QUANTITY. The same test keeps them equal.
_RISER_MODULUS_QUANTITIES: Final = frozenset(
    {_UNRESOLVED_WALLS_QUANTITY, "zone_block_modulus", "modulus_for_riser_unknown"}
)
# The first modulus method version whose every analysis counts the overlap of bodies on the grid
# once in the reference volume (issue #1941). Version 4 was in use before and after that change.
_FIRST_UNION_REFERENCE_VERSION = "5"
# mrfoundry.geometry.surface_mesh.ImportWarningCode.OVERLAPPING_SHELLS
_OVERLAPPING_SHELLS_CODE = "overlapping_shells"
_Row = tuple[str, str, str, str]


def _assumptions_section(loaded: LoadedProject) -> str:
    """The assumptions the project itself records, each with the stored field it comes from.

    Nothing is computed or assumed here: a line is shown only from a stored field, and a
    field that an older project does not have reads ``not recorded``. The assumptions of
    the rules and methods are not covered (they come with the rules).
    """
    rows: list[_Row] = []
    reference = loaded.project.casting_model
    if reference is not None:
        rows.append(
            (
                "Model",
                "Length unit of the model",
                _e(reference.original_units),
                "casting_model.original_units",
            )
        )
        rows.append(_unit_origin_row(loaded))
    for number, record in enumerate(loaded.project.analyses, start=1):
        rows.extend(_analysis_assumption_rows(number, record))
    out = [
        "<h2>Assumptions</h2>",
        "<p>Only what the project stores is listed; each line names the stored field it is "
        "read from, and a field missing in an older project reads "
        f'"{_NOT_RECORDED}". Nothing here is recomputed. Assumptions of the rules and '
        "methods are not listed.</p>",
    ]
    if rows:
        body = "".join(
            f"<tr><td>{_e(who)}</td><td>{_e(what)}</td><td>{value}</td>"
            f"<td><code>{_e(field)}</code></td></tr>"
            for who, what, value, field in rows
        )
        out.append(
            _table_open()
            + _header_row(
                ("Applies to", "Assumption", "Value", "Stored field"), group_for_pdf=False
            )
            + f"{body}</table>"
        )
    else:
        out.append("<p>No casting model and no analysis is stored in this project.</p>")
    return "".join(out)


def _unit_origin_row(loaded: LoadedProject) -> _Row:
    """Where the model's length unit comes from, read from the stored import step."""
    what = "Where the unit comes from"
    step = _import_step(loaded)
    if step is None:
        return ("Model", what, _NOT_RECORDED, f"provenance step '{_IMPORT_STEP}' (absent)")
    reader = step.parameters.get("reader")
    requested = step.parameters.get("requested_unit")
    codes = set(_import_warning_codes(loaded))
    fields = "import step: reader, requested_unit, warnings"
    # The same warnings as the box "Import warnings", so the two never disagree.
    if newer := _newer_import_warnings(loaded):
        codes = {*newer.kept_codes, *(w.code for w in newer.warnings)}
        fields += f"; analysis {newer.number}: warnings"
    if reader == "stl" and requested is not None and step.parameters.get("unit_assumed") is True:
        text = (
            f"{_e(requested)}, assumed: an STL file has no unit, and mrf import ran without --unit"
        )
        fields = "import step: reader, requested_unit, unit_assumed"
    elif reader == "stl" and requested is not None:
        origin = "given with --unit or in the app"
        if requested == "mm":
            origin += ", or the millimeter default of mrf import"
        text = f"an STL file has no unit; the import was run with {_e(requested)} ({origin})"
    elif reader == "step":
        if "unit_unknown" in codes and "unit_ignored" in codes:
            # The file declares a unit (the requested one was ignored), so not everywhere.
            text = (
                "STEP file: warning unit_unknown was recorded (length units declared for some "
                "parts only, or inconsistent; see the import step above)"
            )
        elif "unit_unknown" in codes:
            # A file without a unit is read in the requested unit, else in millimeters.
            assumed = (
                "millimeters were assumed"
                if requested is None
                else f"the requested unit {_e(requested)} was used"
            )
            text = (
                "STEP file: warning unit_unknown was recorded (no length unit declared, so "
                f"{assumed}, or inconsistent units; see the import step above)"
            )
        else:
            text = "declared in the STEP file"
        if "unit_ignored" in codes:
            shown = "" if requested is None else f"{_e(requested)} "
            text += f"; the requested unit {shown}was ignored"
    else:
        text = _NOT_RECORDED
    return ("Model", what, text, fields)


def _analysis_assumption_rows(number: int, record: AnalysisRecord) -> list[_Row]:
    who = f"Analysis {number}"
    source = record.thinnest_wall_source
    if source is None:
        wall = "no thinnest wall determined" if record.thinnest_wall_m is None else _NOT_RECORDED
    elif _wall_not_determined(record):
        wall = f"{_e(source)}, not determined"
    else:
        wall = _e(source)
        uncertainty = record.thinnest_wall_uncertainty_m
        if source == "estimated" and uncertainty is not None:
            _, shown = _wall_numbers(record)
            wall += f", uncertainty ± {_mm(uncertainty, number=shown)}"
    generation = record.grid.get("generation")
    mode = generation.get("spacing_mode") if isinstance(generation, dict) else None
    spacing = {"explicit": "explicit (given)", "auto": "automatic"}.get(str(mode), _NOT_RECORDED)
    return [
        (
            who,
            "Thinnest wall: given or estimated",
            wall,
            "thinnest_wall_source, thinnest_wall_uncertainty_m",
        ),
        (who, "Voxel spacing source", spacing, "grid.generation.spacing_mode"),
        (
            who,
            "Voxels required across the wall",
            _exact(
                record.min_voxels_across_wall,
                shown=format_significant(record.min_voxels_across_wall),
            ),
            "min_voxels_across_wall",
        ),
    ]


def _check_gating_model(gating: ReportedGating, loaded: LoadedProject) -> None:
    """Raise when ``gating`` was calculated for another casting than that of the project.

    The SHA-256 is that of the file: one STL file read in millimeters and in inches has one hash,
    but gives two castings. So the unit and its scale are compared too.
    """
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError("the project has no casting model, so it cannot show a gating calculation")
    stored = _member_sha256(loaded, reference.path)
    if gating.model_sha256 != stored:
        raise ValueError(
            "the gating calculation was made with another model file (SHA-256 "
            f"{gating.model_sha256}) than the one stored in the project (SHA-256 {stored})"
        )
    # Within rounding, as the workflow compares the scale when it reads the stored model again.
    same_scale = math.isclose(gating.model_scale_to_m, reference.scale_to_m)
    if not same_scale or gating.model_length_unit != reference.original_units:
        raise ValueError(
            "the gating calculation was made with the model read in "
            f"{gating.model_length_unit!r} (scale to meters {gating.model_scale_to_m!r}), but the "
            f"project stores it in {reference.original_units!r} (scale to meters "
            f"{reference.scale_to_m!r})"
        )


def _gating_section(gating: ReportedGating, loaded: LoadedProject) -> str:
    """The section of the gating calculation, with where it comes from under its heading."""
    from mrfoundry.report.gating_page import (
        _EXACT_VALUE_NOTE,
        _EXACT_VALUE_NOTE_PRINT,
        _length_unit,
    )
    from mrfoundry.report.gating_section import render_gating_section

    source = (
        "the open window of the app"
        if gating.input_file is None
        else f"the input file <code>{_e(gating.input_file)}</code>"
    )
    exact_note = _EXACT_VALUE_NOTE_PRINT if _FOR_PRINT.get() else _EXACT_VALUE_NOTE
    reference = loaded.project.casting_model
    stored_top = None if reference is None else reference.mold_orientation
    mold_top = _orientation(gating.mold_top)
    if stored_top is None:
        mold_top += "; <strong>the project stores no mold top</strong>"
    elif math.dist(stored_top.up, gating.mold_top.up) > UNIT_LENGTH_TOLERANCE:
        mold_top += "; <strong>the project stores another mold top</strong>"
    intro = (
        f'<p class="note">This calculation comes from {source}. It is not stored in the project: '
        "the report shows it as it was when the report was written. "
        f"{exact_note} The values in the small print of a warning are in SI, unconverted.</p>"
    ) + _table(
        [
            ("Calculation from", source),
            ("Calculated with model SHA-256", f"<code>{_e(gating.model_sha256)}</code>"),
            (
                "Calculated with length unit",
                _length_unit(gating.model_length_unit, gating.model_scale_to_m, assumed=False),
            ),
            ("Calculated with mold top", mold_top),
            ("Calculated with gate level from", _e(gating.gate_level_source)),
        ]
    )
    # Other sections of the report can have warnings, so "No warnings." alone would mislead.
    return render_gating_section(
        gating.inputs, gating.result, has_other_warnings=True, mold_top_shown=True, intro=intro
    )


def _gating_sources(gating: ReportedGating) -> str:
    """The source keys of the gating calculation, for the list of sources."""
    from mrfoundry.report.gating_section import _keys

    return (
        "<p><strong>Gating calculation</strong> (not stored in the project), source keys: "
        f"{_keys(gating.result.source_keys)}. Its section names the source of each input, or "
        "<code>TODO(source)</code> where none is recorded, and the validity ranges.</p>"
    )


_OWN_METHOD = (
    "Our own method, not taken from the literature; no literature source applies "
    "(documented in the <code>mrfoundry.mesh.resolution</code> module docstring)"
)


def _sources_section(
    analyses: Iterable[AnalysisRecord], gating: ReportedGating | None = None
) -> str:
    """Literature source and method with validation of every method-derived number.

    Two separate notions: the *literature source* (an entry of ``refs.bib``, or
    ``TODO(source)`` where none is recorded) and the *method and validation* (method name and
    version, as stored in the record). The thinnest-wall estimate and its uncertainty are our
    own numerical method, so they have no literature source and are not ``TODO(source)``. A
    source key comes only from :data:`SOURCE_KEYS`; no key or range is derived or guessed.
    The keys of ``gating`` are those of its result and follow the table.
    """
    rows: list[str] = []
    for number, record in enumerate(analyses, start=1):
        for quantity, method_id, method, own in _method_quantities(record):
            if own:
                source = _OWN_METHOD
            elif key := SOURCE_KEYS.get((quantity, method_id)):
                source = f"<code>{_e(key)}</code>"
            else:
                source = "TODO(source): no source recorded"
            rows.append(
                f"<tr><td>{number}</td><td>{_e(quantity)}</td><td>{source}</td>"
                f"<td>{_e(method)}</td><td>none recorded</td></tr>"
            )
    ranges = (
        "attached to the warnings above"
        if gating is None
        else "attached to the warnings of the analyses above. The section &quot;Gating "
        "calculation&quot; shows validity ranges of its own, which are not stored"
    )
    out = [
        "<h2>Sources and validity ranges</h2>",
        "<p>Volume, area, grid size, spacings and hashes are measured from the stored "
        "geometry and are not method results. The numbers below come from a method. The "
        "literature source is an entry of <code>docs/theory/refs.bib</code> "
        "(<code>TODO(source)</code> where none is recorded); the method and "
        "validation is the method name and version stored in the record. A validity "
        "range is shown only where one is stored; the only stored ranges are those "
        f"{ranges}.</p>",
    ]
    if rows:
        out.append(
            _table_open()
            + _header_row(
                (
                    "Analysis",
                    "Quantity",
                    "Literature source",
                    "Method and validation",
                    "Validity range",
                ),
                group_for_pdf=False,
            )
            + "".join(rows)
            + "</table>"
        )
    else:
        out.append("<p>No method-derived number is stored in this project.</p>")
    if gating is not None:
        out.append(_gating_sources(gating))
    return "".join(out)


def _method_quantities(record: AnalysisRecord) -> list[tuple[str, str, str, bool]]:
    """``(quantity, method id, method label, own method)`` of the numbers in ``record``.

    A thinnest wall given by the user is an input, not a method result, so it has no row.
    An estimated thinnest wall and its stated uncertainty are our own numerical method
    (``own method`` is true): they have no literature source to look up. A thinnest wall the
    report calls not determined (``_wall_not_determined``) has no rows either, also when an
    older record still stores a value.
    """
    analysis_id = f"{record.name}@{record.version}"
    analysis_label = f"{_closed(record.name)} v{_closed(record.version)}"
    found = [("Largest distance", analysis_id, analysis_label, False)]
    if (
        record.thinnest_wall_m is not None
        and record.thinnest_wall_source != "given"
        and not _wall_not_determined(record)
    ):
        label = record.thinnest_wall_source or "method not recorded"
        own = record.thinnest_wall_source == "estimated"
        method = f"{analysis_label}, thinnest wall {_closed(label)}"
        found.append(("Thinnest wall", f"{analysis_id}:{label}", method, own))
        if own and record.thinnest_wall_uncertainty_m is not None:
            found.append(
                ("Thinnest wall uncertainty", f"{analysis_id}:{label}:uncertainty", method, own)
            )
    if record.modulus is not None:
        modulus = record.modulus
        found.append(
            (
                "Solidification modulus",
                f"{modulus.method}@{modulus.version}",
                f"{_closed(modulus.method)} v{_closed(modulus.version)}",
                False,
            )
        )
    if record.feeding_zones is not None:
        zones = record.feeding_zones
        method = f"{_closed(zones.method)} v{_closed(zones.version)}"
        found.append(
            ("Hot spots, feeding zones and necks", f"{zones.method}@{zones.version}", method, False)
        )
        found.append(
            (
                "Moduli of the feeding zones",
                f"{zones.modulus_method}@{zones.modulus_version}",
                f"{_closed(zones.modulus_method)} v{_closed(zones.modulus_version)}",
                False,
            )
        )
    return found


def _versions_section(loaded: LoadedProject) -> str:
    versions = dict(loaded.provenance.tool_versions)
    # The build identity recorded with the tools (mrfoundry.project.build_identity); a project
    # made before it was recorded has neither key.
    commit = versions.pop(BUILD_COMMIT_KEY, None)
    app = versions.pop(APP_VERSION_KEY, None)
    rows = [
        ("Project schema version", _e(loaded.stored_schema_version)),
        ("Report generator (mrf-report)", _e(_own_version())),
        ("Build commit", f"<code>{_e(commit)}</code>" if commit else "not recorded"),
        ("App version (mrf-app)", _e(app) if app else "not recorded"),
    ]
    rows.extend((f"Tool: {name}", _e(version)) for name, version in sorted(versions.items()))
    rows.extend(
        (f"Analysis {number} version", f"{_e(record.name)} v{_e(record.version)}")
        for number, record in enumerate(loaded.project.analyses, start=1)
    )
    return "<h2>Software and schema versions</h2>" + _table(rows)


def _hash_section(loaded: LoadedProject, project_sha256: str) -> str:
    constants = loaded.provenance.constants_hash
    rows = [
        ("Project file (.mrcast) SHA-256", f"<code>{_e(project_sha256)}</code>"),
        (
            "Constants hash",
            f"<code>{_e(constants)}</code>"
            if constants
            else "not recorded (no constants registry yet)",
        ),
    ]
    rows.extend(
        (f"File {_closed(name)} SHA-256", _sha(loaded, name)) for name in sorted(loaded.files)
    )
    return "<h2>Hashes</h2>" + _table(rows)


# --- helpers ----------------------------------------------------------------------------


# Unicode bidi controls (UAX #9) that open a scope: embeddings and overrides end at
# POP DIRECTIONAL FORMATTING (U+202C), isolates at POP DIRECTIONAL ISOLATE (U+2069).
_BIDI_EMBEDDINGS = frozenset("\u202a\u202b\u202d\u202e")  # LRE, RLE, LRO, RLO
_BIDI_ISOLATES = frozenset("\u2066\u2067\u2068")  # LRI, RLI, FSI
_PDF = "\u202c"
_PDI = "\u2069"


def escape_bidi_closed(value: object) -> str:
    """Escape ``value`` for HTML and balance its bidi controls.

    Stored text (project and analysis names, units, step parameters, profile fields, ...)
    may hold an unterminated override, embedding or isolate. Left open, it would reorder the
    report text after the field, so the missing closers are appended. It may also hold a
    closer without a scope of its own, which would end a scope the report opened around the
    field; such a closer is dropped. The rest of the text is kept. Every report section
    escapes stored text with this function.
    """
    return html.escape(_closed(value), quote=True)


_e = escape_bidi_closed


def _closed(value: object) -> str:
    """``value`` as text with balanced bidi controls (not yet HTML-escaped).

    Every scope the text opens is closed, and a PDF or PDI that closes no scope of the text
    is dropped. Used for each stored piece of a string that is joined before :func:`_e`
    escapes it, so a piece cannot reorder the text of the pieces around it.
    """
    kept: list[str] = []
    stack: list[str] = []  # _PDF for an open embedding or override, _PDI for an isolate
    for char in str(value):
        if char in _BIDI_EMBEDDINGS:
            stack.append(_PDF)
        elif char in _BIDI_ISOLATES:
            stack.append(_PDI)
        elif char == _PDF:
            # Closes the innermost embedding, but never one outside an open isolate.
            if not stack or stack[-1] != _PDF:
                continue
            stack.pop()
        elif char == _PDI:
            # Closes the innermost isolate and every embedding opened inside it.
            if _PDI not in stack:
                continue
            while stack.pop() != _PDI:
                pass
        kept.append(char)
    return "".join(kept) + "".join(reversed(stack))


# Bidi classes (UAX #9) that can make a stored name right-to-left: right-to-left letters
# (Hebrew R, Arabic AL) and the explicit controls RLE, RLO, RLI and FSI.
_RIGHT_TO_LEFT_CLASSES = frozenset({"R", "AL", "RLE", "RLO", "RLI", "FSI"})
_FSI = "\u2068"  # FIRST STRONG ISOLATE


def _isolated(value: object) -> str:
    """Escape a stored name for HTML; isolate it when it may be right-to-left.

    A right-to-left name followed directly by a number takes the number into its run (UAX #9
    rules W2 and N1), so ``<name> 1.5 s`` would show the number before the name and away from
    its unit. Such a name is wrapped in FSI ... PDI, which browsers and ``QTextDocument`` both
    honor (``<bdi>`` is not understood by Qt). A name without right-to-left text is only
    escaped, so its HTML stays as it was.
    """
    text = _closed(value)
    if any(unicodedata.bidirectional(c) in _RIGHT_TO_LEFT_CLASSES for c in text):
        text = f"{_FSI}{text}{_PDI}"
    return html.escape(text, quote=True)


def _table_open() -> str:
    attributes = ' cellpadding="4" cellspacing="0"' if _FOR_PRINT.get() else ""
    return f"<table{attributes}>"


def _header_row(names: Iterable[str], *, group_for_pdf: bool = True) -> str:
    """The header row in a ``<thead>``, which a browser and the PDF repeat after a page break.

    ``group_for_pdf=False`` leaves the ``<thead>`` out of the print variant, the source of the PDF.
    """
    row = "<tr>" + "".join(f"<th>{_e(name)}</th>" for name in names) + "</tr>"
    return f"<thead>{row}</thead>" if group_for_pdf or not _FOR_PRINT.get() else row


def _units_note() -> str:
    if _FOR_PRINT.get():
        return (
            "Lengths are shown in millimeters, areas in cm2 and volumes in cm3; the exact "
            "stored SI value (m, m2 or m3) of each converted number is printed in "
            "parentheses after it. The parameters of the workflow steps, the values of the "
            "warnings and the grid provenance are stored values and are shown in SI, "
            "unconverted. The message of a warning names its own units."
        )
    return (
        "Lengths are shown in millimeters, areas in cm2 and volumes in cm3; the exact SI "
        "value (m, m2 or m3) is in the <code>data-si</code> attribute and the tooltip of "
        "each value. The parameters of the workflow steps, the values of the warnings and the "
        "grid provenance are stored values and are shown in SI, unconverted. The message of a "
        "warning names its own units."
    )


def _grid_block(grid: Mapping[str, object]) -> str:
    """The stored grid provenance as a table: one row per stored value, keys sorted."""
    rows = _provenance_rows(None, grid)
    table = _table(rows) if rows else "<p>Nothing is stored.</p>"
    if any(_QUOTED_KEY_MARK in label for label, _ in rows):
        table += f"<p>{_QUOTED_KEY_NOTE}</p>"
    if _FOR_PRINT.get():
        return f"<h4>Grid provenance (stored, SI)</h4>{table}"
    return f"<details><summary>Grid provenance (stored, SI)</summary>{table}</details>"


# Stored grid keys that hold a count of voxels or cells, or a ratio: their SI unit is 1.
# Keys with a unit suffix take the unit of ``_PARAMETER_UNITS``; a number under any other key
# is shown as stored, without a unit, rather than being given one.
_DIMENSIONLESS_KEYS = frozenset({"shape", "min_voxels_across_wall"})
_DIMENSIONLESS_PREFIXES = ("voxels_across_",)
_DIMENSIONLESS_SUFFIXES = ("_fraction", "_deviation", "_voxels", "_cells")


def _provenance_unit(key: str) -> str | None:
    """SI unit of a stored grid value named ``key``: ``""`` for unit 1, ``None`` if unknown."""
    suffix = next((s for s in _PARAMETER_UNITS if key.endswith(s)), None)
    if suffix is not None:
        return _PARAMETER_UNITS[suffix]
    if (
        key in _DIMENSIONLESS_KEYS
        or key.startswith(_DIMENSIONLESS_PREFIXES)
        or key.endswith(_DIMENSIONLESS_SUFFIXES)
    ):
        return ""
    return None


def _provenance_rows(path: str | None, value: object, key: str = "") -> list[tuple[str, str]]:
    """Rows ``(path, html)`` of a stored JSON value; nested objects and lists of them unfold.

    ``path`` is ``None`` for the top level, so a value stored under an empty key keeps a row
    and a label of its own (see :func:`_provenance_name`). ``key`` names the unit of a number
    (see :func:`_provenance_unit`).
    """
    if isinstance(value, dict):
        if not value:
            return [] if path is None else [(path, "{}")]
        rows: list[tuple[str, str]] = []
        # A stored warning names its quantity next to its value: the unit follows it.
        quantity = value.get("quantity")
        for name in sorted(value, key=str):
            unit_key = quantity if name == "value" and isinstance(quantity, str) else str(name)
            label = _provenance_name(name)
            child = label if path is None else f"{path}.{label}"
            rows.extend(_provenance_rows(child, value[name], unit_key))
        return rows
    label = path or ""  # never None here: the top level is always an object
    if isinstance(value, list):
        if any(isinstance(item, dict | list) for item in value):
            rows = []
            for index, item in enumerate(value):
                rows.extend(_provenance_rows(f"{label}[{index}]", item, key))
            return rows
        return [(label, "[" + ", ".join(_provenance_value(key, item) for item in value) + "]")]
    return [(label, _provenance_value(key, value))]


# Characters that build a row label path: ``a.b`` is the key ``b`` under ``a``, ``a[0]`` the
# first item of the list ``a``, and ``""`` the empty key. A stored key that holds one of them
# is shown as a JSON string, so it cannot read as a path through other keys.
_PATH_CHARACTERS = frozenset('".[]')
# Bidi controls in a key are shown as \uXXXX escapes: closing their scopes instead would give
# the keys "x<RLO>" and "x<RLO><PDF>" the same label.
_BIDI_CONTROLS = _BIDI_EMBEDDINGS | _BIDI_ISOLATES | {_PDF, _PDI}
# Every quoted key starts with a quote, and an unquoted key never holds one.
_QUOTED_KEY_MARK = '"'
_QUOTED_KEY_NOTE = (
    "A key in double quotes is one stored key, written as a JSON string: it is empty or "
    "holds a quote, a dot, a bracket or a bidirectional control character (shown as "
    "\\uXXXX). Outside quotes, a dot leads to a nested key and [n] to item n of a list."
)


def _provenance_name(name: object) -> str:
    """A stored key as one piece of a row label (not yet HTML-escaped).

    The empty key is shown as ``""``. A key that holds a quote, a dot or a bracket is shown
    as a JSON string too, so it cannot read as the empty key or as a path through other keys
    (``'a.b'`` becomes ``"a.b"``, not the key ``b`` under ``a``; ``'a.""'`` becomes
    ``"a.\\"\\""``). A key with a bidi control is quoted too, with each control written as a
    ``\\uXXXX`` escape, so it reorders no text and two such keys keep different labels.
    """
    text = str(name)
    if text and _PATH_CHARACTERS.isdisjoint(text) and _BIDI_CONTROLS.isdisjoint(text):
        return text
    quoted = json.dumps(text, ensure_ascii=False)
    return "".join(f"\\u{ord(c):04x}" if c in _BIDI_CONTROLS else c for c in quoted)


def _provenance_value(key: str, value: object) -> str:
    """One stored scalar: a number with its exact value in ``data-si``, else as in JSON."""
    if isinstance(value, bool) or value is None:
        return _e(json.dumps(value))
    if isinstance(value, int | float):
        unit = _provenance_unit(key)
        return _e(repr(value)) if unit is None else _exact(value, unit)
    return _e(value)


def _table(rows: list[tuple[str, str]]) -> str:
    """Rows are ``(label, html)``: labels are plain text (escaped here), values are HTML."""
    if _FOR_PRINT.get():
        # Attributes, not CSS: QTextDocument ignores ``th{width}`` but honors these.
        body = "".join(
            f'<tr><th width="35%" align="left">{_e(key)}</th><td>{value}</td></tr>'
            for key, value in rows
        )
        return f'<table width="100%" cellpadding="4" cellspacing="0">{body}</table>'
    body = "".join(f"<tr><th>{_e(key)}</th><td>{value}</td></tr>" for key, value in rows)
    return f"<table>{body}</table>"


def _scaled(
    value_si: float, shown: float, unit_si: str, unit: str, *, number: str | None = None
) -> str:
    """A converted value with its exact stored SI value.

    Normally in ``data-si`` and the tooltip; for print, inline in parentheses. When the
    conversion overflows (a huge stored value becomes ``inf``) or is not a number, the stored SI
    value is shown instead of the converted one, so a finite stored value never reads ``inf``.
    A stored ``-0.0`` is shown as ``0``; ``data-si`` and the tooltip keep the stored value.
    ``number`` is the text of ``shown`` when it is not rounded to six significant digits.
    """
    si = f"{value_si!r} {unit_si}"
    if number is None:
        number = format_significant(display_zero(shown))
    text = f"{number} {unit}" if math.isfinite(shown) else si
    if _FOR_PRINT.get():
        return _e(text) if text == si else f"{_e(text)} ({_e(si)})"
    return f'<span data-si="{_e(si)}" title="{_e(si)}">{_e(text)}</span>'


def _exact(value: float, unit: str = "", *, shown: str | None = None) -> str:
    """A stored number that is shown without conversion, with its exact value in ``data-si``.

    ``unit`` is the SI unit; empty for a count or another dimensionless number (SI unit 1,
    left out after the number). ``shown`` is the displayed text when it is rounded; by default
    the exact value is shown. For print, the exact value follows in parentheses only when the
    shown text differs from it.
    """
    si = f"{value!r} {unit}" if unit else repr(value)
    text = si if shown is None else shown
    if _FOR_PRINT.get():
        return _e(text) if text == si else f"{_e(text)} ({_e(si)})"
    return f'<span data-si="{_e(si)}" title="{_e(si)}">{_e(text)}</span>'


# SI unit of a stored parameter by the unit suffix of its name (AGENTS.md rule 1).
_PARAMETER_UNITS = {"_m": "m", "_m2": "m2", "_m3": "m3", "_s": "s", "_rad": "rad"}
# A stored model import scale is meters per source unit, not a length: its ``_m`` suffix
# would otherwise give it the unit of a length. Shown as in the Model import table.
_SCALE_TO_M_KEY = "scale_to_m"


def _step_parameter(key: str, value: object) -> str:
    """One stored workflow step parameter as ``key=value`` (HTML).

    A number (not a bool) gets its exact value in ``data-si``, with the SI unit named by the
    suffix of the key, or none for a count or another dimensionless setting. Every other value
    is shown as its ``repr``. The stored import scale ``scale_to_m`` is a ratio, shown in
    meters per original unit.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return f"{_isolated(key)}={_isolated(repr(value))}"
    if key == _SCALE_TO_M_KEY:
        return f"{_isolated(key)}={_exact(value, 'm')} per original unit"
    suffix = next((s for s in _PARAMETER_UNITS if key.endswith(s)), None)
    return f"{_isolated(key)}={_exact(value, '' if suffix is None else _PARAMETER_UNITS[suffix])}"


def _mm(length_m: float, *, number: str | None = None) -> str:
    return _scaled(length_m, m_to_mm(length_m), "m", "mm", number=number)


def _orientation(orientation: MoldOrientation | None) -> str:
    """A mold-top direction (model coordinates), or "not set" in older projects."""
    if orientation is None:
        return "not set"
    vector = ", ".join(
        format_significant(display_zero(component, VECTOR_COMPONENT_ZERO_BELOW), 12)
        for component in orientation.up
    )
    axis = orientation.axis
    prefix = "" if axis is None else f"{axis} axis, "
    return f"{_e(prefix)}unit vector ({_e(vector)}) in model coordinates"


# Decimals (mm) of the parting height. Mirrors mrfoundry.app.parting_range (this package must not
# import the app); a test in mrf-app compares the two texts.
_PARTING_HEIGHT_STEP: Final = Decimal("0.01")
# Enough digits for every finite float (at most 309 before the decimal point).
_EXACT: Final = Context(prec=400)


def _parting_height_text(offset_m: float) -> str:
    """The height of the parting plane in millimeters (no unit), as the app and the CLI show it.

    Two decimals without trailing zeros, a tie rounded away from zero, and no minus sign on
    zero. A height of ``PLAIN_DECIMAL_MAX`` millimeters or more, or one that is not finite, has
    the text of :func:`format_significant`.
    """
    height_mm = m_to_mm(display_zero(offset_m, LENGTH_ZERO_BELOW_M))
    if not abs(height_mm) < PLAIN_DECIMAL_MAX:
        return format_significant(height_mm)
    rounded = Decimal(height_mm).quantize(
        _PARTING_HEIGHT_STEP, rounding=ROUND_HALF_UP, context=_EXACT
    )
    text = format(rounded, "f").rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _parting_plane(reference: CastingModelRef) -> str:
    """The stored flat parting plane: offset along the mold-top direction, or "not set".

    The offset is rounded as in the app and ``mrf info``; ``data-si``, the tooltip and the print
    parentheses keep the stored value.
    """
    plane = reference.parting_plane
    if plane is None:
        return "not set"
    offset_m = plane.offset_m
    number = _parting_height_text(offset_m)
    offset = _scaled(offset_m, m_to_mm(offset_m), "m", "mm", number=number)
    return f"flat, {offset} from the model origin along the mold top direction"


def _wall_not_determined(record: AnalysisRecord) -> bool:
    """Whether the report treats the thinnest wall of ``record`` as not determined.

    As in the app and the CLI (mrfoundry.app.wall_text.wall_not_determined): an estimate on a
    grid that misses part of the solid, or closes a gap in it, is "not determined", also when
    an older record still stores a value and an uncertainty. The analysis table, the
    Assumptions section and the Sources table all use this one check.
    """
    if record.thinnest_wall_source != "estimated":
        return False
    quantities = {w.quantity for w in record.warnings}
    if record.thinnest_wall_m is None and _NEAR_BODIES_QUANTITY in quantities:
        return True
    return bool(quantities & _UNRESOLVED_SOLID_QUANTITIES)


# Mirrors mrfoundry.mesh.resolution.VOXELS_ACROSS_WALL_QUANTITY (the report does not depend on
# mrf-mesh); a test compares them.
_VOXELS_ACROSS_WALL_QUANTITY: Final = "voxels_across_thinnest_wall"
# Significant digits of a voxel count, and the decimals a flagged count starts with where these
# digits would show it as the minimum. Both mirror mrfoundry.app.wall_text (this package must not
# import the app); a test in mrf-app compares the texts.
_VOXEL_COUNT_DIGITS: Final = 3
_VOXEL_COUNT_DECIMALS: Final = 2


def _voxel_count(voxels: float, record: AnalysisRecord) -> str:
    """The voxels across the thinnest wall: three significant digits, more when too few.

    The same digits as in the ``mrf`` command and the mesh figures of the app
    (mrfoundry.app.wall_text.voxels_across_significant_text): a count that the analysis flags
    as too few never reads as the required minimum. Where three significant digits would show
    it so, it has two decimals, or more until the shown number is below the minimum (``3.996``
    against 4, not ``4``; ``999.92`` against 1000). A count without that warning passed the
    check and is only rounded, also a hair below the minimum (``3.9999999`` reads ``4``).

    The info line of the app differs on purpose: it has one decimal
    (mrfoundry.app.wall_text.voxels_across_wall_text), so 10 voxels read ``10`` here and
    ``10.0`` there, and a flagged count below the minimum always has at least two decimals
    (3.5 reads ``3.50`` there).
    """
    text = format_significant(voxels, _VOXEL_COUNT_DIGITS)
    minimum = record.min_voxels_across_wall
    flagged = any(w.quantity == _VOXELS_ACROSS_WALL_QUANTITY for w in record.warnings)
    if not (flagged and voxels < minimum):
        return text
    # This ends: with enough decimals the text is the exact value of the float. A count above
    # zero does not read as zero either, which a minimum far below 0.01 would allow.
    decimals = _VOXEL_COUNT_DECIMALS
    while not float(text) < minimum or (voxels > 0.0 and float(text) == 0.0):
        text = f"{voxels:.{decimals}f}"
        decimals += 1
    return text


def _wall_numbers(record: AnalysisRecord) -> tuple[str, str] | tuple[None, None]:
    """The numbers of an estimated thinnest wall and its uncertainty in millimeters.

    Rounded to the uncertainty, as in the ``mrf`` command and the app. ``(None, None)`` keeps the
    usual digits of the report: for a wall that is not an estimate, one without an uncertainty
    above zero, and a length too large for millimeters.
    """
    wall_m, uncertainty_m = record.thinnest_wall_m, record.thinnest_wall_uncertainty_m
    if record.thinnest_wall_source != "estimated" or wall_m is None or not uncertainty_m:
        return None, None
    try:
        return format_with_uncertainty_mm(wall_m, uncertainty_m)
    except ValueError:
        return None, None


def _wall(record: AnalysisRecord) -> str:
    # Only without such a warning is a missing wall "not found".
    if _wall_not_determined(record):
        return "not determined"
    if record.thinnest_wall_m is None:
        return "not found"
    voxels = record.voxels_across_thinnest_wall
    across = (
        ""
        if voxels is None
        else f", {_exact(voxels, shown=_voxel_count(voxels, record))} voxels across"
    )
    wall_number, uncertainty_number = _wall_numbers(record)
    value = _mm(record.thinnest_wall_m, number=wall_number)
    uncertainty = record.thinnest_wall_uncertainty_m
    if uncertainty is not None:
        value = f"{value} ± {_mm(uncertainty, number=uncertainty_number)}"
    source = record.thinnest_wall_source
    shown = _NOT_RECORDED if source is None else _e(source)
    return f"{value} ({shown}{across})"


def _volume(volume_m3: float) -> str:
    return _scaled(volume_m3, m3_to_cm3(volume_m3), "m3", "cm3")


def _area(area_m2: float) -> str:
    return _scaled(area_m2, m2_to_cm2(area_m2), "m2", "cm2")


def _volume_is_counted(modulus: ModulusRecord, warnings: Iterable[AnalysisWarning]) -> bool:
    """Whether the volume was counted in whole voxels: always before the first exact version."""
    prefix = _VOLUME_COUNTED_QUANTITY_PREFIX
    return modulus.is_older_than(_FIRST_EXACT_VOLUME_VERSION) or any(
        (w.quantity or "").startswith(prefix) for w in warnings
    )


def _modulus_volume_method(modulus: ModulusRecord, warnings: Iterable[AnalysisWarning]) -> str:
    """Whether the stored volume is exact, estimated in part or counted in whole voxels.

    The last two say where the reason is.
    """
    if modulus.is_older_than(_FIRST_EXACT_VOLUME_VERSION):
        return "counted in whole voxels"
    if _volume_is_counted(modulus, warnings):
        return "counted in whole voxels (the warnings give the reason)"
    if any(w.quantity == _VOLUME_SAMPLED_QUANTITY for w in warnings):
        return (
            "from the part of every voxel that is metal, estimated where bodies overlap (see the "
            "warnings)"
        )
    return "exact, from the part of every voxel that is metal"


def _reference_volume(modulus: ModulusRecord, warnings: Iterable[AnalysisWarning]) -> str:
    """The stored reference volume, marked where its overlap was counted on the voxel grid.

    That is so for a counted volume of bodies that overlap. A record that does not tell it, of
    method version 4 or older, is shown without a mark.
    """
    if modulus.reference_volume_m3 is None:
        return "not stored"
    text = _volume(modulus.reference_volume_m3)
    if modulus.is_older_than(_FIRST_UNION_REFERENCE_VERSION):
        return text
    stored = tuple(warnings)
    overlapping = any(w.code == _OVERLAPPING_SHELLS_CODE for w in stored)
    # The text does not name V: without a voxel in the casting there is none, but the overlap was
    # still looked for on the grid.
    if overlapping and _volume_is_counted(modulus, stored):
        text += " (estimated on the voxel grid, because bodies overlap)"
    return text


def _modulus_note(version: str, *, older: bool, newer: bool, advice: str) -> list[tuple[str, str]]:
    """The note for a modulus of an ``older`` or ``newer`` method ``version`` than the current.

    ``advice`` ends the note about an older one.
    """
    current = _CURRENT_MODULUS_VERSION.get() or ""
    if older:
        return [
            (
                "Modulus note",
                f"computed with an older modulus method (v{_e(version)}, current "
                f"v{_e(current)}){advice}",
            )
        ]
    if newer:
        return [("Modulus note", _newer_note("modulus method", version, current))]
    return []


def zone_moduli_note(zones: FeedingZonesRecord) -> list[tuple[str, str]]:
    """The note for the moduli of stored feeding zones of another method version.

    It advises no new analysis: the analysis can be current although its zones are not.
    """
    current = _CURRENT_MODULUS_VERSION.get()
    return _modulus_note(
        zones.modulus_version,
        older=current is not None and zones.has_older_moduli_than(current),
        newer=current is not None and zones.has_newer_moduli_than(current),
        advice="",
    )


def _modulus_rows(
    modulus: ModulusRecord | None, warnings: Iterable[AnalysisWarning]
) -> list[tuple[str, str]]:
    """Rows of the stored solidification modulus; every value is as stored, not recomputed."""
    warnings = tuple(warnings)
    if modulus is None:
        return [("Solidification modulus", "not computed (analysis stored before the modulus)")]
    current = _CURRENT_MODULUS_VERSION.get()
    note = _modulus_note(
        modulus.version,
        older=current is not None and modulus.is_older_than(current),
        newer=current is not None and modulus.is_newer_than(current),
        advice=f"; {_new_analysis_advice()}",
    )
    # Without a voxel in the casting there is no volume, so no method that gave it.
    volume_method: list[tuple[str, str]] = []
    if modulus.volume_m3 > 0.0:
        volume_method.append(("Modulus volume method", _modulus_volume_method(modulus, warnings)))
    # Beside the modulus, because a riser sized from V/A alone can be too small (issue #2528).
    riser = (
        [("Modulus for a riser", "not V/A: see the warnings")]
        if any(w.quantity == _UNRESOLVED_WALLS_QUANTITY for w in warnings)
        else []
    )
    return [
        (
            "Solidification modulus",
            "undefined" if modulus.modulus_m is None else _mm(modulus.modulus_m),
        ),
        *riser,
        ("Modulus method", f"{_e(modulus.method)} v{_e(modulus.version)}, {_e(modulus.region)}"),
        *note,
        ("Modulus volume V", _volume(modulus.volume_m3)),
        *volume_method,
        ("Modulus cooling area A", _area(modulus.cooling_area_m2)),
        ("Modulus contact area", _area(modulus.contact_area_m2)),
        ("Modulus unattributed area", _area(modulus.unattributed_area_m2)),
        ("Model volume (reference)", _reference_volume(modulus, warnings)),
    ]


def _timings(record: AnalysisRecord) -> str:
    """Seconds per stage (HTML), rounded to milliseconds; the exact value is in ``data-si``.

    From ``PLAIN_DECIMAL_MAX`` seconds up, three decimals would print a string of hundreds of
    digits (``1e300`` as a decimal), so there the duration is shown by
    :func:`format_significant` in exponent notation (``1e+300 s``).
    """
    if not record.timings_s:
        return "none recorded"
    return ", ".join(
        f"{_isolated(stage)} {_exact(seconds, 's', shown=f'{_seconds(seconds)} s')}"
        for stage, seconds in record.timings_s.items()
    )


def _seconds(seconds: float) -> str:
    """A stored duration for display: three decimals, or significant digits when huge.

    A stored ``-0.0`` is shown as ``0.000``, not ``-0.000``.
    """
    seconds = display_zero(seconds)
    if abs(seconds) < PLAIN_DECIMAL_MAX:
        return f"{seconds:.3f}"
    return format_significant(seconds)


def _grid_shape(record: AnalysisRecord) -> str:
    shape = record.grid.get("shape")
    # An empty list passes the element check below but has no count to show.
    if not isinstance(shape, list) or not shape:
        return "unknown"
    counts = [n for n in shape if isinstance(n, int) and not isinstance(n, bool)]
    if len(counts) != len(shape):
        return "unknown"
    return " x ".join(_exact(n) for n in counts)


def _results_file(record: AnalysisRecord, loaded: LoadedProject) -> str:
    if record.results_file is None:
        return "none"
    sha = _sha(loaded, record.results_file)
    return f"<code>{_e(record.results_file)}</code><br>SHA-256 {sha}"


def _cad_label(name: str) -> str:
    """Only a STEP file is a solid: ``mrf-project`` stores any file format under ``cad/``."""
    is_step = PurePosixPath(name).suffix.lower() in _STEP_SUFFIXES
    return "CAD solid" if is_step else "CAD file"


def _cad_file(loaded: LoadedProject, name: str) -> str:
    return f"<code>{_e(name)}</code><br>SHA-256 {_sha(loaded, name)}"


def _sha(loaded: LoadedProject, name: str) -> str:
    digest = _member_sha256(loaded, name)
    if digest is None:
        return "not available"
    return f"<code>{digest}</code>"


def _member_sha256(loaded: LoadedProject, name: str) -> str | None:
    """SHA-256 (hex) of the archive member ``name``, or ``None`` when the project lacks it.

    Within a ``render_html`` call each member is hashed at most once (see ``_MEMBER_DIGESTS``).
    """
    cache = _MEMBER_DIGESTS.get()
    if cache is not None and name in cache:
        return cache[name]
    content = loaded.files.get(name)
    if content is None:
        return None
    digest = hashlib.sha256(content).hexdigest()
    if cache is not None:
        cache[name] = digest
    return digest


def _own_version() -> str:
    try:
        return metadata.version("mrf-report")
    except metadata.PackageNotFoundError:
        return "unknown"
