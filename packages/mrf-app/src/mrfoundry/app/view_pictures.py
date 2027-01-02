"""Pictures of the 3D view of a simulation: one as PNG, or its frames as an animated GIF.

**A copy of the view.** :class:`ViewCopy` draws what :class:`~mrfoundry.app.time_series_view.
TimeSeriesView` shows a second time, in a render window that is not on the screen. The view of the
user is only read: its frame, section, camera and size stay, and the user can go on using it while
the frames of an animation are made. The copy has its own size, camera, section and texts, so
nothing that is changed meanwhile gets into the animation.

**Caption.** A picture that leaves the window loses the texts around the 3D view. Each one therefore
has a caption below it: the quantity with its unit, the time of the frame, what the color of metal
without a value means, and the notes that the caller gives. It is below the picture and not in it,
so it hides nothing. All captions of a copy have one height, so all frames have one size.

**GIF.** A GIF has at most 256 colors. :func:`gif_palette` is one fixed table for every frame, and
each pixel gets the nearest color of it, without dithering, so a color means the same value in
every frame. Most of the table is the scale of the color bar. :class:`GifWriter` keeps only the
compressed frames: Pillow, asked for an animation, would first collect all of them uncompressed, and
would join equal ones. So Pillow compresses each frame as a picture of its own, and the parts are
put together here, as the GIF89a specification describes the file. Only the rectangle that differs
from the frame before is stored.
"""

from __future__ import annotations

import io
import math
import os
import struct
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QImage, QPainter

from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.time_series_view import SERIES_COLORMAP, TimeSeriesView

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = [
    "MAX_FRAMES_PER_SECOND",
    "GifWriter",
    "OutputIsProjectError",
    "OutputIsResultsFileError",
    "ViewCopy",
    "check_output",
    "chosen_frames",
    "frame_delays_cs",
    "gif_palette",
    "png_bytes",
    "steps_are_equal",
]

MAX_FRAMES_PER_SECOND: Final = 50
"""Highest speed of an animation. A GIF counts in 1/100 s, and programs that show one play a frame
of 1/100 s much more slowly."""
_CS_PER_S: Final = 100
_EQUAL_STEPS_TOLERANCE: Final = 1e-6
"""Steps that differ by less than this share are equal: it is the rounding of the times."""

_MARGIN_PX: Final = 8
"""Space around the caption, in logical pixels."""
_UNLIMITED_HEIGHT_PX: Final = 10_000
"""Height to measure a wrapped text in: more than any caption needs."""
_BACKGROUND: Final = QColor("white")
_TEXT_COLOR: Final = QColor("black")
_WRAPPED: Final = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop

_COLORS_AT_ONCE: Final = 4096
"""Colors that are compared with the table in one step, which bounds the memory for it."""
_COLOR_COUNT: Final = 256
"""Colors of a GIF; its color table has room for all of them."""
_BAR_COLORS: Final = 128
"""Colors of the table that are those of the color bar."""
_SHADED_COLORS: Final = 14
_SHADES: Final = (0.15, 0.3, 0.5, 0.7, 0.85)
"""Brightness of the outside of the casting, which is shaded."""
_GRAYS: Final = 24
"""For texts, lines and the background."""
_CUBE_LEVELS: Final = (0, 128, 255)
"""Levels of red, green and blue of the other colors, such as those of the axes."""

_GIF_HEADER_BYTES: Final = 13
_GIF_TABLE_FLAG: Final = 0x80
_GIF_TABLE_SIZE_BITS: Final = 0x07
_GIF_IMAGE: Final = 0x2C
_GIF_EXTENSION: Final = 0x21
_GIF_DESCRIPTOR_BYTES: Final = 10
_GIF_END: Final = b"\x3b"
_GIF_LOOP_FOREVER: Final = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
_GIF_KEEP_FRAME: Final = 0x04
"""The next frame is drawn over this one."""


class OutputIsResultsFileError(ValueError):
    """The picture would replace the results file that it shows."""


class OutputIsProjectError(ValueError):
    """The picture would get the name of a project."""


def check_output(output: Path, results: Path | None) -> None:
    """Refuse an ``output`` that would replace ``results`` or a project.

    Raises:
        OutputIsResultsFileError: ``output`` is ``results``, also through a link.
        OutputIsProjectError: ``output`` has the suffix of a project or is a link to such a file.
        OSError: the system cannot tell.
    """
    if results is not None and (
        output.resolve() == results.resolve()
        or (path_exists(output) and path_exists(results) and os.path.samefile(output, results))
    ):
        raise OutputIsResultsFileError(f"the picture must not replace the results file: {output}")
    if writes_to_project_name(output):
        raise OutputIsProjectError(f"a picture cannot have the name of a project: {output}")


# -- the frames of an animation --------------------------------------------------------------


def chosen_frames(frame_count: int, every: int) -> range:
    """The first of ``frame_count`` frames and every ``every``-th one after it."""
    if every < 1:
        raise ValueError(f"every must be positive, got {every}")
    return range(0, frame_count, every)


def frame_delays_cs(count: int, frames_per_second: int) -> list[int]:
    """How long each of ``count`` frames is shown, in the 1/100 s that a GIF counts in.

    A speed that gives no whole number gets delays that differ by 1/100 s, so that the whole
    animation has the right length.
    """
    if not 1 <= frames_per_second <= MAX_FRAMES_PER_SECOND:
        raise ValueError(f"frames_per_second must be 1 to {MAX_FRAMES_PER_SECOND}")
    ends = [round(index * _CS_PER_S / frames_per_second) for index in range(count + 1)]
    return [after - before for before, after in pairwise(ends)]


def steps_are_equal(times_s: Sequence[float]) -> bool:
    """Whether the times are equally far apart, but for rounding."""
    steps = [later - earlier for earlier, later in pairwise(times_s)]
    return not steps or math.isclose(min(steps), max(steps), rel_tol=_EQUAL_STEPS_TOLERANCE)


# -- the copy of the view --------------------------------------------------------------------


class _OffScreenView(pv.Plotter):
    """A plotter without a window, with what :class:`TimeSeriesView` asks the 3D view for.

    Its size is in pixels of the screen, so its ratio to logical pixels is 1.
    """

    def __init__(self, width_px: int, height_px: int) -> None:
        super().__init__(off_screen=True, window_size=[width_px, height_px])
        self._size_px = (width_px, height_px)

    def isVisible(self) -> bool:
        """It can be drawn, so its texts can be measured."""
        return True

    def width(self) -> int:
        return self._size_px[0]

    def height(self) -> int:
        return self._size_px[1]

    def devicePixelRatioF(self) -> float:
        return 1.0

    def installEventFilter(self, _filter: object) -> None:
        """It has no events: its size never changes."""

    def removeEventFilter(self, _filter: object) -> None:
        """See :meth:`installEventFilter`."""


class ViewCopy:
    """What ``player`` shows in ``plotter`` now, drawn again off the screen.

    ``notes`` are the last lines of every caption. ``add_markers`` draws what the 3D view shows
    besides the player. Call :meth:`close` when the pictures are made.
    """

    def __init__(
        self,
        player: TimeSeriesView,
        plotter: QtInteractor,
        notes: Sequence[str] = (),
        add_markers: Callable[[QtInteractor], None] | None = None,
    ) -> None:
        self._ratio = plotter.devicePixelRatioF()
        self._font = QGuiApplication.font()
        self._titles = [player.picture_title(index) for index in range(player.source.frame_count)]
        self._notes = "\n".join(notes)
        self._gap_key = player.gap_key()
        self._player: TimeSeriesView | None = None
        self._view = _OffScreenView(
            max(1, round(plotter.width() * self._ratio)),
            max(1, round(plotter.height() * self._ratio)),
        )
        try:
            shown, copied = plotter.render_window, self._view.render_window
            if shown is not None and copied is not None:  # texts are as large as in the 3D view
                copied.SetDPI(shown.GetDPI())
            self._view.renderer.add_axes()
            camera: Any = self._view.camera
            camera.DeepCopy(plotter.renderer.GetActiveCamera())
            self._view.camera_set = True
            view = cast("QtInteractor", self._view)
            self._player = player.copy_for(view)
            if add_markers is not None:
                add_markers(view)
            self._caption_height = max(
                self._draw_caption(None, title, self._view.width()) for title in self._titles
            )
        except BaseException:
            self.close()
            raise

    def picture(self, index: int) -> QImage:
        """Frame ``index`` with its caption."""
        if self._player is None:
            raise RuntimeError("the copy of the view is closed")
        self._player.set_frame(index)
        self._view.renderer.reset_camera_clipping_range()
        pixels = np.asarray(self._view.screenshot(None, return_img=True))[:, :, :3]
        pixels = np.ascontiguousarray(pixels, dtype=np.uint8)
        height, width = pixels.shape[:2]
        shown = QImage(pixels.data, width, height, 3 * width, QImage.Format.Format_RGB888)
        picture = QImage(width, height + self._caption_height, QImage.Format.Format_RGB888)
        picture.fill(_BACKGROUND)
        painter = QPainter(picture)
        try:
            painter.drawImage(0, 0, shown)
            painter.translate(0, height)
            self._draw_caption(painter, self._titles[index], width)
        finally:
            painter.end()
        return picture

    def _draw_caption(self, painter: QPainter | None, title: str, width_px: int) -> int:
        """Draw the caption at the origin, or only measure it; return its height in pixels."""
        metrics = QFontMetrics(self._font)
        width = max(1, int(width_px / self._ratio) - 2 * _MARGIN_PX)
        top = _MARGIN_PX
        if painter is not None:
            painter.scale(self._ratio, self._ratio)
            painter.setFont(self._font)
            painter.setPen(_TEXT_COLOR)
        sample = metrics.ascent()
        lines: list[tuple[str, str | None]] = [(title, None), (self._notes, None)]
        if self._gap_key is not None:
            gap_color, meaning = self._gap_key
            lines.insert(1, (meaning, gap_color))
        for text, color in lines:
            if not text:
                continue
            indent = 0 if color is None else sample + _MARGIN_PX
            room = QRect(_MARGIN_PX + indent, top, max(1, width - indent), _UNLIMITED_HEIGHT_PX)
            height = metrics.boundingRect(room, int(_WRAPPED), text).height()
            if painter is not None:
                if color is not None:
                    place = QRect(_MARGIN_PX, top + metrics.descent() // 2, sample, sample)
                    painter.fillRect(place, QColor(color))
                painter.drawText(room, int(_WRAPPED), text)
            top += height
        return math.ceil((top + _MARGIN_PX) * self._ratio)

    def close(self) -> None:
        """Free the copy; a second call does nothing."""
        player, self._player = self._player, None
        if player is not None:
            player.clear()
            player.deleteLater()
        self._view.close()


# -- the files -------------------------------------------------------------------------------


def png_bytes(picture: QImage) -> bytes:
    """``picture`` as a PNG file, with its exact colors."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    # PySide6's stubs want the format as bytes, but it takes only a str.
    if not picture.save(buffer, cast("Any", "PNG")):
        raise RuntimeError("the picture could not be made into a PNG file")
    return bytes(buffer.data().data())


def _rgb(picture: QImage) -> NDArray[np.uint8]:
    """The pixels of ``picture``, with the axes row, column, color."""
    image = picture.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), -1)
    return rows[:, : 3 * image.width()].reshape(image.height(), image.width(), 3).copy()


def gif_palette() -> NDArray[np.uint8]:
    """The color table of every animation: 256 rows of red, green and blue.

    It has the scale of the color bar, darker colors of that scale for the shaded outside, grays
    for texts and lines, and a coarse grid of all colors for the rest.
    """
    scale = pv.LookupTable(SERIES_COLORMAP).values[:, :3].astype(np.float64)

    def picked(count: int) -> NDArray[np.float64]:
        return scale[np.linspace(0, len(scale) - 1, count).round().astype(np.intp)]

    grays = np.repeat(np.linspace(0, 255, _GRAYS)[:, None], 3, axis=1)
    cube = np.stack(np.meshgrid(*[_CUBE_LEVELS] * 3, indexing="ij"), axis=-1).reshape(-1, 3)
    shaded = [picked(_SHADED_COLORS) * shade for shade in _SHADES]
    colors = np.concatenate([picked(_BAR_COLORS), *shaded, grays, cube]).round().astype(np.uint8)
    unused = np.zeros((_COLOR_COUNT - len(colors), 3), dtype=np.uint8)
    return np.concatenate([colors, unused])


def _skip_blocks(data: bytes, at: int) -> int:
    """Where the chain of data blocks that starts at ``at`` ends."""
    while data[at]:
        at += 1 + data[at]
    return at + 1


class GifWriter:
    """Puts an animated GIF together, which plays again and again."""

    def __init__(self) -> None:
        self._table = gif_palette()
        # The place in the table of every color that was met already; -1 for the others.
        self._nearest = np.full(1 << 24, -1, dtype=np.int16)
        self._parts: list[bytes] = []
        self._before: NDArray[np.uint8] | None = None

    def add(self, picture: QImage, delay_cs: int) -> None:
        """Add a frame that is shown for ``delay_cs`` hundredths of a second.

        Raises:
            ValueError: it has not the size of the frames before.
        """
        indices = self._indices(_rgb(picture))
        height, width = indices.shape
        rows, columns = slice(0, height), slice(0, width)
        if self._before is None:
            self._parts.append(
                b"GIF89a"
                + struct.pack("<HHBBB", width, height, _GIF_TABLE_FLAG | 0x70 | 0x07, 0, 0)
                + self._table.tobytes()
                + _GIF_LOOP_FOREVER
            )
        elif self._before.shape != indices.shape:
            raise ValueError(f"a frame of {indices.shape} after one of {self._before.shape}")
        else:
            changed = indices != self._before
            if changed.any():
                used_rows, used_columns = (np.flatnonzero(changed.any(axis)) for axis in (1, 0))
                rows = slice(int(used_rows[0]), int(used_rows[-1]) + 1)
                columns = slice(int(used_columns[0]), int(used_columns[-1]) + 1)
            else:  # the same picture for a further time
                rows, columns = slice(0, 1), slice(0, 1)
        self._before = indices
        part = indices[rows, columns]
        self._parts.append(
            struct.pack("<BBBBHBB", _GIF_EXTENSION, 0xF9, 4, _GIF_KEEP_FRAME, delay_cs, 0, 0)
            + struct.pack(
                "<BHHHHB", _GIF_IMAGE, columns.start, rows.start, part.shape[1], part.shape[0], 0
            )
            + self._compressed(part)
        )

    def _indices(self, pixels: NDArray[np.uint8]) -> NDArray[np.uint8]:
        """The nearest color of the table for each pixel.

        Not with ``Image.quantize``, which looks only near the color and can miss by one step.
        """
        red, green, blue = (pixels[:, :, channel].astype(np.intp) for channel in range(3))
        codes = red << 16 | green << 8 | blue
        new = np.unique(codes[self._nearest[codes] < 0])
        table = self._table.astype(np.int32)
        for start in range(0, len(new), _COLORS_AT_ONCE):
            some = new[start : start + _COLORS_AT_ONCE]
            colors = np.stack([some >> 16, some >> 8 & 0xFF, some & 0xFF], axis=1).astype(np.int32)
            distances = ((colors[:, None] - table[None]) ** 2).sum(axis=2)
            self._nearest[some] = distances.argmin(axis=1)
        indices: NDArray[np.uint8] = self._nearest[codes].astype(np.uint8)
        return indices

    def _compressed(self, indices: NDArray[np.uint8]) -> bytes:
        """The data blocks of ``indices``, taken from a GIF that Pillow makes of them."""
        image = Image.fromarray(np.ascontiguousarray(indices))
        image.putpalette(self._table.tobytes())
        file = io.BytesIO()
        image.save(file, "GIF", optimize=False, interlace=False)
        data = file.getvalue()
        at, flags = _GIF_HEADER_BYTES, data[10]
        if flags & _GIF_TABLE_FLAG:
            table_bytes = 3 * 2 ** ((flags & _GIF_TABLE_SIZE_BITS) + 1)
            table = data[at : at + table_bytes]
            at += table_bytes
            if table != self._table.tobytes():
                raise RuntimeError("Pillow has changed the color table of a frame")
        while data[at] == _GIF_EXTENSION:
            at = _skip_blocks(data, at + 2)
        if data[at] != _GIF_IMAGE or data[at + _GIF_DESCRIPTOR_BYTES - 1]:
            raise RuntimeError("Pillow has written a GIF with another layout")
        start = at + _GIF_DESCRIPTOR_BYTES
        return data[start : _skip_blocks(data, start + 1)]

    def finished(self) -> bytes:
        """The whole file."""
        if not self._parts:
            raise ValueError("an animation needs a frame")
        return b"".join([*self._parts, _GIF_END])
