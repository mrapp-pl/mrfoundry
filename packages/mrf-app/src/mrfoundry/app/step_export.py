"""Export of a STEP solid stored in the ``cad/`` folder of a project (``mrf export-step``).

The solid is read from the project with :func:`mrfoundry.cad.read_cad_solid`, checked with
OCCT's ``BRepCheck_Analyzer`` (:func:`mrfoundry.cad.is_valid`) and written with
:func:`mrfoundry.cad.write_step`, which reads the new file back and compares it with the solid
(validity, solid, shell and face counts, volume, area, center of mass and inertia matrix; see
:func:`mrfoundry.cad.verify_step_file`).
The solid is not changed: it is read in meters and written in millimeters, as every
STEP file of mrFOUNDRY.

This is the only module of ``mrf-app`` besides :mod:`mrfoundry.app.model_readers` and the
bundle smoke test that imports ``mrfoundry.cad`` (an allowed edge of the contract "Only
mrfoundry.cad imports OCP" in ``pyproject.toml``). The CLI imports this module only, so it
re-exports :class:`~mrfoundry.cad.StepError` for the CLI's error handling.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.cad import (
    STEP_SUFFIXES,
    InvalidShapeError,
    NotClosedSolidError,
    StepError,
    StepSchema,
    StepVerificationError,
    casting_model_to_cad,
    is_valid,
    read_cad_solid,
    volume_m3,
    write_step,
)
from mrfoundry.project import CAD_DIR, LoadedProject, load_project, save_project

__all__ = [
    "ExportedSolid",
    "InvalidShapeError",
    "NotClosedSolidError",
    "StepError",
    "StepVerificationError",
    "check_step_arguments",
    "export_loaded_solid",
    "export_project_solid",
    "store_casting_solid",
]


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


def check_step_arguments(project: Path, output: Path, *, overwrite: bool) -> None:
    """Check the paths of an export (the first three errors of :func:`export_project_solid`)."""
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    if output.resolve() == project.resolve() or (
        path_exists(output) and os.path.samefile(output, project)
    ):
        raise ValueError(f"the STEP file must differ from the project file: {output}")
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
        ValueError: the project has no (or no such, or several) solid, or the solid has a face
            that is not in a shell.
        InvalidShapeError, StepError, OSError: as in :func:`export_project_solid`.
    """
    model = loaded.project.casting_model
    name = _select_solid(
        _step_solids(loaded.cad_files), solid, model.path if model is not None else None
    )
    try:
        shape = read_cad_solid(loaded.files, name)
    except StepError as exc:
        # The same type with the solid's name in the message: the window picks its text by type.
        raise type(exc)(f"cannot read the solid {name!r}: {exc}") from exc
    if not is_valid(shape):
        raise InvalidShapeError(
            f"the solid {name!r} fails the OCCT validity check (BRepCheck_Analyzer); "
            "nothing was written"
        )
    write_step(shape, output, schema, verify=True)
    return ExportedSolid(solid=name, schema=schema, volume_m3=volume_m3(shape))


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
        ValueError: ``output`` is the project file, or the project has no (or no such, or
            several) solid.
        ProjectFileError: ``project`` cannot be read.
        InvalidShapeError: the solid fails the OCCT validity check (nothing is written).
        StepError: the stored solid cannot be read or written (a subclass such as
            :class:`NotClosedSolidError` is kept, with the solid's name in the message), or
            the file written differs from the solid when read back
            (:class:`~mrfoundry.cad.StepVerificationError`). The file is checked before it is
            moved into place, so ``output`` is then not created and an existing ``output``
            (``overwrite``) is left unchanged.
        OSError: ``project`` cannot be read, ``output`` cannot be written (for example no
            permission or a full disk; the error names ``output``, which is left as it was, see
            :func:`mrfoundry.cad.write_step`), or the temporary file the solid is read through
            cannot be written (the message names the solid and the folder for temporary files,
            see :func:`mrfoundry.cad.read_cad_solid`).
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
            names the folder for temporary files, see :func:`mrfoundry.cad.casting_model_to_cad`).
    """
    loaded = load_project(project)
    model = loaded.project.casting_model
    if model is None or PurePosixPath(model.path).suffix.lower() not in STEP_SUFFIXES:
        return None
    name, files = casting_model_to_cad(loaded)
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    return name
