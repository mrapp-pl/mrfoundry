"""Write the HTML (or draft PDF) report of a ``.mrcast`` project to a file.

Shared by ``mrf report`` and the main window so both write the same bytes the same way.
``mrf gating`` makes its PDF with :func:`render_pdf_bytes` too. This module does not import Qt
at import time; the PDF renderer (:mod:`mrfoundry.app.report_pdf`, Qt) is imported only when a
PDF is written.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION, OLDEST_CURRENT_FIELD_VERSION
from mrfoundry.app.analysis_version_text import (
    predates_grid_checks,
    predates_triangle_repair,
)
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.modulus_text import current_modulus_version
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.project import LoadedProject, load_project_bytes
from mrfoundry.project.archive import existing_regular_file, keep_owner_and_mode

if TYPE_CHECKING:
    from mrfoundry.report import ReportedGating

__all__ = [
    "REPORT_FORMATS",
    "GatingSource",
    "OutputIsProjectFileError",
    "PdfFontsMissingError",
    "PdfQtMissingError",
    "ProjectReplacedError",
    "check_report_arguments",
    "read_project_once",
    "render_loaded_report_html",
    "render_pdf_bytes",
    "render_report_html",
    "report_format",
    "write_project_report",
    "write_report_bytes",
]

REPORT_FORMATS = ("html", "pdf")

type GatingSource = Callable[[LoadedProject], ReportedGating]
"""Gives the gating calculation to show in the report of the project just read from its file."""

# Most file systems limit one name to 255 bytes (ext4, APFS, XFS) or 255 UTF-16 units (NTFS);
# a name never has fewer UTF-8 bytes than UTF-16 units, so 255 UTF-8 bytes fits both.
_MAX_NAME_BYTES = 255
_TEMP_RANDOM_BYTES = 16  # ``create_temp_file`` puts 16 hex digits between prefix and suffix
_TEMP_SUFFIX = ".tmp"
_REPORT_ERROR_PREFIX = "cannot write the report: "


def _temp_prefix(target_name: str) -> str:
    """Return the prefix of the temporary file for ``target_name``, cut to fit one name.

    The temporary name is ``"." + name + "." + 16 hex digits + ".tmp"``, 22 bytes longer
    than ``target_name``, so a target name near the limit would make it too long (#893).
    The copied name is cut at whole characters until the full temporary name is at most
    255 bytes in the file-system encoding; the random part and the suffix stay.
    """
    budget = _MAX_NAME_BYTES - _TEMP_RANDOM_BYTES - len(_TEMP_SUFFIX) - len("..")
    name = target_name
    while len(os.fsencode(name)) > budget:
        name = name[:-1]
    return f".{name}."


class OutputIsProjectFileError(ValueError):
    """The output file chosen for the report is the project file itself."""


class PdfFontsMissingError(RuntimeError):
    """The PDF cannot be rendered: the Qt platform has no fonts installed."""


class PdfQtMissingError(RuntimeError):
    """The PDF cannot be rendered: a Qt library, or a system library it needs, is missing."""


class ProjectReplacedError(RuntimeError):
    """The project file on disk holds another casting model than the project in the window."""


def report_format(output: Path, requested: str | None = None) -> str:
    """``requested`` if given, else ``pdf`` for a ``.pdf`` suffix, else ``html``."""
    if requested is not None:
        return requested
    return "pdf" if file_suffix(output).lower() == ".pdf" else "html"


def write_project_report(
    project: Path,
    output: Path,
    *,
    overwrite: bool,
    fmt: str | None = None,
    gating: GatingSource | None = None,
) -> None:
    """Render the report of ``project`` and write it atomically to ``output``.

    The report is rendered completely before ``output`` is touched, then written to a
    temporary file in the same directory and moved into place, so a failure leaves an
    existing ``output`` unchanged. Raises ``FileNotFoundError`` for a missing project,
    :class:`OutputIsProjectFileError` (a ``ValueError``) when ``output`` is the project
    file itself, ``ValueError`` when ``output`` ends in ``.mrcast`` or is a link to
    such a file (it would replace another project), ``FileExistsError`` when
    ``output`` exists and ``overwrite`` is false, ``ProjectFileError`` for an unreadable
    project and ``OSError`` when reading the project (it names ``project``, see
    :func:`read_project_once`) or writing fails. A PDF raises :class:`PdfQtMissingError`
    when the Qt renderer cannot be imported (for example a missing system library such as
    ``libEGL.so.1``) and :class:`PdfFontsMissingError` when Qt has no fonts; neither writes
    ``output``. ``fmt`` is ``html`` or ``pdf`` (draft); by default it follows the suffix of
    ``output`` (see :func:`report_format`).

    ``gating`` gives a gating calculation to show. It is called with the project as read for the
    report, after the checks of the arguments; an error it raises leaves ``output`` unchanged.
    """
    kind = report_format(output, fmt)
    html = render_report_html(project, output, overwrite=overwrite, fmt=fmt, gating=gating)
    content = render_pdf_bytes(html) if kind == "pdf" else html.encode("utf-8")
    write_report_bytes(output, content)


def render_pdf_bytes(html: str, *, subject: str = "the PDF report") -> bytes:
    """Return the draft PDF of ``html`` (:func:`mrfoundry.app.report_pdf.html_to_pdf_bytes`).

    Raises :class:`PdfQtMissingError` when the Qt renderer cannot be imported; its message
    starts with ``subject``. Raises :class:`PdfFontsMissingError` when Qt has no fonts. An
    ``ImportError`` from a module of mrFOUNDRY is a program error and is raised unchanged.
    """
    try:
        from mrfoundry.app.report_pdf import html_to_pdf_bytes
    except ImportError as exc:
        if (exc.name or "").startswith("mrfoundry"):
            raise  # our own module is broken: a program error, not the environment
        detail = " ".join(str(exc).split())  # one line, whatever the loader printed
        raise PdfQtMissingError(
            f"{subject} needs the Qt libraries, and one could not be loaded: {detail}"
        ) from exc
    return html_to_pdf_bytes(html)


def render_report_html(
    project: Path,
    output: Path,
    *,
    overwrite: bool,
    fmt: str | None = None,
    gating: GatingSource | None = None,
) -> str:
    """Check the arguments of :func:`write_project_report` and return the report HTML.

    Qt-free, so the desktop app can run it in a background thread and then convert the HTML
    to PDF on the GUI thread (see :func:`write_report_bytes`). Raises what
    :func:`write_project_report` raises before it writes anything.
    """
    kind = check_report_arguments(project, output, overwrite=overwrite, fmt=fmt)
    loaded, project_sha256 = read_project_once(project)
    return render_loaded_report_html(
        loaded, project_sha256, kind, gating=None if gating is None else gating(loaded)
    )


def check_report_arguments(
    project: Path, output: Path, *, overwrite: bool, fmt: str | None = None
) -> str:
    """Run the checks of :func:`render_report_html`; return the report format (no reading)."""
    kind = report_format(output, fmt)
    if kind not in REPORT_FORMATS:
        raise ValueError(f"unknown report format: {kind!r}")
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    if output.resolve() == project.resolve() or (
        path_exists(output) and os.path.samefile(output, project)
    ):
        raise OutputIsProjectFileError(
            f"the report file must differ from the project file: {output}"
        )
    # Before the check for an existing file, whose message suggests --force.
    if writes_to_project_name(output):
        raise ValueError(
            f"a report file cannot end in .mrcast, the suffix of a project (nor be a link to such "
            f"a file): {output}"
        )
    if path_exists(output) and not overwrite:
        raise FileExistsError(f"report file already exists: {output} (use --force)")
    return kind


def read_project_once(project: Path) -> tuple[LoadedProject, str]:
    """Read the ``.mrcast`` file once; return the loaded project and the SHA-256 of its bytes.

    The project and the hash come from the same bytes, so a file replaced while the caller
    works cannot make them disagree. Raises what ``load_project`` raises: in particular, an
    ``OSError`` from opening or reading the file, for example ``errno.EIO`` from a disk or a
    network share, has ``project`` as its ``filename``. The file itself may be intact.
    """
    # Checked up front because Windows reports opening a folder as PermissionError.
    if os.path.isdir(project):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(project))
    try:
        content = project.read_bytes()
    except OSError as error:
        if error.filename is not None:
            raise
        # An error from opening the file names it; an error from reading it does not.
        reason = error.strerror or str(error)
        raise OSError(error.errno, reason, str(project)) from error
    return load_project_bytes(content, name=project), hashlib.sha256(content).hexdigest()


def render_loaded_report_html(
    loaded: LoadedProject,
    project_sha256: str,
    fmt: str,
    *,
    gating: ReportedGating | None = None,
) -> str:
    """Return the report HTML of an already loaded project (the bytes of ``render_report_html``)."""
    # Here, because the child processes of the window import this module and write no report.
    from mrfoundry.app.workflow_status import current_field_analysis
    from mrfoundry.report import render_html

    current = current_field_analysis(loaded)
    return render_html(
        loaded,
        project_sha256=project_sha256,
        for_print=fmt == "pdf",
        current_modulus_version=current_modulus_version(),
        current_analysis_version=ANALYSIS_VERSION,
        oldest_current_analysis_version=OLDEST_CURRENT_FIELD_VERSION,
        predates_triangle_repair=predates_triangle_repair,
        predates_grid_checks=predates_grid_checks,
        current_analysis_number=None if current is None else current + 1,
        gating=gating,
    )


def write_report_bytes(
    output: Path, content: bytes, *, error_prefix: str = _REPORT_ERROR_PREFIX
) -> None:
    """Write ``content`` to ``output`` through a temporary file in the same directory.

    ``error_prefix`` starts the text (``strerror``) of every error listed below except the
    link loop.
    A caller that writes another kind of file and prints its own "cannot write ..." passes
    ``""``, so the text is the reason only.

    When ``output`` is a symbolic link, the file it points to is written and the link is
    kept, as ``save_project`` does (see :func:`_resolve_write_target`); a dangling link gets
    its target created. The temporary file then goes in the target's folder.

    The folder of the written file is checked before the temporary file is created, so a
    missing folder or a folder path that is a file gives an error naming ``output`` (its
    ``filename``) and the folder, not the temporary file, and nothing is left behind. The
    same holds when ``output``, or the target of its link, is itself a folder. An error
    from creating the temporary file, for example in a folder the process may not write
    to, names ``output`` and the folder too.

    An existing regular file that is replaced keeps its permission bits (not set-user-ID,
    set-group-ID or sticky), owner and group as far as the process may set them, as
    ``save_project`` does (see :func:`~mrfoundry.project.archive.keep_owner_and_mode`). If
    the group is not kept, the new group gets no more than the old bits for others
    (``0o660`` becomes ``0o600``). A process that may not keep the owner and replaces another
    user's ``0o600`` report leaves a ``0o600`` file of its own, which the original owner
    cannot read. On Windows nothing is copied.

    The temporary file is flushed and ``fsync``-ed before it is moved into place, as
    ``save_project`` does, so a crash right after the rename cannot leave ``output``
    empty or truncated. The folder itself is not synced, so after a power loss the
    rename may be lost and ``output`` may keep its old contents.

    Raises:
        IsADirectoryError: ``output`` (or its link target) is an existing folder.
        FileNotFoundError: the folder of ``output`` (or of its link target) does not exist.
        NotADirectoryError: the folder of ``output`` (or of its link target), or a part of
            its path, is not a directory.
        PermissionError: the process may not create the temporary file in that folder. Its
            ``filename`` is ``output``.
        OSError: ``output`` is a symbolic link that loops (``errno.ELOOP``), the folder cannot be
            used for another reason, the status of the replaced file cannot be read, or the
            temporary file cannot be created for another reason. Or ``output`` is a device, a named
            pipe or a socket, which is never replaced (``errno.EINVAL``); no temporary file is
            created then. Or a later step fails, for example on a full disk (``errno.ENOSPC``):
            setting the mode, or writing, syncing or moving the temporary file. That error keeps its
            class and ``errno``; the temporary file is removed if possible and ``output`` is
            unchanged. The ``filename`` is always ``output``, never the temporary file.
    """
    target = _resolve_write_target(output)
    link_target = target != output
    _check_output_folder(target.parent, output, link_target=link_target, error_prefix=error_prefix)
    _reject_folder_target(target, output, link_target=link_target, error_prefix=error_prefix)
    try:
        existing = existing_regular_file(target)
    except PermissionError as error:
        # The process may not look into the folder, so it cannot create a file there either.
        raise _folder_error(error, target.parent, output, link_target, error_prefix) from error
    except OSError as error:
        raise _write_error(error, output, error_prefix) from error
    handle, temporary = _create_report_temp_file(
        target, output, link_target=link_target, error_prefix=error_prefix
    )
    try:
        with os.fdopen(handle, "wb") as file:
            if existing is not None:
                # Set on the open descriptor, so a read-only mode does not stop the write.
                keep_owner_and_mode(file.fileno(), existing)
            file.write(content)
            # The bytes must be on disk before the rename makes them the report file.
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, target)
    except BaseException as error:
        # A failed cleanup must not hide why the write failed.
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        if isinstance(error, OSError):
            # The system's error names no file (a failed write) or the temporary file.
            raise _write_error(error, output, error_prefix) from error
        raise


def _write_error(error: OSError, output: Path, error_prefix: str) -> OSError:
    """``error`` with its class and ``errno``, naming ``output``."""
    reason = error.strerror or str(error)
    return type(error)(error.errno, f"{error_prefix}{reason}", os.fspath(output))


def _create_report_temp_file(
    target: Path,
    output: Path,
    *,
    link_target: bool = False,
    error_prefix: str = _REPORT_ERROR_PREFIX,
) -> tuple[int, str]:
    """Create the temporary file of a write to ``target`` and return ``(fd, name)``.

    ``target`` is the file the report replaces: ``output``, or its link target when
    ``link_target`` is true. Mirrors ``save_project``.

    Raises:
        OSError: the file cannot be created, for example because the process may not write
            to the folder (:class:`PermissionError`). The class and ``errno`` are those of
            the original error, but it names ``output`` instead of the temporary file,
            which does not exist.
    """
    folder = target.parent
    try:
        return create_temp_file(folder, prefix=_temp_prefix(target.name), suffix=_TEMP_SUFFIX)
    except OSError as error:
        raise _folder_error(error, folder, output, link_target, error_prefix) from error


def _folder_error(
    error: OSError, folder: Path, output: Path, link_target: bool, error_prefix: str
) -> OSError:
    """``error`` with its class and ``errno``, naming ``output`` and the folder of its file."""
    its = "the folder of its link target" if link_target else "its folder"
    # ``create_temp_file`` sets no ``strerror`` when it finds no free name.
    reason = error.strerror or str(error)
    msg = f"{error_prefix}no file can be created in {its} {str(folder)!r}: {reason}"
    return type(error)(error.errno, msg, os.fspath(output))


def _resolve_write_target(output: Path) -> Path:
    """Return the file a write to ``output`` must replace, following a symbolic link.

    ``os.replace`` replaces a symbolic link itself, so a write through a link would turn
    the link into a regular file and leave the linked file unchanged. Writing to the
    link's target instead keeps the link and updates the file it points to; a dangling
    link gets its target created. This is the rule ``save_project`` in
    ``mrfoundry.project.archive`` follows. An ``output`` that is not a link is returned
    unchanged, so its error messages keep the path the caller gave.

    Raises:
        OSError: ``output`` is a symbolic link that loops (``errno.ELOOP``).
    """
    # Unlike ``Path.is_symlink``, ``os.path.islink`` is false, not an error, in a folder
    # without search permission; creating the temporary file then fails naming ``output``.
    if not os.path.islink(output):
        return output
    target = Path(os.path.realpath(output))
    if os.path.islink(target):
        # ``realpath`` stops at a link loop and returns a path that is still a link.
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(output))
    return target


def _reject_folder_target(
    target: Path,
    output: Path,
    *,
    link_target: bool = False,
    error_prefix: str = _REPORT_ERROR_PREFIX,
) -> None:
    """Raise :class:`IsADirectoryError` naming ``output`` if ``target`` is a folder.

    ``target`` is the file the report replaces: ``output``, or its link target when
    ``link_target`` is true. Without this check ``os.replace`` fails on the folder with an
    error that names the temporary file. Checked before the temporary file is created, not
    atomic with the write.
    """
    # ``os.path.isdir``, not ``Path.is_dir``: see :func:`_resolve_write_target`.
    if not os.path.isdir(target):
        return
    what = f"its link target {str(target)!r} is a folder" if link_target else "it is a folder"
    raise IsADirectoryError(errno.EISDIR, f"{error_prefix}{what}, not a file", os.fspath(output))


def _check_output_folder(
    folder: Path,
    output: Path,
    *,
    link_target: bool = False,
    error_prefix: str = _REPORT_ERROR_PREFIX,
) -> None:
    """Raise an :class:`OSError` naming ``output`` if ``folder`` cannot hold the report.

    ``folder`` is the directory the temporary file goes in: the folder of ``output``, or
    of its link target when ``link_target`` is true. Mirrors the folder check of
    ``save_project``: checked before the temporary file is created, not atomic with the
    write.
    """
    its = "the folder of its link target" if link_target else "its folder"
    try:
        info = os.stat(folder)
    except OSError as error:
        if error.errno == errno.ENOENT:
            reason = f"{its} {str(folder)!r} does not exist"
        elif error.errno == errno.ENOTDIR:
            path_of = "the folder path of its link target" if link_target else "its folder path"
            reason = f"a part of {path_of} {str(folder)!r} is not a directory"
        else:
            reason = f"{its} {str(folder)!r} cannot be used: {error.strerror}"
        # ``OSError`` with ``ENOENT`` or ``ENOTDIR`` creates the matching subclass.
        raise OSError(error.errno, f"{error_prefix}{reason}", os.fspath(output)) from error
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(
            errno.ENOTDIR,
            f"{error_prefix}{its} {str(folder)!r} is not a directory",
            os.fspath(output),
        )
