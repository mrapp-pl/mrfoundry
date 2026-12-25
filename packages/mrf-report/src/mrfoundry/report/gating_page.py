"""Self-contained HTML page of one gating calculation (ADR 0016).

The page is :func:`~mrfoundry.report.gating_section.render_gating_section` in a complete document
with the styles of the project report: inline CSS, no script and nothing loaded from the network.
A project does not store a gating calculation, so this page is not part of the project report. It
names the model file with its SHA-256 and the length unit it was read in, the build commit and the
app version in the words of that report, because the page is the only record of which model the
calculation was made with. The unit is there because the SHA-256 is that of the file: one STL file
read in millimeters and in centimeters has one hash, but gives two castings.

A PDF has no tooltips. For it, ``for_print=True`` gives the print variant, by the means of the print
variant of the project report: the exact SI value is in the text, in parentheses after the number.

No number is calculated here. Every text from the caller goes through
:func:`~mrfoundry.report.html.escape_bidi_closed`.
"""

from collections.abc import Iterable
from typing import Final

from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import Result
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.report.html import (
    _DOCUMENT_END,
    _FOR_PRINT,
    _document_start,
    _exact,
    _notice_block,
    _table,
)
from mrfoundry.report.html import escape_bidi_closed as _e
from mrfoundry.workflow.gating import GatingCalculation, GatingInputs

__all__ = ["render_gating_page"]

# The caller gives the direction, because the calculation does not record it.
_MOLD_TOP_NOTE: Final = (
    "the direction the levels were measured along, which the calculation itself does not record"
)

_EXACT_VALUE_NOTE: Final = (
    "The exact SI value of a converted or rounded number is in the <code>data-si</code> attribute "
    "and the tooltip of the value."
)
_EXACT_VALUE_NOTE_PRINT: Final = (
    "The exact SI value of a converted or rounded number is printed in parentheses after it. "
    "The numbers in the warnings can be rounded, without the exact value."
)


def render_gating_page(
    inputs: GatingInputs,
    result: Result[GatingCalculation],
    *,
    project_name: str,
    model_path: str,
    model_sha256: str,
    model_length_unit: str,
    model_scale_to_m: float,
    model_unit_assumed: bool,
    mold_top: str,
    gate_level_source: str,
    build_commit: str,
    app_version: str,
    import_warnings: Iterable[str] = (),
    for_print: bool = False,
) -> str:
    """Return the HTML document of a gating calculation made for a project.

    The same arguments give the same text.

    Args:
        inputs: The inputs the calculation was made with.
        result: What :func:`~mrfoundry.workflow.gating.calculate_gating` returned for ``inputs``.
        project_name: The name of the project whose casting model was used.
        model_path: The path of that casting model in the project, e.g. ``"input/part.stl"``.
        model_sha256: SHA-256 (hex) of the model file the calculation was made with.
        model_length_unit: The length unit that file was read in, e.g. ``"mm"``.
        model_scale_to_m: Length of one ``model_length_unit`` in meters.
        model_unit_assumed: Whether the import assumed that unit, because the file has none and
            the user gave none. The page then says so.
        mold_top: The mold top direction the levels are measured along, as text.
        gate_level_source: Where the reference gate level comes from, as text.
        build_commit: The commit of the program that makes the page, as
            :func:`mrfoundry.project.build_identity.build_versions` gives it.
        app_version: The version of that program, from the same function.
        import_warnings: The warnings of reading the casting model, which ``result`` does not have.
        for_print: Return the variant for a renderer without tooltips (a PDF), as
            :func:`~mrfoundry.report.html.render_html` does. The default is the page for a screen.

    Raises:
        ValueError: See :func:`~mrfoundry.report.gating_section.render_gating_section`.
        TypeError: As above.
    """
    token = _FOR_PRINT.set(for_print)
    try:
        return _render(
            inputs,
            result,
            project_name=project_name,
            model_path=model_path,
            model_sha256=model_sha256,
            model_length_unit=model_length_unit,
            model_scale_to_m=model_scale_to_m,
            model_unit_assumed=model_unit_assumed,
            mold_top=mold_top,
            gate_level_source=gate_level_source,
            build_commit=build_commit,
            app_version=app_version,
            import_warnings=import_warnings,
        )
    finally:
        _FOR_PRINT.reset(token)


def _render(
    inputs: GatingInputs,
    result: Result[GatingCalculation],
    *,
    project_name: str,
    model_path: str,
    model_sha256: str,
    model_length_unit: str,
    model_scale_to_m: float,
    model_unit_assumed: bool,
    mold_top: str,
    gate_level_source: str,
    build_commit: str,
    app_version: str,
    import_warnings: Iterable[str],
) -> str:
    parts = [
        _document_start(f"{_e(project_name)} - mrFOUNDRY gating calculation"),
        f"<h1>{_e(project_name)}</h1>",
        '<p class="note">mrFOUNDRY Cast Design - gating calculation. The calculation is not stored '
        "in the project: this page shows it as it was when the page was written, and a later "
        "change of the project or of the inputs does not change the page. "
        f"{_EXACT_VALUE_NOTE_PRINT if _FOR_PRINT.get() else _EXACT_VALUE_NOTE}</p>",
        "<h2>Project</h2>",
        _table(
            [
                ("Project name", _e(project_name)),
                ("Model file", f"<code>{_e(model_path)}</code>"),
                ("Model file SHA-256", f"<code>{_e(model_sha256)}</code>"),
                (
                    "Input length unit",
                    _length_unit(model_length_unit, model_scale_to_m, assumed=model_unit_assumed),
                ),
                ("Mold top of the project", f"{_e(mold_top)} ({_MOLD_TOP_NOTE})"),
                ("Reference gate level from", _e(gate_level_source)),
            ]
        ),
    ]
    if items := [f"<li>{_e(message)}</li>" for message in import_warnings]:
        parts.append(_notice_block("Warnings of reading the casting model", items))
    parts += [
        render_gating_section(inputs, result, has_other_warnings=bool(items), mold_top_shown=True),
        "<h2>Software versions</h2>",
        _table(
            [
                ("Build commit", f"<code>{_e(build_commit)}</code>"),
                ("App version (mrf-app)", _e(app_version)),
            ]
        ),
        _DOCUMENT_END,
    ]
    return "\n".join(parts)


def _length_unit(unit: str, scale_to_m: float, *, assumed: bool) -> str:
    """The unit and its scale, as in the row "Input length unit" of an analysis in the report.

    An assumed unit is marked with the words of ``mrf info`` and of the report's assumptions.
    """
    scale = _exact(scale_to_m, "m", shown=f"{format_significant(scale_to_m, 12)} m")
    return f"{_e(unit)}{', assumed' if assumed else ''} (scale to meters {scale} per original unit)"
