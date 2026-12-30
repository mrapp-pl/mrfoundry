"""Analysis > Export gating calculation: the shown result as an HTML page or a draft PDF.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern of
:mod:`mrfoundry.app.main_window_report`.

The page is that of ``mrf gating --html`` and ``--pdf``
(:func:`mrfoundry.report.gating_page.render_gating_page`), made from the shown result and the
request it was calculated with. Nothing is calculated again and the project file is not read, so
the page is made at once, without a background job. It is in English, as the project report.
"""

from __future__ import annotations

import logging
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.cli_project_edit import _mold_top_text
from mrfoundry.app.error_texts import describe_write_error, log_error, show_error_dialog
from mrfoundry.app.file_suffix import file_stem
from mrfoundry.app.main_window_report import REPORT_SUFFIX
from mrfoundry.app.model_unit import model_import_warnings, unit_was_assumed
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.report_export import (
    OutputIsProjectFileError,
    render_pdf_bytes,
    report_format,
    write_report_bytes,
)
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.gating_page import render_gating_page

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = ["export_gating_page", "export_gating_page_dialog"]

_log = logging.getLogger(__name__)

_NAME_SUFFIX: Final = "-gating"
"""Added to the project name in the suggested file name, so that it is not that of the report."""

_FROM_PARTING_PLANE: Final = (
    "the parting plane of the project (the field in the panel Gating inputs is empty)"
)
_FROM_PANEL: Final = "the panel Gating inputs"


class _ProjectNameError(ValueError):
    """The output would get the name of a project."""


class _OutputIsInputFileError(ValueError):
    """The output is the file the gating inputs were loaded from or saved to."""


def export_gating_page_dialog(window: MainWindow) -> bool:
    """Ask for an HTML or PDF file and write the shown gating calculation to it.

    Returns whether the file was written: ``False`` without a shown result, while a job runs, when
    the dialog gives no file to write (``MainWindow._ask_save_path``) and after an error, which is
    shown. A parting height that is typed but not confirmed is committed first, as before a
    calculation; the result is removed if it depends on that height.
    """
    window.parting_plane_panel.commit_pending_input()
    project = window._project_path
    if project is None or window._gating.shown is None or window.is_busy:
        return False
    suggested = project.with_name(file_stem(project) + _NAME_SUFFIX + REPORT_SUFFIX)
    output = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Export gating calculation"),
        suggested,
        window.report_file_filters(),
        lambda chosen, selected_filter: window.report_output_path(
            chosen, selected_filter, suggested.name
        ),
        partial(_show_error, window),
    )
    return output is not None and window.export_gating_page(output)


def export_gating_page(window: MainWindow, output: Path) -> bool:
    """Write the shown gating calculation to ``output``; return whether that was done.

    The format follows the suffix of ``output`` (``.pdf`` is PDF, anything else HTML). An existing
    file is replaced, which the file dialog has confirmed, but never a project or the file of the
    gating inputs. After an error, which is shown, the old file is still there.
    """
    if window._gating.shown is None or window.is_busy:
        return False
    try:
        _check_output(window, output)
        for_print = report_format(output) == "pdf"
        page = _page(window, for_print=for_print)
        content = (
            render_pdf_bytes(page, subject="the PDF file") if for_print else page.encode("utf-8")
        )
        write_report_bytes(output, content, error_prefix="")
    except Exception as error:
        _show_error(window, output, error)
        return False
    window.statusBar().showMessage(
        QCoreApplication.translate("MainWindow", "Gating calculation written: {file}").format(
            file=output.name
        )
    )
    return True


def _page(window: MainWindow, *, for_print: bool) -> str:
    """The page of the shown result. The project and its mold top are those of the result:
    ``main_window_gating.update_gating`` removes it when they change. The SHA-256 and the
    length unit are those of the file the shown mesh was read from."""
    request, result = window._gating.shown, window.gating_result_panel.result
    loaded, imported = window._loaded_project, window._import_result
    assert request is not None
    assert result is not None
    assert loaded is not None
    assert imported is not None
    reference = loaded.project.casting_model
    assert reference is not None
    versions = build_versions()
    return render_gating_page(
        request.inputs,
        result,
        project_name=loaded.project.name,
        model_path=reference.path,
        model_sha256=imported.sha256,
        model_length_unit=imported.source_unit,
        model_scale_to_m=imported.scale_to_m,
        model_unit_assumed=unit_was_assumed(loaded, imported),
        mold_top=_mold_top_text(window.mold_orientation),
        gate_level_source=_FROM_PARTING_PLANE if request.from_parting_plane else _FROM_PANEL,
        build_commit=versions[BUILD_COMMIT_KEY],
        app_version=versions[APP_VERSION_KEY],
        import_warnings=[warning.message for warning in model_import_warnings(loaded, imported)],
        for_print=for_print,
    )


def _check_output(window: MainWindow, output: Path) -> None:
    """Refuse to replace a project or the file of the gating inputs, also through a link."""
    project, inputs = window._project_path, window.gating_input_panel.path
    if project is not None and _same_file(output, project):
        raise OutputIsProjectFileError(f"the output must differ from the project file: {output}")
    if writes_to_project_name(output):
        raise _ProjectNameError(
            f"the output cannot end in .mrcast, the suffix of a project (nor be a link to such a "
            f"file): {output}"
        )
    if inputs is not None and _same_file(output, inputs):
        raise _OutputIsInputFileError(
            f"the output must differ from the file of the gating inputs: {output}"
        )


def _reason(output: Path, error: BaseException) -> str:
    if isinstance(error, _ProjectNameError):
        return QCoreApplication.translate(
            "MainWindow",
            "The name ends in .mrcast, the suffix of a project, or is a link to such a file.",
        )
    if isinstance(error, _OutputIsInputFileError):
        return QCoreApplication.translate(
            "MainWindow", "The output file must differ from the file of the gating inputs."
        )
    return describe_write_error(error, output)


def _show_error(window: MainWindow, output: Path, error: BaseException) -> None:
    log_error(_log, f"gating calculation {output.name}", error)
    text = QCoreApplication.translate(
        "MainWindow", "The gating calculation {name} could not be written:\n{reason}"
    ).format(name=output.name, reason=_reason(output, error))
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Cannot export gating calculation"),
        text,
        error,
    )
