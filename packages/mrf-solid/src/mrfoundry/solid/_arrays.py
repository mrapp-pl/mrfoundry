"""Input arrays of the package: real numbers only, as float64."""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = ["float64_array"]


def float64_array(values: ArrayLike, name: str) -> NDArray[np.float64]:
    """``values`` as a float64 array; a TypeError unless they are integers or floats.

    NumPy would otherwise read ``True`` as 1 and parse ``"500"`` as a number.
    """
    array = np.asarray(values)
    if array.dtype.kind not in "iuf":
        raise TypeError(f"{name} must be real numbers, not an array of {array.dtype}")
    return array.astype(np.float64, copy=False)
