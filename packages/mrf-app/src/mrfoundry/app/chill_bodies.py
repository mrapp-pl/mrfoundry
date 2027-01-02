"""Build the model files of a simulation from the chills of the panel "Chills".

:func:`build_chill_models` makes one STEP file in memory for each chill, with the solids of
:mod:`mrfoundry.app.chill_solids`. The files are written as those of the risers
(:func:`mrfoundry.app.riser_bodies.write_models`).

What is checked
---------------

- Two chills that overlap are refused. Chills that only touch, such as two blocks side by side, are
  not: :data:`_TOUCH_M` or the contact tolerance of the casting, whichever is larger, tells the two
  cases apart.
- A chill that certainly does not touch the casting is refused. It touches when a triangle of the
  casting comes within that tolerance, also only along a line or at a point: a flat chill on a round
  casting does no more, and the simulation shows that gap as well as it can and warns. A chill that
  no triangle reaches is compared with the exact solid too, if the casting is a single closed STEP
  solid, because the triangles lie a little inside a round surface.
- A chill that reaches into the metal is not refused. The simulation gives the shared voxels to the
  metal, and warns when they are more than a small share of the chill.

The functions run in a background thread. The module has no Qt and no translated text; the message
of a :class:`ChillModelError` is in English, and its attributes name the chills for the window.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.app.chill_geometry import length_direction
from mrfoundry.app.chill_record import BlockChill, Chill, CylinderChill
from mrfoundry.app.gating_part_geometry import SAME_POINT_M, _unit
from mrfoundry.app.riser_bodies import (
    is_apart,
    name_in_file_name,
    read_same_casting,
    single_solid,
)
from mrfoundry.app.thermocouple_place import surface_place
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import StageReporter

if TYPE_CHECKING:
    from mrfoundry.app.gating_part_record import Vector3

__all__ = [
    "ChillModelError",
    "ChillModels",
    "ChillRefusal",
    "build_chill_models",
    "chill_file_words",
    "is_chill_file_name",
]

_FILE_WORD: Final = "chill_"
"""The word for a chill in the name of its file begins with this."""
_TOUCH_M: Final = 10.0 * SAME_POINT_M
"""Two chills that share less than this across their common face only touch. OCCT takes a gap of a
few times its tolerance as closed, so this is well above it. A numerical tolerance."""

type _Array = NDArray[np.float64]


class ChillRefusal(Enum):
    """Why no models are made from the chills."""

    APART = auto()
    """The chill does not touch the casting."""
    OVERLAP = auto()
    """The two chills overlap."""
    NOT_BUILT = auto()
    """The solid of the chill cannot be made, or OCCT failed with it."""


class ChillModelError(ValueError):
    """No models are made, because of the chills with the names :attr:`chills`."""

    def __init__(self, refusal: ChillRefusal, chills: tuple[str, ...], message: str) -> None:
        super().__init__(message)
        self.refusal = refusal
        self.chills = chills


@dataclass(frozen=True, eq=False)
class ChillModels:
    """The STEP files of the chills, not written yet."""

    chills: tuple[Chill, ...]
    contents: tuple[bytes, ...]
    """The content of the file of each chill, in the order of :attr:`chills`."""
    project: LoadedProject
    """The project as read from its file."""


def chill_file_words(names: Iterable[str]) -> list[str]:
    """The word for each chill in the name of its model file, from its name.

    The user chooses the names, so a character that is no letter, digit or underscore becomes an
    underscore. The words differ also on a system that ignores the case of file names.
    """
    words: list[str] = []
    used: set[str] = set()
    for name in names:
        word = re.sub(r"\W", "_", unicodedata.normalize("NFC", name))
        if not word.startswith(_FILE_WORD):
            word = _FILE_WORD + word
        numbered = (f"{word}_{number}" for number in itertools.count(2))
        free = next(w for w in itertools.chain([word], numbered) if w.casefold() not in used)
        used.add(free.casefold())
        words.append(free)
    return words


def is_chill_file_name(name: str) -> bool:
    """Whether ``name`` can be the model file of a chill, for any input file."""
    word = name_in_file_name(name)
    return word is not None and re.fullmatch(rf"{_FILE_WORD}\w+", word) is not None


def build_chill_models(
    project: Path,
    held: LoadedProject,
    mesh: SurfaceMesh,
    chills: Sequence[Chill],
    report_stage: StageReporter,
) -> ChillModels:
    """Check ``chills`` against the casting of the file ``project`` and make their STEP files.

    Args:
        project: the project that the simulation reads.
        held: the project as the window holds it; the file must hold the same casting model.
        mesh: the surface of that casting model, in meters.
        chills: the chills, with different names.
        report_stage: not called; every job of the window takes one.

    Raises:
        ChillModelError: a chill is refused; nothing is written in any case.
        ProjectReplacedError: the file holds another casting model.
        ProjectFileError, StepError, OSError: the project, its STEP model or a temporary file
            cannot be read or written.
    """
    # Imported here: they load OCP (about a second), which is why this runs in the job.
    from mrfoundry.app.chill_solids import chill_geometry
    from mrfoundry.cad import StepError, shape_to_step_bytes, solid_distance_m

    loaded = read_same_casting(project, held)
    solids = []
    for chill in chills:
        try:
            solids.append(chill_geometry(chill).solid())
        except (ValueError, RuntimeError) as error:
            raise ChillModelError(ChillRefusal.NOT_BUILT, (chill.name,), str(error)) from error

    tolerance_m = contact_tolerance_m(mesh.vertices_m)
    touch_m = max(tolerance_m, _TOUCH_M)
    for (first, _), (second, solid) in itertools.combinations(zip(chills, solids, strict=True), 2):
        # Without its skin, the first chill meets the second one only if they share a volume.
        if _meets(_shrunk(first, touch_m), solid, (first.name, second.name)):
            message = f"the chills {first.name!r} and {second.name!r} overlap"
            raise ChillModelError(ChillRefusal.OVERLAP, (first.name, second.name), message)

    unreached = [
        (chill, solid)
        for chill, solid in zip(chills, solids, strict=True)
        if _is_apart(mesh, chill, tolerance_m)
    ]
    casting = single_solid(loaded) if unreached else None
    for chill, solid in unreached:
        try:
            is_apart_too = casting is None or solid_distance_m(solid, casting) > touch_m
        except RuntimeError as error:
            raise ChillModelError(ChillRefusal.NOT_BUILT, (chill.name,), str(error)) from error
        if is_apart_too:
            message = f"the chill {chill.name!r} does not touch the casting"
            raise ChillModelError(ChillRefusal.APART, (chill.name,), message)

    contents = []
    for chill, solid in zip(chills, solids, strict=True):
        try:
            contents.append(shape_to_step_bytes(solid, file_name="chill.step"))
        except (StepError, ValueError) as error:
            raise ChillModelError(ChillRefusal.NOT_BUILT, (chill.name,), str(error)) from error
    return ChillModels(tuple(chills), tuple(contents), loaded)


def _shrunk(chill: Chill, by_m: float) -> Chill:
    """``chill`` with every face moved inward by ``by_m``."""
    contact_m = np.array(chill.contact_m) + by_m * _unit("out", chill.out)
    x, y, z = contact_m.tolist()
    sizes = (
        ("length_m", "width_m", "thickness_m")
        if isinstance(chill, BlockChill)
        else ("diameter_m", "length_m")
    )
    changes: dict[str, object] = {name: getattr(chill, name) - 2.0 * by_m for name in sizes}
    return chill.model_copy(update={**changes, "contact_m": (x, y, z)})


def _meets(chill: Chill, solid: Any, names: tuple[str, ...]) -> bool:
    """Whether ``chill`` has a volume or a part of a face in common with the valid ``solid``.

    Raises:
        ChillModelError: that cannot be told; it has the names ``names``.
    """
    from mrfoundry.app.chill_solids import chill_geometry
    from mrfoundry.cad import gating_contacts

    try:
        own = chill_geometry(chill).solid()
    except (ValueError, RuntimeError) as error:
        raise ChillModelError(ChillRefusal.NOT_BUILT, names, str(error)) from error
    try:
        gating_contacts({"the chill": own, "the other solid": solid})
    except ValueError:  # both solids are sound, so only a missing contact is left
        return False
    except RuntimeError as error:
        raise ChillModelError(ChillRefusal.NOT_BUILT, names, str(error)) from error
    return True


def _is_apart(mesh: SurfaceMesh, chill: Chill, tolerance_m: float) -> bool:
    """Whether no triangle of ``mesh`` reaches the chill, and it is not inside the metal either."""
    from mrfoundry.cad.risers import CylinderRiserGeometry

    x, y, z = _unit("out", chill.out).tolist()
    out: Vector3 = (x, y, z)
    if isinstance(chill, CylinderChill):
        d_m = chill.diameter_m
        return is_apart(
            mesh, CylinderRiserGeometry(d_m, chill.length_m, d_m, 0.0, chill.contact_m, out)
        )
    along = np.array(length_direction(out, chill.turn_rad))
    axes = np.stack([along, np.cross(out, along), out])
    sizes_m = np.array([chill.length_m, chill.width_m, chill.thickness_m])
    center_m = np.array(chill.contact_m) + chill.thickness_m / 2.0 * np.array(out)
    corners_m = ((mesh.vertices_m - center_m) @ axes.T)[mesh.faces]
    if _reaches_box(corners_m, sizes_m / 2.0 + tolerance_m):
        return False
    return surface_place(mesh, chill.contact_m, out).thickness_m == 0.0


def _reaches_box(corners_m: _Array, half_m: _Array) -> bool:
    """Whether a triangle has a point in the box around the origin, along the three axes.

    Two convex bodies are apart exactly when a plane separates them. For a triangle and a box it is
    enough to look along the axes of the box, across the triangle, and along the cross product of
    each axis with each edge.

    Args:
        corners_m: the corners of the triangles, shape ``(n, 3, 3)``.
        half_m: half the size of the box along each axis.
    """
    low_m, high_m = corners_m.min(axis=1), corners_m.max(axis=1)
    corners_m = corners_m[((low_m <= half_m) & (high_m >= -half_m)).all(axis=1)]
    if not len(corners_m):
        return False
    edges = np.roll(corners_m, -1, axis=1) - corners_m
    across = np.cross(edges[:, 0], edges[:, 1])[:, None]
    along_edges = np.cross(edges[:, :, None], np.eye(3)).reshape(-1, 9, 3)
    directions = np.concatenate([across, along_edges], axis=1)
    places = np.einsum("nak,nck->nac", directions, corners_m)
    reach = np.abs(directions) @ half_m
    separated = (places.min(axis=2) > reach) | (places.max(axis=2) < -reach)
    return bool((~separated.any(axis=1)).any())
