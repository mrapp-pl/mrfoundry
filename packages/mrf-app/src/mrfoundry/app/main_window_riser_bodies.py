"""Bodies of the solidification simulation from a panel: the risers, and what all panels share.

A block of :mod:`mrfoundry.app.main_window_solidification` in its own module, with its pattern:
functions that take the window as their first argument, and texts in the ``MainWindow`` context.

A :class:`BodySource` is a panel whose content can become bodies: :data:`RISER_SOURCE` is the list
of risers, :data:`mrfoundry.app.main_window_gating_bodies.GATING_SOURCE` the gating system, and
:data:`mrfoundry.app.main_window_chill_bodies.CHILL_SOURCE` the chills. It knows its checks, how the
models are built and its texts. All the rest is the same for all of them and stands here.

The button of the source in the form of the input file calls :func:`take_bodies`. The models are
built and checked in a job of the main window. The questions about bodies and files come after that,
and only then are the files written and the bodies of the form replaced, so that a part that is
refused, a Cancel or a file that cannot be written leaves the files and the inputs as they were. The
user saves the inputs as after any other change of them.

**Which bodies are replaced.** The form knows the bodies that it got from the source. For one that
was changed since or read from a file, and whose name and file look like one of the source, the user
is asked. Every other body stays, also those of the other sources.

**Another list.** :class:`TakenBodies` is kept for the inputs in the form and, when they are saved,
for the input file. While it differs from what the panel has, the form and the window of the
simulation say so (:meth:`~mrfoundry.app.solidification_dialog.SolidificationDialog.
follow_sources`). It lasts as long as the program: the input file does not hold it.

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
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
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
from mrfoundry.workflow import BodyRole

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_input_file import BodyFile
    from mrfoundry.app.solidification_input_form import BodyRow
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.project import LoadedProject
    from mrfoundry.workflow import StageReporter

__all__ = [
    "JOB_RISER_BODIES",
    "RISER_SOURCE",
    "BodySource",
    "BuiltBody",
    "BuiltModels",
    "TakenBodies",
    "check_models_read",
    "choose",
    "inputs_opened",
    "inputs_saved",
    "sources_of_inputs",
    "take_bodies",
    "update_taken_bodies",
]

_log = logging.getLogger(__name__)

JOB_RISER_BODIES: Final = "riser_bodies"
"""The models of the risers are built (a kind of background job, ``MainWindow.job_finished``)."""


@dataclass(frozen=True)
class TakenBodies:
    """What bodies of a simulation were made from."""

    made_from: object
    """What :meth:`BodySource.present` gave for it."""
    notes: Callable[[], Sequence[str]]
    """Gives what the user should know about these bodies, in the current language."""
    models: Mapping[str, str]
    """The SHA-256 of each model file that was written, by its resolved path."""
    is_replaced: bool = False
    """Whether a model file has another content since, so that :attr:`made_from` does not hold."""


@dataclass(frozen=True, eq=False)
class BuiltBody:
    """One body of a source, with its model."""

    name: str
    content: bytes
    """The content of its STEP file."""
    open_top: bool = False
    material: str | None = None
    """The ID of its material; ``None`` for metal, which has that of the casting."""
    file_word: str | None = None
    """The word for the body in the name of its file; ``None`` if that is its name."""


@dataclass(frozen=True, eq=False)
class BuiltModels:
    """The models of one source, checked and not written yet."""

    made_from: object
    """What :meth:`BodySource.present` gave for it."""
    bodies: Sequence[BuiltBody]
    notes: Callable[[], Sequence[str]]
    """As in :class:`TakenBodies`."""
    project: LoadedProject
    """The project as read from its file."""


class BodySource(ABC):
    """A panel of the main window whose content can become bodies of a simulation."""

    role: BodyRole
    """The role of the bodies."""
    job: str
    """The kind of the background job that builds the models."""
    log_name: str

    @abstractmethod
    def present(self, window: MainWindow) -> object:
        """What bodies would be made from now; two equal ones give the same bodies."""

    @abstractmethod
    def incomplete_text(self, window: MainWindow) -> str:
        """Why the content of the panel cannot be taken; empty if it can."""

    def may_take(self, window: MainWindow, form: SolidificationInputPanel) -> bool:
        """Ask what has to be asked before the models are built."""
        return True

    @abstractmethod
    def builder(
        self, window: MainWindow, project: Path, held: LoadedProject, mesh: SurfaceMesh
    ) -> Callable[[StageReporter], BuiltModels]:
        """The function that checks and builds the models in the background."""

    def keeps_top(self) -> bool:
        """Whether a body keeps the open or closed top that the user gave it when it is replaced."""
        return False

    def notes_before(self, window: MainWindow) -> list[str]:
        """What to say below the button while the inputs have no body of this source."""
        return []

    def form_notes(self, window: MainWindow, rows: Sequence[BodyRow]) -> list[str]:
        """What to say about the bodies ``rows`` as they are in the form now."""
        return []

    @abstractmethod
    def refused_text(self, error: BaseException) -> str:
        """The reason of an error that names a part; empty for any other error."""

    @abstractmethod
    def title(self) -> str:
        """The title of the message boxes."""

    @abstractmethod
    def other_model_text(self) -> str:
        """That the main window shows another casting than that of the inputs."""

    @abstractmethod
    def unknown_text(self) -> str:
        """That bodies look like some of this source, but it is not known from when."""

    @abstractmethod
    def outdated_text(self) -> str:
        """That the bodies are not those that the panel has now."""

    @abstractmethod
    def save_first_text(self) -> str:
        """The question whether to save inputs without a file."""

    @abstractmethod
    def uncertain_text(self, names: str) -> str:
        """The question whether to replace the bodies ``names``."""

    @abstractmethod
    def replace_text(self, folder: Path, names: str) -> str:
        """The question whether to replace the files ``names``."""

    @abstractmethod
    def done_text(self, count: int) -> str:
        """The message of the status bar."""


def _key(path: Path) -> str:
    return os.path.realpath(path)


def sources_of_inputs(window: MainWindow, inputs: Path) -> dict[BodyRole, object]:
    """What the bodies of the file ``inputs`` were made from, by their role, where it is known.

    When the models were replaced since, it is the :class:`TakenBodies`, which equals nothing that a
    panel has.
    """
    found = {}
    for role, files in window._solidification.saved_bodies.items():
        if (taken := files.get(_key(inputs))) is not None:
            found[role] = taken if taken.is_replaced else taken.made_from
    return found


def _mark_replaced(window: MainWindow, now: Mapping[str, str | None]) -> None:
    """Mark the inputs with a model whose content ``now`` is not the one written for them."""

    def marked(taken: TakenBodies) -> TakenBodies:
        is_other = any(now.get(file, sha) != sha for file, sha in taken.models.items())
        return replace(taken, is_replaced=True) if is_other else taken

    windows = window._solidification
    windows.form_bodies = {role: marked(taken) for role, taken in windows.form_bodies.items()}
    windows.saved_bodies = {
        role: {key: marked(taken) for key, taken in files.items()}
        for role, files in windows.saved_bodies.items()
    }


def check_models_read(window: MainWindow) -> None:
    """Compare the models that the last estimate has read with those that were written."""
    dialog = window._solidification.dialog
    if dialog is not None:
        _mark_replaced(window, {_key(path): content for path, content in dialog.files_read})
        dialog.follow_sources()
        update_taken_bodies(window)


def inputs_opened(window: MainWindow, form: SolidificationInputPanel) -> None:
    """Remember what is known of the inputs that the form shows now."""
    windows = window._solidification
    if form.is_modified:  # they are the unsaved ones that the form had before
        return
    windows.form_bodies = {
        role: files[_key(form.path)]
        for role, files in windows.saved_bodies.items()
        if form.path is not None and _key(form.path) in files
    }


def inputs_saved(window: MainWindow, form: SolidificationInputPanel, path: Path) -> None:
    """Remember for the input file ``path`` what its bodies were made from."""
    windows = window._solidification
    for role, files in windows.saved_bodies.items():
        if not _has_bodies(form, role):
            windows.form_bodies.pop(role, None)  # the user has removed them
        if role in windows.form_bodies:
            files[_key(path)] = windows.form_bodies[role]
        else:
            files.pop(_key(path), None)


def _has_bodies(form: SolidificationInputPanel, role: BodyRole) -> bool:
    return bool(form.form.taken_bodies(role) or form.form.uncertain_bodies(role))


# -- what the form says ------------------------------------------------------------------


def update_taken_bodies(window: MainWindow) -> None:
    """Show in the form whether bodies can be taken and what is known of those taken."""
    windows = window._solidification
    if windows.form is None or not windows.form_is_open or window._closed:
        return
    obstacle = ""
    if window.is_busy:
        obstacle = QCoreApplication.translate(
            "MainWindow", "Please wait until the current operation has finished."
        )
    for role, source in windows.body_sources.items():
        note = _note(window, windows.form, source)
        windows.form.form.set_taking_state(role, obstacle, note)


def _note(window: MainWindow, form: SolidificationInputPanel, source: BodySource) -> str:
    if not _has_bodies(form, source.role):
        return "\n".join(source.notes_before(window))
    taken = window._solidification.form_bodies.get(source.role)
    if taken is None:
        return source.unknown_text()
    is_old = taken.is_replaced or taken.made_from != source.present(window)
    rows = (*form.form.taken_bodies(source.role), *form.form.uncertain_bodies(source.role))
    return "\n".join(
        [
            *([source.outdated_text()] if is_old else []),
            *source.form_notes(window, rows),
            *taken.notes(),
        ]
    )


# -- taking the bodies -------------------------------------------------------------------


def take_bodies(window: MainWindow, source: BodySource) -> bool:
    """Build the models of what the panel has; return whether the job for it has started.

    The bodies come when it has ended. Inputs without a file are saved first, because the models
    stand in the folder of the input file.
    """
    windows = window._solidification
    form = windows.form
    if form is None or not windows.form_is_open or window.is_busy:
        return False
    if _refused(window, form, source) or not source.may_take(window, form):
        return False
    if form.path is None:
        save = QCoreApplication.translate("MainWindow", "Save the inputs...")
        if choose(form, source.title(), source.save_first_text(), save) is None:
            return False
        if not form.save_as_dialog():
            return False
    # The window went on during the dialogs.
    if window.is_busy or not windows.form_is_open or _refused(window, form, source):
        return False
    path, project, held = form.path, window._project_path, window._loaded_project
    result = window._import_result
    if path is None or project is None or held is None or result is None:
        return False
    return window._start_job(
        source.job,
        source.builder(window, project, held, result.mesh),
        on_success=partial(_on_built, window, source, path),
        on_failure=partial(_on_not_built, window, source),
    )


def _refused(window: MainWindow, form: SolidificationInputPanel, source: BodySource) -> bool:
    """Whether the panel cannot be taken; if so, say why."""
    reason = _refusal_text(window, source)
    if reason:
        _tell(form, source, reason)
    return bool(reason)


def _refusal_text(window: MainWindow, source: BodySource) -> str:
    from mrfoundry.app.main_window_solidification import shown_model  # it imports this module

    if window._project_path is None or window._import_result is None:
        return QCoreApplication.translate(
            "MainWindow", "Open the project of the simulation in the main window first."
        )
    if shown_model(window) != window._solidification.form_model:
        return source.other_model_text()
    return source.incomplete_text(window)


def _on_not_built(window: MainWindow, source: BodySource, error: BaseException) -> None:
    note_file_error(window, error)
    log_error(_log, source.log_name, error)
    reason = source.refused_text(error) or describe_error(error)
    show_error_dialog(
        window._solidification.form, source.title(), f"{reason}\n\n{_unchanged_text()}", error
    )


def _on_built(window: MainWindow, source: BodySource, path: Path, models: object) -> None:
    """Ask what has to be asked, write the files and put the bodies into the form."""
    from mrfoundry.app.riser_bodies import ModelsNotWrittenError, model_file_name, write_models

    assert isinstance(models, BuiltModels)
    note_file_read(window, models.project)
    windows = window._solidification
    form = windows.form
    if form is None or not windows.form_is_open or form.path != path:
        # The form is not locked during the job.
        text = QCoreApplication.translate(
            "MainWindow", "The form does not show the inputs {name} any more."
        ).format(name=path.name)
        _tell(form or window, source, f"{text}\n\n{_unchanged_text()}")
        return
    replaced = [*form.form.taken_bodies(source.role)]
    uncertain = form.form.uncertain_bodies(source.role)
    if uncertain:
        answer = _ask_about_bodies(form, source, uncertain)
        if answer is None:
            return
        if answer:
            replaced += uncertain
    files = {
        path.with_name(model_file_name(file_stem(path), body.file_word or body.name)): body.content
        for body in models.bodies
    }
    kept = [row for row in form.form.bodies.rows if row not in replaced]
    obstacle = _file_obstacle(files, kept)
    if obstacle:
        _tell(form, source, f"{obstacle}\n\n{_unchanged_text()}")
        return
    present = {file: present_bytes(file) for file in files}
    while True:
        lost = [file for file, now in present.items() if now is not None and now != files[file]]
        if lost and not _may_replace(form, source, lost):
            return
        # A file may have changed while the question was open.
        asked_about, present = present, {file: present_bytes(file) for file in files}
        if present == asked_about:
            break
    try:
        written = write_models(files, present)
    except ModelsNotWrittenError as error:
        log_error(_log, source.log_name, error)
        show_error_dialog(form, source.title(), _not_written_text(error), error)
        return
    hashes = {_key(file): hashlib.sha256(content).hexdigest() for file, content in files.items()}
    taken = TakenBodies(models.made_from, models.notes, hashes)
    if any(body.path in written for body in form.saved_content.bodies):
        # The saved inputs use the new models already, also if the user discards the new bodies.
        windows.saved_bodies[source.role].setdefault(_key(path), replace(taken, is_replaced=True))
    _mark_replaced(window, hashes)
    tops = {row.name.value: row.open_top.box.isChecked() for row in replaced}
    form.form.put_bodies(
        [
            replace(body, open_top=tops.get(body.name, body.open_top))
            if source.keeps_top()
            else body
            for body in _body_files(source, models, list(files))
        ],
        replaced,
    )
    windows.form_bodies[source.role] = taken
    if not form.is_modified:  # the same names and files as before, so there is nothing to save
        inputs_saved(window, form, path)
    if windows.dialog is not None:
        windows.dialog.follow_models()
        windows.dialog.follow_sources()
    if windows.list_window is not None:
        windows.list_window.inputs_saved()  # the models that its input files name
    window._job_done_message = source.done_text(len(models.bodies))


def _body_files(source: BodySource, models: BuiltModels, files: Sequence[Path]) -> list[BodyFile]:
    from mrfoundry.app.riser_bodies import MODEL_FILE_UNIT
    from mrfoundry.app.solidification_input_file import BodyFile

    return [
        BodyFile(
            name=body.name,
            role=source.role,
            path=file,
            unit=MODEL_FILE_UNIT,
            material=body.material,
            open_top=body.open_top,
        )
        for body, file in zip(models.bodies, files, strict=True)
    ]


# -- the risers of the list --------------------------------------------------------------


class _RiserSource(BodySource):
    """The list of the panel "Risers"."""

    role = BodyRole.RISER
    job = JOB_RISER_BODIES
    log_name = "models of the risers"

    def present(self, window: MainWindow) -> object:
        return window.riser_panel.riser_specs()

    def incomplete_text(self, window: MainWindow) -> str:
        panel = window.riser_panel
        if panel.is_complete and panel.riser_specs():
            return ""
        needed = QCoreApplication.translate(
            "MainWindow",
            'The risers are taken from the panel "Risers" (Analysis > Risers) only when the list '
            "has at least one riser and every riser is complete.",
        )
        return f"{panel.status_text()}\n\n{needed}"

    def builder(
        self, window: MainWindow, project: Path, held: LoadedProject, mesh: SurfaceMesh
    ) -> Callable[[StageReporter], BuiltModels]:
        from mrfoundry.app.riser_bodies import build_riser_models

        specs = window.riser_panel.riser_specs()

        def build(report_stage: StageReporter) -> BuiltModels:
            models = build_riser_models(project, held, mesh, specs, report_stage)
            sleeves = tuple(spec.id for spec in models.specs if spec.sleeve_id is not None)
            return BuiltModels(
                made_from=models.specs,
                bodies=[
                    BuiltBody(spec.id, content, open_top=spec.kind == "open")
                    for spec, content in zip(models.specs, models.contents, strict=True)
                ],
                notes=partial(_riser_notes, models.surface_only, sleeves),
                project=models.project,
            )

        return build

    def refused_text(self, error: BaseException) -> str:
        from mrfoundry.app.riser_bodies import RiserModelError, RiserRefusal

        if not isinstance(error, RiserModelError):
            return ""
        names = error.risers
        if error.refusal is RiserRefusal.OVERLAP:
            return QCoreApplication.translate(
                "MainWindow",
                'The risers {first} and {second} overlap. Correct them in the panel "Risers".',
            ).format(first=names[0], second=names[1])
        if error.refusal is RiserRefusal.APART:
            return QCoreApplication.translate(
                "MainWindow",
                "The riser {name} does not touch the casting, or only along a line or at a point. "
                'Correct its base point or its axis in the panel "Risers".',
            ).format(name=names[0])
        return QCoreApplication.translate(
            "MainWindow", "The model of the riser could not be made: {names}. See the details."
        ).format(names=", ".join(names))

    def title(self) -> str:
        return QCoreApplication.translate("MainWindow", "Risers of the list")

    def other_model_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the one for which these inputs were "
            "opened. The risers of the list belong to that other model.",
        )

    def unknown_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "Some bodies look like risers of a list, but the input file does not say of which one. "
            "Press the button to take the present list.",
        )

    def outdated_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The riser bodies are not those of the present list of risers. Press the button "
            "again to take them.",
        )

    def save_first_text(self) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "The models of the risers are written into the folder of the input file, and these "
            "inputs have no file yet. Save the inputs first?",
        )

    def uncertain_text(self, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These bodies look like risers of an earlier list, but they were changed or read from "
            "a file, so it is not certain: {names}.\n\nReplace them with the risers of the "
            "present list, or keep them as well?",
        ).format(names=names)

    def replace_text(self, folder: Path, names: str) -> str:
        return QCoreApplication.translate(
            "MainWindow",
            "These files already exist in the folder {folder}: {names}.\n\nReplace them with the "
            "models of the risers? Cancel writes nothing and keeps the bodies of the inputs.",
        ).format(folder=folder, names=names)

    def done_text(self, count: int) -> str:
        return QCoreApplication.translate(
            "MainWindow", "Risers taken as bodies of the simulation: {count}"
        ).format(count=count)


def _riser_notes(surface_only: bool, sleeves: Sequence[str]) -> list[str]:
    texts = []
    if surface_only:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The casting model is not a single closed STEP solid, so the risers were checked "
                "against the triangles of its surface only. Not checked: whether a riser meets the "
                "casting along a face, or only along a line or at a point.",
            )
        )
    if sleeves:
        texts.append(
            QCoreApplication.translate(
                "MainWindow",
                "Not taken: the sleeves of the risers {names}. Without a body of its own for the "
                "sleeve, the riser is simulated without one.",
            ).format(names=", ".join(sleeves))
        )
    return texts


RISER_SOURCE: Final[BodySource] = _RiserSource()
"""The risers of the list."""


# -- questions and messages --------------------------------------------------------------


def _unchanged_text() -> str:
    return QCoreApplication.translate(
        "MainWindow", "No file was written, and the bodies of the inputs did not change."
    )


def _box(parent: MainWindow | SolidificationInputPanel, title: str, text: str) -> QMessageBox:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)  # a file name may contain "<"
    box.setWindowTitle(title)
    box.setText(text)
    return box


def _tell(parent: MainWindow | SolidificationInputPanel, source: BodySource, text: str) -> None:
    _box(parent, source.title(), text).exec()


def choose(
    parent: SolidificationInputPanel, title: str, text: str, first: str, second: str = ""
) -> str | None:
    """Ask with the buttons ``first``, ``second`` and Cancel; return the text of the one pressed."""
    box = _box(parent, title, text)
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


def _ask_about_bodies(
    form: SolidificationInputPanel, source: BodySource, rows: Sequence[BodyRow]
) -> bool | None:
    """Whether the bodies ``rows`` are to be replaced; ``None`` when the user cancels."""
    names = ", ".join(row.name.value or row.heading.text() for row in rows)
    replace = QCoreApplication.translate("MainWindow", "Replace them")
    keep = QCoreApplication.translate("MainWindow", "Keep them")
    answer = choose(form, source.title(), source.uncertain_text(names), replace, keep)
    return None if answer is None else answer == replace


def _may_replace(form: SolidificationInputPanel, source: BodySource, files: Sequence[Path]) -> bool:
    text = source.replace_text(files[0].parent, ", ".join(file.name for file in files))
    replace = QCoreApplication.translate("MainWindow", "Replace the files")
    return choose(form, source.title(), text, replace) is not None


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
