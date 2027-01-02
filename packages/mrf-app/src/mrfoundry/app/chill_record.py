"""The chills that the user enters beside the casting: blocks and cylinders.

:class:`Chills` is what the panel "Chills" (:mod:`mrfoundry.app.chill_panel`) gives and what its
file holds (:mod:`mrfoundry.app.chill_file`). The sizes have the names of
``mrfoundry.core.profile.ChillRecord``, which is a chill of a catalog and has no position. The
solids come from :mod:`mrfoundry.app.chill_solids`.

All lengths are in meters and all angles in radians, in the coordinates of the casting model. A
record holds finite numbers only; whether a chill with them can exist says
:func:`mrfoundry.app.chill_geometry.chill_shape`. No size and no material has a default.

There is no Qt and no OCP here.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mrfoundry.app.gating_part_record import Vector3

__all__ = ["SHAPES", "BlockChill", "Chill", "ChillShapeName", "Chills", "CylinderChill"]

ChillShapeName = Literal["block", "cylinder"]
SHAPES: tuple[ChillShapeName, ...] = ("block", "cylinder")

_FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]
_Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]


class _Model(BaseModel):
    """Frozen model with no extra keys whose floats must be numbers and finite."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class _Chill(_Model):
    name: _Text
    material_id: _Text
    """The ID of the material in the foundry profile, as in the inputs of a simulation. Whether the
    profile has it is checked there."""
    contact_m: Vector3
    """Center of the contact face, which is the flat face toward the metal."""
    out: Vector3
    """Direction out of the metal, perpendicular to the contact face, of any length but zero."""


class BlockChill(_Chill):
    """A box. Its length and width lie in the contact face, its thickness runs along ``out``."""

    shape: Literal["block"] = "block"
    length_m: _FiniteFloat
    width_m: _FiniteFloat
    thickness_m: _FiniteFloat
    turn_rad: _FiniteFloat
    """Turn of the length about ``out``, counterclockwise seen from outside the metal, from the
    direction that :func:`mrfoundry.app.chill_geometry.unturned_direction` gives."""


class CylinderChill(_Chill):
    """A round bar that stands on the casting with one end; its length runs along ``out``."""

    shape: Literal["cylinder"] = "cylinder"
    diameter_m: _FiniteFloat
    length_m: _FiniteFloat


Chill = BlockChill | CylinderChill


class Chills(_Model):
    """The chills of one casting (version 1), in the order of the panel."""

    format_version: Literal[1] = 1
    chills: tuple[Annotated[Chill, Field(discriminator="shape")], ...] = ()
