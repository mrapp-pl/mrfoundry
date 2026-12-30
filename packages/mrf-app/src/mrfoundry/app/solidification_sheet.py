"""The sheet of a solidification run: made right after the run, written later.

The page of :func:`mrfoundry.report.solidification_page.render_solidification_page` needs the run
and its inputs. Only the child process of :mod:`mrfoundry.app.solidification_job` has them, and a
results file does not hold all that the page shows. So the child makes the page with
:func:`make_solidification_sheet`, as a text for the screen and one for a PDF, and the outcome of
the run carries both.

:func:`write_solidification_sheet` writes one of them in the process of the caller. Only that
function loads Qt, and only for a PDF; the window calls it in its main thread, as every PDF.
"""

from __future__ import annotations

import errno
import os
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.model_unit import unit_was_assumed
from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.report_export import (
    OutputIsProjectFileError,
    render_pdf_bytes,
    report_format,
    write_report_bytes,
)
from mrfoundry.project import AnalysisWarning, LoadedProject
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.solidification_page import render_solidification_page

if TYPE_CHECKING:
    from mrfoundry.app.solidification_job import SolidificationEstimate, SolidificationOutcome
    from mrfoundry.workflow import ImportResult, SolidificationInputs, SolidificationRun

__all__ = [
    "SheetFailure",
    "SolidificationSheet",
    "make_solidification_sheet",
    "write_solidification_sheet",
]


@dataclass(frozen=True)
class SolidificationSheet:
    """The finished page of a run.

    Attributes:
        html: the page for a screen, with the exact SI values in tooltips.
        print_html: the same page for a PDF, with the exact SI values in the text.
    """

    html: str
    print_html: str


@dataclass(frozen=True)
class SheetFailure:
    """Why a run has no page.

    Attributes:
        reason: the type and the text of the error, in English.
        traceback: its traceback in the child process, for the log.
    """

    reason: str
    traceback: str


@dataclass(frozen=True)
class _ReadModel:
    """The part of an ``ImportResult`` that :func:`unit_was_assumed` reads."""

    source_unit: str
    warnings: tuple[AnalysisWarning, ...]


def make_solidification_sheet(
    project: LoadedProject,
    inputs: SolidificationInputs,
    run: SolidificationRun,
    *,
    model_volume_m3: float | None,
) -> SolidificationSheet | SheetFailure:
    """The page of ``run``, which was made with ``project`` and ``inputs``.

    An error gives a :class:`SheetFailure` and is not raised: the run can have taken hours.
    ``run.warnings`` must have those of the models of the bodies, as the page shows them.
    ``model_volume_m3`` is that of the prepared run, which the run does not keep.
    """
    try:
        versions = build_versions()
        # The run records the path, the SHA-256, the unit and the scale of the model file, but only
        # the project has the name that the file had before it was imported.
        html, print_html = (
            render_solidification_page(
                inputs,
                run,
                project_name=project.project.name,
                build_commit=versions[BUILD_COMMIT_KEY],
                app_version=versions[APP_VERSION_KEY],
                model_source_file=_source_file(project, run),
                model_unit_assumed=_unit_was_assumed(project, run),
                model_volume_m3=model_volume_m3,
                for_print=for_print,
            )
            for for_print in (False, True)
        )
    except Exception as error:
        name, text = type(error).__name__, str(error)
        return SheetFailure(f"{name}: {text}" if text else name, traceback.format_exc())
    return SolidificationSheet(html, print_html)


def _source_file(project: LoadedProject, run: SolidificationRun) -> str | None:
    """The name of the model file of ``run`` before its import, or ``None`` when it is not known.

    Only an import step of the same content (SHA-256) and of the same file in the project counts.
    When such steps give different names, none is chosen.
    """
    from mrfoundry.workflow import IMPORT_STEP_NAME

    model = run.provenance["model"]
    names = {
        step.parameters.get("source_file")
        for step in project.provenance.steps
        if step.name == IMPORT_STEP_NAME
        and step.parameters.get("source_sha256") == model["sha256"]
        and model["path"] in step.outputs
    }
    name = names.pop() if len(names) == 1 else None
    return name if isinstance(name, str) and name else None


def _unit_was_assumed(project: LoadedProject, run: SolidificationRun) -> bool:
    # A run does not keep the import of its model, but its unit and, with the same texts, its
    # warnings. Those of the models of the bodies start with the name of the body.
    model = _ReadModel(run.provenance["model"]["source_unit"], run.warnings)
    return unit_was_assumed(project, cast("ImportResult", model))


def write_solidification_sheet(
    outcome: SolidificationOutcome,
    estimate: SolidificationEstimate,
    output: Path,
    *,
    overwrite: bool = False,
) -> None:
    """Write the page of ``outcome`` to ``output``: a draft PDF for ``.pdf``, otherwise HTML.

    The content is complete before ``output`` is touched, and it is moved into place in one step
    (:func:`~mrfoundry.app.report_export.write_report_bytes`), so an error leaves an old file as it
    was.

    Args:
        outcome: the outcome of the run, also that of a ``ResultsNotSavedError``.
        estimate: the estimate the run was started with; it names the files that the run read.
        output: the file to write.
        overwrite: whether a file at ``output`` may be replaced. The files of the run never are.

    Raises:
        OutputIsProjectFileError: ``output`` is the project file.
        ValueError: ``output`` is another file of the run, is in a folder with its materials or has
            the name of a project; or the run has no page.
        FileExistsError: ``output`` exists and ``overwrite`` is false.
        PdfQtMissingError: a library that the PDF needs is missing.
        PdfFontsMissingError: Qt has no fonts for the PDF.
        OSError: the file cannot be written, or whether it is a file of the run cannot be checked.
    """
    sheet = outcome.sheet
    if isinstance(sheet, SheetFailure):
        raise ValueError(f"the run has no page to write: {sheet.reason}")
    _check_output(outcome, estimate, output)
    if path_exists(output) and not overwrite:
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(output))
    if report_format(output) == "pdf":
        content = render_pdf_bytes(sheet.print_html, subject="the PDF file")
    else:
        content = sheet.html.encode("utf-8")
    write_report_bytes(output, content, error_prefix="")


def _check_output(
    outcome: SolidificationOutcome, estimate: SolidificationEstimate, output: Path
) -> None:
    """Refuse to replace a project or a file of the run, also through a link."""
    request = estimate.request
    if _same_file(output, request.project):
        raise OutputIsProjectFileError(f"the output must differ from the project file: {output}")
    if writes_to_project_name(output):
        raise ValueError(
            f"the output cannot end in .mrcast, the suffix of a project (nor be a link to such a "
            f"file): {output}"
        )
    if _same_file(output, request.inputs):
        raise ValueError(f"the output must differ from the input file: {output}")
    # The two differ when the file that was written got a number in its name.
    for results in (outcome.requested_results, outcome.results):
        if results is not None and _same_file(output, results):
            raise ValueError(f"the output must differ from the results file: {output}")
    target = Path(os.path.realpath(output))
    for folder in (request.profile, request.public_materials):
        if folder is not None and target.is_relative_to(os.path.realpath(folder)):
            raise ValueError(f"the output cannot be in a folder with materials: {output}")
    # What is left of the files that were read are the models of the bodies.
    for path, _ in estimate.hashes:
        if _same_file(output, path):
            raise ValueError(f"the output must differ from the model of a body: {output}")
