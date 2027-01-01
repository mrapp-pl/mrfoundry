"""The form for the inputs of a solidification run, with its file.

:class:`SolidificationInputPanel` opens, shows and saves the TOML file of
:mod:`mrfoundry.app.solidification_input_file`, which ``mrf solidify`` and the window of the
simulation read. The fields are those of :mod:`mrfoundry.app.solidification_input_form`. Nothing is
calculated here and nothing is stored in the project.

**Saving.** Nothing is written while a field has a problem; a message names the first one and the
focus goes there. The file is written anew as a whole, so the panel asks first when that would lose
comments, and with them the layout, or what another program changed in the file since it was opened
or saved here. The file of the open project, a name that ends in ``.mrcast`` and the model of a body
are refused. The panel looks at its own file before such a question about it, and after every
save that failed or was refused, whichever file that was for. When its file is gone, has another
content or cannot be read, the inputs count as unsaved until a save works or a later look finds them
in the file again. In that state the panel looks when a window of the app gets the focus, which is
how a user comes back from another program, and before it asks about unsaved changes.

**Unsaved changes** are asked about before another file is opened and before the panel closes. Qt
does not ask a widget when its parent closes: the owner calls
:meth:`SolidificationInputPanel.maybe_save_changes` or ``close()`` then. An owner that only hides
the panel keeps the inputs.

**The file of a calculation** can have been changed by another program while the form was open. The
owner then calls :meth:`SolidificationInputPanel.follow_file` or, when it knows what was read,
:meth:`SolidificationInputPanel.show_used`. Without unsaved changes the form shows those inputs. It
says so when the file cannot be read or was changed again since. When it cannot be read, only the
form has the inputs, so they count as unsaved, as after a failed save.

**During a calculation** with the file the owner blocks the panel
(:meth:`SolidificationInputPanel.set_blocked`). The inputs can then be read, but not changed, saved
or opened, and the panel closes only without unsaved changes.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QWindow
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.error_texts import describe_error, plain_box_text
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.input_entries import Entry as _Entry
from mrfoundry.app.input_entries import in_layout_order as _in_layout_order
from mrfoundry.app.input_file_replacement import Replace as _Replace
from mrfoundry.app.input_file_replacement import Unreadable as _Unreadable
from mrfoundry.app.input_file_replacement import is_same_file as _is_same_file
from mrfoundry.app.input_file_replacement import leads_to_project_name as _leads_to_project_name
from mrfoundry.app.input_file_replacement import present_bytes as _present_bytes
from mrfoundry.app.input_file_replacement import project_error as _project_error
from mrfoundry.app.input_file_replacement import toml_comments as _toml_comments
from mrfoundry.app.side_panel import SelectableLabel, WrapAnywhereLabel, fit_width_to_body
from mrfoundry.app.solidification_input_file import (
    SolidificationInputFile,
    SolidificationInputFileError,
    _content,
    _file_text,
    read_solidification_input_file,
    write_solidification_input_file,
)
from mrfoundry.app.solidification_input_form import SolidificationInputForm, empty_content

__all__ = ["SolidificationInputPanel"]

_log = logging.getLogger(__name__)

_FILE_SUFFIX: Final = ".toml"
_WRAP_WIDTH_PX: Final = 260
"""A word wider than this, such as a file name, breaks at any character."""


@dataclass(frozen=True)
class _NewerFile:
    """A file that has other inputs than the form; ``error`` says why they cannot be read."""

    error: str | None


def _state_of(present: bytes | _Unreadable | None) -> str | None:
    """The SHA-256 of the content of a file; without a content, ``present`` itself."""
    return hashlib.sha256(present).hexdigest() if isinstance(present, bytes) else present


def _moved_to(content: SolidificationInputFile, path: Path) -> SolidificationInputFile:
    """``content`` as read through ``path``: body files count from the folder of the input file."""
    folder = content.path.parent
    bodies = (
        replace(body, path=path.parent / body.path.relative_to(folder))
        if body.path.is_relative_to(folder)
        else body
        for body in content.bodies
    )
    return replace(content, path=path, bodies=tuple(bodies))


class SolidificationInputPanel(QWidget):
    """The form with the buttons that open and save its file.

    Every user-visible string is set in :meth:`retranslate_ui` and :meth:`_refresh`.
    """

    saved = Signal(object)
    """The inputs were saved to the file with this :class:`~pathlib.Path`."""
    unsaved_changed = Signal()
    """:attr:`is_modified`, :attr:`path` or what is known of a newer file is not as before.

    The last one tells an owner that compares paths: a link leads to no file while that is gone.
    """
    opened = Signal()
    """The inputs of a file were opened."""
    closed = Signal()
    """The panel closes, after the question about unsaved changes."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("solidificationInputPanel")
        self.project_path: Callable[[], Path | None] = lambda: None
        """The file of the open project (set by the owner), which a save must not replace."""
        self._path: Path | None = None
        self._file_state: str | None = None
        """The :func:`_state_of` the file with the inputs that were opened, shown or saved last."""
        self._newer_file: _NewerFile | None = None
        """What is known of a file that another program changed since, or ``None``."""
        self._changed_outside = False
        """Whether the inputs are not in the file any more, through another program.

        Found by a save that wrote nothing, or by a calculation that could not read the file.
        """
        self._is_blocked = False
        self._focus_before_block: QWidget | None = None

        self.note_label = SelectableLabel(self)
        self.note_label.setTextFormat(Qt.TextFormat.PlainText)
        self.note_label.setWordWrap(True)
        self.open_button = QPushButton(self)
        self.save_button = QPushButton(self)
        self.save_as_button = QPushButton(self)
        self.file_label = WrapAnywhereLabel(self)
        self.file_label.wrap_width_px = _WRAP_WIDTH_PX
        self.status_label = SelectableLabel(self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.form = SolidificationInputForm(self)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setWidget(self.form)

        buttons = QHBoxLayout()
        for button in (self.open_button, self.save_button, self.save_as_button):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.note_label)
        layout.addLayout(buttons)
        layout.addWidget(self.file_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.scroll_area, 1)

        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(0)
        self._focus_timer.timeout.connect(self._show_focused)
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(0)
        self._width_timer.timeout.connect(self._fit_width)
        self.open_button.clicked.connect(lambda: self.open_dialog())
        self.save_button.clicked.connect(lambda: self.save())
        self.save_as_button.clicked.connect(lambda: self.save_as_dialog())
        self.form.changed.connect(self._on_changed)
        self.form.rows_changed.connect(self._set_tab_order)
        app = QGuiApplication.instance()
        assert isinstance(app, QGuiApplication)  # else there are no widgets
        app.focusWindowChanged.connect(self._on_focus_window_changed)
        self._saved_content: SolidificationInputFile = empty_content(Path())
        """What the form goes back to when its changes are discarded."""
        self._saved_state = self.form.state()
        self._announced: tuple[Path | None, bool, _NewerFile | None]
        self._announced = (self._path, self.is_modified, self._newer_file)
        """What :attr:`unsaved_changed` has told last."""
        self._set_tab_order()
        self.retranslate_ui()

    @property
    def decimal_point(self) -> Callable[[], str]:
        """Gives the decimal separator of the UI language (set by the owner); a dot by default."""
        return self.form.decimal_point

    @decimal_point.setter
    def decimal_point(self, decimal_point: Callable[[], str]) -> None:
        self.form.decimal_point = decimal_point

    # -- state -------------------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """The file the inputs were opened from or saved to last, or ``None``."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether something was entered that is in no file."""
        return self.form.state() != self._saved_state or self._changed_outside

    @property
    def saved_content(self) -> SolidificationInputFile:
        """The inputs as the file has them, as far as the panel knows."""
        return self._saved_content

    def set_blocked(self, blocked: bool) -> None:
        """Forbid every change of the inputs and of their file, or allow it again."""
        if blocked == self._is_blocked:
            return
        self._is_blocked = blocked
        buttons = (self.open_button, self.save_button, self.save_as_button)
        focused = self.focusWidget()
        if blocked:
            self._focus_before_block = None
            if focused in buttons or (focused is not None and self.form.isAncestorOf(focused)):
                # Qt would move the focus on from a button that it disables.
                self._focus_before_block = focused
                self.status_label.setFocus(Qt.FocusReason.OtherFocusReason)
        for button in buttons:
            button.setEnabled(not blocked)
        # Not disabled as a whole: the inputs can be read during a run of some hours.
        self.form.set_locked(blocked)
        if not blocked and self._focus_before_block is not None:
            if focused is self.status_label:
                self._focus_before_block.setFocus(Qt.FocusReason.OtherFocusReason)
            self._focus_before_block = None
        self._refresh()

    def focus_first_field(self) -> None:
        """Give the focus to the first field of the form."""
        self._go_to(self.form.end_time)

    def _on_changed(self) -> None:
        self._refresh()
        self._focus_timer.start()

    def _refresh(self) -> None:
        self.file_label.set_full_text(self.file_text())
        self.status_label.setText(self.status_text())
        self._width_timer.start()
        now = (self._path, self.is_modified, self._newer_file)
        if now != self._announced:
            self._announced = now
            self.unsaved_changed.emit()

    def _set_tab_order(self) -> None:
        """Let Tab follow the form down: Qt puts a new row after everything else."""
        layout = self.form.layout()
        assert layout is not None
        stops = [
            widget
            for widget in _in_layout_order(layout)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        ]
        for before, after in itertools.pairwise((self.scroll_area, *stops)):
            QWidget.setTabOrder(before, after)

    def _fit_width(self) -> None:
        # New rows have no width before they are laid out.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        fit_width_to_body(self.scroll_area)

    def _show_focused(self) -> None:
        """Scroll to the field that has the focus, with what stands below it."""
        # A widget that was added or shown just now gets its place first.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        focused = self.form.focusWidget()
        if focused is None or not self.form.isAncestorOf(focused):
            return
        entry = focused.parentWidget()
        if isinstance(entry, _Entry):
            self.scroll_area.ensureWidgetVisible(entry)
        self.scroll_area.ensureWidgetVisible(focused)

    def _show(self, content: SolidificationInputFile) -> None:
        """Put ``content`` into the form as what is saved."""
        self.form.input_path = self._path
        self.form.show_content(content)
        self._saved_content = content
        self._saved_state = self.form.state()
        self._changed_outside = False
        self._newer_file = None
        self._set_tab_order()
        self.scroll_area.verticalScrollBar().setValue(0)
        self._refresh()

    # -- opening -----------------------------------------------------------------------

    def new_file(self) -> bool:
        """Show empty fields for a new file; return whether that was done.

        Unsaved changes are offered for saving first. The first save asks for the file.
        """
        if self._is_blocked or not self.maybe_save_changes():
            return False
        self._path = self._file_state = None
        self._show(empty_content(Path()))
        return True

    def open_dialog(self) -> bool:
        """Let the user choose a file and open it; return whether it was opened."""
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open the inputs of a simulation"),
            "" if self._path is None else str(self._path),
            ";;".join((self._file_filter(), self.tr("All files (*)"))),
        )
        return bool(chosen) and self.open_file(Path(chosen))

    def _file_filter(self) -> str:
        return self.tr("Input files (*{suffix})").format(suffix=_FILE_SUFFIX)

    def open_file(self, path: Path) -> bool:
        """Show the inputs of the file ``path``; return whether that was done.

        Unsaved changes are offered for saving first. A file with an error leaves the form as it
        was, and a message says what the reader found.
        """
        # Before the file is read: the user may save the changes to this very file.
        if self._is_blocked or not self.maybe_save_changes():
            return False
        # Read before the inputs: a change in between leads to a question too many, not to a loss.
        file_state = _state_of(_present_bytes(path))
        try:
            content = read_solidification_input_file(path)
        except SolidificationInputFileError as error:
            _log.warning("cannot open the inputs of a solidification run: %s", error)
            unchanged = self.tr("{name} was not opened. The inputs in the form did not change.")
            self._show_error(
                self.tr("Cannot open the inputs"),
                f"{unchanged.format(name=path.name)}\n\n{self._english_text(error.message)}",
            )
            return False
        self._path = path
        self._file_state = file_state
        self._show(content)
        self.opened.emit()
        return True

    def follow_file(self) -> None:
        """Show what the file has now, if another program changed it, or say that it cannot be read.

        The inputs count as unsaved when it cannot be read. Unsaved changes stay as they are: the
        next save asks about them.
        """
        self._look_again()
        if self._path is None or self.is_modified:
            return
        # Before the inputs, as in open_file(): a change in between is then found the next time.
        file_state = _state_of(_present_bytes(self._path))
        if file_state == self._file_state:
            self._set_newer_file(None)
            return
        try:
            content = read_solidification_input_file(self._path)
        except SolidificationInputFileError as error:
            self._set_newer_file(_NewerFile(error.message))
            return
        self._take(content, file_state)

    def _on_focus_window_changed(self, window: QWindow | None) -> None:
        if window is not None:
            self._look_again()

    def _look_again(self) -> None:
        """End the state in which the file has not got the inputs, if it has them again.

        Other inputs do not end it, and are not shown: those of the form may be in no other place.
        After a save that wrote nothing, only the content from before ends it.
        """
        if self._path is None or not self._changed_outside:
            return
        present = _present_bytes(self._path)
        file_state = _state_of(present)
        newer_file = None
        if file_state != self._file_state:
            if self._newer_file is None:
                return  # found by a save, which has told the user
            try:
                content = read_solidification_input_file(self._path)
            except SolidificationInputFileError as error:
                newer_file = _NewerFile(error.message)
            else:
                if not isinstance(present, bytes):
                    return  # it came back just now: the next look knows its content
                if content == self._saved_content:  # with another comment or layout
                    self._file_state = file_state
                else:
                    newer_file = _NewerFile(None)
        if newer_file is None:
            self._changed_outside = False
        self._newer_file = newer_file
        self._refresh()

    def show_used(self, used: SolidificationInputFile, sha256: str) -> None:
        """Show the inputs that a calculation has read, and say so if the file is a newer one.

        The inputs count as unsaved when the file cannot be read now. Unsaved changes stay as they
        are: the next save asks about them.

        Args:
            used: the inputs, read from the file of the form, also through another path.
            sha256: the hash of the content that they were read from.
        """
        self._look_again()
        if self._path is None or self.is_modified:
            return
        present = _present_bytes(self._path)
        is_newer = _state_of(present) != sha256
        if self._file_state != sha256:
            if used.path != self._path:
                if isinstance(present, bytes) and not is_newer:
                    # The calculation has read this very content, so it has no error.
                    used = _content(self._path, tomllib.loads(present.decode("utf-8")))
                else:
                    used = _moved_to(used, self._path)
            self._take(used, sha256)
        self._set_newer_file(self._read_newer_file(self._path) if is_newer else None)

    def _take(self, content: SolidificationInputFile, file_state: str | None) -> None:
        """Show ``content`` of the file; the fields stay as they are when only a comment changed."""
        self._file_state = file_state
        if content == self._saved_content:
            self._set_newer_file(None)
        else:
            self._show(content)

    def _read_newer_file(self, path: Path) -> _NewerFile:
        try:
            read_solidification_input_file(path)
        except SolidificationInputFileError as error:
            return _NewerFile(error.message)
        return _NewerFile(None)

    def _set_newer_file(self, newer_file: _NewerFile | None) -> None:
        """Say what is known of the file; if it cannot be read, the inputs are unsaved."""
        if newer_file != self._newer_file:
            self._newer_file = newer_file
            self._changed_outside = newer_file is not None and newer_file.error is not None
            self._refresh()

    # -- saving ------------------------------------------------------------------------

    def save(self) -> bool:
        """Save to the file of the inputs, or ask for one; return whether that was done."""
        return self.save_as_dialog() if self._path is None else self.save_file(self._path)

    def save_as_dialog(self) -> bool:
        """Let the user choose a file and save the inputs to it; return whether that was done."""
        if not self._can_save():
            return False
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Save the inputs of a simulation"),
            self._first_place() if self._path is None else str(self._path),
            self._file_filter(),
        )
        if not chosen:
            return False
        path = Path(chosen)
        if _FILE_SUFFIX in (file_suffix(path).lower(), path.name.lower()):
            return self.save_file(path)
        # The dialog asked about the name without the suffix only.
        return self._save(path.with_name(path.name + _FILE_SUFFIX), ask_if_exists=True)

    def _first_place(self) -> str:
        """Where the dialog for the first save starts: the folder of the open project."""
        project = self.project_path()
        return "" if project is None else str(project.parent)

    def save_file(self, path: Path) -> bool:
        """Save the inputs to ``path``, replacing it; return whether that was done.

        The module docstring says when nothing is written and when the user is asked first.
        """
        return self._save(path, ask_if_exists=False)

    def _save(self, path: Path, *, ask_if_exists: bool) -> bool:
        """As :meth:`save_file`; with ``ask_if_exists`` every existing file needs a question."""
        if not self._can_save():
            return False
        content = self.form.content(path)
        try:
            text = _file_text(content)
            present = _present_bytes(path)
            while True:
                if self._is_refused(path):
                    return False
                losses = self._losses(path, present, text)
                if ask_if_exists and present is not None:
                    exists = self.tr("{name} already exists. Do you want to replace it?")
                    losses.insert(0, exists.format(name=path.name))
                if losses:
                    if self._path is not None and _is_same_file(path, self._path):
                        self._note_lost_file()  # first: the user may answer that nothing is written
                    answer = self._ask_about_losses(losses)
                    if answer is _Replace.OTHER_FILE:
                        return self.save_as_dialog()
                    if answer is _Replace.CANCEL:
                        return False
                # The file may have changed while the question was open.
                asked_about, present = present, _present_bytes(path)
                if present == asked_about:
                    break
            if self._is_refused(path):  # it may have become a link, with the same content
                return False
            if self._is_blocked:  # since the question was opened
                return False
            write_solidification_input_file(content)
        except SolidificationInputFileError as error:
            _log.warning("cannot save the inputs of a solidification run: %s", error)
            self._show_not_saved(path, self._english_text(error.message))
            return False
        self._path = path
        self._file_state = _state_of(text.encode("utf-8"))
        self.form.input_path = path
        self._saved_content = content
        self._saved_state = self.form.state()
        self._changed_outside = False
        self._newer_file = None
        self._refresh()
        self.saved.emit(path)
        return True

    def _can_save(self) -> bool:
        """Whether no field has a problem; if one has, say so and go to it.

        Never while the panel is blocked; :meth:`status_text` says so.
        """
        if self._is_blocked:
            return False
        problems = self.form.problems()
        if not problems:
            return True
        self._note_lost_file()
        first, reason = next(iter(problems.items()))
        self._show_error(
            self.tr("Cannot save the inputs"),
            "\n\n".join(
                (
                    self.tr("Nothing was saved."),
                    self._count_text(len(problems)),
                    f"{first.name}\n{reason}",
                )
            ),
        )
        self._go_to(first)
        return False

    def _go_to(self, entry: _Entry) -> None:
        entry.editor.setFocus()
        self._focus_timer.start()

    def _is_refused(self, path: Path) -> bool:
        """Whether a save to ``path`` could replace a project or a model; if so, say why."""
        project = self.project_path()
        error = None if project is None else _project_error(path, project)
        if error is not None:
            _log.warning("%s may be the file of the open project (%r)", path, error)
            self._show_not_saved(path, describe_error(error))
            return True
        if _leads_to_project_name(path):
            self._show_not_saved(
                path,
                self.tr(
                    "The name ends in .mrcast, the suffix of a project, or is a link to such a "
                    "file."
                ),
            )
            return True
        for row in self.form.bodies.rows:
            model = row.file.path
            if model is not None and _is_same_file(path, model):
                reason = self.tr("This file is the model of a body, which would be lost.")
                self._show_not_saved(path, f"{row.file.name}\n{reason}")
                self._go_to(row.file)
                return True
        return False

    def _losses(self, path: Path, present: bytes | _Unreadable | None, text: str) -> list[str]:
        """What the user loses when ``text`` replaces the content ``present`` of ``path``."""
        if present is None:
            return []
        if isinstance(present, _Unreadable):
            return [
                self.tr(
                    "{name} cannot be read, so changes by another program or comments in it may "
                    "be lost. The reason, in English: {reason}"
                ).format(name=path.name, reason=present)
            ]
        if present == text.encode("utf-8", "surrogatepass"):
            return []
        losses = []
        if (
            self._path is not None
            and _state_of(present) != self._file_state
            and _is_same_file(path, self._path)
        ):
            losses.append(
                self.tr(
                    "Another program changed {name} after it was opened or saved here. Saving "
                    "replaces those changes with the inputs in the form."
                ).format(name=path.name)
            )
        if _toml_comments(present.decode("utf-8", "replace")) - _toml_comments(text):
            losses.append(
                self.tr(
                    "{name} has comments. Saving writes only the inputs, so the comments and the "
                    "layout of the file will be lost."
                ).format(name=path.name)
            )
        return losses

    def _ask_about_losses(self, losses: Sequence[str]) -> _Replace:
        """Ask whether to replace the file although ``losses`` are lost; Cancel is the default."""
        consequence = self.tr("Cancel writes nothing and keeps the inputs in the form.")
        box = self._message_box(self.tr("Replace file"), "\n\n".join((*losses, consequence)))
        replace_button = box.addButton(self.tr("Replace"), QMessageBox.ButtonRole.AcceptRole)
        other_button = box.addButton(
            self.tr("Choose another file..."), QMessageBox.ButtonRole.ActionRole
        )
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setEscapeButton(cancel_button)
        box.setDefaultButton(cancel_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_button:
            return _Replace.YES
        return _Replace.OTHER_FILE if clicked is other_button else _Replace.CANCEL

    def maybe_save_changes(self) -> bool:
        """Offer to save unsaved changes; return whether the caller may go on.

        Inputs with a problem cannot be saved: then the question says so and offers only to discard
        the changes. ``False`` when the user cancels, or wants to save but nothing was saved, and
        without a question while the panel is blocked.
        """
        self._look_again()
        if not self.is_modified:
            return True
        if self._is_blocked:
            return False
        buttons = QMessageBox.StandardButton
        problems = self.form.problems()
        if problems:
            text = " ".join(
                (
                    self.tr("The inputs have unsaved changes. They cannot be saved as they are."),
                    self._count_text(len(problems)),
                    self.tr("Discard the changes?"),
                )
            )
            choices, default = buttons.Discard | buttons.Cancel, buttons.Cancel
        else:
            text = self.tr("The inputs have unsaved changes. Save them?")
            choices, default = buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save
        answer = QMessageBox.question(
            self, self.tr("Unsaved changes"), plain_box_text(text), choices, default
        )
        if answer == buttons.Save:
            return self.save()
        # A calculation may have begun while the question was open.
        return answer == buttons.Discard and not self._is_blocked

    def closeEvent(self, event: QCloseEvent) -> None:
        """Ask about unsaved changes; discarded ones are not there when the panel opens again."""
        if not self.maybe_save_changes():
            event.ignore()
            return
        if self.is_modified:
            self._show(self._saved_content)
        super().closeEvent(event)
        self.closed.emit()

    def _english_text(self, message: str) -> str:
        """``message`` of the reader or the writer, which is not translated, with a word on that."""
        return self.tr("The reason, in English: {message}").format(message=message)

    def _note_lost_file(self) -> None:
        """Count the inputs as unsaved if, and only if, the file of the form has not got them."""
        if self._path is not None:
            self._changed_outside = _state_of(_present_bytes(self._path)) != self._file_state
            if not self._changed_outside:
                self._newer_file = None
            self._refresh()

    def _show_not_saved(self, path: Path, reason: str) -> None:
        self._note_lost_file()  # first: the message then stands beside "Unsaved changes"
        problem = self.tr("{name} was not saved.").format(name=path.name)
        self._show_error(self.tr("Cannot save the inputs"), f"{problem}\n\n{reason}")

    def _show_error(self, title: str, text: str) -> None:
        self._message_box(title, text).exec()

    def _message_box(self, title: str, text: str) -> QMessageBox:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        # A file name or a source key may contain "<": never read it as rich text.
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(title)
        box.setText(text)
        return box

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Inputs of the solidification simulation"))
        self.scroll_area.setAccessibleName(self.windowTitle())
        self.note_label.setText(
            self.tr(
                "Not stored in the project: the inputs are a file of their own, with SI units. No "
                "physical value has a default. A temperature or a coefficient without a source key "
                "is accepted, but the run warns about it."
            )
        )
        self.open_button.setText(self.tr("Open..."))
        self.save_button.setText(self.tr("Save"))
        self.save_as_button.setText(self.tr("Save as..."))
        self.form.retranslate_ui()
        self._refresh()

    def file_text(self) -> str:
        """Return the file of the inputs and whether something is not saved."""
        if self._path is None:
            name = self.tr("File: none yet")
        else:
            name = self.tr("File: {name}").format(name=self._path.name)
        return "\n".join((name, self.tr("Unsaved changes"))) if self.is_modified else name

    def status_text(self) -> str:
        """Return what keeps the inputs from being saved, after a word on a newer file."""
        return "\n".join(text for text in (self._newer_file_text(), self._save_text()) if text)

    def _newer_file_text(self) -> str:
        """Say that the form does not show what the file has now; empty if it does."""
        if self._newer_file is None or self._path is None:
            return ""
        if self._newer_file.error is None:
            text = self.tr("Another program changed {name} after it was read here.").format(
                name=self._path.name
            )
        else:
            text = self.tr(
                "Another program changed {name}, and the file cannot be read now. The reason, in "
                "English: {reason}"
            ).format(name=self._path.name, reason=self._newer_file.error)
        if self.form.state() != self._saved_state:
            return text
        return "\n".join((text, self.tr("The form shows the inputs from before that change.")))

    def _save_text(self) -> str:
        """Return what keeps the inputs from being saved: a calculation, or values.

        The calculation can be an estimate, during which no simulation runs.
        """
        if self._is_blocked:
            return self.tr(
                "A calculation is running. Until it has finished, the inputs cannot be changed, "
                "and this window does not close with unsaved changes."
            )
        count = len(self.form.problems())
        return self._count_text(count) if count else self.tr("The inputs can be saved.")

    def _count_text(self, count: int) -> str:
        return self.tr(
            "Values that are missing or wrong: {count}. Each one is named below its field."
        ).format(count=count)
