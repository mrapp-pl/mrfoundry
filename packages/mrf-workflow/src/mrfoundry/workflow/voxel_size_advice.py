"""Advice on the voxel size before a solidification run.

A solidification run on a coarse grid gives times that are too long, because the first sand
voxels next to the metal take up heat too slowly. How coarse is too coarse depends on how thick
the heated layer of the sand is, and that is known only after the run. Before it, the modulus of
the casting, its volume over its cooling area, stands for the solidification time.
:func:`advise_voxel_size` compares it with the voxel size.

The number of voxels across the thinnest wall is not used. It says little about the last
solidification time, which belongs to the thick parts.

What the advice holds for
-------------------------

It is about the **last** solidification time of the casting only. The limits
:data:`MODULUS_VOXELS_FOR_TEN_PERCENT` and :data:`MODULUS_VOXELS_FOR_FIVE_PERCENT` are the
result of measurements with this solver and fictitious materials
(``docs/measurements/voxel-size-advice.md``), not a bound: another casting can do worse. They were
measured in sand, with walls along the grid that end on voxel faces.

* **Thin walls** of a casting with thick parts are solid long before the last metal. Their own
  times can be far more wrong than the last one, and the modulus does not show it.
* **Chills, sleeves and curved or oblique walls** were not measured.
* A grid that gives the casting a wrong volume is wrong for that reason too. The modulus has a
  warning of its own for that (:mod:`mrfoundry.analysis.modulus`).

So the check of the finished run decides, not this advice.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "MODULUS_VOXELS_FOR_FIVE_PERCENT",
    "MODULUS_VOXELS_FOR_TEN_PERCENT",
    "MODULUS_VOXELS_QUANTITY",
    "VoxelSizeAdvice",
    "advise_voxel_size",
]

MODULUS_VOXELS_FOR_TEN_PERCENT: Final = 2.25
"""With a modulus of more voxels than this, the last solidification time was off by at most 10 %
in every measured case (``docs/measurements/voxel-size-advice.md``). A numerical limit measured
with fictitious materials, not a physical constant."""

MODULUS_VOXELS_FOR_FIVE_PERCENT: Final = 4.0
"""As :data:`MODULUS_VOXELS_FOR_TEN_PERCENT`, for at most 5 %."""

MODULUS_VOXELS_QUANTITY: Final = "modulus_voxels"
"""Quantity of the warning that the voxels are too coarse for the modulus of the casting."""


@dataclass(frozen=True)
class VoxelSizeAdvice:
    """Advice on a voxel size (:func:`advise_voxel_size`).

    Attributes:
        modulus_m: Volume over cooling area of the whole casting.
        voxel_size_m: The voxel size that was asked about.
        modulus_voxels: ``modulus_m / voxel_size_m``.
        measured_error: Largest relative error of the last solidification time in the measured
            cases with such a grid, rounded up to 0.05 or 0.1; ``None`` when the grid is too
            coarse for either. No bound for this casting.
        below_for_ten_percent_m: Voxels smaller than this had at most 10 %.
        below_for_five_percent_m: Voxels smaller than this had at most 5 %.
        warnings: One warning when ``measured_error`` is ``None``, else none.
    """

    modulus_m: float
    voxel_size_m: float
    modulus_voxels: float
    measured_error: float | None
    below_for_ten_percent_m: float
    below_for_five_percent_m: float
    warnings: tuple[RuleWarning, ...] = ()


def advise_voxel_size(modulus_m: float, voxel_size_m: float) -> VoxelSizeAdvice:
    """Say whether ``voxel_size_m`` is fine enough for the last solidification time.

    Args:
        modulus_m: Volume over cooling area of the **whole casting**, not of a feeding zone: a
            zone was no better in the measurement, and thin walls mostly have no zone of their
            own.
        voxel_size_m: The voxel size of the run; the longest edge if the voxels are no cubes.

    Raises:
        ValueError: If one of the two is not a positive finite number.
    """
    for name, value in (("modulus_m", modulus_m), ("voxel_size_m", voxel_size_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    voxels = modulus_m / voxel_size_m
    error = None
    if voxels > MODULUS_VOXELS_FOR_FIVE_PERCENT:
        error = 0.05
    elif voxels > MODULUS_VOXELS_FOR_TEN_PERCENT:
        error = 0.1
    below_ten_m = modulus_m / MODULUS_VOXELS_FOR_TEN_PERCENT
    below_five_m = modulus_m / MODULUS_VOXELS_FOR_FIVE_PERCENT
    return VoxelSizeAdvice(
        modulus_m=modulus_m,
        voxel_size_m=voxel_size_m,
        modulus_voxels=voxels,
        measured_error=error,
        below_for_ten_percent_m=below_ten_m,
        below_for_five_percent_m=below_five_m,
        warnings=() if error is not None else (_warning(voxels, below_ten_m, below_five_m),),
    )


def _warning(voxels: float, below_ten_m: float, below_five_m: float) -> RuleWarning:
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        message=(
            f"The voxels are coarse for this casting: its modulus is {voxels:.3g} voxels. The "
            "last solidification time can be too long by more than 10 %. In "
            f"measurements with fictitious materials, voxels below {below_ten_m:.3g} m kept it "
            f"within 10 % and voxels below {below_five_m:.3g} m within 5 %. Thin walls can be "
            "far more wrong than that. The check of the finished run decides, not this advice."
        ),
        quantity=MODULUS_VOXELS_QUANTITY,
        value=voxels,
        # The range is closed and the limit itself does not pass.
        valid_range=ValidityRange(
            min=math.nextafter(MODULUS_VOXELS_FOR_TEN_PERCENT, math.inf), max=math.inf, unit="1"
        ),
    )
