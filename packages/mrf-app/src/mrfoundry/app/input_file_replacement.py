"""What a form checks before a save replaces a file.

The forms for the gating inputs (:mod:`mrfoundry.app.gating_input_panel`) and for the inputs of a
solidification run (:mod:`mrfoundry.app.solidification_input_panel`) write the whole text of a TOML
file anew. The functions here say what stands in the file now, which comments it has, and whether
the path leads to a project. They write nothing and hold no user-visible text: the forms ask and
explain.
"""

from __future__ import annotations

import errno
import re
import tomllib
from enum import Enum, auto
from pathlib import Path
from typing import Final

from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.path_checks import path_exists, path_is_dir
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.report_export import OutputIsProjectFileError

__all__ = [
    "Replace",
    "Unreadable",
    "is_same_file",
    "leads_to_project_name",
    "present_bytes",
    "project_error",
    "toml_comments",
]

_TOML_STRING_OR_COMMENT_RE: Final = re.compile(
    r"""
    \"{3}(?:\\.|[^\\])*?\"{3,5}   # multi-line basic string; it may end with two quotes of its own
    | \'{3}.*?\'{3,5}              # multi-line literal string
    | "(?:\\.|[^"\\\n])*"        # basic string
    | '[^'\n]*'                   # literal string
    | (?P<comment>\#[^\r\n]*)
    """,
    re.DOTALL | re.VERBOSE,
)
"""A ``#`` inside a string starts no comment, so the strings of a TOML text are matched too."""


class Unreadable(str):
    """Why a file that is there cannot be read."""


class Replace(Enum):
    """The answer to whether a file may be replaced."""

    YES = auto()
    CANCEL = auto()
    OTHER_FILE = auto()


def leads_to_project_name(path: Path) -> bool:
    """As :func:`writes_to_project_name`; ``False`` for a path that cannot be a file at all."""
    try:
        return writes_to_project_name(path)
    except ValueError:
        return False  # a NUL character in the path: writing fails too, and says why


def project_error(path: Path, project: Path) -> Exception | None:
    """Why a save to ``path`` could replace the file ``project``, which need not exist (any more).

    An existing file is not known to be another one when ``project`` cannot be checked, for example
    without access to its folder.
    """
    try:
        path_exists(path)
    except OSError:
        return None  # the path itself cannot be checked: writing fails too, and says why
    try:
        return OutputIsProjectFileError() if _same_file(path, project) else None
    except OSError as error:
        return error
    except ValueError:
        return None  # a NUL character in the path: writing fails too, and says why


def present_bytes(path: Path) -> bytes | Unreadable | None:
    """The content of the file ``path``, or ``None`` without a file there that could be lost."""
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError as error:
        if error.errno == errno.ENAMETOOLONG:  # no such file can exist
            return None
        if _is_folder(path):  # Windows denies the access instead of saying that it is a folder
            return None
        return Unreadable(error.strerror or str(error))
    except ValueError:  # a NUL character in the path: writing fails too, and says why
        return None


def _is_folder(path: Path) -> bool:
    """Whether ``path`` is known to be a folder."""
    try:
        return path_is_dir(path)
    except OSError:
        return False


def is_same_file(first: Path, second: Path) -> bool:
    """Whether two paths name the same file, also through a link."""
    try:
        return first == second or first.samefile(second)
    except OSError:
        return False


def toml_comments(text: str) -> set[str]:
    """The comments of a TOML text, each from its ``#`` to the end of the line.

    In a text that is not valid TOML the strings cannot be told, so every ``#`` counts.
    """
    try:
        tomllib.loads(text)
    except (ValueError, RecursionError):
        return {comment.rstrip() for comment in re.findall(r"#[^\r\n]*", text)}
    matches = _TOML_STRING_OR_COMMENT_RE.finditer(text)
    return {comment.rstrip() for match in matches if (comment := match["comment"]) is not None}
