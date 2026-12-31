"""Build the model files of a simulation from the parts of the gating system.

:func:`build_gating_models` makes one STEP file in memory for the sprue, the runner and each ingate,
with the solids of ``mrfoundry.cad.gating_parts``. The files are written as those of the risers
(:func:`mrfoundry.app.riser_bodies.write_models`).

**The filter gets no file.** Its box stands in the runner, which goes through it full of metal.

What is checked
---------------

Two solids meet as ``mrfoundry.cad.gating_contacts`` says: they have a volume or a part of a face in
common.

- With a casting that is a single closed STEP solid, a part that meets neither another part nor the
  casting is refused, and so are parts of which none meets the casting. Parts that meet each other
  but have no way through other parts to the casting are not refused, because a riser can join them;
  :attr:`GatingModels.unconnected` names them.
- Any other casting, such as one from an STL file, has only its triangles, so the parts are checked
  against each other only. :attr:`GatingModels.surface_only` says so. An ingate can still end in the
  casting, and so can a sprue without a runner and a runner that is the only part: they are not
  refused when they meet no other part, but named in :attr:`GatingModels.unattached`.

Parts that meet share a volume, and each file holds its whole part. The simulation gives a voxel to
one body only, so the metal there counts once.

The functions run in a background thread. The module has no Qt and no translated text; the message
of a :class:`GatingModelError` is in English, and its attributes name the parts for the window.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mrfoundry.app.gating_part_record import (
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.riser_bodies import name_in_file_name, read_same_casting, single_solid
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import StageReporter

if TYPE_CHECKING:
    from mrfoundry.cad import IngateGeometry, RunnerGeometry, SprueGeometry

__all__ = [
    "GatingModelError",
    "GatingModels",
    "GatingRefusal",
    "build_gating_models",
    "is_gating_file_name",
    "metal_parts",
]

_NAME_PATTERN: Final = rf"{PartKind.SPRUE}|{PartKind.RUNNER}|{PartKind.INGATE}_[1-9][0-9]*"
_CASTING: Final = "casting"


class GatingRefusal(Enum):
    """Why no models are made from the parts."""

    APART = auto()
    """The parts touch no other part, and not the casting either if that was checked."""
    CASTING_APART = auto()
    """No part touches the casting."""
    NOT_BUILT = auto()
    """The solid of a part cannot be made, or OCCT failed with the parts."""


class GatingModelError(ValueError):
    """No models are made, because of the parts with the names :attr:`parts`."""

    def __init__(self, refusal: GatingRefusal, parts: tuple[str, ...], message: str) -> None:
        super().__init__(message)
        self.refusal = refusal
        self.parts = parts


@dataclass(frozen=True, eq=False)
class GatingModels:
    """The STEP files of the parts of a gating system, not written yet."""

    parts: GatingParts
    contents: dict[str, bytes]
    """The content of the file of each part, by the names of :func:`metal_parts`."""
    surface_only: bool
    """Whether the contact with the casting was not checked, because it has only triangles."""
    unattached: tuple[str, ...]
    """With :attr:`surface_only`, the parts that touch no other part and may end in the casting."""
    unconnected: tuple[str, ...]
    """The parts that no contact joins to the casting; with :attr:`surface_only`, those that no
    contact joins to a part that may end in it."""
    project: LoadedProject
    """The project as read from its file."""


def metal_parts(parts: GatingParts) -> dict[str, SpruePart | RunnerPart | IngatePart]:
    """The parts that become bodies, by name: ``sprue``, ``runner``, ``ingate_1`` and on."""
    named: dict[str, SpruePart | RunnerPart | IngatePart] = {}
    if parts.sprue is not None:
        named[PartKind.SPRUE.value] = parts.sprue
    if parts.runner is not None:
        named[PartKind.RUNNER.value] = parts.runner
    for number, ingate in enumerate(parts.ingates, start=1):
        named[f"{PartKind.INGATE}_{number}"] = ingate
    return named


def is_gating_file_name(name: str) -> bool:
    """Whether ``name`` can be the model file of a part, for any input file."""
    part = name_in_file_name(name)
    return part is not None and re.fullmatch(_NAME_PATTERN, part) is not None


def build_gating_models(
    project: Path, held: LoadedProject, parts: GatingParts, report_stage: StageReporter
) -> GatingModels:
    """Check ``parts`` against the casting of the file ``project`` and make their STEP files.

    Args:
        project: the project that the simulation reads.
        held: the project as the window holds it; the file must hold the same casting model.
        parts: the parts, at least one besides the filter.
        report_stage: not called; every job of the window takes one.

    Raises:
        GatingModelError: a part is refused; nothing is written in any case.
        ProjectReplacedError: the file holds another casting model.
        ProjectFileError, StepError, OSError: the project, its STEP model or a temporary file
            cannot be read or written.
    """
    # Imported here: it loads OCP (about a second), which is why this runs in the job.
    from mrfoundry.cad import StepError, gating_contacts, shape_to_step_bytes

    loaded = read_same_casting(project, held)
    solids = {}
    for name, part in metal_parts(parts).items():
        try:
            solids[name] = _geometry(part).solid()
        except (ValueError, RuntimeError) as error:
            raise GatingModelError(GatingRefusal.NOT_BUILT, (name,), str(error)) from error

    casting = single_solid(loaded)
    checked = dict(solids) if casting is None else {**solids, _CASTING: casting}
    touching: set[str] = set()
    joined = {name: {name} for name in checked}  # the group of each one, shared by its members
    # Pair by pair, so that the names are known without reading the text of the error.
    for pair in itertools.combinations(checked, 2):
        try:
            gating_contacts({name: checked[name] for name in pair})
        except ValueError:  # every solid is sound, so only a missing contact is left
            continue
        except RuntimeError as error:
            names = tuple(name for name in pair if name != _CASTING)
            raise GatingModelError(GatingRefusal.NOT_BUILT, names, str(error)) from error
        touching.update(pair)
        group = joined[pair[0]] | joined[pair[1]]
        joined.update(dict.fromkeys(group, group))

    apart = [name for name in solids if name not in touching]
    unattached: tuple[str, ...] = ()
    if casting is None:
        unattached = tuple(name for name in apart if _may_end_in_casting(name, parts))
        apart = [name for name in apart if name not in unattached]
    if apart:
        message = f"no contact with any other part: {', '.join(apart)}"
        raise GatingModelError(GatingRefusal.APART, tuple(apart), message)
    if casting is not None and _CASTING not in touching:
        message = "no part has contact with the casting"
        raise GatingModelError(GatingRefusal.CASTING_APART, tuple(solids), message)

    ends = {_CASTING}
    if casting is None:
        ends = {name for name in solids if _may_end_in_casting(name, parts)}
    unconnected = tuple(name for name in solids if ends.isdisjoint(joined[name]))

    contents = {}
    for name, solid in solids.items():
        try:
            contents[name] = shape_to_step_bytes(solid, file_name=f"{name}.step")
        except (StepError, ValueError) as error:
            raise GatingModelError(GatingRefusal.NOT_BUILT, (name,), str(error)) from error
    return GatingModels(parts, contents, casting is None, unattached, unconnected, loaded)


def _geometry(
    part: SpruePart | RunnerPart | IngatePart,
) -> SprueGeometry | RunnerGeometry | IngateGeometry:
    from mrfoundry.cad import IngateGeometry, RunnerGeometry, SprueGeometry

    match part:
        case SpruePart():
            return SprueGeometry(**dict(part))
        case RunnerPart():
            return RunnerGeometry(**dict(part))
        case IngatePart():
            return IngateGeometry(**dict(part))


def _may_end_in_casting(name: str, parts: GatingParts) -> bool:
    """Whether a part can lead into the casting itself, as far as the parts tell."""
    if name == PartKind.SPRUE:
        return parts.runner is None
    return name != PartKind.RUNNER or len(metal_parts(parts)) == 1
