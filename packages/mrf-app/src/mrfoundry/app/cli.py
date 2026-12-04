"""Command-line interface ``mrf``.

Commands::

    mrf import <model.stl|model.step> [--unit mm|cm|m|in] -o <project.mrcast>
    mrf info <project.mrcast>

The CLI lives in ``mrf-app``, the top layer, which may use every package below it. It
reads STEP through the reader that ``mrf-cad`` (a dependency of ``mrf-app``) declares as
a plugin of the geometry reader registry, so no static import of ``mrfoundry.cad`` (and
therefore of OCP) is needed here. This module does not import Qt, so it runs without a
display.

Values are printed in SI units (meters), the same units the project stores.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, TextIO

from mrfoundry.core.units import LENGTH_UNITS
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    installed_reader_registry,
)
from mrfoundry.project import ProjectFileError, load_project
from mrfoundry.workflow import (
    ImportResult,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

__all__ = ["DEFAULT_MESH_UNIT", "build_registry", "main"]

DEFAULT_MESH_UNIT: Final = "mm"
"""Length unit assumed for files without units (STL) when ``--unit`` is not given."""

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_USAGE: Final = 2


def build_registry() -> ReaderRegistry:
    """Return a reader registry with every installed format (STL, and STEP from mrf-cad)."""
    return installed_reader_registry()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "import":
            return _import(args, sys.stdout, sys.stderr)
        return _info(args, sys.stdout, sys.stderr)
    except (OSError, ValueError, ModelImportError, ProjectFileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mrf", description="mrFOUNDRY Cast Design")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    importer = commands.add_parser(
        "import",
        help="import a casting model (STL or STEP) into a new .mrcast project",
        description=(
            "Import a casting model into a new .mrcast project. STEP files declare their "
            f"length unit; STL files do not, so --unit is assumed '{DEFAULT_MESH_UNIT}' "
            "when not given."
        ),
    )
    importer.add_argument("model", help="the STL or STEP file")
    importer.add_argument(
        "--unit",
        choices=LENGTH_UNITS,
        help=f"length unit of an STL file (default: {DEFAULT_MESH_UNIT})",
    )
    importer.add_argument(
        "-o", "--output", required=True, help="the .mrcast project file to create"
    )
    importer.add_argument("--name", help="project name (default: the model file name)")
    importer.add_argument(
        "--force", action="store_true", help="overwrite the project file if it exists"
    )

    info = commands.add_parser("info", help="show the content of a .mrcast project")
    info.add_argument("project", help="the .mrcast project file")
    return parser


def _import(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    model, output = Path(args.model), Path(args.output)
    if not model.is_file():
        raise FileNotFoundError(f"casting model file not found: {model}")
    if output.exists() and not args.force:
        raise FileExistsError(f"project file already exists: {output} (use --force)")
    registry = build_registry()
    unit: str | None = args.unit
    if unit is None and not registry.reader_for(model).declares_units:
        unit = DEFAULT_MESH_UNIT
        print(
            f"note: {model.name} carries no length unit; assuming '{unit}' (use --unit)",
            file=err,
        )
    result = import_casting_model(model, unit, registry)
    _print_warnings(result, err)
    project = create_project_from_import(result, output, name=args.name, overwrite=args.force)
    print(f"created {output}", file=out)
    print(f"project: {project.name}", file=out)
    _print_model(result, out)
    return EXIT_OK


def _info(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    loaded = load_project(args.project)
    project = loaded.project
    print(f"project: {project.name}", file=out)
    print(f"schema version: {project.schema_version}", file=out)
    print(f"units: {project.units}", file=out)
    print(f"created: {project.created_at.isoformat()}", file=out)
    print(f"modified: {project.modified_at.isoformat()}", file=out)
    reference = project.casting_model
    if reference is None:
        print("casting model: none", file=out)
    else:
        print(f"casting model: {reference.path}", file=out)
        print(f"original unit: {reference.original_units}", file=out)
        print(f"scale to m: {reference.scale_to_m:.12g}", file=out)
        result = import_casting_model_from_project(loaded, build_registry())
        _print_warnings(result, err)
        _print_model(result, out)
    for step in loaded.provenance.steps:
        print(f"provenance: {step.name} at {step.timestamp.isoformat()}", file=out)
    return EXIT_OK


def _print_model(result: ImportResult, out: TextIO) -> None:
    mesh = result.mesh
    extent_m = mesh.extent_m
    print(f"reader: {result.reader}", file=out)
    print(f"source unit: {result.source_unit}", file=out)
    print(
        f"size: {extent_m[0]:.6g} x {extent_m[1]:.6g} x {extent_m[2]:.6g} m",
        file=out,
    )
    print(f"triangles: {len(mesh.faces)}", file=out)
    watertight = mesh.is_watertight
    print(f"watertight: {'yes' if watertight else 'no'}", file=out)
    if watertight:
        print(f"volume: {mesh.volume_m3:.6g} m3", file=out)


def _print_warnings(result: ImportResult, err: TextIO) -> None:
    for warning in result.warnings:
        print(f"warning: {warning.message}", file=err)


if __name__ == "__main__":
    raise SystemExit(main())
