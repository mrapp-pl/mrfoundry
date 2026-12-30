"""Self-contained HTML page of one solidification run (ADR 0014).

The page is :func:`~mrfoundry.report.solidification_section.render_solidification_section` in a
complete document with the styles of the project report: inline CSS, no script and nothing loaded
from the network. A project does not store a solidification run, so this page is not part of the
project report, and it says so. It names the model file with its SHA-256 and the length unit it was
read in, the build commit and the app version, as the page of a gating calculation does
(:mod:`mrfoundry.report.gating_page`).

A PDF has no tooltips. For it, ``for_print=True`` gives the print variant: the exact SI value is in
the text, in parentheses after the number.

The page calculates no number of its own; the section says which it derives for display. Every text
from the caller goes through :func:`~mrfoundry.report.html.escape_bidi_closed`.

Importing this module loads the solver, so the package does not import it (#2690).
"""

from collections.abc import Mapping
from typing import Any, Final

from mrfoundry.report.gating_page import _EXACT_VALUE_NOTE, _EXACT_VALUE_NOTE_PRINT, _length_unit
from mrfoundry.report.html import _DOCUMENT_END, _FOR_PRINT, _document_start, _table
from mrfoundry.report.html import escape_bidi_closed as _e
from mrfoundry.report.solidification_section import render_solidification_section
from mrfoundry.workflow.solidification import SolidificationInputs, SolidificationRun

__all__ = ["render_solidification_page"]

_NOT_KNOWN: Final = "<strong>not known</strong>"


def render_solidification_page(
    inputs: SolidificationInputs,
    run: SolidificationRun,
    *,
    project_name: str,
    build_commit: str,
    app_version: str,
    model_path: str | None = None,
    model_source_file: str | None = None,
    model_sha256: str | None = None,
    model_length_unit: str | None = None,
    model_scale_to_m: float | None = None,
    model_unit_assumed: bool | None = None,
    model_volume_m3: float | None = None,
    for_print: bool = False,
) -> str:
    """Return the HTML document of a solidification run.

    The same arguments give the same text.

    A run of a project records its model file, so the caller can leave out the path, the SHA-256,
    the length unit and its scale. A run of a surface mesh does not. What neither the caller nor the
    run knows is named as not known. A run never knows the original name of the model file: it reads
    the copy in the project, whose name can differ.

    Args:
        inputs: The inputs the run was made with.
        run: What :func:`~mrfoundry.workflow.solidification.run_solidification` returned for
            ``inputs``, with the warnings of the other bodies as
            :func:`~mrfoundry.report.solidification_section.render_solidification_section` says.
        project_name: The name of the project, or another title of the run.
        build_commit: The commit of the program that makes the page, as
            :func:`mrfoundry.project.build_identity.build_versions` gives it.
        app_version: The version of that program, from the same function.
        model_path: The path of the casting model, e.g. ``"input/part.stl"``.
        model_source_file: The name the model file had when it was imported into the project, e.g.
            ``"Part 1.stl"``.
        model_sha256: SHA-256 (hex) of the model file the run was made with.
        model_length_unit: The length unit that file was read in, e.g. ``"mm"``.
        model_scale_to_m: Length of one ``model_length_unit`` in meters.
        model_unit_assumed: Whether the import assumed that unit, because the file has none and
            the user gave none. A run does not record it.
        model_volume_m3: The volume of the casting model, as
            :func:`~mrfoundry.report.solidification_section.render_solidification_section` takes
            it. A run does not record it.
        for_print: Return the variant for a renderer without tooltips (a PDF), as
            :func:`~mrfoundry.report.html.render_html` does. The default is the page for a screen.

    Raises:
        ValueError: The run was not made with ``inputs``, or it records another model file.
    """
    token = _FOR_PRINT.set(for_print)
    try:
        model = _model(
            run,
            path=model_path,
            sha256=model_sha256,
            source_unit=model_length_unit,
            scale_to_m=model_scale_to_m,
        )
        return "\n".join(
            [
                _document_start(f"{_e(project_name)} - mrFOUNDRY solidification simulation"),
                f"<h1>{_e(project_name)}</h1>",
                '<p class="note">mrFOUNDRY Cast Design - solidification simulation. This page is '
                "not part of the project report, and the run is not stored in the project: the "
                "page shows it as it was when the page was written, and a later change of the "
                "project or of the inputs does not change the page. "
                f"{_EXACT_VALUE_NOTE_PRINT if for_print else _EXACT_VALUE_NOTE}</p>",
                "<h2>Casting model</h2>",
                _table(
                    _model_rows(
                        model, source_file=model_source_file, unit_assumed=model_unit_assumed
                    )
                ),
                render_solidification_section(inputs, run, model_volume_m3=model_volume_m3),
                "<h2>Software versions</h2>",
                _table(_version_rows(run, build_commit=build_commit, app_version=app_version)),
                _DOCUMENT_END,
            ]
        )
    finally:
        _FOR_PRINT.reset(token)


def _model(run: SolidificationRun, **given: str | float | None) -> dict[str, Any]:
    """What the caller or the run knows about the model file; ``None`` for what neither does."""
    recorded = run.provenance["model"] or {}
    sha256 = given["sha256"]
    if isinstance(sha256, str) and recorded:  # some programs print a hash in capitals
        given["sha256"] = sha256.lower()
    for name, value in given.items():
        if recorded and value is not None and value != recorded[name]:
            raise ValueError(f"the run was made with another model file: {name} differs")
    return {name: recorded.get(name, value) for name, value in given.items()}


def _model_rows(
    model: Mapping[str, Any], *, source_file: str | None, unit_assumed: bool | None
) -> list[tuple[str, str]]:
    path, sha256, unit = model["path"], model["sha256"], model["source_unit"]
    if unit is None:
        length_unit = _NOT_KNOWN
    elif model["scale_to_m"] is None:
        length_unit = f"{_e(unit)}{', assumed' if unit_assumed else ''} (scale to meters not known)"
    else:
        length_unit = _length_unit(unit, model["scale_to_m"], assumed=bool(unit_assumed))
    if unit is not None and unit_assumed is None:
        length_unit += "; not stated here whether this unit was assumed"
    return [
        ("Model file", _NOT_KNOWN if path is None else f"<code>{_e(path)}</code>"),
        (
            "Original file name",
            _NOT_KNOWN if source_file is None else f"<code>{_e(source_file)}</code>",
        ),
        ("Model file SHA-256", _NOT_KNOWN if sha256 is None else f"<code>{_e(sha256)}</code>"),
        ("Input length unit", length_unit),
    ]


def _version_rows(
    run: SolidificationRun, *, build_commit: str, app_version: str
) -> list[tuple[str, str]]:
    solver, workflow = run.result.provenance["solver"], run.provenance["workflow"]
    return [
        ("Build commit", f"<code>{_e(build_commit)}</code>"),
        ("App version (mrf-app)", _e(app_version)),
        ("Run prepared at", _e(run.provenance["created_at"])),
        ("Version of the solver method", _e(solver["version"])),
        ("Version of the workflow step", _e(workflow["version"])),
        ("Time step computed by", _e(solver["update_step"])),
    ]
