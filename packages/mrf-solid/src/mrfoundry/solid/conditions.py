"""Inputs of a solidification run besides the domain and the materials (ADR 0014).

Outer faces
-----------

A cell face is an *outer* face when no cell of the domain lies behind it: it is on a side of
the box, or the cell behind it has the material ID 0. :class:`OuterConditions` says what
happens there, per :class:`Side`:

* :class:`Adiabatic`: no heat passes. Mold cells have it on every side without a condition.
* :class:`SymmetryPlane`: the box ends there because the other half is the mirror image. No heat
  passes, as with :class:`Adiabatic`, but the side is not an end of the mold box and metal
  there is not an open surface.
* :class:`PrescribedTemperature`: the face itself is held at a temperature.
* :class:`Convection`: heat passes to an environment through a heat transfer coefficient. The
  coefficient needs a source; there is no default.

An outer face of a **metal** cell is an open metal surface, such as the top of a riser. It has
no default at all: the run refuses it until the user gives a condition, either for the side or
for every open metal surface at once (``open_metal``, which wins over the side unless that is a
symmetry plane).

Initial state
-------------

:class:`InstantFill` puts all metal at the pouring temperature and all mold cells at the mold
temperature at time zero. The heat lost while the mold fills is ignored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import pairwise
from types import MappingProxyType
from typing import Any, Final

from mrfoundry.solid._arrays import checked_finite, checked_positive

__all__ = [
    "DEFAULT_SAFETY_FACTOR",
    "Adiabatic",
    "Convection",
    "InstantFill",
    "OuterCondition",
    "OuterConditions",
    "PrescribedTemperature",
    "RunSettings",
    "Side",
    "SymmetryPlane",
    "Thermocouple",
]

DEFAULT_SAFETY_FACTOR: Final = 0.5
"""Time step over the step limit, when the caller gives neither. A numerical parameter.

Derived: up to factor 1 a cell stays in the range of its own old temperature, those of its
neighbors and the outer temperatures, but near 1 it can swing inside that range from step to step.
With the conductances held constant over a step, the eigenvalues that multiply a disturbance are
real and lie from ``1 - 2 * factor`` to 1 (Gershgorin circles, TODO(source)), so up to 0.5 none is
negative. This does not cover a conductivity that changes several times over within the temperature
difference of two neighboring cells: such a cell can swing at 0.5 too, still inside the range. The
tests show the swing at 1, its absence at 0.5, and that halving the factor again changes the
solidification times by less than halving the voxel does."""


class Side(StrEnum):
    """Where an outer face lies."""

    X_MIN = "x_min"
    X_MAX = "x_max"
    Y_MIN = "y_min"
    Y_MAX = "y_max"
    Z_MIN = "z_min"
    Z_MAX = "z_max"
    OUTSIDE = "outside"
    """Towards a cell inside the box that is not in the domain (material ID 0)."""


@dataclass(frozen=True)
class Adiabatic:
    """No heat passes through the face."""

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {"kind": "adiabatic"}


@dataclass(frozen=True)
class SymmetryPlane:
    """No heat passes, because the model goes on as its mirror image behind the face.

    Only for a side of the box (``Side.X_MIN`` to ``Side.Z_MAX``). The run cannot check that the
    casting is symmetric: on any other side this condition hides that the mold box is too
    small or that metal is open.
    """

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {"kind": "symmetry_plane"}


@dataclass(frozen=True)
class PrescribedTemperature:
    """The face is held at a temperature. Meant for verification cases."""

    temperature_k: float

    def __post_init__(self) -> None:
        value = checked_positive(self.temperature_k, "temperature_k")
        object.__setattr__(self, "temperature_k", value)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {"kind": "prescribed_temperature", "temperature_k": self.temperature_k}


@dataclass(frozen=True)
class Convection:
    """Heat passes to an environment through a heat transfer coefficient.

    Attributes:
        heat_transfer_coefficient_w_per_m2_k: the coefficient, above zero.
        environment_temperature_k: temperature of the environment.
        source: where the coefficient comes from. ``"TODO(source)"`` is accepted and gives the
            result a ``missing_source`` warning.
    """

    heat_transfer_coefficient_w_per_m2_k: float
    environment_temperature_k: float
    source: str

    def __post_init__(self) -> None:
        for name in ("heat_transfer_coefficient_w_per_m2_k", "environment_temperature_k"):
            object.__setattr__(self, name, checked_positive(getattr(self, name), name))
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("a heat transfer coefficient needs a source")

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "kind": "convection",
            "heat_transfer_coefficient_w_per_m2_k": self.heat_transfer_coefficient_w_per_m2_k,
            "environment_temperature_k": self.environment_temperature_k,
            "source": self.source,
        }


type OuterCondition = Adiabatic | SymmetryPlane | PrescribedTemperature | Convection


@dataclass(frozen=True)
class OuterConditions:
    """The conditions on the outer faces of a run (module docstring).

    Attributes:
        sides: condition per side, for the mold and the metal cells there.
        open_metal: condition of every outer face of a metal cell, on any side but a symmetry
            plane.
    """

    # Without a part in the hash, because a mapping has none; equality still compares it.
    sides: Mapping[Side, OuterCondition] = field(default_factory=dict, hash=False)
    open_metal: OuterCondition | None = None

    def __post_init__(self) -> None:
        sides = {Side(side): condition for side, condition in self.sides.items()}
        given = [*sides.values(), *([] if self.open_metal is None else [self.open_metal])]
        for condition in given:
            if not isinstance(
                condition, Adiabatic | SymmetryPlane | PrescribedTemperature | Convection
            ):
                raise TypeError(f"{condition!r} is not a condition of an outer face")
        if isinstance(sides.get(Side.OUTSIDE), SymmetryPlane) or isinstance(
            self.open_metal, SymmetryPlane
        ):
            raise ValueError("only a side of the box can be a symmetry plane")
        object.__setattr__(self, "sides", MappingProxyType(sides))

    def __reduce__(self) -> tuple[Any, ...]:
        """Pickle and copy through the constructor: the read-only view itself cannot be pickled."""
        return type(self), (dict(self.sides), self.open_metal)

    def of(self, side: Side, *, metal: bool) -> OuterCondition | None:
        """The condition of the faces of one side; ``None`` for metal without a condition."""
        if metal and not isinstance(self.sides.get(side), SymmetryPlane):
            return self.open_metal if self.open_metal is not None else self.sides.get(side)
        return self.sides.get(side, Adiabatic())

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "sides": {side.value: self.sides[side].to_provenance() for side in sorted(self.sides)},
            "open_metal": None if self.open_metal is None else self.open_metal.to_provenance(),
        }


@dataclass(frozen=True)
class InstantFill:
    """All metal at one temperature and all mold cells at another at time zero.

    Attributes:
        pour_temperature_k: temperature of casting, risers and gating; above the liquidus.
        mold_temperature_k: temperature of sand, chills and sleeves.
    """

    pour_temperature_k: float
    mold_temperature_k: float

    def __post_init__(self) -> None:
        for name in ("pour_temperature_k", "mold_temperature_k"):
            object.__setattr__(self, name, checked_positive(getattr(self, name), name))

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "kind": "instant_fill",
            "pour_temperature_k": self.pour_temperature_k,
            "mold_temperature_k": self.mold_temperature_k,
        }


@dataclass(frozen=True)
class RunSettings:
    """How long a run goes, what it stores and its time step.

    Attributes:
        end_time_s: the run ends at this time.
        output_times_s: times at which the fields are stored, strictly increasing, from 0 to
            ``end_time_s``. They do not change the steps of the run. The state at the end of
            the run is always stored as well.
        safety_factor: time step over the step limit, above 0 and at most 1. Without it and
            without ``time_step_s`` it is :data:`DEFAULT_SAFETY_FACTOR`.
        time_step_s: the time step itself, instead of a safety factor. A step above the limit
            is an error of the run.
        stop_when_solid: end the run after the step in which the last metal cell becomes fully
            solid. Output times after that are left out.
        long_mold_steps: take longer steps in the mold away from the metal, where that saves time
            (:mod:`mrfoundry.solid.long_steps`). ``False`` gives all cells the same steps.
    """

    end_time_s: float
    output_times_s: Sequence[float] = ()
    safety_factor: float | None = None
    time_step_s: float | None = None
    stop_when_solid: bool = False
    long_mold_steps: bool = True

    def __post_init__(self) -> None:
        end = checked_positive(self.end_time_s, "end_time_s")
        times = tuple(checked_finite(at, "output_times_s") for at in self.output_times_s)
        if any(later <= earlier for earlier, later in pairwise(times)):
            raise ValueError("output_times_s must be strictly increasing")
        if times and not (times[0] >= 0.0 and times[-1] <= end):
            raise ValueError(f"output_times_s must lie from 0 to end_time_s ({end} s)")
        if self.safety_factor is not None and self.time_step_s is not None:
            raise ValueError("give either safety_factor or time_step_s, not both")
        if self.safety_factor is not None:
            factor = checked_positive(self.safety_factor, "safety_factor")
            if factor > 1.0:
                raise ValueError(f"safety_factor must be at most 1, not {factor}")
            object.__setattr__(self, "safety_factor", factor)
        if not isinstance(self.stop_when_solid, bool):
            raise TypeError(f"stop_when_solid must be a bool, not {self.stop_when_solid!r}")
        if not isinstance(self.long_mold_steps, bool):
            raise TypeError(f"long_mold_steps must be a bool, not {self.long_mold_steps!r}")
        if self.time_step_s is not None:
            step = checked_positive(self.time_step_s, "time_step_s")
            object.__setattr__(self, "time_step_s", step)
        object.__setattr__(self, "end_time_s", end)
        object.__setattr__(self, "output_times_s", times)


@dataclass(frozen=True)
class Thermocouple:
    """A point where the run records the temperature of every step.

    Attributes:
        name: name of the curve, unique within a run.
        position_m: x, y and z in the coordinates of the model.
    """

    name: str
    position_m: tuple[float, float, float]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"a thermocouple needs a name, got {self.name!r}")
        position = tuple(checked_finite(value, "position_m") for value in self.position_m)
        if len(position) != 3:
            raise ValueError(f"position_m must be three coordinates, got {len(position)}")
        object.__setattr__(self, "position_m", position)
