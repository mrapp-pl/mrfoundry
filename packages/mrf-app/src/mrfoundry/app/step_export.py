"""Export of a STEP solid stored in the ``cad/`` folder of a project (``mrf export-step``).

When the solid is the one made from the STEP casting model, the model under ``input/`` is read
first: a model that is refused today stops the export, because an older version may have stored
an incomplete solid from it (#2305). The solid must also have the size of that model as it is
read today, because an older version may have stored it 1000 times too small (#2906).
The solid is read from the project with :func:`mrfoundry.cad.read_cad_solid`, checked with
OCCT's ``BRepCheck_Analyzer`` (:func:`mrfoundry.cad.is_valid`) and written with
:func:`mrfoundry.cad.write_step`, which reads the new file back and compares it with the solid
(validity, solid, shell and face counts, volume, area, center of mass and inertia matrix; see
:func:`mrfoundry.cad.verify_step_file`).
The solid is not changed: it is read in meters and written in millimeters, as every
STEP file of mrFOUNDRY.

:func:`build_checked_risers` builds the risers of a list, fused with such a solid or alone. It is
the one way to do so for ``mrf risers`` and for the export of the window
(:func:`export_loaded_risers`).

:func:`export_loaded_gating` writes the parts of a gating system
(:mod:`mrfoundry.app.gating_part_record`), each as a solid of its own, beside the casting. The
solids and the check of their contact are those of :mod:`mrfoundry.cad.gating_parts`.

Besides :mod:`mrfoundry.app.model_readers`, the bundle smoke test and
:mod:`mrfoundry.app.cli_risers` (``mrf risers``), this is the only module of ``mrf-app`` that
imports ``mrfoundry.cad`` (an allowed edge of the contract "Only mrfoundry.cad imports OCP"
in ``pyproject.toml``). ``mrf export-step`` imports this module only, so it re-exports
:class:`~mrfoundry.cad.StepError` for the CLI's error handling.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingPart,
    GatingParts,
    IngatePart,
    SpruePart,
)
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.cad import (
    STEP_SUFFIXES,
    STEP_VERIFY_RTOL,
    FilterGeometry,
    GatingPartGeometry,
    IngateGeometry,
    InvalidShapeError,
    NotClosedSolidError,
    RunnerGeometry,
    ShapeSignature,
    SprueGeometry,
    StepError,
    StepSchema,
    StepVerificationError,
    build_risers,
    casting_model_to_cad,
    compound_of,
    gating_contacts,
    gating_solids,
    is_valid,
    read_cad_solid,
    riser_solids_from_specs,
    shape_from_step_bytes,
    shape_signature,
    volume_m3,
    write_step,
)
from mrfoundry.core.risers import RiserSpec
from mrfoundry.core.units import LENGTH_UNITS, format_significant, m2_to_cm2, m3_to_cm3
from mrfoundry.project import CAD_DIR, LoadedProject, load_project, save_project

__all__ = [
    "CastingNotOneSolidError",
    "ExportedSolid",
    "GatingApartError",
    "GatingCastingError",
    "GatingPartError",
    "GatingUncheckedApartError",
    "InvalidShapeError",
    "NotClosedSolidError",
    "RiserApartError",
    "RiserBuildError",
    "RisersOverlapError",
    "StepError",
    "StepVerificationError",
    "StoredSolidSizeError",
    "build_checked_risers",
    "check_step_arguments",
    "export_loaded_gating",
    "export_loaded_risers",
    "export_loaded_solid",
    "export_project_solid",
    "read_checked_solid",
    "select_project_solid",
    "store_casting_solid",
]


class StoredSolidSizeError(StepError):
    """The solid in ``cad/`` does not have the size of the STEP model it was made from."""


class RiserBuildError(ValueError):
    """The risers of a list cannot be built, or not be fused with the casting.

    :attr:`riser` is the id of the riser concerned, or ``None`` when it is not a single one.
    """

    def __init__(self, message: str, riser: str | None = None) -> None:
        super().__init__(message)
        self.riser = riser


class CastingNotOneSolidError(RiserBuildError):
    """The casting has several solids, so it cannot be fused with risers into one."""


class RiserApartError(RiserBuildError):
    """The riser with the id :attr:`riser` does not touch the casting."""


class RisersOverlapError(RiserBuildError):
    """The risers with the ids :attr:`first` and :attr:`second` overlap."""

    def __init__(self, message: str, first: str, second: str) -> None:
        super().__init__(message)
        self.first = first
        self.second = second


class GatingPartError(ValueError):
    """The parts of a gating system cannot be written, because of the parts :attr:`parts`.

    Their names are ``sprue``, ``runner``, ``ingate_1`` and on, and ``filter``, and
    :data:`CASTING_NAME` for the casting.
    """

    def __init__(self, message: str, *parts: str) -> None:
        super().__init__(message)
        self.parts = parts


class GatingApartError(GatingPartError):
    """The parts :attr:`parts`, among them maybe the casting, touch nothing else."""


class GatingUncheckedApartError(GatingApartError):
    """The parts :attr:`parts` touch no other part, and there is no casting to check them with."""


class GatingCastingError(GatingPartError):
    """The casting has several solids, so its contact with the parts cannot be checked."""


CASTING_NAME: Final = "casting"
"""The name of the casting among the parts of a gating system."""
_ALONE: Final = re.compile(r"no contact with any other part \(.*\): (.+)$")
_PART: Final = rf"({CASTING_NAME}|sprue|runner|ingate_\d+|filter)"
_TWO_PARTS: Final = re.compile(rf"\b{_PART} and {_PART}\b")
"""Messages of :func:`mrfoundry.cad.gating_contacts`, which raises plain errors."""

_APART: Final = re.compile(r"riser '(\w+)' does not touch the casting: ")
_ONE_RISER: Final = re.compile(r"(?:fusing )?riser '(\w+)'")
_CASTING: Final = "the casting must be one valid solid"
_OVERLAP: Final = re.compile(r"riser '(\w+)' and riser '(\w+)' overlap$")
"""Messages of :mod:`mrfoundry.cad.risers`, which raises a plain ``ValueError`` for each reason."""


@dataclass(frozen=True)
class ExportedSolid:
    """What :func:`export_project_solid` wrote."""

    solid: str
    """Archive path of the solid in the project, e.g. ``"cad/casting.step"``."""
    schema: StepSchema
    volume_m3: float


def _step_solids(cad_files: dict[str, bytes]) -> list[str]:
    return [n for n in cad_files if PurePosixPath(n).suffix.lower() in STEP_SUFFIXES]


def _no_solid_reason(model_path: str | None) -> str:
    """Why a project has no STEP solid in ``cad/``, from its casting model."""
    if model_path is None:
        return "the project has no casting model"
    if PurePosixPath(model_path).suffix.lower() not in STEP_SUFFIXES:
        return f"its model {model_path!r} is not a STEP file, so it has only a surface mesh"
    return (
        f"the solid of its STEP model {model_path!r} was not stored: either the model is not a "
        "closed solid (an open shell or a surface) or it could not be stored for another reason "
        "when the project was imported (mrf import printed a warning then), or the project was "
        "made by an app version that did not store one yet"
    )


def _select_solid(names: list[str], requested: str | None, model_path: str | None) -> str:
    if requested is None:
        if not names:
            raise ValueError(
                f"the project has no STEP solid in '{CAD_DIR}': {_no_solid_reason(model_path)}"
            )
        if len(names) > 1:
            raise ValueError(
                f"the project has several solids in '{CAD_DIR}': {', '.join(names)}; "
                "choose one with --solid"
            )
        return names[0]
    name = requested if requested.startswith(CAD_DIR) else f"{CAD_DIR}{requested}"
    if name not in names:
        available = ", ".join(names) if names else "none"
        raise ValueError(
            f"the project has no solid {requested!r} in '{CAD_DIR}' (found: {available})"
        )
    return name


def select_project_solid(loaded: LoadedProject, solid: str | None = None) -> str:
    """Return the archive path of the STEP solid in ``cad/`` that ``solid`` names.

    The choice of ``mrf export-step --solid``, shared with ``mrf risers``: ``solid`` with or
    without the ``cad/`` prefix, or by default the only STEP solid of the project.

    Raises:
        ValueError: the project has no such solid, or no solid, or several and ``solid`` is
            ``None``; the message says why.
    """
    model = loaded.project.casting_model
    return _select_solid(
        _step_solids(loaded.cad_files), solid, model.path if model is not None else None
    )


def _require_readable_model(loaded: LoadedProject, name: str) -> ShapeSignature | None:
    """Measure the STEP model ``name`` was made from, as it is read today.

    A model that is refused today raises a :class:`StepError`.

    ``mrf import`` stores the solid of ``input/<file>`` as ``cad/<file>``. A reader that did not
    refuse the model yet may have left out a part of it, and the solid in ``cad/`` is then a
    sound STEP file of the wrong part, which no check of the solid alone can notice. A solid
    with another name was not made from the model, so the model is not read for it and the
    result is ``None``.
    """
    model = loaded.project.casting_model
    if model is None or name != f"{CAD_DIR}{PurePosixPath(model.path).name}":
        return None
    # The same unit rule as ``casting_model_to_cad``, which made the solid.
    assumed = model.original_units if model.original_units in LENGTH_UNITS else None
    try:
        shape = shape_from_step_bytes(
            loaded.files[model.path], assumed_unit=assumed, source=model.path
        )
    except StepError as exc:
        # The same type: the window picks its text by type.
        raise type(exc)(
            f"cannot read the casting model {model.path!r}, so the solid {name!r} made from it "
            f"may be incomplete: {exc}; nothing was written; export the model again from CAD "
            "and make a new project from it"
        ) from exc
    return shape_signature(shape)


def _require_model_size(name: str, stored: ShapeSignature, today: ShapeSignature) -> None:
    """Raise a :class:`StoredSolidSizeError` unless the solid ``name`` is as large as its model.

    ``stored`` measures the solid and ``today`` the model as it is read today.

    Before #352 a STEP file could be read 1000 times too small, and ``mrf import`` stored a
    solid of that size. It is a sound STEP file, so only the model can tell (#2906).

    Both shapes are exact (B-rep), not the surface mesh, so no chordal tolerance is involved:
    the solid was written from the model, and :data:`~mrfoundry.cad.STEP_VERIFY_RTOL` is the
    bound for the volume and area of a solid after that. The volume is compared only for a
    model with a solid: that of an open shell is not a size and may be rounding noise.
    """
    pairs = [(stored.area_m2, today.area_m2)]
    if today.solids:
        pairs.append((stored.volume_m3, today.volume_m3))
    if all(math.isclose(got, want, rel_tol=STEP_VERIFY_RTOL) for got, want in pairs):
        return
    raise StoredSolidSizeError(
        f"the solid {name!r} does not have the size of the STEP model it was made from: "
        f"volume {format_significant(m3_to_cm3(stored.volume_m3), 9)} cm3 and area "
        f"{format_significant(m2_to_cm2(stored.area_m2), 9)} cm2, but the model as read today has "
        f"{format_significant(m3_to_cm3(today.volume_m3), 9)} cm3 and "
        f"{format_significant(m2_to_cm2(today.area_m2), 9)} cm2; "
        "an earlier version may have stored the solid in the wrong size; nothing was written; "
        "create a new project from the STEP file"
    )


def read_checked_solid(loaded: LoadedProject, name: str) -> Any:
    """Read the solid ``name`` of ``cad/`` (a ``TopoDS_Shape``) after every check of an export.

    Shared by ``mrf export-step`` and ``mrf risers``, so that no STEP file is made from a solid
    that the other command refuses. ``name`` comes from :func:`select_project_solid`.

    Raises:
        InvalidShapeError, StoredSolidSizeError, StepError, OSError: as in
            :func:`export_project_solid`.
    """
    model_size = _require_readable_model(loaded, name)
    try:
        shape = read_cad_solid(loaded.files, name)
    except StepError as exc:
        # The same type with the solid's name in the message: the window picks its text by type.
        raise type(exc)(f"cannot read the solid {name!r}: {exc}") from exc
    # Before the validity check: a solid stored too small may fail it for its size alone.
    if model_size is not None:
        _require_model_size(name, shape_signature(shape), model_size)
    if not is_valid(shape):
        raise InvalidShapeError(
            f"the solid {name!r} fails the OCCT validity check (BRepCheck_Analyzer); "
            "nothing was written"
        )
    return shape


def check_step_arguments(project: Path, output: Path, *, overwrite: bool) -> None:
    """Check the paths of an export (the first errors of :func:`export_project_solid`)."""
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    if output.resolve() == project.resolve() or (
        path_exists(output) and os.path.samefile(output, project)
    ):
        raise ValueError(f"the STEP file must differ from the project file: {output}")
    # Before the check for an existing file, whose message suggests --force.
    if file_suffix(output).lower() not in STEP_SUFFIXES:
        raise ValueError(f"unknown STEP file suffix (use .step or .stp): {output}")
    if writes_to_project_name(output):
        raise ValueError(f"the STEP file is a link to a project file: {output}")
    if path_exists(output) and not overwrite:
        raise FileExistsError(f"STEP file already exists: {output} (use --force)")


def export_loaded_solid(
    loaded: LoadedProject,
    output: Path,
    schema: StepSchema = "AP214",
    solid: str | None = None,
) -> ExportedSolid:
    """Write a solid of the already loaded project to the STEP file ``output``.

    What :func:`export_project_solid` does after it read the file, so a caller that loaded
    the project once (and checked it) exports exactly that object. The paths are not
    checked here, see :func:`check_step_arguments`.

    Raises:
        ValueError: the project has no (or no such, or several) solid.
        InvalidShapeError, StoredSolidSizeError, StepError, OSError: as in
            :func:`export_project_solid`.
    """
    name = select_project_solid(loaded, solid)
    shape = read_checked_solid(loaded, name)
    write_step(shape, output, schema, verify=True)
    return ExportedSolid(solid=name, schema=schema, volume_m3=volume_m3(shape))


def _riser_build_error(error: ValueError | RuntimeError) -> RiserBuildError:
    """``error`` of the riser builder with the same message, as the class of its reason."""
    message = str(error)
    if found := _APART.match(message):
        return RiserApartError(message, found[1])
    if found := _OVERLAP.match(message):
        return RisersOverlapError(message, found[1], found[2])
    if message == _CASTING:  # it is valid, see read_checked_solid
        return CastingNotOneSolidError(message)
    found = _ONE_RISER.match(message)
    return RiserBuildError(message, found[1] if found else None)


def build_checked_risers(
    loaded: LoadedProject, specs: Sequence[RiserSpec], casting: str | None
) -> Any:
    """Build the risers ``specs`` (a ``TopoDS_Shape``), shared by ``mrf risers`` and the window.

    ``casting`` names the solid of ``cad/`` (from :func:`select_project_solid`) that they are fused
    with into one solid, after the checks of :func:`read_checked_solid`. With ``None`` the casting
    is not read, and the result is a compound of the riser solids.

    Raises:
        RiserApartError, RisersOverlapError, RiserBuildError: a riser does not touch the casting,
            two risers overlap, or they cannot be built for another reason, which includes a failed
            operation of OCCT; the message is that of :func:`mrfoundry.cad.build_risers`.
        InvalidShapeError, StoredSolidSizeError, StepError, OSError: as in
            :func:`export_project_solid`.
    """
    solid = None if casting is None else read_checked_solid(loaded, casting)
    try:
        return riser_solids_from_specs(specs) if solid is None else build_risers(solid, specs)
    except (ValueError, RuntimeError) as exc:
        raise _riser_build_error(exc) from exc


def export_loaded_risers(
    loaded: LoadedProject,
    output: Path,
    specs: Sequence[RiserSpec],
    schema: StepSchema = "AP214",
    *,
    casting: str | None,
) -> None:
    """Write the risers ``specs`` to the STEP file ``output``, fused with the casting or alone.

    ``casting`` names the solid of the casting in ``cad/``; with ``None`` the file has the risers
    alone. What ``mrf risers -o`` writes with ``--solid`` or ``--risers-only``. The paths are not
    checked here, see :func:`check_step_arguments`.

    Raises:
        ValueError: the project has no solid ``casting``, or one of the errors of
            :func:`build_checked_risers`. Nothing is written.
        InvalidShapeError, StoredSolidSizeError, StepError, OSError: as in
            :func:`export_project_solid`.
    """
    name = None if casting is None else select_project_solid(loaded, casting)
    write_step(build_checked_risers(loaded, specs, name), output, schema, verify=True)


def _part_geometry(part: GatingPart) -> GatingPartGeometry:
    if isinstance(part, SpruePart):
        return SprueGeometry(**dict(part))
    if isinstance(part, IngatePart):
        return IngateGeometry(**dict(part))
    if isinstance(part, FilterPart):
        return FilterGeometry(**dict(part))
    return RunnerGeometry(**dict(part))


def gating_part_volume_m3(part: GatingPart) -> float:
    """The volume of the solid of ``part`` alone, whatever it shares with other solids.

    Raises:
        ValueError, RuntimeError: the solid cannot be built; the message says why.
    """
    return volume_m3(_part_geometry(part).solid())


def _build_gating(parts: GatingParts) -> dict[str, Any]:
    """The solid of every part, by the names of :class:`GatingPartError`."""
    named: dict[str, GatingPart | None] = {"sprue": parts.sprue, "runner": parts.runner}
    named |= {f"ingate_{number}": part for number, part in enumerate(parts.ingates, start=1)}
    named["filter"] = parts.filter
    solids: dict[str, Any] = {}
    for name, part in named.items():
        if part is None:
            continue
        try:
            solids |= gating_solids({name: _part_geometry(part)})
        except (ValueError, RuntimeError) as exc:
            raise GatingPartError(str(exc), name) from exc
    return solids


def _connected_groups(
    names: Sequence[str], pairs: Sequence[tuple[str, str]]
) -> tuple[tuple[str, ...], ...]:
    """The groups of ``names`` that ``pairs`` connect, in the order of ``names``."""
    groups = [{name} for name in names]
    for pair in pairs:
        joined = [group for group in groups if group & set(pair)]
        groups = [group for group in groups if group not in joined]
        groups.append(set().union(*joined))
    ordered = [tuple(name for name in names if name in group) for group in groups]
    return tuple(sorted(ordered, key=lambda group: names.index(group[0])))


def _check_gating_contacts(solids: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    """Refuse a solid without contact; return the groups of solids that are connected."""
    try:
        return _connected_groups(list(solids), gating_contacts(solids))
    except ValueError as exc:
        alone = _ALONE.search(str(exc))
        if alone is None:
            raise GatingPartError(str(exc)) from exc
        apart = GatingApartError if CASTING_NAME in solids else GatingUncheckedApartError
        raise apart(str(exc), *alone[1].split(", ")) from exc
    except RuntimeError as exc:
        both = _TWO_PARTS.search(str(exc))
        raise GatingPartError(str(exc), *(both.groups() if both else ())) from exc


def export_loaded_gating(
    loaded: LoadedProject,
    output: Path,
    parts: GatingParts,
    schema: StepSchema = "AP214",
    *,
    risers: Sequence[RiserSpec] = (),
    casting: str | None,
) -> tuple[tuple[str, ...], ...]:
    """Write ``parts`` to the STEP file ``output``, each as a solid of its own.

    ``casting`` names the solid of the casting in ``cad/``, which the file then holds too, fused
    with ``risers`` as in :func:`build_checked_risers`. With ``None`` the file has the parts and the
    risers alone. The parts are neither fused with anything nor cut, so solids that share a volume
    both hold it.

    Every part must touch another part or the casting with its risers, and the casting must touch a
    part (:func:`mrfoundry.cad.gating_contacts`). Without ``casting`` only the parts are checked
    against each other. The paths are not checked here, see :func:`check_step_arguments`.

    Returns:
        The names of the parts, and :data:`CASTING_NAME`, in groups that are connected. More than
        one group means a gap between them, which is not refused.

    Raises:
        GatingApartError, GatingPartError: a part, or the casting, has no contact, or a part cannot
            be built or checked; without ``casting`` a :class:`GatingUncheckedApartError`. Nothing
            is written.
        GatingCastingError: the casting is not a single solid. Nothing is written.
        ValueError: as in :func:`export_loaded_risers`.
        InvalidShapeError, StoredSolidSizeError, StepError, OSError: as in
            :func:`export_project_solid`.
    """
    solids = _build_gating(parts)
    name = None if casting is None else select_project_solid(loaded, casting)
    others: list[Any] = []
    if risers:
        others.append(build_checked_risers(loaded, risers, name))
    elif name is not None:
        others.append(read_checked_solid(loaded, name))
    if name is None:
        groups = _check_gating_contacts(solids)
    else:
        if shape_signature(others[0]).solids != 1:
            raise GatingCastingError("the casting must be one valid solid", CASTING_NAME)
        groups = _check_gating_contacts({CASTING_NAME: others[0], **solids})
    write_step(compound_of([*others, *solids.values()]), output, schema, verify=True)
    return groups


def export_project_solid(
    project: Path,
    output: Path,
    schema: StepSchema = "AP214",
    solid: str | None = None,
    *,
    overwrite: bool = False,
) -> ExportedSolid:
    """Write a solid of the project's ``cad/`` folder to the STEP file ``output``.

    Args:
        project: The ``.mrcast`` file.
        output: The STEP file to create.
        schema: ``"AP214"`` or ``"AP242"`` (written as AP242DIS, see
            :func:`mrfoundry.cad.write_step`).
        solid: Name of the solid, with or without the ``cad/`` prefix. By default the only
            STEP solid of the project.
        overwrite: Replace ``output`` if it exists.

    Raises:
        FileNotFoundError: ``project`` does not exist.
        FileExistsError: ``output`` exists and ``overwrite`` is false.
        ValueError: ``output`` is the project file or does not end in ``.step`` or ``.stp``
            (in any case), it is a link to a ``.mrcast`` file, or
            the project has no (or no such, or several) solid.
        ProjectFileError: ``project`` cannot be read.
        InvalidShapeError: the solid fails the OCCT validity check (nothing is written).
        StoredSolidSizeError: the solid does not have the size of the STEP casting model it was
            made from, as the model is read today (nothing is written).
        StepError: the STEP casting model the solid was made from cannot be read, so the solid
            may be incomplete; or the stored solid cannot be read or written (a subclass such as
            :class:`NotClosedSolidError` is kept, with the solid's name in the message), or
            the file written differs from the solid when read back
            (:class:`~mrfoundry.cad.StepVerificationError`). The file is checked before it is
            moved into place, so ``output`` is then not created and an existing ``output``
            (``overwrite``) is left unchanged.
        OSError: ``project`` cannot be read, ``output`` cannot be written (for example no
            permission or a full disk; the error names ``output``, which is left as it was, see
            :func:`mrfoundry.cad.write_step`), or the temporary file the model or the solid is
            read through cannot be written (the message names that file, and the folder for
            temporary files if that is the cause, see :func:`mrfoundry.cad.read_cad_solid`).
    """
    check_step_arguments(project, output, overwrite=overwrite)
    return export_loaded_solid(load_project(project), output, schema, solid)


def store_casting_solid(project: Path) -> str | None:
    """Store the solid of a STEP casting model in the ``cad/`` folder of ``project``.

    This is what ``mrf import`` does after it creates the project, so that
    :func:`export_project_solid` has a solid to write. The model under ``input/`` is read
    and written with :func:`mrfoundry.cad.casting_model_to_cad`; the project is saved again
    with its provenance unchanged. Only a closed solid is stored (see
    :func:`mrfoundry.cad.is_closed_solid`): an open shell, which the OCCT validity check
    accepts, is refused. A project is rewritten from scratch on a new import
    (``--force``), so the name ``cad/<model file>`` is never taken already.

    Returns:
        The archive path of the new solid, or ``None`` when the casting model is not a
        STEP file (an STL import has no solid, only the surface mesh).

    The project is saved through a temporary file, so if any of the errors below is raised
    the project file is unchanged (it has no solid). ``mrf import`` reports them as a
    warning: the project it created is still usable.

    Raises:
        ValueError: the solid file name is taken (see :func:`mrfoundry.cad.add_cad_solid`).
        StepError: the model cannot be read or the solid cannot be written; this includes
            :class:`~mrfoundry.cad.NotClosedSolidError` for a model that is not a closed
            solid, :class:`~mrfoundry.cad.InvalidShapeError` for a solid that fails the
            OCCT validity check and :class:`~mrfoundry.cad.StepVerificationError` for a solid
            whose STEP file, read back, differs from the model (the same check as
            ``export-step``).
        ProjectFileError: the project cannot be read again, or saved (e.g.
            :class:`~mrfoundry.project.ArchiveTooLargeError` with the solid added).
        OSError: the project cannot be read or written, or a temporary file for the model or
            the solid cannot be created, written or read (for example a full disk; the message
            then names the folder for temporary files, see
            :func:`mrfoundry.cad.casting_model_to_cad`).
    """
    loaded = load_project(project)
    model = loaded.project.casting_model
    if model is None or PurePosixPath(model.path).suffix.lower() not in STEP_SUFFIXES:
        return None
    name, files = casting_model_to_cad(loaded)
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    return name
