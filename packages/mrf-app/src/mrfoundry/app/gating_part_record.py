"""The parts of a gating system that the user enters: sprue, runner, ingates and filter.

:class:`GatingParts` is what the panel "Gating system" (:mod:`mrfoundry.app.gating_parts_panel`)
gives and what its file holds (:mod:`mrfoundry.app.gating_parts_file`). Every part has the fields of
the dataclass of the same shape in ``mrfoundry.cad.gating_parts``, with the same meaning, so a part
can be built there with ``SprueGeometry(**dict(part))``. That module loads OCP, which the window
must not wait for, so nothing here imports it.

All lengths are in meters and all angles in radians, in the coordinates of the casting model. A
record holds finite numbers only; whether a part with them can exist says
:func:`mrfoundry.app.gating_part_geometry.part_shape`. No size has a default.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "FilterPart",
    "GatingPart",
    "GatingParts",
    "IngatePart",
    "PartKind",
    "RunnerPart",
    "SpruePart",
    "Vector3",
]

_FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]

Vector3 = tuple[_FiniteFloat, _FiniteFloat, _FiniteFloat]
"""Three finite floats: a point or a direction in the coordinates of the casting model."""


class PartKind(StrEnum):
    """What a part is, in the order of the panel."""

    SPRUE = "sprue"
    RUNNER = "runner"
    INGATE = "ingate"
    FILTER = "filter"


class _Model(BaseModel):
    """Frozen model with no extra keys whose floats must be numbers and finite."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class SpruePart(_Model):
    """A round sprue along a straight axis from its bottom to its top."""

    kind: ClassVar[PartKind] = PartKind.SPRUE

    top_d_m: _FiniteFloat
    bottom_d_m: _FiniteFloat
    height_m: _FiniteFloat
    bottom_m: Vector3
    """Center of the bottom."""
    axis: Vector3
    """Direction from the bottom to the top, of any length but zero."""


class RunnerPart(_Model):
    """A runner with a constant section along a line of straight pieces in one plane."""

    kind: ClassVar[PartKind] = PartKind.RUNNER

    points_m: tuple[Vector3, ...]
    """The line, in the middle of the base of the section."""
    up: Vector3
    """Direction of the height, perpendicular to the plane of the line."""
    width_m: _FiniteFloat
    """Width of the base."""
    height_m: _FiniteFloat
    draft_angle_rad: _FiniteFloat
    """Angle between each side and ``up``; 0 gives a rectangle."""


class IngatePart(_Model):
    """A straight ingate from a point on the runner to a point on the casting."""

    kind: ClassVar[PartKind] = PartKind.INGATE

    runner_point_m: Vector3
    casting_point_m: Vector3
    """Both points are in the middle of the base of the section."""
    runner_overlap_m: _FiniteFloat
    casting_overlap_m: _FiniteFloat
    """How far the ingate goes past each point, into the runner and into the casting."""
    up: Vector3
    """Direction of the height; its part perpendicular to the ingate is used."""
    width_m: _FiniteFloat
    height_m: _FiniteFloat
    draft_angle_rad: _FiniteFloat


class FilterPart(_Model):
    """A filter as a box. Nothing is cut out of the runner around it."""

    kind: ClassVar[PartKind] = PartKind.FILTER

    face_width_m: _FiniteFloat
    face_height_m: _FiniteFloat
    thickness_m: _FiniteFloat
    center_m: Vector3
    """Center of the box."""
    direction: Vector3
    """Direction of the metal through the filter."""
    up: Vector3
    """Direction of the face height; its part perpendicular to ``direction`` is used."""


GatingPart = SpruePart | RunnerPart | IngatePart | FilterPart


class GatingParts(_Model):
    """The parts of one gating system (version 1). A part that is not there is ``None``."""

    format_version: Literal[1] = 1
    sprue: SpruePart | None = None
    runner: RunnerPart | None = None
    ingates: tuple[IngatePart, ...] = ()
    filter: FilterPart | None = None

    @property
    def is_empty(self) -> bool:
        """Whether there is no part at all."""
        return not (self.sprue or self.runner or self.ingates or self.filter)
