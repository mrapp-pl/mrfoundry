"""The button "Save" of the results window: a picture of the 3D view, or an animation of the run.

:class:`ViewSaver` owns the button and its menu. :mod:`mrfoundry.app.view_pictures` makes the
pictures, from a copy of the 3D view.

**Animation.** :class:`AnimationDialog` asks for the frames and the speed, and says how many frames
the file gets, which times they show and how long it plays. Then the frames are made one by one
from a timer, in the thread of the window, because Qt and VTK draw only there. Between two frames
the window handles its events, so it stays usable; a :class:`QProgressDialog` that blocks nothing
shows the progress and has the button to cancel. The file is written in one go at the end, through
a temporary file (:func:`~mrfoundry.app.report_export.write_report_bytes`). Until then nothing is on
the disk, so a cancel or an error leaves nothing behind and an old file as it was.

What is saved is what the window showed when the work began. Closing the window cancels it.
"""

from __future__ import annotations

import errno
import logging
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.error_texts import (
    describe_error,
    log_error,
    plain_box_text,
    technical_detail,
)
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.report_export import write_report_bytes
from mrfoundry.app.time_series_view import TimeSeriesView
from mrfoundry.app.view_pictures import (
    MAX_FRAMES_PER_SECOND,
    GifWriter,
    OutputIsProjectError,
    OutputIsResultsFileError,
    ViewCopy,
    check_output,
    chosen_frames,
    frame_delays_cs,
    png_bytes,
    steps_are_equal,
)

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["AnimationDialog", "ShownView", "ViewSaver"]

_log = logging.getLogger(__name__)

_PNG_SUFFIX: Final = ".png"
_GIF_SUFFIX: Final = ".gif"
_DIALOG_WIDTH_PX: Final = 420
_CS_PER_S: Final = 100
_OUT_OF_SPACE: Final = (errno.ENOSPC, errno.EDQUOT)


class AnimationDialog(QDialog):
    """Asks which frames of ``player`` an animation gets, and how fast it plays them."""

    def __init__(self, player: TimeSeriesView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("animationDialog")
        self._player = player
        source = player.source
        self._times_s = [source.frame_time_s(index) for index in range(source.frame_count)]

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.every_label = QLabel(self)
        self.every_spin = QSpinBox(self)
        # The largest step still leaves two frames.
        self.every_spin.setRange(1, max(1, source.frame_count - 1))
        self.every_label.setBuddy(self.every_spin)
        form.addRow(self.every_label, self.every_spin)
        self.speed_label = QLabel(self)
        self.speed_spin = QSpinBox(self)
        self.speed_spin.setRange(1, MAX_FRAMES_PER_SECOND)
        self.speed_spin.setValue(player.frames_per_second)
        self.speed_label.setBuddy(self.speed_spin)
        form.addRow(self.speed_label, self.speed_spin)
        self.summary_label = QLabel(self)
        self.steps_label = QLabel(self)
        for label in (self.summary_label, self.steps_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.save_button = self.buttons.addButton("", QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.every_spin.valueChanged.connect(self._update_texts)
        self.speed_spin.valueChanged.connect(self._update_texts)
        self.retranslate_ui()
        self.resize(_DIALOG_WIDTH_PX, self.sizeHint().height())

    @property
    def frames(self) -> range:
        """The chosen frames."""
        return chosen_frames(len(self._times_s), self.every_spin.value())

    @property
    def delays_cs(self) -> list[int]:
        """How long each of them is shown, in 1/100 s."""
        return frame_delays_cs(len(self.frames), self.speed_spin.value())

    def summary_text(self) -> str:
        """How many frames the file gets, what they show and how long it plays."""
        frames, number = self.frames, self._player.number
        return self.tr(
            "Frames in the file: {count}, from t = {first} s to t = {last} s.\n"
            "One pass plays {duration} s, then it starts again."
        ).format(
            count=len(frames),
            first=self._player.frame_time_text(frames[0]),
            last=self._player.frame_time_text(frames[-1]),
            duration=number(sum(self.delays_cs) / _CS_PER_S),
        )

    def steps_text(self) -> str:
        """That the frames are not equal steps of time; empty if they are."""
        times_s = [self._times_s[index] for index in self.frames]
        if steps_are_equal(times_s):
            return ""
        return self.tr(
            "The frames are not equal steps of time, so the animation does not run evenly through "
            "the time of the simulation. Each frame shows its own time."
        )

    def _update_texts(self, _value: int = 0) -> None:
        self.summary_label.setText(self.summary_text())
        steps = self.steps_text()
        self.steps_label.setText(steps)
        self.steps_label.setVisible(bool(steps))

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        self.setWindowTitle(self.tr("Save animation"))
        self.every_label.setText(self.tr("&Every n-th frame, n ="))
        self.every_spin.setToolTip(self.tr("1 takes every frame, 2 every second one"))
        self.speed_label.setText(self.tr("&Speed in frames/s:"))
        self.save_button.setText(self.tr("Choose &file..."))
        self._update_texts()


@dataclass(frozen=True)
class ShownView:
    """What can be saved now.

    Attributes:
        player: what is played in the 3D view.
        plotter: the 3D view.
        results: the open results file.
        quantity: the name of the quantity for a file name.
        notes: what every picture says below the 3D view.
        add_markers: draws the markers of the 3D view in another one.
    """

    player: TimeSeriesView
    plotter: QtInteractor
    results: Path
    quantity: str
    notes: tuple[str, ...]
    add_markers: Callable[[QtInteractor], None]


@dataclass
class _Animation:
    """An animation that is being made."""

    output: Path
    copy: ViewCopy
    frames: range
    delays_cs: list[int]
    progress: QProgressDialog
    writer: GifWriter = field(default_factory=GifWriter)
    done: int = 0


class ViewSaver(QObject):
    """The button and its two entries, for the window ``parent``.

    ``shown`` gives what the window shows, or ``None`` without a result. ``blocked`` gives the
    reason why nothing can be saved, such as no 3D view; it is empty when something can. Call
    :meth:`update_state` when one of them has changed.
    """

    def __init__(
        self,
        parent: QWidget,
        shown: Callable[[], ShownView | None],
        blocked: Callable[[], str],
    ) -> None:
        super().__init__(parent)
        self._window = parent
        self._shown = shown
        self._blocked = blocked
        self._animation: _Animation | None = None
        self.box: QMessageBox | None = None
        """Says how the last save ended, until the user closes it."""
        self.dialog: AnimationDialog | None = None
        self.button = QPushButton(parent)
        self.button.setAutoDefault(False)
        self.menu = QMenu(self.button)
        self.menu.setToolTipsVisible(True)  # they say why an entry is disabled
        self.picture_action = QAction(self)
        self.picture_action.triggered.connect(self.choose_picture)
        self.animation_action = QAction(self)
        self.animation_action.triggered.connect(self.choose_animation)
        self.menu.addActions([self.picture_action, self.animation_action])
        self.button.setMenu(self.menu)
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._make_frame)
        self.retranslate_ui()

    @property
    def is_making(self) -> bool:
        """Whether an animation is being made."""
        return self._animation is not None

    @property
    def progress(self) -> QProgressDialog | None:
        """The window with the progress of the animation that is being made."""
        return None if self._animation is None else self._animation.progress

    # -- the entries -------------------------------------------------------------------

    def _no_picture_reason(self) -> str:
        if self._blocked():
            return self._blocked()
        return "" if self._shown() is not None else self.tr("No results file is open.")

    def _no_animation_reason(self) -> str:
        shown = self._shown()
        if self._blocked() or shown is None:
            return self._no_picture_reason()
        if self.is_making:
            return self.tr("An animation is being made.")
        if shown.player.is_still:
            return self.tr("This is one picture for the whole run. It has no frames to animate.")
        if shown.player.source.frame_count < 2:
            return self.tr(
                "The file has only one frame. To get more, add output_times_s to the input file "
                "and run the simulation again."
            )
        return ""

    def update_state(self) -> None:
        """Enable what can be saved now; an entry that cannot says why."""
        for action, reason in (
            (self.picture_action, self._no_picture_reason()),
            (self.animation_action, self._no_animation_reason()),
        ):
            action.setEnabled(not reason)
            action.setToolTip(reason)
        # The menu opens also when both are disabled, so that it can say why.
        self.button.setToolTip(self._no_picture_reason())

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        self.button.setText(self.tr("Sa&ve"))
        self.picture_action.setText(self.tr("Save &picture..."))
        self.animation_action.setText(self.tr("Save &animation..."))
        if self._animation is not None:
            self._update_progress(self._animation)
        self.update_state()

    # -- messages ----------------------------------------------------------------------

    def _say(self, icon: QMessageBox.Icon, text: str, detail: str = "") -> None:
        """Tell how a save has ended, in a box that blocks nothing.

        Not in the window itself: a further line there would make the 3D view lower. A message that
        is still open stays in the new box: an animation can fail while a picture is saved.
        """
        if self.box is not None:
            text = f"{self.box.text()}\n{text}"
            detail = "\n".join(part for part in (self.box.detailedText(), detail) if part)
            if self.box.icon() == QMessageBox.Icon.Warning:
                icon = QMessageBox.Icon.Warning
        self._close_box()
        title = QCoreApplication.translate("SolidificationResultsWindow", "Solidification results")
        box = QMessageBox(icon, title, text, QMessageBox.StandardButton.Ok, self._window)
        box.setTextFormat(Qt.TextFormat.PlainText)  # a file name can look like markup
        box.setDetailedText(detail)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.finished.connect(self._close_box)
        self.box = box
        box.show()

    def _close_box(self, _result: int = 0) -> None:
        box, self.box = self.box, None
        if box is not None:
            box.close()
            box.deleteLater()

    def _close_read_box(self) -> None:
        """Close the box before another save, unless it says that one has failed."""
        if self.box is not None and self.box.icon() != QMessageBox.Icon.Warning:
            self._close_box()

    def _say_saved(self, output: Path) -> None:
        text = self.tr("{file} was saved.").format(file=output.name)
        self._say(QMessageBox.Icon.Information, text)

    def _say_failed(self, output: Path, error: Exception) -> None:
        log_error(_log, f"Picture {output.name} not saved", error)
        text = self.tr("{file} was not saved. {reason}").format(
            file=output.name, reason=self._reason(error)
        )
        self._say(QMessageBox.Icon.Warning, text, technical_detail(error))

    def _reason(self, error: Exception) -> str:
        """Why nothing was saved, without the English text of ``error``."""
        if isinstance(error, OutputIsResultsFileError):
            return self.tr("It would replace the open results file. Choose another name.")
        if isinstance(error, OutputIsProjectError):
            return self.tr("This is the name of a project. Choose another name.")
        if isinstance(error, MemoryError):
            return self.tr("There is not enough memory. Close other programs or take fewer frames.")
        if isinstance(error, FileNotFoundError):
            return self.tr("The folder was not found. Choose another one.")
        if isinstance(error, IsADirectoryError):
            return self.tr("A folder has this name. Choose another name.")
        if isinstance(error, OSError) and error.errno in _OUT_OF_SPACE:
            return self.tr("There is not enough free disk space.")
        return describe_error(error)

    # -- saving ------------------------------------------------------------------------

    @staticmethod
    def _suggested(shown: ShownView, suffix: str) -> Path:
        results = shown.results
        return results.with_name(f"{file_stem(results)}_{shown.quantity}{suffix}")

    def _ask_output(self, shown: ShownView, title: str, file_type: str, suffix: str) -> Path | None:
        """Ask for the file to write; ``None`` when canceled or when it must not be written.

        The system dialog does not ask about a file that exists, because the suffix is added later.
        """
        name, _filter = QFileDialog.getSaveFileName(
            self._window,
            title,
            str(self._suggested(shown, suffix)),
            file_type,
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not name:
            return None
        output = Path(name)
        if file_suffix(output).lower() != suffix:
            output = output.with_name(output.name + suffix)
        try:
            check_output(output, shown.results)
            exists = path_exists(output)
        except (OSError, ValueError) as error:
            self._say_failed(output, error)
            return None
        return output if not exists or self._may_replace(output) else None

    def _may_replace(self, output: Path) -> bool:
        answer = QMessageBox.question(
            self._window,
            self.tr("Replace file"),
            plain_box_text(
                self.tr("{name} already exists. Do you want to replace it?").format(
                    name=output.name
                )
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _write(self, output: Path, content: bytes) -> None:
        """Write the file, unless it would replace the results file that is open by now."""
        shown = self._shown()
        check_output(output, None if shown is None else shown.results)
        write_report_bytes(output, content, error_prefix="")

    @staticmethod
    def _copy(shown: ShownView) -> ViewCopy:
        return ViewCopy(shown.player, shown.plotter, shown.notes, shown.add_markers)

    def choose_picture(self) -> None:
        """Ask for a PNG file and write the 3D view to it, as it is when this is called."""
        shown = self._shown()
        if shown is None or self._no_picture_reason():
            return
        self._close_read_box()
        try:
            # Before the question: the frames can be playing on behind it.
            with closing(self._copy(shown)) as copy:
                content = png_bytes(copy.picture(shown.player.frame_index))
        except Exception as error:  # whatever fails, the window must say so and go on
            self._say_failed(self._suggested(shown, _PNG_SUFFIX), error)
            return
        output = self._ask_output(
            shown, self.tr("Save picture"), self.tr("PNG pictures (*.png)"), _PNG_SUFFIX
        )
        if output is None:
            return
        try:
            self._write(output, content)
        except Exception as error:
            self._say_failed(output, error)
        else:
            self._say_saved(output)

    def choose_animation(self) -> None:
        """Ask for the frames and the speed, then for a GIF file, and begin to make it."""
        shown = self._shown()
        if shown is None or self._no_animation_reason() or self.dialog is not None:
            return
        self._close_read_box()
        dialog = AnimationDialog(shown.player, self._window)
        dialog.finished.connect(self._on_dialog_finished)
        self.dialog = dialog
        dialog.open()

    def _on_dialog_finished(self, result: int) -> None:
        dialog, self.dialog = self.dialog, None
        if dialog is None:
            return
        frames, delays_cs = dialog.frames, dialog.delays_cs
        dialog.deleteLater()
        shown = self._shown()
        if result != QDialog.DialogCode.Accepted or shown is None:
            return
        output = self._ask_output(
            shown, self.tr("Save animation"), self.tr("GIF animations (*.gif)"), _GIF_SUFFIX
        )
        if output is not None and self._shown() is not None:
            self.make_animation(shown, output, frames, delays_cs)

    def make_animation(
        self, shown: ShownView, output: Path, frames: range, delays_cs: list[int]
    ) -> None:
        """Begin to make an animation of ``frames``; :attr:`is_making` tells when it has ended."""
        if self.is_making:
            return
        try:
            copy = self._copy(shown)
        except Exception as error:  # whatever fails, the window must say so and go on
            self._say_failed(output, error)
            return
        progress = QProgressDialog(self._window)
        progress.setObjectName("animationProgress")
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setMinimumDuration(0)
        progress.setRange(0, len(frames))
        self._animation = _Animation(output, copy, frames, delays_cs, progress)
        self._update_progress(self._animation)
        progress.canceled.connect(self.cancel)
        progress.show()
        self._timer.start()
        self.update_state()

    def _update_progress(self, animation: _Animation) -> None:
        progress = animation.progress
        progress.setWindowTitle(self.tr("Save animation"))
        progress.setCancelButtonText(self.tr("Cancel"))
        progress.setLabelText(
            self.tr("{file}: {done} of {count} frames are made.").format(
                file=animation.output.name, done=animation.done, count=len(animation.frames)
            )
        )
        progress.setValue(animation.done)

    def _make_frame(self) -> None:
        animation = self._animation
        if animation is None:
            return
        try:
            index = animation.done
            picture = animation.copy.picture(animation.frames[index])
            animation.writer.add(picture, animation.delays_cs[index])
            animation.done += 1
            if animation.done == len(animation.frames):
                self._write(animation.output, animation.writer.finished())
        except Exception as error:  # whatever fails, the window must say so and go on
            self._end_animation()
            self._say_failed(animation.output, error)
            return
        if animation.done < len(animation.frames):
            self._update_progress(animation)
            return
        self._end_animation()
        self._say_saved(animation.output)

    def _end_animation(self) -> None:
        animation, self._animation = self._animation, None
        self._timer.stop()
        if animation is None:
            return
        animation.copy.close()
        animation.progress.canceled.disconnect(self.cancel)
        animation.progress.close()
        animation.progress.deleteLater()
        self.update_state()

    def cancel(self) -> None:
        """Stop making the animation; no file is written."""
        self._end_animation()

    def close(self) -> None:
        """Cancel what is going on, because the window closes."""
        if self.dialog is not None:
            self.dialog.reject()
        self._end_animation()
        self._close_box()
