"""Argument type checks shared by the analyses (private to ``mrfoundry.analysis``).

``math.isfinite`` and comparisons accept ``bool`` and ``numpy.bool_``, and ``float`` parses a
numeric string, so a range check alone lets ``True`` through as 1 and ``"6"`` as 6.0. These
checks refuse such arguments before their range is checked (#1610).
"""

from __future__ import annotations

import numbers

import numpy as np

__all__ = ["check_real_number"]


def check_real_number(value: object, name: str) -> None:
    """Raise ``TypeError`` unless ``value`` is a real number other than a boolean.

    Any ``numbers.Real`` is accepted (``int``, ``float``, ``fractions.Fraction`` and the NumPy
    integer and floating types) except ``bool`` and ``numpy.bool_``. The value is not
    converted, so the caller keeps it as given.
    """
    if isinstance(value, bool | np.bool_) or not isinstance(value, numbers.Real):
        raise TypeError(f"{name} must be a real number, got {value!r}")
