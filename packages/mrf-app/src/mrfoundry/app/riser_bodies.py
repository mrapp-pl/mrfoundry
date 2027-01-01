"""Build the model files of a simulation from the list of risers, and write them all or none.

:func:`build_riser_models` makes one STEP file in memory for each
:class:`~mrfoundry.core.risers.RiserSpec`, with :func:`mrfoundry.cad.risers.geometry_from_spec` and
the solids of ``mrf-cad``. STEP, because it holds the exact cylinder and its unit: the reader of the
bodies chooses the triangles, as for every STEP model of the user. :func:`write_models` puts the
files into the folder of the input file; when one cannot be written, the files are as they were.
:mod:`mrfoundry.app.gating_bodies` does the same with the parts of the gating system and shares what
does not depend on the kind of body.

What is checked
---------------

- Two risers that overlap are refused: a boolean operation of the exact solids tells.
- A casting that is a single closed STEP solid is fused with each riser by
  :func:`mrfoundry.cad.build_risers`, which refuses a riser that does not touch the casting, or only
  along a line or at a point.
- Any other casting, such as one from an STL file, has only its triangles. A riser that no triangle
  reaches and that is not inside the metal is certainly apart (:func:`is_apart`) and is refused.
  Whether a riser that is reached meets the casting along a face is not checked, and
  :attr:`RiserModels.surface_only` says so.

The functions run in a background thread. The module has no Qt and no translated text; the message
of a :class:`RiserModelError` is in English, and its attributes name the risers for the window.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.app.input_file_replacement import Unreadable, present_bytes
from mrfoundry.app.model_readers import STEP_SUFFIXES
from mrfoundry.app.report_export import ProjectReplacedError, read_project_once, write_report_bytes
from mrfoundry.app.thermocouple_place import surface_place
from mrfoundry.core.risers import RISER_ID_PATTERN, RiserSpec
from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import ProjectMismatchError, StageReporter, check_same_model

if TYPE_CHECKING:
    from mrfoundry.cad.risers import CylinderRiserGeometry

__all__ = [
    "MODEL_FILE_UNIT",
    "ModelsNotWrittenError",
    "RiserModelError",
    "RiserModels",
    "RiserRefusal",
    "build_riser_models",
    "is_apart",
    "is_riser_file_name",
    "model_file_name",
    "name_in_file_name",
    "read_same_casting",
    "single_solid",
    "write_models",
]

MODEL_FILE_UNIT = "mm"
"""The length unit of the files, which they declare too: ``mrf-cad`` writes STEP in millimeters."""

type _Array = NDArray[np.float64]


class RiserRefusal(Enum):
    """Why no models are made from a list of risers."""

    APART = auto()
    """The riser does not touch the casting."""
    OVERLAP = auto()
    """The two risers overlap."""
    NOT_BUILT = auto()
    """The solid of the riser cannot be made, or OCCT failed with it."""


class RiserModelError(ValueError):
    """No models are made, because of the risers with the ids :attr:`risers`."""

    def __init__(self, refusal: RiserRefusal, risers: tuple[str, ...], message: str) -> None:
        super().__init__(message)
        self.refusal = refusal
        self.risers = risers


class ModelsNotWrittenError(RuntimeError):
    """The file :attr:`path` was not written; the others are as before, except :attr:`changed`."""

    def __init__(self, path: Path, reason: str, changed: tuple[Path, ...] = ()) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason
        self.changed = changed
        """The files that could not be put back; empty as a rule."""


@dataclass(frozen=True, eq=False)
class RiserModels:
    """The STEP files of a list of risers, not written yet."""

    specs: tuple[RiserSpec, ...]
    contents: tuple[bytes, ...]
    """The content of the file of each riser, in the order of :attr:`specs`."""
    surface_only: bool
    """Whether the risers were checked against the triangles of the casting only."""
    project: LoadedProject
    """The project as read from its file."""


def model_file_name(inputs_stem: str, body: str) -> str:
    """The name of the model file of the body ``body``, such as a riser with its id.

    It begins with the name of the input file, so that the lists taken into two input files of one
    folder, for example two variants of the risers, do not replace the models of each other.
    """
    return f"{inputs_stem}-{body}.step"


def name_in_file_name(name: str) -> str | None:
    """The part of ``name`` that is the body if :func:`model_file_name` gave it, else ``None``."""
    head, dash, body = name.removesuffix(".step").rpartition("-")
    return body if name.endswith(".step") and head and dash else None


def is_riser_file_name(name: str) -> bool:
    """Whether :func:`model_file_name` can have given ``name``, for any input file and riser."""
    riser_id = name_in_file_name(name)
    return riser_id is not None and re.fullmatch(RISER_ID_PATTERN, riser_id) is not None


def read_same_casting(project: Path, held: LoadedProject) -> LoadedProject:
    """Read the file ``project``, which must hold the casting model of ``held``.

    Raises:
        ProjectReplacedError: the file holds another casting model.
        ProjectFileError, OSError: the file cannot be read.
    """
    loaded, _ = read_project_once(project)
    try:
        check_same_model(loaded, held)
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error
    return loaded


def build_riser_models(
    project: Path,
    held: LoadedProject,
    mesh: SurfaceMesh,
    specs: Sequence[RiserSpec],
    report_stage: StageReporter,
) -> RiserModels:
    """Check ``specs`` against the casting of the file ``project`` and make their STEP files.

    Args:
        project: the project that the simulation reads.
        held: the project as the window holds it; the file must hold the same casting model.
        mesh: the surface of that casting model, in meters.
        specs: the risers, with different ids.
        report_stage: not called; every job of the window takes one.

    Raises:
        RiserModelError: a riser is refused; nothing is written in any case.
        ProjectReplacedError: the file holds another casting model.
        ProjectFileError, StepError, OSError: the project, its STEP model or a temporary file
            cannot be read or written.
    """
    # Imported here: they load OCP (about a second), which is why this runs in the job.
    from mrfoundry.cad import StepError, build_risers, riser_solids_from_specs, shape_to_step_bytes
    from mrfoundry.cad.risers import geometry_from_spec

    loaded = read_same_casting(project, held)
    geometries = [geometry_from_spec(spec) for spec in specs]
    solids = []
    for spec, geometry in zip(specs, geometries, strict=True):
        try:
            solids.append(geometry.solid())
        except (ValueError, RuntimeError) as error:
            raise RiserModelError(RiserRefusal.NOT_BUILT, (spec.id,), str(error)) from error
    # Pair by pair, so that the ids are known without reading the text of the error.
    for index, first in enumerate(specs):
        for second in specs[index + 1 :]:
            pair = (first.id, second.id)
            try:
                riser_solids_from_specs((first, second))
            except ValueError as error:  # both solids are sound, so only this is left
                raise RiserModelError(RiserRefusal.OVERLAP, pair, str(error)) from error
            except RuntimeError as error:
                raise RiserModelError(RiserRefusal.NOT_BUILT, pair, str(error)) from error

    casting = single_solid(loaded)
    for spec, geometry in zip(specs, geometries, strict=True):
        if casting is None:
            if is_apart(mesh, geometry):
                message = f"riser {spec.id!r}: no triangle of the casting reaches it"
                raise RiserModelError(RiserRefusal.APART, (spec.id,), message)
            continue
        try:
            build_risers(casting, (spec,))
        except ValueError as error:
            # The other reason is a union that OCCT made invalid.
            apart = "does not touch the casting" in str(error)
            refusal = RiserRefusal.APART if apart else RiserRefusal.NOT_BUILT
            raise RiserModelError(refusal, (spec.id,), str(error)) from error
        except RuntimeError as error:
            raise RiserModelError(RiserRefusal.NOT_BUILT, (spec.id,), str(error)) from error

    contents = []
    for spec, solid in zip(specs, solids, strict=True):
        try:
            contents.append(shape_to_step_bytes(solid, file_name=f"{spec.id}.step"))
        except (StepError, ValueError) as error:
            raise RiserModelError(RiserRefusal.NOT_BUILT, (spec.id,), str(error)) from error
    return RiserModels(tuple(specs), tuple(contents), casting is None, loaded)


def single_solid(loaded: LoadedProject) -> Any:
    """The casting (a ``TopoDS_Shape``) if it is a STEP model of one closed solid, else ``None``.

    It is read from the model under ``input/``, from which the simulation takes the casting too, and
    not from the copy in ``cad/``, which an older version may have stored in another size.
    """
    from mrfoundry.cad import is_closed_solid, is_valid, shape_from_step_bytes, shape_signature

    model = loaded.project.casting_model
    if model is None or PurePosixPath(model.path).suffix.lower() not in STEP_SUFFIXES:
        return None
    # The unit rule of the import, for a file that declares none.
    unit = model.original_units if model.original_units in LENGTH_UNITS else None
    shape = shape_from_step_bytes(loaded.files[model.path], assumed_unit=unit, source=model.path)
    is_one = is_closed_solid(shape) and is_valid(shape) and shape_signature(shape).solids == 1
    return shape if is_one else None


# -- a casting without a solid -----------------------------------------------------------


def is_apart(mesh: SurfaceMesh, riser: CylinderRiserGeometry) -> bool:
    """Whether the riser certainly does not touch the casting with the surface ``mesh``.

    That is so when no triangle comes within the contact tolerance of the model
    (:func:`~mrfoundry.geometry.surface_mesh.contact_tolerance_m`) to the neck or the body, and the
    riser is not inside the metal either. ``False`` does not say that they meet along a face.
    """
    tolerance_m = contact_tolerance_m(mesh.vertices_m)
    base = np.array(riser.position_m, dtype=np.float64)
    axis = np.array(riser.axis, dtype=np.float64)
    axis /= np.linalg.norm(axis)
    neck_h_m = riser.neck_h_m
    parts = [(riser.d_m, neck_h_m, neck_h_m + riser.h_m)]
    if neck_h_m > 0.0:
        parts.append((riser.neck_d_m, 0.0, neck_h_m))
    # Height along the axis, and the place across it.
    across = np.zeros(3)
    across[np.argmin(np.abs(axis))] = 1.0
    first = np.cross(across, axis)
    first /= np.linalg.norm(first)
    second = np.cross(axis, first)
    from_base_m = mesh.vertices_m - base
    corners = np.stack([from_base_m @ v for v in (first, second, axis)], axis=1)[mesh.faces]
    for d_m, low_m, high_m in parts:
        if _reaches_cylinder(
            corners, d_m / 2 + tolerance_m, low_m - tolerance_m, high_m + tolerance_m
        ):
            return False
    x, y, z = (float(part) for part in axis)
    return surface_place(mesh, riser.position_m, (x, y, z)).thickness_m == 0.0


def _reaches_cylinder(corners: _Array, radius_m: float, low_m: float, high_m: float) -> bool:
    """Whether a triangle has a point in the cylinder around the third axis.

    The part of a triangle between the two heights is a convex polygon. Seen along the axis, the
    point of it that is nearest to the axis is on its edge, or the axis goes through it. Its edges
    are parts of the edges of the triangle and the lines where the two planes cut the triangle.

    Args:
        corners: the corners of the triangles, shape ``(n, 3, 3)``.
        radius_m: the radius of the cylinder.
        low_m: the height of its lower end.
        high_m: the height of its upper end.
    """
    low, high = corners.min(axis=1), corners.max(axis=1)
    near = (low[:, 2] <= high_m) & (high[:, 2] >= low_m)
    near &= ((low[:, :2] <= radius_m) & (high[:, :2] >= -radius_m)).all(axis=1)
    corners = corners[near]
    if not len(corners):
        return False
    starts, ends = corners, np.roll(corners, -1, axis=1)
    z, rise = starts[..., 2], ends[..., 2] - starts[..., 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        at_low, at_high = (low_m - z) / rise, (high_m - z) / rise
    level = rise == 0.0
    enter = np.where(level, 0.0, np.minimum(at_low, at_high)).clip(0.0, 1.0)
    leave = np.where(level, 1.0, np.maximum(at_low, at_high)).clip(0.0, 1.0)
    between = np.where(
        level, (z >= low_m) & (z <= high_m), np.minimum(at_low, at_high) <= 1.0
    ) & np.where(level, True, np.maximum(at_low, at_high) >= 0.0)
    step = (ends - starts)[..., :2]
    first = starts[..., :2] + enter[..., None] * step
    last = starts[..., :2] + leave[..., None] * step
    if (_distance_from_axis(first, last)[between] <= radius_m).any():
        return True
    for share in (at_low, at_high):
        cut = ~level & (share >= 0.0) & (share <= 1.0)
        twice = cut.sum(axis=1) >= 2
        if not twice.any():
            continue
        points = starts[twice][..., :2] + np.where(cut, share, 0.0)[twice][..., None] * step[twice]
        order = np.argsort(~cut[twice], axis=1, kind="stable")  # the edges that are cut first
        rows = np.arange(len(points))
        # A plane through a corner cuts three edges, two of them there: every pair is looked at.
        third = np.where(cut[twice].sum(axis=1) == 3, order[:, 2], order[:, 1])
        for a, b in ((order[:, 0], order[:, 1]), (order[:, 0], third), (order[:, 1], third)):
            if (_distance_from_axis(points[rows, a], points[rows, b]) <= radius_m).any():
                return True
    return _axis_meets(corners, low_m, high_m)


def _distance_from_axis(first: _Array, last: _Array) -> _Array:
    """The distance of the origin of the plane from each line from ``first`` to ``last``."""
    step = last - first
    length2 = (step**2).sum(axis=-1)
    share = np.divide(
        -(first * step).sum(axis=-1), length2, out=np.zeros_like(length2), where=length2 > 0.0
    ).clip(0.0, 1.0)
    distance: _Array = np.linalg.norm(first + share[..., None] * step, axis=-1)
    return distance


def _axis_meets(corners: _Array, low_m: float, high_m: float) -> bool:
    """Whether the axis goes through a triangle between the two heights."""
    x, y, z = corners[..., 0], corners[..., 1], corners[..., 2]
    # Twice the area that the axis makes with the edge opposite to each corner.
    area = np.roll(x, -1, axis=1) * np.roll(y, -2, axis=1)
    area = area - np.roll(x, -2, axis=1) * np.roll(y, -1, axis=1)
    total = area.sum(axis=1)
    inside = ((area >= 0.0).all(axis=1) | (area <= 0.0).all(axis=1)) & (total != 0.0)
    height = (area[inside] * z[inside]).sum(axis=1) / total[inside]
    return bool(((height >= low_m) & (height <= high_m)).any())


# -- writing -----------------------------------------------------------------------------


def write_models(
    models: Mapping[Path, bytes], present: Mapping[Path, bytes | Unreadable | None]
) -> tuple[Path, ...]:
    """Write every file of ``models``, or leave all as they were; return those that changed.

    Args:
        models: the content for each file.
        present: what :func:`~mrfoundry.app.input_file_replacement.present_bytes` gave for each file
            just before, which is put back when a later file cannot be written.

    Raises:
        ModelsNotWrittenError: a file cannot be written, or one that is there cannot be read and so
            not be put back.
    """
    for path in models:
        before = present[path]
        if isinstance(before, Unreadable):
            raise ModelsNotWrittenError(path, str(before))
    written: list[Path] = []
    for path, content in models.items():
        if present[path] == content:
            continue
        try:
            write_report_bytes(path, content, error_prefix="")
        except (OSError, ValueError) as error:  # ValueError: a character that no path can have
            reason = (error.strerror if isinstance(error, OSError) else None) or str(error)
            changed = tuple(done for done in written if not _put_back(done, present[done]))
            raise ModelsNotWrittenError(path, reason, changed) from error
        written.append(path)
    return tuple(written)


def _put_back(path: Path, before: bytes | Unreadable | None) -> bool:
    """Give ``path`` the content it had, or remove it; return whether that was done."""
    try:
        if isinstance(before, bytes):
            write_report_bytes(path, before, error_prefix="")
        else:
            Path(os.path.realpath(path)).unlink()  # a link that led nowhere stays
    except OSError:
        return present_bytes(path) == before
    return True
