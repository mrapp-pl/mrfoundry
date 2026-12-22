"""Argument type checks shared by the analyses (private to ``mrfoundry.analysis``).

``math.isfinite`` and comparisons accept ``bool`` and ``numpy.bool_``, and ``float`` parses a
numeric string, so a range check alone lets ``True`` through as 1 and ``"6"`` as 6.0. These
checks refuse such arguments before their range is checked (#1610).

:func:`real_number_as_float` also converts the value to the ``float`` the analysis computes
with and records in its provenance, so the JSON record of an ``np.float32`` or ``Fraction``
argument holds a float, and a number beyond the float range gives the caller's
``ValueError`` instead of an ``OverflowError`` (#1662).
"""

from __future__ import annotations

import math
import numbers
import operator
from typing import cast

import numpy as np

__all__ = ["check_real_number", "real_number_as_float", "thread_count"]


def check_real_number(value: object, name: str) -> None:
    """Raise ``TypeError`` unless ``value`` is a real number other than a boolean.

    Any ``numbers.Real`` is accepted (``int``, ``float``, ``fractions.Fraction`` and the NumPy
    integer and floating types) except ``bool`` and ``numpy.bool_``. The value is not
    converted, so the caller keeps it as given.
    """
    if isinstance(value, bool | np.bool_) or not isinstance(value, numbers.Real):
        raise TypeError(f"{name} must be a real number, got {value!r}")


def real_number_as_float(value: object, name: str) -> float:
    """``value`` as a ``float``, after :func:`check_real_number`.

    A real number beyond the float range (``10**400``, ``Fraction(10**400)``) becomes an
    infinity of its sign instead of raising ``OverflowError``, so the caller's check of a
    finite range refuses it with its ``ValueError``. Every other value converts exactly as
    ``float(value)``.

    Raises:
        TypeError: If ``value`` is not a real number or is a boolean.
    """
    check_real_number(value, name)
    real = cast(numbers.Real, value)
    try:
        return float(real)
    except OverflowError:
        return -math.inf if real < 0 else math.inf


def thread_count(parallel: object) -> int:
    """The thread count as an ``int``; any integer type except ``bool`` is accepted.

    Raises:
        TypeError: If ``parallel`` is not an integer (``2.5``, ``2.0``, ``True``, ``"2"``).
        ValueError: If ``parallel`` is below 1.
    """
    message = f"parallel must be an integer number of threads, got {parallel!r}"
    if isinstance(parallel, bool | np.bool_):
        raise TypeError(message)
    try:
        threads = operator.index(parallel)  # type: ignore[arg-type]
    except TypeError:
        raise TypeError(message) from None
    if threads < 1:
        raise ValueError("parallel must be at least 1")
    return threads
