"""The total computation time of an analysis, summed and formatted for the CLI and the app.

A stored analysis keeps the wall-clock time of each stage (``timings_s``); the ``mrf``
command and the Distance panel of the desktop app both show their sum. They use the helpers
here, so they agree on the text:

* :func:`total_time_s` sums the stage times with :func:`math.fsum` and never raises: when the
  exact sum does not fit in a float (stage times near ``1e308`` in a hand-edited or damaged
  project), it returns ``inf`` instead of raising :class:`OverflowError`.
* :func:`format_seconds` formats a time with :data:`SECONDS_DECIMALS` decimals, a dot as the
  decimal separator and no minus sign on zero (a stored ``-0.0`` is shown as ``0.000``). An
  infinite total is shown as ``inf``, the way Python formats it: the text says plainly that
  the stored time is not a usable number, without hiding that something is stored. A finite
  time whose magnitude is :data:`~mrfoundry.core.units.PLAIN_DECIMAL_MAX` (1e15) seconds or
  more would need hundreds of digits with three decimals (``1e300`` is a 305-character
  decimal, most of it float artifacts), so from there it is shown by
  :func:`~mrfoundry.core.units.format_significant` in exponent notation (``1e+300``), as the
  report shows the same stored time.

The app passes the text through :func:`mrfoundry.app.number_text.localize_number` for the
decimal separator of its UI language. This module does not import Qt and keeps no state.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Final

from mrfoundry.core.units import PLAIN_DECIMAL_MAX, format_significant

__all__ = ["SECONDS_DECIMALS", "format_seconds", "total_time_s"]

SECONDS_DECIMALS: Final = 3
"""Decimals of a time in seconds, in the CLI and the app alike (a millisecond)."""


def total_time_s(timings_s: Iterable[float]) -> float:
    """Return the sum of the stage times ``timings_s`` in seconds, ``inf`` on overflow.

    The sum is exact (:func:`math.fsum`) when it fits in a float. When it does not, the plain
    float sum is returned instead, which overflows to ``inf`` (or ``-inf``) without raising.
    """
    values = list(timings_s)
    try:
        return math.fsum(values)
    except OverflowError:
        return sum(values, 0.0)


def format_seconds(seconds: float) -> str:
    """Return ``seconds`` with :data:`SECONDS_DECIMALS` decimals and a dot, e.g. ``"1.500"``.

    A value that rounds to zero is shown without a minus sign (``-0.0`` gives ``"0.000"``);
    a non-finite value is shown as Python formats it (``"inf"``, ``"nan"``). A finite value
    whose magnitude is :data:`~mrfoundry.core.units.PLAIN_DECIMAL_MAX` (1e15) or more is
    shown by :func:`~mrfoundry.core.units.format_significant` instead (``1e300`` gives
    ``"1e+300"``), the same text as the report.
    """
    if math.isfinite(seconds) and abs(seconds) >= PLAIN_DECIMAL_MAX:
        return format_significant(seconds)
    text = f"{seconds:.{SECONDS_DECIMALS}f}"
    if math.isfinite(seconds) and float(text) == 0:
        return f"{0.0:.{SECONDS_DECIMALS}f}"
    return text
