"""Riser contract types: :class:`RiserSpec` version 1.

A :class:`RiserSpec` is the shared description of one riser between the riser rules, which
size and place it, and the CAD, workflow and app code, which turn it into a solid and a STEP
file. It holds geometry and a placement only: the warnings and provenance of the rule result
that produced it are not part of the spec.

Version 1 describes a cylindrical riser body with an optional cylindrical neck, both on the
same axis. All lengths are in meters and all positions are in the coordinates of the casting
model. The spec has no numeric defaults and no ratio checks (for example height to diameter):
those belong to the riser rules. Later versions (``spec_version`` 2 and up) may add other
shapes or a catalog item id; the ``kind`` and ``spec_version`` literals are the only closed
sets in version 1.
"""

import math
import sys
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mrfoundry.core.constants import SourceRef

__all__ = [
    "RISER_ID_PATTERN",
    "RiserDimensions",
    "RiserKind",
    "RiserNeck",
    "RiserPlacement",
    "RiserSpec",
    "Vector3",
]

RISER_ID_PATTERN: Final = r"^[a-z][a-z0-9_]*$"
"""Regular expression a riser id and a sleeve id must match: lowercase ``snake_case``, starting with
a letter."""

RiserKind = Literal["open", "blind"]
"""An open riser reaches the top of the mold; a blind riser is closed inside the mold."""

_FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]
_PositiveLength = Annotated[float, Field(strict=True, allow_inf_nan=False, gt=0.0)]

_UNIT_LENGTH_ROUNDING: Final = 4.0 * sys.float_info.epsilon
"""How far the length of a normalized vector can be from 1 by the rounding of the division and of
the length itself. A numerical tolerance of float64, not a physical quantity."""

Vector3 = tuple[_FiniteFloat, _FiniteFloat, _FiniteFloat]
"""Three finite floats: a point or a direction in the coordinates of the casting model."""


class _RiserModel(BaseModel):
    """Frozen model with no extra keys whose floats must be finite.

    Floats are strict: a boolean or a numeric string is rejected instead of being converted,
    so the JSON form of a spec has numbers only. Finite floats keep the JSON round trip exact.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class RiserNeck(_RiserModel):
    """The cylindrical neck between the casting and the riser body.

    A riser without a neck has ``neck=None`` in :class:`RiserDimensions`, never a neck with
    zero height.
    """

    d_m: _PositiveLength = Field(description="Diameter of the neck, m.")
    h_m: _PositiveLength = Field(description="Height of the neck along the riser axis, m.")


class RiserDimensions(_RiserModel):
    """Size of a cylindrical riser: the body and an optional neck on the same axis."""

    body_d_m: _PositiveLength = Field(description="Diameter of the riser body, m.")
    body_h_m: _PositiveLength = Field(
        description="Height of the riser body along the riser axis, m."
    )
    neck: RiserNeck | None = Field(description="The neck, or None for a riser without a neck.")


class RiserPlacement(_RiserModel):
    """Where a riser sits on the casting and which way it points."""

    base_m: Vector3 = Field(
        description=(
            "Center of the neck base, or of the body base for a riser without a neck, in the "
            "coordinates of the casting model, m. A point on the casting surface."
        )
    )
    axis: Vector3 = Field(
        description=(
            "Direction of the riser axis, from the casting into the riser. Any length but zero is "
            "accepted; the spec holds the unit vector."
        )
    )

    @field_validator("axis")
    @classmethod
    def _unit_axis(cls, value: Vector3) -> Vector3:
        largest = max(abs(component) for component in value)
        if largest == 0.0:
            msg = "the riser axis must not be the zero vector"
            raise ValueError(msg)
        # A unit vector stays as it is, so that a spec read from its own JSON equals the original.
        if abs(math.hypot(*value) - 1.0) <= _UNIT_LENGTH_ROUNDING:
            return value
        # Divided by the largest component first: the length of a very long or very short vector
        # is not a float64.
        x, y, z = (component / largest for component in value)
        length = math.hypot(x, y, z)
        return (x / length, y / length, z / length)


class RiserSpec(_RiserModel):
    """One riser: its kind, size, placement, optional sleeve and sources (version 1)."""

    spec_version: Literal[1] = Field(default=1, description="Version of the riser spec.")
    id: str = Field(
        pattern=RISER_ID_PATTERN,
        description="Id of the riser, unique within a project: lowercase snake_case.",
    )
    kind: RiserKind = Field(description="open (reaches the mold top) or blind.")
    dimensions: RiserDimensions
    placement: RiserPlacement
    sleeve_id: Annotated[str, Field(pattern=RISER_ID_PATTERN)] | None = Field(
        default=None,
        description=(
            "Id of an insulating or exothermic sleeve, lowercase snake_case; a reference only, no "
            "geometry."
        ),
    )
    sources: tuple[SourceRef, ...] = Field(
        default=(), description="Citations behind the size and placement of the riser."
    )
