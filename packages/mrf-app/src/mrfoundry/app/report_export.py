"""Write the HTML (or draft PDF) report of a ``.mrcast`` project to a file.

Shared by ``mrf report`` and the main window so both write the same bytes the same way. This
module does not import Qt at import time; the PDF renderer (:mod:`mrfoundry.app.report_pdf`,
Qt) is imported only when a PDF is written.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from mrfoundry.app.modulus_text import current_modulus_version
from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.project import LoadedProject, load_project_bytes
from mrfoundry.report import render_html, render_project_file
from mrfoundry.report.html import default_constants_dir

__all__ = [
    "REPORT_FORMATS",
    "OutputIsProjectFileError",
    "PdfFontsMissingError",
    "ProjectReplacedError",
    "check_report_arguments",
    "read_project_once",
    "render_loaded_report_html",
    "render_report_html",
    "report_format",
    "write_project_report",
    "write_report_bytes",
]

REPORT_FORMATS = ("html", "pdf")


class OutputIsProjectFileError(ValueError):
    """The output file chosen for the report is the project file itself."""


class PdfFontsMissingError(RuntimeError):
    """The PDF report cannot be rendered: the Qt platform has no fonts installed."""


class ProjectReplacedError(RuntimeError):
    """The project file on disk holds another casting model than the project in the window."""


def report_format(output: Path, requested: str | None = None) -> str:
    """``requested`` if given, else ``pdf`` for a ``.pdf`` suffix, else ``html``."""
    if requested is not None:
        return requested
    return "pdf" if output.suffix.lower() == ".pdf" else "html"


def write_project_report(
    project: Path, output: Path, *, overwrite: bool, fmt: str | None = None
) -> None:
    """Render the report of ``project`` and write it atomically to ``output``.

    The report is rendered completely before ``output`` is touched, then written to a
    temporary file in the same directory and moved into place, so a failure leaves an
    existing ``output`` unchanged. Raises ``FileNotFoundError`` for a missing project,
    :class:`OutputIsProjectFileError` (a ``ValueError``) when ``output`` is the project
    file itself, ``FileExistsError`` when
    ``output`` exists and ``overwrite`` is false, ``ProjectFileError`` for an unreadable
    project and ``OSError`` when writing fails. ``fmt`` is ``html`` or ``pdf`` (draft); by
    default it follows the suffix of ``output`` (see :func:`report_format`).
    """
    kind = report_format(output, fmt)
    html = render_report_html(project, output, overwrite=overwrite, fmt=fmt)
    content = html.encode("utf-8")
    if kind == "pdf":
        from mrfoundry.app.report_pdf import html_to_pdf_bytes

        content = html_to_pdf_bytes(html)
    write_report_bytes(output, content)


def render_report_html(
    project: Path, output: Path, *, overwrite: bool, fmt: str | None = None
) -> str:
    """Check the arguments of :func:`write_project_report` and return the report HTML.

    Qt-free, so the desktop app can run it in a background thread and then convert the HTML
    to PDF on the GUI thread (see :func:`write_report_bytes`). Raises what
    :func:`write_project_report` raises before it writes anything.
    """
    kind = check_report_arguments(project, output, overwrite=overwrite, fmt=fmt)
    return render_project_file(
        project, for_print=kind == "pdf", current_modulus_version=current_modulus_version()
    )


def check_report_arguments(
    project: Path, output: Path, *, overwrite: bool, fmt: str | None = None
) -> str:
    """Run the checks of :func:`render_report_html`; return the report format (no reading)."""
    kind = report_format(output, fmt)
    if kind not in REPORT_FORMATS:
        raise ValueError(f"unknown report format: {kind!r}")
    if not project.is_file():
        raise FileNotFoundError(f"project file not found: {project}")
    if output.resolve() == project.resolve() or (
        output.exists() and os.path.samefile(output, project)
    ):
        raise OutputIsProjectFileError(
            f"the report file must differ from the project file: {output}"
        )
    if output.exists() and not overwrite:
        raise FileExistsError(f"report file already exists: {output} (use --force)")
    return kind


def read_project_once(project: Path) -> tuple[LoadedProject, str]:
    """Read the ``.mrcast`` file once; return the loaded project and the SHA-256 of its bytes.

    The project and the hash come from the same bytes, so a file replaced while the caller
    works cannot make them disagree. Raises what ``load_project`` raises.
    """
    content = project.read_bytes()
    return load_project_bytes(content, name=project), hashlib.sha256(content).hexdigest()


def render_loaded_report_html(loaded: LoadedProject, project_sha256: str, fmt: str) -> str:
    """Return the report HTML of an already loaded project (the bytes of ``render_report_html``)."""
    return render_html(
        loaded,
        project_sha256=project_sha256,
        for_print=fmt == "pdf",
        current_modulus_version=current_modulus_version(),
        constants_dir=default_constants_dir(),
    )


def write_report_bytes(output: Path, content: bytes) -> None:
    """Write ``content`` to ``output`` through a temporary file in the same directory."""
    handle, temporary = create_temp_file(output.parent, prefix=f".{output.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(temporary, output)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
