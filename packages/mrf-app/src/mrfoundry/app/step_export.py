"""Export of a STEP solid stored in the ``cad/`` folder of a project (``mrf export-step``).

The solid is read from the project with :func:`mrfoundry.cad.read_cad_solid`, checked with
OCCT's ``BRepCheck_Analyzer`` (:func:`mrfoundry.cad.is_valid`) and written with
:func:`mrfoundry.cad.write_step`. The solid is not changed: it is read in meters and
written in millimeters, as every STEP file of mrFOUNDRY.

This is the only module of ``mrf-app`` besides :mod:`mrfoundry.app.model_readers` and the
bundle smoke test that imports ``mrfoundry.cad`` (an allowed edge of the contract "Only
mrfoundry.cad imports OCP" in ``pyproject.toml``). The CLI imports this module only, so it
re-exports :class:`~mrfoundry.cad.StepError` for the CLI's error handling.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mrfoundry.cad import (
    STEP_SUFFIXES,
    StepError,
    StepSchema,
    is_valid,
    read_cad_solid,
    volume_m3,
    write_step,
)
from mrfoundry.project import CAD_DIR, load_project

__all__ = ["ExportedSolid", "StepError", "export_project_solid"]


@dataclass(frozen=True)
class ExportedSolid:
    """What :func:`export_project_solid` wrote."""

    solid: str
    """Archive path of the solid in the project, e.g. ``"cad/casting.step"``."""
    schema: StepSchema
    volume_m3: float


def _step_solids(cad_files: dict[str, bytes]) -> list[str]:
    return [n for n in cad_files if PurePosixPath(n).suffix.lower() in STEP_SUFFIXES]


def _select_solid(names: list[str], requested: str | None) -> str:
    if requested is None:
        if not names:
            raise ValueError(
                f"the project has no STEP solid in '{CAD_DIR}' (a project imported from an "
                "STL file has none, only the surface mesh)"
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
        ValueError: ``output`` is the project file, the project has no (or no such, or
            several) solid, or the solid fails the OCCT validity check.
        ProjectFileError: ``project`` cannot be read.
        StepError: the stored solid cannot be read or written.
    """
    if not project.is_file():
        raise FileNotFoundError(f"project file not found: {project}")
    if output.resolve() == project.resolve() or (
        output.exists() and os.path.samefile(output, project)
    ):
        raise ValueError(f"the STEP file must differ from the project file: {output}")
    if output.exists() and not overwrite:
        raise FileExistsError(f"STEP file already exists: {output} (use --force)")
    loaded = load_project(project)
    name = _select_solid(_step_solids(loaded.cad_files), solid)
    try:
        shape = read_cad_solid(loaded.files, name)
    except StepError as exc:
        raise ValueError(f"cannot read the solid {name!r}: {exc}") from exc
    if not is_valid(shape):
        raise ValueError(
            f"the solid {name!r} fails the OCCT validity check (BRepCheck_Analyzer); "
            "nothing was written"
        )
    write_step(shape, output, schema)
    return ExportedSolid(solid=name, schema=schema, volume_m3=volume_m3(shape))
