"""Tick labels of the color legend with the decimal separator of the UI language.

VTK draws the tick labels of a scalar bar with a printf or ``std::format`` format of its
own, so they always show a dot. The main window turns them off on its horizontal legend
and draws the same numbers as text actors instead: :func:`legend_tick_texts` formats the
values VTK would label (evenly spaced over the color range, the same count and rounding)
and passes them through :func:`~mrfoundry.app.number_text.localize_number`;
:func:`legend_tick_actors` places one text actor just below the color strip at each tick,
in the font of the bar's own labels. VTK draws the title above the strip, also with its
tick labels off, so the strip keeps title and labels apart. The first label starts at the
left end of the bar and the last one ends at its right end, as VTK places them; the
others are centered on their ticks.

The ticks are positioned in fractions of the 3D view and the labels a fixed number of
pixels below them, so the labels follow the bar when the view is resized and nothing here
depends on a render having happened.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence

from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkCoordinate, vtkRenderer, vtkTextActor

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number

__all__ = [
    "LEGEND_LABEL_COUNT",
    "LEGEND_LABEL_COUNTS",
    "LEGEND_LABEL_FORMAT",
    "LEGEND_LABEL_GAP_PX",
    "LEGEND_LABEL_MIN_SPACING_PX",
    "LEGEND_POSITION",
    "LEGEND_SIZE",
    "legend_tick_actors",
    "legend_tick_actors_fitted",
    "legend_tick_texts",
]

LEGEND_LABEL_COUNT = 5
"""Number of tick labels on the legend, both ends included."""
LEGEND_LABEL_COUNTS = (LEGEND_LABEL_COUNT, 3, 2)
"""Label counts to try, most first, when a narrow view has no room for all of them."""
LEGEND_LABEL_MIN_SPACING_PX = 6
"""Least horizontal space between the texts of two neighboring tick labels, in pixels."""
# The tick labels are formatted in Python with this printf format and drawn as text
# actors with the decimal separator of the UI language.
LEGEND_LABEL_FORMAT = "%.1f"
"""printf-style format of the tick labels."""
LEGEND_POSITION = (0.25, 0.08)
"""Lower left corner of the horizontal legend, in fractions of the 3D view.

The tick labels hang below this corner, so it leaves room for them above the bottom of
the view, also in a small window.
"""
LEGEND_SIZE = (0.5, 0.07)
"""Width and height of the horizontal legend, in fractions of the 3D view."""
LEGEND_LABEL_GAP_PX = 3
"""Space between the bottom of the color strip and the top of the tick labels, in pixels."""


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
    """
    if count < 2:
        raise ValueError(f"a legend needs at least 2 tick labels, got {count}")
    values = [low + index / (count - 1) * (high - low) for index in range(count)]
    return [localize_number(number_format % value, decimal_point) for value in values]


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
    """Return tick label actors, with as many labels from ``counts`` as fit the view.

    ``counts`` are tried in the given order (most labels first). The first count whose
    labels, measured in ``renderer``'s window at its current size and DPI, keep
    ``min_spacing_px`` between neighbors wins. Every count includes both ends of the
    range, so the first and the last label are always there. When not even the last
    count fits, its labels are returned anyway. Values, rounding and decimal separator
    do not change, only how many ticks are labeled.
    """
    if not counts:
        raise ValueError("at least one label count is needed")
    actors: list[vtkTextActor] = []
    for count in counts:
        texts = legend_tick_texts(low, high, count, number_format, decimal_point)
        actors = legend_tick_actors(bar, texts, position, size)
        if count == counts[-1]:
            break  # nothing fewer to try: no need to measure
        extents = _label_x_extents(actors, renderer)
        if all(
            right + min_spacing_px <= next_left
            for (_left, right), (next_left, _next_right) in itertools.pairwise(extents)
        ):
            break
    return actors
