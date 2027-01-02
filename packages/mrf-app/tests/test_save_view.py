"""Saving the 3D view of a simulation as a picture, and its frames as an animation.

Every field is invented. The files are read back with Pillow, not with the code under test.
"""

from __future__ import annotations

import errno
import io
import os
import sys
import time
from collections.abc import Callable, Iterator
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import pyvista as pv
from numpy.typing import NDArray
from PIL import Image

from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.last_places import BodyLastPlace
from mrfoundry.app.solidification_series import (
    SOLIDIFICATION_TIME,
    TEMPERATURE,
    FieldSeries,
    SolidificationPlayback,
)
from mrfoundry.app.view_pictures import (
    MAX_FRAMES_PER_SECOND,
    GifWriter,
    OutputIsProjectError,
    OutputIsResultsFileError,
    check_output,
    chosen_frames,
    frame_delays_cs,
    gif_palette,
    png_bytes,
    steps_are_equal,
)
from mrfoundry.mesh import VoxelGrid

if TYPE_CHECKING:
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

pytestmark = pytest.mark.gui

_needs_opengl = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)
_TIMEOUT_S = 60.0
_ZERO_CELSIUS_K = 273.15
_EVEN = (0.0, 10.0, 20.0, 30.0, 40.0)
_UNEVEN = (0.5, 1.5, 4.0, 4.25, 30.0)
_RESULTS = b"the results file, which nothing may change"


def _playback(times_s: tuple[float, ...] = _UNEVEN, *, gaps: bool = False) -> Any:
    """A block whose temperature is the same everywhere outside and higher inside."""
    mask = np.ones((6, 5, 4), dtype=bool)
    grid = VoxelGrid(mask, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01))
    frames = []
    for index in range(len(times_s)):
        values = np.full(mask.shape, 900.0 - 100.0 * index + _ZERO_CELSIUS_K)
        values[1:-1, 1:-1, 1:-1] += 50.0
        frames.append(values)
    solid_at = np.linspace(1.0, 20.0, mask.size).reshape(mask.shape)
    if gaps:
        solid_at[2:4] = np.nan
    return SolidificationPlayback(
        temperature=FieldSeries(TEMPERATURE, "K", grid, times_s, tuple(frames)),
        solid_fraction=None,
        solidification_time=FieldSeries(
            SOLIDIFICATION_TIME, "s", grid, (times_s[-1],), (solid_at,)
        ),
        last_places=(BodyLastPlace("casting", None, 20.0, (3, 2, 2), 1),),
        thermocouples=(),
        end_time_s=times_s[-1],
        stopped=False,
        unfinished=gaps,
        warnings=(),
        has_workflow_record=True,
        older_solver=False,
    )


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def results(tmp_path: Path) -> Path:
    path = tmp_path / "run.h5"
    path.write_bytes(_RESULTS)
    return path


@pytest.fixture
def open_window(
    qapp: QApplication,
    switcher: LanguageSwitcher,
    results: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[Callable[..., SolidificationResultsWindow]]:
    """Opens a window that shows a playback as if it had been read from ``results``."""
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    windows: list[SolidificationResultsWindow] = []

    def make(playback: Any = None, *, view_3d: bool = True) -> SolidificationResultsWindow:
        shown = _playback() if playback is None else playback
        monkeypatch.setattr(
            "mrfoundry.app.solidification_results_window.load_playback", lambda _path: shown
        )
        window = SolidificationResultsWindow(
            view_3d=view_3d, decimal_point=lambda: language_decimal_point(switcher.language)
        )
        windows.append(window)
        window.show()
        assert window.open_file(results)
        _wait(qapp, lambda: not window.is_busy)
        assert window.player is not None
        return window

    yield make
    for window in windows:
        dispose_window(qapp, window)


def _wait(qapp: QApplication, done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _TIMEOUT_S
    while not done():
        assert time.monotonic() < deadline
        qapp.processEvents()
        time.sleep(0.001)


def _choose(monkeypatch: pytest.MonkeyPatch, path: Path | None) -> list[str]:
    """Answer the next file dialogs with ``path``; return the names that they suggest."""
    from PySide6.QtWidgets import QFileDialog

    suggested: list[str] = []

    def answer(_parent: object, _title: str, start: str, *_rest: object, **_options: object) -> Any:
        suggested.append(Path(start).name)
        return ("" if path is None else str(path), "")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(answer))
    return suggested


def _start(
    window: SolidificationResultsWindow, *, every: int = 1, frames_per_second: int = 5
) -> None:
    """Begin an animation through its dialog; a file must have been chosen."""
    window.saver.animation_action.trigger()
    dialog = window.saver.dialog
    assert dialog is not None
    dialog.every_spin.setValue(every)
    dialog.speed_spin.setValue(frames_per_second)
    dialog.save_button.click()


def _pixels(image: Image.Image) -> NDArray[np.int64]:
    return np.asarray(image.convert("RGB"), dtype=np.int64)


def _frames(path: Path) -> tuple[list[NDArray[np.int64]], list[int]]:
    """The frames of a GIF and how long each is shown, in ms."""
    frames, durations = [], []
    with Image.open(path) as image:
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            frames.append(_pixels(image))
            durations.append(int(image.info["duration"]))
    return frames, durations


def _box_text(window: SolidificationResultsWindow) -> str:
    assert window.saver.box is not None
    return window.saver.box.text()


def _color(value: float, low: float, high: float) -> NDArray[np.int64]:
    """The color of ``value`` on the scale of the color bar."""
    table = pv.LookupTable("viridis", scalar_range=(low, high)).values
    index = min(255, int((value - low) / (high - low) * 256))
    return np.asarray(table[index, :3], dtype=np.int64)


def _has_color(pixels: NDArray[np.int64], color: NDArray[np.int64], within: int) -> bool:
    return bool((np.abs(pixels - color).max(axis=2) <= within).sum() > 200)


# -- the frames of an animation ------------------------------------------------------------


def test_the_chosen_frames_start_at_the_first() -> None:
    assert list(chosen_frames(5, 1)) == [0, 1, 2, 3, 4]
    assert list(chosen_frames(5, 2)) == [0, 2, 4]
    assert list(chosen_frames(5, 3)) == [0, 3]
    with pytest.raises(ValueError, match="positive"):
        chosen_frames(5, 0)


@pytest.mark.parametrize("frames_per_second", [1, 3, 5, 7, 30, MAX_FRAMES_PER_SECOND])
def test_the_delays_add_up_to_the_right_length(frames_per_second: int) -> None:
    delays = frame_delays_cs(frames_per_second * 4, frames_per_second)
    assert sum(delays) == 400
    assert max(delays) - min(delays) <= 1
    assert min(delays) >= 2


@pytest.mark.parametrize("frames_per_second", [0, MAX_FRAMES_PER_SECOND + 1])
def test_a_speed_that_a_gif_cannot_have_is_refused(frames_per_second: int) -> None:
    with pytest.raises(ValueError, match="frames_per_second"):
        frame_delays_cs(3, frames_per_second)


def test_equal_steps_may_be_rounded() -> None:
    assert steps_are_equal([0.1 * index for index in range(50)])
    assert steps_are_equal([1.0, 5.0])
    assert steps_are_equal([1.0])
    assert not steps_are_equal(_UNEVEN)
    assert not steps_are_equal([0.0, 10.0, 20.0, 29.9])


# -- the file ------------------------------------------------------------------------------


def test_a_picture_never_replaces_the_results_file_or_a_project(tmp_path: Path) -> None:
    results = tmp_path / "run.h5"
    results.write_bytes(_RESULTS)
    linked = tmp_path / "linked.png"
    os.link(results, linked)
    for output in (results, tmp_path / "." / "run.h5", linked):
        with pytest.raises(OutputIsResultsFileError):
            check_output(output, results)
    with pytest.raises(OutputIsProjectError):
        check_output(tmp_path / "part.MRCAST", results)
    check_output(tmp_path / "other.png", results)
    check_output(tmp_path / "other.png", None)


def _image(pixels: NDArray[np.uint8]) -> QImage:
    from PySide6.QtGui import QImage

    data = np.ascontiguousarray(pixels)
    height, width = data.shape[:2]
    return QImage(data.data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()


def _palette_frames() -> list[NDArray[np.uint8]]:
    """Frames in colors of the table: noise, one small change, no change, all changed."""
    table = gif_palette()
    noise = np.random.default_rng(1).integers(0, 200, size=(37, 53))
    changed = noise.copy()
    changed[5:9, 7:12] = (changed[5:9, 7:12] + 1) % 200
    return [table[indices] for indices in (noise, changed, changed, noise[::-1])]


def test_a_gif_has_the_pixels_times_and_order_of_its_frames(tmp_path: Path) -> None:
    frames, writer = _palette_frames(), GifWriter()
    for frame, delay_cs in zip(frames, (20, 3, 100, 7), strict=True):
        writer.add(_image(frame), delay_cs)
    path = tmp_path / "animation.gif"
    path.write_bytes(writer.finished())
    shown, durations = _frames(path)
    assert durations == [200, 30, 1000, 70]
    assert len(shown) == len(frames)
    for one, other in zip(shown, frames, strict=True):
        np.testing.assert_array_equal(one, other)
    with Image.open(path) as image:
        assert image.info["loop"] == 0  # again and again


def test_a_small_change_takes_little_room() -> None:
    sizes = []
    for frames in (_palette_frames()[:1], _palette_frames()[:2]):
        writer = GifWriter()
        for frame in frames:
            writer.add(_image(frame), 10)
        sizes.append(len(writer.finished()))
    assert sizes[1] - sizes[0] < 100


def test_every_frame_of_a_gif_has_one_size() -> None:
    writer = GifWriter()
    with pytest.raises(ValueError, match="needs a frame"):
        writer.finished()
    writer.add(_image(np.zeros((4, 6, 3), dtype=np.uint8)), 10)
    with pytest.raises(ValueError, match="a frame of"):
        writer.add(_image(np.zeros((6, 4, 3), dtype=np.uint8)), 10)


def test_the_colors_of_the_bar_are_nearly_exact_in_a_gif() -> None:
    bar = np.asarray(pv.LookupTable("viridis").values[:, :3], dtype=np.uint8)
    writer = GifWriter()
    writer.add(_image(np.repeat(bar[None], 4, axis=0)), 10)
    with Image.open(io.BytesIO(writer.finished())) as image:
        assert np.abs(_pixels(image)[0] - bar).max() <= 4


def test_a_png_keeps_every_color(qapp: QApplication) -> None:
    pixels = np.random.default_rng(2).integers(0, 256, size=(9, 14, 3), dtype=np.uint8)
    with Image.open(io.BytesIO(png_bytes(_image(pixels)))) as image:
        np.testing.assert_array_equal(_pixels(image), pixels)


# -- a picture -----------------------------------------------------------------------------


@_needs_opengl
def test_a_picture_shows_the_frame_with_and_without_a_section(
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.time_series_view import Section

    window = open_window()
    player, plotter = window.player, window.plotter
    assert player is not None
    assert plotter is not None
    player.set_frame(1)
    inside = _color(850.0, 500.0, 950.0)
    whole = tmp_path / "whole.png"
    suggested = _choose(monkeypatch, whole)
    window.saver.picture_action.trigger()
    assert suggested == ["run_temperature.png"]
    assert _box_text(window) == "whole.png was saved."
    pixels = _pixels(Image.open(whole))
    assert pixels.shape[1] == plotter.width()
    assert pixels.shape[0] > plotter.height()  # the caption is below the view
    caption = pixels[plotter.height() :]
    assert (caption.sum(axis=2) < 200).sum() > 200  # dark letters
    assert not _has_color(pixels, inside, 2)

    player.set_section(Section(1, 2))
    _choose(monkeypatch, tmp_path / "section.PNG")
    window.saver.picture_action.trigger()
    cut = _pixels(Image.open(tmp_path / "section.PNG"))
    assert cut.shape == pixels.shape
    assert _has_color(cut, inside, 2)  # without shading it is exactly that of the bar


@_needs_opengl
def test_a_picture_has_the_markers_only_while_they_are_shown(
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    window = open_window()
    pictures = []
    for name, shown in (("with.png", True), ("without.png", False)):
        window.places_page.markers_check.setChecked(shown)
        _choose(monkeypatch, tmp_path / name)
        window.saver.picture_action.trigger()
        pictures.append(_pixels(Image.open(tmp_path / name)))
    different = (pictures[0] != pictures[1]).any(axis=2)
    assert 50 < different.sum() < 2000


@_needs_opengl
def test_the_caption_has_the_language_of_the_window(
    open_window: Callable[..., SolidificationResultsWindow], switcher: LanguageSwitcher
) -> None:
    window = open_window()
    player = window.player
    assert player is not None
    assert player.picture_title(3) == "Temperature [°C], t = 4.25 s"
    shown = window._shown_view()
    assert shown is not None
    assert shown.notes == ("Simulation of the heat flow, not compared with measured castings.",)
    switcher.set_language("pl")
    assert player.picture_title(3) == "Temperatura [°C], t = 4,25 s"
    shown = window._shown_view()
    assert shown is not None
    assert shown.notes == ("Symulacja przepływu ciepła, nieporównana z pomiarami na odlewach.",)


@_needs_opengl
def test_the_solidification_time_is_a_picture_but_no_animation(
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    window = open_window(_playback(gaps=True))
    assert window.saver.animation_action.isEnabled()
    window.quantity_combo.setCurrentIndex(window.quantity_combo.findData(SOLIDIFICATION_TIME))
    action = window.saver.animation_action
    assert not action.isEnabled()
    assert action.toolTip() == "This is one picture for the whole run. It has no frames to animate."
    window.saver.choose_animation()
    assert window.saver.dialog is None
    player, plotter = window.player, window.plotter
    assert player is not None
    assert plotter is not None
    assert player.picture_title(0) == "Solidification time [s]"
    assert player.gap_key() == ("#d62728", "Not solid at the end of the run")
    _choose(monkeypatch, tmp_path / "time.png")
    window.saver.picture_action.trigger()
    caption = _pixels(Image.open(tmp_path / "time.png"))[plotter.height() :]
    # The red of metal that was not solid is explained below the view.
    assert (np.abs(caption - (0xD6, 0x27, 0x28)).max(axis=2) == 0).sum() > 30
    window.quantity_combo.setCurrentIndex(0)
    assert action.isEnabled()


# -- an animation --------------------------------------------------------------------------


@_needs_opengl
@pytest.mark.parametrize(("every", "shown"), [(1, [0, 1, 2, 3, 4]), (2, [0, 2, 4]), (3, [0, 3])])
def test_an_animation_has_the_chosen_frames_in_order(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    every: int,
    shown: list[int],
) -> None:
    from mrfoundry.app.time_series_view import Section
    from mrfoundry.app.view_pictures import ViewCopy

    titles: list[str] = []
    draw = ViewCopy._draw_caption

    def record(self: ViewCopy, painter: Any, title: str, width_px: int) -> int:
        if painter is not None:
            titles.append(title)
        return draw(self, painter, title, width_px)

    monkeypatch.setattr(ViewCopy, "_draw_caption", record)
    window = open_window()
    assert window.player is not None
    window.player.set_section(Section(1, 2))
    path = tmp_path / "run.gif"
    suggested = _choose(monkeypatch, path)
    _start(window, every=every, frames_per_second=3)
    _wait(qapp, lambda: not window.saver.is_making)
    assert _box_text(window) == "run.gif was saved."
    assert suggested == ["run_temperature.gif"]
    frames, durations = _frames(path)
    assert len(frames) == len(shown)
    assert sum(durations) == pytest.approx(1000 * len(shown) / 3, abs=5)
    assert {frame.shape for frame in frames} == {frames[0].shape}
    for pixels, index in zip(frames, shown, strict=True):
        # The metal inside has this temperature in that frame and in no other.
        assert _has_color(pixels, _color(950.0 - 100.0 * index, 500.0, 950.0), 6)
    times = ("0.5", "1.5", "4", "4.25", "30")
    assert titles == [f"Temperature [°C], t = {times[index]} s" for index in shown]
    # The time below the view is another one in every frame.
    assert window.plotter is not None
    captions = [pixels[window.plotter.height() :] for pixels in frames]
    for one, other in pairwise(captions):
        assert (one != other).any()


@_needs_opengl
def test_the_dialog_says_how_many_frames_and_how_long(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    switcher: LanguageSwitcher,
) -> None:
    window = open_window()
    assert window.player is not None
    window.player.speed_combo.setCurrentIndex(1)  # 2 frames/s
    window.saver.animation_action.trigger()
    dialog = window.saver.dialog
    assert dialog is not None
    assert dialog.speed_spin.value() == 2
    assert dialog.summary_label.text() == (
        "Frames in the file: 5, from t = 0.5 s to t = 30 s.\n"
        "One pass plays 2.5 s, then it starts again."
    )
    assert dialog.steps_label.text().startswith("The frames are not equal steps of time")
    dialog.every_spin.setValue(3)
    assert "Frames in the file: 2, from t = 0.5 s to t = 4.25 s." in dialog.summary_label.text()
    assert dialog.steps_label.text() == ""  # one step is equal to itself
    switcher.set_language("pl")
    qapp.processEvents()
    assert "od t = 0,5 s do t = 4,25 s" in dialog.summary_label.text()
    dialog.reject()
    assert window.saver.dialog is None
    assert not window.saver.is_making


@_needs_opengl
def test_equal_steps_get_no_remark(
    open_window: Callable[..., SolidificationResultsWindow],
) -> None:
    window = open_window(_playback(_EVEN))
    window.saver.animation_action.trigger()
    assert window.saver.dialog is not None
    assert window.saver.dialog.steps_label.text() == ""
    window.saver.dialog.reject()


@_needs_opengl
def test_the_view_stays_as_it_is_and_can_be_used(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.time_series_view import Section

    window = open_window()
    player, plotter = window.player, window.plotter
    assert player is not None
    assert plotter is not None
    player.set_frame(2)
    player.set_section(Section(0, 3, outline=True))
    plotter.renderer.GetActiveCamera().Azimuth(25.0)
    qapp.processEvents()

    def state() -> tuple[object, ...]:
        camera = plotter.renderer.GetActiveCamera()
        pose = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp())
        return player.frame_index, player.section, pose, plotter.size().toTuple()

    before = state()
    _choose(monkeypatch, tmp_path / "one.png")
    window.saver.picture_action.trigger()
    _choose(monkeypatch, tmp_path / "one.gif")
    _start(window)
    while window.saver.is_making:
        qapp.processEvents()
        assert state() == before
    assert state() == before

    # What the user does meanwhile does not get into the animation.
    _choose(monkeypatch, tmp_path / "two.gif")
    _start(window)
    assert window.saver.is_making
    assert window.isEnabled()
    assert not window.saver.animation_action.isEnabled()
    player.set_frame(0)
    player.set_section(Section())
    plotter.renderer.GetActiveCamera().Azimuth(90.0)
    window.quantity_combo.setCurrentIndex(window.quantity_combo.findData(SOLIDIFICATION_TIME))
    window.resize(window.width() + 60, window.height() + 40)
    _wait(qapp, lambda: not window.saver.is_making)
    assert (tmp_path / "two.gif").read_bytes() == (tmp_path / "one.gif").read_bytes()


@_needs_opengl
@pytest.mark.parametrize("close", [False, True])
def test_a_cancel_in_the_middle_leaves_the_old_file(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    close: bool,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = open_window()
    path = tmp_path / "old.gif"
    path.write_bytes(b"old")
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_args: answers.pop(0)))
    _choose(monkeypatch, path)
    _start(window)
    assert not window.saver.is_making  # the answer was No
    _start(window)
    progress = window.saver.progress
    assert progress is not None
    assert not progress.isModal()
    _wait(qapp, lambda: progress.value() == 2)
    if close:
        window.close()
    else:
        progress.canceled.emit()
    assert not window.saver.is_making
    assert window.saver.progress is None
    for _ in range(5):
        qapp.processEvents()
    assert path.read_bytes() == b"old"
    assert sorted(file.name for file in tmp_path.iterdir()) == ["old.gif", "run.h5"]


@_needs_opengl
@pytest.mark.parametrize("name", ["old.gif", "old.png"])
def test_a_failed_write_leaves_the_old_file_and_says_why(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    name: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = open_window()
    path = tmp_path / name
    path.write_bytes(b"old")
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *_args: QMessageBox.StandardButton.Yes)
    )

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    _choose(monkeypatch, path)
    monkeypatch.setattr("mrfoundry.app.report_export.os.replace", full)
    if path.suffix == ".gif":
        _start(window)
        _wait(qapp, lambda: not window.saver.is_making)
    else:
        window.saver.picture_action.trigger()
    assert _box_text(window) == f"{name} was not saved. There is not enough free disk space."
    assert path.read_bytes() == b"old"
    assert sorted(file.name for file in tmp_path.iterdir()) == [name, "run.h5"]
    assert window.saver.animation_action.isEnabled()


@_needs_opengl
def test_a_failure_is_still_told_after_a_later_save(
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    window = open_window()

    def answer(*_args: object, **_options: object) -> Any:
        # The animation fails while the user chooses the name of a picture.
        window.saver._say_failed(tmp_path / "run.gif", OSError(errno.ENOSPC, "full"))
        return str(tmp_path / "one.png"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(answer))
    window.saver.picture_action.trigger()
    failed = "run.gif was not saved. There is not enough free disk space."
    assert _box_text(window) == f"{failed}\none.png was saved."
    assert window.saver.box is not None
    assert window.saver.box.icon() == QMessageBox.Icon.Warning
    _choose(monkeypatch, None)
    window.saver.picture_action.trigger()
    assert failed in _box_text(window)  # until the user closes it
    window.saver.box.accept()
    assert window.saver.box is None


@_needs_opengl
def test_the_end_checks_the_results_file_again_and_frees_the_copy(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from mrfoundry.app.view_pictures import ViewCopy

    closed: list[ViewCopy] = []
    close = ViewCopy.close

    def record(copy: ViewCopy) -> None:
        closed.append(copy)
        close(copy)

    monkeypatch.setattr(ViewCopy, "close", record)
    window = open_window()
    other = tmp_path / "other.gif"
    _choose(monkeypatch, other)
    _start(window)
    other.write_bytes(_RESULTS)
    window.saver._timer.stop()  # the file is read before the last frame, however slow that is
    assert window.open_file(other)
    _wait(qapp, lambda: not window.is_busy)
    assert window.path == other  # now it is the open results file
    window.saver._timer.start()
    _wait(qapp, lambda: not window.saver.is_making)
    assert "would replace the open results file" in _box_text(window)
    assert other.read_bytes() == _RESULTS
    assert len(closed) == 1


@_needs_opengl
def test_a_frame_that_fails_ends_the_animation(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    window = open_window()

    def fail(_self: object, _picture: object, _delay_cs: int) -> None:
        raise MemoryError

    monkeypatch.setattr(GifWriter, "add", fail)
    _choose(monkeypatch, tmp_path / "new.gif")
    _start(window)
    _wait(qapp, lambda: not window.saver.is_making)
    assert _box_text(window).startswith("new.gif was not saved. There is not enough memory.")
    assert [file.name for file in tmp_path.iterdir()] == ["run.h5"]


@_needs_opengl
def test_the_open_results_file_and_a_project_are_never_replaced(
    open_window: Callable[..., SolidificationResultsWindow],
    monkeypatch: pytest.MonkeyPatch,
    results: Path,
) -> None:
    window = open_window()
    for suffix in (".png", ".gif"):
        linked = results.with_name(f"linked{suffix}")
        os.link(results, linked)
        _choose(monkeypatch, linked)
        if suffix == ".png":
            window.saver.picture_action.trigger()
        else:
            _start(window)
        assert not window.saver.is_making
        assert "would replace the open results file" in _box_text(window)
        assert linked.read_bytes() == results.read_bytes() == _RESULTS
    # Another suffix is kept, and that of the picture is added after it.
    _choose(monkeypatch, results)
    window.saver.picture_action.trigger()
    assert _box_text(window).splitlines()[-1] == "run.h5.png was saved."
    assert results.read_bytes() == _RESULTS


# -- the entries ---------------------------------------------------------------------------


def test_without_a_3d_view_both_entries_say_why(
    open_window: Callable[..., SolidificationResultsWindow],
) -> None:
    window = open_window(view_3d=False)
    for action in (window.saver.picture_action, window.saver.animation_action):
        assert not action.isEnabled()
        assert action.toolTip().startswith("The 3D view is not available")
    assert window.saver.menu.toolTipsVisible()
    assert window.saver.button.isEnabled()  # the menu opens, to show the reasons


@_needs_opengl
def test_one_frame_is_no_animation(
    open_window: Callable[..., SolidificationResultsWindow],
) -> None:
    window = open_window(_playback((40.0,)))
    assert window.saver.picture_action.isEnabled()
    assert not window.saver.animation_action.isEnabled()
    assert "only one frame" in window.saver.animation_action.toolTip()


@_needs_opengl
def test_nothing_can_be_saved_before_or_while_a_file_is_read(
    qapp: QApplication,
    open_window: Callable[..., SolidificationResultsWindow],
    results: Path,
) -> None:
    window = open_window()
    window.saver.animation_action.trigger()
    assert window.saver.dialog is not None
    assert window.open_file(results)
    assert window.saver.dialog is None  # its frames were those of the result before
    assert not window.saver.picture_action.isEnabled()
    assert window.saver.picture_action.toolTip() == "Reading run.h5..."
    _wait(qapp, lambda: not window.is_busy)
    assert window.saver.picture_action.isEnabled()
    window.close()
    assert not window.saver.picture_action.isEnabled()
