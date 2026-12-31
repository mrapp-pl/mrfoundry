"""The risers of the list as bodies of the solidification simulation.

A block of :mod:`mrfoundry.app.main_window_solidification` in its own module, with its pattern:
functions that take the window as their first argument, and texts in the ``MainWindow`` context.

The button "Take the risers of the list" in the form of the input file calls :func:`take_risers`.
The models are built and checked in a job of the main window
(:func:`mrfoundry.app.riser_bodies.build_riser_models`). Every question comes after that, and only
then are the files written and the bodies of the form replaced, so that a riser that is refused, a
Cancel or a file that cannot be written leaves the files and the inputs as they were. The user saves
the inputs as after any other change of them.

**Which bodies are replaced.** The form knows the bodies that it got from the list. For one that
was changed since or read from a file, and whose name and file look like a riser of the list, the
user is asked. Every other body stays.

**Another list.** :class:`TakenRisers` is kept for the inputs in the form and, when they are saved,
for the input file. While it differs from the list in the panel "Risers", the form and the window of
the simulation say so (:meth:`~mrfoundry.app.solidification_dialog.SolidificationDialog.
follow_riser_list`). It lasts as long as the program: the input file does not hold it.

The models are written at the click, but the inputs only when the user saves them, and an input file
that was saved under another name shares its models with the first one. So every input file whose
models were replaced since is marked (:func:`_mark_replaced`): its bodies are those of no known list
until it is saved with new ones. The same holds when an estimate or a run has read a model that this
program did not write (:func:`check_models_read`).
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.file_suffix import file_stem
from mrfoundry.app.input_file_replacement import is_same_file, leads_to_project_name, present_bytes
from mrfoundry.app.main_window_unsaved import note_file_error, note_file_read

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_input_form import BodyRow
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.core.risers import RiserSpec

__all__ = [
    "JOB_RISER_BODIES",
    "TakenRisers",
    "check_models_read",
    "inputs_opened",
    "inputs_saved",
    "list_of_inputs",
    "take_risers",
    "update_riser_bodies",
]

_log = logging.getLogger(__name__)

JOB_RISER_BODIES: Final = "riser_bodies"
"""The models of the risers are built (a kind of background job, ``MainWindow.job_finished``)."""


@dataclass(frozen=True)
class TakenRisers:
    """The list of risers that bodies of a simulation were made from."""

    specs: tuple[RiserSpec, ...]
    surface_only: bool
    """Whether they were checked against the triangles of the casting only."""
    models: Mapping[str, str]
    """The SHA-256 of each model file that was written, by its resolved path."""
    is_replaced: bool = False
    """Whether a model file has another content since, so that :attr:`specs` does not hold."""


def _key(path: Path) -> str:
    return os.path.realpath(path)


def list_of_inputs(window: MainWindow, inputs: Path) -> object:
    """The list that the riser bodies of the file ``inputs`` were made from, if that is known.

    When the models were replaced since, it is the :class:`TakenRisers`, which equals no list.
    """
    taken = window._solidification.riser_lists.get(_key(inputs))
    return taken if taken is None or taken.is_replaced else taken.specs


def _mark_replaced(window: MainWindow, now: Mapping[str, str | None]) -> None:
    """Mark the inputs with a model whose content ``now`` is not the one written for them."""

    def marked(taken: TakenRisers) -> TakenRisers:
        is_other = any(now.get(file, sha) != sha for file, sha in taken.models.items())
        return replace(taken, is_replaced=True) if is_other else taken

    windows = window._solidification
    windows.riser_lists = {key: marked(taken) for key, taken in windows.riser_lists.items()}
    if windows.form_risers is not None:
        windows.form_risers = marked(windows.form_risers)


def check_models_read(window: MainWindow) -> None:
    """Compare the models that the last estimate has read with those that were written."""
    dialog = window._solidification.dialog
    if dialog is not None:
        _mark_replaced(window, {_key(path): content for path, content in dialog.files_read})
        dialog.follow_riser_list()
        update_riser_bodies(window)


def inputs_opened(window: MainWindow, form: SolidificationInputPanel) -> None:
    """Remember what is known of the inputs that the form shows now."""
    windows = window._solidification
    if not form.is_modified:  # else they are the unsaved ones that the form had before
        windows.form_risers = (
            None if form.path is None else windows.riser_lists.get(_key(form.path))
        )


def inputs_saved(window: MainWindow, form: SolidificationInputPanel, path: Path) -> None:
    """Remember for the input file ``path`` the list that its bodies were made from."""
    windows = window._solidification
    if not (form.form.list_risers or form.form.uncertain_risers):
        windows.form_risers = None  # the user has removed them
    if windows.form_risers is None:
        windows.riser_lists.pop(_key(path), None)
    else:
        windows.riser_lists[_key(path)] = windows.form_risers


# -- what the form says ------------------------------------------------------------------


def update_riser_bodies(window: MainWindow) -> None:
    """Show in the form whether the risers can be taken and what is known of those taken."""
    windows = window._solidification
    if windows.form is None or not windows.form_is_open or window._closed:
        return
    obstacle = ""
    if window.is_busy:
        obstacle = QCoreApplication.translate(
            "MainWindow", "Please wait until the current operation has finished."
        )
    windows.form.form.set_risers_state(obstacle, _note(window))


def _note(window: MainWindow) -> str:
    windows = window._solidification
    taken = windows.form_risers
    if windows.form is None:
        return ""
    form = windows.form.form
    if not (form.list_risers or form.uncertain_risers):
        return ""
    if taken is None:
        return QCoreApplication.translate(
            "MainWindow",
            "Some bodies look like risers of a list, but the input file does not say of which one. "
            "Press the button to take the present list.",
        )
    texts = []
    if taken.is_replaced or taken.specs != window.riser_panel.riser_specs():
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The riser bodies are not those of the present list of risers. Press the button "
                "again to take them.",
            )
        )
    if taken.surface_only:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The casting model is not a single closed STEP solid, so the risers were checked "
                "against the triangles of its surface only. Not checked: whether a riser meets the "
                "casting along a face, or only along a line or at a point.",
            )
        )
    sleeves = [spec.id for spec in taken.specs if spec.sleeve_id is not None]
    if sleeves:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "Not taken: the sleeves of the risers {names}. Without a body of its own for the "
                "sleeve, the riser is simulated without one.",
            ).format(names=", ".join(sleeves))
        )
    return "\n".join(texts)


# -- taking the risers -------------------------------------------------------------------


def take_risers(window: MainWindow) -> bool:
    """Build the models of the risers of the list; return whether the job for it has started.

    The bodies come when it has ended. Inputs without a file are saved first, because the models
    stand in the folder of the input file.
    """
    windows = window._solidification
    form = windows.form
    if form is None or not windows.form_is_open or window.is_busy:
        return False
    if _refused(window, form):
        return False
    if form.path is None:
        if not _may_save_first(form) or not form.save_as_dialog():
            return False
        if window.is_busy or _refused(window, form):  # the window went on during the dialogs
            return False
    path, project, held = form.path, window._project_path, window._loaded_project
    result = window._import_result
    if path is None or project is None or held is None or result is None:
        return False
    from mrfoundry.app.riser_bodies import build_riser_models

    specs = window.riser_panel.riser_specs()
    return window._start_job(
        JOB_RISER_BODIES,
        partial(build_riser_models, project, held, result.mesh, specs),
        on_success=partial(_on_built, window, path),
        on_failure=partial(_on_not_built, window),
    )


def _refused(window: MainWindow, form: SolidificationInputPanel) -> bool:
    """Whether the list cannot be taken; if so, say why."""
    reason = _refusal_text(window)
    if reason:
        _tell(form, reason)
    return bool(reason)


def _refusal_text(window: MainWindow) -> str:
    from mrfoundry.app.main_window_solidification import shown_model  # it imports this module

    if window._project_path is None or window._import_result is None:
        return QCoreApplication.translate(
            "MainWindow", "Open the project of the simulation in the main window first."
        )
    if shown_model(window) != window._solidification.form_model:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the one for which these inputs were "
            "opened. The risers of the list belong to that other model.",
        )
    panel = window.riser_panel
    if panel.is_complete and panel.riser_specs():
        return ""
    needed = QCoreApplication.translate(
        "MainWindow",
        'The risers are taken from the panel "Risers" (Analysis > Risers) only when the list has '
        "at least one riser and every riser is complete.",
    )
    return f"{panel.status_text()}\n\n{needed}"


def _on_not_built(window: MainWindow, error: BaseException) -> None:
    from mrfoundry.app.riser_bodies import RiserModelError, RiserRefusal

    note_file_error(window, error)
    log_error(_log, "models of the risers", error)
    if isinstance(error, RiserModelError):
        names = error.risers
        if error.refusal is RiserRefusal.OVERLAP:
            reason = QCoreApplication.translate(
                "MainWindow",
                'The risers {first} and {second} overlap. Correct them in the panel "Risers".',
            ).format(first=names[0], second=names[1])
        elif error.refusal is RiserRefusal.APART:
            reason = QCoreApplication.translate(
                "MainWindow",
                "The riser {name} does not touch the casting, or only along a line or at a point. "
                'Correct its base point or its axis in the panel "Risers".',
            ).format(name=names[0])
        else:
            reason = QCoreApplication.translate(
                "MainWindow", "The model of the riser could not be made: {names}. See the details."
            ).format(names=", ".join(names))
    else:
        reason = describe_error(error)
    show_error_dialog(
        window._solidification.form, _title(), f"{reason}\n\n{_unchanged_text()}", error
    )


def _on_built(window: MainWindow, path: Path, models: object) -> None:
    """Ask what has to be asked, write the files and put the bodies into the form."""
    from mrfoundry.app.riser_bodies import (
        RISER_FILE_UNIT,
        ModelsNotWrittenError,
        RiserModels,
        riser_file_name,
        write_models,
    )
    from mrfoundry.app.solidification_input_file import BodyFile
    from mrfoundry.workflow import BodyRole

    assert isinstance(models, RiserModels)
    note_file_read(window, models.project)
    windows = window._solidification
    form = windows.form
    if form is None or not windows.form_is_open or form.path != path:
        # The form is not locked during the job.
        text = QCoreApplication.translate(
            "MainWindow", "The form does not show the inputs {name} any more."
        ).format(name=path.name)
        _tell(form or window, f"{text}\n\n{_unchanged_text()}")
        return
    replaced = [*form.form.list_risers]
    uncertain = form.form.uncertain_risers
    if uncertain:
        answer = _ask_about_bodies(form, uncertain)
        if answer is None:
            return
        if answer:
            replaced += uncertain
    files = {
        path.with_name(riser_file_name(file_stem(path), spec.id)): content
        for spec, content in zip(models.specs, models.contents, strict=True)
    }
    kept = [row for row in form.form.bodies.rows if row not in replaced]
    obstacle = _file_obstacle(files, kept)
    if obstacle:
        _tell(form, f"{obstacle}\n\n{_unchanged_text()}")
        return
    present = {file: present_bytes(file) for file in files}
    while True:
        lost = [file for file, now in present.items() if now is not None and now != files[file]]
        if lost and not _may_replace(form, lost):
            return
        # A file may have changed while the question was open.
        asked_about, present = present, {file: present_bytes(file) for file in files}
        if present == asked_about:
            break
    try:
        written = write_models(files, present)
    except ModelsNotWrittenError as error:
        log_error(_log, "models of the risers", error)
        show_error_dialog(form, _title(), _not_written_text(error), error)
        return
    hashes = {_key(file): hashlib.sha256(content).hexdigest() for file, content in files.items()}
    taken = TakenRisers(models.specs, models.surface_only, hashes)
    if any(body.path in written for body in form.saved_content.bodies):
        # The saved inputs use the new models already, also if the user discards the new bodies.
        windows.riser_lists.setdefault(_key(path), replace(taken, is_replaced=True))
    _mark_replaced(window, hashes)
    form.form.put_risers(
        [
            BodyFile(
                name=spec.id,
                role=BodyRole.RISER,
                path=file,
                unit=RISER_FILE_UNIT,
                material=None,
                open_top=spec.kind == "open",
            )
            for spec, file in zip(models.specs, files, strict=True)
        ],
        replaced,
    )
    windows.form_risers = taken
    if not form.is_modified:  # the same names and files as before, so there is nothing to save
        inputs_saved(window, form, path)
    if windows.dialog is not None:
        windows.dialog.follow_models()
        windows.dialog.follow_riser_list()
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "Risers taken as bodies of the simulation: {count}"
    ).format(count=len(models.specs))


# -- questions and messages --------------------------------------------------------------


def _title() -> str:
    return QCoreApplication.translate("MainWindow", "Risers of the list")


def _unchanged_text() -> str:
    return QCoreApplication.translate(
        "MainWindow", "No file was written, and the bodies of the inputs did not change."
    )


def _box(parent: MainWindow | SolidificationInputPanel, text: str) -> QMessageBox:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)  # a file name may contain "<"
    box.setWindowTitle(_title())
    box.setText(text)
    return box


def _tell(parent: MainWindow | SolidificationInputPanel, text: str) -> None:
    _box(parent, text).exec()


def _choose(
    parent: SolidificationInputPanel, text: str, first: str, second: str = ""
) -> str | None:
    """Ask with the buttons ``first``, ``second`` and Cancel; return the text of the one pressed."""
    box = _box(parent, text)
    buttons = [box.addButton(first, QMessageBox.ButtonRole.AcceptRole)]
    if second:
        buttons.append(box.addButton(second, QMessageBox.ButtonRole.ActionRole))
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(cancel_button)
    box.exec()
    clicked = box.clickedButton()
    return next(
        (name for name, button in zip((first, second), buttons, strict=False) if button is clicked),
        None,
    )


def _may_save_first(form: SolidificationInputPanel) -> bool:
    text = QCoreApplication.translate(
        "MainWindow",
        "The models of the risers are written into the folder of the input file, and these inputs "
        "have no file yet. Save the inputs first?",
    )
    save = QCoreApplication.translate("MainWindow", "Save the inputs...")
    return _choose(form, text, save) is not None


def _ask_about_bodies(form: SolidificationInputPanel, rows: Sequence[BodyRow]) -> bool | None:
    """Whether the bodies ``rows`` are to be replaced; ``None`` when the user cancels."""
    text = QCoreApplication.translate(
        "MainWindow",
        "These bodies look like risers of an earlier list, but they were changed or read from a "
        "file, so it is not certain: {names}.\n\nReplace them with the risers of the present list, "
        "or keep them as well?",
    ).format(names=", ".join(row.name.value or row.heading.text() for row in rows))
    replace = QCoreApplication.translate("MainWindow", "Replace them")
    keep = QCoreApplication.translate("MainWindow", "Keep them")
    answer = _choose(form, text, replace, keep)
    return None if answer is None else answer == replace


def _may_replace(form: SolidificationInputPanel, files: Sequence[Path]) -> bool:
    text = QCoreApplication.translate(
        "MainWindow",
        "These files already exist in the folder {folder}: {names}.\n\nReplace them with the "
        "models of the risers? Cancel writes nothing and keeps the bodies of the inputs.",
    ).format(folder=files[0].parent, names=", ".join(file.name for file in files))
    replace = QCoreApplication.translate("MainWindow", "Replace the files")
    return _choose(form, text, replace) is not None


def _file_obstacle(files: Mapping[Path, bytes], kept: Sequence[BodyRow]) -> str:
    """Why a file must not be written, whatever the user answers; empty if all can be."""
    for file in files:
        if leads_to_project_name(file):
            return QCoreApplication.translate(
                "MainWindow", "{name} is a link to a project, which would be lost."
            ).format(name=file.name)
        for row in kept:
            if row.file.path is not None and is_same_file(file, row.file.path):
                return QCoreApplication.translate(
                    "MainWindow",
                    "{name} is the model of the body {body}, which stays in the inputs. Remove "
                    "that body, or choose another file for it.",
                ).format(name=file.name, body=row.name.value or row.heading.text())
    return ""


def _not_written_text(error: Exception) -> str:
    from mrfoundry.app.riser_bodies import ModelsNotWrittenError

    assert isinstance(error, ModelsNotWrittenError)
    text = QCoreApplication.translate(
        "MainWindow", "{name} could not be written. The reason, in English: {reason}"
    ).format(name=error.path.name, reason=error.reason)
    if not error.changed:
        rest = QCoreApplication.translate(
            "MainWindow", "The files and the bodies of the inputs are as they were before."
        )
    else:
        rest = QCoreApplication.translate(
            "MainWindow",
            "The bodies of the inputs are as they were before, but these files have a new content "
            "that could not be undone: {names}.",
        ).format(names=", ".join(file.name for file in error.changed))
    return f"{text}\n\n{rest}"
