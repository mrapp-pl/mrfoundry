"""``mrf profile``: show or check a foundry profile directory (ADR 0017).

Usage::

    mrf profile show DIR
    mrf profile check DIR [--public-materials DIR] [--constants-dir DIR] [--bib FILE]
                          [--allow-todo]

``show`` prints the identity of the profile (``id``, ``revision``, ``status``), its content hash
as :func:`mrfoundry.core.profile.profile_content_hash` computes it now, and the number of entries
in every section (``materials/`` counts files: one material per file). A draft profile gets a
warning on stderr, and so does a released profile whose content no longer matches the stored
``content_hash`` (``check`` reports that as an error). ``show`` validates the manifest and the
section files only; the materials are only parsed for the hash, so a ``materials/*.toml`` that is
not valid UTF-8 or not valid TOML is an error, but their content is not validated. Every other
check is left to ``check``.

``check`` runs :func:`mrfoundry.core.profile_check.check_profile`, the logic behind
``tools/check_profile.py``, with the public layer (``data/materials`` and ``data/constants``)
passed explicitly. Run from a source checkout, the public layer of that checkout is the default;
a checkout is recognized by its ``packages/mrf-app/pyproject.toml``. A directory given with
``--public-materials`` or ``--constants-dir`` must be an existing directory. The Windows bundle
does not include ``data/`` (``installer/mrfoundry.spec``), so there both directories must be
given with ``--public-materials`` and ``--constants-dir``; without them the command reports that
the public layer is not bundled and fails. No other path is tried. The public bibliography is
``docs/theory/refs.bib``, which the bundle does include
(:func:`mrfoundry.app.source_keys.refs_bib_path`).

Notes, warnings and errors go to stderr, one ``note:``, ``warning:`` or ``error:`` line each, the
result lines to stdout. A note (:attr:`mrfoundry.core.profile_check.CheckReport.notes`) is neither
a warning nor an error; only ``check`` prints notes, and its result line counts them when there
are any. Exit codes as for the other commands: 0 success (notes and warnings allowed), 1 error. A
release (``tools/check_profile.py --release``) writes into the profile and stays in the tool.
``cli.py`` registers the command. The module imports neither Qt nor VTK.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK
from mrfoundry.app.path_checks import path_exists, path_is_dir, path_is_file
from mrfoundry.app.source_keys import refs_bib_path
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.materials import material_files
from mrfoundry.core.profile import (
    MATERIALS_DIR,
    SECTIONS,
    Manifest,
    ProfileLoadError,
    load_manifest,
    profile_content_hash,
    profile_data_files,
    read_profile_file,
)
from mrfoundry.core.profile_check import (
    CONSTANTS_DIR_RELATIVE,
    MATERIALS_DIR_RELATIVE,
    CheckReport,
    check_profile,
)

__all__ = ["NOT_BUNDLED_MESSAGE", "PublicLayer", "public_layer", "register", "run_profile"]

_REPO_ROOT_PARENT_INDEX: Final = 5
"""This module is in ``packages/mrf-app/src/mrfoundry/app``; its fifth parent is the root."""

_CHECKOUT_MARKER: Final = Path("packages") / "mrf-app" / "pyproject.toml"
"""A file only a source checkout has; without it the fifth parent is not a repository root."""

NOT_BUNDLED_MESSAGE: Final = (
    "public layer not bundled: this installation has no data/materials and data/constants; "
    "give both with --public-materials and --constants-dir"
)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``profile`` with its ``show`` and ``check`` commands on the ``mrf`` subparsers."""
    parser = commands.add_parser(
        "profile",
        help="show or check a foundry profile directory",
        description="Show or check a foundry profile directory (ADR 0017).",
    )
    parser.set_defaults(handler=run_profile)
    actions = parser.add_subparsers(dest="profile_command", required=True, metavar="ACTION")
    show = actions.add_parser(
        "show",
        help="print the identity, content hash and entry counts of a profile",
        description=(
            "Print id, revision, status and content hash of a profile and the number of "
            "entries per section. Only checks that the files load; use 'check' for the rest."
        ),
    )
    show.add_argument("directory", type=Path, metavar="DIR", help="the profile directory")
    check = actions.add_parser(
        "check",
        help="check a profile against the schema and the public layer",
        description=(
            "Check a foundry profile directory: schema, units, origins, sources, references, "
            "applies_to conflicts and the content hash, against the public materials and "
            "constants."
        ),
    )
    check.add_argument("directory", type=Path, metavar="DIR", help="the profile directory")
    check.add_argument(
        "--public-materials",
        type=Path,
        metavar="DIR",
        help="the public data/materials (default: the one of the source checkout)",
    )
    check.add_argument(
        "--constants-dir",
        type=Path,
        metavar="DIR",
        help="the public data/constants (default: the one of the source checkout)",
    )
    check.add_argument(
        "--bib",
        type=Path,
        metavar="FILE",
        help="the public BibTeX file (default: docs/theory/refs.bib of the app)",
    )
    check.add_argument(
        "--allow-todo",
        action="store_true",
        help=f"report {TODO_SOURCE} sources as warnings instead of errors",
    )


@dataclass(frozen=True)
class PublicLayer:
    """The public ``data/materials`` and ``data/constants`` a profile is checked against."""

    materials_dir: Path
    constants_dir: Path


def public_layer() -> PublicLayer | None:
    """The public layer of the source checkout, or ``None`` when it is not there.

    A frozen bundle has no ``data/`` (``installer/mrfoundry.spec``), and an installed wheel has
    no checkout around it; both give ``None``, never a guessed path. Raises ``OSError`` when the
    system cannot tell whether it is there, for example without access to ``data/``.
    """
    if getattr(sys, "frozen", False):
        return None
    root = Path(__file__).resolve().parents[_REPO_ROOT_PARENT_INDEX]
    if not path_is_file(root / _CHECKOUT_MARKER):
        return None
    layer = PublicLayer(root / MATERIALS_DIR_RELATIVE, root / CONSTANTS_DIR_RELATIVE)
    if path_is_dir(layer.materials_dir) and path_is_dir(layer.constants_dir):
        return layer
    return None


def run_profile(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf profile show`` or ``mrf profile check``; returns the exit code."""
    try:
        if args.profile_command == "show":
            return _show(args.directory, out, err)
        return _check(args, out, err)
    except BrokenPipeError:
        raise  # a closed stdout is not a profile error; ``cli.main`` exits quietly
    except (ProfileLoadError, OSError, ValueError, RecursionError) as error:
        # ValueError covers what ``mrf-core`` lets through without naming the file: a TOML integer
        # with more digits than Python converts (``sys.set_int_max_str_digits``), in the profile
        # or in the public layer, and a profile data file whose name is not valid UTF-8
        # (UnicodeEncodeError from the content hash). A TOML file or a ``refs.bib`` whose content
        # is not UTF-8 does not get here as a ValueError: ``mrf-core`` reports it naming the file.
        # RecursionError is only a safety net for a recursion elsewhere, as in
        # ``profile_setting``: ``mrf-core`` reports a TOML file nested too deeply, in the profile
        # or in the public layer, as its own load error naming the file
        print(f"error: {error}", file=err)
        return EXIT_ERROR


def _show(directory: Path, out: TextIO, err: TextIO) -> int:
    manifest = load_manifest(directory)
    counts = _section_counts(directory)
    content_hash = profile_content_hash(directory)
    print(f"profile {manifest.id}: {manifest.name}", file=out)
    print(f"revision: r{manifest.revision} ({manifest.status})", file=out)
    print(f"content_hash: {content_hash}", file=out)
    print(f"sections: {len(counts)}", file=out)
    for name, (entries, files) in counts.items():
        if name == MATERIALS_DIR:
            print(f"section {name}: {entries} material(s)", file=out)
        else:
            print(f"section {name}: {entries} entr{_y_ies(entries)} in {files} file(s)", file=out)
    for warning in manifest_warnings(manifest, content_hash):
        print(f"warning: {warning}", file=err)
    return EXIT_OK


def _section_counts(directory: Path) -> dict[str, tuple[int, int]]:
    """``section -> (entries, files)`` for the sections that have files, in schema order."""
    counts: dict[str, tuple[int, int]] = {}
    files = profile_data_files(directory)
    for section in SECTIONS:
        paths = [path for name, path in files if name == section]
        if paths:
            entries = sum(len(read_profile_file(path, section).entries) for path in paths)
            counts[section] = (entries, len(paths))
    materials = directory / MATERIALS_DIR
    if path_is_dir(materials):
        count = len(material_files(materials))
        if count:
            counts[MATERIALS_DIR] = (count, count)
    return counts


def manifest_warnings(manifest: Manifest, content_hash: str) -> list[str]:
    """The warnings for a profile's manifest: a draft, or a released profile that changed.

    ``mrf profile show`` and ``mrf set-alloy`` print them on stderr as ``warning: ...``, so a
    value taken from such a profile never looks released (AGENTS.md rule 11). ``mrf set-alloy``
    only ever prints the draft warning: a changed released profile does not load there.
    """
    if manifest.status == "released":
        if manifest.content_hash != content_hash:
            return [
                f"released profile r{manifest.revision} does not match its content_hash "
                f"{manifest.content_hash} (content changed after release); run "
                "'mrf profile check'"
            ]
        return []
    return [
        f"profile {manifest.id!r} r{manifest.revision} is a draft; every parameter, preset and "
        "table value resolved with it carries a warning"
    ]


def _check(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    materials_dir: Path | None = args.public_materials
    constants_dir: Path | None = args.constants_dir
    if materials_dir is None or constants_dir is None:
        layer = public_layer()
        if layer is None:
            print(f"error: {NOT_BUNDLED_MESSAGE}", file=err)
            return EXIT_ERROR
        materials_dir = layer.materials_dir if materials_dir is None else materials_dir
        constants_dir = layer.constants_dir if constants_dir is None else constants_dir
    for option, directory in (
        ("--public-materials", materials_dir),
        ("--constants-dir", constants_dir),
    ):
        if not path_exists(directory):
            print(f"error: {option}: {directory}: directory does not exist", file=err)
            return EXIT_ERROR
        if not path_is_dir(directory):
            print(f"error: {option}: {directory}: not a directory", file=err)
            return EXIT_ERROR
    bib: Path = refs_bib_path() if args.bib is None else args.bib
    report = check_profile(
        args.directory,
        bib,
        public_materials_dir=materials_dir,
        constants_dir=constants_dir,
        allow_todo=args.allow_todo,
    )
    _print_report(report, out, err)
    return EXIT_OK if report.ok else EXIT_ERROR


def _print_report(report: CheckReport, out: TextIO, err: TextIO) -> None:
    for note in report.notes:
        print(f"note: {note}", file=err)
    for warning in report.warnings:
        print(f"warning: {warning}", file=err)
    for error in report.errors:
        print(f"error: {error}", file=err)
    manifest = report.manifest
    profile = (
        f"profile {manifest.id!r} r{manifest.revision} ({manifest.status})"
        if manifest is not None
        else "profile"
    )
    status = "OK" if report.ok else "FAILED"
    notes = f", {len(report.notes)} note(s)" if report.notes else ""
    print(
        f"check: {status}: {profile}, {report.entry_count} entr{_y_ies(report.entry_count)} "
        f"in {report.file_count} file(s), {len(report.errors)} error(s), "
        f"{len(report.warnings)} warning(s){notes}",
        file=out,
    )


def _y_ies(count: int) -> str:
    return "y" if count == 1 else "ies"
