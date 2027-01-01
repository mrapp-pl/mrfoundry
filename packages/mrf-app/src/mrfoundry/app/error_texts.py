"""User-facing, translatable texts for the errors that reach the dialogs of the window.

The libraries and the CLI raise exceptions with English technical messages. The window
must not show them in the main text of a translated UI: it shows :func:`describe_error`
there. The technical detail goes to the log (:func:`log_error`) and into the collapsed
"Show Details..." part of the dialog (:func:`show_error_dialog`).

A text with a file name must be shown as it is: :func:`plain_box_text` does that for the
static functions of ``QMessageBox`` and ``QInputDialog``, which have no text format setting.
"""

from __future__ import annotations

import html
import logging
import os
import re
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

from PySide6 import QtGui
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.report_export import (
    OutputIsProjectFileError,
    PdfFontsMissingError,
    ProjectReplacedError,
)
from mrfoundry.app.solver_process import JobCrashedError
from mrfoundry.geometry.model_readers import ModelImportError, UnsupportedFormatError
from mrfoundry.mesh import CellLimitError, NegativeMaterialError, OpenSurfaceError
from mrfoundry.project import (
    ArchiveTooLargeError,
    CorruptedProjectError,
    NewerSchemaVersionError,
    ProjectFileError,
    UnsafeArchiveError,
    UnsupportedSchemaVersionError,
)
from mrfoundry.workflow import ProjectMismatchError, StoredModelScaleError

__all__ = [
    "describe_error",
    "describe_write_error",
    "log_error",
    "plain_box_text",
    "show_error_dialog",
    "technical_detail",
]

_REFUSED_PLACEMENT = "STEP file places a shape with a transformation OCCT does not apply correctly "
"""Start of the message of a STEP file with a placement that OCCT applies wrong.

``_reject_damaged_files`` in ``mrfoundry.cad.step_damage`` raises it; the class of the error
does not tell this reason from the other reasons for which a model is not imported.
"""

_REFUSED_WRONG_SHAPE = re.compile(
    r"STEP file (?:"
    r"has syntax errors "
    r"|needs entities from its REFERENCE section "
    r"|has geometry OCCT could not transfer "
    r"|has solids of a type OCCT does not translate "
    r"|has solids behind entities OCCT does not follow "
    r"|has components whose shape is in another file "
    r"|has faces that OCCT reads on the wrong side of their edges "
    r"|has entity names OCCT cannot use "
    r"|has \d+ entities, but OCCT read \d+;"
    r")"
    r"|the length unit of STEP file .* has an invalid conversion factor ",
    re.DOTALL,
)
"""Start of the message of a STEP file that an earlier version read with a wrong shape.

Each reason was measured with the versions before its check (#2792): they accepted such a file and
could store an analysis of a shape that lacked a part or was wrong. ``step_read``,
``step_damage``, ``step_entities`` and ``step_face_sides`` in ``mrfoundry.cad`` raise them. The
other reasons are not here: those files were not read before either, or had no volume to analyze,
or were read right.
"""


def describe_error(
    error: BaseException,
    *,
    automatic_spacing: bool = False,
    opening_project: bool = False,
    window_holds_analyses: bool = False,
) -> str:
    """Return a short description of ``error`` in the current UI language.

    The text never contains the exception's own (English) message. The more specific
    classes are checked first. ``automatic_spacing`` tells that the failed analysis ran
    without a voxel spacing entered by the user: a :class:`CellLimitError` then comes from
    the automatic spacing search, so advice to enter a larger spacing would not fit.
    ``opening_project`` tells that the error stopped the opening of a project: a STEP model
    with a placement that is refused today was then read with a wrong shape by the version
    that made the project, and so the results stored in it are wrong (#2165). For the reasons in
    :data:`_REFUSED_WRONG_SHAPE` they may be wrong (#2792), and so they may be when the model is
    read with another scale than the project stores (#2820).
    ``window_holds_analyses`` tells that the window lists analyses of its project: after a
    :class:`~mrfoundry.app.report_export.ProjectReplacedError` or a ``ProjectMismatchError`` only
    the window has them, so the text advises to save them in a new file (#3063, #3196).
    """
    if isinstance(error, MemoryError):
        return QCoreApplication.translate(
            "ErrorTexts", "Not enough memory. Try a coarser resolution or close other programs."
        )
    if isinstance(error, JobCrashedError):
        # A process that the system ends for lack of memory looks like any other crash, so the
        # text gives the memory only as a possible cause. It is also the reason in a dialog that
        # says the analysis itself finished: the process then ended during the save.
        return QCoreApplication.translate(
            "ErrorTexts",
            "The computation process stopped unexpectedly. A lack of memory is a possible cause. "
            "If so, a coarser resolution or closing other programs can help.",
        )
    step_text = _describe_step_error(error)
    if step_text is not None:
        return step_text
    if isinstance(error, NewerSchemaVersionError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The project was created by a newer version of mrFOUNDRY. Update mrFOUNDRY to open it.",
        )
    if isinstance(error, UnsupportedSchemaVersionError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project was created by an unsupported version of mrFOUNDRY."
        )
    if isinstance(error, UnsafeArchiveError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project file contains unsafe paths and was not opened."
        )
    if isinstance(error, ArchiveTooLargeError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project would be too large when unpacked."
        )
    if isinstance(error, CorruptedProjectError):
        return QCoreApplication.translate(
            "ErrorTexts", "The file is damaged or is not a valid mrFOUNDRY project."
        )
    if isinstance(error, ProjectFileError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project file could not be read or written."
        )
    if isinstance(error, UnsupportedFormatError):
        return QCoreApplication.translate("ErrorTexts", "This file format is not supported.")
    if (
        opening_project
        and isinstance(error, ModelImportError)
        and str(error).startswith(_REFUSED_PLACEMENT)
    ):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The STEP model in the project places a shape with a transformation that earlier "
            "versions of mrFOUNDRY read incorrectly. Any results stored in the project were "
            "calculated from a wrong shape: do not use them. Export the model again from CAD as "
            "one part, or without scaled or mirrored placements, and create a new project from "
            "it. See the details.",
        )
    if (
        opening_project
        and isinstance(error, ModelImportError)
        and _REFUSED_WRONG_SHAPE.match(str(error))
    ):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The STEP model in the project was refused, because the shape read from it could be "
            "wrong or incomplete. Earlier versions of mrFOUNDRY did not refuse such a model, "
            "so any results stored in the project may come from a wrong shape: do not use them. "
            "Export the model again from CAD, as STL if STEP does not work, and create a new "
            "project from it. See the details.",
        )
    if opening_project and isinstance(error, StoredModelScaleError):
        # Before #352 a STEP file could be read 1000 times too small, with millimeters stored as
        # its unit. A project file changed by another program gives the same error, so the text
        # names both causes.
        return QCoreApplication.translate(
            "ErrorTexts",
            "The STEP model in the project gives another length unit or scale today than the one "
            "stored in the project. An earlier version of mrFOUNDRY may have read the model in "
            "the wrong size, or another program may have changed the project file. Any results "
            "stored in the project may have been calculated in the wrong size: do not use them. "
            "Create a new project from the STEP file, check the size of the model there and run "
            "the analysis again. See the details.",
        )
    if isinstance(error, ModelImportError):
        # Not only damaged files raise it: also an STL without a stated unit, a file that
        # changed while it was read, an unreadable file or a re-import in another scale.
        # The text must not blame the file; the reason is in "Show Details...".
        return QCoreApplication.translate(
            "ErrorTexts", "The casting model could not be imported. See the details."
        )
    if isinstance(error, ProjectMismatchError) and window_holds_analyses:
        return QCoreApplication.translate(
            "ErrorTexts",
            "The file on disk now holds another casting model, so it was not overwritten. To keep "
            "the analyses listed in this window, save the project under another name (File > Save "
            "as).",
        )
    if isinstance(error, ProjectMismatchError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The file on disk now holds another casting model, so it was not overwritten.",
        )
    if isinstance(error, ProjectReplacedError) and window_holds_analyses:
        return QCoreApplication.translate(
            "ErrorTexts",
            "The project file was replaced by another program. To keep the analyses listed in "
            "this window, first save the project under another name (File > Save as), then export "
            "again. Opening the project again without that drops them.",
        )
    if isinstance(error, ProjectReplacedError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The project file was replaced by another program. Reopen it, then export again.",
        )
    if isinstance(error, PdfFontsMissingError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The PDF report needs fonts, and this Qt platform has none installed.",
        )
    if isinstance(error, OpenSurfaceError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The model is not a closed solid, so it cannot be analyzed. Repair it in CAD first.",
        )
    if isinstance(error, NegativeMaterialError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The calculation stopped, because parts of the model take away more material than "
            "there is: voids overlap, a void reaches out of its body, a part runs through itself, "
            "or a body is turned inside out and counts as a void. In CAD, join voids that overlap "
            "into one, keep every void inside its body, repair parts that run through themselves "
            "and turn bodies that are inside out. Then import the model again.",
        )
    if isinstance(error, CellLimitError) and automatic_spacing:
        return QCoreApplication.translate(
            "ErrorTexts",
            "The model is too thin or too large for the voxel grid cell limit, so the automatic "
            "voxel spacing found no usable resolution. Try entering a voxel spacing explicitly.",
        )
    if isinstance(error, CellLimitError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The voxel grid would exceed the cell limit at this resolution. Enter a coarser "
            "voxel spacing.",
        )
    if isinstance(error, OutputIsProjectFileError):
        return QCoreApplication.translate(
            "ErrorTexts", "The output file must differ from the project file."
        )
    if isinstance(error, (zipfile.BadZipFile, EOFError)):
        return QCoreApplication.translate("ErrorTexts", "The file is damaged or incomplete.")
    if isinstance(error, IsADirectoryError):
        return QCoreApplication.translate("ErrorTexts", "The path is a folder, not a file.")
    if isinstance(error, FileExistsError):
        return QCoreApplication.translate("ErrorTexts", "The file already exists.")
    if isinstance(error, FileNotFoundError):
        return QCoreApplication.translate("ErrorTexts", "The file was not found.")
    if isinstance(error, PermissionError):
        return QCoreApplication.translate("ErrorTexts", "Access to the file was denied.")
    if isinstance(error, OSError):
        return QCoreApplication.translate(
            "ErrorTexts", "A file operation failed (disk, permissions, or the file is in use)."
        )
    if isinstance(error, KeyError):
        return QCoreApplication.translate("ErrorTexts", "The stored data is incomplete.")
    if isinstance(error, ValueError):
        return QCoreApplication.translate("ErrorTexts", "The data is not valid for this operation.")
    if isinstance(error, RuntimeError):
        return QCoreApplication.translate("ErrorTexts", "An internal error occurred.")
    return QCoreApplication.translate("ErrorTexts", "An unexpected error occurred.")


def describe_write_error(
    error: BaseException, output: Path, *, window_holds_analyses: bool = False
) -> str:
    """Return a short description of ``error``, which stopped the writing of ``output``.

    This is :func:`describe_error`, except when the folder of ``output`` is gone: ``output`` need
    not exist, so the text names the folder, not the file (#3292). An error that names another
    file, or none, keeps its text. ``window_holds_analyses`` is that of :func:`describe_error`.
    """
    if isinstance(error, FileNotFoundError) and str(error.filename) == str(output):
        folder = _missing_folder(output)
        if folder is not None:
            return QCoreApplication.translate(
                "ErrorTexts",
                "The folder {folder} was not found. Create the folder or choose another file.",
            ).format(folder=folder.name or str(folder))  # the root of a disk has no name
    return describe_error(error, window_holds_analyses=window_holds_analyses)


def _missing_folder(output: Path) -> Path | None:
    """The folder ``output`` is written to when it does not exist, otherwise ``None``.

    That is the folder of ``output`` or, when ``output`` is a link, that of the linked file.
    ``None`` also when the system cannot tell: an error is being reported, so none is raised.
    """
    try:
        for folder in (output.parent, Path(os.path.realpath(output)).parent):
            if not path_exists(folder):
                return folder
    except OSError:
        pass
    return None


def _describe_step_error(error: BaseException) -> str | None:
    """Return the text of an error of the STEP solid code, or ``None`` for any other error.

    ``mrfoundry.app.step_export`` loads OCP, so it is not imported here: when it was never
    imported, no error can come from it.
    """
    step_export = sys.modules.get("mrfoundry.app.step_export")
    if step_export is None:
        return None
    if isinstance(error, step_export.NotClosedSolidError):
        return QCoreApplication.translate(
            "ErrorTexts", "The model is not a closed solid (an open shell or a surface)."
        )
    if isinstance(error, step_export.InvalidShapeError):
        return QCoreApplication.translate(
            "ErrorTexts", "The solid fails the geometry validity check."
        )
    if isinstance(error, step_export.StepVerificationError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The exported STEP file failed the read-back check, so it was discarded and "
            "an existing file was kept.",
        )
    if isinstance(error, step_export.StoredSolidSizeError):
        # Before #352 a STEP file could be read 1000 times too small, and so was its solid.
        return QCoreApplication.translate(
            "ErrorTexts",
            "The solid stored in the project does not have the size of its STEP model. An "
            "earlier version of mrFOUNDRY may have stored it in the wrong size, or another "
            "program may have changed the project file. Create a new project from the STEP file, "
            "check the size of the model there and export the solid again. See the details.",
        )
    if isinstance(error, step_export.RiserApartError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The riser {riser} does not touch the casting, or only along a line or at a point. "
            "Correct its base point or its axis in the panel Risers, then export again.",
        ).format(riser=error.riser)
    if isinstance(error, step_export.RisersOverlapError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The risers {first} and {second} overlap. Correct their base points or sizes in the "
            "panel Risers, then export again.",
        ).format(first=error.first, second=error.second)
    if isinstance(error, step_export.CastingNotOneSolidError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The casting has several separate solids, so risers cannot be joined with it into one "
            "solid. It can be exported without the risers.",
        )
    if isinstance(error, step_export.RiserBuildError) and error.riser is not None:
        return QCoreApplication.translate(
            "ErrorTexts",
            "The riser {riser} could not be built or joined with the casting. See the details.",
        ).format(riser=error.riser)
    if isinstance(error, step_export.RiserBuildError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The risers could not be built or joined with the casting. See the details.",
        )
    if isinstance(error, step_export.GatingPartError):
        return _describe_gating_error(error, step_export)
    if isinstance(error, step_export.StepError):
        return QCoreApplication.translate(
            "ErrorTexts", "The STEP solid could not be read or written."
        )
    return None


def _describe_gating_error(error: Any, step_export: ModuleType) -> str:
    """Return the text of a ``GatingPartError`` of the module ``step_export``, naming the parts."""
    if isinstance(error, step_export.GatingCastingError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "The casting has several separate solids, so it cannot be checked whether the gating "
            "system touches it. It can be exported without the gating system.",
        )
    casting = step_export.CASTING_NAME
    names = ", ".join(gating_part_name(part) for part in error.parts if part != casting)
    if not isinstance(error, step_export.GatingApartError):
        if not names:
            return QCoreApplication.translate(
                "ErrorTexts",
                "The parts of the gating system could not be built or checked. See the details.",
            )
        return QCoreApplication.translate(
            "ErrorTexts",
            "These parts of the gating system could not be built or checked: {parts}. See the "
            "details.",
        ).format(parts=names)
    if isinstance(error, step_export.GatingUncheckedApartError):
        return QCoreApplication.translate(
            "ErrorTexts",
            "These parts touch no other part of the gating system, or only along a line or at a "
            "point: {parts}. Whether they touch the casting or a riser could not be checked, "
            "because the project does not hold the solid of the casting. Without it, every part "
            "must touch another part of the gating system.",
        ).format(parts=names)
    texts = []
    if names:
        texts.append(
            QCoreApplication.translate(
                "ErrorTexts",
                "These parts of the gating system touch nothing else, or only along a line or at "
                "a point: {parts}.",
            ).format(parts=names)
        )
    if casting in error.parts:
        texts.append(
            QCoreApplication.translate(
                "ErrorTexts", "No part of the gating system touches the casting."
            )
        )
    texts.append(
        QCoreApplication.translate(
            "ErrorTexts",
            "Correct the points or the sizes in the panel Gating system, then export again.",
        )
    )
    return " ".join(texts)


def gating_part_name(part: str) -> str:
    """The name that the panel Gating system shows for ``part``, a name of ``step_export``."""
    kind, _, number = part.partition("_")
    match kind:
        case "sprue":
            return QCoreApplication.translate("GatingPartsPanel", "Sprue")
        case "runner":
            return QCoreApplication.translate("GatingPartsPanel", "Runner")
        case "filter":
            return QCoreApplication.translate("GatingPartsPanel", "Filter")
        case "casting":
            return QCoreApplication.translate("ErrorTexts", "casting")
    return QCoreApplication.translate("GatingPartsPanel", "Ingate {number}").format(number=number)


def technical_detail(error: BaseException) -> str:
    """Return the English technical description of ``error`` (class name and message)."""
    return f"{type(error).__name__}: {error}"


def log_error(logger: logging.Logger, what: str, error: BaseException) -> None:
    """Log that ``what`` failed, with the technical (English) detail and the traceback.

    The tracebacks are released afterwards, those of ``error`` and of every exception in
    its ``__cause__``/``__context__`` chain: each keeps the frames of the failed job (and
    their arrays) alive for as long as the window holds the exception.
    """
    logger.error("%s: %s: %s", what, type(error).__name__, error, exc_info=error)
    _release_tracebacks(error)


def _release_tracebacks(error: BaseException) -> None:
    """Clear the traceback of ``error`` and of every exception chained to it.

    Follows ``__cause__`` and ``__context__`` (and the members of exception groups),
    visiting each exception once, so a cycle in the chain ends the walk.
    """
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        current.__traceback__ = None
        for linked in (current.__cause__, current.__context__):
            if linked is not None:
                pending.append(linked)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)


def plain_box_text(text: str) -> str:
    """Return ``text`` so that a static message box or input dialog shows it literally.

    These boxes read a text that looks like markup (a file name such as ``a<b>c.stl``) as
    rich text. Only such a text is escaped, with its spaces and line breaks kept; any other
    text is returned unchanged. The label of an input dialog also reads ``&`` as a shortcut
    mark: its caller must double each ``&`` of a name first. A message box does not.
    """
    if not QtGui.Qt.mightBeRichText(text):
        return text
    return f'<p style="white-space: pre-wrap">{html.escape(text)}</p>'


def show_error_dialog(parent: QWidget | None, title: str, text: str, error: BaseException) -> None:
    """Show a warning box with ``text`` and the technical detail under "Show Details...".

    ``text`` is the translated message; the English detail of ``error`` is never part of it.
    It is shown as plain text, because a file name in it may look like markup.
    """
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setDetailedText(technical_detail(error))
    box.exec()
    box.deleteLater()
