"""Exit codes, argparse value parsers and path checks shared by the ``mrf`` commands.

The commands live in :mod:`mrfoundry.app.cli` and its ``cli_*`` modules; ``cli`` imports
those modules, so they take the shared names from here, not from ``cli``. The desktop app
uses :func:`positive_length` too (:mod:`mrfoundry.app.analysis_resolution`), and importing
it from here does not load the CLI and its command modules.

This module imports only the standard library and :mod:`mrfoundry.app.path_checks` (standard
library only as well), and does not import Qt.
"""

from __future__ import annotations

import argparse
import math
import sys
import unicodedata
from pathlib import Path
from typing import Final

from mrfoundry.app.path_checks import path_is_dir

__all__ = [
    "EXIT_ERROR",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_USAGE",
    "finite_length",
    "positive_length",
    "project_name",
    "require_output_folder",
]

EXIT_OK: Final[int] = 0
"""Exit code of ``mrf`` on success (warnings allowed)."""

EXIT_ERROR: Final[int] = 1
"""Exit code of ``mrf`` after an error."""

EXIT_USAGE: Final[int] = 2
"""Exit code of ``mrf`` for an invalid command line, the code argparse uses."""

EXIT_INTERRUPTED: Final[int] = 130
"""Exit code after Ctrl-C: 128 plus the number of SIGINT, the convention of POSIX shells."""


def positive_length(text: str) -> float:
    """Parse a length in mm for ``--spacing-mm`` and ``--thinnest-wall-mm`` (also used by the app).

    Raises:
        argparse.ArgumentTypeError: ``text`` is not a positive, finite number.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    if value < sys.float_info.min:
        # A subnormal number has lost precision, and its conversion to meters can underflow
        # to zero (5e-324 mm) or overflow the cell count (1e-320 mm).
        raise argparse.ArgumentTypeError(
            f"too small, must be at least {sys.float_info.min:.3g}, got {text!r}"
        )
    return value


def finite_length(text: str) -> float:
    """Parse a signed length in mm for ``--parting-height`` (zero and negative allowed).

    Raises:
        argparse.ArgumentTypeError: ``text`` is not a finite number.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be finite, got {text!r}")
    return value


def project_name(text: str) -> str:
    """Parse ``--name``: a non-blank, single-line project name without format characters.

    Format characters (Unicode category ``Cf``, such as U+200B ZERO WIDTH SPACE, U+FEFF and
    U+202E RIGHT-TO-LEFT OVERRIDE) mostly do not show on screen, and some reorder the text.
    Bytes on the command line that are not valid UTF-8 reach Python as lone surrogates, which
    a project file cannot hold.

    Raises:
        argparse.ArgumentTypeError: ``text`` is empty, blank, has a line break, has a lone
            surrogate or has a format character; the message names the first format
            character's code point.
    """
    if not text.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    if text.splitlines() != [text]:
        raise argparse.ArgumentTypeError("must be a single line")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise argparse.ArgumentTypeError("must be valid text (UTF-8)") from None
    for char in text:
        if unicodedata.category(char) == "Cf":
            raise argparse.ArgumentTypeError(
                f"must not contain the format character U+{ord(char):04X}"
            )
    return text


def require_output_folder(output: Path) -> None:
    """Raise a clear error for an empty output path, a folder, or a missing folder.

    ``Path("")`` is ``Path(".")``, so an empty ``-o ""`` shows up here as the current folder.
    """
    if output == Path("."):
        raise ValueError("no output file given")
    if path_is_dir(output):
        raise ValueError(f"output path is a folder: {output}")
    folder = output.parent
    if not path_is_dir(folder):
        raise FileNotFoundError(f"output folder not found: {folder}")
