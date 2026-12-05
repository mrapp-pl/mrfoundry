"""Checker for material data (run as ``uv run python tools/check_materials.py``).

By default it checks the public layer ``data/materials/*.toml``. With ``--path DIR --user-layer``
it checks a user/foundry directory on the user's own computer.

The check fails (exit code 1) when:

- the directory or the BibTeX file is missing,
- a file is not valid TOML or fails the schema in :mod:`mrfoundry.core.materials` (unknown
  property, non-SI or wrong unit, missing qualifier, value outside its validity range, table
  temperatures not strictly increasing, both thermal models, missing provenance metadata,
  confidence above the ceiling of its origin, ...),
- a material id is defined twice,
- a ``bibtex_key`` is not in ``docs/theory/refs.bib``,
- an entry still has ``source = "TODO(source)"``, unless ``--allow-todo`` is given,
- in the public layer: an entry has no source, or declares a data license. Values derived from
  licensed databases (for example ODbL) stay out of the public repo until the license question
  is settled (ADR 0002, ADR 0009).

Exit code 0 means every material passed. Exit code 2 means wrong command-line arguments.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from mrfoundry.core.bibtex import load_bibtex_keys
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.materials import MaterialLoadError, load_material_file

__all__ = ["PUBLIC_LAYER_LICENSES", "CheckReport", "check_materials", "main"]

MATERIALS_DIR_RELATIVE = Path("data") / "materials"
BIBTEX_FILE_RELATIVE = Path("docs") / "theory" / "refs.bib"

PUBLIC_LAYER_LICENSES: frozenset[str] = frozenset()
"""Data licenses accepted in the public layer: none until the lawyer decides (ADR 0002)."""


@dataclass
class CheckReport:
    """Outcome of :func:`check_materials`."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    file_count: int = 0
    material_count: int = 0
    entry_count: int = 0

    @property
    def ok(self) -> bool:
        """Whether no errors were found (warnings are allowed)."""
        return not self.errors


def check_materials(
    materials_dir: Path,
    bibtex_path: Path,
    *,
    allow_todo: bool = False,
    public_layer: bool = True,
) -> CheckReport:
    """Check every ``*.toml`` file in ``materials_dir``; all files are checked, all errors listed.

    Args:
        materials_dir: directory with one material per file.
        bibtex_path: BibTeX file the source keys must exist in.
        allow_todo: report ``TODO(source)`` as a warning instead of an error.
        public_layer: apply the public-layer rules (a source on every entry, no data license).
    """
    report = CheckReport()
    if not materials_dir.is_dir():
        report.errors.append(f"{materials_dir}: materials directory does not exist")
        return report
    bibtex_keys: frozenset[str] | None = None
    try:
        bibtex_keys = load_bibtex_keys(bibtex_path)
    except OSError as error:
        report.errors.append(f"{bibtex_path}: cannot read BibTeX file: {error}")

    origins: dict[str, Path] = {}
    for path in sorted(materials_dir.glob("*.toml")):
        report.file_count += 1
        try:
            material = load_material_file(path)
        except MaterialLoadError as error:
            report.errors.append(str(error))
            continue
        report.material_count += 1
        if material.id in origins:
            report.errors.append(
                f"{path}: material id {material.id!r} is already defined in {origins[material.id]}"
            )
        else:
            origins[material.id] = path
        for entry in material.entries:
            report.entry_count += 1
            where = f"{path}: {material.id}: {' '.join(entry.key)}"
            if entry.needs_source:
                message = f"{where}: source is {TODO_SOURCE}"
                (report.warnings if allow_todo else report.errors).append(message)
            elif entry.source is None and public_layer:
                report.errors.append(f"{where}: the public layer needs a source on every entry")
            if bibtex_keys is not None:
                for key in entry.source_keys:
                    if key not in bibtex_keys:
                        report.errors.append(f"{where}: bibtex_key {key!r} is not in {bibtex_path}")
            if (
                public_layer
                and entry.license is not None
                and entry.license not in PUBLIC_LAYER_LICENSES
            ):
                report.errors.append(
                    f"{where}: data license {entry.license!r} is not accepted in the public "
                    "layer until the license question is settled; keep it in a user layer"
                )
    return report


def _print_report(report: CheckReport, out: TextIO) -> None:
    for warning in report.warnings:
        print(f"warning: {warning}", file=out)
    for error in report.errors:
        print(f"error: {error}", file=out)
    status = "OK" if report.ok else "FAILED"
    print(
        f"check_materials: {status}: {report.material_count} material(s) with "
        f"{report.entry_count} entr{'y' if report.entry_count == 1 else 'ies'} in "
        f"{report.file_count} file(s), {len(report.errors)} error(s), "
        f"{len(report.warnings)} warning(s)",
        file=out,
    )


def main(argv: Sequence[str] | None = None, *, root: Path | None = None) -> int:
    """Command-line entry point. Returns the process exit code.

    Args:
        argv: arguments without the program name (default: ``sys.argv[1:]``).
        root: repository root used for the default paths (default: the current directory).
    """
    base = Path.cwd() if root is None else root
    parser = argparse.ArgumentParser(
        prog="check_materials",
        description="Check material data: schema, SI units, provenance, sources and tables.",
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=base / MATERIALS_DIR_RELATIVE,
        help="directory with the material TOML files (default: %(default)s)",
    )
    parser.add_argument(
        "--bib",
        type=Path,
        default=base / BIBTEX_FILE_RELATIVE,
        help="BibTeX file with the cited references (default: %(default)s)",
    )
    parser.add_argument(
        "--allow-todo",
        action="store_true",
        help=f"report {TODO_SOURCE} sources as warnings instead of errors",
    )
    parser.add_argument(
        "--user-layer",
        action="store_true",
        help="check a user/foundry layer: entries may lack a source and may declare a license",
    )
    args = parser.parse_args(argv)
    report = check_materials(
        args.path, args.bib, allow_todo=args.allow_todo, public_layer=not args.user_layer
    )
    _print_report(report, sys.stdout if report.ok else sys.stderr)
    return 0 if report.ok else 1
