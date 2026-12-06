"""Write the HTML report of a ``.mrcast`` project to a file (``mrf report`` and the desktop app).

Shared by the CLI and the main window so both write the same bytes the same way. This module
does not import Qt.
"""

from __future__ import annotations

import os
from pathlib import Path

from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.report import render_project_file

__all__ = ["OutputIsProjectFileError", "write_project_report"]


class OutputIsProjectFileError(ValueError):
    """The output file chosen for the report is the project file itself."""


def write_project_report(project: Path, output: Path, *, overwrite: bool) -> None:
    """Render the report of ``project`` and write it atomically to ``output``.

    The report is rendered completely before ``output`` is touched, then written to a
    temporary file in the same directory and moved into place, so a failure leaves an
    existing ``output`` unchanged. Raises ``FileNotFoundError`` for a missing project,
    :class:`OutputIsProjectFileError` (a ``ValueError``) when ``output`` is the project
    file itself, ``FileExistsError`` when
    ``output`` exists and ``overwrite`` is false, ``ProjectFileError`` for an unreadable
    project and ``OSError`` when writing fails.
    """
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
    html = render_project_file(project)
    handle, temporary = create_temp_file(output.parent, prefix=f".{output.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(html)
        os.replace(temporary, output)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
