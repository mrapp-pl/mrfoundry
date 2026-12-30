"""``mrf export-step``: write a STEP solid stored in a project to a STEP file.

Usage::

    mrf export-step <project.mrcast> -o <out.step> [--schema AP214|AP242] [--solid NAME] [--force]

``mrf export-step`` writes a STEP solid stored in the ``cad/`` folder of the project to a
STEP file after the OCCT validity check (:mod:`mrfoundry.app.step_export`); a project that
has no such solid (an STL import, or a STEP import whose solid could not be stored) is an
error, and so is a project whose STEP model can no longer be read or has another size than the
solid made from it. The volume of the solid is printed in cm3 with the digits of ``mrf import``
(:func:`mrfoundry.app.mesh_numbers.format_quantity`). The output must end in
``.step`` or ``.stp``. It takes the STEP file with ``-o/--output``, like ``mrf import`` and
``mrf report``; the older second positional argument still works, and giving both or neither is
a usage error (exit code 2).

``cli.py`` registers the command with :func:`add_step_parser`. :mod:`mrfoundry.app.step_export`
loads OCP (about a second), so it is imported in the command, and ``mrf --help`` does not load
OCP. The module does not import Qt.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TextIO

from mrfoundry.app.cli_args import EXIT_OK, require_output_folder
from mrfoundry.core.units import m3_to_cm3

__all__ = ["add_step_parser"]


def add_step_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``export-step`` on the subparsers of the ``mrf`` parser."""
    export_step = commands.add_parser(
        "export-step",
        help="write a solid stored in a .mrcast project to a STEP file",
        description=(
            "Write a solid from the cad/ folder of the project to a STEP file, after the "
            "OCCT validity check (BRepCheck). The new file is read back and compared with "
            "the solid (validity, numbers of solids, shells and faces, volume, area, center "
            "of mass, inertia); on a mismatch nothing is written. A project imported from an STL "
            "file has no solid, nor has a STEP import whose solid could not be stored "
            "(mrf import warns then). The STEP model the solid was made from is read first; "
            "if it is refused or the solid has another size, nothing is written. AP242 is "
            "written as AP242DIS, the Draft International Standard version of AP242."
        ),
    )
    export_step.add_argument("project", help="the .mrcast project file")
    export_step.add_argument(
        "-o",
        "--output",
        dest="output_option",
        metavar="OUTPUT",
        help="the STEP file to create (.step or .stp)",
    )
    export_step.add_argument(
        "output",
        nargs="?",
        help="the STEP file to create (the older form of -o/--output; give only one of them)",
    )
    export_step.add_argument(
        "--schema",
        choices=("AP214", "AP242"),
        default="AP214",
        help="STEP application protocol (default: AP214)",
    )
    export_step.add_argument(
        "--solid",
        metavar="NAME",
        help="the solid in cad/, e.g. casting.step (default: the only solid of the project)",
    )
    export_step.add_argument(
        "--force", action="store_true", help="overwrite the STEP file if it exists"
    )
    # Bound here so _export_step reports a usage error as this subcommand, with its usage line.
    export_step.set_defaults(usage_error=export_step.error, handler=_export_step_command)


def _export_step_command(args: argparse.Namespace, out: TextIO, _err: TextIO) -> int:
    """Run ``mrf export-step`` as a ``CommandHandler`` (it writes nothing to stderr)."""
    return _export_step(args, out)


def _export_step(args: argparse.Namespace, out: TextIO) -> int:
    output = _export_step_output(args)
    # Imported here: step_export loads OCP (about a second) and mesh_numbers loads the
    # workflow package, which ``mrf --help`` does not need.
    from mrfoundry.app.mesh_numbers import format_quantity
    from mrfoundry.app.step_export import StepError, export_project_solid

    require_output_folder(output)
    try:
        exported = export_project_solid(
            Path(args.project), output, args.schema, args.solid, overwrite=args.force
        )
    except StepError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()
    print(f"wrote {output}", file=out)
    print(f"solid: {exported.solid}", file=out)
    print(f"schema: {exported.schema}", file=out)
    print("validity check: passed", file=out)
    print("read-back check: passed", file=out)
    print(f"volume: {format_quantity(m3_to_cm3(exported.volume_m3))} cm3", file=out)
    return EXIT_OK


def _export_step_output(args: argparse.Namespace) -> Path:
    """Return the STEP file of ``mrf export-step``, given with -o/--output or positionally.

    Both forms, or neither, are a usage error: argparse prints the usage and one error line
    and exits with code 2, as for any other invalid command line.
    """
    if args.output is not None and args.output_option is not None:
        args.usage_error(
            "give the STEP file either with -o/--output or as the second argument, not both"
        )
    output: str | None = args.output_option if args.output_option is not None else args.output
    if output is None:
        args.usage_error("the following arguments are required: -o/--output")
        raise AssertionError("unreachable: ArgumentParser.error exits")  # for mypy
    return Path(output)
