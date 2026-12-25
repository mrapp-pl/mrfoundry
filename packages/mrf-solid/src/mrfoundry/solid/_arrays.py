"""Inputs of the package: real numbers only, as float64."""

from __future__ import annotations

import math
from numbers import Real

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import is_normal_positive

__all__ = ["checked_finite", "checked_positive", "float64_array"]


def float64_array(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """``values`` as a float64 array; a TypeError unless they are integers or floats.

    NumPy would otherwise read ``True`` as 1 and parse ``"500"`` as a number.
    """
    array = np.asarray(values)
    if array.dtype.kind not in "iuf":
        raise TypeError(f"{name} must be real numbers, not an array of {array.dtype}")
    return array.astype(np.float64, copy=False)


def checked_positive(value: object, name: str) -> float:
    """``value`` as a float; an error unless it is a positive, finite, normal real number."""
    number = checked_finite(value, name)
    if not is_normal_positive(number):
        raise ValueError(f"{name} must be positive and finite, not {value}")
    return number


def checked_finite(value: object, name: str) -> float:
    """``value`` as a float; an error unless it is a finite real number (not a bool)."""
    if isinstance(value, bool | np.bool_) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number, not {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, not {value}")
    return number
