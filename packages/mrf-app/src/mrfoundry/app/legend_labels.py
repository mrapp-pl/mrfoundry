"""Title and tick labels of the color legend, fitted to the width of the 3D view.

**Tick labels.** VTK draws the tick labels of a scalar bar with a printf or ``std::format``
format of its own, so they always show a dot. The main window turns them off on its
horizontal legend and draws the same numbers as text actors instead:
:func:`legend_tick_texts` formats the values VTK would label (evenly spaced over the color
range, the same count and rounding) and passes them through
:func:`~mrfoundry.app.number_text.localize_number`; :func:`legend_tick_actors` places one
text actor just below the color strip at each tick, in the font of the bar's own labels.
VTK draws the title above the strip, also with its tick labels off, so the strip keeps
title and labels apart. The first label starts at the left end of the bar and the last one
ends at its right end, as VTK places them; the others are centered on their ticks.

The labels show one decimal, or more when the color range is so short that one decimal
would print two neighboring ticks as the same number: :func:`legend_label_format` picks
the format from the range and the label count, and the same format serves VTK's own
(hidden) labels and every label count the fitting tries.

The ticks are positioned in fractions of the 3D view and the labels a fixed number of
pixels below them, so the labels follow the bar when the view is resized and nothing here
depends on a render having happened. How many labels fit does depend on the width of the
view: :func:`legend_tick_actors_fitted` chooses the count, and no labels at all when not
even two fit.

**Title.** VTK centers the title over the bar in a fixed font size and cuts off what does
not fit in the view. :func:`legend_title_fitted` wraps the title into lines that fit and,
where that is not enough, shortens the quantity but keeps the unit.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Sequence

from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkCoordinate, vtkRenderer, vtkTextActor

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number

__all__ = [
    "LEGEND_LABEL_COUNT",
    "LEGEND_LABEL_COUNTS",
    "LEGEND_LABEL_FORMAT",
    "LEGEND_LABEL_GAP_PX",
    "LEGEND_LABEL_MAX_DECIMALS",
    "LEGEND_LABEL_MIN_DECIMALS",
    "LEGEND_LABEL_MIN_SPACING_PX",
    "LEGEND_POSITION",
    "LEGEND_SIZE",
    "LEGEND_TITLE_MARGIN_PX",
    "LEGEND_TITLE_MAX_LINES",
    "legend_label_format",
    "legend_tick_actors",
    "legend_tick_actors_fitted",
    "legend_tick_texts",
    "legend_title_fitted",
]

LEGEND_LABEL_COUNT = 5
"""Number of tick labels on the legend, both ends included."""
LEGEND_LABEL_COUNTS = (LEGEND_LABEL_COUNT, 3, 2)
"""Label counts to try, most first, when a narrow view has no room for all of them."""
LEGEND_LABEL_MIN_SPACING_PX = 6
"""Least horizontal space between the texts of two neighboring tick labels, in pixels."""
# The tick labels are formatted in Python with a printf format and drawn as text actors
# with the decimal separator of the UI language.
LEGEND_LABEL_MIN_DECIMALS = 1
"""Fewest decimals a tick label shows."""
LEGEND_LABEL_FORMAT = f"%.{LEGEND_LABEL_MIN_DECIMALS}f"
"""printf-style format of the tick labels over a range that one decimal resolves.

Shorter ranges get more decimals, see :func:`legend_label_format`.
"""
LEGEND_LABEL_MAX_DECIMALS = 6
"""Most decimals a tick label shows (a millionth of a millimeter, a nanometer)."""
LEGEND_POSITION = (0.25, 0.08)
"""Lower left corner of the horizontal legend, in fractions of the 3D view.

The tick labels hang below this corner, so it leaves room for them above the bottom of
the view, also in a small window.
"""
LEGEND_SIZE = (0.5, 0.07)
"""Width and height of the horizontal legend, in fractions of the 3D view."""
LEGEND_LABEL_GAP_PX = 3
"""Space between the bottom of the color strip and the top of the tick labels, in pixels."""
LEGEND_TITLE_MARGIN_PX = 4
"""Least space between the legend title and the edges of the 3D view, in pixels."""
LEGEND_TITLE_MAX_LINES = 3
"""Most lines the legend title is wrapped into, so that it does not hide the model."""
_ELLIPSIS = "\u2026"


def _fixed_format(decimals: int) -> str:
    return f"%.{decimals}f"


def legend_label_format(low: float, high: float, count: int = LEGEND_LABEL_COUNT) -> str:
    """Return the printf-style format of ``count`` tick labels over ``[low, high]``.

    It is :data:`LEGEND_LABEL_FORMAT` (one decimal) when that prints every two
    neighboring ticks as different numbers, and otherwise the format with the fewest
    more decimals that does, so the decimals follow the tick step. A tick just below
    zero and a zero next to it read the same number (:func:`legend_tick_texts` never
    signs a zero), so they get more decimals too. The format is always
    fixed-point, never an exponent. A range too short even for
    :data:`LEGEND_LABEL_MAX_DECIMALS` decimals gets that many. An empty range
    (``low == high``, every tick the same value) or one with a value that is not finite
    keeps :data:`LEGEND_LABEL_FORMAT`.

    The ticks of every count in :data:`LEGEND_LABEL_COUNTS` are among the ticks of its
    first count, so the format chosen for that count also keeps the labels of the
    smaller counts apart.
    """
    if count < 2:
        raise ValueError(f"a legend needs at least 2 tick labels, got {count}")
    if not (math.isfinite(low) and math.isfinite(high)) or low == high:
        return LEGEND_LABEL_FORMAT
    for decimals in range(LEGEND_LABEL_MIN_DECIMALS, LEGEND_LABEL_MAX_DECIMALS + 1):
        number_format = _fixed_format(decimals)
        texts = legend_tick_texts(low, high, count, number_format)
        if all(left != right for left, right in itertools.pairwise(texts)):
            return number_format
    return _fixed_format(LEGEND_LABEL_MAX_DECIMALS)


def legend_tick_texts(
    low: float,
    high: float,
    count: int,
    number_format: str,
    decimal_point: str = C_DECIMAL_POINT,
) -> list[str]:
    """Return the ``count`` tick labels of a color legend over ``[low, high]``.

    The values are evenly spaced from ``low`` to ``high`` (both included), formatted with
    the printf-style ``number_format`` (such as ``"%.1f"``) and given ``decimal_point``.
    A small negative value that rounds to zero is labeled as zero, without a minus sign
    (``0.0``, never ``-0.0``), so it reads as the same number as a zero next to it.
    """
    if count < 2:
        raise ValueError(f"a legend needs at least 2 tick labels, got {count}")
    values = [low + index / (count - 1) * (high - low) for index in range(count)]
    return [localize_number(_format_tick(number_format, value), decimal_point) for value in values]


def _format_tick(number_format: str, value: float) -> str:
    """Return ``value`` formatted with ``number_format``, with no minus sign on a zero."""
    text = number_format % value
    # printf rounds a small negative value to a signed zero ("-0.0"); the format of -0.0
    # itself is exactly that text, whatever the decimals.
    if text == number_format % -0.0:
        return number_format % 0.0
    return text


def legend_tick_actors(
    bar: vtkScalarBarActor,
    texts: Sequence[str],
    position: tuple[float, float],
    size: tuple[float, float],
) -> list[vtkTextActor]:
    """Return text actors that label the ticks of the horizontal scalar ``bar``.

    ``position`` and ``size`` are the bar's own, in fractions of the view: ``texts`` are
    placed evenly along its width, with their tops ``LEGEND_LABEL_GAP_PX`` pixels below
    its bottom edge, where the color strip (the ``bar.GetBarRatio()`` bottom part of its
    height) begins. VTK draws the title above the strip, so the labels never overlap it.
    The bar's own tick labels are turned off, so only these are drawn.
    """
    count = len(texts)
    if count < 2:
        raise ValueError(f"a legend needs at least 2 tick labels, got {count}")
    bar.DrawTickLabelsOff()
    left, bottom = position
    width, _height = size
    actors: list[vtkTextActor] = []
    for index, text in enumerate(texts):
        actor = vtkTextActor()
        actor.SetInput(text)
        actor.SetTextScaleModeToNone()
        prop = actor.GetTextProperty()
        prop.ShallowCopy(bar.GetLabelTextProperty())
        prop.SetVerticalJustificationToTop()
        if index == 0:
            prop.SetJustificationToLeft()
        elif index == count - 1:
            prop.SetJustificationToRight()
        else:
            prop.SetJustificationToCentered()
        # The tick on the bar's bottom edge, in fractions of the view, and the label a few
        # pixels below it.
        tick = vtkCoordinate()
        tick.SetCoordinateSystemToNormalizedViewport()
        tick.SetValue(left + width * index / (count - 1), bottom)
        coordinate = actor.GetPositionCoordinate()
        coordinate.SetCoordinateSystemToDisplay()
        coordinate.SetReferenceCoordinate(tick)
        coordinate.SetValue(0.0, -LEGEND_LABEL_GAP_PX)
        actor.PickableOff()
        actors.append(actor)
    return actors


def _label_x_extents(
    actors: Sequence[vtkTextActor], renderer: vtkRenderer
) -> list[tuple[float, float]]:
    """Return the (left, right) display x of each label's text."""
    extents: list[tuple[float, float]] = []
    for actor in actors:
        box = [0.0] * 4
        actor.GetBoundingBox(renderer, box)
        x, _y = actor.GetPositionCoordinate().GetComputedDisplayValue(renderer)
        extents.append((box[0] + x, box[1] + x))
    return extents


def legend_tick_actors_fitted(
    bar: vtkScalarBarActor,
    low: float,
    high: float,
    number_format: str,
    decimal_point: str,
    position: tuple[float, float],
    size: tuple[float, float],
    renderer: vtkRenderer,
    counts: Sequence[int] = LEGEND_LABEL_COUNTS,
    min_spacing_px: float = LEGEND_LABEL_MIN_SPACING_PX,
) -> list[vtkTextActor]:
    """Return tick label actors, as many from ``counts`` as fit the view, or none.

    ``counts`` are tried in the given order (most labels first). The first count whose
    labels, measured in ``renderer``'s window at its current size and DPI, keep
    ``min_spacing_px`` between neighbors wins. Every count includes both ends of the
    range, so the first and the last label are always among them. When not even the last
    count fits, the list is empty: no label is better than labels drawn over each other.
    Values, rounding and decimal separator do not change, only how many ticks are labeled.
    """
    if not counts:
        raise ValueError("at least one label count is needed")
    for count in counts:
        texts = legend_tick_texts(low, high, count, number_format, decimal_point)
        actors = legend_tick_actors(bar, texts, position, size)
        extents = _label_x_extents(actors, renderer)
        if all(
            right + min_spacing_px <= next_left
            for (_left, right), (next_left, _next_right) in itertools.pairwise(extents)
        ):
            return actors
    return []


def _split_unit(title: str) -> tuple[str, str]:
    """Return the quantity and the bracketed unit at the end of ``title`` ("" without one)."""
    quantity, bracket, unit = title.rpartition(" [")
    if bracket and unit.endswith("]"):
        return quantity, f"[{unit}"
    return title, ""


def _shorter_titles(title: str) -> Iterator[list[str]]:
    """Yield the unbreakable parts of ``title``, then of ever shorter titles.

    The quantity loses its last letters to an ellipsis; the unit always stays whole. The
    last title is the unit alone.
    """
    quantity, unit = _split_unit(title)
    units = [unit] if unit else []
    yield quantity.split() + units
    for length in range(len(quantity) - 1, 0, -1):
        yield f"{quantity[:length].rstrip()}{_ELLIPSIS}".split() + units
    if units:
        yield units


def legend_title_fitted(
    bar: vtkScalarBarActor,
    title: str,
    position: tuple[float, float],
    size: tuple[float, float],
    renderer: vtkRenderer,
    max_lines: int = LEGEND_TITLE_MAX_LINES,
    margin_px: float = LEGEND_TITLE_MARGIN_PX,
) -> str:
    """Return ``title`` wrapped, and shortened if needed, so that the view shows all of it.

    ``position`` and ``size`` are those of the horizontal ``bar``, in fractions of the view.
    VTK centers the title over the bar and lets it grow upward from the top of the bar, so
    that is the room it has, less ``margin_px`` at the edges of the view. The texts are
    measured with the title font of ``bar`` in ``renderer``'s window at its current size and
    DPI. The title is kept on one line if it fits, else broken between words into at most
    ``max_lines`` lines. If that is not enough, the quantity is shortened with an ellipsis;
    the bracketed unit at the end always stays. In a view with no room even for the unit
    (narrower than about 47 px at 72 dpi), the unit is returned and the view cuts it off (or
    the title, if it has none).
    """
    view_width_px, view_height_px = renderer.GetSize()
    center_px = (position[0] + size[0] / 2) * view_width_px
    max_width_px = 2 * (min(center_px, view_width_px - center_px) - margin_px)
    max_height_px = (1.0 - position[1] - size[1]) * view_height_px - margin_px
    actor = vtkTextActor()
    actor.SetTextScaleModeToNone()
    actor.GetTextProperty().ShallowCopy(bar.GetTitleTextProperty())

    def fits(text: str) -> bool:
        actor.SetInput(text)
        box = [0.0] * 4
        actor.GetBoundingBox(renderer, box)
        return box[1] - box[0] <= max_width_px and box[3] - box[2] <= max_height_px

    for parts in _shorter_titles(title):
        lines: list[str] = []
        for part in parts:
            if lines and fits(f"{lines[-1]} {part}"):
                lines[-1] += f" {part}"
            else:
                lines.append(part)
        text = "\n".join(lines)
        if len(lines) <= max_lines and fits(text):
            return text
    return _split_unit(title)[1] or title
