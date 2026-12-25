"""Advice on the voxel size before a solidification run.

On a coarse grid the solver gives times that are too long, because the first sand voxels next to
the metal take up heat too slowly. How coarse is too coarse depends on the thickness of the heated
layer in the sand, and that is known only after the run. Before it, the modulus of the casting,
its volume over its cooling area, stands for the solidification time. :func:`advise_voxel_size`
counts it in voxels.

The advice is about the **last** solidification time of the casting only. Its limits are the
result of runs with fictitious materials (``docs/measurements/voxel-size-advice.md``), not a
bound: another casting or sand can do worse. :data:`ADVICE_SCOPE` says what the advice leaves out
and comes with every result.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "ADVICE_SCOPE",
    "MODULUS_VOXELS_FOR_FIVE_PERCENT",
    "MODULUS_VOXELS_FOR_TEN_PERCENT",
    "MODULUS_VOXELS_QUANTITY",
    "VOXEL_SIZE_ADVICE_METHOD",
    "VOXEL_SIZE_ADVICE_VERSION",
    "VoxelSizeAdvice",
    "advise_voxel_size",
]

VOXEL_SIZE_ADVICE_METHOD: Final = "mrfoundry.workflow.voxel_size_advice.modulus_in_voxels"
"""Name of the method recorded in the provenance."""

VOXEL_SIZE_ADVICE_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same input would give different advice."""

MODULUS_VOXELS_FOR_TEN_PERCENT: Final = 4.0
"""With a modulus of more voxels than this, the last solidification time was off by at most 10 %
in the measured cases. A numerical limit, not a physical constant."""

MODULUS_VOXELS_FOR_FIVE_PERCENT: Final = 6.0
"""As :data:`MODULUS_VOXELS_FOR_TEN_PERCENT`, for at most 5 %."""

MODULUS_VOXELS_QUANTITY: Final = "modulus_voxels"
"""Quantity of the warning that the voxels are too coarse for the modulus of the casting."""

ADVICE_SCOPE: Final = (
    "This is about the last solidification time only. Thin walls can be far more wrong. Curved or "
    "oblique walls, chills and sleeves are not covered. The check of the finished run decides, "
    "not this advice."
)
"""What the advice leaves out. Show it with the advice, also when there is no warning."""

_LIMIT_RTOL: Final = 1e-9
"""A modulus this close to a limit counts as at the limit, whatever the rounding of the division."""


@dataclass(frozen=True)
class VoxelSizeAdvice:
    """Advice on a voxel size (:func:`advise_voxel_size`).

    Attributes:
        modulus_m: Volume over cooling area of the whole casting, as given.
        spacing_m: The voxel size that was asked about.
        modulus_voxels: ``modulus_m / spacing_m``.
        error_limit: 0.05 or 0.1: the relative error of the last solidification time that the
            measured cases on such a grid stayed within. ``None`` when the grid is too coarse for
            both. Not the error of this casting, and no bound.
        spacing_for_ten_percent_m: A voxel size to try for ``error_limit`` 0.1.
        spacing_for_five_percent_m: A voxel size to try for ``error_limit`` 0.05.
        scope: :data:`ADVICE_SCOPE`.
        warnings: One warning when ``error_limit`` is ``None``, else none.
    """

    modulus_m: float
    spacing_m: float
    modulus_voxels: float
    error_limit: float | None
    spacing_for_ten_percent_m: float
    spacing_for_five_percent_m: float
    scope: str = ADVICE_SCOPE
    warnings: tuple[RuleWarning, ...] = ()

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the advice and the method."""
        return {
            "method": VOXEL_SIZE_ADVICE_METHOD,
            "version": VOXEL_SIZE_ADVICE_VERSION,
            "modulus_m": self.modulus_m,
            "spacing_m": self.spacing_m,
            "modulus_voxels": self.modulus_voxels,
            "error_limit": self.error_limit,
            "spacing_for_ten_percent_m": self.spacing_for_ten_percent_m,
            "spacing_for_five_percent_m": self.spacing_for_five_percent_m,
            "scope": self.scope,
            "warnings": [
                {
                    "code": w.code.value,
                    "quantity": w.quantity,
                    "value": w.value,
                    "message": w.message,
                }
                for w in self.warnings
            ],
        }


def advise_voxel_size(modulus_m: float | None, spacing_m: float) -> VoxelSizeAdvice:
    """Say whether ``spacing_m`` is fine enough for the last solidification time.

    Args:
        modulus_m: Volume over cooling area of the **whole casting**, not of a feeding zone. Its
            own warnings come first: with a wrong voxel volume the advice is wrong too.
        spacing_m: The voxel size of the run. For voxels that are no cubes take the longest edge,
            the cautious choice; such voxels were not measured.

    Raises:
        ValueError: If one of the two is not a positive finite number, or if the casting has no
            modulus (``None``, see :class:`mrfoundry.analysis.modulus.RegionModulus`).
    """
    if modulus_m is None:
        raise ValueError("the casting has no modulus, so there is no advice on the voxel size")
    for name, value in (("modulus_m", modulus_m), ("spacing_m", spacing_m)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be positive and finite, got {value!r}")
    voxels = modulus_m / spacing_m
    ten_m = _spacing_to_try_m(modulus_m, MODULUS_VOXELS_FOR_TEN_PERCENT)
    five_m = _spacing_to_try_m(modulus_m, MODULUS_VOXELS_FOR_FIVE_PERCENT)
    error_limit = None
    warnings: tuple[RuleWarning, ...] = ()
    if _above(voxels, MODULUS_VOXELS_FOR_FIVE_PERCENT):
        error_limit = 0.05
    elif _above(voxels, MODULUS_VOXELS_FOR_TEN_PERCENT):
        error_limit = 0.1
    else:
        warnings = (_warning(voxels, ten_m, five_m),)
    return VoxelSizeAdvice(
        modulus_m=modulus_m,
        spacing_m=spacing_m,
        modulus_voxels=voxels,
        error_limit=error_limit,
        spacing_for_ten_percent_m=ten_m,
        spacing_for_five_percent_m=five_m,
        warnings=warnings,
    )


def _above(voxels: float, limit: float) -> bool:
    return voxels > limit * (1.0 + _LIMIT_RTOL)


def _spacing_to_try_m(modulus_m: float, limit: float) -> float:
    """The largest size of three significant digits whose modulus in voxels is above ``limit``."""
    largest_m = modulus_m / limit
    step_exponent = math.floor(math.log10(largest_m)) - 2
    steps = math.floor(largest_m / 10.0**step_exponent)
    while True:
        # From the decimal text, so that the size prints as it is compared.
        size_m = float(f"{steps}e{step_exponent}")
        if _above(modulus_m / size_m, limit):
            return size_m
        steps -= 1


def _warning(voxels: float, ten_m: float, five_m: float) -> RuleWarning:
    limit = MODULUS_VOXELS_FOR_TEN_PERCENT
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        message=(
            f"The voxels are coarse for this casting: its modulus is {voxels:.3g} voxels and "
            f"should be above {limit:.3g}. The last solidification time can be too long by more "
            f"than 10 %. Try voxels of {ten_m:.3g} m to stay within about 10 %, or of "
            f"{five_m:.3g} m for about 5 %. {ADVICE_SCOPE}"
        ),
        quantity=MODULUS_VOXELS_QUANTITY,
        value=voxels,
        # The range is closed, and a modulus at the limit does not pass.
        valid_range=ValidityRange(
            min=math.nextafter(limit * (1.0 + _LIMIT_RTOL), math.inf), max=math.inf, unit="1"
        ),
    )
