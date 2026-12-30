"""``mrf risers``: riser solids from a JSON file of ``RiserSpec`` records, written as STEP.

Usage::

    mrf risers <project.mrcast> <risers.json> [-o OUT.step] [--risers-only]
               [--solid NAME] [--schema AP214|AP242] [--force]

The JSON file holds a list of :class:`mrfoundry.core.risers.RiserSpec` (version 1) records,
each checked with ``RiserSpec.model_validate``. Lengths are in meters, as the spec stores
them; only the volume is printed in cm3, as ``mrf export-step`` prints it. The riser dimensions
come from the user: the command builds the solids it is given and does not size or check the
risers.

By default the risers are fused with the B-rep casting stored in the ``cad/`` folder of the
project (:func:`mrfoundry.cad.build_risers`; the casting is chosen as ``mrf export-step
--solid`` chooses it, :func:`mrfoundry.app.step_export.select_project_solid`, and passes the
same checks, :func:`mrfoundry.app.step_export.read_checked_solid`: a casting that ``mrf
export-step`` refuses gets no risers).
``--risers-only`` builds only the riser solids (:func:`mrfoundry.cad.riser_solids_from_specs`)
and does not read the casting, for a project that has no B-rep casting (an STL import).

Output, one of:

* without ``-o``: the project gets ``cad/<id>.step`` for every riser and, unless
  ``--risers-only``, ``cad/casting_with_risers.step`` for the fused solid
  (:func:`mrfoundry.cad.add_cad_solid`, which reads every file back before it is stored). A
  file of the same name is replaced only with ``--force``; the casting solid is never
  replaced, also with ``--risers-only``. Riser files of an earlier run that are not in the file
  are kept. The project is saved with its files and provenance, and ``modified_at`` is updated.
  The specs are not stored in ``project.json``. The file is read again right before it is saved,
  so what another program stored meanwhile is kept.
* with ``-o OUT.step``: one STEP file of the fused solid (or of the compound of the riser
  solids with ``--risers-only``), written with :func:`mrfoundry.cad.write_step` and read
  back as ``mrf export-step`` does. The project is not changed.

Exit codes as for the other commands: 0 success, 1 error (for example a riser that does not
touch the casting, two risers that overlap, or two risers with the same id; the line names
the riser), 2 invalid command line, which includes a riser file that is not JSON or holds a
record that is not a valid ``RiserSpec`` (the line names the record index and the field).
This module does not import Qt, and it imports ``mrfoundry.cad`` (OCP) only when it builds.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final, TextIO

from pydantic import ValidationError

from mrfoundry.app.cli_args import EXIT_OK, require_output_folder
from mrfoundry.app.path_checks import path_is_dir, path_is_file
from mrfoundry.core.risers import RiserSpec
from mrfoundry.core.units import m3_to_cm3
from mrfoundry.project import CAD_DIR, LoadedProject, load_project, save_project

__all__ = ["FUSED_SOLID_NAME", "add_risers_parser", "load_riser_specs", "run_risers"]

FUSED_SOLID_NAME: Final = f"{CAD_DIR}casting_with_risers.step"
"""Archive path of the casting fused with its risers in the project."""

_STEP_SUFFIX: Final = ".step"


class RiserFileError(ValueError):
    """The riser file is not JSON, not a list, empty, or holds an invalid record."""


def add_risers_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``risers`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "risers",
        help="build risers from a RiserSpec JSON file and write them as STEP",
        description=(
            "Build cylindrical risers from a JSON file holding a list of RiserSpec records "
            "(lengths in meters), fuse them with the B-rep casting in the cad/ folder of the "
            "project and store cad/<id>.step for each riser and cad/casting_with_risers.step "
            "in the project, or write one STEP file with -o. The riser dimensions come from "
            "the file: the program does not size risers."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file")
    parser.add_argument("risers", help="the JSON file with a list of RiserSpec records")
    parser.add_argument(
        "-o",
        "--output",
        help="write one STEP file here instead of storing the solids in the project",
    )
    parser.add_argument(
        "--risers-only",
        action="store_true",
        help=(
            "build only the riser solids, without the casting (for a project without one); "
            "not with --solid"
        ),
    )
    parser.add_argument(
        "--solid",
        metavar="NAME",
        help="the casting solid in cad/, e.g. casting.step (default: the only solid)",
    )
    parser.add_argument(
        "--schema",
        choices=("AP214", "AP242"),
        default="AP214",
        help="STEP application protocol (default: AP214)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace the output file, or riser files of the same name in the project",
    )
    # Bound here so run_risers reports a usage error as this subcommand, with its usage line.
    parser.set_defaults(usage_error=parser.error, handler=run_risers)


def _field_path(location: Sequence[int | str]) -> str:
    return ".".join(str(part) for part in location)


def _validation_text(index: int, error: ValidationError) -> str:
    """``record 0: placement.axis: Value error, ...`` for every error of one record."""
    parts = []
    for detail in error.errors():
        field = _field_path(detail["loc"])
        where = f"record {index}: {field}" if field else f"record {index}"
        parts.append(f"{where}: {detail['msg']}")
    return "; ".join(parts)


def load_riser_specs(path: Path) -> list[RiserSpec]:
    """Read a JSON file holding a list of ``RiserSpec`` records.

    Raises:
        FileNotFoundError: ``path`` does not exist.
        OSError: ``path`` cannot be read.
        RiserFileError: the file is not UTF-8 JSON, is not a non-empty list, or a record is
            not a valid ``RiserSpec``; the message names the record index and the field.
    """
    if path_is_dir(path):
        raise IsADirectoryError(f"riser file is a folder: {path}")
    if not path_is_file(path):
        raise FileNotFoundError(f"riser file not found: {path}")
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise RiserFileError(f"riser file {path} is not UTF-8 text: {exc}") from None
    except json.JSONDecodeError as exc:
        raise RiserFileError(f"riser file {path} is not valid JSON: {exc}") from None
    if not isinstance(data, list):
        raise RiserFileError(
            f"riser file {path} must hold a JSON list of RiserSpec records, "
            f"not a {type(data).__name__}"
        )
    if not data:
        raise RiserFileError(f"riser file {path} holds no riser")
    specs = []
    for index, record in enumerate(data):
        try:
            specs.append(RiserSpec.model_validate(record))
        except ValidationError as exc:
            raise RiserFileError(f"riser file {path}: {_validation_text(index, exc)}") from None
    return specs


def _require_output(project: Path, output: Path, *, overwrite: bool) -> None:
    """The path checks of ``mrf export-step`` for ``-o``."""
    from mrfoundry.app.step_export import check_step_arguments

    require_output_folder(output)
    check_step_arguments(project, output, overwrite=overwrite)


def _target_names(
    specs: Sequence[RiserSpec], casting: str | None, loaded: LoadedProject, *, overwrite: bool
) -> list[str]:
    """The archive paths to store, riser files first; checked against the project's files."""
    names = [f"{CAD_DIR}{spec.id}{_STEP_SUFFIX}" for spec in specs]
    if casting is not None:
        if FUSED_SOLID_NAME in names:
            spec = specs[names.index(FUSED_SOLID_NAME)]
            raise ValueError(
                f"riser {spec.id!r}: its file {FUSED_SOLID_NAME!r} is the name of the casting "
                "with its risers; choose another riser id"
            )
        names.append(FUSED_SOLID_NAME)
    model = loaded.project.casting_model
    # The name ``mrf import`` stores the solid of the model under; ``mrf export-step`` compares a
    # solid of that name with the model, so it is kept free also when no solid is stored.
    model_solid = None if model is None else f"{CAD_DIR}{PurePosixPath(model.path).name}"
    for name in names:
        if name == casting:
            raise ValueError(
                f"{name!r} is the casting solid and is never replaced; choose another riser "
                "id or another casting with --solid"
            )
        if name == model_solid:
            raise ValueError(
                f"{name!r} is the name of the solid of the casting model and is never replaced; "
                "choose another riser id"
            )
        if name in loaded.files and not overwrite:
            raise FileExistsError(f"project file {name!r} already exists (use --force)")
    return names


def _store_files(
    path: Path,
    loaded: LoadedProject,
    casting: str | None,
    specs: Sequence[RiserSpec],
    new_files: dict[str, bytes],
    *,
    overwrite: bool,
) -> None:
    """Add ``new_files`` to the project as it is in the file now, and save it.

    Building the risers takes a while, so the project is read again right before it is saved, as
    ``mrf set-mold`` does: what another program stored since ``loaded`` was read is kept. Another
    casting model (``ProjectMismatchError``) or another casting solid in the file is an error.
    """
    from mrfoundry.workflow import check_same_model

    current = load_project(path)
    check_same_model(current, loaded)
    if casting is not None and current.files.get(casting) != loaded.files[casting]:
        raise ValueError(
            f"the casting solid {casting!r} in the file changed while the command ran; nothing "
            "was stored: run the command again"
        )
    _target_names(specs, casting, current, overwrite=overwrite)
    modified_at = max(current.project.modified_at, datetime.now(UTC))
    save_project(
        current.project.model_copy(update={"modified_at": modified_at}),
        path,
        {**current.files, **new_files},
        provenance=current.provenance,
    )


def run_risers(args: argparse.Namespace, out: TextIO, _err: TextIO) -> int:
    """Run ``mrf risers`` and return its exit code (errors are raised, see ``cli.main``)."""
    project = Path(args.project)
    if args.risers_only and args.solid is not None:
        args.usage_error("--solid chooses the casting, which --risers-only does not read")
    try:
        specs = load_riser_specs(Path(args.risers))
    except RiserFileError as exc:
        args.usage_error(str(exc))
        raise AssertionError("unreachable: ArgumentParser.error exits") from exc  # for mypy
    output = None if args.output is None else Path(args.output)
    if output is not None:
        _require_output(project, output, overwrite=args.force)
    elif not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")

    # Imported here: mrf-cad loads OCP (about a second) and mesh_numbers loads the workflow
    # package, which the other commands do not need.
    from mrfoundry.app.mesh_numbers import format_quantity
    from mrfoundry.app.step_export import read_checked_solid, select_project_solid
    from mrfoundry.cad import (
        STEP_SUFFIXES,
        StepError,
        add_cad_solid,
        build_risers,
        riser_solids_from_specs,
        volume_m3,
        write_step,
    )

    loaded = load_project(project)
    casting_name: str | None = None
    casting = None
    if not args.risers_only:
        try:
            casting_name = select_project_solid(loaded, args.solid)
        except ValueError as exc:
            if any(
                PurePosixPath(name).suffix.lower() in STEP_SUFFIXES for name in loaded.cad_files
            ):
                raise
            raise ValueError(f"{exc}; --risers-only builds the risers without it") from exc
        try:
            casting = read_checked_solid(loaded, casting_name)
        except StepError as exc:
            raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()
    names = (
        []
        if output is not None
        else _target_names(specs, casting_name, loaded, overwrite=args.force)
    )

    try:
        shape = riser_solids_from_specs(specs) if casting is None else build_risers(casting, specs)
    except RuntimeError as exc:  # an OCCT boolean operation failed
        raise ValueError(str(exc)) from exc

    try:
        if output is not None:
            write_step(shape, output, args.schema, verify=True)
        else:
            solids = [riser_solids_from_specs([spec]) for spec in specs]
            if casting is not None:
                solids.append(shape)
            new_files: dict[str, bytes] = {}
            for name, solid in zip(names, solids, strict=True):
                new_files = add_cad_solid(new_files, name, solid, args.schema)
            _store_files(project, loaded, casting_name, specs, new_files, overwrite=args.force)
    except StepError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()
    print(f"casting: {casting_name or 'none (--risers-only)'}", file=out)
    print(f"risers: {', '.join(spec.id for spec in specs)}", file=out)
    print(f"schema: {args.schema}", file=out)
    if output is not None:
        print(f"wrote {output}", file=out)
    else:
        for name in names:
            print(f"stored {name}", file=out)
        print(f"updated {project}", file=out)
    print("read-back check: passed", file=out)
    print(f"volume: {format_quantity(m3_to_cm3(volume_m3(shape)))} cm3", file=out)
    return EXIT_OK
