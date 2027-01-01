"""File > Foundry profile of the main window, and the profile shown in the status bar.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as`: module-level functions that take the window as their
first argument, ``MainWindow`` imported only for type checking, one-line public members in
``MainWindow`` that call the functions here, and translated texts in the ``MainWindow`` context
as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The directory is remembered with :mod:`mrfoundry.app.profile_setting` (ADR 0017). The window
checks it with :func:`~mrfoundry.app.profile_setting.check_profile_setting` at start, after every
change, when Material > Alloy or the panel Gating inputs is opened, and after a simulation that read
another content from the same directory (:func:`check_profile_used`). It loads it on top of the
public materials that ``mrf profile check`` uses when ``--public-materials`` is not given
(:func:`mrfoundry.app.cli_profile.public_layer`). Without that public layer (the Windows bundle
has no ``data/``) a stored profile is not loaded and the status bar says why. A public layer that
cannot be read counts as not there, and the log has the reason.

The result is a permanent label in the status bar: the profile name and revision when it
loads, a draft warning when it is a draft, and the problem when it does not load. Only a chosen
directory that cannot be stored (its path is not valid UTF-8) gets a message box, because the
status bar goes on showing the profile stored before.
Material > Alloy (:mod:`mrfoundry.app.alloy_dialog`) offers the alloys of this profile, and the
panel Gating inputs (:mod:`mrfoundry.app.gating_profile_picker`) its values.
"""

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QFileDialog, QMessageBox

from mrfoundry.app import main_window_solidification
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.input_file_replacement import is_same_file
from mrfoundry.app.profile_setting import (
    ProfileProblem,
    ProfileSettingCheck,
    check_profile_setting,
    clear_profile_dir,
    load_profile_dir,
    profile_dir_to_store,
    save_profile_dir,
)
from mrfoundry.app.side_panel import plain_tool_tip
from mrfoundry.core.profile import Manifest, ProfileLoadError, load_manifest

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)

PROFILE_LABEL_OBJECT_NAME: Final = "profileStatusLabel"
"""Object name of the status bar label that shows the foundry profile."""

PROFILE_LABEL_MAX_WIDTH_PX: Final = 480
"""Widest the status bar label gets; a longer text is cut in the middle (the tool tip has all
of it), so a long path or error leaves room for the other status bar messages."""

_REPLACEMENT_CHARACTER: Final = "\ufffd"
"""What Qt puts in a path it decodes for each byte that is not valid UTF-8. The result names
another file, unless a file name really holds this character."""


def check_profile(window: "MainWindow") -> ProfileSettingCheck | None:
    """Check the stored profile directory again and show the result in the status bar.

    Returns the check, or ``None`` when a directory is stored but the public materials it
    loads on top of are not there (:func:`~mrfoundry.app.cli_profile.public_layer`) or cannot
    be read, which is logged. Never raises for a profile or a public layer that cannot be loaded.
    """
    check = refresh_profile(window)
    main_window_solidification.update_state(window)
    return check


def refresh_profile(window: "MainWindow") -> ProfileSettingCheck | None:
    """Do the same as :func:`check_profile`, but leave the window of the simulation as it is.

    For a check that the user did not ask for: another copy of the program can have stored another
    directory, for which the window of the simulation would drop its sheet without a question.
    """
    settings = window._settings
    try:
        layer = public_layer()
    except OSError as error:  # for example no access to data/ of the source checkout
        _log.warning("the public materials cannot be read, no foundry profile is loaded: %s", error)
        layer = None
    check: ProfileSettingCheck | None
    if layer is not None:
        check = check_profile_setting(settings, public_materials_dir=layer.materials_dir)
    elif load_profile_dir(settings) is None:
        check = ProfileSettingCheck(None, problem=ProfileProblem.NOT_SET)
    else:
        check = None
    window._profile_check = check
    update_profile_status(window)
    window._update_gating()
    return check


def check_profile_used(window: "MainWindow", directory: Path, content_hash: str | None) -> None:
    """Check the stored profile again if a simulation read another one from its directory.

    ``directory`` is the profile of the simulation, which can be one chosen for its window only:
    that changes nothing here. ``content_hash`` is that of the content it read, or ``None`` when it
    failed, so that it is not known what it read, or whether the profile could be loaded.
    """
    stored = load_profile_dir(window._settings)
    if stored is None or not (
        is_same_file(directory, stored)  # False when the directory is gone
        or os.path.realpath(directory) == os.path.realpath(stored)
    ):
        return
    check = window._profile_check
    shown = None if check is None else check.profile
    if (
        shown is None
        or content_hash is None
        or content_hash != shown.content_hash
        or not _has_manifest(stored, shown.manifest)
    ):
        refresh_profile(window)


def _has_manifest(directory: Path, manifest: Manifest) -> bool:
    """Whether the profile in ``directory`` still has ``manifest``.

    The content hash leaves out the status, so it does not tell a draft from its release.
    """
    try:
        return load_manifest(directory) == manifest
    except (ProfileLoadError, OSError, ValueError, RecursionError):  # as check_profile_setting
        return False


def choose_profile_dialog(window: "MainWindow") -> bool:
    """Ask for a foundry profile directory, store it and check it.

    The dialog starts at the stored directory. Returns whether a directory was chosen: ``False``
    also when the user then keeps the sheet of a simulation, which another profile would drop
    (:func:`~mrfoundry.app.main_window_solidification.may_take_profile`).
    """
    start = load_profile_dir(window._settings)
    path = QFileDialog.getExistingDirectory(
        window,
        QCoreApplication.translate("MainWindow", "Choose foundry profile directory"),
        "" if start is None else str(start),
    )
    if not path:
        return False
    directory = Path(path)
    if _REPLACEMENT_CHARACTER in path and not os.path.exists(directory):
        # Storing it would replace the stored directory with one that does not exist.
        check_profile(window)
        _show_not_stored(window, directory)
        return True
    stored = profile_dir_to_store(directory)
    # A directory that cannot be stored changes nothing, so there is nothing to ask then.
    if stored is None or main_window_solidification.may_take_profile(window, stored):
        set_profile_dir(window, directory)
        return True
    return False


def set_profile_dir(window: "MainWindow", directory: Path) -> ProfileSettingCheck | None:
    """Store ``directory`` as the foundry profile directory and check it.

    When the directory cannot be stored, the one stored before stays and is checked, and a
    message box says so.
    """
    stored = save_profile_dir(window._settings, directory)
    check = check_profile(window)
    if stored is None:
        _show_not_stored(window, directory)
    return check


def _show_not_stored(window: "MainWindow", directory: Path) -> None:
    """Tell the user that ``directory`` was not stored and which profile stays in use.

    The text holds paths, so the box shows it as plain text: Qt would read a name that looks
    like markup as rich text. A lone surrogate, which Qt would drop, is written as an escape.
    """
    kept = load_profile_dir(window._settings)
    if kept is None:
        text = QCoreApplication.translate(
            "MainWindow",
            "The foundry profile directory {directory} was not stored: its path contains "
            "characters that are not valid UTF-8.\n\nNo foundry profile is set.",
        ).format(directory=directory)
    else:
        text = QCoreApplication.translate(
            "MainWindow",
            "The foundry profile directory {directory} was not stored: its path contains "
            "characters that are not valid UTF-8.\n\nThe directory chosen before stays set: "
            "{kept}\n{status}",
        ).format(
            directory=directory,
            kept=kept,
            status=profile_status_text(window),
        )
    box = QMessageBox(
        QMessageBox.Icon.Warning,
        QCoreApplication.translate("MainWindow", "Foundry profile not changed"),
        "",
        QMessageBox.StandardButton.Ok,
        window,
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text.encode("utf-8", "backslashreplace").decode("utf-8"))
    box.exec()
    box.deleteLater()


def forget_profile_dir(window: "MainWindow") -> None:
    """Forget the stored foundry profile directory, unless the user keeps the sheet of a simulation.

    The question is that of :func:`choose_profile_dialog`.
    """
    if not main_window_solidification.may_take_profile(window, None):
        return
    clear_profile_dir(window._settings)
    check_profile(window)


def update_profile_status(window: "MainWindow") -> None:
    """Show the last profile check in the status bar label, in the current language."""
    label = window.profile_label
    text = profile_status_text(window)
    label.setText(
        QFontMetrics(label.font()).elidedText(
            text, Qt.TextElideMode.ElideMiddle, PROFILE_LABEL_MAX_WIDTH_PX
        )
    )
    details = "\n".join((text, profile_tool_tip(window)))
    label.setToolTip(plain_tool_tip(details))
    # Without a description a screen reader gets the tool tip, which is HTML.
    label.setAccessibleDescription(details)
    window.forget_profile_action.setEnabled(load_profile_dir(window._settings) is not None)


def profile_status_text(window: "MainWindow") -> str:
    """Return the status bar text of the foundry profile."""
    check = window._profile_check
    if check is None:
        return QCoreApplication.translate(
            "MainWindow",
            "Foundry profile not loaded: this installation has no public materials",
        )
    profile = check.profile
    if profile is not None:
        if profile.is_draft:
            return QCoreApplication.translate(
                "MainWindow", "DRAFT foundry profile: {name} (r{revision}), not released"
            ).format(name=profile.manifest.name, revision=profile.revision)
        return QCoreApplication.translate(
            "MainWindow", "Foundry profile: {name} (r{revision})"
        ).format(name=profile.manifest.name, revision=profile.revision)
    if check.problem is ProfileProblem.MISSING_DIRECTORY:
        return QCoreApplication.translate(
            "MainWindow", "Foundry profile directory not found: {directory}"
        ).format(directory=check.directory)
    if check.problem is ProfileProblem.NOT_A_DIRECTORY:
        return QCoreApplication.translate(
            "MainWindow", "Foundry profile path is not a directory: {directory}"
        ).format(directory=check.directory)
    if check.problem is ProfileProblem.LOAD_ERROR:
        return QCoreApplication.translate(
            "MainWindow", "Foundry profile cannot be loaded: {message}"
        ).format(message=_first_line(check.message))
    return QCoreApplication.translate("MainWindow", "No foundry profile")


def profile_tool_tip(window: "MainWindow") -> str:
    """Return the tool tip lines below the status text: the directory and the whole problem.

    This is plain text; :func:`update_profile_status` escapes it for Qt.
    """
    directory = load_profile_dir(window._settings)
    if directory is None:
        return QCoreApplication.translate(
            "MainWindow", "Choose a foundry profile directory with File > Foundry profile"
        )
    lines = [
        QCoreApplication.translate("MainWindow", "Directory: {directory}").format(
            directory=directory
        )
    ]
    check = window._profile_check
    if check is not None and check.is_draft:
        lines.append(
            QCoreApplication.translate(
                "MainWindow", "This profile is a draft: it has not been released."
            )
        )
    elif check is not None and check.message and not _repeats_status_text(check):
        lines.append(check.message)
    return "\n".join(lines)


def _repeats_status_text(check: ProfileSettingCheck) -> bool:
    """Tell whether the check's message only repeats the translated first line of the tool tip.

    A missing directory and a file given as the directory get a fixed English message from
    :func:`~mrfoundry.app.profile_setting.check_profile_setting`, which would stay untranslated.
    The error of a path that cannot be checked (``OSError``) and a load error say more and stay.
    """
    return (
        check.problem is ProfileProblem.MISSING_DIRECTORY
        and check.message == f"{check.directory}: profile directory does not exist"
    ) or (
        check.problem is ProfileProblem.NOT_A_DIRECTORY
        and check.message == f"{check.directory}: not a directory"
    )


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else text
