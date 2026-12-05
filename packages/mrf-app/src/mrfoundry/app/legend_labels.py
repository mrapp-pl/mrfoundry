"""Tick labels of the color legend with the decimal separator of the UI language.

VTK draws the tick labels of a scalar bar with a printf or ``std::format`` format of its
own, so they always show a dot. The main window turns them off on its horizontal legend
and draws the same numbers as text actors instead: :func:`legend_tick_texts` formats the
values VTK would label (evenly spaced over the color range, the same count and rounding)
and passes them through :func:`~mrfoundry.app.number_text.localize_number`;
:func:`legend_tick_actors` places one text actor above the bar at each tick, in the font
of the bar's own labels. The first label starts at the left end of the bar and the last
one ends at its right end, as VTK places them; the others are centered on their ticks.

Positions are fractions of the 3D view, so the labels follow the bar when the view is
resized and nothing here depends on a render having happened.
"""

from __future__ import annotations

from collections.abc import Sequence

from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkTextActor

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number

__all__ = ["legend_tick_actors", "legend_tick_texts"]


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
    placed evenly along its width, just above the color strip, which takes the
    ``bar.GetBarRatio()`` bottom part of its height. The bar's own tick labels are
    turned off, so only these are drawn.
    """
    count = len(texts)
    if count < 2:
        raise ValueError(f"a legend needs at least 2 tick labels, got {count}")
    bar.DrawTickLabelsOff()
    left, bottom = position
    width, height = size
    strip_top = bottom + bar.GetBarRatio() * height
    actors: list[vtkTextActor] = []
    for index, text in enumerate(texts):
        actor = vtkTextActor()
        actor.SetInput(text)
        actor.SetTextScaleModeToNone()
        prop = actor.GetTextProperty()
        prop.ShallowCopy(bar.GetLabelTextProperty())
        prop.SetVerticalJustificationToBottom()
        if index == 0:
            prop.SetJustificationToLeft()
        elif index == count - 1:
            prop.SetJustificationToRight()
        else:
            prop.SetJustificationToCentered()
        coordinate = actor.GetPositionCoordinate()
        coordinate.SetCoordinateSystemToNormalizedViewport()
        coordinate.SetValue(left + width * index / (count - 1), strip_top)
        actor.PickableOff()
        actors.append(actor)
    return actors
