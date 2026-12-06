"""Self-contained HTML report of a ``.mrcast`` project and its stored analyses.

The report is one HTML document with inline CSS: no network access, no scripts. Every
number comes from the stored records of the project; nothing is recomputed. The only
arithmetic is the unit conversion of lengths from meters (the stored SI unit) to
millimeters (the display unit of the app and the CLI). The exact SI value of every
converted length is kept in a ``data-si`` attribute.

All text that comes from the project file goes through :func:`html.escape`.

This first version covers what exists today: the project, the import provenance and the
distance analyses. The plan also asks for the source key and validity range of every
number; no rule produces a number yet, so the report says so instead of inventing a
source.
"""

import hashlib
import html
import json
import os
from collections.abc import Iterable
from contextvars import ContextVar
from importlib import metadata
from pathlib import Path

from mrfoundry.core.units import m2_to_cm2, m3_to_cm3, m_to_mm
from mrfoundry.project import (
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    LoadedProject,
    ModulusRecord,
    load_project,
)

__all__ = ["render_html", "render_project_file"]

_CSS = """
body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b}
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

_HASH_CHUNK_BYTES = 1024**2

# True while a print rendering (``render_html(for_print=True)``) is being built; read by the
# small formatting helpers so the flag need not be threaded through every section.
_FOR_PRINT: ContextVar[bool] = ContextVar("mrf_report_for_print", default=False)


def render_project_file(path: str | os.PathLike[str], *, for_print: bool = False) -> str:
    """Load the ``.mrcast`` file at ``path`` and return its HTML report.

    ``for_print`` is passed to :func:`render_html`.

    Raises:
        FileNotFoundError: ``path`` does not exist.
        ProjectFileError: The file is not a valid project (see
            :func:`mrfoundry.project.load_project`).
    """
    source = Path(path)
    project_sha256 = _sha256_file(source)
    return render_html(load_project(source), project_sha256=project_sha256, for_print=for_print)


def render_html(loaded: LoadedProject, *, project_sha256: str, for_print: bool = False) -> str:
    """Return the HTML report of ``loaded``.

    ``project_sha256`` is the SHA-256 (hex) of the ``.mrcast`` file as it is on disk; a
    loaded project does not know the bytes of its own file.

    ``for_print`` selects a variant for renderers without tooltips, ``data-si`` or
    ``<details>`` (a PDF): the exact SI value is printed inline after every converted
    number, the grid provenance sits under a normal heading, and tables carry plain cell
    padding and label widths. The default output (``False``) is unchanged.
    """
    token = _FOR_PRINT.set(for_print)
    try:
        return _render(loaded, project_sha256)
    finally:
        _FOR_PRINT.reset(token)


def _render(loaded: LoadedProject, project_sha256: str) -> str:
    project = loaded.project
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>{_e(project.name)} - mrFOUNDRY report</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>{_e(project.name)}</h1>",
        '<p class="note">mrFOUNDRY Cast Design - project report. All numbers are read from '
        "the stored records of the project and are not recomputed. " + _units_note() + "</p>",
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
    parts.extend(
        [_sources_section(), _versions_section(loaded), _hash_section(loaded, project_sha256)]
    )
    parts.append("</body></html>\n")
    return "\n".join(parts)


# --- sections ---------------------------------------------------------------------------


def _summary_section(loaded: LoadedProject) -> str:
    project = loaded.project
    total = sum(len(a.warnings) for a in project.analyses)
    rows = [
        ("Project name", _e(project.name)),
        ("Schema version", _e(project.schema_version)),
        ("Internal units", _e(project.units)),
        ("Created", _e(project.created_at.isoformat())),
        ("Modified", _e(project.modified_at.isoformat())),
        ("Alloy", _e(project.alloy_id) if project.alloy_id else "not set"),
        ("Stored analyses", _e(len(project.analyses))),
        ("Warnings in all analyses", _e(total)),
    ]
    return "<h2>Project</h2>" + _table(rows)


def _import_section(loaded: LoadedProject) -> str:
    reference = loaded.project.casting_model
    if reference is None:
        return "<h2>Model import</h2><p>No casting model is imported.</p>"
    rows = [
        ("Model file", f"<code>{_e(reference.path)}</code>"),
        ("Model file SHA-256", _sha(loaded.files.get(reference.path))),
        ("Original length unit", _e(reference.original_units)),
        ("Scale to meters", f"{_e(f'{reference.scale_to_m:.12g}')} m per original unit"),
        ("Mold top direction", _orientation(reference)),
        ("Parting plane", _parting_plane(reference)),
    ]
    rows.extend(("CAD solid", _cad_file(name, data)) for name, data in loaded.cad_files.items())
    out = ["<h2>Model import</h2>", _table(rows)]
    steps = loaded.provenance.steps
    if steps:
        out.append("<h3>Workflow steps</h3>" + _steps_table_open())
        for step in steps:
            params = ", ".join(f"{k}={v!r}" for k, v in step.parameters.items())
            outputs = ", ".join(step.outputs)
            detail = _e(params) + (f"<br>outputs: {_e(outputs)}" if outputs else "")
            out.append(
                f"<tr><td>{_e(step.name)}</td><td>{_e(step.timestamp.isoformat())}</td>"
                f"<td>{detail}</td></tr>"
            )
        out.append("</table>")
    return "\n".join(out)


def _analysis_section(number: int, record: AnalysisRecord, loaded: LoadedProject) -> str:
    rows = [
        ("Analysis", f"{_e(record.name)} v{_e(record.version)}"),
        ("Run at (UTC)", _e(record.created_at.isoformat())),
        ("Input model", f"<code>{_e(record.input_model.path)}</code>"),
        ("Input model SHA-256", f"<code>{_e(record.input_model.sha256)}</code>"),
        (
            "Input length unit",
            f"{_e(record.input_model.source_unit)} "
            f"(scale to meters {_e(f'{record.input_model.scale_to_m:.12g}')})",
        ),
        ("Grid", f"{_e(_grid_shape(record))} voxels"),
        ("Voxel spacing (x, y, z)", " x ".join(_mm(h) for h in record.spacing_m)),
        ("Thinnest wall", _wall(record)),
        ("Largest distance", _mm(record.max_distance_m)),
        *_modulus_rows(record.modulus),
        ("Voxels required across the wall", _e(f"{record.min_voxels_across_wall:g}")),
        ("Timings", _e(_timings(record))),
        ("Results file", _results_file(record, loaded)),
    ]
    grid_json = json.dumps(record.grid, indent=2, sort_keys=True, ensure_ascii=False)
    return "\n".join(
        [
            f'<h2 id="analysis-{number}">Analysis {number}: {_e(record.name)}</h2>',
            _warnings_block(record.warnings),
            _table(rows),
            _grid_block(grid_json),
        ]
    )


def _warnings_block(warnings: Iterable[AnalysisWarning]) -> str:
    items = list(warnings)
    if not items:
        return '<p class="ok">No warnings.</p>'
    lines = [f'<div class="warnings"><h3>Warnings ({len(items)})</h3><ul>']
    lines.extend(
        f"<li><strong>{_e(w.code)}</strong>: {_e(w.message)}{_warning_values(w)}</li>"
        for w in items
    )
    lines.append("</ul></div>")
    return "".join(lines)


def _warning_values(warning: AnalysisWarning) -> str:
    """The values a warning refers to, as stored (SI)."""
    unit = f" {warning.unit}" if warning.unit else ""
    bits = []
    if warning.quantity is not None:
        bits.append(f"quantity {warning.quantity}")
    if warning.value is not None:
        bits.append(f"value {warning.value:.6g}{unit}")
    if warning.valid_min is not None or warning.valid_max is not None:
        low = "-inf" if warning.valid_min is None else f"{warning.valid_min:.6g}"
        high = "+inf" if warning.valid_max is None else f"{warning.valid_max:.6g}"
        bits.append(f"valid range [{low}, {high}]{unit}")
    if not bits:
        return ""
    return f'<br><span class="note">{_e("; ".join(bits))}</span>'


def _sources_section() -> str:
    return (
        "<h2>Sources and validity ranges</h2>"
        "<p>This report contains no number computed by a rule, so no source key "
        "(<code>refs.bib</code>) or validity range applies to it yet. The values above "
        "are measured from the stored geometry and grid; the only validity ranges stored "
        "are those attached to the warnings. Rules, and with them a source key and a "
        "validity range for every number, are not part of this version of the report.</p>"
    )


def _versions_section(loaded: LoadedProject) -> str:
    rows = [
        ("Project schema version", _e(loaded.project.schema_version)),
        ("Report generator (mrf-report)", _e(_own_version())),
    ]
    rows.extend(
        (f"Tool: {name}", _e(version))
        for name, version in sorted(loaded.provenance.tool_versions.items())
    )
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
    rows.extend((f"File {name} SHA-256", _sha(loaded.files[name])) for name in sorted(loaded.files))
    return "<h2>Hashes</h2>" + _table(rows)


# --- helpers ----------------------------------------------------------------------------


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _steps_table_open() -> str:
    attributes = ' cellpadding="4" cellspacing="0"' if _FOR_PRINT.get() else ""
    return f"<table{attributes}><tr><th>Step</th><th>Time</th><th>Details</th></tr>"


def _units_note() -> str:
    if _FOR_PRINT.get():
        return (
            "Lengths are shown in millimeters, areas in cm2 and volumes in cm3; the exact "
            "stored SI value (m, m2 or m3) of each converted number is printed in "
            "parentheses after it."
        )
    return (
        "Lengths are shown in millimeters; the exact SI value (meters) is in the "
        "<code>data-si</code> attribute and the tooltip of each value."
    )


def _grid_block(grid_json: str) -> str:
    if _FOR_PRINT.get():
        return f"<h4>Grid provenance (stored, SI)</h4><pre>{_e(grid_json)}</pre>"
    return (
        "<details><summary>Grid provenance (stored, SI)</summary>"
        f"<pre>{_e(grid_json)}</pre></details>"
    )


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


def _scaled(value_si: float, shown: float, unit_si: str, unit: str) -> str:
    """A converted value with its exact stored SI value.

    Normally in ``data-si`` and the tooltip; for print, inline in parentheses.
    """
    si = f"{value_si!r} {unit_si}"
    text = f"{shown:.6g} {unit}"
    if _FOR_PRINT.get():
        return f"{_e(text)} ({_e(si)})"
    return f'<span data-si="{_e(si)}" title="{_e(si)}">{_e(text)}</span>'


def _mm(length_m: float) -> str:
    return _scaled(length_m, m_to_mm(length_m), "m", "mm")


def _orientation(reference: CastingModelRef) -> str:
    """The stored mold-top direction (model coordinates), or "not set" in older projects."""
    orientation = reference.mold_orientation
    if orientation is None:
        return "not set"
    vector = ", ".join(f"{component:.12g}" for component in orientation.up)
    axis = orientation.axis
    prefix = "" if axis is None else f"{axis} axis, "
    return f"{_e(prefix)}unit vector ({_e(vector)}) in model coordinates"


def _parting_plane(reference: CastingModelRef) -> str:
    """The stored flat parting plane: offset along the mold-top direction, or "not set"."""
    plane = reference.parting_plane
    if plane is None:
        return "not set"
    return f"flat, {_mm(plane.offset_m)} from the model origin along the mold top direction"


def _wall(record: AnalysisRecord) -> str:
    if record.thinnest_wall_m is None:
        return "not found"
    voxels = record.voxels_across_thinnest_wall
    across = "" if voxels is None else f", {voxels:.3g} voxels across"
    value = _mm(record.thinnest_wall_m)
    uncertainty = record.thinnest_wall_uncertainty_m
    if uncertainty is not None:
        value = f"{value} ± {_mm(uncertainty)}"
    return f"{value} ({_e(record.thinnest_wall_source)}{_e(across)})"


def _volume(volume_m3: float) -> str:
    return _scaled(volume_m3, m3_to_cm3(volume_m3), "m3", "cm3")


def _area(area_m2: float) -> str:
    return _scaled(area_m2, m2_to_cm2(area_m2), "m2", "cm2")


def _modulus_rows(modulus: ModulusRecord | None) -> list[tuple[str, str]]:
    """Rows of the stored solidification modulus; every value is as stored, not recomputed."""
    if modulus is None:
        return [("Solidification modulus", "not computed (analysis stored before the modulus)")]
    reference = modulus.reference_volume_m3
    return [
        (
            "Solidification modulus",
            "undefined" if modulus.modulus_m is None else _mm(modulus.modulus_m),
        ),
        ("Modulus method", f"{_e(modulus.method)} v{_e(modulus.version)}, {_e(modulus.region)}"),
        ("Modulus volume V", _volume(modulus.volume_m3)),
        ("Modulus cooling area A", _area(modulus.cooling_area_m2)),
        ("Modulus contact area", _area(modulus.contact_area_m2)),
        ("Modulus unattributed area", _area(modulus.unattributed_area_m2)),
        ("Model volume (reference)", "not stored" if reference is None else _volume(reference)),
    ]


def _timings(record: AnalysisRecord) -> str:
    if not record.timings_s:
        return "none recorded"
    return ", ".join(f"{stage} {seconds:.3f} s" for stage, seconds in record.timings_s.items())


def _grid_shape(record: AnalysisRecord) -> str:
    shape = record.grid.get("shape")
    if isinstance(shape, list) and all(isinstance(n, int) for n in shape):
        return " x ".join(str(n) for n in shape)
    return "unknown"


def _results_file(record: AnalysisRecord, loaded: LoadedProject) -> str:
    if record.results_file is None:
        return "none"
    sha = _sha(loaded.files.get(record.results_file))
    return f"<code>{_e(record.results_file)}</code><br>SHA-256 {sha}"


def _cad_file(name: str, content: bytes) -> str:
    return f"<code>{_e(name)}</code><br>SHA-256 {_sha(content)}"


def _sha(content: bytes | None) -> str:
    if content is None:
        return "not available"
    return f"<code>{hashlib.sha256(content).hexdigest()}</code>"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _own_version() -> str:
    try:
        return metadata.version("mrf-report")
    except metadata.PackageNotFoundError:
        return "unknown"
