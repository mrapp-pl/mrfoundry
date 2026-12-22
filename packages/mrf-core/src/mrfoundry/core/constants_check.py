"""Checker for ``data/constants/*.toml`` (run as ``uv run python tools/check_constants.py``).

The check fails (exit code 1) when:

- the constants directory or the BibTeX file is missing, or the directory cannot be listed,
- an entry of the BibTeX file is never closed (it hides every entry after it),
- an entry of the constants directory is neither ``README.md`` nor a regular ``*.toml`` file
  with a lower-case extension (a subdirectory, ``A.TOML``, ``steel.toml.bak``, a hidden file
  such as ``.gitkeep``, ...), so the loader would skip it silently or fail on it,
- a file is not valid UTF-8, starts with a UTF-8 byte order mark, is not valid TOML or an
  entry fails the schema in :mod:`mrfoundry.core.constants`
  (missing source, page, validity range or description, a non-SI unit, a value outside its
  own validity range, ...),
- a constant id is defined twice,
- a constant id does not end with the suffix of its unit (rule 1: ``_kg_per_m3`` for
  ``kg/m3``, see :func:`mrfoundry.core.units.si_unit_id_suffix`; a dimensionless constant needs
  none; the word before the suffix must not be a unit word, ``per`` or ``sqrt``), or its unit
  has no suffix (``S``, ``C``, ``F``, ``H``, a negative or a fractional exponent other than
  ``^0.5``),
- a ``bibtex_key`` is not in ``docs/theory/refs.bib``,
- a constant still has ``source = "TODO(source)"``, unless ``--allow-todo`` is given (then
  it is reported as a warning).

Exit code 0 means every constant passed. Exit code 2 means wrong command-line arguments.
"""

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    bibtex_problem_error,
    bibtex_read_error,
    load_bibtex,
)
from mrfoundry.core.constants import (
    TODO_SOURCE,
    Constant,
    ConstantsLoadError,
    load_constants_file,
    missing_directory_message,
)
from mrfoundry.core.units import SI_SYMBOL_ID_SUFFIXES, si_unit_id_suffix

__all__ = ["CheckReport", "check_constants", "main"]

CONSTANTS_DIR_RELATIVE = Path("data") / "constants"
BIBTEX_FILE_RELATIVE = Path("docs") / "theory" / "refs.bib"
README_NAME = "README.md"
CONSTANTS_SUFFIX = ".toml"


_UNIT_SUFFIX_WORD_RE = re.compile(
    "per|sqrt|(?:"
    + "|".join(sorted(map(re.escape, SI_SYMBOL_ID_SUFFIXES.values()), key=len, reverse=True))
    + r")\d*"
)
"""A word of an id that can be part of a unit suffix: ``per``, ``sqrt`` or a symbol word with an
optional exponent (``m``, ``m2``, ``kg``, ``pa``)."""


def _id_suffix_error(constant: Constant) -> str | None:
    """Return why ``constant.id`` does not carry the suffix of its unit, or ``None``.

    The whole unit suffix must match, not only its last words: the word before the suffix must
    not be a unit suffix word itself, so ``density_kg_per_m3`` with unit ``"m3"`` fails.
    """
    try:
        suffix = si_unit_id_suffix(constant.unit)
    except ValueError as error:
        return str(error)
    if not suffix:
        return None
    message = (
        f"id must end with '_{suffix}' for unit {constant.unit!r} "
        "(rule 1 in AGENTS.md, see data/constants/README.md)"
    )
    if not constant.id.endswith(f"_{suffix}"):
        return message
    word = constant.id.removesuffix(f"_{suffix}").rpartition("_")[2]
    if _UNIT_SUFFIX_WORD_RE.fullmatch(word):
        return f"{message}; the word before it, {word!r}, makes it part of a longer unit suffix"
    return None


@dataclass
class CheckReport:
    """Outcome of :func:`check_constants`."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    file_count: int = 0
    constant_count: int = 0

    @property
    def ok(self) -> bool:
        """Whether no errors were found (warnings are allowed)."""
        return not self.errors


def _entry_problem(constants_dir: Path, path: Path) -> str | None:
    """Why ``path``, an entry of ``constants_dir`` other than a regular README.md, is not loadable.

    ``None`` means a regular file whose name ends in ``.toml`` (lower case), which
    :func:`mrfoundry.core.constants.load_constants` loads on every system. The extension is
    compared case-sensitively here, so ``A.TOML``, which the loader's ``glob`` matches on a
    case-insensitive system only, fails the check everywhere.
    """
    if path.is_dir():
        return (
            f"a directory: constants files must be directly in {constants_dir}; "
            "subdirectories are not loaded"
        )
    if path.name == README_NAME:
        # Only a README.md that is not a regular file gets here (a dangling symbolic link, a
        # named pipe, ...); "not a constants file" would read oddly for it.
        return "not a regular file"
    if not path.name.endswith(CONSTANTS_SUFFIX):
        return (
            f"not a constants file: only {README_NAME} and *{CONSTANTS_SUFFIX} files "
            f"(lower-case extension) belong in {constants_dir}; this one is not loaded"
        )
    if not path.is_file():
        # A named pipe, a socket or a dangling symbolic link: never opened, so never waited on.
        return "not a regular file"
    return None


def check_constants(
    constants_dir: Path, bibtex_path: Path, *, allow_todo: bool = False
) -> CheckReport:
    """Check every ``*.toml`` file in ``constants_dir`` against the schema and ``bibtex_path``.

    All files are checked even after the first error, so one run lists every problem. Every
    other entry of ``constants_dir`` except ``README.md`` is an error, so no file is skipped
    silently: a subdirectory, an upper-case ``.TOML`` extension, a near-miss name such as
    ``steel.tml`` or ``steel.toml.bak``, and hidden files such as ``.gitkeep`` (README.md
    already keeps the directory in git). A hidden ``*.toml`` file is checked like any other,
    because the loader loads it.
    """
    report = CheckReport()
    if not constants_dir.is_dir():
        message = missing_directory_message(constants_dir, "constants")
        report.errors.append(f"{constants_dir}: {message}")
        return report
    bibtex_keys: frozenset[str] | None = None
    try:
        bibtex = load_bibtex(bibtex_path)
    except BIBTEX_READ_ERRORS as error:
        report.errors.append(bibtex_read_error(bibtex_path, error))
    else:
        bibtex_keys = bibtex.keys
        report.errors.extend(bibtex_problem_error(bibtex_path, p) for p in bibtex.problems)

    try:
        entries = sorted(constants_dir.iterdir())
    except OSError as error:
        report.errors.append(f"{constants_dir}: cannot list directory: {error}")
        return report
    origins: dict[str, Path] = {}
    for path in entries:
        if path.name == README_NAME and path.is_file():
            continue
        problem = _entry_problem(constants_dir, path)
        if problem is not None:
            report.errors.append(f"{path}: {problem}")
            continue
        report.file_count += 1
        try:
            constants = load_constants_file(path)
        except ConstantsLoadError as error:
            report.errors.append(str(error))
            continue
        for constant in constants:
            report.constant_count += 1
            where = f"{path}: {constant.id}"
            if constant.id in origins:
                report.errors.append(f"{where}: id is already defined in {origins[constant.id]}")
            else:
                origins[constant.id] = path
            suffix_error = _id_suffix_error(constant)
            if suffix_error is not None:
                report.errors.append(f"{where}: {suffix_error}")
            if constant.needs_source:
                message = f"{where}: source is {TODO_SOURCE}"
                (report.warnings if allow_todo else report.errors).append(message)
            elif bibtex_keys is not None:
                for key in constant.source_keys:
                    if key not in bibtex_keys:
                        report.errors.append(f"{where}: bibtex_key {key!r} is not in {bibtex_path}")
    return report


def _print_report(report: CheckReport, out: TextIO) -> None:
    for warning in report.warnings:
        print(f"warning: {warning}", file=out)
    for error in report.errors:
        print(f"error: {error}", file=out)
    status = "OK" if report.ok else "FAILED"
    print(
        f"check_constants: {status}: {report.constant_count} constant(s) in "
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
        prog="check_constants",
        description="Check data/constants/*.toml: schema, SI units, sources and ranges.",
    )
    parser.add_argument(
        "--constants-dir",
        type=Path,
        default=base / CONSTANTS_DIR_RELATIVE,
        help="directory with the constants TOML files (default: %(default)s)",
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
    args = parser.parse_args(argv)
    report = check_constants(args.constants_dir, args.bib, allow_todo=args.allow_todo)
    _print_report(report, sys.stdout if report.ok else sys.stderr)
    return 0 if report.ok else 1
